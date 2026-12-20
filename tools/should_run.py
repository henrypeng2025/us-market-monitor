"""定时采集的闸门：按美东时间判断这一次定时要不要真的运行（只用标准库，在装依赖之前执行）。

GitHub 的定时用 UTC，不随夏令时变化，而且经常延迟几十分钟。所以工作流里多排几个时间点，
每次启动先在这里按"实际的美东时间"判断落在哪个时段、这个时段是不是已经有完整结果。

时段（美东）：
  recheck    周一至周五 06:00–08:45   补跑时段：上一次运行不完整，或结果没有更新到上一个交易日（前一晚没跑成）时才跑，
                                      让盘前报告（08:59）拿到完整的前一交易日结果
  midday     周一至周五 10:35–15:45   每天一次，尽量赶在睡前报告（11:45）之前；这时前一交易日的 SOFR（约 08:00 公布）
                                      和 ICE BofA 信用利差（约 10:30 公布）都已公布，前一交易日的记录到此定格
  evening    周一至周五 17:00–24:00   每天一次，尽量赶在盘后报告（20:15）之前；收盘数据，不完整就由后面的时间点重跑
  weekend    周六       02:00–04:45   补跑时段（条件同 recheck），供周度报告（04:59）

时段故意留得很宽：2026-12-04 实测，GitHub 当天 9 个 midday 时间点只启动了 2 个，一个早了、一个晚了 2 分钟，
原来 10:35–11:30 的时段整个落空。晚到的运行赶不上当次报告，但能把当天的记录补齐，下一份报告就能用。
同一时段里上一次运行不完整时，至少隔 RETRY_GAP_MIN 分钟再重跑，免得时间点排得密时连着重跑。

盘前报告用的是前一晚收盘后的结果：前一交易日的 SOFR 和信用利差在盘前报告之前还没公布（或刚公布），
专门为它们在 08:05–08:45 之间再跑一次，遇上 GitHub 延迟很容易落空，所以不单设这个时段。

用法：python tools/should_run.py <事件名> [data/latest.json]
输出（写入 $GITHUB_OUTPUT，同时打印）：run=true|false、slot=<时段>、reason=<原因>
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor import calendar_us  # noqa: E402  只用标准库，装依赖之前也能用

ET = ZoneInfo("America/New_York")
T = dt.time
WEEKDAY_SLOTS = [("recheck", T(6, 0), T(8, 45)), ("midday", T(10, 35), T(15, 45)), ("evening", T(17, 0), T(23, 59, 59))]
SATURDAY_SLOTS = [("weekend", T(2, 0), T(4, 45))]
RETRY_ONLY = {"recheck": "盘前报告", "weekend": "周度报告"}      # 补跑时段：上一次不完整或结果过期时才跑
RETRY_GAP_MIN = 40                                              # 同一时段里不完整的运行，隔多少分钟再重跑


def slot_of(now_et: dt.datetime) -> str | None:
    wd = now_et.weekday()
    slots = WEEKDAY_SLOTS if wd < 5 else (SATURDAY_SLOTS if wd == 5 else [])
    for name, a, b in slots:
        if a <= now_et.time() < b:
            return name
    return None


def expected_asof(now_et: dt.datetime) -> dt.date:
    """补跑时段里，管线结果至少应该更新到哪一天：上一个交易日（按 NYSE 日历，识别休市日）。"""
    return calendar_us.previous_session(now_et.date())


def minutes_since(started_et, now_et: dt.datetime) -> float | None:
    try:
        t = dt.datetime.fromisoformat(str(started_et)).replace(tzinfo=ET)
    except ValueError:
        return None
    return (now_et - t).total_seconds() / 60


def decide(event: str, now_et: dt.datetime, latest: dict | None) -> dict:
    if event != "schedule":
        return {"run": True, "slot": event or "manual", "reason": "非定时触发（推送或手动），直接运行"}
    slot = slot_of(now_et)
    if slot is None:
        return {"run": False, "slot": "", "reason": f"美东 {now_et:%a %H:%M} 不在任何采集时段"}
    prev = (latest or {}).get("run") or {}
    att = prev.get("last_attempt") or {}
    if att.get("started_et", "") > prev.get("started_et", ""):
        # 上一次尝试的结果比已有结果差，被丢弃了（run.py keep_previous_if_worse）：按那次尝试算时段和间隔
        prev = {**prev, "slot": att.get("slot"), "started_et": att.get("started_et"), "complete": False}
    prev_complete = bool(prev.get("complete"))
    same_slot_today = prev.get("slot") == slot and str(prev.get("started_et", ""))[:10] == f"{now_et:%Y-%m-%d}"
    gap = minutes_since(prev.get("started_et"), now_et) if same_slot_today else None
    if same_slot_today and not prev_complete and gap is not None and 0 <= gap < RETRY_GAP_MIN:
        return {"run": False, "slot": slot, "reason": f"本时段上一次运行不完整，{gap:.0f} 分钟前刚跑过，稍后再试"}
    if slot in RETRY_ONLY:
        if not prev_complete:
            return {"run": True, "slot": slot, "reason": f"上一次运行不完整，{RETRY_ONLY[slot]}前补跑"}
        asof, want = str((latest or {}).get("asof") or "")[:10], expected_asof(now_et).isoformat()
        if asof and asof < want:
            if same_slot_today:
                return {"run": False, "slot": slot, "reason": f"今天已在本时段补跑过，结果仍只到 {asof}（{want} 可能临时休市）"}
            return {"run": True, "slot": slot, "reason": f"管线只更新到 {asof}，应到 {want}，{RETRY_ONLY[slot]}前补跑"}
        return {"run": False, "slot": slot, "reason": "上一次运行完整，不需要补跑"}
    if same_slot_today and prev_complete:
        return {"run": False, "slot": slot, "reason": f"今天的 {slot} 时段已有完整结果"}
    why = "本时段第一次运行" if not same_slot_today else "本时段上一次运行不完整，重跑"
    return {"run": True, "slot": slot, "reason": why}


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else "manual"
    path = Path(sys.argv[2] if len(sys.argv) > 2 else "data/latest.json")
    latest = None
    if path.exists():
        try:
            latest = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"读不了 {path}: {e!r}")
    v = os.environ.get("MONITOR_NOW_UTC", "").strip()
    now = dt.datetime.fromisoformat(v.replace("Z", "+00:00")) if v else dt.datetime.now(dt.timezone.utc)
    d = decide(event, now.astimezone(ET), latest)
    lines = [f"run={'true' if d['run'] else 'false'}", f"slot={d['slot']}", f"reason={d['reason']}"]
    print("\n".join(lines))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

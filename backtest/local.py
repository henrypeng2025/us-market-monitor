"""在你自己的 Windows 电脑上跑 Norgate 版回测：双击 RUN_BACKTEST.bat，或 python -m backtest.local

Norgate 的规矩（程序按这个写的）：
  - Norgate 的数据只在你的电脑上读取和计算，不上传、不进仓库，屏幕上也不打印任何数值；
  - 输出的“回测结果”文件夹里只有汇总统计（胜率、回撤、覆盖率这类数字），可以发给 Claude；
  - 逐日的中间结果存在 backtest/.cache/ 里，只在你电脑上；订阅到期后双击 DELETE_NORGATE_DATA.bat 删掉。
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from pathlib import Path

import pandas as pd

from monitor.run import json_safe

from . import data as bdata
from . import norgate, report3, run3

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "回测结果"
TRIAL_OUT = ROOT / "回测结果_试用"
TRIAL_WARMUP = 210    # 试用版只有近 2 年：前 210 个交易日留给 200 日线、52 周高低点起算
NG_CACHE = bdata.CACHE / "norgate.pkl"
NG_MAX_AGE_DAYS = 7
CRITICAL = 3          # 数据检查的前 3 项（成分股相关）不通过就不跑
NG_VERSION = 2        # Norgate 缓存的格式：2 = 第 3 次运行（多了退市股、单日大涨跌、等权指数、幸存者偏差、罗素 2000 等）


def say(msg: str = "") -> None:
    print(msg, flush=True)


def load_or_read_norgate(ng, refresh: bool) -> dict:
    if NG_CACHE.exists() and not refresh:
        with NG_CACHE.open("rb") as f:
            saved = pickle.load(f)
        age = (time.time() - saved.get("created_ts", 0)) / 86400
        try:   # 试用版升级成正式订阅后历史变长：起点不同就重新读，不用旧的
            same_start = norgate.trading_days(ng)[0] == saved["breadth"].index[0]
        except Exception:  # noqa: BLE001
            same_start = True
        if not same_start:
            say("      Norgate 的历史长度变了（例如试用版升级成正式订阅），重新读取")
        elif saved.get("version") != NG_VERSION:
            say("      程序更新后要多读几项（退市股核对、等权指数、罗素 2000 等），重新读取")
        elif age < NG_MAX_AGE_DAYS:
            say(f"      {age:.1f} 天前读过，直接用（要重新读就双击 RERUN_WITH_FRESH_DATA.bat）")
            return saved
    days = norgate.trading_days(ng)
    say(f"      交易日 {len(days)} 天")
    breadth, stats = norgate.fetch_breadth(ng, days, progress=lambda m: say("      " + m.replace("[norgate] ", "")))
    fx = norgate.find_extras(ng)
    extras = norgate.fetch_extras(ng, fx["found"])
    saved = {"version": NG_VERSION, "created_ts": time.time(), "created": time.strftime("%Y-%m-%d %H:%M"), "breadth": breadth,
             "stats": stats, "found": fx["found"], "candidates": fx["candidates"], "extras": extras}
    bdata.CACHE.mkdir(parents=True, exist_ok=True)
    with NG_CACHE.open("wb") as f:
        pickle.dump(saved, f)
    return saved


def _mark(c: dict) -> str:
    return "通过" if c["ok"] else ("跳过" if c["ok"] is None else "不通过")


def check_report(items: list[dict], candidates: dict, lines: list[str] | None = None) -> str:
    L = ["# Norgate 数据检查\n",
         "只列通过与否、数量、名称和日期，不含任何 Norgate 数值，可以发给 Claude。\n"]
    L += [f"- {_mark(c)}：{c['item']}（{c['detail']}）" for c in items]
    if lines:
        L.append("")
        L += lines
    L.append("\n## 附加数据按名称找到的候选代码\n")
    for key, hits in candidates.items():
        names = "；".join(f"{h[0]} {h[1]}（{h[2]}）" for h in hits) or "没有"
        L.append(f"- {norgate.LABELS[key]}：{names}")
    return "\n".join(L) + "\n"


def privacy_ok(folder: Path) -> bool:
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import privacy_check
    except Exception:  # noqa: BLE001
        return True
    problems = privacy_check.scan(sorted(folder.glob("*")))
    for p in problems:
        say("      " + p)
    return not problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="美股监控系统回测（Norgate 版，在本机运行）")
    ap.add_argument("--start", default="1990-01-02")
    ap.add_argument("--refresh", action="store_true", help="重新下载免费数据、重新读取 Norgate")
    ap.add_argument("--no-open", action="store_true", help="跑完不自动打开结果文件夹")
    ap.add_argument("--quick", action="store_true", help="重抽样次数减少（测试用）")
    a = ap.parse_args(argv)
    t0 = time.time()
    say("美股监控系统回测（Norgate 版，第 9 次运行：新增第十三组“底部确认为什么漏”、第十四组“L4、L5 换成价格确认”和 CFTC 新算法，其余各组照旧）")
    say("Norgate 的数据只在这台电脑上计算；屏幕上不显示任何数值；结果文件夹里只有汇总统计。\n")

    ok, msg = norgate.check_ready()
    say(f"[检查] {msg}")
    if not ok:
        say("请先打开 Norgate Data Updater 并登录、等它更新完，再重新双击运行。")
        return 2
    ng = norgate._ng()

    say("\n[1/6] 下载免费数据（FRED、Cboe、Yahoo、CFTC 等）。第一次大约 10–20 分钟，之后用缓存。")
    if bdata.fred_key():
        say("      找到 FRED 密钥文件，按首次公布值入账")
    else:
        say("      没有 FRED 密钥文件，用公开下载（不影响运行，三项会被修订的数据用修订后的数值）")
    raw, log = bdata.collect(refresh=a.refresh, cache_name="raw_local.pkl")
    if "^GSPC" not in raw.get("prices", {}) or "SPY" not in raw["prices"] or raw["cboe"].get("VIX") is None:
        say("核心数据（标普 500、SPY、VIX）没下载到。检查网络后重新运行。")
        return 1
    extra = bdata.collect_extra(log, refresh=a.refresh)

    say("\n[2/6] 从 Norgate 读取标普 500 历史成分股（含已退市的），顺带做数据检查。第一次大约 10–30 分钟。")
    ngd = load_or_read_norgate(ng, a.refresh)
    days = ngd["breadth"].index
    trial = norgate.is_trial(days)
    out_dir, start = OUT, a.start
    if trial:
        out_dir = TRIAL_OUT
        start = str(days[min(TRIAL_WARMUP, len(days) - 1)].date())
        say(f"      这是 Norgate 试用版（历史从 {days[0].date()} 开始，只有近 2 年）：只用来测通程序，结果不作结论。")
    items = norgate.checks(ngd["breadth"], ngd["stats"], ngd["extras"], ngd["found"],
                           start=str(days[0].date()) if trial else "1990-06-01", trial=trial)
    more, lines = norgate.extra_checks(ngd)
    items += more
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "数据检查.md").write_text(check_report(items, ngd["candidates"], lines), encoding="utf-8")
    for c in items:
        say(f"      {_mark(c)}：{c['item']}")
    if not all(c["ok"] for c in items[:CRITICAL]):
        say(f"\n成分股数据检查没通过，先不跑回测。请把“{out_dir.name}”文件夹里的“数据检查.md”发给 Claude。")
        return 3

    merged = norgate.merge_into_raw(raw, ngd["breadth"], ngd["extras"], ngd["found"], ngd["stats"])
    res = run3.run(merged, log, extra, ngd, start=start, say=say, quick=a.quick)
    res["norgate_breadth"] = {k: v for k, v in ngd["stats"].items() if k in ("watchlist", "symbols", "used")}
    res["norgate_extras"] = merged.get("norgate_extras")
    res["data_log"] = [{"source": e["source"], "ok": e["ok"], "last_date": e.get("last_date")} for e in log.entries]
    if trial:
        res["trial"] = True
    res = json_safe(res)
    text = report3.render(res)
    if trial:
        text = text.replace("\n", "\n> 试用版数据只有近 2 年，这份结果只用来测通程序，不作任何结论。\n", 1)
    (out_dir / "summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "报告.md").write_text(text, encoding="utf-8")
    sc = res.get("selfcheck") or {}
    with (out_dir / "数据检查.md").open("a", encoding="utf-8") as f:
        f.write(f"\n## 自检\n\n- {'通过' if not sc.get('mismatch') else '不通过'}：重新组合的读数和管线计分一致"
                f"（抽查 {sc.get('days')} 天、{sc.get('values')} 个读数，不一致 {sc.get('mismatch')} 个）\n"
                f"- {'通过' if not sc.get('cond_mismatch') else '不通过'}：底部条件型指标照抄的计算和管线一致"
                f"（核对 {sc.get('cond_checked')} 个数，不一致 {sc.get('cond_mismatch')} 个）\n")
    if not privacy_ok(out_dir):
        say("结果文件夹没通过隐私检查（上面列出了位置），先别发出去，告诉 Claude。")
        return 4
    say(f"\n完成，用时 {(time.time() - t0) / 60:.0f} 分钟。")
    say(f"结果在：{out_dir.name} 文件夹（报告.md、summary.json、数据检查.md）。把这三个文件发给 Claude 就行。")
    if not a.no_open and os.name == "nt":
        try:
            os.startfile(out_dir)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

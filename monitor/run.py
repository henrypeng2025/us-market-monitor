"""主程序：采集 → 逐日计算（回填近半年）→ 计分 → 等级状态 → 市场状态 → 报告判定 → 写入 data/。

输出：
  data/latest.json            最新交易日的完整结果（报告直接采用）
  data/daily/YYYY-MM-DD.json  每个交易日一份（同一天多次运行时保留最后一次）
  data/history/readings.csv   逐日读数历史
  data/logs/fetch_log.json    本次采集结果
  data/cache/recent_bars.json 各代码最近几根日线，Yahoo 给旧数据时用来补（monitor/recent.py）

readings.csv 的 live 列：1 表示这一行由定时运行在当时写下（之后日期往前走了就不再改动）；
0 表示事后回填，用的是当前已修订的数据。某个交易日的实时记录以"日期往前走之前的最后一次运行"为准，
通常是下一个交易日上午那次——那时该日的信用利差和 SOFR 才公布。
r5_on 列（v0.5 起）：当天收盘后 R5 下跌确认提示是否成立（1/0）；之前已写定的行没有这个值，留空。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from . import calendar_us, external, judge, observe, position, r5, recent, sources, state as mstate
from .indicators import Data, compute
from .rules import (DOWNGRADE_DAYS, ETF_FLOWS, LEVEL_NAMES, MAX_AGE_DAYS, MIN_COVERAGE, READINGS, RULES_VERSION,
                    SAME_SCORING, TOP_WEIGHTS)
from .scoring import compute_reading, hard_trigger_checks, hard_triggers, run_level_state

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BACKFILL_DAYS = int(os.environ.get("BACKFILL_DAYS", "130"))
ET = ZoneInfo("America/New_York")
CLOSE_CUTOFF = calendar_us.CLOSE_CUTOFF   # 美东 16:30 之后，当天的日线才算收盘数据
FILL_SOURCE = "沿用之前取到的日线"
CORE_PREFIXES = ("FRED ", "Cboe VIX", "Cboe SKEW", "Yahoo ", "标普 500 成分股名单")


def now_utc() -> datetime:
    """当前时间；测试时可用环境变量 MONITOR_NOW_UTC 指定。"""
    v = os.environ.get("MONITOR_NOW_UTC", "").strip()
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else datetime.now(timezone.utc)


def session_cutoff(now: datetime) -> dt.date:
    """可以当作"已收盘"使用的最后一个日期：美东 16:30 之前不使用当天的日线。"""
    et = now.astimezone(ET)
    return et.date() if et.time() >= CLOSE_CUTOFF else et.date() - dt.timedelta(days=1)


def trim_unclosed(frames: dict, cutoff: dt.date) -> int:
    """去掉晚于 cutoff 的日线（盘中运行时 Yahoo 会返回当天未收盘的那一根）。返回被去掉的根数。"""
    removed = 0
    limit = pd.Timestamp(cutoff)
    for t, df in list(frames.items()):
        keep = df[df.index <= limit]
        removed += len(df) - len(keep)
        frames[t] = keep
    return removed


def expected_session(now: datetime) -> dt.date:
    """这个时刻，数据应该更新到的交易日（按 NYSE 日历）。"""
    return calendar_us.last_closed_session(now.astimezone(ET))


def reuse_recent_bars(prices: dict, constituents: dict, cutoff: dt.date, log: sources.FetchLog) -> None:
    """Yahoo 这次给的日线比以前取到过的旧时，用缓存补上；补完后把最新几根写回缓存。见 monitor/recent.py。"""
    path = DATA / "cache" / "recent_bars.json"
    groups = {"index": prices, "members": constituents}
    try:
        cached = recent.load(path)
        for g, label in (("index", "指数与 ETF"), ("members", "标普 500 成分股")):
            got = recent.fill(groups[g], cached[g], g, cutoff)
            if got["filled"] or got["gaps"] or got["rejected"]:
                last = max((b for _, b in got["filled"].values()), default=None)
                log.add(f"{FILL_SOURCE}：{label}", True, recent.describe(got), last)
        recent.save(path, groups, cached)
    except Exception as e:  # noqa: BLE001  缓存只是补救手段，出错不能影响采集本身
        log.add(FILL_SOURCE, False, repr(e))


def collect() -> tuple[Data, sources.FetchLog]:
    log = sources.FetchLog()
    now = now_utc()
    fred = {sid: sources.fetch_fred(sid, log, start="1990-01-01" if sid == "STLFSI4" else "2018-01-01")
            for sid in sources.FRED_SERIES}
    cboe = {name: sources.fetch_cboe(name, log) for name in sources.CBOE_SERIES}
    tickers = sorted(set(sources.INDEX_TICKERS + sources.SECTOR_SPDRS))
    # 参考日期用交易日历，不用标普自己的最后一根：2026-12-16 06:47 那次落后的正是标普
    ref = pd.Timestamp(expected_session(now))
    prices = sources.fetch_yahoo(tickers, log, period="3y", label="Yahoo 指数与 ETF", strict=True, ref_date=ref)
    members = sources.fetch_sp500_list(log)
    constituents = (sources.fetch_yahoo(members, log, period="2y", label="Yahoo 标普 500 成分股", ref_date=ref)
                    if members else {})
    cutoff = session_cutoff(now)
    removed = trim_unclosed(prices, cutoff) + trim_unclosed(constituents, cutoff)
    if removed:
        log.add("未收盘日线", True, f"美东 16:30 前运行，已剔除 {cutoff} 之后的 {removed} 根未收盘日线", str(cutoff))
    reuse_recent_bars(prices, constituents, cutoff, log)
    start = (now - pd.Timedelta(days=BACKFILL_DAYS * 7 // 5 + 70)).date()
    aaii = external.fetch_aaii(log)
    pcr = external.fetch_cboe_pcr(log, start)
    cape = external.fetch_shiller(log)
    factset = external.fetch_factset(log, start)
    margin = external.load_finra_margin(log)
    flow_funds = sorted({t for g in ETF_FLOWS["groups"].values() for t in g} | set(ETF_FLOWS["score_basket"]))
    etf = external.fetch_etf_shares(flow_funds, ETF_FLOWS["score_basket"], log)
    return Data(fred, cboe, prices, constituents, aaii=aaii, pcr=pcr, cape=cape, factset=factset, margin=margin,
                etf=etf), log


def indicator_table(ind: dict) -> dict:
    """把指标结果和规则合并成带名称、单位、得分的表。"""
    from .scoring import score_entry
    table = {}
    for rkey, spec in READINGS.items():
        for dkey, (dname, _w, items) in spec["dims"].items():
            for iid, iname, anchors, unit, src in items:
                e = ind.get(iid)
                s = score_entry(e, anchors)
                table[iid] = {
                    "reading": spec["name"], "reading_key": rkey, "dimension": dname, "dimension_key": dkey,
                    "name": iname, "unit": unit, "anchors": anchors, "source_type": src,
                    "value": None if e is None else e.get("value"),
                    "fixed_score": None if e is None else e.get("fixed_score"),
                    "data_date": None if e is None else e.get("data_date"),
                    "source": None if e is None else e.get("source"),
                    "score": None if s is None else round(s, 1),
                    "status": "ok" if s is not None else ("missing" if src == "pipeline" else src),
                }
    return table


def top_risk_of(readings: dict) -> tuple[float | None, float]:
    frag, trig = readings["top_fragility"]["score"], readings["top_trigger"]["score"]
    top = None if (frag is None or trig is None) else round(
        TOP_WEIGHTS["fragility"] * frag + TOP_WEIGHTS["trigger"] * trig, 1)
    cov = min(readings["top_fragility"]["coverage"] or 0, readings["top_trigger"]["coverage"] or 0)
    return top, cov


def _clean(v):
    return None if v is None or (isinstance(v, float) and pd.isna(v)) else v


def json_safe(o):
    """写 JSON 前把 NaN、无穷大换成 null，把 numpy / pandas 的标量换成普通类型（严格的 JSON 解析器不认 NaN）。"""
    if isinstance(o, dict):
        return {str(k): json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [json_safe(v) for v in o]
    if isinstance(o, (pd.Timestamp, dt.date, dt.datetime)):
        return str(o)
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        o = o.item()
    if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))):
        return None
    return o


def load_seeds(old: pd.DataFrame | None, first_date: str) -> tuple[dict | None, dict | None]:
    """窗口前一个交易日留下的状态：等级（含降级计数）和市场状态（含此前的中期趋势读数）。"""
    if old is None or old.empty:
        return None, None
    prior = old[old["date"] < first_date].sort_values("date")
    if prior.empty:
        return None, None
    last = prior.iloc[-1]
    level_seed = {"level_rule": _clean(last.get("level_rule")),
                  "downgrade_days": int(_clean(last.get("downgrade_days")) or 0),
                  "downgrade_floor": _clean(last.get("downgrade_floor"))}
    valid = prior[pd.to_numeric(prior.get("cov_mid"), errors="coerce") >= MIN_COVERAGE]
    mids = pd.to_numeric(valid["mid_trend"], errors="coerce").dropna().tolist()[-60:]
    state_seed = {"state": _clean(last.get("market_state")), "since": _clean(last.get("state_since")),
                  "days": int(_clean(last.get("state_days")) or 0), "prev": _clean(last.get("state_prev")),
                  "mids": mids, "bear_low": _clean(last.get("bear_low")), "bear_lock": _clean(last.get("bear_lock"))}
    return level_seed, state_seed


def missing_sessions(data: Data, asof: pd.Timestamp, days: int = 6) -> list[str]:
    """最近几个交易日里，Yahoo 日线有没有漏掉整天。哪些是交易日以 Cboe 的 VIX 历史为准（临时休市也不会误报）。

    标普或任一指数、ETF 缺，或一成以上的成分股缺，就写一条。均线和近 20 日变化会跟着错，所以算"不完整"。
    """
    vix = data.cboe.get("VIX")
    if vix is None or not len(vix):
        return []
    out = []
    for d in [d for d in vix.index[vix.index <= asof][-days:] if d < asof]:
        idx = sorted(t for t, df in data.prices.items() if len(df) and df.index[0] < d and d not in df.index)
        mem = [t for t, df in data.constituents.items() if len(df) and df.index[0] < d and d not in df.index]
        parts = []
        if idx:
            parts.append(f"{len(idx)} 个指数与 ETF（{'、'.join(idx[:4])}{'等' if len(idx) > 4 else ''}）")
        if len(mem) > 0.1 * max(len(data.constituents), 1):
            parts.append(f"{len(mem)} 只成分股")
        if parts:
            out.append(f"Yahoo 日线缺 {d.date()}：" + "、".join(parts))
    return out


def assess_run(log: sources.FetchLog, asof: pd.Timestamp, ind: dict, extra: dict, slot: str,
               expected: dt.date | None = None) -> tuple[list, list]:
    """本次运行是否完整。issues 非空表示不完整（同一时段的下一次定时会重跑）；warnings 只是提示。

    expected 是按交易日历应该更新到的日期。只拿各项数据和 asof 比不够：标普自己落后时 asof 跟着变旧，
    其余数据和它一比都"对得上"，会误判成完整（2026-12-16 06:47）。
    """
    a = str(asof.date())
    issues, warnings = [], []
    if expected is not None and a < str(expected):
        issues.append(f"数据只更新到 {a}，应到 {expected}")
    for e in log.entries:
        if e["ok"] and e["source"].startswith(FILL_SOURCE):
            warnings.append(f"{e['source'].split('：')[-1]}：Yahoo 这次给的日线偏旧或缺天，{e['detail']}")
        if e["ok"] and e["source"] == CARRY_SOURCE:
            warnings.append(f"{CARRY_SOURCE}：{e['detail']}")
        if e["ok"]:
            continue
        (issues if e["source"].startswith(CORE_PREFIXES) else warnings).append(f"数据源失败：{e['source']}（{e['detail'][:80]}）")
    # VIX 与 VIX3M 分开看：以前看的是两者比值的日期，VIX 没更新时会误报"VIX3M 只更新到……"
    for key, label in (("vix_date", "VIX"), ("vix3m_date", "VIX3M")):
        if extra.get(key) != a:
            issues.append(f"{label} 只更新到 {extra.get(key) or '无'}，不是 {a}")
    if (ind.get("br_above200") or {}).get("data_date") != a:
        issues.append(f"成分股宽度不是 {a} 的数据")
    # 用 Yahoo 日线的指标（指数、ETF 比值、行业 ETF）应当都是 asof 当天的；落后的逐个列出
    lagging = [(v["name"], v["data_date"]) for v in indicator_table(ind).values()
               if str(v.get("source") or "").startswith("Yahoo") and v.get("data_date") and v["data_date"] != a]
    if lagging:
        issues.append(f"{len(lagging)} 个用 Yahoo 日线的指标不是 {a} 的数据（"
                      + "、".join(f"{nm} {d}" for nm, d in lagging[:8]) + ("等" if len(lagging) > 8 else "") + "）")
    pcr_date = next((e["last_date"] for e in log.entries if e["source"] == "Cboe 认沽/认购比"), None)
    if pcr_date != a:
        (issues if slot == "evening" else warnings).append(f"Cboe 认沽/认购比只更新到 {pcr_date or '无'}，不是 {a}")
    return issues, warnings


def scored_indicators(table: dict) -> set:
    return {k for k, v in (table or {}).items() if v.get("score") is not None}


def regressed_indicators(prev_table: dict, new_table: dict) -> list[str]:
    """两次结果里都有分数、但这次的数据日期比上一次早的指标。"""
    out = []
    for k, p in (prev_table or {}).items():
        n = (new_table or {}).get(k) or {}
        if p.get("score") is None or n.get("score") is None:
            continue
        old_d, new_d = str(p.get("data_date") or ""), str(n.get("data_date") or "")
        if old_d and new_d and new_d < old_d:
            out.append(k)
    return sorted(out)


def _name_list(table: dict, keys: list[str], with_dates: dict | None = None, limit: int = 6) -> str:
    names = []
    for k in keys:
        nm = (table.get(k) or {}).get("name") or k
        if with_dates is not None:
            nm += f"（{(table.get(k) or {}).get('data_date')}→{(with_dates.get(k) or {}).get('data_date')}）"
        if nm not in names:              # 同名指标在不同读数里各有一个（例如 50 日线上方占比），只写一次
            names.append(nm)
    return "、".join(names[:limit]) + ("等" if len(names) > limit else "")


CARRY_SOURCE = "沿用上一次取到的值"
# 可以沿用的只限非核心数据源（不在 CORE_PREFIXES 里、取不到也不算不完整的那些）。核心数据（Yahoo 日线、成分股、
# FRED、Cboe VIX/SKEW）这次没取到时仍按 keep_previous_if_worse 保留上一次的完整结果，不拿旧值拼进不完整的新结果。
CARRY_SOURCES = ("AAII", "FINRA", "FactSet", "Shiller", "Cboe 每日期权统计", "道富")
# 跨数据日也可以沿用的指标：周度数据，上一次取到的那期调查在新的数据日仍是最新一期（数据日期照旧，过期照样作废）
CARRY_ACROSS_DAYS = {"s_aaii_spread": "weekly", "b_aaii_bear": "weekly"}


def carry_over_previous(asof: pd.Timestamp, ind: dict, extra: dict, log: sources.FetchLog) -> list[str]:
    """这次没算出来、但 latest.json 里上一次有分数的指标，在两种情况下沿用上一次的值：

    1. 同一数据日：只限 CARRY_SOURCES 里的非核心数据源（例如这次 AAII 没取到），上一次的值就是这一天能用的数据；
    2. 换了数据日：只限 CARRY_ACROSS_DAYS 里的周度指标，且那期数据离新的数据日不超过 MAX_AGE_DAYS。

    沿用时数据日期保持上一次的原样，不冒充新数据，过期规则照常生效；来源注明"沿用上一次取到的值"，
    并在采集日志里记一条提示。起因：2026-12-18 美东晚上的几次重跑已经拿到当天的 VIX，只因 AAII 没取到、
    少了 2 个指标，被"少了指标就保留上一次"挡掉，最后留下的是 VIX 停在前一天、标着不完整的那次结果。
    """
    import os as _os
    path = DATA / "latest.json"
    if _os.environ.get("NO_CARRY") == "1" or not path.exists():
        return []
    try:
        prev = json.loads(path.read_text())
    except ValueError:
        return []
    if prev.get("rules_version") not in SAME_SCORING:
        return []
    same_day = str(prev.get("asof") or "") == str(asof.date())
    carried = []
    for iid, p in (prev.get("indicators") or {}).items():
        if p.get("score") is None or (ind.get(iid) or {}).get("value") is not None or "fixed_score" in (ind.get(iid) or {}):
            continue
        d = str(p.get("data_date") or "")
        if not d:
            continue
        if not str(p.get("source") or "").startswith(CARRY_SOURCES):
            continue
        if not same_day:
            freq = CARRY_ACROSS_DAYS.get(iid)
            if freq is None or str(prev.get("asof") or "") > str(asof.date()):
                continue
            if (asof - pd.Timestamp(d)).days > MAX_AGE_DAYS[freq]:
                continue
        src = str(p.get("source") or "")
        e = {"value": p.get("value"), "data_date": d,
             "source": src if CARRY_SOURCE in src else f"{src}（{CARRY_SOURCE}）"}
        if p.get("fixed_score") is not None:
            e["fixed_score"] = p["fixed_score"]
        ind[iid] = e
        carried.append(iid)
    if carried:
        if any(i.startswith(("s_aaii", "b_aaii")) for i in carried) and "aaii" not in extra:
            pa = (prev.get("extra") or {}).get("aaii")
            if pa:
                extra["aaii"] = pa
        names = _name_list(prev.get("indicators") or {}, carried, limit=8)
        log.add(CARRY_SOURCE, True, f"{len(carried)} 个指标（{names}）这次没算出来，沿用上一次的值，数据日期不变",
                str(asof.date()))
    return carried


def keep_previous_if_worse(started, log, asof, ind) -> bool:
    """计分口径相同的规则版本下（SAME_SCORING），这次的结果比 latest.json 里已有的差，就保留上一次的结果。"差"指以下任何一种：

    1. 这次的数据日（asof）比已有结果早（例如 Yahoo 这次没给标普当天的日线）；
    2. 同一数据日，这次少了任何一个有分数的指标；
    3. 同一数据日，有指标这次的数据日期比上一次早（取到的是更旧的日线，但照样算了分）。

    2026-12-04 美东 20:22 的一次重跑，成分股宽度没取到（Yahoo 返回不全），把 19:51 那次完整得多的结果
    覆盖掉了，短期趋势覆盖率从 100% 掉到 65%。于是加了第 2 条。
    2026-12-07 美东 20:14 的一次重跑，Yahoo 只给了指数当天的日线，ETF 和 503 只成分股都停在 12-04，
    15 个指标退回 12-04 的数据但照样有分数，第 2 条拦不住，短期趋势从 48.9 变成 56.8，盘后报告用了这次结果。
    于是加了第 1、3 条。这两次都在美东 20:00–20:30 之间（盘后交易 20:00 结束之后不久），正是盘后报告读数的时候。

    保留时只把这次尝试记在 latest.json 的 run.last_attempt 里（should_run.py 据此控制重跑间隔），
    读数、历史表和逐日文件都不动。设环境变量 FORCE_WRITE=1 可以强制写入。
    """
    import os as _os
    if _os.environ.get("FORCE_WRITE") == "1":
        return False
    path = DATA / "latest.json"
    if not path.exists():
        return False
    try:
        prev = json.loads(path.read_text())
    except ValueError:
        return False
    if prev.get("rules_version") not in SAME_SCORING:
        return False
    prev_asof, new_asof = str(prev.get("asof") or ""), str(asof.date())
    detail: dict = {}
    if new_asof < prev_asof:
        reason = f"这次的数据只到 {new_asof}，比已有结果的 {prev_asof} 早，保留上一次的结果"
    elif new_asof == prev_asof:
        old_table, new_table = prev.get("indicators") or {}, indicator_table(ind)
        lost = sorted(scored_indicators(old_table) - scored_indicators(new_table))
        stale = regressed_indicators(old_table, new_table)
        if not lost and not stale:
            return False
        parts = []
        if lost:
            parts.append(f"少了 {len(lost)} 个指标（{_name_list(old_table, lost)}）")
        if stale:
            parts.append(f"有 {len(stale)} 个指标的数据日期比上一次早（{_name_list(old_table, stale, new_table)}）")
        reason = "这次" + "，".join(parts) + "，保留上一次的结果"
        detail = {"lost": lost, "stale": stale}
    else:
        return False
    prev.setdefault("run", {})["last_attempt"] = {
        "event": _os.environ.get("RUN_EVENT", "") or "manual", "slot": _os.environ.get("RUN_SLOT", "").strip(),
        "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "started_et": started.astimezone(ET).strftime("%Y-%m-%d %H:%M"),
        "kept_previous": True,
        "asof": new_asof,
        "reason": reason,
        **detail,
        "failed_sources": [e["source"] for e in log.entries if not e["ok"]],
    }
    path.write_text(json.dumps(json_safe(prev), ensure_ascii=False, indent=1, default=str, allow_nan=False))
    (DATA / "logs").mkdir(parents=True, exist_ok=True)
    (DATA / "logs" / "fetch_log_last_attempt.json").write_text(
        json.dumps(json_safe(log.entries), ensure_ascii=False, indent=1))
    print(f"[kept] asof {asof.date()}：{prev['run']['last_attempt']['reason']}", flush=True)
    return True


def main() -> int:
    started = now_utc()
    data, log = collect()
    # 观察数据（日元、CFTC）：只记录、不计分，失败只记提示，不影响本次是否完整
    observations = observe.build(log, session_cutoff(started))
    spx = data.close("^GSPC")
    if spx is None or len(spx) < 260:
        print("标普 500 数据不足，停止", flush=True)
        (DATA / "logs").mkdir(parents=True, exist_ok=True)
        (DATA / "logs" / "fetch_log.json").write_text(json.dumps(log.entries, ensure_ascii=False, indent=1))
        return 1

    hpath = DATA / "history" / "readings.csv"
    old = pd.read_csv(hpath, dtype={"date": str}) if hpath.exists() else None

    dates = list(spx.index[-BACKFILL_DAYS:])
    level_seed, state_seed = load_seeds(old, str(dates[0].date()))
    rows, daily = [], {}
    for asof in dates:
        ind, extra = compute(data, asof)
        if asof == dates[-1]:
            carry_over_previous(asof, ind, extra, log)
        readings = {k: compute_reading(k, ind) for k in READINGS}
        top, top_cov = top_risk_of(readings)
        trg = hard_triggers(extra)
        rows.append({"date": asof, "systemic_score": readings["systemic"]["score"],
                     "systemic_coverage": readings["systemic"]["coverage"], "triggers": trg})
        daily[asof] = (ind, extra, readings, top, trg, top_cov)
        print(f"[compute] {asof.date()} 短期 {readings['short_trend']['score']} 中期 {readings['mid_trend']['score']} "
              f"触发 {readings['top_trigger']['score']} 底部 {readings['bottom']['score']} "
              f"系统 {readings['systemic']['score']}", flush=True)
    rows = run_level_state(rows, level_seed)

    # ---- 同一数据日的结果不倒退 ----
    kept = keep_previous_if_worse(started, log, dates[-1], daily[dates[-1]][0])
    if kept:
        return 0

    # ---- 市场状态：逐日推算 ----
    state_days = []
    for r in rows:
        ind, extra, readings, top, trg, top_cov = daily[r["date"]]
        lv = (extra.get("key_levels") or {}).get("^GSPC") or {}
        state_days.append({
            "date": str(r["date"].date()),
            "mid": readings["mid_trend"]["score"], "mid_cov": readings["mid_trend"]["coverage"],
            "top": top, "top_cov": top_cov,
            "bottom": readings["bottom"]["score"], "bottom_cov": readings["bottom"]["coverage"],
            "level_rule": r["level_rule"], "close": lv.get("close"), "sma200": lv.get("sma200"),
            "slope": (ind.get("mt_spx200_slope20") or {}).get("value"),
            "above200": (ind.get("br_above200") or {}).get("value"),
            "hy3m_chg": (ind.get("cr_hy3m_chg") or {}).get("value"),
            "spx_dd": extra.get("spx_drawdown_pct"),
        })
    state_days = mstate.run_market_state(state_days, state_seed)

    # ---- 历史表 ----
    run_utc = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    hist_rows = []
    for r, sd in zip(rows, state_days):
        ind, extra, readings, top, trg, top_cov = daily[r["date"]]
        lv = (extra.get("key_levels") or {}).get("^GSPC") or {}
        hist_rows.append({
            "date": str(r["date"].date()), "live": 0,
            "short_trend": readings["short_trend"]["score"], "mid_trend": readings["mid_trend"]["score"],
            "top_fragility": readings["top_fragility"]["score"], "top_trigger": readings["top_trigger"]["score"],
            "top_risk": top, "bottom": readings["bottom"]["score"], "systemic": readings["systemic"]["score"],
            "level_raw": r["level_raw"], "level_rule": r["level_rule"], "downgrade_days": r["downgrade_days"],
            "hard_triggers": "；".join(t["rule"] for t in trg),
            "cov_short": readings["short_trend"]["coverage"], "cov_mid": readings["mid_trend"]["coverage"],
            "cov_trigger": readings["top_trigger"]["coverage"], "cov_bottom": readings["bottom"]["coverage"],
            "cov_systemic": readings["systemic"]["coverage"],
            "spx_close": extra.get("spx_close"), "vix": extra.get("vix_close"), "sigma_pct": extra.get("sigma_pct"),
            "hy_oas": extra.get("hy_oas"), "above200": (extra.get("breadth") or {}).get("above200"),
            # v0.3 起新增的列
            "cov_fragility": readings["top_fragility"]["coverage"],
            "downgrade_floor": r["downgrade_floor"],
            "market_state": sd["market_state"], "state_since": sd["state_since"], "state_days": sd["state_days"],
            "state_prev": sd["state_prev"], "state_event": sd["state_event"],
            "spx_open": lv.get("open"), "spx_o2c_pct": lv.get("open_to_close_pct"),
            "sigma_session_pct": extra.get("sigma_session_pct"),
            "rules_version": RULES_VERSION, "run_utc": run_utc,
            # v0.5 起新增的列：修断要记住的两个收盘价；R5 当天是否成立（1/0，下面算完再填）
            "bear_low": sd["bear_low"], "bear_lock": sd["bear_lock"], "r5_on": None,
        })
    hist_new = pd.DataFrame(hist_rows)
    last_date = hist_new["date"].iloc[-1]
    # 定时运行写下的最新一行记为实时记录；同一天之后的推送测试或手动运行会更新数值，但不抹掉这个标记
    is_schedule = os.environ.get("RUN_EVENT", "") == "schedule"
    if old is not None:
        old_live = old[old["live"] == 1]
        frozen = old_live[old_live["date"] != last_date]        # 日期已经往前走的实时记录不再改
        if is_schedule or (old_live["date"] == last_date).any():
            hist_new.loc[hist_new.index[-1], "live"] = 1
        merged = pd.concat([hist_new[~hist_new["date"].isin(frozen["date"])], frozen,
                            old[~old["date"].isin(hist_new["date"]) & (old["live"] == 0)]])
    else:
        if is_schedule:
            hist_new.loc[hist_new.index[-1], "live"] = 1
        merged = hist_new
    merged = merged.sort_values("date").drop_duplicates("date", keep="first")[list(hist_new.columns)]
    hpath.parent.mkdir(parents=True, exist_ok=True)
    merged.to_csv(hpath, index=False)

    # ---- 最新一日 ----
    last, last_state = rows[-1], state_days[-1]
    asof = last["date"]
    ind, extra, readings, top, trg, top_cov = daily[asof]
    last_trigger_dates = {}
    for r in rows:
        for t in r["triggers"]:
            last_trigger_dates[t["rule"]] = str(r["date"].date())
    last_event = next(({"date": sd["date"], "reason": sd["state_event"]} for sd in reversed(state_days)
                       if sd.get("state_event")), None)
    market_state = mstate.describe(last_state, last_event)
    slot = os.environ.get("RUN_SLOT", "").strip()
    issues, warnings = assess_run(log, asof, ind, extra, slot, expected_session(started))
    issues += missing_sessions(data, asof)
    finished = now_utc()
    out = {
        "rules_version": RULES_VERSION,
        "generated_utc": finished.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asof": str(asof.date()),
        "run": {
            "event": os.environ.get("RUN_EVENT", "") or "manual", "slot": slot,
            "started_utc": run_utc, "finished_utc": finished.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "started_et": started.astimezone(ET).strftime("%Y-%m-%d %H:%M"),
            "complete": not issues, "issues": issues, "warnings": warnings,
        },
        "note": ("所有读数、风险等级、市场状态和报告判定都由数据管线按评分规则计算，报告直接采用，不要手算。"
                 "status=manual 的指标（FINRA 融资余额）来自 data/manual/ 的人工录入。"
                 "ETF 资金流只含道富 SPDR 系列（见 extra.etf_flows），数据日通常比 asof 晚一个交易日更新。"
                 "position 是用户确认的仓位档位表查表结果，不是买卖建议。"
                 "回填历史（live=0）用的是当前已修订数据，非时点数据。"
                 "observations 是观察数据（日元、CFTC 资管机构持仓），只记录、不计分。"),
        "readings": readings,
        "top_risk": {"score": top, "fragility": readings["top_fragility"]["score"],
                     "trigger": readings["top_trigger"]["score"], "coverage": top_cov,
                     "label": judge.top_label(readings["top_fragility"]["score"], readings["top_trigger"]["score"]),
                     "note": "脆弱度或触发信号没有有效指标，顶部风险总分无法计算" if top is None else ""},
        "systemic_level": {
            "rule_level": last["level_rule"], "rule_level_name": LEVEL_NAMES.get(last["level_rule"] or "", None),
            "weighted_level": last["level_raw"], "computed_level": last["level_computed"],
            "downgrade_progress": f"{last['downgrade_days']}/{DOWNGRADE_DAYS}",
            "downgrade_to": last["downgrade_floor"],
            "downgrade_rule": (f"当日等级（加权分对应等级与硬触发要求等级中较高者）连续 {DOWNGRADE_DAYS} 个交易日低于规则等级，"
                               "期满后降到这段时间里出现过的最高当日等级；升级当天生效"),
            "hard_triggers_today": trg,
            "last_trigger_dates_in_window": last_trigger_dates,
            "window_start": str(rows[0]["date"].date()),
            "level_note": last.get("level_note", ""),
        },
        "hard_trigger_checks": hard_trigger_checks(extra),
        "market_state": market_state,
        # 旧字段名，内容与 market_state 相同，供旧版报告指令读取
        "provisional_state": {"state": market_state["state"],
                              "reasons": [x for x in [(last_event or {}).get("reason"), market_state.get("explain")] if x],
                              "note": "与 market_state 相同；状态由管线逐日推算，不再是临时判定"},
        "judgement": judge.build(readings, top, extra),
        "position": position.build(
            last["level_rule"], market_state["state"], readings.get("bottom"),
            rows[-2]["level_rule"] if len(rows) > 1 else None,
            state_days[-2]["market_state"] if len(state_days) > 1 else None),
        "sigma_pct": extra.get("sigma_pct"),
        "key_levels": extra.get("key_levels"),
        "breadth": extra.get("breadth"),
        "extra": {k: v for k, v in extra.items() if k not in ("key_levels", "breadth")},
        "observations": observations,
        "indicators": indicator_table(ind),
        "history_tail": json.loads(merged.tail(15).to_json(orient="records", force_ascii=False)),
        "fetch_log": log.entries,
    }
    # ---- R5 下跌确认提示：从刚写好的历史表推算，只作提示，不改变上面的任何结果 ----
    out["r5"], r5_on = r5.section(DATA, out)
    frozen_dates = set(frozen["date"]) if old is not None else set()
    fill = merged["date"].isin(r5_on) & ~merged["date"].isin(frozen_dates) & merged["date"].isin(hist_new["date"])
    merged["r5_on"] = pd.Series([None if pd.isna(v) else int(float(v)) for v in merged["r5_on"]],
                                index=merged.index, dtype=object)
    merged.loc[fill, "r5_on"] = [int(r5_on[d]) for d in merged.loc[fill, "date"]]
    merged.to_csv(hpath, index=False)
    out["history_tail"] = json.loads(merged.tail(15).to_json(orient="records", force_ascii=False))

    (DATA / "daily").mkdir(parents=True, exist_ok=True)
    text = json.dumps(json_safe(out), ensure_ascii=False, indent=1, default=str, allow_nan=False)
    (DATA / "latest.json").write_text(text)
    (DATA / "daily" / f"{asof.date()}.json").write_text(text)
    (DATA / "logs").mkdir(parents=True, exist_ok=True)
    (DATA / "logs" / "fetch_log.json").write_text(json.dumps(json_safe(log.entries), ensure_ascii=False, indent=1))
    fetched = [e for e in log.entries if e["source"] != CARRY_SOURCE and not e["source"].startswith(FILL_SOURCE)]
    ok = sum(1 for e in fetched if e["ok"])
    print(f"[done] asof {asof.date()}；采集 {ok}/{len(fetched)} 成功；{'完整' if not issues else '不完整：' + '；'.join(issues)}；"
          f"规则等级 {last['level_rule']}；市场状态 {market_state['state']}；仓位上限 {out['position'].get('exposure_cap_pct')}%；"
          f"R5 {out['r5']['status']}；"
          f"短期 {readings['short_trend']['score']} 中期 {readings['mid_trend']['score']} 系统 {readings['systemic']['score']}",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

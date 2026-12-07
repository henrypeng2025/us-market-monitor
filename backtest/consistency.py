"""第一组最后一项：回测重算的读数和每日管线同一天的读数对比（2026 年 6 月以来）。

每日管线的记录在公开仓库里（data/history/readings.csv 和 data/daily/*.json），在用户电脑上直接下载。
只输出汇总：每个读数比了多少天、平均差多少、差 2 分以内的占比、差得最多的日期；逐个指标的对比只在有
每日快照的日子做。由 Norgate 宽度算出的指标不列数值，只说差没差。
"""
from __future__ import annotations

import io

import numpy as np
import pandas as pd

from monitor import sources

RAW = "https://raw.githubusercontent.com/henrypeng2025/us-market-monitor/main/"
API = "https://api.github.com/repos/henrypeng2025/us-market-monitor/contents/data/daily"
NORGATE_DERIVED = {"br_above20", "br_above50", "br_above200", "b_above50", "br_nhnl", "d_breadth_div",
                   "b_div_breadth", "b_thrust50", "b_zweig"}
LIVE_COLS = {"short_trend": ("short_trend", "cov_short"), "mid_trend": ("mid_trend", "cov_mid"),
             "top_trigger": ("top_trigger", "cov_trigger"), "bottom": ("bottom", "cov_bottom"),
             "systemic": ("systemic", "cov_systemic"), "top_fragility": ("top_fragility", "cov_fragility")}
REASONS = ("回测按公布日期入账、会被修订的序列用首次公布值，管线用当天取到的最新数值；"
           "回测没有 FactSet 和 FINRA 的历史，脆弱度、盈利相关指标在回测里是缺失；"
           "宽度：管线用当时的 503 只成分股、Yahoo 价格，回测用 Norgate 的历史成分股和复权价；"
           "市场状态有记忆：管线从 2026 年 6 月才开始算，回测从 1990 年算起，两边的起点不同。")


def fetch_live(log=None) -> tuple[pd.DataFrame | None, dict]:
    try:
        r = sources._get(RAW + "data/history/readings.csv", timeout=60)
        live = pd.read_csv(io.StringIO(r.text), parse_dates=["date"]).set_index("date")
    except Exception as e:  # noqa: BLE001
        if log:
            log.add("每日管线记录", False, repr(e)[:200])
        return None, {}
    daily = {}
    try:
        r = sources._get(API, timeout=60)
        for f in r.json():
            name = f.get("name", "")
            if name.endswith(".json"):
                j = sources._get(RAW + "data/daily/" + name, timeout=60).json()
                daily[pd.Timestamp(name[:-5])] = j.get("indicators") or {}
    except Exception as e:  # noqa: BLE001
        if log:
            log.add("每日管线快照", False, repr(e)[:200])
    if log:
        log.add("每日管线记录", True, f"{len(live)} 天，快照 {len(daily)} 天", str(live.index[-1].date()) if len(live) else None)
    return live, daily


def compare(df: pd.DataFrame, cap, live: pd.DataFrame | None, daily: dict) -> dict:
    if live is None or live.empty:
        return {"note": "没有取到每日管线的记录"}
    out = {"reasons": REASONS, "readings": {}, "indicators": [], "level": {}, "state": {}}
    common = live.index.intersection(df.index)
    out["days"] = len(common)
    if not len(common):
        return out | {"note": "日期没有重叠"}
    for k, (lc, _cc) in LIVE_COLS.items():
        if lc not in live.columns:
            continue
        a = pd.to_numeric(live.loc[common, lc], errors="coerce")
        b = df.loc[common, k].astype(float)
        both = a.notna() & b.notna()
        if not both.any():
            out["readings"][k] = {"days": 0, "live_only": int((a.notna() & b.isna()).sum())}
            continue
        d = (a - b)[both].abs()
        out["readings"][k] = {"days": int(both.sum()), "mean_abs_diff": round(float(d.mean()), 2),
                              "within2_pct": round(float((d <= 2).mean() * 100), 1),
                              "max_abs_diff": round(float(d.max()), 1), "max_date": str(d.idxmax().date()),
                              "live_only": int((a.notna() & b.isna()).sum())}
    if "level_rule" in live.columns:
        a, b = live.loc[common, "level_rule"].astype(str), df.loc[common, "level_rule"].astype(str)
        out["level"] = {"days": len(common), "same_pct": round(float((a == b).mean() * 100), 1)}
    if "market_state" in live.columns:
        a, b = live.loc[common, "market_state"].astype(str), df.loc[common, "market_state"].astype(str)
        out["state"] = {"days": len(common), "same_pct": round(float((a == b).mean() * 100), 1)}
    for d, ind in sorted(daily.items()):
        if d not in cap.S.index:
            continue
        for iid, e in ind.items():
            if iid not in cap.S.columns:
                continue
            ls = e.get("score")
            bs = cap.S.at[d, iid]
            lmiss, bmiss = ls is None, pd.isna(bs)
            if lmiss and bmiss:
                continue
            diff = None if (lmiss or bmiss) else abs(float(ls) - float(bs))
            if lmiss or bmiss or diff > 5:
                row = {"date": str(d.date()), "id": iid, "name": e.get("name"),
                       "live": "缺" if lmiss else "有", "backtest": "缺" if bmiss else "有"}
                if iid not in NORGATE_DERIVED and diff is not None:
                    row.update(live_score=round(float(ls), 1), backtest_score=round(float(bs), 1),
                               live_data_date=e.get("data_date"))
                elif diff is not None:
                    row["note"] = "由 Norgate 宽度算出，不列数值；差超过 5 分"
                out["indicators"].append(row)
    return out

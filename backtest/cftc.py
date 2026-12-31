"""CFTC 资管机构持仓的新算法（设计说明书第 12 节，2026-12-25 用户同意，第 9 次运行之前写定）。

旧算法：净多头 ÷ 当天总持仓。季度换月时新旧两个合约的持仓叠在一起，总持仓冲高，占比被动下降，换月后又回来。
新算法：净多头 ÷ 近 13 周总持仓的中位数，同时保留净多头合约数。
另外用 2006 年以来的全部数据核实，是不是每次季度换月都这样。全部是 CFTC 公开数据，和 Norgate 无关。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MEDIAN_WEEKS = 13
SPIKE = 0.10                 # 总持仓比平时高 10% 以上，记为换月冲高
AVAIL_DAYS = 3               # 报告日后第 3 天公布


def weekly(df: pd.DataFrame) -> pd.DataFrame:
    """每周留最后一份（CFTC 从 2026-12-16 起每周发两次）。df 要有 date、long、short、oi 四列。"""
    d = df.sort_values("date").copy()
    d["wk"] = pd.DatetimeIndex(d["date"]).to_period("W-SAT")
    return d.groupby("wk", as_index=False).last().drop(columns="wk").reset_index(drop=True)


def ratios(df: pd.DataFrame) -> pd.DataFrame:
    """每周：net（净多头合约数）、old（÷ 当天总持仓）、new（÷ 近 13 周总持仓中位数），单位 %；avail 为公布日。"""
    w = weekly(df)
    net = w["long"] - w["short"]
    med = w["oi"].rolling(MEDIAN_WEEKS, min_periods=MEDIAN_WEEKS).median()
    return pd.DataFrame({"date": w["date"], "avail": pd.DatetimeIndex(w["date"]) + pd.Timedelta(days=AVAIL_DAYS),
                         "net": net, "oi": w["oi"], "old": net / w["oi"] * 100, "new": net / med * 100})


def series(df: pd.DataFrame | None, kind: str = "new") -> pd.Series | None:
    if df is None or not len(df):
        return None
    r = ratios(df)
    return pd.Series(r[kind].to_numpy(float), index=pd.DatetimeIndex(r["avail"])).dropna()


def third_fridays(start, end) -> list[pd.Timestamp]:
    out = []
    for m in pd.date_range(pd.Timestamp(start).replace(day=1), end, freq="MS"):
        if m.month in (3, 6, 9, 12):
            out.append(m + pd.Timedelta(days=(4 - m.dayofweek) % 7 + 14))
    return out


def roll_check(df: pd.DataFrame | None) -> dict:
    """逐次季度换月：到期前 10 天内总持仓的最高值，比前后平时（前 3–6 周、后 2–5 周的中位数）高多少；
    旧占比、新占比、净多头合约数在同一周相对平时变了多少。"""
    if df is None or not len(df):
        return {"note": "没有 CFTC 数据"}
    r = ratios(df)
    d = pd.DatetimeIndex(r["date"])
    rows = []
    for f in third_fridays(d[0] + pd.Timedelta(weeks=MEDIAN_WEEKS + 6), d[-1]):
        roll = r[(d <= f) & (d > f - pd.Timedelta(days=10))]
        near = r[((d <= f - pd.Timedelta(weeks=3)) & (d > f - pd.Timedelta(weeks=7)))
                 | ((d >= f + pd.Timedelta(weeks=2)) & (d < f + pd.Timedelta(weeks=6)))]
        if not len(roll) or len(near) < 4 or d[-1] < f + pd.Timedelta(weeks=2):
            continue
        x, b = roll.loc[roll["oi"].idxmax()], near[["oi", "old", "new", "net"]].median()
        if not np.isfinite(x["new"]) or b["oi"] <= 0:
            continue
        rows.append({"expiry": f, "oi": x["oi"] / b["oi"] - 1, "old": x["old"] - b["old"], "new": x["new"] - b["new"],
                     "net": x["net"] / b["net"] - 1 if b["net"] else np.nan})
    if not rows:
        return {"note": "没有可核对的换月"}
    q = pd.DataFrame(rows)
    sp = q[q["oi"] >= SPIKE]
    md = lambda s: None if not len(s.dropna()) else round(float(s.median()), 2)  # noqa: E731
    return {"from": str(q["expiry"].iloc[0].date()), "to": str(q["expiry"].iloc[-1].date()), "rolls": len(q),
            "spikes": int(len(sp)), "spike_pct": round(len(sp) / len(q) * 100, 1),
            "median_oi_rise_pct": round(float(q["oi"].median()) * 100, 1),
            "median_old_change_pp": md(q["old"]), "median_new_change_pp": md(q["new"]),
            "old_drop_share_pct": round(float((q["old"] < 0).mean()) * 100, 1),
            "median_abs_old_pp": md(q["old"].abs()), "median_abs_new_pp": md(q["new"].abs()),
            "median_net_change_pct": round(float(q["net"].median()) * 100, 1),
            "recent": [{"expiry": str(x["expiry"].date()), "oi_rise_pct": round(x["oi"] * 100, 1), "old_pp": round(x["old"], 1),
                        "new_pp": round(x["new"], 1)} for _i, x in q.tail(8).iterrows()]}


def summary(df: pd.DataFrame | None) -> dict:
    """最新一周的新旧占比和净多头合约数，加换月核对。"""
    if df is None or not len(df):
        return {"note": "没有 CFTC 数据"}
    r = ratios(df).dropna()
    x = r.iloc[-1]
    return {"weeks": int(len(r)), "from": str(r["date"].iloc[0].date()), "last_date": str(x["date"].date()),
            "net_contracts": int(x["net"]), "old_pct": round(float(x["old"]), 1), "new_pct": round(float(x["new"]), 1),
            "roll": roll_check(df)}

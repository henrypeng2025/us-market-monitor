"""第十组（设计说明书第 12.1 节，2026-12-08 写定，第 6 次运行之前）：市场状态改法和新仓位表。

一、市场状态的候选改法：熊市出口 X0（现行）/ XB / XC × 熊市入口 E0（现行）/ E1 / E2，共 9 种，X0 + E0 = 现行。
二、过关标准（四条都要满足；2008 年以后用正式版，2008 年以前用代理版；第 1、2、4 条两个版本分别都要满足）：
    1. 熊市的日子里，标普离 52 周高点不到 3% 的占比不超过 10%；
    2. 标普创 52 周收盘新高的日子，判为熊市的不超过 1%；
    3. 跌 20% 以上的四次大跌（2000–02、2007–09、2020、2022）里至少三次在最低点之前判出熊市，
       而且 2000–02 判熊比现行早（这一次用代理版，其余三次用正式版）；
    4. 平均每年状态切换不超过 3 次。
    选法：过关的组合里，选"判熊以后标普还跌了多少"的中位数最大的（正式版 2008 年以后），一样时选切换少的。
    一个都不过关就不改；为了第二部分还能比较，取同一指标最好的组合，标明"没有过关，只作参考"。
三、新仓位表的代价：六种做法 + 买入持有 + 只看 200 日线，只看代价，不按夏普取舍。

只输出汇总统计；逐段列出的熊市只写日期和标普自己的涨跌。
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import group9 as G9
from . import metrics as M
from . import recombine as rc
from .groups import CRISES

EXITS = {"X0": "A", "XB": "B", "XC": "C2"}
ENTRIES = ("E0", "E1", "E2")
EXIT_NAMES = {"X0": "现行：底部形成不低于 60",
              "XB": "另加：标普连续 20 个交易日收在上升的 200 日线之上",
              "XC": "另加：中期趋势连续 20 个交易日不低于 50，且标普收在 200 日线之上"}
ENTRY_NAMES = {"E0": "现行：中期趋势、200 日线、宽度、系统性风险或信用利差全部满足",
               "E1": "另加：标普连续 20 个交易日收在下降的 200 日线之下",
               "E2": "另加：标普距 52 周最高收盘跌了 20% 以上，且收在 200 日线之下"}
NEAR_HIGH_MAX = 10.0        # 第 1 条：熊市日离高点 < 3% 的占比上限（%）
NEW_HIGH_BEAR_MAX = 1.0     # 第 2 条：新高日判为熊市的占比上限（%）
DEEP = ("互联网泡沫破裂", "金融危机", "新冠疫情", "加息熊市")   # 第 3 条：跌 20% 以上的四次
DEEP_PROXY = "互联网泡沫破裂"                                   # 这一次用代理版
DEEP_NEED = 3
SWITCH_MAX = 3.0            # 第 4 条：每年切换上限
OFFICIAL_FROM = "2008-01-01"
TABLE = rc.NEW_TABLE_20261208
R5_CAPS = (0.6, 0.4)
POS_PERIODS = {"1993 年起": ("1993-02-01", None), "2008–2016": ("2008-01-01", "2016-12-31"),
               "2017 年以后": ("2017-01-01", None)}


def combos():
    return [(x, e) for x in EXITS for e in ENTRIES]


def scheme(x: str, e: str, table: bool = False) -> rc.Scheme:
    return rc.Scheme(name=f"{x}+{e}", bear_exit=EXITS[x], bear_entry=e, cap_table=TABLE if table else None)


def _p(x, n=2):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x) * 100, n)


# ------------------------------------------------------------------ 描述准不准
def bear_periods(st: pd.Series, spx: pd.Series, dd_now: pd.Series) -> list[dict]:
    """逐段熊市：开始、结束、判熊时已跌多少、之后还跌多少、最低点后多少个交易日退出、退出时离低点涨了多少。"""
    out = []
    bear = (st == "熊市").to_numpy()
    idx = st.index
    i, n = 0, len(st)
    px = spx.reindex(idx)
    while i < n:
        if not bear[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and bear[j + 1]:
            j += 1
        seg = px.iloc[i:j + 1]
        start_px = px.iloc[i]
        ended = j + 1 < n
        tr = seg.idxmin() if seg.notna().any() else None
        row = {"start": str(idx[i].date()), "end": str(idx[j + 1].date()) if ended else None, "days": j - i + 1,
               "dd_at_start_pct": _p(dd_now.get(idx[i], np.nan)),
               "further_fall_pct": _p(seg.min() / start_px - 1) if tr is not None and start_px else None,
               "trough": str(tr.date()) if tr is not None else None}
        if ended and tr is not None:
            k = idx.get_loc(tr)
            row["exit_after_trough_days"] = (j + 1) - k
            row["rise_at_exit_pct"] = _p(px.iloc[j + 1] / seg.min() - 1)
        out.append(row)
        i = j + 1
    return out


def describe(df: pd.DataFrame, c: M.Ctx, start=None, end=None) -> dict:
    st = df["market_state"].fillna("未定")
    known = st != "未定"
    if not known.any():
        return {"note": "没有判出过市场状态"}
    first = st.index[known.to_numpy().argmax()]
    a = max(first, pd.Timestamp(start)) if start else first
    st = st[(st.index >= a) & ((st.index <= pd.Timestamp(end)) if end else True)]
    if len(st) < 252:
        return {"note": "判出市场状态的日子不足一年"}
    dd = c.dd_now.reindex(st.index)
    bear = st == "熊市"
    new_high = dd <= 1e-9
    years = len(st) / 252
    changes = int((st != st.shift()).sum() - 1)
    per = bear_periods(st, c.spx, c.dd_now)
    falls = [p["further_fall_pct"] for p in per if p["further_fall_pct"] is not None]
    return {"from": str(st.index[0].date()), "days": len(st), "bear_days": int(bear.sum()),
            "bear_near_high_pct": _p(((dd <= 0.03) & bear).sum() / bear.sum()) if bear.any() else 0.0,
            "new_high_bear_pct": _p((bear & new_high).sum() / new_high.sum()) if new_high.any() else 0.0,
            "new_high_bull_pct": _p(((st == "牛市") & new_high).sum() / new_high.sum()) if new_high.any() else None,
            "changes_per_year": round(changes / years, 2),
            "bear_periods": len(per), "bear_max_run": max((p["days"] for p in per), default=0),
            "median_further_fall_pct": round(float(np.median(falls)), 2) if falls else None,
            "false_bears": sum(1 for f in falls if f > -5.0),
            "periods": per}


def crisis_window(name: str, c: M.Ctx):
    a, b = next((pd.Timestamp(x), pd.Timestamp(y)) for n, x, y in CRISES if n == name)
    close = c.spx
    w = close[(close.index >= a - pd.Timedelta(days=45)) & (close.index <= b)]
    if len(w) < 10:
        return None
    peak = w.idxmax()
    w2 = close[(close.index >= peak) & (close.index <= b + pd.Timedelta(days=30))]
    return peak, w2.idxmin()


def deep_check(df: pd.DataFrame, name: str, c: M.Ctx) -> dict:
    win = crisis_window(name, c)
    if win is None or win[0] < df.index[0]:
        return {"name": name, "note": "回测区间之外", "bear_before_trough": False, "first_bear_day": None,
                "state_known": False}
    peak, trough = win
    st = df["market_state"].fillna("未定")
    w = st[(st.index >= peak) & (st.index < trough)]
    hit = w[w == "熊市"]
    first = None
    if len(hit):
        first = int(st.index.get_loc(hit.index[0]) - st.index.get_loc(peak))
    known = bool((w != "未定").any())
    return {"name": name, "peak": str(peak.date()), "trough": str(trough.date()),
            "bear_before_trough": bool(len(hit)), "first_bear_day": first, "state_known": known}


def judge(rows: list[dict], has_proxy: bool) -> None:
    """按写定的四条逐个组合判过关，原地写入 rows。"""
    cur = next(r for r in rows if r["code"] == "X0+E0")
    cur2000 = (cur.get("deep") or {}).get(DEEP_PROXY, {}).get("first_bear_day")
    for r in rows:
        o, p = r["official"], r.get("proxy") or {}
        vers = [o] + ([p] if has_proxy else [])

        def ok(f):
            return all(v.get("note") is None and f(v) for v in vers)

        c1 = ok(lambda v: v["bear_near_high_pct"] <= NEAR_HIGH_MAX)
        c2 = ok(lambda v: v["new_high_bear_pct"] <= NEW_HIGH_BEAR_MAX)
        c4 = ok(lambda v: v["changes_per_year"] <= SWITCH_MAX)
        deep = r.get("deep") or {}
        n_hit = sum(1 for k in DEEP if (deep.get(k) or {}).get("bear_before_trough"))
        f2000 = (deep.get(DEEP_PROXY) or {}).get("first_bear_day")
        earlier = f2000 is not None and (cur2000 is None or f2000 < cur2000)
        if r["code"] == "X0+E0":
            earlier = False
        c3 = n_hit >= DEEP_NEED and earlier and has_proxy
        r["checks"] = {"c1": c1, "c2": c2, "c3": c3, "c4": c4, "deep_hits": n_hit, "earlier_2000": earlier}
        r["passed"] = all((c1, c2, c3, c4))


def choose(rows: list[dict]) -> tuple[dict | None, bool]:
    """返回 (选中的组合, 是否过关)。"判熊以后还跌了多少"是负数，跌得越多越负，所以取最小的中位数。"""
    passed = [r for r in rows if r.get("passed")]
    if passed:
        return min(passed, key=lambda r: (r["official"].get("median_further_fall_pct") or 0.0,
                                          r["official"].get("changes_per_year") or 99)), True
    others = [r for r in rows if r["code"] != "X0+E0" and r["official"].get("median_further_fall_pct") is not None]
    if not others:
        return None, False
    return min(others, key=lambda r: (r["official"]["median_further_fall_pct"], r["official"]["changes_per_year"])), False


# ------------------------------------------------------------------ 仓位的代价
def _exp(df) -> pd.Series:
    return (pd.to_numeric(df["exposure"], errors="coerce") / 100).fillna(1.0)


def r5_path(cap, base: pd.DataFrame, c: M.Ctx, level: float) -> pd.Series:
    inp = G9.signal_inputs(base, cap, c)
    entry, extra = inp["R5"]
    e, _a, _b = G9.exposure_path(entry, extra, inp["px"], inp["sma50"], inp["b60"], level, "A")
    return pd.Series(e, index=base.index)


def positions(cap, base: pd.DataFrame, c: M.Ctx, chosen: tuple[str, str] | None) -> dict:
    variants = {"1 现行档位表 + 现行市场状态": _exp(base),
                "2 新表 + 现行市场状态": _exp(rc.apply(cap, rc.Scheme(cap_table=TABLE)))}
    if chosen:
        x, e = chosen
        variants["3 现行档位表 + 选中的市场状态"] = _exp(rc.apply(cap, scheme(x, e)))
        e4 = _exp(rc.apply(cap, scheme(x, e, table=True)))
        variants["4 新表 + 选中的市场状态（2026-12-08 定的做法）"] = e4
        for lv in R5_CAPS:
            r5 = r5_path(cap, base, c, lv)
            # 只在 R5 报警期间取较严的一个；不报警时照第 4 种（包括融资到 110%）
            variants[f"{4 + R5_CAPS.index(lv) + 1} 第 4 种 + R5 确认后降到 {int(lv * 100)}%"] = \
                e4.where(r5 >= 1 - 1e-9, np.minimum(e4, r5))
    sma = c.spx.rolling(200, min_periods=200).mean().reindex(base.index)
    px = c.spx.reindex(base.index)
    variants["对照：只看 200 日线"] = (px > sma).astype(float).where(sma.notna(), 1.0)
    variants["对照：买入持有"] = pd.Series(1.0, index=base.index)
    bh = M.tier_returns(pd.DataFrame({"exposure": 100.0}, index=base.index), c)
    out = []
    for name, ex in variants.items():
        ret = M.tier_returns(pd.DataFrame({"exposure": ex * 100}, index=base.index), c)
        row = {"name": name}
        for tag, (a, b) in POS_PERIODS.items():
            pf = M.perf(ret, c.rf, a, b, exposure=ex)
            cut = M._cut(ex, a, b)
            pf["margin_days_pct"] = _p((cut > 1 + 1e-9).mean()) if len(cut) else None
            row[tag] = pf
        row["crises"] = G9.crisis_rows(ret, bh, "1993-02-01")
        out.append(row)
    return {"rows": out}


# ------------------------------------------------------------------ 总流程
def run(cap, base: pd.DataFrame, c: M.Ctx, pcap=None, pbase=None) -> dict:
    t0 = time.time()
    has_proxy = pcap is not None and pbase is not None
    rows = []
    for x, e in combos():
        sch = scheme(x, e)
        df = base if (x, e) == ("X0", "E0") else rc.apply(cap, sch)
        desc = describe(df, c, start=OFFICIAL_FROM)
        r = {"code": f"{x}+{e}", "exit": x, "entry": e, "official_periods": desc.pop("periods", None),
             "official": desc}
        deep = {k: deep_check(df, k, c) for k in DEEP if k != DEEP_PROXY}
        if has_proxy:
            pdf = pbase if (x, e) == ("X0", "E0") else rc.apply(pcap, sch)
            pdesc = describe(pdf, c)
            r["proxy_periods"] = pdesc.pop("periods", None)
            r["proxy"] = pdesc
            deep[DEEP_PROXY] = deep_check(pdf, DEEP_PROXY, c)
        r["deep"] = deep
        rows.append(r)
    judge(rows, has_proxy)
    best, passed = choose(rows)
    for r in rows:
        if best is None or r["code"] not in (best["code"], "X0+E0"):
            r.pop("official_periods", None)
            r.pop("proxy_periods", None)
    res = {"definition": {"exits": EXIT_NAMES, "entries": ENTRY_NAMES, "near_high_max": NEAR_HIGH_MAX,
                          "new_high_bear_max": NEW_HIGH_BEAR_MAX, "deep": list(DEEP), "deep_need": DEEP_NEED,
                          "switch_max": SWITCH_MAX, "table": TABLE, "has_proxy": has_proxy},
           "rows": rows, "chosen": best["code"] if best else None, "chosen_passed": passed}
    chosen = (best["exit"], best["entry"]) if best else None
    res["positions"] = {"official": positions(cap, base, c, chosen)}
    if has_proxy:
        res["positions"]["proxy"] = positions(pcap, pbase, c, chosen)
    res["seconds"] = round(time.time() - t0, 1)
    return res

"""第十一组（设计说明书第 12.1 节，2026-12-08 写定，第 7 次运行之前，你当天确认）：修正后复核。

一、只比两种方案（都加"修断"），另列不修的现行规则只作参考：
    现行规则加修断；XC+E2 加修断（熊市出口另加"中期趋势连续 20 个交易日不低于 50，且标普收在 200 日线之上"，
    熊市入口另加"标普距 52 周最高收盘跌了 20% 以上，且收在 200 日线之下"）。
    修断：1. 熊市至少保持 20 个交易日，这期间不看出熊信号；
          2. 熊市结束以后，标普创出 52 周收盘新高之前，只有收盘跌破这段熊市里的最低收盘，才重新判熊市。
二、过关标准（第 1–3 条和第十组相同，正式版、代理版的用法也相同）：
    1. 熊市日离 52 周高点不到 3% 的占比不超过 10%；2. 新高日判为熊市不超过 1%；
    3. 四次大跌至少三次在最低点之前判熊，而且 2000–02 判熊比现行早；
    4. 修断生效：两个版本都没有一天一断、没有不满 20 个交易日就结束的熊市、没有"没跌破前低、没创新高就判回熊市"。
    切换次数只列出来，不设门槛。
三、结果怎么用：XC+E2 加修断四条都过 → 第一期过关后经你同意写进每日管线；没过 → 入口、出口保持现行，
    现行规则加修断只要第 1、2 条不变差、四次大跌判熊的日子不变晚，也经你同意写进管线。
四、仓位的代价：六种做法 + 买入持有 + 只看 200 日线，只看代价，不按夏普取舍。

只输出汇总统计；逐段列出的熊市只写日期和标普自己的涨跌。
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import group10 as G10
from . import metrics as M
from . import recombine as rc

# (代号, 名称, 出口, 入口, 修断)
SCHEMES = (("X0+E0", "现行规则（不修，只作参考）", "A", "E0", False),
           ("X0+E0+修断", "现行规则加修断", "A", "E0", True),
           ("XC+E2+修断", "XC+E2 加修断", "C2", "E2", True))
CUR, CUR_FIX, NEW = (s[0] for s in SCHEMES)
NAMES = {s[0]: s[1] for s in SCHEMES}
FIX_NAMES = ["熊市至少保持 20 个交易日，这期间不看出熊信号",
             "熊市结束以后，标普创出 52 周收盘新高之前，只有收盘跌破这段熊市里的最低收盘，才重新判熊市"]
MIN_BEAR = rc.MIN_BEAR_DAYS
STATES = ("牛市", "熊市", "震荡", "趋势转换")


def scheme(code: str, table: bool = False) -> rc.Scheme:
    _c, _n, x, e, fix = next(s for s in SCHEMES if s[0] == code)
    return rc.Scheme(name=code, bear_exit=x, bear_entry=e, bear_fix=fix, cap_table=G10.TABLE if table else None)


# ------------------------------------------------------------------ 修断是否生效、每段状态维持多久
def _cut(df: pd.DataFrame, start=None, end=None) -> pd.Series | None:
    st = df["market_state"].fillna("未定")
    known = st != "未定"
    if not known.any():
        return None
    first = st.index[known.to_numpy().argmax()]
    a = max(first, pd.Timestamp(start)) if start else first
    return st[(st.index >= a) & ((st.index <= pd.Timestamp(end)) if end else True)]


def fix_checks(st: pd.Series, spx: pd.Series, dd_now: pd.Series) -> dict:
    """修断是否生效：一天一断、不满 20 个交易日就结束的熊市、没跌破前低也没创新高就判回熊市，各有几次。

    "一天一断"按第 6 次运行发现的毛病算：退出熊市的第二天又判回熊市，而中间没有跌破前低、没有创新高。
    跌破前低第二天就判回的是规则允许的，另列次数（reentry_next_day_all）。
    "这段熊市的最低收盘"含退出熊市那天的收盘（底部信号常在创新低那天出现，不算进去的话第二天就会解锁）。
    st 为一段连续的市场状态；dd_now 为距 52 周最高收盘的回撤（小数，新高为 0）。
    区间第一天就已经是熊市的那一段（开始日不在区间里），不算"不满 20 天"。
    """
    bear = (st == "熊市").to_numpy()
    px = spx.reindex(st.index).to_numpy(dtype=float)
    dd = dd_now.reindex(st.index).to_numpy(dtype=float)
    segs, i, n = [], 0, len(st)
    while i < n:
        if not bear[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and bear[j + 1]:
            j += 1
        segs.append((i, j))
        i = j + 1
    one_day = next_day_all = short = bad = 0
    short_list, bad_list = [], []
    for k, (a, b) in enumerate(segs):
        ended = b + 1 < n
        if ended and a > 0 and (b - a + 1) < MIN_BEAR:
            short += 1
            short_list.append(str(st.index[a].date()))
        if k == 0:
            continue
        pa, pb = segs[k - 1]
        gap = a - (pb + 1)                      # 两段熊市之间不是熊市的交易日数（含退出那天）
        low = np.nanmin(px[pa:pb + 2])          # 上一段熊市的最低收盘，含退出那天
        w = px[pb + 2:a + 1]                    # 退出第二天到这一段开始那天
        broke = bool(np.nanmin(w) < low) if np.isfinite(w).any() else False
        new_high = bool((dd[pb + 1:a + 1] <= 1e-9).any())
        legit = broke or new_high
        if gap <= 1:
            next_day_all += 1
            if not legit:
                one_day += 1
        if not legit:
            bad += 1
            bad_list.append(str(st.index[a].date()))
    return {"one_day_breaks": one_day, "reentry_next_day_all": next_day_all, "short_bears": short,
            "bad_reentries": bad, "short_bear_starts": short_list[:10], "bad_reentry_starts": bad_list[:10]}


def segments(st: pd.Series) -> dict:
    """每种状态有几段、平均每段维持多少个交易日（区间两头被截断的段也算在内）。"""
    run = (st != st.shift()).cumsum()
    seg = pd.DataFrame({"state": st, "run": run}).groupby("run").agg(state=("state", "first"), days=("state", "size"))
    out = {}
    for s in STATES:
        x = seg[seg["state"] == s]["days"]
        out[s] = {"segments": int(len(x)), "avg_days": round(float(x.mean()), 1) if len(x) else None}
    out["全部"] = {"segments": int(len(seg)), "avg_days": round(float(seg["days"].mean()), 1) if len(seg) else None}
    return out


def describe(df: pd.DataFrame, c: M.Ctx, start=None, end=None) -> dict:
    d = G10.describe(df, c, start, end)
    if d.get("note"):
        return d
    st = _cut(df, start, end)
    d["fix"] = fix_checks(st, c.spx, c.dd_now)
    d["segments"] = segments(st)
    return d


# ------------------------------------------------------------------ 判过关
def judge(rows: list[dict], has_proxy: bool) -> None:
    """按写定的四条判 XC+E2 加修断；现行规则加修断另判"不变差"。原地写入 rows。"""
    by = {r["code"]: r for r in rows}
    cur, curfix = by[CUR], by[CUR_FIX]
    cur2000 = ((curfix.get("deep") or {}).get(G10.DEEP_PROXY) or {}).get("first_bear_day")

    def vers(r):
        return [r["official"]] + ([r.get("proxy") or {}] if has_proxy else [])

    def ok(r, f):
        return all(v.get("note") is None and f(v) for v in vers(r))

    def fixed(v):
        fx = v.get("fix") or {}
        return fx.get("one_day_breaks") == 0 and fx.get("short_bears") == 0 and fx.get("bad_reentries") == 0

    for r in rows:
        deep = r.get("deep") or {}
        n_hit = sum(1 for k in G10.DEEP if (deep.get(k) or {}).get("bear_before_trough"))
        f2000 = (deep.get(G10.DEEP_PROXY) or {}).get("first_bear_day")
        earlier = r["code"] == NEW and f2000 is not None and (cur2000 is None or f2000 < cur2000)
        r["checks"] = {"c1": ok(r, lambda v: v["bear_near_high_pct"] <= G10.NEAR_HIGH_MAX),
                       "c2": ok(r, lambda v: v["new_high_bear_pct"] <= G10.NEW_HIGH_BEAR_MAX),
                       "c3": n_hit >= G10.DEEP_NEED and earlier and has_proxy,
                       "c4": ok(r, fixed), "deep_hits": n_hit, "earlier_2000": earlier}
        r["passed"] = r["code"] == NEW and all(r["checks"][k] for k in ("c1", "c2", "c3", "c4"))

    # 现行规则加修断：第 1、2 条不比不修的差，四次大跌判熊的日子不变晚，修断生效
    pairs = [(curfix["official"], cur["official"])]
    if has_proxy:
        pairs.append((curfix.get("proxy") or {}, cur.get("proxy") or {}))
    no_worse = all(a.get("note") is None and b.get("note") is None
                   and a["bear_near_high_pct"] <= b["bear_near_high_pct"] + 1e-9
                   and a["new_high_bear_pct"] <= b["new_high_bear_pct"] + 1e-9 for a, b in pairs)
    not_later = True
    for k in G10.DEEP:
        a = ((curfix.get("deep") or {}).get(k) or {}).get("first_bear_day")
        b = ((cur.get("deep") or {}).get(k) or {}).get("first_bear_day")
        if b is not None and (a is None or a > b):
            not_later = False
    curfix["fix_ok"] = {"no_worse_c1c2": no_worse, "deep_not_later": not_later, "fix_effective": curfix["checks"]["c4"],
                        "ok": no_worse and not_later and curfix["checks"]["c4"]}


# ------------------------------------------------------------------ 仓位的代价
def positions(cap, base: pd.DataFrame, c: M.Ctx) -> dict:
    e4 = G10._exp(rc.apply(cap, scheme(NEW, table=True)))
    variants = {"1 现行档位表 + 现行市场状态（现在每日报告用的）": G10._exp(base),
                "2 新表 + 现行市场状态": G10._exp(rc.apply(cap, rc.Scheme(cap_table=G10.TABLE))),
                "3 新表 + 现行规则加修断": G10._exp(rc.apply(cap, scheme(CUR_FIX, table=True))),
                "4 新表 + XC+E2 加修断": e4}
    for k, lv in enumerate(G10.R5_CAPS):
        r5 = G10.r5_path(cap, base, c, lv)
        # 只在 R5 报警期间取较严的一个；不报警时照第 4 种（包括融资到 110%）
        variants[f"{5 + k} 第 4 种 + R5 确认后降到 {int(lv * 100)}%"] = e4.where(r5 >= 1 - 1e-9, np.minimum(e4, r5))
    sma = c.spx.rolling(200, min_periods=200).mean().reindex(base.index)
    px = c.spx.reindex(base.index)
    variants["对照：只看 200 日线"] = (px > sma).astype(float).where(sma.notna(), 1.0)
    variants["对照：买入持有"] = pd.Series(1.0, index=base.index)
    bh = M.tier_returns(pd.DataFrame({"exposure": 100.0}, index=base.index), c)
    out = []
    for name, ex in variants.items():
        ret = M.tier_returns(pd.DataFrame({"exposure": ex * 100}, index=base.index), c)
        row = {"name": name}
        for tag, (a, b) in G10.POS_PERIODS.items():
            pf = M.perf(ret, c.rf, a, b, exposure=ex)
            cut = M._cut(ex, a, b)
            pf["margin_days_pct"] = G10._p((cut > 1 + 1e-9).mean()) if len(cut) else None
            row[tag] = pf
        row["crises"] = G10.G9.crisis_rows(ret, bh, "1993-02-01")
        out.append(row)
    return {"rows": out}


# ------------------------------------------------------------------ 总流程
def run(cap, base: pd.DataFrame, c: M.Ctx, pcap=None, pbase=None) -> dict:
    t0 = time.time()
    has_proxy = pcap is not None and pbase is not None
    rows = []
    for code, name, _x, _e, _f in SCHEMES:
        df = base if code == CUR else rc.apply(cap, scheme(code))
        desc = describe(df, c, start=G10.OFFICIAL_FROM)
        r = {"code": code, "name": name, "official_periods": desc.pop("periods", None), "official": desc}
        deep = {k: G10.deep_check(df, k, c) for k in G10.DEEP if k != G10.DEEP_PROXY}
        if has_proxy:
            pdf = pbase if code == CUR else rc.apply(pcap, scheme(code))
            pdesc = describe(pdf, c)
            r["proxy_periods"] = pdesc.pop("periods", None)
            r["proxy"] = pdesc
            deep[G10.DEEP_PROXY] = G10.deep_check(pdf, G10.DEEP_PROXY, c)
        r["deep"] = deep
        rows.append(r)
    judge(rows, has_proxy)
    res = {"definition": {"schemes": NAMES, "fix": FIX_NAMES, "min_bear_days": MIN_BEAR,
                          "exit_xc": G10.EXIT_NAMES["XC"], "entry_e2": G10.ENTRY_NAMES["E2"],
                          "near_high_max": G10.NEAR_HIGH_MAX, "new_high_bear_max": G10.NEW_HIGH_BEAR_MAX,
                          "deep": list(G10.DEEP), "deep_need": G10.DEEP_NEED, "table": G10.TABLE,
                          "has_proxy": has_proxy},
           "rows": rows, "passed": next(r for r in rows if r["code"] == NEW)["passed"],
           "current_fix_ok": next(r for r in rows if r["code"] == CUR_FIX)["fix_ok"]["ok"]}
    res["positions"] = {"official": positions(cap, base, c)}
    if has_proxy:
        res["positions"]["proxy"] = positions(pcap, pbase, c)
    res["seconds"] = round(time.time() - t0, 1)
    return res

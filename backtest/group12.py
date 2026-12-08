"""第十二组（设计说明书第 12.1 节，2026-12-08 写定，第 8 次运行之前，你当天确认）：确认天数。

一、基础是第 7 次运行过关的 XC+E2 加修断。只改三处"中期趋势连续 20 个交易日"：
    牛市入口（不低于 60）、现行熊市入口（不高于 35）、XC 熊市出口（不低于 50，另外照旧要求标普在 200 日线之上）。
    W20 不改（对照）；W15 连续 15 天；W10 连续 10 天；
    K17 近 20 天里至少 17 天满足、没满足的那几天离门槛不超过 5 分；A10 只把现行熊市入口改成连续 10 天。
    不改：修断的"熊市至少 20 个交易日"、E2 入口、震荡的进入（30 天）和退出（10 天）、牛市出口、
    200 日线"近 20 个交易日变化"、60 天观察期。
二、卡点诊断：每次进入牛市、熊市，几条进入条件里最后满足的是哪一条。另把 W20 里判熊后再跌不到 5% 的
    那几段逐段列出：每种写法在同一段里第几天判熊、判熊时已跌多少、之后还跌多少。
三、采用条件（和 W20 比，四条都要满足；正式版看 2008 年以后，代理版看 1991 年以后）：
    1. 第十一组的四条照样都过；
    2. 判熊以后标普还跌的中位数，正式版比 W20 深 2 个百分点以上，代理版不变浅；四次大跌判熊没有一次比 W20 晚；
    3. 假熊市（判熊后再跌不到 5%）段数、不满 20 个交易日就结束的牛市段数，都不比 W20 多（两个版本分别看）；
    4. 每年切换次数不比 W20 多 0.5 次以上（两个版本分别看）。
    选法：过了的里面选判熊后还跌中位数最深的，一样时选切换少的；都没过就保持 20 天。
四、另外列出，不参与取舍：新高日判牛占比、判牛时离近一年最低收盘已涨多少、每种状态平均维持多久、
    新仓位表配每种写法的代价。自检：W20 和第 7 次的 XC+E2 加修断逐日一致；把 20 天写成参数再跑一遍也逐日一致。

只输出汇总统计；逐段列出的只写日期、标普自己的涨跌和条件名称。
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

import monitor.state as mstate

from . import group10 as G10
from . import group11 as G11
from . import metrics as M
from . import recombine as rc

# (代号, 名称, 三处写法)
SCHEMES = (
    ("W20", "连续 20 个交易日（不改，对照）", None),
    ("W15", "连续 15 个交易日", {"bull": ("run", 15), "bear": ("run", 15), "xc": ("run", 15)}),
    ("W10", "连续 10 个交易日", {"bull": ("run", 10), "bear": ("run", 10), "xc": ("run", 10)}),
    ("K17", "近 20 个交易日里至少 17 天满足，其余离门槛不超过 5 分",
     {"bull": ("kofn", 20, 17, 5), "bear": ("kofn", 20, 17, 5), "xc": ("kofn", 20, 17, 5)}),
    ("A10", "只把现行熊市入口改成连续 10 个交易日", {"bear": ("run", 10)}),
)
BASE = "W20"
NAMES = {s[0]: s[1] for s in SCHEMES}
EXPLICIT20 = {"bull": ("run", 20), "bear": ("run", 20), "xc": ("run", 20)}
FALL_MARGIN = 2.0           # 第 2 条：判熊后还跌中位数要比 W20 深的百分点
SWITCH_SLACK = 0.5          # 第 4 条：每年切换最多比 W20 多的次数
FALSE_BEAR_FALL = -5.0      # 假熊市：判熊后再跌不到 5%（与第十、十一组相同）
SHORT_BULL = 20             # 不满 20 个交易日就结束的牛市
POS_PERIODS = G10.POS_PERIODS

BULL_LABELS = ("中期趋势", "标普在 200 日线之上", "200 日线上升", "200 日线上方占比高于 55%")
BEAR_LABELS = ("中期趋势", "标普在 200 日线之下", "200 日线下降", "200 日线上方占比低于 40%",
               "系统性风险至少 L3 或信用利差扩大")
E2_LABEL = "E2 入口（跌 20% 以上且在 200 日线之下）"
LOCK_LABEL = "修断锁解开（跌破前低或创新高）"
ALREADY_LABEL = "进入趋势转换时条件已全部满足"
LOOKBACK = 400


def scheme(code: str, table: bool = False, checks: bool = False, window=None) -> rc.Scheme:
    win = next(s[2] for s in SCHEMES if s[0] == code) if window is None else window
    return rc.Scheme(name=code, bear_exit="C2", bear_entry="E2", bear_fix=True, mid_window=win,
                     cap_table=G10.TABLE if table else None, keep_checks=checks)


# ------------------------------------------------------------------ 牛市一侧的描述
def bull_stats(st: pd.Series, spx: pd.Series) -> dict:
    """不满 20 个交易日就结束的牛市段数；判牛时标普离近一年最低收盘已涨多少（中位）；牛市段数。"""
    px = spx.reindex(st.index)
    low252 = spx.rolling(252, min_periods=126).min().reindex(st.index)
    bull = (st == "牛市").to_numpy()
    n, i = len(st), 0
    short, rises, segs = 0, [], 0
    while i < n:
        if not bull[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and bull[j + 1]:
            j += 1
        segs += 1
        if i > 0:                                   # 区间第一天就是牛市的那段，开始日不在区间里
            lo = low252.iloc[i]
            if pd.notna(lo) and lo > 0 and pd.notna(px.iloc[i]):
                rises.append(float(px.iloc[i] / lo - 1) * 100)
            if j + 1 < n and (j - i + 1) < SHORT_BULL:
                short += 1
        i = j + 1
    return {"bull_segments": segs, "short_bulls": short,
            "bull_rise_from_low_median_pct": round(float(np.median(rises)), 2) if rises else None}


def describe(df: pd.DataFrame, c: M.Ctx, start=None) -> dict:
    d = G11.describe(df, c, start)
    if d.get("note"):
        return d
    st = G11._cut(df, start)
    d.update(bull_stats(st, c.spx))
    return d


# ------------------------------------------------------------------ 卡点诊断
def _labels(state: str):
    return BULL_LABELS if state == mstate.BULL else BEAR_LABELS


def bindings(df: pd.DataFrame, start=None, end=None) -> list[dict]:
    """每次进入牛市、熊市：几条进入条件里最后满足的是哪一条（可能并列）。

    做法：进入那天每条条件往前数连续满足了多少个有效交易日，最短的那条就是最后满足的。
    如果最短的也比前一个状态（趋势转换或未定）持续得久，说明转换开始时条件就已全部满足，
    挡住它的是"每天最多变一次"，记为"进入趋势转换时条件已全部满足"。
    前一个有效交易日熊市条件里挂着修断锁的，记为"修断锁解开"。
    """
    if "state_checks" not in df.columns:
        return []
    ck = df["state_checks"].tolist()
    ev = df["state_event"].fillna("").tolist()
    idx = df.index
    a = pd.Timestamp(start) if start else idx[0]
    b = pd.Timestamp(end) if end else idx[-1]
    out = []
    for i, e in enumerate(ev):
        if not (idx[i] >= a and idx[i] <= b):
            continue
        state = mstate.BULL if e.startswith(f"满足{mstate.BULL}") else (mstate.BEAR if e.startswith(f"满足{mstate.BEAR}") else None)
        if state is None or ck[i] is None:
            continue
        cur = ck[i][state]
        # 前一个状态持续了几个有效交易日
        prev_n, k = 0, i - 1
        prev_state = df["market_state"].iat[i - 1] if i > 0 else None
        while k >= 0 and df["market_state"].iat[k] == prev_state:
            if ck[k] is not None:
                prev_n += 1
            k -= 1
        prev_valid = next((ck[k] for k in range(i - 1, -1, -1) if ck[k] is not None), None)
        if len(cur) == 1 and cur[0][0].startswith("新熊市入口"):
            last = [E2_LABEL]
        elif (state == mstate.BEAR and prev_valid is not None and prev_valid[state]
              and prev_valid[state][-1][0] == rc.LOCK_DESC):
            last = [LOCK_LABEL]
        else:
            streaks = []
            for j, (cond, _ok) in enumerate(cur):
                s, k, seen = 0, i - 1, 0
                while k >= 0 and seen < LOOKBACK:
                    c = ck[k]
                    k -= 1
                    if c is None:
                        continue
                    seen += 1
                    lst = c[state]
                    if len(lst) <= j or lst[j][0] != cond or not lst[j][1]:
                        break
                    s += 1
                streaks.append(s)
            m = min(streaks)
            labs = _labels(state)
            if m >= prev_n and prev_n > 0:
                last = [ALREADY_LABEL]
            else:
                last = [labs[j] if j < len(labs) else cur[j][0] for j, s in enumerate(streaks) if s == m]
        out.append({"date": str(idx[i].date()), "state": state, "last": last})
    return out


def binding_counts(items: list[dict]) -> dict:
    out = {}
    for state in (mstate.BULL, mstate.BEAR):
        xs = [x for x in items if x["state"] == state]
        cnt: dict = {}
        for x in xs:
            for lab in x["last"]:
                cnt[lab] = cnt.get(lab, 0) + 1
        out[state] = {"entries": len(xs), "counts": dict(sorted(cnt.items(), key=lambda kv: -kv[1]))}
    return out


# ------------------------------------------------------------------ W20 里慢的那几段
def _peak_before(c: M.Ctx, day: pd.Timestamp) -> pd.Timestamp | None:
    dd = c.dd_now
    hit = dd[(dd.index <= day) & (dd <= 1e-9)]
    return hit.index[-1] if len(hit) else None


def slow_windows(per_off: list, per_proxy: list, c: M.Ctx, last_day) -> list[dict]:
    """W20 里判熊以后再跌不到 5% 的那几段：2008 年以后取正式版，以前取代理版。"""
    out = []
    for ver, per in (("proxy", per_proxy), ("official", per_off)):
        for p in per or []:
            if p.get("further_fall_pct") is None or p["further_fall_pct"] <= FALSE_BEAR_FALL:
                continue
            if (ver == "proxy") != (p["start"] < "2008-01-01"):
                continue
            s = pd.Timestamp(p["start"])
            peak = _peak_before(c, s)
            if peak is None:
                continue
            end = pd.Timestamp(p["end"]) if p.get("end") else pd.Timestamp(last_day)
            out.append({"version": ver, "start": p["start"], "end": p.get("end"), "peak": str(peak.date()),
                        "_peak": peak, "_end": end})
    return sorted(out, key=lambda w: w["start"])


def window_row(df: pd.DataFrame, w: dict, c: M.Ctx) -> dict:
    st = df["market_state"].fillna("未定")
    seg = st[(st.index >= w["_peak"]) & (st.index <= w["_end"])]
    hit = seg[seg == "熊市"]
    if not len(hit):
        return {"bear": False}
    f = hit.index[0]
    px = c.spx.reindex(seg.index)
    after = px[px.index >= f]
    return {"bear": True, "date": str(f.date()), "day_after_peak": int(st.index.get_loc(f) - st.index.get_loc(w["_peak"])),
            "dd_at_bear_pct": G10._p(c.dd_now.get(f, np.nan)),
            "further_fall_pct": G10._p(after.min() / after.iloc[0] - 1) if len(after) and after.iloc[0] else None}


# ------------------------------------------------------------------ 判过关
def judge(rows: list[dict], has_proxy: bool, cur2000: int | None) -> None:
    by = {r["code"]: r for r in rows}
    base = by[BASE]
    bo, bp = base["official"], base.get("proxy") or {}

    def vers(r):
        return [(r["official"], bo)] + ([(r.get("proxy") or {}, bp)] if has_proxy else [])

    def ok_all(r, f):
        return all(v.get("note") is None and b.get("note") is None and f(v, b) for v, b in vers(r))

    def fixed(v):
        fx = v.get("fix") or {}
        return fx.get("one_day_breaks") == 0 and fx.get("short_bears") == 0 and fx.get("bad_reentries") == 0

    for r in rows:
        deep = r.get("deep") or {}
        n_hit = sum(1 for k in G10.DEEP if (deep.get(k) or {}).get("bear_before_trough"))
        f2000 = (deep.get(G10.DEEP_PROXY) or {}).get("first_bear_day")
        earlier2000 = f2000 is not None and (cur2000 is None or f2000 < cur2000)
        c1 = (ok_all(r, lambda v, b: v["bear_near_high_pct"] <= G10.NEAR_HIGH_MAX)
              and ok_all(r, lambda v, b: v["new_high_bear_pct"] <= G10.NEW_HIGH_BEAR_MAX)
              and n_hit >= G10.DEEP_NEED and earlier2000 and has_proxy
              and ok_all(r, lambda v, b: fixed(v)))
        o, p = r["official"], r.get("proxy") or {}
        mo, mb = o.get("median_further_fall_pct"), bo.get("median_further_fall_pct")
        deeper = mo is not None and mb is not None and mo <= mb - FALL_MARGIN
        if has_proxy:
            mp, mbp = p.get("median_further_fall_pct"), bp.get("median_further_fall_pct")
            deeper = deeper and mp is not None and mbp is not None and mp <= mbp + 1e-9
        not_later = True
        for k in G10.DEEP:
            a = ((deep.get(k) or {}).get("first_bear_day"))
            b = (((base.get("deep") or {}).get(k) or {}).get("first_bear_day"))
            if b is not None and (a is None or a > b):
                not_later = False
        c2 = deeper and not_later
        c3 = ok_all(r, lambda v, b: (v.get("false_bears") or 0) <= (b.get("false_bears") or 0)
                    and (v.get("short_bulls") or 0) <= (b.get("short_bulls") or 0))
        c4 = ok_all(r, lambda v, b: v["changes_per_year"] <= b["changes_per_year"] + SWITCH_SLACK + 1e-9)
        r["checks"] = {"c1": c1, "c2": c2, "c3": c3, "c4": c4, "deep_hits": n_hit, "earlier_2000": earlier2000,
                       "deeper": deeper, "deep_not_later": not_later}
        r["passed"] = r["code"] != BASE and all((c1, c2, c3, c4))


def choose(rows: list[dict]) -> dict | None:
    passed = [r for r in rows if r.get("passed")]
    if not passed:
        return None
    return min(passed, key=lambda r: (r["official"].get("median_further_fall_pct") or 0.0,
                                      r["official"].get("changes_per_year") or 99))


# ------------------------------------------------------------------ 仓位的代价（只列出）
def positions(dfs: dict, c: M.Ctx, idx) -> dict:
    variants = {f"新表 + {code}": G10._exp(df) for code, df in dfs.items()}
    variants["对照：买入持有"] = pd.Series(1.0, index=idx)
    out = []
    for name, ex in variants.items():
        ret = M.tier_returns(pd.DataFrame({"exposure": ex * 100}, index=idx), c)
        row = {"name": name}
        for tag, (a, b) in POS_PERIODS.items():
            pf = M.perf(ret, c.rf, a, b, exposure=ex)
            cut = M._cut(ex, a, b)
            pf["margin_days_pct"] = G10._p((cut > 1 + 1e-9).mean()) if len(cut) else None
            row[tag] = pf
        out.append(row)
    return {"rows": out}


def _diff_days(a: pd.DataFrame, b: pd.DataFrame) -> int:
    return int((a["market_state"].fillna("未定") != b["market_state"].fillna("未定")).sum())


# ------------------------------------------------------------------ 总流程
def run(cap, base: pd.DataFrame, c: M.Ctx, pcap=None, pbase=None) -> dict:
    t0 = time.time()
    has_proxy = pcap is not None and pbase is not None
    dfs = {code: rc.apply(cap, scheme(code, table=True, checks=True)) for code, _n, _w in SCHEMES}
    pdfs = {code: rc.apply(pcap, scheme(code, table=True, checks=True)) for code, _n, _w in SCHEMES} if has_proxy else {}

    # 自检：W20 和第 7 次的 XC+E2 加修断逐日一致；把 20 天写成参数再跑一遍也一致
    selfcheck = {"vs_run7_official": _diff_days(dfs[BASE], rc.apply(cap, G11.scheme(G11.NEW))),
                 "explicit20_official": _diff_days(dfs[BASE], rc.apply(cap, scheme(BASE, window=EXPLICIT20)))}
    if has_proxy:
        selfcheck["vs_run7_proxy"] = _diff_days(pdfs[BASE], rc.apply(pcap, G11.scheme(G11.NEW)))
        selfcheck["explicit20_proxy"] = _diff_days(pdfs[BASE], rc.apply(pcap, scheme(BASE, window=EXPLICIT20)))
    selfcheck["ok"] = all(v == 0 for k, v in selfcheck.items() if k != "ok")

    cur2000 = G10.deep_check(pbase, G10.DEEP_PROXY, c).get("first_bear_day") if has_proxy else None
    rows = []
    for code, name, _w in SCHEMES:
        df = dfs[code]
        desc = describe(df, c, start=G10.OFFICIAL_FROM)
        r = {"code": code, "name": name, "official_periods": desc.pop("periods", None), "official": desc,
             "binding": {"official": binding_counts(bindings(df, start=G10.OFFICIAL_FROM))}}
        deep = {k: G10.deep_check(df, k, c) for k in G10.DEEP if k != G10.DEEP_PROXY}
        if has_proxy:
            pdf = pdfs[code]
            pdesc = describe(pdf, c)
            r["proxy_periods"] = pdesc.pop("periods", None)
            r["proxy"] = pdesc
            deep[G10.DEEP_PROXY] = G10.deep_check(pdf, G10.DEEP_PROXY, c)
            r["binding"]["proxy"] = binding_counts(bindings(pdf))
        r["deep"] = deep
        rows.append(r)
    judge(rows, has_proxy, cur2000)
    best = choose(rows)

    # W20 里慢的那几段，逐段比较
    by = {r["code"]: r for r in rows}
    wins = slow_windows(by[BASE].get("official_periods"), by[BASE].get("proxy_periods"), c, base.index[-1])
    b_off = {x["date"]: x["last"] for x in bindings(dfs[BASE])}
    b_pro = {x["date"]: x["last"] for x in bindings(pdfs[BASE])} if has_proxy else {}
    slow = []
    for w in wins:
        use = pdfs if w["version"] == "proxy" else dfs
        if not use:
            continue
        item = {k: v for k, v in w.items() if not k.startswith("_")}
        item["w20_last"] = (b_pro if w["version"] == "proxy" else b_off).get(w["start"])
        item["schemes"] = {code: window_row(use[code], w, c) for code, _n, _w in SCHEMES}
        slow.append(item)

    for r in rows:
        if r["code"] not in (BASE, best["code"] if best else None):
            r.pop("official_periods", None)
            r.pop("proxy_periods", None)
    res = {"definition": {"schemes": NAMES, "fall_margin": FALL_MARGIN, "switch_slack": SWITCH_SLACK,
                          "false_bear_fall": FALSE_BEAR_FALL, "short_bull": SHORT_BULL,
                          "near_high_max": G10.NEAR_HIGH_MAX, "new_high_bear_max": G10.NEW_HIGH_BEAR_MAX,
                          "deep": list(G10.DEEP), "deep_need": G10.DEEP_NEED, "has_proxy": has_proxy,
                          "cur2000_first_bear_day": cur2000},
           "selfcheck": selfcheck, "rows": rows, "chosen": best["code"] if best else None, "slow": slow}
    res["positions"] = {"official": positions(dfs, c, base.index)}
    if has_proxy:
        res["positions"]["proxy"] = positions(pdfs, c, pbase.index)
    res["seconds"] = round(time.time() - t0, 1)
    return res

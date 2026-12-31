"""第十三组（设计说明书第 12.1 节，2026-12-22 用户同意，第 9 次运行之前写定）：底部确认为什么漏掉一半以上。

第一步，查原因（只列出）：11 次 10% 以上大跌，在谷底前 21 个交易日到谷底后 63 个交易日里，
    底部形成最高那天五个维度各多少分；每个维度各自的最高分在哪天，假如同一天出现总分会是多少；
    50 日线上方占比最低到多少、从 15% 以下回到 50% 用了多少个交易日。
第二步，比三种改法（其他计分都不动）：
    甲  计分不改，50 分记"初步确认"（看 50 分这条线）；
    乙  恐慌与超卖取近 20 个交易日的最高分，宽度回升的时间从 20 个交易日放宽到 40 个，被封顶在 60 的日子不算；
    丙  宽度推力的起点从 15% 改成 25%，回到 40% 得 50 分，回到 50% 得 100 分。
采用条件（四条都要满足）：
    1. 上面那段时间里到线的次数不少于 7 次（现行 5 次）；
    2. 到线以后半年上涨的比例：全段不低于 90%；1990–2007、2008–2016、2017 年以后三段都高于对照（回撤 10% 以上的
       所有日子，某一段没有到线的日子算不满足）；代理版全段也高于对照；全段还要高于"VIX 高于 30"的日子；
    3. 到线以后 3 个月内再创新低的比例：乙、丙不高于 20%，甲不高于 35%；比谷底早 21 个交易日以上就到线的次数，
       乙、丙不多于现行，甲最多比现行多 2 次；
    4. 挪动以后仍满足第 2、3 条：甲看 45 分和 55 分；乙看恐慌取近 10 天和近 30 天；丙看起点 20% 和 30%。
选法：甲过了先用甲；甲没过才看乙、丙，都过时选再创新低比例低的；都没过就不改。

只输出汇总统计；逐次大跌只写日期、标普自己的涨跌和各维度的最高分。
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from monitor.rules import BOTTOM_CAP_DIMS, MIN_COVERAGE, READINGS

from . import group8 as G8
from . import group9 as G9
from . import group10 as G10
from . import group12 as G12
from . import metrics as M
from . import recombine as rc
from .evaluate import H6M
from .groups import CRISES, PERIODS3

SKIP = ("日元套息交易平仓",)          # 跌幅不到 10%，不在这 11 次里
BEFORE, AFTER = 21, 63
DIMS = READINGS["bottom"]["dims"]
DIM_NAMES = {k: v[0] for k, v in DIMS.items()}
CODES = ("现行", "甲", "乙", "丙")
NAMES = {"现行": "不改，看 60 分", "甲": "计分不改，50 分记“初步确认”",
         "乙": "恐慌取近 20 天最高分，宽度回升放宽到 40 天，封顶的日子不算", "丙": "宽度推力起点 15% 改成 25%"}
# 每种写法：恐慌取近几天最高分、宽度推力的窗口和三个门槛、看哪条线、封顶的日子算不算
SPEC = {"现行": dict(panic=1, win=20, lo=15, half=30, full=50, line=60, capped_ok=True),
        "甲": dict(panic=1, win=20, lo=15, half=30, full=50, line=50, capped_ok=True),
        "乙": dict(panic=20, win=40, lo=15, half=30, full=50, line=60, capped_ok=False),
        "丙": dict(panic=1, win=20, lo=25, half=40, full=50, line=60, capped_ok=True)}
VARIANTS = {"甲": (("45 分", {"line": 45}), ("55 分", {"line": 55})),
            "乙": (("恐慌取近 10 天", {"panic": 10}), ("恐慌取近 30 天", {"panic": 30})),
            "丙": (("起点 20%", {"lo": 20}), ("起点 30%", {"lo": 30}))}
HITS_MIN = 7
WIN_MIN = 90.0
NEWLOW_MAX = {"甲": 35.0, "乙": 20.0, "丙": 20.0}
EARLY_DAYS = 21
EARLY_SLACK = {"甲": 2, "乙": 0, "丙": 0}
ADD_PP = (10, 20)
PERIODS = {"1993 年起": ("1993-02-01", None), "2008–2016": ("2008-01-01", "2016-12-31"), "2017 年以后": ("2017-01-01", None)}
# 第 8 次运行里"底部形成 ≥ 60"全段的汇总数，没有上次的逐日缓存时用来核对
RUN8_DIFF_MAX = 0.01
RUN8_BOTTOM = {"days": 56, "clusters": 9, "win6_pct": 98.21, "newlow_pct": 14.29}


def _p(x, n=2):
    return None if x is None or not np.isfinite(x) else round(float(x) * 100, n)


def _r(x, n=1):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


# ------------------------------------------------------------------ 重新算底部形成
def thrust_scores(cap, above50: pd.Series, win: int, lo: float, half: float, full: float) -> pd.Series:
    """宽度推力里"50 日线上方占比从低处回升"一项，照 monitor/indicators.py 的算法，窗口和门槛可改。

    只改本来就有分数的日子：近 3 个月没有 10% 回撤时照旧记 0，没数的日子仍然没数。
    """
    old = cap.S["b_thrust50"]
    a = above50
    low, now = a.rolling(win, min_periods=1).min(), a
    pos = a.index.searchsorted(old.index, side="right") - 1
    ok = pos >= 0
    lowv = np.where(ok, low.to_numpy(float)[np.clip(pos, 0, None)], np.nan)
    nowv = np.where(ok, now.to_numpy(float)[np.clip(pos, 0, None)], np.nan)
    with np.errstate(invalid="ignore"):
        s = np.where((lowv < lo) & (nowv >= full), 100.0, np.where((lowv < lo) & (nowv >= half), 50.0, 0.0))
    active = (cap.X["cond_active"] == 1).to_numpy(bool)
    return pd.Series(np.where(active, s, 0.0), index=old.index).where(old.notna())


def bottom_reading(cap, above50: pd.Series, spec: dict) -> pd.DataFrame:
    """按给定写法重算底部形成。返回 score（封顶以后）、coverage、capped、dim_*（恐慌已取近几天最高分）。"""
    S = cap.S.copy()
    if (spec["win"], spec["lo"], spec["half"], spec["full"]) != (20, 15, 30, 50):
        S["b_thrust50"] = thrust_scores(cap, above50, spec["win"], spec["lo"], spec["half"], spec["full"])
    f = rc.reading_frame(S, "bottom", rc.Scheme(bottom_cap=False), cap.alt, cap.X["cond_active"] == 0)
    if spec["panic"] > 1:
        f["dim_panic"] = f["dim_panic"].rolling(spec["panic"], min_periods=1).max()
    num = den = 0.0
    for dk in DIMS:
        ds, w = f[f"dim_{dk}"], f[f"dimw_{dk}"]
        ok = ds.notna()
        num = num + (ds * w).where(ok, 0.0)
        den = den + w * ok
    score = num / den.replace(0, np.nan)
    cn = cd = 0.0
    for dk in BOTTOM_CAP_DIMS:
        ds, w = rc._pyround(f[f"dim_{dk}"]), round(DIMS[dk][1], 4)
        ok = ds.notna()
        cn = cn + (ds * w).where(ok, 0.0)
        cd = cd + w * ok
    capped = ((cn / cd.replace(0, np.nan)) < 40) & (score > 60)
    f["score"] = rc._pyround(score.where(~capped, 60.0))
    f["capped"] = capped
    return f


def signal_of(f: pd.DataFrame, spec: dict) -> pd.Series:
    s = (f["score"] >= spec["line"]) & (f["coverage"] >= MIN_COVERAGE)
    return (s & ~f["capped"]) if not spec["capped_ok"] else s


# ------------------------------------------------------------------ 11 次大跌
def crisis_dates(c: M.Ctx, idx: pd.DatetimeIndex) -> list[dict]:
    pos = {d: i for i, d in enumerate(idx)}
    out = []
    for name, _a, _b in CRISES:
        if name in SKIP:
            continue
        w = G10.crisis_window(name, c)
        if w is None or w[0] not in pos or w[1] not in pos:
            continue
        out.append({"name": name, "peak": w[0], "trough": w[1], "ip": pos[w[0]], "it": pos[w[1]]})
    return out


def crisis_hits(sig: pd.Series, crises: list[dict]) -> dict:
    """每次大跌：窗口里有没有到线；从前高到谷底第一次到线比谷底早多少个交易日。"""
    v = sig.to_numpy(bool)
    n = len(v)
    hits, early, rows = 0, 0, []
    for x in crises:
        a, b = max(0, x["it"] - BEFORE), min(n, x["it"] + AFTER + 1)
        hit = bool(v[a:b].any())
        pre = np.where(v[x["ip"]:x["it"] + 1])[0]
        lead = int(x["it"] - (x["ip"] + pre[0])) if len(pre) else None
        first = np.where(v[x["ip"]:b])[0]
        hits += hit
        early += bool(lead is not None and lead >= EARLY_DAYS)
        rows.append({"name": x["name"], "hit": hit, "vs_trough": int(x["ip"] + first[0] - x["it"]) if len(first) else None})
    return {"n": len(crises), "hits": hits, "too_early": early, "rows": rows}


def why_missed(f: pd.DataFrame, above50: pd.Series, crises: list[dict], c: M.Ctx) -> list[dict]:
    """第一步：总分最高那天五个维度的分数、每个维度各自的最高分在哪天、假如同一天出现总分多少、宽度走得多快。"""
    n = len(f)
    a50 = above50.reindex(f.index)
    out = []
    for x in crises:
        a, b = max(0, x["it"] - BEFORE), min(n, x["it"] + AFTER + 1)
        w = f.iloc[a:b]
        w = w[w["coverage"] >= MIN_COVERAGE]
        r = {"name": x["name"], "trough": str(x["trough"].date()),
             "depth_pct": _p(c.spx[x["trough"]] / c.spx[x["peak"]] - 1)}
        if not len(w) or w["score"].isna().all():
            r["note"] = "覆盖率不足，没有数"
            out.append(r)
            continue
        best = w["score"].idxmax()
        r["best"] = {"score": _r(w.at[best, "score"]), "vs_trough": int(f.index.get_loc(best) - x["it"]),
                     "dims": {dk: _r(w.at[best, f"dim_{dk}"]) for dk in DIMS}}
        peaks, num, den = {}, 0.0, 0.0
        for dk in DIMS:
            s = w[f"dim_{dk}"].dropna()
            if not len(s):
                peaks[dk] = None
                continue
            d = s.idxmax()
            peaks[dk] = {"max": _r(s.max()), "vs_trough": int(f.index.get_loc(d) - x["it"])}
            num, den = num + float(s.max()) * DIMS[dk][1], den + DIMS[dk][1]
        r["peaks"], r["if_same_day"] = peaks, _r(num / den) if den else None
        q = a50.iloc[a:b]
        r["above50_min_pct"] = _r(q.min()) if q.notna().any() else None
        low = np.where((q < 15).to_numpy(bool))[0]
        back = lambda i: next((j for j in range(i, len(q)) if q.iloc[j] >= 50), None)  # noqa: E731
        r["days_from_first_below15_to_50"] = (back(low[0]) - int(low[0])) if len(low) and back(low[0]) is not None else None
        r["days_from_last_below15_to_50"] = (back(low[-1]) - int(low[-1])) if len(low) and back(low[-1]) is not None else None
        out.append(r)
    return out


# ------------------------------------------------------------------ 准不准
def vix30_win6(df: pd.DataFrame, c: M.Ctx, vix: pd.Series) -> float | None:
    ok = (df["cov_bottom"] >= MIN_COVERAGE) & c.r[H6M].notna()
    m = ok & (vix.reindex(df.index) > 30)
    return _p((c.r[H6M][m] > 0).mean()) if m.any() else None


def accuracy(sig: pd.Series, df: pd.DataFrame, c: M.Ctx) -> dict:
    return {name: M.bottom(df, c, a, b, signal=sig) for name, a, b in PERIODS3}


def _gt(a, b) -> bool:
    return a is not None and b is not None and a > b


def crit2(acc: dict, pacc: dict | None, vix30: float | None) -> dict:
    al = acc["全部"]
    out = {"win90": al.get("win6_pct") is not None and al["win6_pct"] >= WIN_MIN - 1e-9,
           "three_periods": all(_gt(acc[n].get("win6_pct"), acc[n].get("ctrl_win6_pct")) for n, _a, _b in PERIODS3[1:]),
           "proxy": bool(pacc) and _gt(pacc["全部"].get("win6_pct"), pacc["全部"].get("ctrl_win6_pct")),
           "vs_vix30": _gt(al.get("win6_pct"), vix30)}
    out["ok"] = all(out.values())
    return out


def crit3(code: str, acc: dict, hits: dict, cur_early: int) -> dict:
    nl = acc["全部"].get("newlow_pct")
    out = {"newlow": nl is not None and nl <= NEWLOW_MAX[code] + 1e-9,
           "not_too_early": hits["too_early"] <= cur_early + EARLY_SLACK[code]}
    out["ok"] = all(out.values())
    return out


# ------------------------------------------------------------------ 初步确认以后加回一部分（只列出）
def early_add(sig: pd.Series, df: pd.DataFrame, c: M.Ctx) -> pd.Series:
    """初步确认有效的日子：从到线那天起，到标普跌破到线前这次回撤的最低收盘、创 52 周新高，
    或市场状态变成牛市、震荡为止。"""
    idx = df.index
    px, dd = c.spx.reindex(idx).to_numpy(float), c.dd_now.reindex(idx).to_numpy(float)
    st = df["market_state"].fillna("").to_numpy(object)
    v = sig.to_numpy(bool)
    out = np.zeros(len(idx), bool)
    on, low, floor = False, np.inf, np.inf
    for i in range(len(idx)):
        if dd[i] <= 1e-9:
            on, low = False, np.inf
        if on and (px[i] < floor or st[i] in ("牛市", "震荡")):
            on = False
        if not on and v[i] and st[i] not in ("牛市", "震荡"):
            on, floor = True, min(low, px[i])
        low = min(low, px[i]) if np.isfinite(px[i]) else low
        out[i] = on
    return pd.Series(out, index=idx)


def positions(cap, sig: pd.Series, c: M.Ctx) -> list[dict]:
    df = rc.apply(cap, G12.scheme(G12.BASE, table=True))
    e0 = G10._exp(df)
    on = early_add(sig, df, c)
    var = {"v0.5 现行做法": e0}
    for pp in ADD_PP:
        var[f"初步确认时上限加 {pp} 个百分点（最多到 100%）"] = e0.where(~on | (e0 >= 1), np.minimum(1.0, e0 + pp / 100))
    bh = M.tier_returns(G8._exp_frame(pd.Series(1.0, index=df.index)), c)
    out = []
    for name, e in var.items():
        ret = M.tier_returns(G8._exp_frame(e), c)
        out.append({"name": name, "add_days_pct": _p(on.mean()) if name != "v0.5 现行做法" else 0.0,
                    **{t: M.perf(ret, c.rf, a, b, exposure=e) for t, (a, b) in PERIODS.items()},
                    "crises": G9.crisis_rows(ret, bh, "1993-02-01")})
    return out


# ------------------------------------------------------------------ 总流程
def _one(cap, above50, spec, df, c, crises):
    f = bottom_reading(cap, above50, spec)
    sig = signal_of(f, spec)
    return f, sig, accuracy(sig, df, c), crisis_hits(sig, crises)


def run(cap, base: pd.DataFrame, c: M.Ctx, breadth: pd.DataFrame, pcap=None, pbase=None,
        prev_bottom: pd.Series | None = None) -> dict:
    """breadth：逐日宽度表（要用 above50 一列）。prev_bottom：第 8 次运行留下的逐日底部形成（有就逐日核对）。"""
    t0 = time.time()
    has_proxy = pcap is not None and pbase is not None
    above50 = breadth["above50"].astype(float)
    crises = crisis_dates(c, base.index)
    vix30 = vix30_win6(base, c, cap.X["vix"])

    f0 = bottom_reading(cap, above50, SPEC["现行"])
    same = (f0["score"].round(1) == base["bottom"].round(1)) | (f0["score"].isna() & base["bottom"].isna())
    th = thrust_scores(cap, above50, 20, 15, 30, 50)
    old = cap.S["b_thrust50"]
    chk = {"bottom_days": int(len(same)), "bottom_diff": int((~same).sum()),
           "thrust_diff": int(((th - old).abs() > 1e-9).sum())}
    if prev_bottom is not None and len(prev_bottom):
        j = prev_bottom.index.intersection(base.index)
        a, b = prev_bottom[j].round(1), base["bottom"][j].round(1)
        chk["run8_days"], chk["run8_diff"] = int(len(j)), int((~((a == b) | (a.isna() & b.isna()))).sum())
        chk["run8_max_diff"] = _r((a - b).abs().max())
    b8 = M.bottom(base, c)
    chk["run8_summary"] = {k: b8.get(k) for k in RUN8_BOTTOM}
    chk["run8_summary_same"] = all(b8.get(k) == v for k, v in RUN8_BOTTOM.items())
    # 程序重算和这次的管线计分必须逐日一样；和第 8 次比，Norgate 重新读取会带来很小的差别，超过 1% 的日子不同才算没通过
    chk["ok"] = (chk["bottom_diff"] == 0 and chk["thrust_diff"] == 0
                 and chk.get("run8_diff", 0) <= RUN8_DIFF_MAX * chk.get("run8_days", 0))

    rows, cur_early = [], 0
    for code in CODES:
        f, sig, acc, hits = _one(cap, above50, SPEC[code], base, c, crises)
        pacc = None
        if has_proxy:
            pf = bottom_reading(pcap, above50, SPEC[code])
            pacc = accuracy(signal_of(pf, SPEC[code]), pbase, c)
        r = {"code": code, "name": NAMES[code], "line": SPEC[code]["line"], "hits": hits, "official": acc, "proxy": pacc}
        if code == "现行":
            cur_early = hits["too_early"]
            r["passed"] = False
        else:
            c1 = hits["hits"] >= HITS_MIN
            c2, c3 = crit2(acc, pacc, vix30), crit3(code, acc, hits, cur_early)
            rb = []
            for label, kw in VARIANTS[code]:
                sp = {**SPEC[code], **kw}
                _f, _s, va, vh = _one(cap, above50, sp, base, c, crises)
                vp = accuracy(signal_of(bottom_reading(pcap, above50, sp), sp), pbase, c) if has_proxy else None
                q2, q3 = crit2(va, vp, vix30), crit3(code, va, vh, cur_early)
                rb.append({"name": label, "hits": vh["hits"], "too_early": vh["too_early"], "days": va["全部"].get("days"),
                           "clusters": va["全部"].get("clusters"), "win6_pct": va["全部"].get("win6_pct"),
                           "newlow_pct": va["全部"].get("newlow_pct"), "c2": q2["ok"], "c3": q3["ok"], "ok": q2["ok"] and q3["ok"]})
            r["robust"] = rb
            r["checks"] = {"c1": c1, "c2": c2["ok"], "c3": c3["ok"], "c4": all(x["ok"] for x in rb), "c2_parts": c2, "c3_parts": c3}
            r["passed"] = all(r["checks"][k] for k in ("c1", "c2", "c3", "c4"))
        if code == "甲":
            r["positions"] = {"official": positions(cap, sig, c)}
            if has_proxy:
                r["positions"]["proxy"] = positions(pcap, signal_of(bottom_reading(pcap, above50, SPEC["甲"]), SPEC["甲"]), c)
        rows.append(r)
    by = {r["code"]: r for r in rows}
    chosen = None
    if by["甲"]["passed"]:
        chosen = "甲"
    else:
        ok = [r for r in (by["乙"], by["丙"]) if r["passed"]]
        if ok:
            chosen = min(ok, key=lambda r: r["official"]["全部"].get("newlow_pct") or 999)["code"]
    return {"definition": {"names": NAMES, "before": BEFORE, "after": AFTER, "hits_min": HITS_MIN, "win_min": WIN_MIN,
                           "newlow_max": NEWLOW_MAX, "early_days": EARLY_DAYS, "early_slack": EARLY_SLACK,
                           "dims": DIM_NAMES, "has_proxy": has_proxy, "vix30_win6_pct": vix30},
            "why": why_missed(f0, above50, crises, c), "rows": rows, "chosen": chosen, "selfcheck": chk,
            "seconds": round(time.time() - t0, 1)}

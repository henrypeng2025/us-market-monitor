"""第十四组（设计说明书第 12.1 节，2026-12-31 用户提出，第 9 次运行之前写定）：L4、L5 换成价格确认。

一、新定义，只看标普收盘：
    L4 = 距 52 周最高收盘跌 8% 以上，且收在 200 日线和 50 日线之下；
    L5 = 距 52 周最高收盘跌 10% 以上，收在 200 日线和 50 日线之下，且 200 日线低于 20 个交易日前；
    解除 = 连续 10 个交易日收在 50 日线之上，或收盘创 52 周新高。亮着的时候只升不降，解除时一起解除。
    （50 日线那一条和第八、九组的报警相同：没有它，解除后第二天又会立刻亮。）
    原来的系统性风险分数照算，但最高只算到 L3；市场状态的判定仍用原来的等级，不受影响。
二、三个候选：甲 = 上面这套；乙 = 甲，另外底部形成到 60 也解除；丙 = 甲，L4 亮着时原来的等级到 L4 就升 L5。
    仓位按 v0.5 的上限表查：L4 60%，L5 40%，其余照市场状态和原来的 L1–L3。
三、过关标准（五条都要满足）：
    1. 亮得早：1990 年以来最终跌 15% 以上的回调里，L4 在跌到 15% 之前就亮的不低于 80%；
    2. 亮了以后真的更深：只算第一次亮时还没跌到 15% 的，最终跌到 15% 的比例 L5 > L4 > 跌到 5% 的全部回调，
       L5 不低于 60%；L5 第一次亮以后再跌 5% 以上的不低于 60%；1990–2007 年、2008 年以后分开看，L4、L5 都高于全部回调；
    3. 没看过的年份也成立：1928–1949 年，L5 亮过至少 5 次，L4、L5 都高于全部回调，L5 以后再跌 5% 以上的不低于 50%；
    4. 减仓有用，和 v0.5 现行做法比：最大回撤代理版（1993 年起）至少浅 3 个百分点、正式版（2008 年起）也更浅；
       夏普都不低，代理版 1993–2007 年、2008 年以后分开看也不低；年化少不超过 1 个百分点；
    5. 稳，不是碰巧：八种挪动都保持第 2 条的次序、最大回撤仍更浅、夏普最多低 0.02；轮流拿掉每次大跌，
       夏普都不低于 v0.5；同样多、同样长的报警随机挪到别的时间，做到一样好的不到 5% ÷ 3。
    选法：甲过了用甲；乙、丙自己五条都过，而且两段夏普都高于甲、最大回撤不更深，才替换甲。都没过就不改。

L4、L5 和逐次统计只用标普收盘，不含任何 Norgate 数据；报告只输出汇总统计和标普自己的日期、涨跌。
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from monitor.rules import MIN_COVERAGE

from . import group8 as G8
from . import group9 as G9
from . import group10 as G10
from . import group12 as G12
from . import metrics as M
from . import recombine as rc
from .groups import CRISES, sharpe_diff_boot

EPS = 1e-12
D4, D5 = 0.08, 0.10          # 距 52 周最高收盘的跌幅
SLOPE_WIN = 20               # 200 日线和多少个交易日前比
RELEASE = 10                 # 连续多少个交易日收在 50 日线之上就解除
DEEP = G8.DEEP               # 跌得深：最终跌到 15%
CODES = ("甲", "乙", "丙")
NAMES = {"甲": "价格确认（主方案）", "乙": "甲，另外底部形成到 60 也解除", "丙": "甲，L4 亮着时原来的等级到 L4 就升 L5"}
PERTURB = (("L4 跌幅 6%", {"d4": 0.06}), ("L4 跌幅 10%", {"d4": 0.10}), ("L5 跌幅 8%", {"d5": 0.08}),
           ("L5 跌幅 12%", {"d5": 0.12}), ("200 日线和 10 天前比", {"win": 10}), ("200 日线和 40 天前比", {"win": 40}),
           ("连续 5 天就解除", {"rel": 5}), ("连续 15 天才解除", {"rel": 15}))

EARLY_MIN = 80.0             # 第 1 条
P5_MIN = 60.0                # 第 2 条：L5 最终跌到 15%
FURTHER_MIN = 60.0           # 第 2 条：L5 之后再跌 5% 以上
UNSEEN = ("1928-01-01", "1949-12-31")
UNSEEN_MIN_L5 = 5            # 第 3 条：次数不够就没法检验，按没过算
UNSEEN_FURTHER_MIN = 50.0
DD_MARGIN = 3.0              # 第 4 条：代理版最大回撤至少浅几个百分点
CAGR_GAP = 1.0
ROBUST_SHARPE_SLACK = 0.02   # 第 5 条
N_RANDOM = 1000
RANDOM_MAX = round(100 * 0.05 / len(CODES), 2)
SPLIT = "2008-01-01"
PERIODS = {"1993 年起": ("1993-02-01", None), "1993–2007": ("1993-02-01", "2007-12-31"), "2008 年起": ("2008-01-01", None),
           "2008–2016": ("2008-01-01", "2016-12-31"), "2017 年以后": ("2017-01-01", None)}
# 第 8 次运行"新表 + W20"代理版 1993 年起的结果，核对"v0.5 现行做法"有没有算对
RUN8_BASE = {"cagr_pct": 10.17, "max_dd_pct": -37.66, "sharpe": 0.55}


def _p(x, n=1):
    return None if x is None or not np.isfinite(x) else round(float(x) * 100, n)


# ------------------------------------------------------------------ 价格等级
def price_levels(spx: pd.Series, d4: float = D4, d5: float = D5, win: int = SLOPE_WIN, rel: int = RELEASE,
                 b60: pd.Series | None = None, stress: pd.Series | None = None) -> pd.Series:
    """每个交易日的价格等级：0（没亮）、4、5。只用当天和以前的收盘。

    b60：底部形成 ≥ 60 的日子（乙）：亮着就解除，当天也不会新亮。
    stress：原来的系统性风险等级在 L4 以上的日子（丙）：L4 亮着就升到 L5。
    """
    s = spx.dropna()
    hi = s.rolling(252, min_periods=200).max()
    m50 = s.rolling(50, min_periods=50).mean()
    m200 = s.rolling(200, min_periods=200).mean()
    px = s.to_numpy(float)
    dd = (1 - s / hi).to_numpy(float)
    a50 = (s > m50).to_numpy(bool)
    u50 = (s < m50).to_numpy(bool)
    u200 = (s < m200).to_numpy(bool)
    fall = (m200 < m200.shift(win)).to_numpy(bool)
    flag = lambda x: np.zeros(len(s), bool) if x is None else x.reindex(s.index).fillna(False).to_numpy(bool)  # noqa: E731
    b, st = flag(b60), flag(stress)
    out = np.zeros(len(px), int)
    lvl = streak = 0
    for i in range(len(px)):
        streak = streak + 1 if a50[i] else 0
        if lvl and (streak >= rel or dd[i] <= 1e-9 or b[i]):
            lvl = 0
        if not b[i] and u50[i] and u200[i] and np.isfinite(dd[i]):
            if dd[i] >= d5 - EPS and fall[i]:
                lvl = 5
            elif dd[i] >= d4 - EPS:
                lvl = max(lvl, 4)
        if lvl == 4 and st[i]:
            lvl = 5
        out[i] = lvl
    return pd.Series(out, index=s.index)


# ------------------------------------------------------------------ 逐次回调
def episode_rows(eps: list[dict], lvl: pd.Series, spx: pd.Series) -> list[dict]:
    """每次回调（第八组的定义）里 L4、L5 第一次亮的日期、当时已跌多少、之后到这次回调最低点还跌多少。"""
    s = spx.dropna()
    v, px, idx = lvl.reindex(s.index).fillna(0).to_numpy(int), s.to_numpy(float), s.index
    rows = []
    for e in eps:
        a = e["start_i"]
        b = e["end_i"] if e["ended"] else len(px)
        r = {"peak": e["peak"], "start": e["start"], "depth": e["depth"], "ended": e["ended"], "deep": e["deep"][DEEP],
             "end": e["end"], "low": e["low"]}
        for k in (4, 5):
            hit = np.where(v[a:b] >= k)[0]
            if len(hit):
                i = a + int(hit[0])
                r[f"l{k}"] = {"date": idx[i], "at": 1 - px[i] / e["peak_px"], "further": 1 - min(px[i:b].min(), px[i]) / px[i],
                              "first3": 1 - min(px[i:min(b, i + 64)].min(), px[i]) / px[i]}
            else:
                r[f"l{k}"] = None
        rows.append(r)
    return rows


def event_stats(rows: list[dict], start=None, end=None) -> dict:
    """按回调算的统计。没结束、也还没跌到 15% 的回调结果未定，不计入。"""
    sel = [r for r in rows if r["deep"] is not None and (start is None or r["start"] >= pd.Timestamp(start))
           and (end is None or r["start"] <= pd.Timestamp(end))]
    deep = [r for r in sel if r["deep"]]
    out = {"episodes": len(sel), "deep": len(deep), "base_pct": _p(len(deep) / len(sel)) if sel else None}
    for k in (4, 5):
        hit = [r for r in sel if r[f"l{k}"]]
        early = [r for r in hit if r[f"l{k}"]["at"] < DEEP - EPS]
        x = [r[f"l{k}"] for r in hit]
        out[f"l{k}"] = {
            "fired": len(hit), "fired_early": len(early),
            "deep_fired": sum(1 for r in hit if r["deep"]), "deep_early": sum(1 for r in early if r["deep"]),
            "p_deep_early_pct": _p(sum(1 for r in early if r["deep"]) / len(early)) if early else None,
            "p_deep_all_pct": _p(sum(1 for r in hit if r["deep"]) / len(hit)) if hit else None,
            "median_at_pct": _p(np.median([q["at"] for q in x])) if x else None,
            "median_further_pct": _p(np.median([q["further"] for q in x])) if x else None,
            "p_further5_pct": _p(np.mean([q["further"] >= 0.05 for q in x])) if x else None,
            "p_further10_pct": _p(np.mean([q["further"] >= 0.10 for q in x])) if x else None,
            "p_further10_3m_pct": _p(np.mean([q["first3"] >= 0.10 for q in x])) if x else None}
    out["l4_only"] = {"n": sum(1 for r in sel if r["l4"] and not r["l5"]),
                      "deep": sum(1 for r in sel if r["l4"] and not r["l5"] and r["deep"])}
    out["deep_early_l4_pct"] = _p(out["l4"]["deep_early"] / len(deep)) if deep else None
    return out


def ordered(st: dict, strict_l5: bool = True) -> bool:
    """最终跌到 15% 的比例：L5 > L4 > 全部回调（strict_l5 为假时只要求 L4、L5 都高于全部回调）。"""
    b, p4, p5 = st.get("base_pct"), st["l4"]["p_deep_early_pct"], st["l5"]["p_deep_early_pct"]
    if None in (b, p4, p5):
        return False
    return p5 > p4 > b if strict_l5 else (p4 > b and p5 > b)


def segments(lvl: pd.Series, start=None) -> dict:
    v = M._cut(lvl, start, None)
    on = (v >= 4).to_numpy(bool)
    five = (v == 5).to_numpy(bool)
    n = lambda m: int((np.diff(np.r_[0, m.astype(int)]) == 1).sum())  # noqa: E731
    yrs = len(v) / 252
    return {"days": len(v), "l4_or_5_pct": _p(on.mean()) if len(v) else None, "l5_pct": _p(five.mean()) if len(v) else None,
            "segments": n(on), "per_year": round(n(on) / yrs, 2) if yrs else None, "l5_segments": n(five),
            "avg_days": round(float(on.sum() / n(on)), 1) if n(on) else None}


# ------------------------------------------------------------------ 仓位
def cap_level3(level):
    """原来的等级最高只算到 L3；没有等级的日子仍按没有等级算。"""
    if not isinstance(level, str) or len(level) < 2 or not level[1].isdigit():
        return None
    return "L3" if int(level[1]) >= 4 else level


def state_caps(df: pd.DataFrame) -> pd.Series:
    """v0.5 的上限表，但原来的 L4、L5 不参与（最高按 L3 查）。返回小数。"""
    return pd.Series([rc.table_cap(cap_level3(lv), st, G10.TABLE) / 100
                      for lv, st in zip(df["level_rule"], df["market_state"])], index=df.index)


def level_caps(base3: pd.Series, lvl: pd.Series) -> pd.Series:
    """叠加价格等级：L4、L5 不管什么市场状态都按表里的上限（60%、40%）。"""
    t4, t5 = G10.TABLE["牛市"][3] / 100, G10.TABLE["牛市"][4] / 100
    v = lvl.reindex(base3.index).fillna(0).to_numpy(int)
    return pd.Series(np.where(v == 5, t5, np.where(v == 4, t4, base3.to_numpy(float))), index=base3.index)


def _ret(e: pd.Series, c: M.Ctx) -> pd.Series:
    return M.tier_returns(G8._exp_frame(e), c)


def _perfs(e: pd.Series, c: M.Ctx) -> dict:
    r = _ret(e, c)
    return {tag: M.perf(r, c.rf, a, b, exposure=e) for tag, (a, b) in PERIODS.items()}


def _ge(a, b, slack=0.0) -> bool:
    return a is not None and b is not None and a >= b - slack - 1e-9


# ------------------------------------------------------------------ 第 4、5 条
def crit4(new_px: dict, base_px: dict, new_off: dict, base_off: dict) -> dict:
    """new_px / base_px：代理版各时段；new_off / base_off：正式版各时段。"""
    a, b = new_px.get("1993 年起") or {}, base_px.get("1993 年起") or {}
    oa, ob = new_off.get("2008 年起") or {}, base_off.get("2008 年起") or {}
    out = {"dd_proxy": _ge(a.get("max_dd_pct"), b.get("max_dd_pct"), -DD_MARGIN),      # 回撤是负数，浅 = 更大
           "dd_official": None not in (oa.get("max_dd_pct"), ob.get("max_dd_pct"))
           and oa["max_dd_pct"] > ob["max_dd_pct"] + 1e-9,
           "sharpe": _ge(a.get("sharpe"), b.get("sharpe")) and _ge(oa.get("sharpe"), ob.get("sharpe")),
           "sharpe_halves": all(_ge((new_px.get(k) or {}).get("sharpe"), (base_px.get(k) or {}).get("sharpe"))
                                for k in ("1993–2007", "2008 年起")),
           "cagr": _ge(a.get("cagr_pct"), b.get("cagr_pct"), CAGR_GAP) and _ge(oa.get("cagr_pct"), ob.get("cagr_pct"), CAGR_GAP)}
    out["ok"] = all(out.values())
    return out


def leave_one_out(e: pd.Series, base: pd.Series, c: M.Ctx) -> dict:
    a, b = PERIODS["1993 年起"]
    x, y = _ret(e, c), _ret(base, c)
    rows = []
    for name, ca, cb in CRISES:
        lo, hi = pd.Timestamp(ca), pd.Timestamp(cb) + pd.Timedelta(days=92)
        if hi < pd.Timestamp(a):
            continue
        keep = ~((x.index >= lo) & (x.index <= hi))
        p, q = M.perf(x[keep], c.rf, a, b), M.perf(y[keep], c.rf, a, b)
        rows.append({"excluded": name, "sharpe": p.get("sharpe"), "sharpe_base": q.get("sharpe"),
                     "max_dd_pct": p.get("max_dd_pct"), "max_dd_base_pct": q.get("max_dd_pct"),
                     "ok": _ge(p.get("sharpe"), q.get("sharpe"))})
    return {"n": len(rows), "ok_n": sum(r["ok"] for r in rows), "rows": rows}


def random_shift(base3: pd.Series, lvl: pd.Series, c: M.Ctx, n: int, rng) -> dict:
    """把整串价格等级循环平移到别的时间（报警的多少、长短、间隔都不变），看夏普不低于真实的占比。"""
    a = pd.Timestamp(PERIODS["1993 年起"][0])
    b3 = base3[base3.index >= a]
    v = lvl.reindex(b3.index).fillna(0)
    T = len(b3)
    if T < 600 or not (v >= 4).any():
        return {"n": 0}

    def stat(series):                                     # 不四舍五入，免得并列
        r = _ret(level_caps(b3, series), c)
        ex = r - c.rf.reindex(r.index).fillna(0)
        eq = (1 + r).cumprod()
        return float(ex.mean() / ex.std() * np.sqrt(252)), float((eq / eq.cummax() - 1).min())

    real, real_dd = stat(v)
    arr = v.to_numpy(int)
    got = [stat(pd.Series(np.roll(arr, int(k)), index=b3.index)) for k in rng.integers(250, T - 250, n)]
    sh, dd = np.array([g[0] for g in got]), np.array([g[1] for g in got])
    return {"n": int(n), "real_sharpe": round(real, 3), "real_max_dd_pct": _p(real_dd, 2),
            "median_sharpe": round(float(np.median(sh)), 3), "median_max_dd_pct": _p(np.median(dd), 2),
            "share_as_good_pct": round(float(np.mean(sh >= real - 1e-12)) * 100, 2),
            "share_dd_as_good_pct": round(float(np.mean(dd >= real_dd - 1e-12)) * 100, 2)}


# ------------------------------------------------------------------ 只列出的部分
def episode_diffs(rows: list[dict], e: pd.Series, base: pd.Series, c: M.Ctx, start="1993-02-01") -> dict:
    """每次亮过 L4 的回调，从前高到回调结束，新做法比 v0.5 多赚（正）或少赚（负）几个百分点；跌深、没跌深分开。"""
    x, y = _ret(e, c), _ret(base, c)
    out = {"deep": [], "shallow": []}
    for r in rows:
        if r["deep"] is None or not r["l4"] or r["peak"] < pd.Timestamp(start):
            continue
        hi = r["end"] if r["ended"] else e.index[-1]
        p, q = M._cut(x, r["peak"] + pd.Timedelta(days=1), hi), M._cut(y, r["peak"] + pd.Timedelta(days=1), hi)
        if len(p) < 2:
            continue
        out["deep" if r["deep"] else "shallow"].append(float((1 + p).prod() - (1 + q).prod()))
    return {k: {"n": len(v), "sum_pp": _p(np.sum(v)) if v else None, "mean_pp": _p(np.mean(v)) if v else None}
            for k, v in out.items()}


def table_rows(rows: list[dict], start="1990-01-02", end=None, deep_too: bool = False) -> list[dict]:
    """亮过 L4 的回调逐次列出（默认 1990 年以来），只有标普自己的日期和涨跌。deep_too：没亮但跌深的也列。"""
    out = []
    for r in rows:
        if r["start"] < pd.Timestamp(start) or (end is not None and r["start"] > pd.Timestamp(end)):
            continue
        if not r["l4"] and not (deep_too and r["deep"]):
            continue
        d = {"peak": str(r["peak"].date()), "depth_pct": _p(r["depth"]), "ended": r["ended"], "deep": r["deep"]}
        for k in ("l4", "l5"):
            q = r[k]
            d[k] = None if not q else {"date": str(q["date"].date()), "at_pct": _p(q["at"]), "further_pct": _p(q["further"])}
        out.append(d)
    return out


def r5_overlap(cap, df: pd.DataFrame, c: M.Ctx, lvl: pd.Series, start=SPLIT) -> dict:
    inp = G9.signal_inputs(df, cap, c)
    entry, extra = inp["R5"]
    _e, on, _b = G9.exposure_path(entry, extra, inp["px"], inp["sma50"], inp["b60"], 0.4, "A")
    m = df.index >= pd.Timestamp(start)
    v = (lvl.reindex(df.index).fillna(0) >= 4).to_numpy(bool)[m]
    r = on[m]
    return {"r5_days": int(r.sum()), "l4_days": int(v.sum()), "both": int((r & v).sum()),
            "r5_covered_pct": _p((r & v).sum() / r.sum()) if r.any() else None,
            "l4_covered_pct": _p((r & v).sum() / v.sum()) if v.any() else None}


def current(lvl: pd.Series) -> dict:
    """数据最后一天按新规则在哪一级、从哪天开始（只用标普收盘）。"""
    v = lvl.to_numpy(int)
    if not len(v) or v[-1] == 0:
        return {"date": str(lvl.index[-1].date()) if len(v) else None, "level": None, "since": None}
    i = len(v) - 1
    while i > 0 and v[i - 1] >= 4:
        i -= 1
    return {"date": str(lvl.index[-1].date()), "level": f"L{v[-1]}", "since": str(lvl.index[i].date())}


# ------------------------------------------------------------------ 总流程
def _b60(df: pd.DataFrame) -> pd.Series:
    return (df["bottom"].where(df["cov_bottom"] >= MIN_COVERAGE) >= 60).fillna(False)


def _stress(df: pd.DataFrame) -> pd.Series:
    return df["level_rule"].map(lambda x: isinstance(x, str) and len(x) > 1 and x[1].isdigit() and int(x[1]) >= 4).astype(bool)


def rule_levels(df: pd.DataFrame, idx: pd.DatetimeIndex) -> pd.Series:
    """现行规则的 L4、L5（0 / 4 / 5），给对照统计用。"""
    v = df["level_rule"].map(lambda x: int(x[1]) if isinstance(x, str) and len(x) > 1 and x[1].isdigit() else 0)
    return v.where(v >= 4, 0).astype(int).reindex(idx).fillna(0).astype(int)


def _levels(code: str, spx: pd.Series, df: pd.DataFrame, **kw) -> pd.Series:
    return price_levels(spx, b60=_b60(df) if code == "乙" else None, stress=_stress(df) if code == "丙" else None, **kw)


def judge(r: dict, has_proxy: bool = True) -> None:
    """按写定的五条判过关，原地写入 r["checks"]、r["passed"]。没有代理版时第 4、5 条没法检验，按没过算。"""
    ev = r["events"]
    al, h1, h2, un = ev["1990 年以来"], ev["1990–2007"], ev["2008 年以后"], ev.get("1928–1949")
    c1 = _ge(al["deep_early_l4_pct"], EARLY_MIN)
    c2 = (ordered(al) and _ge(al["l5"]["p_deep_early_pct"], P5_MIN) and _ge(al["l5"]["p_further5_pct"], FURTHER_MIN)
          and ordered(h1, False) and ordered(h2, False))
    testable = bool(un) and un["l5"]["fired"] >= UNSEEN_MIN_L5
    c3 = testable and ordered(un, False) and _ge(un["l5"]["p_further5_pct"], UNSEEN_FURTHER_MIN)
    c4 = has_proxy and bool((r.get("crit4") or {}).get("ok"))
    rb, loo, rnd = r.get("robust") or [], r.get("loo") or {}, r.get("random") or {}
    c5a = bool(rb) and all(x["ok"] for x in rb)
    c5b = loo.get("n", 0) > 0 and loo["ok_n"] == loo["n"]
    c5c = rnd.get("n", 0) > 0 and rnd["share_as_good_pct"] < RANDOM_MAX
    r["checks"] = {"c1": c1, "c2": c2, "c3": c3, "c3_testable": testable, "c4": c4, "c5": has_proxy and c5a and c5b and c5c,
                   "c5_robust": c5a, "c5_loo": c5b, "c5_random": c5c}
    r["passed"] = all((c1, c2, c3, c4, r["checks"]["c5"]))


def choose(rows: list[dict]) -> str | None:
    by = {r["code"]: r for r in rows}
    main = by["甲"]
    if not main["passed"]:
        return None
    best = "甲"
    px = lambda r, k, f: ((r.get("proxy") or {}).get(k) or {}).get(f)  # noqa: E731
    better = [r for r in rows if r["code"] != "甲" and r["passed"]
              and all(px(r, k, "sharpe") is not None and px(r, k, "sharpe") > px(main, k, "sharpe")
                      for k in ("1993–2007", "2008 年起"))
              and _ge(px(r, "1993 年起", "max_dd_pct"), px(main, "1993 年起", "max_dd_pct"))]
    if better:
        best = max(better, key=lambda r: px(r, "1993 年起", "sharpe"))["code"]
    return best


def run(cap, base: pd.DataFrame, c: M.Ctx, pcap=None, pbase=None, spx_long: pd.Series | None = None,
        n_random: int = N_RANDOM, boot: int = 1000, seed: int = 1414) -> dict:
    t0 = time.time()
    rng = np.random.default_rng(seed)
    has_proxy = pcap is not None and pbase is not None
    spx = c.spx.dropna()
    # 更早的历史接在前面；近年的一律用这次回测的收盘（长历史的缓存可能停在上一次运行那天）
    old = spx_long.dropna() if spx_long is not None else spx.iloc[:0]
    long = pd.concat([old[old.index < spx.index[0]], spx])
    eps = G8.find_episodes(long)
    off = rc.apply(cap, G12.scheme(G12.BASE, table=True))                    # v0.5 现行做法（正式版）
    pro = rc.apply(pcap, G12.scheme(G12.BASE, table=True)) if has_proxy else off
    v05_off, v05_pro = G10._exp(off), G10._exp(pro)
    b3_off, b3_pro = state_caps(off), state_caps(pro)
    base_off, base_pro = _perfs(v05_off, c), _perfs(v05_pro, c)

    rows = []
    for code in CODES:
        lv_o, lv_p = _levels(code, long, off), _levels(code, long, pro)
        er = episode_rows(eps, lv_p, long)
        ev = {"1990 年以来": event_stats(er, "1990-01-02"), "1990–2007": event_stats(er, "1990-01-02", "2007-12-31"),
              "2008 年以后": event_stats(er, SPLIT), "2023 年以后": event_stats(er, "2023-01-01")}      # 最后一段只列出：定门槛时没看过
        if long.index[0] < pd.Timestamp("1950-01-01"):
            ev["1928–1949"] = event_stats(er, *UNSEEN)
        if long.index[0] < pd.Timestamp("1985-01-01"):
            ev["1950–1989"] = event_stats(er, "1950-01-01", "1989-12-31")
        e_o, e_p = level_caps(b3_off, lv_o), level_caps(b3_pro, lv_p)
        r = {"code": code, "name": NAMES[code], "events": ev, "official": _perfs(e_o, c), "proxy": _perfs(e_p, c),
             "segments": {"1990 年以来": segments(lv_p, "1990-01-02"), "2008 年以后": segments(lv_p, SPLIT)},
             "diffs": episode_diffs([x for x in er if x["start"] >= pd.Timestamp("1990-01-02")], e_p, v05_pro, c)}
        r["crit4"] = crit4(r["proxy"], base_pro, r["official"], base_off)
        rb = []
        for label, kw in PERTURB:
            lv = _levels(code, long, pro, **kw)
            st = event_stats(episode_rows(eps, lv, long), "1990-01-02")
            p = M.perf(_ret(level_caps(b3_pro, lv), c), c.rf, *PERIODS["1993 年起"])
            q = base_pro["1993 年起"]
            rb.append({"name": label, "base_pct": st["base_pct"], "p4_pct": st["l4"]["p_deep_early_pct"],
                       "p5_pct": st["l5"]["p_deep_early_pct"], "further5_pct": st["l5"]["p_further5_pct"],
                       "sharpe": p.get("sharpe"), "max_dd_pct": p.get("max_dd_pct"), "cagr_pct": p.get("cagr_pct"),
                       "ok": bool(ordered(st) and None not in (p.get("max_dd_pct"), q.get("max_dd_pct"))
                                  and p["max_dd_pct"] > q["max_dd_pct"]
                                  and _ge(p.get("sharpe"), q.get("sharpe"), ROBUST_SHARPE_SLACK))})
        r["robust"] = rb
        r["loo"] = leave_one_out(e_p, v05_pro, c)
        r["random"] = random_shift(b3_pro, lv_p, c, n_random, rng)
        r["boot"] = sharpe_diff_boot(G8._exp_frame(e_p), G8._exp_frame(v05_pro), c, "1993-02-01", None, boot, rng) if boot else {}
        if code == "甲":
            r["table"] = table_rows(er)
            r["table_unseen"] = table_rows(er, *UNSEEN, deep_too=True) if "1928–1949" in ev else []
            r["current"] = current(lv_p)
            r["r5_overlap"] = r5_overlap(cap, off, c, lv_o)
        judge(r, has_proxy)
        rows.append(r)

    # 仓位做法对照（只列出）
    bh = _ret(pd.Series(1.0, index=base.index), c)
    pos = {}
    for ver, cp, df, v05, b3 in (("proxy", pcap, pro, v05_pro, b3_pro), ("official", cap, off, v05_off, b3_off)):
        if ver == "proxy" and not has_proxy:
            continue
        var = {"v0.5 现行做法": v05, "v0.5，原来的 L4、L5 不参与": b3}
        for code in CODES:
            var[f"v0.5 + {code}"] = level_caps(b3, _levels(code, long, df))
        for lv in (0.6, 0.4):
            r5 = G10.r5_path(cp, df, c, lv)
            var[f"v0.5 + R5 降到 {int(lv * 100)}%"] = v05.where(r5 >= 1 - 1e-9, np.minimum(v05, r5))
        sma = spx.rolling(200, min_periods=200).mean().reindex(df.index)
        px = spx.reindex(df.index)
        var["对照：只看 200 日线"] = (px > sma).astype(float).where(sma.notna(), 1.0)
        var["对照：买入持有"] = pd.Series(1.0, index=df.index)
        out = []
        for name, e in var.items():
            ret = _ret(e, c)
            out.append({"name": name, **{tag: M.perf(ret, c.rf, a, b, exposure=e) for tag, (a, b) in PERIODS.items()},
                        "crises": G9.crisis_rows(ret, bh, "1993-02-01")})
        pos[ver] = {"rows": out}

    b0 = base_pro.get("1993 年起") or {}
    chosen = choose(rows)
    known = pro["level_rule"].dropna()
    cur = None
    if len(known):
        lv0, first = rule_levels(pro, long.index), known.index[0]
        r0 = [r for r in episode_rows(eps, lv0, long) if r["start"] >= first]
        cur = {"from": str(first.date()), "events": event_stats(r0), "segments": segments(lv0, first), "table": table_rows(r0)}
    res = {"definition": {"d4": D4, "d5": D5, "slope_win": SLOPE_WIN, "release": RELEASE, "names": NAMES,
                          "early_min": EARLY_MIN, "p5_min": P5_MIN, "further_min": FURTHER_MIN, "unseen": list(UNSEEN),
                          "unseen_min_l5": UNSEEN_MIN_L5, "unseen_further_min": UNSEEN_FURTHER_MIN, "dd_margin": DD_MARGIN, "cagr_gap": CAGR_GAP,
                          "robust_slack": ROBUST_SHARPE_SLACK, "random_max_pct": RANDOM_MAX, "n_random": n_random,
                          "has_proxy": has_proxy, "long_from": str(long.index[0].date()), "to": str(long.index[-1].date())},
           "rows": rows, "chosen": chosen, "passed": chosen is not None, "current_rule": cur, "positions": pos,
           "selfcheck": {"v05_proxy": {k: b0.get(k) for k in RUN8_BASE}, "run8": RUN8_BASE,
                         "same": bool(has_proxy and all(b0.get(k) is not None and abs(b0[k] - v) <= t for (k, v), t in
                                                        zip(RUN8_BASE.items(), (0.05, 0.05, 0.01))))}}
    res["seconds"] = round(time.time() - t0, 1)
    return res

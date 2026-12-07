"""第 3 次运行用的检验指标：给定逐日结果（recombine.apply 的输出）和时间段，算出各读数的关键数字。

和 evaluate.py 的检验口径相同（覆盖率 70% 门槛、10% 回撤、独立样本等），但做成可调门槛、可按时间段切分的
小函数，供维度去留、门槛挪动、规则比较、选/验分段和随机对照反复调用。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from monitor.rules import MIN_COVERAGE

from .evaluate import (BORROW_SPREAD, COST_PER_UNIT, DD_EVENT, H1M, H3M, H6M, H12M, clusters, drawdown_episodes,
                       fwd_maxdd, fwd_return, fwd_vol, new_low_within, spearman)


@dataclass
class Ctx:
    idx: pd.DatetimeIndex
    spx: pd.Series
    r: dict                 # 前瞻收益 {21, 63, 126, 252}
    v: dict                 # 前瞻波动 {21, 63}
    dd63: pd.Series
    dd126: pd.Series
    nl63: pd.Series         # 之后 3 个月内是否再创新低
    dist20: pd.Series       # 标普相对 20 日线
    dist200: pd.Series
    dd_now: pd.Series       # 离 52 周高点的回撤（正数）
    spy_ret: pd.Series      # SPY 含分红的日收益
    rf: pd.Series           # 日无风险收益
    episodes: list


def make_ctx(idx: pd.DatetimeIndex, spx_full: pd.Series, spy_full: pd.Series | None, dtb3: pd.Series | None) -> Ctx:
    spx = spx_full.dropna()
    al = lambda s: s.reindex(idx)  # noqa: E731
    sma20 = spx.rolling(20, min_periods=20).mean()
    sma200 = spx.rolling(200, min_periods=200).mean()
    hi = spx.rolling(252, min_periods=200).max()
    if spy_full is not None:
        spy_ret = spy_full.dropna().pct_change().reindex(idx)
    else:
        spy_ret = pd.Series(np.nan, index=idx)
    rf = (dtb3.reindex(idx, method="ffill") / 100 / 252).fillna(0) if dtb3 is not None and len(dtb3) \
        else pd.Series(0.0, index=idx)
    return Ctx(idx=idx, spx=spx, r={h: al(fwd_return(spx, h)) for h in (H1M, H3M, H6M, H12M)},
               v={h: al(fwd_vol(spx, h)) for h in (H1M, H3M)}, dd63=al(fwd_maxdd(spx, H3M)),
               dd126=al(fwd_maxdd(spx, H6M)), nl63=al(new_low_within(spx, H3M)),
               dist20=al(spx / sma20 - 1), dist200=al(spx / sma200 - 1), dd_now=al(1 - spx / hi),
               spy_ret=spy_ret, rf=rf, episodes=drawdown_episodes(spx))


def _cut(s: pd.Series, start, end) -> pd.Series:
    if start:
        s = s[s.index >= pd.Timestamp(start)]
    if end:
        s = s[s.index <= pd.Timestamp(end)]
    return s


def _r(x, n=2):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), n)


def _p(x):
    return _r(None if x is None else float(x) * 100, 2)


# ------------------------------------------------------------------ 趋势
def trend(df, c: Ctx, key: str, h: int, start=None, end=None) -> dict:
    score = df[key].where(df[f"cov_{key}"] >= MIN_COVERAGE)
    naive = c.dist20 if h == H1M else c.dist200
    s, f, v, nv = (_cut(x, start, end) for x in (score, c.r[h], c.v[h], naive))
    ok = s.notna() & f.notna()
    if ok.sum() < 250:
        return {"days": int(ok.sum()), "note": "有效天数不足 250"}
    s, f, v, nv = s[ok], f[ok], v[ok], nv[ok]
    strong, weak = s >= 55, s < 45
    return {"days": int(ok.sum()), "indep": int(ok.sum() // h),
            "sp_ret": spearman(s, f), "sp_vol": spearman(s, v),
            "naive_sp_ret": spearman(nv, f), "naive_sp_vol": spearman(nv, v),
            "strong_minus_weak_pct": _p(f[strong].mean() - f[weak].mean()) if strong.any() and weak.any() else None,
            "naive_above_minus_below_pct": _p(f[nv > 0].mean() - f[nv <= 0].mean())
            if (nv > 0).any() and (nv <= 0).any() else None}


# ------------------------------------------------------------------ 顶部
def top(df, c: Ctx, start=None, end=None, thr: float = 70, col: str = "top_trigger", need_cov: bool = True,
        signal: pd.Series | None = None) -> dict:
    cov_col = "cov_" + col if col in ("top_trigger", "top_fragility") else "top_cov"
    ok = c.dd126.notna()
    if need_cov:
        ok &= df[cov_col] >= MIN_COVERAGE
    else:
        ok &= df[col].notna()
    ok = _cut(ok, start, end)
    ok = ok[ok]
    if len(ok) < 250:
        return {"days": 0, "note": "有效天数不足 250"}
    idx = ok.index
    d6, d3 = c.dd126[idx], c.dd63[idx]
    base6, base3 = (d6 <= DD_EVENT).mean(), (d3 <= DD_EVENT).mean()
    sig = (df[col] >= thr) if signal is None else signal
    sig = sig.reindex(idx).fillna(False).astype(bool)
    out = {"valid_days": int(len(idx)), "valid_from": str(idx[0].date()), "base_6m_pct": _p(base6),
           "days": int(sig.sum())}
    naive = (df["spx_close"] < df["spx_sma200"]).reindex(idx).fillna(False)
    out["naive200_lift_6m"] = _r((d6[naive] <= DD_EVENT).mean() / base6) if naive.any() and base6 else None
    if not sig.any():
        return out
    p6, p3 = (d6[sig] <= DD_EVENT).mean(), (d3[sig] <= DD_EVENT).mean()
    cl = clusters(sig.reindex(df.index).fillna(False))
    cl = [x for x in cl if x[0] in idx]
    pos = {d: i for i, d in enumerate(df.index)}
    eps = [e for e in c.episodes if idx[0] <= e["peak"] <= idx[-1] and e["peak"] in pos]
    warned = []
    for e in eps:
        i = pos[e["peak"]]
        w = df.index[max(0, i - H6M):i + 1]
        hits = [d for d in w if bool(sig.get(d, False))]
        warned.append(bool(hits))
    out.update({"p_dd10_6m_pct": _p(p6), "p_dd10_3m_pct": _p(p3), "lift_6m": _r(p6 / base6) if base6 else None,
                "lift_3m": _r(p3 / base3) if base3 else None, "clusters": len(cl),
                "false_clusters": sum(1 for a, _b in cl if not (c.dd126.get(a, np.nan) <= DD_EVENT)),
                "episodes": len(eps), "warned": int(sum(warned)),
                "warned_share_pct": _p(np.mean(warned)) if warned else None})
    return out


# ------------------------------------------------------------------ 底部
def bottom(df, c: Ctx, start=None, end=None, thr: float = 60, signal: pd.Series | None = None) -> dict:
    ok = (df["cov_bottom"] >= MIN_COVERAGE) & c.r[H6M].notna()
    ok = _cut(ok, start, end)
    ok = ok[ok]
    if len(ok) < 250:
        return {"days": 0, "note": "有效天数不足 250"}
    idx = ok.index
    sig = (df["bottom"] >= thr) if signal is None else signal
    sig = sig.reindex(idx).fillna(False).astype(bool)
    ctrl = (c.dd_now[idx] >= 0.10)
    r6, nl = c.r[H6M][idx], c.nl63[idx]
    out = {"valid_days": int(len(idx)), "days": int(sig.sum()),
           "ctrl_win6_pct": _p((r6[ctrl] > 0).mean()) if ctrl.any() else None,
           "ctrl_newlow_pct": _p(nl[ctrl].mean()) if ctrl.any() else None}
    if sig.any():
        cl = [x for x in clusters(sig.reindex(df.index).fillna(False)) if x[0] in idx]
        out.update({"clusters": len(cl), "win6_pct": _p((r6[sig] > 0).mean()), "mean6_pct": _p(r6[sig].mean()),
                    "win12_pct": _p((c.r[H12M][idx][sig].dropna() > 0).mean()) if c.r[H12M][idx][sig].notna().any() else None,
                    "newlow_pct": _p(nl[sig].mean())})
    return out


# ------------------------------------------------------------------ 系统性风险
def systemic(df, c: Ctx, start=None, end=None) -> dict:
    lv = _cut(df["level_rule"], start, end)
    d3 = c.dd63.reindex(lv.index)
    ok = lv.notna() & d3.notna()
    if ok.sum() < 250:
        return {"days": int(ok.sum()), "note": "有效天数不足 250"}
    lv, d3 = lv[ok], d3[ok]
    num = lv.str[1].astype(int)
    out = {"days": int(ok.sum()), "levels": {}}
    for k in range(1, 6):
        m = num == k
        out["levels"][f"L{k}"] = {"days": int(m.sum()), "p_dd10_3m_pct": _p((d3[m] <= DD_EVENT).mean()) if m.any() else None}
    hi, lo = num >= 4, num <= 3
    out["p_hi"] = _p((d3[hi] <= DD_EVENT).mean()) if hi.any() else None
    out["p_lo"] = _p((d3[lo] <= DD_EVENT).mean()) if lo.any() else None
    out["sp_level_dd"] = spearman(num, -d3)
    ps = [out["levels"][f"L{k}"]["p_dd10_3m_pct"] for k in range(1, 6) if out["levels"][f"L{k}"]["days"] >= 20]
    out["monotonic"] = all(a <= b for a, b in zip(ps, ps[1:])) if len(ps) >= 2 else None
    return out


# ------------------------------------------------------------------ 市场状态
def state(df, c: Ctx, start=None, end=None) -> dict:
    st = _cut(df["market_state"].fillna("无"), start, end)
    if not len(st):
        return {}
    dd = c.dd_now.reindex(st.index)
    years = len(st) / 252
    runs, cur, n = [], None, 0
    for v in st:
        if v == cur:
            n += 1
        else:
            if cur == "熊市":
                runs.append(n)
            cur, n = v, 1
    if cur == "熊市":
        runs.append(n)
    changes = int((st != st.shift()).sum() - 1)
    pos = {d: i for i, d in enumerate(df.index)}
    exits = [d for d, prev, now in zip(st.index[1:], st.iloc[:-1], st.iloc[1:]) if prev == "熊市" and now != "熊市"]
    false_exits = sum(1 for d in exits if c.dd63.get(d, np.nan) <= DD_EVENT)
    new_high = dd <= 1e-9
    bear = st == "熊市"
    bull = st == "牛市"
    return {"bear_days": int(bear.sum()), "bull_days": int(bull.sum()),
            "bear_max_run": max(runs) if runs else 0, "bear_avg_run": _r(np.mean(runs), 0) if runs else 0,
            "bear_near_high_pct": _p(((dd <= 0.03) & bear).sum() / bear.sum()) if bear.any() else None,
            "bull_deep_dd_days": int(((dd >= 0.15) & bull).sum()),
            "changes_per_year": _r(changes / years, 1) if years else None,
            "bear_exits": len(exits), "bear_false_exits": false_exits,
            "new_high_bull_pct": _p((bull & new_high).sum() / new_high.sum()) if new_high.any() else None,
            "unknown_days": int((st == "未定").sum())}


# ------------------------------------------------------------------ 仓位档位
def tier_returns(df, c: Ctx, exposure: pd.Series | None = None, delay: int = 0) -> pd.Series:
    e = (df["exposure"] / 100).astype(float) if exposure is None else exposure
    e = e.fillna(1.0)
    if delay:
        e = e.shift(delay).fillna(1.0)
    ep = e.shift(1)
    r = c.spy_ret
    ret = ep * r + (1 - ep) * c.rf - (ep - 1).clip(lower=0) * BORROW_SPREAD / 252 - (e - ep).abs() * COST_PER_UNIT
    return ret.dropna()


def perf(ret: pd.Series, rf: pd.Series, start=None, end=None, exposure: pd.Series | None = None) -> dict:
    ret = _cut(ret, start, end)
    if len(ret) < 252:
        return {"note": "不足一年"}
    eq = (1 + ret).cumprod()
    years = len(ret) / 252
    cagr = eq.iloc[-1] ** (1 / years) - 1
    ex = ret - rf.reindex(ret.index).fillna(0)
    sharpe = ex.mean() / ex.std() * math.sqrt(252) if ex.std() > 0 else np.nan
    mdd = (eq / eq.cummax() - 1).min()
    out = {"cagr_pct": _p(cagr), "max_dd_pct": _p(mdd), "sharpe": _r(sharpe), "vol_pct": _p(ret.std() * math.sqrt(252)),
           "calmar": _r(cagr / -mdd) if mdd < 0 else None}
    if exposure is not None:
        e = exposure.reindex(ret.index).fillna(1.0)
        out["avg_exposure_pct"] = _p(e.mean())
        out["changes_per_year"] = _r(int((e.diff().abs() > 1e-9).sum()) / years, 1)
    return out


def tier(df, c: Ctx, start=None, end=None, delay: int = 0) -> dict:
    e = (df["exposure"] / 100).astype(float)
    ret = tier_returns(df, c, delay=delay)
    out = perf(ret, c.rf, start, end, exposure=e.fillna(1.0))
    bh = perf(c.spy_ret.dropna(), c.rf, start, end)
    out["bh_sharpe"], out["bh_max_dd_pct"], out["bh_cagr_pct"] = bh.get("sharpe"), bh.get("max_dd_pct"), bh.get("cagr_pct")
    out["no_tier_days"] = int(_cut(e, start, end).isna().sum())
    return out

"""检验模块：按说明书第 12 节的评价方法，逐项检验各评分事后准不准，并和朴素基准比较。

只输出汇总统计（分组均值、概率、次数），不输出逐日序列。
覆盖率低于管线门槛（MIN_COVERAGE）的日子，报告本来就不据此下结论，检验里同样剔除。
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from monitor.rules import BANDS, MIN_COVERAGE

H1M, H3M, H6M, H12M = 21, 63, 126, 252
DD_EVENT = -0.10              # "10% 以上回撤"
COST_PER_UNIT = 0.0005        # 仓位每变动 100%，交易成本 0.05%
BORROW_SPREAD = 0.015         # 仓位超过 100% 的部分，借款成本 = 3 个月国库券 + 1.5%
VIX_RULE = 25                 # VIX 阈值规则：VIX 不高于 25 满仓，否则空仓
PERIODS = [("全部", None, None), ("2008 年以前", None, "2007-12-31"),
           ("2008–2016", "2008-01-01", "2016-12-31"), ("2017 年以后", "2017-01-01", None)]


# ------------------------------------------------------------------ 前瞻量
def fwd_return(close: pd.Series, h: int) -> pd.Series:
    return close.shift(-h) / close - 1


def fwd_maxdd(close: pd.Series, h: int) -> pd.Series:
    """t 到 t+h 之间、从 t 起算的最大回撤（窗口内的峰值到谷值）。窗口不完整的记为 NaN。"""
    a = close.to_numpy(dtype=float)
    out = np.full(len(a), np.nan)
    for i in range(len(a) - h):
        w = a[i:i + h + 1]
        out[i] = (w / np.maximum.accumulate(w)).min() - 1
    return pd.Series(out, index=close.index)


def fwd_vol(close: pd.Series, h: int) -> pd.Series:
    r = close.pct_change()
    v = r[::-1].rolling(h, min_periods=h).std()[::-1].shift(-1)
    return v * math.sqrt(252)


def new_low_within(close: pd.Series, h: int, lookback: int = H3M) -> pd.Series:
    """之后 h 天内是否跌破此前 lookback 天（含当天）的最低收盘。"""
    past_min = close.rolling(lookback, min_periods=lookback).min()
    fut_min = close[::-1].rolling(h, min_periods=h).min()[::-1].shift(-1)
    out = (fut_min < past_min).astype(float)
    out[fut_min.isna() | past_min.isna()] = np.nan
    return out


def spearman(a: pd.Series, b: pd.Series) -> float | None:
    df = pd.concat([a, b], axis=1).dropna()
    if len(df) < 30:
        return None
    r = df.rank()
    return round(float(r.iloc[:, 0].corr(r.iloc[:, 1])), 3)


def _period(s, start, end):
    if start:
        s = s[s.index >= pd.Timestamp(start)]
    if end:
        s = s[s.index <= pd.Timestamp(end)]
    return s


def _pct(x):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x) * 100, 2)


def clusters(signal: pd.Series, gap: int = H1M) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """把信号日并成"信号段"：相隔不超过 gap 个交易日的算同一段。"""
    days = list(signal[signal.fillna(False).astype(bool)].index)
    if not days:
        return []
    pos = {d: i for i, d in enumerate(signal.index)}
    out, start, prev = [], days[0], days[0]
    for d in days[1:]:
        if pos[d] - pos[prev] > gap:
            out.append((start, prev))
            start = d
        prev = d
    out.append((start, prev))
    return out


def drawdown_episodes(close: pd.Series, threshold: float = DD_EVENT) -> list[dict]:
    """标普从前高回撤达到 threshold 的每一段：前高日期、首次达到门槛的日期、谷底日期与深度。"""
    peak = close.cummax()
    dd = close / peak - 1
    eps, in_ep, ep = [], False, None
    for d, v in dd.items():
        if not in_ep and v <= threshold:
            pk_val = peak[d]
            pk_date = close[:d][close[:d] == pk_val].index[-1]
            ep = {"peak": pk_date, "cross": d, "trough": d, "depth": v}
            in_ep = True
        elif in_ep:
            if v < ep["depth"]:
                ep["depth"], ep["trough"] = v, d
            if v == 0:
                eps.append(ep)
                in_ep = False
    if in_ep:
        eps.append(ep)
    return eps


# ------------------------------------------------------------------ 各评分的检验
def band_of(kind: str, s: float) -> str:
    for lo, name in BANDS[kind]:
        if s >= lo:
            return name
    return BANDS[kind][-1][1]


def eval_trend(df, spx, key, horizon):
    """趋势强度：分数分档后的前瞻收益、上涨比例、波动；和 200 日线规则比较。"""
    cov_ok = df[f"cov_{key}"] >= MIN_COVERAGE
    score = df[key].where(cov_ok)
    fr = fwd_return(spx, horizon).reindex(df.index)
    fv = fwd_vol(spx, horizon).reindex(df.index)
    dist200 = (df["spx_close"] / df["spx_sma200"] - 1)
    res = {"key": key, "horizon_days": horizon, "periods": []}
    for name, a, b in PERIODS:
        s, f, v, d200 = (_period(x, a, b) for x in (score, fr, fv, dist200))
        valid = s.notna() & f.notna()
        if valid.sum() < 250:
            res["periods"].append({"period": name, "days": int(valid.sum()), "note": "有效天数不足 250，不检验"})
            continue
        bands = []
        groups = s[valid].map(lambda x: band_of("trend", x))
        for _lo, bname in BANDS["trend"]:
            m = groups == bname
            idx = groups[m].index
            if len(idx) == 0:
                bands.append({"band": bname, "days": 0})
                continue
            bands.append({"band": bname, "days": int(len(idx)), "fwd_mean_pct": _pct(f[idx].mean()),
                          "fwd_median_pct": _pct(f[idx].median()), "up_share_pct": _pct((f[idx] > 0).mean()),
                          "fwd_vol_pct": _pct(v[idx].mean())})
        above = d200[valid] > 0
        base = {"above_days": int(above.sum()), "above_fwd_mean_pct": _pct(f[valid][above].mean()),
                "below_days": int((~above).sum()), "below_fwd_mean_pct": _pct(f[valid][~above].mean()),
                "above_up_share_pct": _pct((f[valid][above] > 0).mean()),
                "below_up_share_pct": _pct((f[valid][~above] > 0).mean())}
        strong, weak = s[valid] >= 55, s[valid] < 45
        res["periods"].append({
            "period": name, "days": int(valid.sum()), "independent_samples": int(valid.sum() // horizon),
            "spearman_score": spearman(s[valid], f[valid]),
            "spearman_200dma": spearman(d200[valid], f[valid]),
            "spearman_score_vs_vol": spearman(s[valid], v[valid]),
            "strong_minus_weak_pct": _pct(f[valid][strong].mean() - f[valid][weak].mean())
            if strong.any() and weak.any() else None,
            "above_minus_below_200dma_pct": _pct(f[valid][above].mean() - f[valid][~above].mean())
            if above.any() and (~above).any() else None,
            "bands": bands, "baseline_200dma": base})
    return res


def _event_stats(signal, dd63, dd126):
    m = signal.fillna(False).astype(bool)
    n = int(m.sum())
    if n == 0:
        return {"days": 0}
    return {"days": n, "p_dd10_3m_pct": _pct((dd63[m] <= DD_EVENT).mean()),
            "p_dd10_6m_pct": _pct((dd126[m] <= DD_EVENT).mean()), "clusters": len(clusters(signal))}


def eval_top(df, spx, vix):
    """顶部风险：信号出现后 3/6 个月内出现 10% 以上回撤的概率，对比平时。

    脆弱度的免费数据覆盖率最多 50%（缺 FactSet 估值和 FINRA 融资），按 70% 门槛整段都不合格，
    所以这里各信号按自己的覆盖率判断：触发信号要求覆盖率达标；总分和脆弱度照算，但标明"覆盖率不足"。
    """
    dd63 = fwd_maxdd(spx, H3M).reindex(df.index)
    dd126 = fwd_maxdd(spx, H6M).reindex(df.index)
    out = {"periods": [], "top_cov_ok_share_pct": _pct((df["top_cov"] >= MIN_COVERAGE).mean()),
           "fragility_cov_max": float(df["cov_top_fragility"].max()) if df["cov_top_fragility"].notna().any() else None}
    trig_ok = df["cov_top_trigger"] >= MIN_COVERAGE
    for name, a, b in PERIODS:
        p = lambda x: _period(x, a, b)  # noqa: E731
        valid = p(df["top_risk"].notna() & dd126.notna())
        if valid.sum() < 250:
            out["periods"].append({"period": name, "days": int(valid.sum()), "note": "有效天数不足 250，不检验"})
            continue
        d63, d126 = p(dd63)[valid], p(dd126)[valid]
        base = {"days": int(valid.sum()), "p_dd10_3m_pct": _pct((d63 <= DD_EVENT).mean()),
                "p_dd10_6m_pct": _pct((d126 <= DD_EVENT).mean())}
        top70 = (p(df["top_risk"]) >= 70)[valid]
        trig70 = ((p(df["top_trigger"]) >= 70) & p(trig_ok))[valid]
        sigs = {
            "顶部风险 ≥ 70（覆盖率不足）": top70,
            "顶部风险 ≥ 60（覆盖率不足）": (p(df["top_risk"]) >= 60)[valid],
            "触发信号 ≥ 70": trig70,
            "触发信号 ≥ 60": ((p(df["top_trigger"]) >= 60) & p(trig_ok))[valid],
            "脆弱度 ≥ 70（覆盖率不足）": (p(df["top_fragility"]) >= 70)[valid],
            "朴素：标普跌破 200 日线": (p(df["spx_close"]) < p(df["spx_sma200"]))[valid],
            f"朴素：VIX 高于 {VIX_RULE}": (p(vix.reindex(df.index)) > VIX_RULE)[valid],
        }
        rows = {}
        for k, sg in sigs.items():
            st = _event_stats(sg, d63, d126)
            if st.get("days") and base["p_dd10_6m_pct"]:
                st["lift_6m"] = round(st["p_dd10_6m_pct"] / base["p_dd10_6m_pct"], 2)
                st["lift_3m"] = round(st["p_dd10_3m_pct"] / base["p_dd10_3m_pct"], 2) if base["p_dd10_3m_pct"] else None
            rows[k] = st
        # 提前量与漏报：每一段 10% 以上回撤，前高之前 6 个月内有没有出现过顶部风险 ≥ 70 或触发信号 ≥ 70
        pos = {d: i for i, d in enumerate(df.index)}
        ep_rows = []
        for e in drawdown_episodes(spx.dropna()):
            if not (valid.index[0] <= e["peak"] <= valid.index[-1]) or e["peak"] not in pos:
                continue
            i = pos[e["peak"]]
            window = df.index[max(0, i - H6M):i + 1]
            row = {"peak": str(e["peak"].date()), "trough": str(e["trough"].date()), "depth_pct": _pct(e["depth"])}
            for tag, sg in (("top", top70), ("trigger", trig70)):
                hits = [d for d in window if bool(sg.get(d, False))]
                row[f"{tag}_warned"] = bool(hits)
                row[f"{tag}_lead_days"] = (i - pos[hits[0]]) if hits else None
            ep_rows.append(row)
        cl = {"top": clusters(top70), "trigger": clusters(trig70)}
        false = {k: sum(1 for c0, _c1 in v if not (d126.get(c0, np.nan) <= DD_EVENT)) for k, v in cl.items()}
        out["periods"].append({
            "period": name, "base": base, "signals": rows, "episodes": ep_rows,
            "warned_share_pct": {k: (_pct(np.mean([r[f"{k}_warned"] for r in ep_rows])) if ep_rows else None)
                                 for k in ("top", "trigger")},
            "signal_clusters": {k: len(v) for k, v in cl.items()}, "false_alarm_clusters": false})
    return out


def eval_bottom(df, spx, vix):
    fr = {h: fwd_return(spx, h).reindex(df.index) for h in (H3M, H6M, H12M)}
    nl = new_low_within(spx, H3M).reindex(df.index)
    dd52 = (1 - spx / spx.rolling(252, min_periods=200).max()).reindex(df.index)
    cov_ok = df["cov_bottom"] >= MIN_COVERAGE
    out = {"periods": []}
    for name, a, b in PERIODS:
        p = lambda x: _period(x, a, b)  # noqa: E731
        valid = p(cov_ok & df["bottom"].notna() & fr[H3M].notna())
        if valid.sum() < 250:
            out["periods"].append({"period": name, "days": int(valid.sum()), "note": "有效天数不足 250，不检验"})
            continue
        sigs = {
            "底部形成 ≥ 60": p(df["bottom"])[valid] >= 60,
            "底部形成 ≥ 50": p(df["bottom"])[valid] >= 50,
            "对照：回撤 10% 以上的所有日子": p(dd52)[valid] >= 0.10,
            "朴素：VIX 高于 30": (p(vix.reindex(df.index)) > 30)[valid],
            "朴素：回撤 20% 以上": p(dd52)[valid] >= 0.20,
        }
        rows = {}
        for k, sg in sigs.items():
            m = sg.fillna(False).astype(bool)
            if not m.any():
                rows[k] = {"days": 0}
                continue
            r = {"days": int(m.sum()), "clusters": len(clusters(sg))}
            for h in (H3M, H6M, H12M):
                f = p(fr[h])[valid][m].dropna()
                r[f"fwd{h}_mean_pct"] = _pct(f.mean()) if len(f) else None
                r[f"fwd{h}_win_pct"] = _pct((f > 0).mean()) if len(f) else None
            n = p(nl)[valid][m].dropna()
            r["p_new_low_3m_pct"] = _pct(n.mean()) if len(n) else None
            rows[k] = r
        out["periods"].append({"period": name, "days": int(valid.sum()), "signals": rows})
    return out


def eval_systemic(df, spx):
    dd63 = fwd_maxdd(spx, H3M).reindex(df.index)
    vol63 = fwd_vol(spx, H3M).reindex(df.index)
    out = {"periods": []}
    for name, a, b in PERIODS:
        p = lambda x: _period(x, a, b)  # noqa: E731
        lv = p(df["level_rule"])
        valid = lv.notna() & p(dd63).notna()
        if valid.sum() < 250:
            out["periods"].append({"period": name, "days": int(valid.sum()), "note": "有效天数不足 250，不检验"})
            continue
        rows, means = [], []
        for L in ("L1", "L2", "L3", "L4", "L5"):
            m = valid & (lv == L)
            if not m.any():
                rows.append({"level": L, "days": 0})
                continue
            d = p(dd63)[m]
            rows.append({"level": L, "days": int(m.sum()), "dd3m_mean_pct": _pct(d.mean()),
                         "dd3m_median_pct": _pct(d.median()), "dd3m_worst10_pct": _pct(d.quantile(0.10)),
                         "p_dd10_3m_pct": _pct((d <= DD_EVENT).mean()), "vol3m_pct": _pct(p(vol63)[m].mean())})
            means.append(d.mean())
        mono = all(x >= y for x, y in zip(means, means[1:])) if len(means) >= 2 else None
        lv_num = lv[valid].str[1].astype(int)
        out["periods"].append({"period": name, "days": int(valid.sum()), "levels": rows,
                               "monotonic": mono, "spearman_level_vs_dd": spearman(lv_num, -p(dd63)[valid])})
    return out


# ------------------------------------------------------------------ 仓位档位模拟
def simulate(df, spy, spx, vix, dtb3):
    """按仓位档位表的总敞口上限持有 SPY（含分红），和三个朴素基准比较。收盘定仓位，次日生效。"""
    r = spy.pct_change().reindex(df.index)
    rf = (dtb3.reindex(df.index, method="ffill") / 100 / 252).fillna(0)
    sma200 = spx.rolling(200, min_periods=200).mean().reindex(df.index)
    close = spx.reindex(df.index)
    exp_tier = (df["exposure"] / 100).astype(float)
    exp = {
        "仓位档位表": exp_tier.fillna(1.0),
        "买入持有": pd.Series(1.0, index=df.index),
        "200 日线规则": (close > sma200).astype(float).where(sma200.notna(), 1.0),
        f"VIX 阈值规则（≤{VIX_RULE} 满仓）": (vix.reindex(df.index) <= VIX_RULE).astype(float).where(vix.reindex(df.index).notna(), 1.0),
    }
    start = r.dropna().index[0]
    out = {"note": "收盘定仓位、次日生效；SPY 含分红；现金收益按 3 个月国库券；超过 100% 的部分按国库券 + 1.5% 计借款成本；"
                   "仓位每变动 100% 计 0.05% 交易成本。没有仓位档位的日子（数据不足）按满仓计。",
           "start": str(start.date()), "no_tier_days": int(exp_tier.loc[start:].isna().sum()), "periods": []}
    for name, a, b in PERIODS:
        lo = max(start, pd.Timestamp(a)) if a else start
        hi = pd.Timestamp(b) if b else df.index[-1]
        if hi <= lo or (hi - lo).days < 365:
            continue
        rows = {}
        for k, e in exp.items():
            e_prev = e.shift(1)
            ret = e_prev * r + (1 - e_prev) * rf - (e_prev - 1).clip(lower=0) * BORROW_SPREAD / 252 \
                - (e - e_prev).abs() * COST_PER_UNIT
            ret = ret.loc[lo:hi].dropna()
            rows[k] = perf(ret, rf.loc[ret.index], e.loc[ret.index])
        out["periods"].append({"period": name, "from": str(lo.date()), "to": str(hi.date()), "strategies": rows})
    return out


def perf(ret: pd.Series, rf: pd.Series, exposure: pd.Series) -> dict:
    eq = (1 + ret).cumprod()
    years = len(ret) / 252
    cagr = eq.iloc[-1] ** (1 / years) - 1 if years > 0 else np.nan
    vol = ret.std() * math.sqrt(252)
    ex = ret - rf
    sharpe = ex.mean() / ex.std() * math.sqrt(252) if ex.std() > 0 else np.nan
    mdd = (eq / eq.cummax() - 1).min()
    switches = int((exposure.diff().abs() > 1e-9).sum())
    return {"cagr_pct": _pct(cagr), "vol_pct": _pct(vol), "max_dd_pct": _pct(mdd), "sharpe": round(float(sharpe), 2),
            "calmar": round(float(cagr / -mdd), 2) if mdd < 0 else None, "avg_exposure_pct": _pct(exposure.mean()),
            "changes_per_year": round(switches / years, 1) if years else None}


# ------------------------------------------------------------------ 覆盖率
def coverage_table(df):
    keys = [c[4:] for c in df.columns if c.startswith("cov_") and c != "cov_"]
    out = {}
    for k in keys:
        s = df[f"cov_{k}"]
        by = {}
        for dec in range(1990, 2030, 10):
            m = (s.index.year >= dec) & (s.index.year < dec + 10)
            if m.any():
                by[f"{dec}s"] = {"mean_cov_pct": round(float(s[m].mean()), 1),
                                 "share_ok_pct": round(float((s[m] >= MIN_COVERAGE).mean() * 100), 1)}
        ok = s[s >= MIN_COVERAGE]
        out[k] = {"first_ok_date": str(ok.index[0].date()) if len(ok) else None, "by_decade": by}
    return out


def yearly_profile(df) -> list[dict]:
    rows = []
    for y, g in df.groupby(df.index.year):
        r = {"year": int(y), "days": int(len(g))}
        for k in ("short_trend", "mid_trend", "top_fragility", "top_trigger", "bottom", "systemic"):
            r[f"cov_{k}"] = round(float(g[f"cov_{k}"].mean()), 0)
        r["levels"] = {str(k): int(v) for k, v in g["level_rule"].fillna("无").value_counts().items()}
        r["states"] = {str(k): int(v) for k, v in g["market_state"].fillna("无").value_counts().items()}
        r["tiers"] = {str(int(k)) if pd.notna(k) else "无": int(v) for k, v in g["tier"].value_counts(dropna=False).items()}
        r["avg_exposure_pct"] = round(float(g["exposure"].astype(float).fillna(100).mean()), 0)
        rows.append(r)
    return rows


CRISES = [("2000–2002 科网泡沫", "2000-01-01", "2002-12-31"), ("2007–2009 金融危机", "2007-06-01", "2009-06-30"),
          ("2011 欧债", "2011-05-01", "2011-12-31"), ("2015–2016", "2015-06-01", "2016-03-31"),
          ("2018 年四季度", "2018-09-01", "2019-02-28"), ("2020 疫情", "2020-01-01", "2020-07-31"),
          ("2022 加息", "2021-11-01", "2023-01-31"), ("2025 年四月", "2025-02-01", "2025-06-30")]


def crisis_months(df) -> dict:
    out = {}
    for name, a, b in CRISES:
        g = df.loc[a:b]
        if g.empty:
            continue
        m = g.groupby(g.index.to_period("M")).tail(1)
        out[name] = [{"date": str(d.date()), "spx_dd_pct": None, "short": r["short_trend"], "mid": r["mid_trend"],
                      "top": r["top_risk"], "trigger": r["top_trigger"], "bottom": r["bottom"], "systemic": r["systemic"],
                      "cov_systemic": r["cov_systemic"], "level": r["level_rule"], "state": r["market_state"],
                      "tier": None if pd.isna(r["tier"]) else int(r["tier"])} for d, r in m.iterrows()]
    return out

"""第 3 次运行的基础：逐日调用一次管线的计分（最耗时的一步），把每个指标当天的分数存下来。

之后的维度去留、特殊规则有没有、门槛挪动、各种改法，都在这份分数上重新组合（recombine.py），不再重算指标。
另外存三样东西：
  - 两条特殊规则"不用时"的分数：宽度背离远离高点时不再固定记 25；底部条件型指标在近 3 个月没有 10% 回撤时
    照常计算、不再固定记 0。后者的计算照抄 monitor/indicators.py 的同一段，回撤期间两边逐日核对，结果记在 checks 里。
  - 每天成立的硬触发（编号和最低等级）。
  - 市场状态要用的几项：收盘、200 日线、200 日线斜率、200 日线上方占比、高收益利差 3 个月变化、VIX、回撤。

这些都是逐日数据，只在内存和本机缓存里；报告只用由它们算出的汇总统计。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from monitor.indicators import Data, _fresh, _upto, compute
from monitor.rules import READINGS
from monitor.scoring import compute_reading, hard_trigger_checks, score_entry
from monitor.sources import FRED_SERIES

ITEMS = [(k, dk, iid, anchors) for k, spec in READINGS.items()
         for dk, (_n, _w, items) in spec["dims"].items() for iid, _nm, anchors, _u, _s in items]
ANCHORS = {iid: a for _k, _d, iid, a in ITEMS}
IIDS = [iid for _k, _d, iid, _a in ITEMS]
COND_BOTTOM = ("b_div_breadth", "b_div_vix", "b_div_hy", "b_thrust50", "b_zweig")
SAMPLE_EVERY = 25
X_COLS = ("close", "sma200", "slope", "above200", "hy3m_chg", "vix", "drawdown", "cond_active")


@dataclass
class Capture:
    S: pd.DataFrame                    # 日期 × 指标：当天的分数（拿不到为 NaN）
    alt: pd.DataFrame                  # 日期 × 指标：特殊规则不用时的分数（只在规则起作用的日子有数）
    X: pd.DataFrame                    # 市场状态等要用的几项
    triggers: list                     # 每天成立的硬触发 [(编号, 最低等级), ...]
    first_seen: dict                   # 指标第一次有分数的日期
    checks: dict = field(default_factory=dict)
    sample: dict = field(default_factory=dict)   # 抽查日：管线 compute_reading 的读数，用来核对重新组合


def _hy_div_cond(data: Data, asof) -> bool | None:
    """照抄 compute() 里高收益利差"从近 3 个月高点回落"的条件。"""
    s = _upto(data.fred.get("BAMLH0A0HYM2"), asof)
    if s is None or not _fresh(s, asof, FRED_SERIES["BAMLH0A0HYM2"][1]):
        return None
    d = s.index[-1]
    w3 = s[s.index >= d - pd.Timedelta(days=91)]
    if len(w3) <= 20:
        return None
    now = float(s.iloc[-1])
    peak_date = w3.idxmax()
    recent = s[s.index > peak_date]
    return bool((now < w3.max()) and len(recent) >= 10 and (s[s.index >= d - pd.Timedelta(days=14)].max() < w3.max()))


def bottom_conditionals(data: Data, asof) -> dict:
    """底部条件型指标的原始数值，不看"近 3 个月是否有 10% 回撤"。逻辑与 compute() 同一段一致。"""
    out = {}
    spx = _upto(data.close("^GSPC"), asof)
    b = data.breadth()
    if b is not None:
        b = b[b.index <= asof]
    vix = _upto(data.cboe.get("VIX"), asof)
    if spx is None or len(spx) < 260 or b is None or len(b) <= 60:
        return out
    recent = spx.iloc[-20:]
    prior = spx.iloc[-60:-20]
    r_date, p_date = recent.idxmin(), prior.idxmin()
    new_low = recent.min() < prior.min()
    br_ok = (r_date in b.index and p_date in b.index and b.loc[r_date, "above50"] > b.loc[p_date, "above50"])
    out["b_div_breadth"] = 1 if (new_low and br_ok) else 0
    if vix is not None and r_date in vix.index and p_date in vix.index:
        retest = recent.min() <= prior.min() * 1.01
        out["b_div_vix"] = 1 if (retest and vix.loc[r_date] < vix.loc[p_date]) else 0
    cond = _hy_div_cond(data, asof)
    if cond is not None:
        out["b_div_hy"] = 1 if cond else 0
    a50 = b["above50"].iloc[-20:]
    now50 = b["above50"].iloc[-1]
    out["b_thrust50"] = 100 if (a50.min() < 15 and now50 >= 50) else (50 if (a50.min() < 15 and now50 >= 30) else 0)
    ema = b["adv_ratio_ema10"].iloc[-30:]
    zweig = 0
    for j in range(10, len(ema)):
        if j >= len(ema) - 20 and ema.iloc[j] > 0.615 and ema.iloc[j - 10:j].min() < 0.40:
            zweig = 1
    out["b_zweig"] = zweig
    return out


def breadth_div_raw(data: Data, asof) -> float | None:
    """宽度背离的原始数值（63 个交易日前的 200 日线上方占比减今天的），不看是否远离高点。"""
    b = data.breadth()
    if b is None:
        return None
    b = b[b.index <= asof]
    if len(b) <= 63:
        return None
    v = b["above200"].iloc[-64] - b["above200"].iloc[-1]
    return None if pd.isna(v) else float(v)


def capture(data: Data, start: str = "1990-01-02", end: str | None = None, progress: int = 500,
            show_values: bool = False, label: str = "") -> Capture:
    spx = data.close("^GSPC")
    dates = spx.index[spx.index >= pd.Timestamp(start)]
    if end:
        dates = dates[dates <= pd.Timestamp(end)]
    S = np.full((len(dates), len(IIDS)), np.nan)
    ALT = np.full((len(dates), len(IIDS)), np.nan)
    X = np.full((len(dates), len(X_COLS)), np.nan)
    col = {iid: j for j, iid in enumerate(IIDS)}
    trig, first_seen, sample = [], {}, {}
    cond_checked = cond_mismatch = 0
    t0 = time.time()
    for i, asof in enumerate(dates):
        ind, extra = compute(data, asof)
        for iid, j in col.items():
            s = score_entry(ind.get(iid), ANCHORS[iid])
            if s is not None:
                S[i, j] = s
                if iid not in first_seen and (ind[iid].get("value") is not None or ind[iid].get("fixed_score") is not None):
                    first_seen[iid] = str(asof.date())
        # 特殊规则不用时的分数
        e = ind.get("d_breadth_div")
        if e is not None and "fixed_score" in e:
            raw = breadth_div_raw(data, asof)
            if raw is not None:
                ALT[i, col["d_breadth_div"]] = score_entry({"value": raw}, ANCHORS["d_breadth_div"])
        active = extra.get("bottom_conditional_active")
        if active is not None:
            cond = bottom_conditionals(data, asof)
            if active:                       # 回撤期间：照抄的计算应与管线完全一致
                for iid in COND_BOTTOM:
                    e = ind.get(iid)
                    mine = cond.get(iid)
                    if e is not None or mine is not None:
                        cond_checked += 1
                        if e is None or mine is None or abs(float(e["value"]) - float(mine)) > 1e-9:
                            cond_mismatch += 1
            else:
                for iid in COND_BOTTOM:
                    if iid in cond:
                        ALT[i, col[iid]] = score_entry({"value": cond[iid]}, ANCHORS[iid])
        trig.append([(c["id"], c["min_level"]) for c in hard_trigger_checks(extra) if c["triggered"]])
        if i % SAMPLE_EVERY == 0 or i == len(dates) - 1:
            sample[asof] = {k: (compute_reading(k, ind)["score"], compute_reading(k, ind)["coverage"]) for k in READINGS}
        lv = (extra.get("key_levels") or {}).get("^GSPC") or {}
        X[i] = [lv.get("close", np.nan), lv.get("sma200", np.nan),
                (ind.get("mt_spx200_slope20") or {}).get("value", np.nan),
                (ind.get("br_above200") or {}).get("value", np.nan),
                (ind.get("cr_hy3m_chg") or {}).get("value", np.nan),
                extra.get("vix_close", np.nan), extra.get("spx_drawdown_pct", np.nan),
                np.nan if active is None else float(active)]
        if progress and (i + 1) % progress == 0:
            print(f"[capture{label}] {i + 1}/{len(dates)}（{time.time() - t0:.0f} 秒）", flush=True)
    idx = pd.DatetimeIndex(dates)
    to_df = lambda a, cols: pd.DataFrame(a, index=idx, columns=list(cols)).astype(float)  # noqa: E731
    return Capture(S=to_df(S, IIDS), alt=to_df(ALT, IIDS), X=to_df(X, X_COLS), triggers=trig, first_seen=first_seen,
                   checks={"cond_checked": cond_checked, "cond_mismatch": cond_mismatch,
                           "seconds": round(time.time() - t0)}, sample=sample)


def sample_mismatch(cap: Capture, df: pd.DataFrame, tol: float = 0.05) -> dict:
    """抽查日上，重新组合的读数和管线 compute_reading 直接算的是否一致。"""
    n = bad = 0
    for d, rd in cap.sample.items():
        for k, (score, cov) in rd.items():
            n += 1
            a = df.at[d, k]
            if (score is None) != pd.isna(a) or (score is not None and abs(score - a) > tol) \
                    or abs(cov - df.at[d, f"cov_{k}"]) > tol:
                bad += 1
    return {"days": len(cap.sample), "values": n, "mismatch": bad}

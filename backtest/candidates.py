"""两项候选数据（2026-12-06 登记，设计说明书第 12 节"回测候选"）：日元汇率、CFTC 资管机构持仓。

只在回测里比较"加进去"和"不加"，不进每日管线的评分。锚点只按"选"的那段（2008–2016 年）定，
用分位数：日元按日频（50% 分位记 0 分、90% 记 50 分、99% 记 100 分），CFTC 按周频（50%、80%、95%）。

第 9 次运行起 CFTC 改用新算法（cftc.py，2026-12-25 用户同意）：净多头 ÷ 近 13 周总持仓的中位数，避开季度换月时
总持仓冲高造成的失真。锚点的定法和采用条件照第六组原来写定的，不放宽。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from monitor.scoring import interp

from . import cftc as bcftc

SELECT = ("2008-01-01", "2016-12-31")
MAX_STALE = {"jpy": 10, "cftc": 16}       # 自然日：超过就算拿不到


def _asof(series: pd.Series, idx: pd.DatetimeIndex, stale: int) -> pd.Series:
    s = series.dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    pos = s.index.searchsorted(idx, side="right") - 1
    vals = np.where(pos >= 0, s.values[np.clip(pos, 0, None)], np.nan)
    dates = np.where(pos >= 0, s.index.values[np.clip(pos, 0, None)], np.datetime64("NaT", "ns"))
    age = (idx.values - dates).astype("timedelta64[D]").astype(float)
    vals = np.where(age <= stale, vals, np.nan)
    return pd.Series(vals, index=idx)


def _anchor(values: pd.Series, qs: tuple, scores=(0, 50, 100)):
    sel = values[(values.index >= pd.Timestamp(SELECT[0])) & (values.index <= pd.Timestamp(SELECT[1]))].dropna()
    if len(sel) < 100:
        return None
    pts = [float(np.quantile(sel, q)) for q in qs]
    for i in range(1, len(pts)):                     # 分位数相同时稍微拉开，免得插值除以 0
        if pts[i] <= pts[i - 1]:
            pts[i] = pts[i - 1] + 1e-6
    return list(zip(pts, scores))


def _score(values: pd.Series, anchors) -> pd.Series:
    return values.map(lambda v: np.nan if pd.isna(v) else interp(float(v), anchors))


def jpy_items(dexjpus: pd.Series | None, idx: pd.DatetimeIndex) -> tuple[dict, dict]:
    """日元升值幅度（日元兑美元 5 个交易日、21 个交易日的变化，正数为升值）→ 分数。dexjpus 按可用日期索引。"""
    if dexjpus is None or dexjpus.dropna().empty:
        return {}, {"note": "没有日元数据"}
    s = dexjpus.dropna()
    out, info = {}, {}
    for n, iid in ((5, "c_jpy5"), (21, "c_jpy21")):
        up = (s.shift(n) / s - 1) * 100
        v = _asof(up, idx, MAX_STALE["jpy"])
        a = _anchor(v, (0.5, 0.9, 0.99))
        if a is None:
            continue
        out[iid] = _score(v, a)
        info[iid] = {"anchors": [(round(x, 2), y) for x, y in a], "first": str(v.dropna().index[0].date())}
    return out, info


def cftc_items(net_pct: pd.Series | None, idx: pd.DatetimeIndex) -> tuple[dict, dict]:
    """资管机构净多头占未平仓比例 → 分数（越高越拥挤）。net_pct 按公布日索引。"""
    if net_pct is None or net_pct.dropna().empty:
        return {}, {"note": "没有 CFTC 数据"}
    v = _asof(net_pct, idx, MAX_STALE["cftc"])
    a = _anchor(v, (0.5, 0.8, 0.95))
    if a is None:
        return {}, {"note": "选的那段数据不足"}
    return {"c_cftc": _score(v, a)}, {"c_cftc": {"anchors": [(round(x, 2), y) for x, y in a],
                                                 "first": str(v.dropna().index[0].date())}}


def build(extra: dict, idx: pd.DatetimeIndex) -> tuple[dict, dict]:
    """返回 group6 用的候选方案 {名称: {(读数, 维度): {指标: 分数序列}}} 和说明。"""
    fx = (extra or {}).get("fred", {})
    j, ji = jpy_items(fx.get("DEXJPUS"), idx)
    raw = (extra or {}).get("cftc")
    c, ci = cftc_items(bcftc.series(raw) if isinstance(raw, pd.DataFrame) else None, idx)
    cands, info = {}, {"jpy": ji, "cftc": ci}
    if j:
        cands["日元汇率加进系统性风险的市场传染维度"] = {("systemic", "contagion"): j}
    if c:
        cands["CFTC 资管机构净多头加进顶部脆弱度的情绪与拥挤维度"] = {("top_fragility", "sentiment"): c}
    return cands, info

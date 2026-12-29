"""按评分规则计算各指标在某个日期（asof）的数值。

所有计算只用 asof 当天及之前的数据。返回 {指标id: (数值, 数据日期, 来源说明)}，拿不到的指标不出现在结果里。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .rules import ETF_FLOWS, HARD_TRIGGERS, JUDGE, MAX_AGE_DAYS
from .sources import FRED_SERIES

BREADTH_MIN_SHARE = 0.8     # 有收盘价的成分股里，至少这么多只算得出均线，宽度才给数


class Data:
    """一次运行采集到的全部数据。"""

    def __init__(self, fred: dict, cboe: dict, prices: dict, constituents: dict,
                 aaii: pd.DataFrame | None = None, pcr: pd.Series | None = None,
                 cape: pd.DataFrame | None = None, factset: pd.DataFrame | None = None,
                 margin: pd.DataFrame | None = None, etf: dict | None = None):
        self.fred = {k: v for k, v in fred.items() if v is not None}
        self.cboe = {k: v for k, v in cboe.items() if v is not None}
        self.prices = prices          # {ticker: OHLCV DataFrame}
        self.constituents = constituents
        self.aaii = aaii              # 周度：bull / neutral / bear（%）
        self.pcr = pcr                # 日度：Cboe 股票认沽/认购比
        self.cape = cape              # 月度：Shiller 的 cape 与当月价格 price（用于按当日收盘折算）
        self.factset = factset        # 周度：FactSet Earnings Insight 解析结果
        self.margin = margin          # 月度：FINRA 融资余额（人工录入，含 available_from）
        self.etf = etf or {}          # 日度：道富 ETF 的净值、份额、净资产 {ticker: DataFrame}
        self._flows = None
        self._breadth = None
        self._eps4w = None
        if factset is not None:
            from .external import eps_4w_change
            self._eps4w = eps_4w_change(factset)

    # ---------- 基础工具 ----------
    def close(self, ticker: str) -> pd.Series | None:
        df = self.prices.get(ticker)
        return None if df is None else df["Close"]

    def breadth(self) -> pd.DataFrame | None:
        """成分股宽度的逐日序列：20/50/200 日线上方占比、新高新低、涨跌家数。"""
        if self._breadth is not None:
            return self._breadth
        if not self.constituents:
            return None
        closes = pd.DataFrame({t: df["Close"] for t, df in self.constituents.items()}).sort_index()
        closes = closes.dropna(how="all")
        out = pd.DataFrame(index=closes.index)
        for n in (20, 50, 200):
            sma = closes.rolling(n, min_periods=n).mean()
            valid = sma.notna() & closes.notna()
            above = (closes > sma) & valid
            # 能算出均线的不到有收盘价的八成时不给数：2026-12-23 缺一天日线，只剩 3 只算得出，得到 100% 和 0%
            count = valid.sum(axis=1)
            count = count.where(count >= BREADTH_MIN_SHARE * closes.notna().sum(axis=1))
            out[f"above{n}"] = above.sum(axis=1) / count.replace(0, np.nan) * 100
        hi = closes.rolling(252, min_periods=200).max()
        lo = closes.rolling(252, min_periods=200).min()
        valid = hi.notna() & closes.notna()
        out["new_highs"] = ((closes >= hi) & valid).sum(axis=1)
        out["new_lows"] = ((closes <= lo) & valid).sum(axis=1)
        chg = closes.diff()
        out["adv"] = (chg > 0).sum(axis=1)
        out["dec"] = (chg < 0).sum(axis=1)
        out["n"] = closes.notna().sum(axis=1)
        ratio = out["adv"] / (out["adv"] + out["dec"]).replace(0, np.nan)
        out["adv_ratio_ema10"] = ratio.ewm(span=10, adjust=False).mean()
        self._breadth = out
        return out


def etf_flow_panel(data: "Data", asof: pd.Timestamp) -> dict | None:
    """ETF 资金流面板：计分篮子的 20 日净流入占比，以及各组、各基金的 5/20/60 日数字。

    N 日净流入占比 = 截至数据日的 N 个交易日净流入合计 ÷ N 个交易日前的净资产。
    """
    from .external import etf_daily_flows
    if not data.etf:
        return None
    if data._flows is None:
        data._flows = {t: (etf_daily_flows(df), df["tna"], df["nav"]) for t, df in data.etf.items()}
    basket = ETF_FLOWS["score_basket"]
    if any(t not in data._flows for t in basket):
        return None
    ref = data._flows[basket[0]][0]
    ref = ref[ref.index <= asof]
    if not len(ref):
        return None
    date = ref.index[-1]

    def one(t, n):
        """返回（N 日净流入, N 日前净资产, 净值 N 日变化 %），数据不够或日期对不上返回 None。"""
        flow, tna, nav = data._flows[t]
        f, a, v = flow[flow.index <= date], tna[tna.index <= date], nav[nav.index <= date]
        if len(f) < n or len(a) < n + 1 or f.index[-1] != date:
            return None
        return float(f.iloc[-n:].sum()), float(a.iloc[-n - 1]), float(v.iloc[-1] / v.iloc[-n - 1] - 1) * 100

    def agg(funds, n):
        parts = [one(t, n) for t in funds if t in data._flows]
        parts = [x for x in parts if x is not None]
        if not parts:
            return None, None
        fl, base = sum(x[0] for x in parts), sum(x[1] for x in parts)
        return fl, (fl / base * 100 if base else None)

    wins = ETF_FLOWS["windows"]
    nscore = ETF_FLOWS["score_window"]
    sfl, spct = agg(basket, nscore)
    if spct is None or any(one(t, nscore) is None for t in basket):
        return None
    out = {"date": str(date.date()),
           "source": "道富（State Street）基金页面公布的净值历史文件",
           "method": "每日净流入 = 份额变化 × 净值；N 日净流入占比 = N 日净流入合计 ÷ N 日前净资产",
           "not_covered": ETF_FLOWS["not_covered"],
           "score": {"funds": basket, "window": nscore, "flow_pct": round(spct, 3), "flow_bn": round(sfl / 1e9, 2)},
           "groups": [], "funds": {}}
    for name, funds in ETF_FLOWS["groups"].items():
        have = [t for t in funds if t in data._flows and one(t, 1) is not None]
        g = {"name": name, "funds": have, "missing": [t for t in funds if t not in have],
             "aum_bn": round(sum(float(data._flows[t][1][data._flows[t][1].index <= date].iloc[-1]) for t in have) / 1e9, 1)}
        for n in wins:
            fl, pct = agg(have, n)
            g[f"flow{n}_bn"] = None if fl is None else round(fl / 1e9, 2)
            g[f"flow{n}_pct"] = None if pct is None else round(pct, 2)
        out["groups"].append(g)
        for t in have:
            tna = data._flows[t][1]
            row = {"group": name, "aum_bn": round(float(tna[tna.index <= date].iloc[-1]) / 1e9, 2)}
            for n in wins:
                x = one(t, n)
                row[f"flow{n}_pct"] = None if x is None else round(x[0] / x[1] * 100, 2)
                if n == nscore:
                    row["flow20_bn"] = None if x is None else round(x[0] / 1e9, 2)
                    row["nav_chg20_pct"] = None if x is None else round(x[2], 2)
            out["funds"][t] = row
    return out


def _upto(s: pd.Series | None, asof: pd.Timestamp) -> pd.Series | None:
    if s is None:
        return None
    s = s[s.index <= asof].dropna()
    return s if len(s) else None


def _fresh(s: pd.Series, asof: pd.Timestamp, freq: str) -> bool:
    return (asof - s.index[-1]).days <= MAX_AGE_DAYS[freq]


def _value_before(s: pd.Series, when: pd.Timestamp):
    s2 = s[s.index <= when]
    return None if s2.empty else float(s2.iloc[-1])


def _pct_vs_sma(c: pd.Series, n: int):
    if len(c) < n:
        return None
    return (c.iloc[-1] / c.iloc[-n:].mean() - 1) * 100


def _sma_change(c: pd.Series, n: int, lag: int):
    if len(c) < n + lag:
        return None
    sma = c.rolling(n).mean()
    return (sma.iloc[-1] / sma.iloc[-1 - lag] - 1) * 100


def _rel_return(a: pd.Series, b: pd.Series, n: int):
    df = pd.concat([a, b], axis=1, join="inner").dropna()
    if len(df) <= n:
        return None
    ra = df.iloc[-1, 0] / df.iloc[-1 - n, 0]
    rb = df.iloc[-1, 1] / df.iloc[-1 - n, 1]
    return (ra / rb - 1) * 100


def compute(data: Data, asof: pd.Timestamp) -> tuple[dict, dict]:
    """返回 (指标结果, 附加信息)。指标结果：{id: {"value", "data_date", "source"}}。"""
    res: dict[str, dict] = {}
    extra: dict = {}

    def put(key, value, date, source):
        if value is None or (isinstance(value, float) and not np.isfinite(value)):
            return
        res[key] = {"value": round(float(value), 4), "data_date": str(pd.Timestamp(date).date()), "source": source}

    # ---------- 价格类 ----------
    closes = {t: _upto(data.close(t), asof) for t in data.prices}
    spx = closes.get("^GSPC")
    if spx is not None and (asof - spx.index[-1]).days <= MAX_AGE_DAYS["daily"]:
        d = spx.index[-1]
        put("st_spx_20", _pct_vs_sma(spx, 20), d, "Yahoo ^GSPC")
        put("st_spx20_slope5", _sma_change(spx, 20, 5), d, "Yahoo ^GSPC")
        put("mt_spx_200", _pct_vs_sma(spx, 200), d, "Yahoo ^GSPC")
        if len(spx) >= 200:
            put("mt_spx50_200", (spx.iloc[-50:].mean() / spx.iloc[-200:].mean() - 1) * 100, d, "Yahoo ^GSPC")
        put("mt_spx200_slope20", _sma_change(spx, 200, 20), d, "Yahoo ^GSPC")
        hi252 = spx.iloc[-252:].max()
        dd = (1 - spx.iloc[-1] / hi252) * 100
        put("b_drawdown", dd, d, "Yahoo ^GSPC")
        extra["spx_close"] = round(float(spx.iloc[-1]), 2)
        extra["spx_52w_high"] = round(float(hi252), 2)
        extra["spx_drawdown_pct"] = round(float(dd), 2)
    for key, t in (("st_ndx_20", "^NDX"), ("st_rsp_20", "RSP")):
        c = closes.get(t)
        if c is not None and _fresh(c, asof, "daily"):
            put(key, _pct_vs_sma(c, 20), c.index[-1], f"Yahoo {t}")
    for key, t in (("mt_ndx_200", "^NDX"), ("mt_rsp_200", "RSP")):
        c = closes.get(t)
        if c is not None and _fresh(c, asof, "daily"):
            put(key, _pct_vs_sma(c, 200), c.index[-1], f"Yahoo {t}")

    def rel(key, a, b, n):
        ca, cb = closes.get(a), closes.get(b)
        if ca is not None and cb is not None and _fresh(ca, asof, "daily") and _fresh(cb, asof, "daily"):
            put(key, _rel_return(ca, cb, n), min(ca.index[-1], cb.index[-1]), f"Yahoo {a}/{b}")

    rel("rr_xly_xlp20", "XLY", "XLP", 20)
    rel("rr_iwm_spy20", "IWM", "SPY", 20)
    rel("rr_hyg_ief20", "HYG", "IEF", 20)
    rel("cr_hyg_ief63", "HYG", "IEF", 63)
    rel("d_rsp_spy63", "RSP", "SPY", 63)
    rel("s_kre_spy63", "KRE", "SPY", 63)

    from .sources import SECTOR_SPDRS
    above = 0
    counted = 0
    last_dates = []
    for t in SECTOR_SPDRS:
        c = closes.get(t)
        if c is not None and len(c) >= 200 and _fresh(c, asof, "daily"):
            counted += 1
            above += int(c.iloc[-1] > c.iloc[-200:].mean())
            last_dates.append(c.index[-1])
    if counted == len(SECTOR_SPDRS):
        put("br_sectors200", above, min(last_dates), "Yahoo 行业 SPDR")

    move = closes.get("^MOVE")
    if move is not None and _fresh(move, asof, "daily"):
        put("s_move", move.iloc[-1], move.index[-1], "Yahoo ^MOVE")

    # ---------- 宽度 ----------
    b = data.breadth()
    bnow = None
    if b is not None:
        b = b[b.index <= asof]
        if (len(b) and (asof - b.index[-1]).days <= MAX_AGE_DAYS["daily"] and b["n"].iloc[-1] >= 400
                and b[["above20", "above50", "above200"]].iloc[-1].notna().all()):
            bnow = b.iloc[-1]
            d = b.index[-1]
            src = f"标普 500 成分股自算（{int(bnow['n'])} 只）"
            put("br_above20", bnow["above20"], d, src)
            put("br_above50", bnow["above50"], d, src)
            put("br_above200", bnow["above200"], d, src)
            put("b_above50", bnow["above50"], d, src)
            hl = bnow["new_highs"] + bnow["new_lows"]
            put("br_nhnl", 0.5 if hl == 0 else bnow["new_highs"] / hl, d, src)
            extra["breadth"] = {k: (round(float(bnow[k]), 2) if k.startswith("above") or k.startswith("adv_ratio") else int(bnow[k]))
                                for k in ("above20", "above50", "above200", "new_highs", "new_lows", "adv", "dec", "n", "adv_ratio_ema10")}
            # 顶部宽度背离：距 52 周高点 3% 以内才计算，否则规则记 25
            if spx is not None and "spx_drawdown_pct" in extra and len(b) > 63:
                if extra["spx_drawdown_pct"] <= 3:
                    put("d_breadth_div", b["above200"].iloc[-64] - bnow["above200"], d, src)
                else:
                    res["d_breadth_div"] = {"value": None, "fixed_score": 25, "data_date": str(d.date()),
                                            "source": src + "；距高点超过 3%，按规则记 25"}

    # ---------- 波动率 ----------
    vix = _upto(data.cboe.get("VIX"), asof)
    vix3m = _upto(data.cboe.get("VIX3M"), asof)
    skew = _upto(data.cboe.get("SKEW"), asof)
    if vix is not None and _fresh(vix, asof, "daily"):
        d = vix.index[-1]
        for k in ("t_vix", "b_vix", "s_vix"):
            put(k, vix.iloc[-1], d, "Cboe VIX")
        extra["vix_close"] = round(float(vix.iloc[-1]), 2)
        extra["vix_date"] = str(d.date())
        # sigma_pct：下一个交易日的预期波幅（用 asof 当天的 VIX 收盘）
        extra["sigma_pct"] = round(float(vix.iloc[-1]) / JUDGE["sigma_divisor"], 3)
    if vix3m is not None:
        extra["vix3m_date"] = str(vix3m.index[-1].date())
    if vix is not None and spx is not None:
        # sigma_session_pct：asof 这个交易日自己的预期波幅（用它前一个交易日的 VIX 收盘）
        prior = vix[vix.index < spx.index[-1]]
        if len(prior) and (spx.index[-1] - prior.index[-1]).days <= MAX_AGE_DAYS["daily"]:
            extra["sigma_session_pct"] = round(float(prior.iloc[-1]) / JUDGE["sigma_divisor"], 3)
            extra["sigma_session_vix_date"] = str(prior.index[-1].date())
    if vix is not None and vix3m is not None:
        ratio = (vix / vix3m).dropna()
        if len(ratio) and _fresh(ratio, asof, "daily"):
            d = ratio.index[-1]
            for k in ("t_vix_term", "b_vix_term", "s_vix_term"):
                put(k, ratio.iloc[-1], d, "Cboe VIX/VIX3M")
            extra["vix_term_ratio"] = round(float(ratio.iloc[-1]), 4)
            extra["vix_term_date"] = str(d.date())
            # 连续大于 1 的天数（硬触发用）
            streak = 0
            for v in ratio.iloc[::-1]:
                if v > 1:
                    streak += 1
                else:
                    break
            extra["vix_term_above1_streak"] = streak
    if skew is not None and _fresh(skew, asof, "daily"):
        put("t_skew", skew.iloc[-1], skew.index[-1], "Cboe SKEW")

    # ---------- FRED ----------
    def fred(sid):
        s = _upto(data.fred.get(sid), asof)
        if s is None:
            return None
        return s if _fresh(s, asof, FRED_SERIES[sid][1]) else None

    hy = fred("BAMLH0A0HYM2")
    if hy is not None:
        d = hy.index[-1]
        now = float(hy.iloc[-1])
        put("s_hy", now, d, "FRED BAMLH0A0HYM2")
        extra["hy_oas"] = round(now, 3)
        extra["hy_oas_date"] = str(d.date())
        v1m = _value_before(hy, d - pd.Timedelta(days=30))
        v3m = _value_before(hy, d - pd.Timedelta(days=91))
        if v1m is not None:
            put("s_hy1m", (now - v1m) * 100, d, "FRED BAMLH0A0HYM2")
        if v3m is not None:
            put("cr_hy3m_chg", (now - v3m) * 100, d, "FRED BAMLH0A0HYM2")
        w6 = hy[hy.index >= d - pd.Timedelta(days=182)]
        if len(w6) > 20:
            put("t_hy_from6mmin", (now - w6.min()) * 100, d, "FRED BAMLH0A0HYM2")
        w3 = hy[hy.index >= d - pd.Timedelta(days=91)]
        if len(w3) > 20:
            put("b_hy_from_peak", (w3.max() - now) * 100, d, "FRED BAMLH0A0HYM2")
            peak_date = w3.idxmax()
            recent = hy[hy.index > peak_date]
            cond = (now < w3.max()) and len(recent) >= 10 and (hy[hy.index >= d - pd.Timedelta(days=14)].max() < w3.max())
            extra["_hy_div_cond"] = bool(cond)
    ig = fred("BAMLC0A0CM")
    if ig is not None:
        put("s_ig", ig.iloc[-1], ig.index[-1], "FRED BAMLC0A0CM")
    baa = fred("BAA10Y")
    if baa is not None:
        put("s_baa", baa.iloc[-1], baa.index[-1], "FRED BAA10Y")
    real = fred("DFII10")
    if real is not None:
        v = _value_before(real, real.index[-1] - pd.Timedelta(days=91))
        if v is not None:
            put("t_real3m", (real.iloc[-1] - v) * 100, real.index[-1], "FRED DFII10")
    dgs2 = fred("DGS2")
    if dgs2 is not None:
        v = _value_before(dgs2, dgs2.index[-1] - pd.Timedelta(days=91))
        if v is not None:
            put("e_dgs2_3m", (dgs2.iloc[-1] - v) * 100, dgs2.index[-1], "FRED DGS2")
    t10y3m = fred("T10Y3M")
    if t10y3m is not None:
        put("s_t10y3m", t10y3m.iloc[-1], t10y3m.index[-1], "FRED T10Y3M")
    stl = fred("STLFSI4")
    if stl is not None:
        d = stl.index[-1]
        put("s_stlfsi", stl.iloc[-1], d, "FRED STLFSI4")
        w3 = stl[stl.index >= d - pd.Timedelta(days=91)]
        if len(w3) >= 4:
            put("b_stl_from_peak", w3.max() - stl.iloc[-1], d, "FRED STLFSI4")
        full = data.fred["STLFSI4"]
        hist = full[full.index <= asof]
        extra["stlfsi4"] = round(float(stl.iloc[-1]), 4)
        extra["stlfsi4_date"] = str(d.date())
        extra["stlfsi4_p95"] = round(float(hist.quantile(0.95)), 4)
    nfci = fred("NFCI")
    if nfci is not None:
        put("s_nfci", nfci.iloc[-1], nfci.index[-1], "FRED NFCI")
    sofr, iorb = fred("SOFR"), fred("IORB")
    if sofr is not None and iorb is not None:
        spread = (sofr - iorb.reindex(sofr.index, method="ffill")).dropna() * 100
        if len(spread):
            put("s_sofr_iorb", spread.iloc[-1], spread.index[-1], "FRED SOFR、IORB")
            extra["sofr_iorb_bp_last3"] = [round(float(x), 1) for x in spread.iloc[-3:]]
            extra["sofr_iorb_date"] = str(spread.index[-1].date())
            win = HARD_TRIGGERS["sofr_iorb"]["median_window"]
            last = spread.iloc[-win:]
            # 中位数只在这 10 个读数确实是最近两周多的数据时才算
            if len(last) == win and (last.index[-1] - last.index[0]).days <= 2 * win:
                extra["sofr_iorb_bp_last10"] = [round(float(x), 1) for x in last]
                extra["sofr_iorb_median10"] = round(float(last.median()), 2)
    walcl, tga, rrp = fred("WALCL"), fred("WTREGEN"), _upto(data.fred.get("RRPONTSYD"), asof)
    if walcl is not None and tga is not None and rrp is not None:
        idx = walcl.index
        nl = (walcl - tga.reindex(idx, method="ffill") - rrp.reindex(idx, method="ffill") * 1000).dropna() / 1000
        if len(nl) > 14:
            v = _value_before(nl, nl.index[-1] - pd.Timedelta(days=91))
            if v is not None:
                put("s_netliq13w", nl.iloc[-1] - v, nl.index[-1], "FRED WALCL−WTREGEN−RRPONTSYD")
                extra["net_liquidity_bn"] = round(float(nl.iloc[-1]), 1)
    dxy = fred("DTWEXBGS")
    if dxy is not None:
        v = _value_before(dxy, dxy.index[-1] - pd.Timedelta(days=30))
        if v is not None:
            put("s_dxy1m", (dxy.iloc[-1] / v - 1) * 100, dxy.index[-1], "FRED DTWEXBGS")
    sahm = fred("SAHMREALTIME")
    if sahm is not None:
        put("s_sahm", sahm.iloc[-1], sahm.index[-1], "FRED SAHMREALTIME")
        extra["sahm"] = round(float(sahm.iloc[-1]), 3)
        extra["sahm_date"] = str(sahm.index[-1].date())
    icsa = fred("ICSA")
    if icsa is not None and len(icsa) > 56:
        ma4 = icsa.rolling(4).mean().dropna()
        low52 = ma4[ma4.index >= ma4.index[-1] - pd.Timedelta(days=364)].min()
        put("s_claims", (ma4.iloc[-1] / low52 - 1) * 100, ma4.index[-1], "FRED ICSA")

    # ---------- 底部：条件型指标 ----------
    if spx is not None and len(spx) >= 260:
        hi = spx.rolling(252, min_periods=200).max()
        dd_series = (1 - spx / hi) * 100
        active = bool(dd_series.iloc[-63:].max() >= 10)
        extra["bottom_conditional_active"] = active
        d = spx.index[-1]
        if active and b is not None and len(b) > 60:
            recent = spx.iloc[-20:]
            prior = spx.iloc[-60:-20]
            r_date, p_date = recent.idxmin(), prior.idxmin()
            new_low = recent.min() < prior.min()
            br_ok = (r_date in b.index and p_date in b.index and b.loc[r_date, "above50"] > b.loc[p_date, "above50"])
            put("b_div_breadth", 1 if (new_low and br_ok) else 0, d, "Yahoo ^GSPC + 成分股自算")
            if vix is not None and r_date in vix.index and p_date in vix.index:
                retest = recent.min() <= prior.min() * 1.01
                put("b_div_vix", 1 if (retest and vix.loc[r_date] < vix.loc[p_date]) else 0, d, "Yahoo ^GSPC + Cboe VIX")
            if "_hy_div_cond" in extra:
                put("b_div_hy", 1 if extra["_hy_div_cond"] else 0, d, "FRED BAMLH0A0HYM2")
            a50 = b["above50"].iloc[-20:]
            now50 = b["above50"].iloc[-1]
            thrust = 100 if (a50.min() < 15 and now50 >= 50) else (50 if (a50.min() < 15 and now50 >= 30) else 0)
            put("b_thrust50", thrust, d, "成分股自算")
            ema = b["adv_ratio_ema10"].iloc[-30:]
            zweig = 0
            for j in range(10, len(ema)):
                if j >= len(ema) - 20 and ema.iloc[j] > 0.615 and ema.iloc[j - 10:j].min() < 0.40:
                    zweig = 1
            put("b_zweig", zweig, d, "成分股自算")
        elif not active:
            for k in ("b_div_breadth", "b_div_vix", "b_div_hy", "b_thrust50", "b_zweig"):
                res[k] = {"value": None, "fixed_score": 0, "data_date": str(d.date()),
                          "source": "近 3 个月未出现 10% 回撤，按规则记 0"}
        if len(spx) >= 61:
            sma50 = spx.rolling(50).mean()
            above3 = bool((spx.iloc[-3:] > sma50.iloc[-3:]).all())
            rising = bool(sma50.iloc[-1] > sma50.iloc[-11])
            put("b_repair", 100 if (above3 and rising) else (60 if above3 else 0), d, "Yahoo ^GSPC")
    extra.pop("_hy_div_cond", None)

    # ---------- 第二批数据源：AAII、Cboe 认沽/认购比、Shiller CAPE、FactSet ----------
    if data.aaii is not None:
        a = data.aaii[data.aaii.index <= asof]
        if len(a) >= 4 and (asof - a.index[-1]).days <= MAX_AGE_DAYS["weekly"]:
            d = a.index[-1]
            put("s_aaii_spread", (a["bull"] - a["bear"]).iloc[-4:].mean(), d, "AAII 情绪调查（4 周均值）")
            put("b_aaii_bear", a["bear"].iloc[-1], d, "AAII 情绪调查")
            extra["aaii"] = {"date": str(d.date()), "bull": round(float(a["bull"].iloc[-1]), 1),
                             "neutral": round(float(a["neutral"].iloc[-1]), 1), "bear": round(float(a["bear"].iloc[-1]), 1)}
    if data.pcr is not None:
        pc = data.pcr[data.pcr.index <= asof]
        if len(pc) >= 10 and (asof - pc.index[-1]).days <= MAX_AGE_DAYS["daily"] \
                and (pc.index[-1] - pc.index[-10]).days <= 20:
            put("s_pcr10", pc.iloc[-10:].mean(), pc.index[-1], "Cboe 每日期权统计（股票认沽/认购比，10 日均值）")
            extra["pcr_equity_last"] = round(float(pc.iloc[-1]), 2)
    spx_now = None if spx is None or (asof - spx.index[-1]).days > MAX_AGE_DAYS["daily"] else float(spx.iloc[-1])
    if data.cape is not None:
        cp = data.cape[data.cape.index <= asof]
        if len(cp) and (asof - cp.index[-1]).days <= MAX_AGE_DAYS["monthly"]:
            row, d = cp.iloc[-1], cp.index[-1]
            monthly, ref = float(row["cape"]), row.get("price")
            if spx_now is not None and pd.notna(ref) and ref > 0:
                # CAPE = 价格 ÷ 10 年平均实际盈利；月内盈利分母基本不变，所以按 当日收盘 ÷ 该月表内价格 折算
                scaled = monthly * spx_now / float(ref)
                put("v_cape", scaled, d, f"Shiller ie_data.xls（{d:%Y-%m} 月度值 {monthly:.2f}，表内价格 {float(ref):.2f}，按当日收盘折算）")
                extra["cape"] = {"month": f"{d:%Y-%m}", "monthly": round(monthly, 2), "price_ref": round(float(ref), 2),
                                 "scaled": round(scaled, 2)}
            else:
                put("v_cape", monthly, d, "Shiller ie_data.xls（月度值，未折算）")
                extra["cape"] = {"month": f"{d:%Y-%m}", "monthly": round(monthly, 2), "price_ref": None, "scaled": None}
    if data.factset is not None:
        fs = data.factset[data.factset.index <= asof]
        if len(fs) and (asof - fs.index[-1]).days <= MAX_AGE_DAYS["weekly"]:
            last = fs.iloc[-1]
            d = fs.index[-1]
            src = f"FactSet Earnings Insight {d.date()}"
            if pd.notna(last["fwd_pe"]):
                published = float(last["fwd_pe"])
                ref = last.get("ref_close")
                if spx_now is not None and pd.notna(ref) and ref > 0:
                    # 周报的市盈率对应它引用的那个收盘价；远期 EPS = 该收盘价 ÷ 市盈率，再用当日收盘重算市盈率
                    pe = published * spx_now / float(ref)
                    pe_src = f"{src}（公布值 {published:.1f}，对应收盘 {float(ref):.2f}，按当日收盘折算）"
                else:
                    pe = published
                    pe_src = f"{src}（公布值，未折算）"
                put("v_fwdpe", pe, d, pe_src)
                real = fred("DFII10")
                if real is not None:
                    put("v_erp", 100 / pe - float(real.iloc[-1]), min(d, real.index[-1]),
                        f"{pe_src}；FRED DFII10 {real.index[-1].date()}")
                extra["factset"] = {"date": str(d.date()), "fwd_pe": published,
                                    "ref_close": None if pd.isna(ref) else float(ref), "fwd_pe_scaled": round(pe, 2),
                                    "eps_chg_since": last["anchor"], "eps_chg": last["eps_chg"],
                                    "beat_quarter": last["beat_quarter"], "pct_reported": last["pct_reported"]}
            if pd.notna(last["beat_reaction"]):
                put("e_beat_reaction", last["beat_reaction"], d, f"{src}（{last['beat_quarter']} 财报季）")
        if data._eps4w is not None:
            e4 = data._eps4w[data._eps4w.index <= asof]
            if len(e4) and (asof - e4.index[-1]).days <= MAX_AGE_DAYS["weekly"]:
                put("e_eps4w", e4.iloc[-1], e4.index[-1], "FactSet Earnings Insight（由每周'自上季末以来远期 EPS 变化'推算）")
    if data.margin is not None and len(data.margin):
        # FINRA 在次月第三周公布；只用 available_from 不晚于 asof 的月份，回填时也不提前使用
        m = data.margin[data.margin["available_from"] <= asof]
        if len(m):
            d = m.index[-1]                      # 月末日期
            prev = d - pd.DateOffset(years=1) + pd.offsets.MonthEnd(0)
            if prev in data.margin.index and (asof - d).days <= MAX_AGE_DAYS["monthly"]:
                now_v, old_v = float(m["debit_musd"].iloc[-1]), float(data.margin.loc[prev, "debit_musd"])
                put("s_margin_yoy", (now_v / old_v - 1) * 100, d,
                    f"FINRA 融资统计（{d:%Y-%m} 借方余额 {now_v:,.0f} 百万美元，上年同月 {old_v:,.0f}；人工录入）")
                extra["margin"] = {"month": f"{d:%Y-%m}", "debit_musd": now_v, "year_ago_musd": old_v}

    # ---------- ETF 资金流（道富每日份额 × 净值）----------
    panel = etf_flow_panel(data, asof)
    if panel is not None:
        d = pd.Timestamp(panel["date"])
        if (asof - d).days <= MAX_AGE_DAYS["daily"]:
            sc = panel["score"]
            put("fl_etf20", sc["flow_pct"], d,
                f"道富净值历史文件（{'、'.join(sc['funds'])}；近 {sc['window']} 日净流入 {sc['flow_bn']:+.2f} 十亿美元）")
            extra["etf_flows"] = panel

    # ---------- 报告用关键价位 ----------
    levels = {}
    for t in ("^GSPC", "^NDX"):
        df = data.prices.get(t)
        if df is None:
            continue
        df = df[df.index <= asof]
        if len(df) < 200:
            continue
        last = df.iloc[-1]
        rng = last["High"] - last["Low"]
        levels[t] = {
            "date": str(df.index[-1].date()),
            "open": round(float(last["Open"]), 2), "high": round(float(last["High"]), 2),
            "low": round(float(last["Low"]), 2), "close": round(float(last["Close"]), 2),
            "change_pct": round(float(last["Close"] / df["Close"].iloc[-2] * 100 - 100), 3),
            "open_to_close_pct": round(float(last["Close"] / last["Open"] * 100 - 100), 3),
            "close_location": round(float((last["Close"] - last["Low"]) / rng), 3) if rng > 0 else None,
            "volume_vs_prev": round(float(last["Volume"] / df["Volume"].iloc[-2]), 3) if df["Volume"].iloc[-2] > 0 else None,
            "sma20": round(float(df["Close"].iloc[-20:].mean()), 2),
            "sma50": round(float(df["Close"].iloc[-50:].mean()), 2),
            "sma200": round(float(df["Close"].iloc[-200:].mean()), 2),
            "high_52w": round(float(df["Close"].iloc[-252:].max()), 2),
            "prev_close": round(float(df["Close"].iloc[-2]), 2),
        }
        if t == "^GSPC" and levels[t]["volume_vs_prev"] is not None:
            levels[t]["distribution_day"] = bool(levels[t]["change_pct"] <= -JUDGE["distribution_drop_pct"]
                                                   and levels[t]["volume_vs_prev"] > 1)
    extra["key_levels"] = levels
    return res, extra

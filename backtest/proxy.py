"""代理版（设计说明书第 12.1 节末，2026-12-07 定）：2007 年以前缺数据的指标换成代理，单独出一版结果。

规矩：
  - 代理只用在原数据开始之前，原数据一有就切回原数据；
  - 每个代理先在和原数据重叠的时段核对（同一指标口径下的相关系数和波动比），对不上的不用；
  - 代理指标只计分，不触发硬触发（高收益利差水平、SOFR − IORB 两条在原数据开始之前一律不算）；
  - 代理数据来自 Norgate（等权指数、罗素 2000、KBW 银行指数，只在本机）、FRED 和 Yahoo。

高收益利差没有水平值的代理，只有"变化"的代理：用高收益债基金相对中期国债的超额回报折算成利差变化，
累加成一条"伪利差"；这条序列只用来算变化类的 5 项（1 个月、3 个月变化，离 6 个月低点、离 3 个月高点，
底部的信用背离），利差水平那一项照旧缺失。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HY_DURATION = 4.5          # 高收益债的久期（年），把超额回报折算成利差变化
IEF_DURATION = 7.3         # 7–10 年国债 ETF 的久期
MIN_CORR, STD_RATIO = 0.7, (0.5, 2.0)


def _first(s):
    s = s.dropna() if s is not None else None
    return None if s is None or s.empty else s.index[0]


def _splice_price(orig: pd.DataFrame | None, proxy: pd.Series | None) -> tuple[pd.DataFrame | None, int]:
    """原数据开始之前接上代理（按原数据第一天的价格对齐），返回新表和接上的天数。"""
    if proxy is None or proxy.dropna().empty:
        return orig, 0
    proxy = proxy.dropna()
    if orig is None or orig.empty:
        return pd.DataFrame({"Close": proxy}), len(proxy)
    f = orig.index[0]
    head = proxy[proxy.index < f]
    if head.empty:
        return orig, 0
    ref = proxy[proxy.index <= f]
    scale = float(orig["Close"].iloc[0]) / float(ref.iloc[-1]) if len(ref) else 1.0
    head = pd.DataFrame({"Close": head * scale})
    return pd.concat([head, orig]).sort_index(), len(head)


def _splice_series(orig: pd.Series | None, proxy: pd.Series | None, scale: bool = False) -> tuple[pd.Series | None, int]:
    if proxy is None or proxy.dropna().empty:
        return orig, 0
    proxy = proxy.dropna()
    if orig is None or orig.dropna().empty:
        return proxy, len(proxy)
    f = orig.dropna().index[0]
    head = proxy[proxy.index < f]
    if head.empty:
        return orig, 0
    if scale:
        ref = proxy[proxy.index <= f]
        head = head * (float(orig.dropna().iloc[0]) / float(ref.iloc[-1]))
    return pd.concat([head, orig.dropna()]).sort_index(), len(head)


def _check(a: pd.Series, b: pd.Series) -> dict:
    """重叠时段里两条同口径序列的相关系数、波动比。"""
    df = pd.concat([a, b], axis=1, join="inner").dropna()
    if len(df) < 120:
        return {"overlap": int(len(df)), "ok": False, "why": "重叠不足 120 天"}
    corr = float(df.iloc[:, 0].corr(df.iloc[:, 1]))
    ratio = float(df.iloc[:, 1].std() / df.iloc[:, 0].std()) if df.iloc[:, 0].std() > 0 else np.nan
    ok = corr >= MIN_CORR and STD_RATIO[0] <= ratio <= STD_RATIO[1]
    return {"overlap": int(len(df)), "corr": round(corr, 3), "std_ratio": round(ratio, 2), "ok": bool(ok)}


def _rel(a: pd.Series, b: pd.Series, n: int) -> pd.Series:
    df = pd.concat([a, b], axis=1, join="inner").dropna()
    return (df.iloc[:, 0] / df.iloc[:, 0].shift(n)) / (df.iloc[:, 1] / df.iloc[:, 1].shift(n)) - 1


def _ret(a: pd.Series, n: int) -> pd.Series:
    a = a.dropna()
    return a / a.shift(n) - 1


def treasury_index(dgs7: pd.Series | None, dgs10: pd.Series | None) -> pd.Series | None:
    """用 7 年、10 年国债收益率的平均推算中期国债的日回报（票息 + 久期 × 收益率变化），连乘成指数。"""
    if dgs7 is None or dgs10 is None:
        return None
    y = pd.concat([dgs7, dgs10], axis=1).mean(axis=1).dropna() / 100
    r = y.shift(1) / 252 - IEF_DURATION * y.diff()
    return (1 + r.fillna(0)).cumprod()


def build(raw: dict, extra: dict, ng_extras: dict) -> tuple[dict, list, dict]:
    """返回（代理版原始数据，逐项核对表，原数据起点 {用途: 日期}）。raw 不改动。"""
    out = dict(raw)
    out["prices"] = dict(raw["prices"])
    out["fred"] = dict(raw["fred"])
    P, F = raw["prices"], raw["fred"]
    fx = (extra or {}).get("fred", {})
    rows, cut = [], {}
    close = lambda t: None if P.get(t) is None else P[t]["Close"]  # noqa: E731

    def use(label, from_what, check, apply):
        if check.get("ok"):
            n = apply()
            rows.append({"proxy": label, "source": from_what, **check, "used": True, "days_added": n})
        else:
            rows.append({"proxy": label, "source": from_what, **check, "used": False, "days_added": 0})

    spx = close("^GSPC")
    spy = close("SPY")
    # SPY 在 1993 年以前用标普指数接上（只为算相对强弱；仓位模拟仍从 SPY 上市算起）
    spy_long, _ = _splice_price(P.get("SPY"), spx)

    # 1. 等权指数代理 RSP
    br = raw.get("breadth")
    ew = br["ew_index"] if isinstance(br, pd.DataFrame) and "ew_index" in br.columns else None
    if ew is not None and close("RSP") is not None:
        chk = _check(_ret(close("RSP"), 20), _ret(ew, 20))

        def ap():
            out["prices"]["RSP"], n = _splice_price(P["RSP"], ew)
            return n
        use("RSP（等权标普）", "Norgate 成分股自己算的等权指数", chk, ap)
    else:
        rows.append({"proxy": "RSP（等权标普）", "source": "Norgate 成分股等权指数", "ok": False, "used": False,
                     "why": "缺数据"})
    # 2. 罗素 2000 代理 IWM
    rut = ng_extras.get("rut")
    if rut is not None and close("IWM") is not None and spy is not None:
        chk = _check(_rel(close("IWM"), spy, 20), _rel(rut, spy, 20))

        def ap():
            out["prices"]["IWM"], n = _splice_price(P["IWM"], rut)
            return n
        use("IWM 相对 SPY", "罗素 2000 指数（Norgate）", chk, ap)
    else:
        rows.append({"proxy": "IWM 相对 SPY", "source": "罗素 2000 指数", "ok": False, "used": False, "why": "缺数据"})
    # 3. 高收益债基金代理 HYG，推算的中期国债回报代理 IEF
    vw = (extra or {}).get("VWEHX")
    tsy = treasury_index(fx.get("DGS7"), fx.get("DGS10"))
    if tsy is not None and close("IEF") is not None:
        chk = _check(_ret(close("IEF"), 20), _ret(tsy, 20))

        def ap():
            out["prices"]["IEF"], n = _splice_price(P["IEF"], tsy)
            return n
        use("IEF（中期国债）", "按 7 年、10 年国债收益率推算的回报", chk, ap)
    if vw is not None and close("HYG") is not None and close("IEF") is not None:
        chk = _check(_rel(close("HYG"), close("IEF"), 20), _rel(vw, out["prices"]["IEF"]["Close"], 20))

        def ap():
            out["prices"]["HYG"], n = _splice_price(P["HYG"], vw)
            return n
        use("HYG 相对 IEF", "先锋高收益公司债基金（VWEHX）相对中期国债", chk, ap)
    else:
        rows.append({"proxy": "HYG 相对 IEF", "source": "先锋高收益公司债基金", "ok": False, "used": False, "why": "缺数据"})
    # 4. 高收益利差的变化（伪利差）
    hy = F.get("BAMLH0A0HYM2")
    if vw is not None and tsy is not None and hy is not None and not hy.dropna().empty:
        ex = (vw.pct_change() - tsy.reindex(vw.index).ffill().pct_change()).dropna()
        dspread = -ex / HY_DURATION * 100                 # 百分点
        level = dspread.cumsum()
        hy0 = hy.dropna()
        f = hy0.index[0]
        # 按可用日期：基金净值当天可得，伪利差与原数据一样按下一个工作日入账
        level.index = level.index + pd.offsets.BDay(1)
        ref = level[level.index <= f]
        if len(ref):
            level = level - float(ref.iloc[-1]) + float(hy0.iloc[0])
            chk = _check(hy0.diff(21).dropna(), level.reindex(hy0.index).diff(21).dropna())

            def ap():
                out["fred"]["BAMLH0A0HYM2"], n = _splice_series(hy, level)
                return n
            use("高收益利差的变化（5 项）", "VWEHX 相对中期国债的超额回报折算", chk, ap)
            cut["hy_level"] = f
    # 5. 广义美元指数
    dx, dxm = F.get("DTWEXBGS"), fx.get("DTWEXM")
    if dx is not None and dxm is not None:
        chk = _check(_ret(dx, 21), _ret(dxm, 21))

        def ap():
            out["fred"]["DTWEXBGS"], n = _splice_series(dx, dxm, scale=True)
            return n
        use("广义美元指数 1 个月变化", "FRED 主要货币美元指数（DTWEXM，已停更）", chk, ap)
    # 6. KRE 相对 SPY
    bkx = ng_extras.get("bkx")
    if bkx is not None and close("KRE") is not None and spy is not None:
        chk = _check(_rel(close("KRE"), spy, 63), _rel(bkx, spy, 63))

        def ap():
            out["prices"]["KRE"], n = _splice_price(P["KRE"], bkx)
            return n
        use("KRE 相对 SPY", "KBW 银行指数（Norgate）", chk, ap)
    else:
        rows.append({"proxy": "KRE 相对 SPY", "source": "KBW 银行指数", "ok": False, "used": False, "why": "缺数据"})
    # 7. SOFR − IORB：联邦基金实际利率减目标利率；2008-12-16 以后减超额准备金利率
    sofr, iorb, dff = F.get("SOFR"), F.get("IORB"), fx.get("DFF")
    tgt, ioer = fx.get("DFEDTAR"), fx.get("IOER")
    if iorb is not None and dff is not None and tgt is not None and ioer is not None:
        f = iorb.dropna().index[0]
        floor = pd.concat([tgt[tgt.index < pd.Timestamp("2008-12-16")], ioer[ioer.index >= pd.Timestamp("2008-12-16")]])
        floor = floor[floor.index < f]
        chk = _check((sofr - iorb.reindex(sofr.index, method="ffill")).dropna() if sofr is not None else pd.Series(dtype=float),
                     (dff - iorb.reindex(dff.index, method="ffill")).dropna())

        def ap():
            out["fred"]["SOFR"] = pd.concat([dff[dff.index < f], sofr[sofr.index >= f]]).sort_index()
            out["fred"]["IORB"] = pd.concat([floor, iorb]).sort_index()
            return int((dff.index < f).sum())
        chk["note"] = "核对用的是 2021 年以后的联邦基金利率 − IORB 对 SOFR − IORB"
        use("SOFR − IORB", "联邦基金实际利率减目标利率 / 超额准备金利率", chk, ap)
        cut["sofr_iorb"] = f
    # 8. TIPS 实际利率 3 个月变化：克利夫兰联储 10 年期实际利率（月度，按可用日期逐日延续）
    tips, cle = F.get("DFII10"), fx.get("REAINTRATREARAT10Y")
    if tips is not None and cle is not None:
        daily = cle.resample("B").ffill()
        chk = _check(tips.dropna().resample("ME").last().diff(3).dropna(), cle.resample("ME").last().diff(3).dropna())

        def ap():
            out["fred"]["DFII10"], n = _splice_series(tips, daily)
            return n
        use("10 年 TIPS 实际利率 3 个月变化", "克利夫兰联储 10 年期实际利率（月度）", chk, ap)
    return out, rows, cut


def drop_pre_original(cap, cut: dict):
    """代理指标只计分、不触发硬触发：原数据开始之前，去掉高收益利差水平一项和两条硬触发。"""
    from .capture import IIDS
    if "hy_level" in cut:
        f = pd.Timestamp(cut["hy_level"])
        m = cap.S.index < f
        if "s_hy" in IIDS:
            cap.S.loc[m, "s_hy"] = np.nan
    for i, d in enumerate(cap.S.index):
        drop = set()
        if "hy_level" in cut and d < pd.Timestamp(cut["hy_level"]):
            drop.add("hy_oas")
        if "sofr_iorb" in cut and d < pd.Timestamp(cut["sofr_iorb"]):
            drop.add("sofr_iorb")
        if drop:
            cap.triggers[i] = [t for t in cap.triggers[i] if t[0] not in drop]
    return cap

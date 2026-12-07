"""第八组（设计说明书第 12.1 节，2026-12-07 用户提出，第 4 次运行之前写定）：两种判断，以及判断后降到多少仓位。

第二种判断：下跌刚开始（跌到 5%、8%、10% 的判断点）时，判断这次回调会不会跌深（最终跌幅 15%，20% 只作参考）。
第一种判断：事前预警——现有三个信号在跌深的回调之前有没有报警、提前多少天、误报多少。
降到多少：规则报警时把总仓位上限降到 80%、60%、40%，模拟收益和回撤，对比买入持有和现行档位。

只输出汇总统计。逐次列出的回调只有标普自己的日期和跌幅，以及各规则成立与否（是 / 否），
不含由 Norgate 数据算出的任何数值。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from monitor.rules import MIN_COVERAGE

from . import metrics as M
from . import recombine as rc
from .evaluate import H6M, clusters

START = 0.05                    # 回调从跌到 5% 开始
CHECKPOINTS = (0.05, 0.08, 0.10)
DEEP, DEEP2 = 0.15, 0.20        # 跌得深：主标准 15%，20% 只作参考
SELECT_END = "2007-12-31"       # 判断点在这之前的回调用来选，之后的用来验
CAPS = (0.8, 0.6, 0.4)          # 档位表第 3、4、5 档的总敞口上限
RULES = ("R1", "R2", "R3", "R4", "R5")
RULE_NAMES = {"R1": "R1 现行系统（档位第 3 档或更严）", "R2": "R2 宏观与信用确认", "R3": "R3 内部走坏",
              "R4": "R4 急跌冲击", "R5": "R5 任一确认（R2/R3/R4）"}
N_JUDGE = len(RULES) * len(CHECKPOINTS)     # 采用门槛按 15 次比较提高
N_PERM = 5000
SIM_PERIODS = {"all": ("1993-02-01", None), "select": ("1993-02-01", SELECT_END), "validate": ("2008-01-01", None)}
WARN_SIGNALS = {"top_total": "顶部风险总分 ≥ 70", "top_trigger": "顶部触发信号 ≥ 70", "level3": "系统性风险 L3 以上"}
EPS = 1e-12


def _p(x, n=1):
    return None if x is None or not np.isfinite(x) else round(float(x) * 100, n)


def _r(x, n=2):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


def _kname(k):
    return f"{int(round(k * 100))}%"


# ------------------------------------------------------------------ 回调
def find_episodes(spx: pd.Series, start=None) -> list[dict]:
    """回撤（距 52 周最高收盘）第一次达到 5% 开始，标普重新创 52 周新高结束。

    最终跌幅 = 这期间最低收盘相对起跌前 52 周高点的跌幅；判断点按同一个高点算。
    """
    spx = spx.dropna()
    hi = spx.rolling(252, min_periods=200).max()
    vals, hiv, idx = spx.to_numpy(float), hi.to_numpy(float), spx.index
    start = pd.Timestamp(start) if start is not None else None
    eps, ep = [], None
    for i in range(len(vals)):
        if np.isnan(hiv[i]):
            continue
        if ep is None:
            if start is not None and idx[i] < start:
                continue
            if 1 - vals[i] / hiv[i] < START - EPS:
                continue
            lo = max(0, i - 251)
            j = lo + int(np.argmax(vals[lo:i + 1]))
            ep = {"peak_i": j, "peak_px": float(vals[j]), "start_i": i, "cross_i": {}, "deep_i": {},
                  "low_px": float(vals[i]), "low_i": i, "end_i": None}
        px = vals[i]
        depth = 1 - px / ep["peak_px"]
        for k in CHECKPOINTS:
            if k not in ep["cross_i"] and depth >= k - EPS:
                ep["cross_i"][k] = i
        for d in (DEEP, DEEP2):
            if d not in ep["deep_i"] and depth >= d - EPS:
                ep["deep_i"][d] = i
        if px < ep["low_px"]:
            ep["low_px"], ep["low_i"] = float(px), i
        if i > ep["start_i"] and px >= hiv[i] - 1e-9:          # 创 52 周新高，这次回调结束
            ep["end_i"] = i
            eps.append(ep)
            ep = None
    if ep is not None:
        eps.append(ep)
    for e in eps:
        e["depth"] = 1 - e["low_px"] / e["peak_px"]
        e["ended"] = e["end_i"] is not None
        e["deep"] = {d: True if d in e["deep_i"] else (False if e["ended"] else None) for d in (DEEP, DEEP2)}
        e["peak"], e["start"], e["low"] = idx[e["peak_i"]], idx[e["start_i"]], idx[e["low_i"]]
        e["end"] = idx[e["end_i"]] if e["ended"] else None
        e["cross"] = {k: idx[i] for k, i in e["cross_i"].items()}
        e["deep_date"] = idx[e["deep_i"][DEEP]] if DEEP in e["deep_i"] else None
        e["cross_px"] = {k: float(vals[i]) for k, i in e["cross_i"].items()}
        e["days_to_start"] = e["start_i"] - e["peak_i"]
        e["end_px"] = float(vals[e["end_i"]]) if e["ended"] else float(vals[-1])
    return eps


def base_rates(eps: list[dict], start=None, end=None) -> dict:
    """不看系统：到了判断点以后，最终跌深的比例。"""
    out = {"episodes": 0, "by_depth": {}, "checkpoints": {},
           "from": str(pd.Timestamp(start).date()) if start is not None else None}
    sel = [e for e in eps if (start is None or e["start"] >= pd.Timestamp(start))
           and (end is None or e["start"] <= pd.Timestamp(end))]
    done = [e for e in sel if e["ended"] or e["deep"][DEEP]]
    out["episodes"] = len(sel)
    out["unfinished"] = len(sel) - len(done)
    for lo, hi, label in ((0.05, 0.10, "5%–10%"), (0.10, 0.15, "10%–15%"), (0.15, 0.20, "15%–20%"),
                          (0.20, 9, "20% 以上")):
        out["by_depth"][label] = sum(1 for e in sel if lo - EPS <= e["depth"] < hi and (e["ended"] or e["depth"] >= DEEP))
    for k in CHECKPOINTS:
        row = {}
        reach = [e for e in sel if k in e["cross"]]
        row["reached"] = len(reach)
        for d in (DEEP, DEEP2):
            known = [e for e in reach if e["deep"][d] is not None]
            n_deep = sum(1 for e in known if e["deep"][d])
            row[_kname(d)] = {"n": len(known), "deep": n_deep, "pct": _p(n_deep / len(known)) if known else None}
        further = [1 - e["low_px"] / e["cross_px"][k] for e in reach if e["ended"]]
        row["median_further_pct"] = _p(np.median(further)) if further else None
        out["checkpoints"][_kname(k)] = row
    return out


# ------------------------------------------------------------------ 规则（逐日：1 成立，0 不成立，NaN 不知道）
def rule_series(df: pd.DataFrame, cap, spx: pd.Series) -> dict[str, pd.Series]:
    idx = df.index
    tier = pd.to_numeric(df["tier"], errors="coerce")
    r1 = (tier >= 3).astype(float).where(tier.notna())
    sysf = rc.all_readings(cap, rc.Scheme())["systemic"]
    dims = pd.concat([sysf.get(f"dim_{k}", pd.Series(np.nan, index=idx)) for k in ("credit", "funding", "recession")],
                     axis=1)
    lit, have = (dims >= 50).sum(axis=1), dims.notna().sum(axis=1)
    r2 = (lit >= 2).astype(float).where(have >= 2)
    X = cap.X
    a200, close, sma, slope = X["above200"], X["close"], X["sma200"], X["slope"]
    ok3 = a200.notna() & close.notna() & sma.notna() & slope.notna()
    r3 = ((a200 < 40) & (close < sma) & (slope < 0)).astype(float).where(ok3)
    s = spx.dropna()
    drop15 = (1 - s / s.rolling(15, min_periods=15).max()).reindex(idx)
    vix = X["vix"]
    ok4 = drop15.notna() & vix.notna()
    r4 = ((drop15 >= 0.05 - EPS) & (vix >= 30)).astype(float).where(ok4)
    parts = pd.concat([r2, r3, r4], axis=1)
    r5 = pd.Series(np.where((parts == 1).any(axis=1), 1.0, np.where(parts.notna().all(axis=1), 0.0, np.nan)), index=idx)
    return {"R1": r1, "R2": r2, "R3": r3, "R4": r4, "R5": r5}


# ------------------------------------------------------------------ 第二种判断：判断点当天分深浅
def _judge_stats(flags: np.ndarray, deep: np.ndarray) -> dict:
    n, nd = len(flags), int(deep.sum())
    nf = int(flags.sum())
    fd = int((flags & deep).sum())
    nfd = int((~flags & deep).sum())
    return {"n": n, "deep": nd, "flagged": nf, "flagged_deep": fd, "false": nf - fd,
            "base_pct": _p(nd / n) if n else None,
            "p_flag_pct": _p(fd / nf) if nf else None,
            "p_noflag_pct": _p(nfd / (n - nf)) if n - nf else None,
            "hit_pct": _p(fd / nd) if nd else None}


def _better(st: dict) -> bool | None:
    a, b = st.get("p_flag_pct"), st.get("p_noflag_pct")
    if st.get("flagged", 0) == 0 or st.get("n", 0) - st.get("flagged", 0) == 0:
        return None
    return bool(a > b)


def perm_share(flags: np.ndarray, deep: np.ndarray, n: int, rng) -> float | None:
    """把同样多的"成立"随机分给这些回调，成立时跌深的比例不低于真实规则的占比。"""
    nf = int(flags.sum())
    if nf == 0 or nf == len(flags):
        return None
    real = deep[flags].mean()
    hits = 0
    for _ in range(n):
        pick = rng.choice(len(flags), size=nf, replace=False)
        hits += deep[pick].mean() >= real - EPS
    return round(hits / n, 4)


def judge(eps, rules, df_index, d=DEEP, n_perm=N_PERM, seed=8) -> dict:
    rng = np.random.default_rng(seed)
    first, last = df_index[0], df_index[-1]
    out = {}
    for k in CHECKPOINTS:
        kk = _kname(k)
        out[kk] = {}
        for r in RULES:
            rows = []
            for e in eps:
                dt = e["cross"].get(k)
                if dt is None or dt < first or dt > last or e["deep"][d] is None:
                    continue
                v = rules[r].get(dt, np.nan)
                if v is None or not np.isfinite(v):
                    continue
                rows.append((dt, bool(v == 1), bool(e["deep"][d])))
            if len(rows) < 3:
                out[kk][r] = {"n": len(rows), "note": "可检验的回调不到 3 次"}
                continue
            dts = np.array([x[0] for x in rows])
            fl = np.array([x[1] for x in rows])
            dp = np.array([x[2] for x in rows])
            st = _judge_stats(fl, dp)
            sel = dts <= np.datetime64(pd.Timestamp(SELECT_END))
            st["select"] = _judge_stats(fl[sel], dp[sel])
            st["validate"] = _judge_stats(fl[~sel], dp[~sel])
            st["perm_share"] = perm_share(fl, dp, n_perm, rng) if d == DEEP else None
            loo = []
            for j in np.where(dp)[0]:
                m = np.ones(len(fl), bool)
                m[j] = False
                loo.append(_better(_judge_stats(fl[m], dp[m])))
            st["loo_n"], st["loo_same"] = len(loo), sum(1 for x in loo if x)
            need = 0.05 / N_JUDGE
            st["adopt"] = bool(_better(st["select"]) and _better(st["validate"])
                               and (st["hit_pct"] or 0) >= 50 and st["perm_share"] is not None
                               and st["perm_share"] < need and loo and all(loo)) if d == DEEP else None
            out[kk][r] = st
    return out


# ------------------------------------------------------------------ 第二种判断：逐日报警的路径
def episode_frame(eps, idx: pd.DatetimeIndex, spx: pd.Series) -> pd.DataFrame:
    """每天是否在回调里、这次回调已跌多少（相对起跌前高点）、第几次回调。"""
    px = spx.reindex(idx).to_numpy(float)
    pos = {d: i for i, d in enumerate(idx)}
    in_ep = np.zeros(len(idx), bool)
    depth = np.full(len(idx), np.nan)
    eid = np.full(len(idx), -1)
    for n, e in enumerate(eps):
        a = pos.get(e["start"])
        if a is None:
            if e["start"] < idx[0] and (e["end"] is None or e["end"] > idx[0]):
                a = 0
            else:
                continue
        b = pos.get(e["end"], len(idx)) if e["ended"] else len(idx)
        if e["ended"] and e["end"] > idx[-1]:
            b = len(idx)
        in_ep[a:b] = True                    # 创新高那天回调已结束
        depth[a:b] = 1 - px[a:b] / e["peak_px"]
        eid[a:b] = n
    return pd.DataFrame({"in_ep": in_ep, "depth": depth, "eid": eid}, index=idx)


def alert_on(rule: pd.Series, k: float, epf: pd.DataFrame, px: pd.Series, sma50: pd.Series,
             bottom60: pd.Series) -> pd.Series:
    """报警开始：回调已到判断点、规则成立、标普在 50 日线之下（且底部形成没到 60）。
    解除：底部形成 ≥ 60，或连续 10 个交易日收在 50 日线之上，或回调结束。"""
    r = rule.reindex(epf.index).to_numpy(float)
    p, s = px.to_numpy(float), sma50.to_numpy(float)
    b60 = bottom60.reindex(epf.index).fillna(False).to_numpy(bool)
    in_ep, dep = epf["in_ep"].to_numpy(bool), epf["depth"].to_numpy(float)
    on, streak = False, 0
    out = np.zeros(len(r), bool)
    for i in range(len(r)):
        above = np.isfinite(s[i]) and p[i] > s[i]
        streak = streak + 1 if above else 0
        if on:
            if b60[i] or streak >= 10 or not in_ep[i]:
                on = False
        elif (in_ep[i] and dep[i] >= k - EPS and r[i] == 1 and np.isfinite(s[i]) and p[i] < s[i]
              and not b60[i]):
            on = True
        out[i] = on
    return pd.Series(out, index=epf.index)


def path_stats(eps, on: pd.Series, k: float, px: pd.Series, d=DEEP) -> dict:
    """每次回调里第一次报警时已跌多少、之后还跌多少；跌深的有几次在跌到 15% 之前报了警。"""
    idx = on.index
    pos = {t: i for i, t in enumerate(idx)}
    onv, pv = on.to_numpy(bool), px.to_numpy(float)
    deep_rows, shallow_rows = [], []
    for e in eps:
        if e["deep"][d] is None or k not in e["cross"] or e["cross"][k] not in pos:
            continue
        a = pos[e["cross"][k]]
        b = pos.get(e["end"], len(idx)) if e["ended"] else len(idx)
        hits = np.where(onv[a:b])[0]
        first = a + hits[0] if len(hits) else None
        if first is None:
            (deep_rows if e["deep"][d] else shallow_rows).append(None)
            continue
        dep_at = 1 - pv[first] / e["peak_px"]
        further = 1 - e["low_px"] / pv[first] if first <= pos.get(e["low"], len(idx)) else 0.0
        after = e["end_px"] / pv[first] - 1
        (deep_rows if e["deep"][d] else shallow_rows).append((dep_at, further, after))
    dr = [x for x in deep_rows if x is not None]
    sr = [x for x in shallow_rows if x is not None]
    early = [x for x in dr if x[0] < d - EPS]
    return {"deep_n": len(deep_rows), "deep_alerted": len(dr), "deep_alerted_early": len(early),
            "deep_median_depth_at_alert_pct": _p(np.median([x[0] for x in dr])) if dr else None,
            "deep_median_further_pct": _p(np.median([x[1] for x in dr])) if dr else None,
            "shallow_n": len(shallow_rows), "shallow_alerted": len(sr),
            "shallow_median_depth_at_alert_pct": _p(np.median([x[0] for x in sr])) if sr else None,
            "shallow_median_rebound_pct": _p(np.median([x[2] for x in sr])) if sr else None}


# ------------------------------------------------------------------ 降到多少：模拟
def _exp_frame(e: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({"exposure": e.astype(float) * 100}, index=e.index)


def sim(e: pd.Series, c: M.Ctx, eps, ref: pd.Series | None = None, boot: int = 0, rng=None) -> dict:
    """e：每天的总仓位（1 = 100%）。ref：对照的仓位（None = 买入持有）。"""
    ret = M.tier_returns(_exp_frame(e), c)
    ref = pd.Series(1.0, index=e.index) if ref is None else ref
    rret = M.tier_returns(_exp_frame(ref), c)
    out = {}
    for tag, (a, b) in SIM_PERIODS.items():
        out[tag] = M.perf(ret, c.rf, a, b, exposure=e)
        out[tag + "_ref"] = M.perf(rret, c.rf, a, b, exposure=ref)
    # 每次回调（前高到回调结束）方案比对照多赚或少亏多少个百分点
    deep_d, shallow_d = [], []
    for ep in eps:
        if ep["deep"][DEEP] is None or ep["peak"] < pd.Timestamp(SIM_PERIODS["all"][0]):
            continue
        hi = ep["end"] if ep["ended"] else e.index[-1]
        x = M._cut(ret, ep["peak"] + pd.Timedelta(days=1), hi)
        y = M._cut(rret, ep["peak"] + pd.Timedelta(days=1), hi)
        if len(x) < 2:
            continue
        diff = float((1 + x).prod() - (1 + y).prod())
        (deep_d if ep["deep"][DEEP] else shallow_d).append(diff)
    out["deep_saved_pp"] = _p(np.sum(deep_d)) if deep_d else None
    out["deep_n"] = len(deep_d)
    out["shallow_cost_pp"] = _p(np.sum(shallow_d)) if shallow_d else None
    out["shallow_n"] = len(shallow_d)
    out["shallow_mean_pp"] = _p(np.mean(shallow_d)) if shallow_d else None
    if boot and rng is not None:
        from .groups import sharpe_diff_boot
        out["boot_validate"] = sharpe_diff_boot(_exp_frame(e), _exp_frame(ref), c, *SIM_PERIODS["validate"], boot, rng)
    return out


def _sim_ok(s: dict) -> bool:
    for tag in ("select", "validate"):
        a, b = s.get(tag) or {}, s.get(tag + "_ref") or {}
        if None in (a.get("sharpe"), b.get("sharpe"), a.get("max_dd_pct"), b.get("max_dd_pct")):
            return False
        if not (a["sharpe"] >= b["sharpe"] and a["max_dd_pct"] > b["max_dd_pct"]):
            return False
    return True


def top_alert(df: pd.DataFrame) -> pd.Series:
    """事前预警的降仓方案：顶部风险总分 ≥ 70 时开始，降到 60 以下（或没有数）解除。"""
    t = df["top_risk"].to_numpy(float)
    on, out = False, np.zeros(len(t), bool)
    for i, v in enumerate(t):
        if on:
            if not np.isfinite(v) or v < 60:
                on = False
        elif np.isfinite(v) and v >= 70:
            on = True
        out[i] = on
    return pd.Series(out, index=df.index)


# ------------------------------------------------------------------ 第一种判断：事前预警
def warn_signals(df: pd.DataFrame) -> dict[str, pd.Series]:
    trig = df["top_trigger"].where(df["cov_top_trigger"] >= MIN_COVERAGE)
    lv = df["level_rule"].dropna().str[1].astype(int).reindex(df.index)
    return {"top_total": (df["top_risk"] >= 70).astype(float).where(df["top_risk"].notna()),
            "top_trigger": (trig >= 70).astype(float).where(trig.notna()),
            "level3": (lv >= 3).astype(float).where(lv.notna())}


def early_warning(eps, sig: dict[str, pd.Series], idx) -> dict:
    pos = {t: i for i, t in enumerate(idx)}
    out = {}
    for name, s in sig.items():
        v = s.reindex(idx).to_numpy(float)
        rows = {"deep": [], "shallow": []}
        for e in eps:
            if e["deep"][DEEP] is None or e["start"] not in pos:
                continue
            b = pos[e["start"]]
            a = max(0, b - H6M)
            w = v[a:b + 1]
            if not np.isfinite(w).any():
                continue
            hit = np.where(w == 1)[0]
            lead = (b - (a + hit[0])) if len(hit) else None
            rows["deep" if e["deep"][DEEP] else "shallow"].append(lead)
        dl = [x for x in rows["deep"] if x is not None]
        sl = [x for x in rows["shallow"] if x is not None]
        # 信号段的第一天：之后 6 个月内有跌深的回调开始，或者正处在一次跌深的回调里、还没跌到 15%，算报对；否则算误报
        cl = clusters(pd.Series(v == 1, index=idx))
        false = sum(1 for a_d, _b in cl if not _warned_right(a_d, eps, pos))
        out[name] = {"deep_n": len(rows["deep"]), "deep_warned": len(dl),
                     "deep_median_lead_days": int(np.median(dl)) if dl else None,
                     "shallow_n": len(rows["shallow"]), "shallow_warned": len(sl),
                     "clusters": len(cl), "false_clusters": false}
    return out


def _warned_right(a_d, eps, pos) -> bool:
    ia = pos[a_d]
    for e in eps:
        if not e["deep"][DEEP]:
            continue
        if e["start"] in pos and 0 <= pos[e["start"]] - ia <= H6M:
            return True
        if e["start"] <= a_d < e["deep_date"]:
            return True
    return False


# ------------------------------------------------------------------ 诊断：判断点当天各读数分深浅的能力
def _auc(x: np.ndarray, y: np.ndarray) -> float | None:
    """跌深的回调里数值比没跌深的大的概率（并列算一半）。"""
    a, b = x[y], x[~y]
    if len(a) < 2 or len(b) < 2:
        return None
    gt = (a[:, None] > b[None, :]).mean()
    eq = (a[:, None] == b[None, :]).mean()
    return round(float(gt + 0.5 * eq), 3)


def diagnostics(eps, df: pd.DataFrame, cap, k: float = 0.05) -> dict:
    sysf = rc.all_readings(cap, rc.Scheme())["systemic"]
    feats = {"系统性风险读数": df["systemic"], "中期趋势": df["mid_trend"], "短期趋势": df["short_trend"],
             "顶部风险总分": df["top_risk"], "顶部触发信号": df["top_trigger"], "顶部脆弱度": df["top_fragility"],
             "底部形成": df["bottom"], "200 日线上方占比": cap.X["above200"], "VIX": cap.X["vix"]}
    for dk, name in (("credit", "信用"), ("funding", "资金与流动性"), ("recession", "衰退"), ("banks", "银行"),
                     ("contagion", "市场传染")):
        if f"dim_{dk}" in sysf:
            feats[f"系统性风险·{name}维度"] = sysf[f"dim_{dk}"]
    if "v_cape" in cap.S:
        feats["CAPE 得分"] = cap.S["v_cape"]
    out = {}
    rows = [e for e in eps if k in e["cross"] and e["deep"][DEEP] is not None and e["cross"][k] in df.index]
    for name, s in list(feats.items()) + [("从前高跌到 5% 用的交易日数", None)]:
        xs, ys = [], []
        for e in rows:
            v = float(e["days_to_start"]) if s is None else s.get(e["cross"][k], np.nan)
            if v is None or not np.isfinite(v):
                continue
            xs.append(float(v))
            ys.append(bool(e["deep"][DEEP]))
        out[name] = {"n": len(xs), "deep": int(sum(ys)), "auc": _auc(np.array(xs), np.array(ys, bool)) if xs else None}
    return out


# ------------------------------------------------------------------ 逐次列出（只有标普的日期、跌幅和是否成立）
def episode_table(eps, rules, on5: pd.Series, pxv: pd.Series, min_depth=0.10) -> list:
    """跌幅 10% 以上（或还没结束）的回调：标普的日期、跌幅，跌到 5% 那天各规则是否成立，R5 第一次报警时已跌多少。"""
    idx = pxv.index
    pos = {t: i for i, t in enumerate(idx)}
    pv, onv = pxv.to_numpy(float), on5.to_numpy(bool)
    out = []
    for e in eps:
        if e["start"] not in pos or (e["depth"] < min_depth and e["ended"]):
            continue
        dt = e["start"]
        row = {"peak": str(e["peak"].date()), "start5": str(dt.date()), "low": str(e["low"].date()),
               "depth_pct": _p(e["depth"]), "days_to_5": int(e["days_to_start"]), "ended": e["ended"],
               "deep": e["deep"][DEEP],
               "flags5": {r: (None if not np.isfinite(rules[r].get(dt, np.nan)) else bool(rules[r][dt] == 1))
                          for r in RULES}}
        a = pos[dt]
        b = pos.get(e["end"], len(idx)) if e["ended"] else len(idx)
        hits = np.where(onv[a:b])[0]
        row["r5_alert_depth_pct"] = _p(1 - pv[a + hits[0]] / e["peak_px"]) if len(hits) else None
        out.append(row)
    return out


# ------------------------------------------------------------------ 总入口
def run(cap, df: pd.DataFrame, c: M.Ctx, boot: int = 1000, n_perm: int = N_PERM, seed: int = 88,
        spx_long: pd.Series | None = None) -> dict:
    rng = np.random.default_rng(seed)
    spx = c.spx
    idx = df.index
    eps = [e for e in find_episodes(spx) if e["start"] >= idx[0]]
    long = spx_long.dropna() if spx_long is not None and len(spx_long.dropna()) > len(spx.dropna()) else spx.dropna()
    long_from = max(pd.Timestamp("1950-01-01"), long.index[min(199, len(long) - 1)])
    pxv = spx.reindex(idx)
    res = {"definition": {"start": START, "checkpoints": [_kname(k) for k in CHECKPOINTS], "deep": _kname(DEEP),
                          "deep2": _kname(DEEP2), "select_end": SELECT_END, "n_judge": N_JUDGE}}
    res["base_1990"] = base_rates(eps, start=idx[0])
    res["base_1950"] = base_rates(find_episodes(long), start=long_from)
    res["base_1950"]["data_from"] = str(long.index[0].date())
    rules = rule_series(df, cap, spx)
    res["rule_days"] = {r: {"known": int(s.notna().sum()), "first": str(s.dropna().index[0].date()) if s.notna().any() else None}
                        for r, s in rules.items()}
    res["judge"] = judge(eps, rules, idx, DEEP, n_perm)
    res["judge20"] = judge(eps, rules, idx, DEEP2, n_perm)
    sma50 = spx.dropna().rolling(50, min_periods=50).mean().reindex(idx)
    bottom60 = (df["bottom"].where(df["cov_bottom"] >= MIN_COVERAGE) >= 60)
    epf = episode_frame(eps, idx, spx)
    ons = {}
    res["path"] = {}
    for k in CHECKPOINTS:
        res["path"][_kname(k)] = {}
        for r in RULES:
            on = alert_on(rules[r], k, epf, pxv, sma50, bottom60)
            ons[(r, k)] = on
            res["path"][_kname(k)][r] = path_stats(eps, on, k, pxv)
    # 降到多少
    adopted = [(r, k) for k in CHECKPOINTS for r in RULES
               if (res["judge"].get(_kname(k), {}).get(r) or {}).get("adopt")]
    m = len(CAPS) * len(adopted) + 1
    need = round(1 - 0.05 / m, 4)
    res["sim_need"] = need
    res["sim_m"] = m
    tier_e = (pd.to_numeric(df["exposure"], errors="coerce") / 100).fillna(1.0)
    res["sim"] = []
    for k in CHECKPOINTS:
        for r in RULES:
            on = ons[(r, k)]
            for cp in CAPS:
                e = pd.Series(np.where(on.to_numpy(bool), cp, 1.0), index=idx)
                is_cand = (r, k) in adopted
                s = sim(e, c, eps, boot=boot if is_cand else 0, rng=rng)
                ov = np.minimum(tier_e, e)
                s_ov = sim(ov, c, eps, ref=tier_e)
                row = {"rule": r, "k": _kname(k), "cap": int(cp * 100), "alone": s,
                       "overlay": {t: s_ov.get(t) for t in ("all", "all_ref", "validate", "validate_ref")}
                       | {"deep_saved_pp": s_ov.get("deep_saved_pp"), "shallow_cost_pp": s_ov.get("shallow_cost_pp")},
                       "alert_days": int(on.sum()), "alert_pct": _p(on.mean()),
                       "candidate": is_cand}
                b = s.get("boot_validate") or {}
                row["adopt"] = bool(is_cand and _sim_ok(s) and b.get("share_pos") is not None and b["share_pos"] >= need)
                res["sim"].append(row)
    # 第一种判断
    sig = warn_signals(df)
    res["warning"] = early_warning(eps, sig, idx)
    ton = top_alert(df)
    e = pd.Series(np.where(ton.to_numpy(bool), 0.8, 1.0), index=idx)
    s = sim(e, c, eps, boot=boot, rng=rng)
    b = s.get("boot_validate") or {}
    res["top_sim"] = {"alone": s, "alert_days": int(ton.sum()), "alert_pct": _p(ton.mean()),
                      "first_day_with_data": str(df["top_risk"].dropna().index[0].date()) if df["top_risk"].notna().any() else None,
                      "adopt": bool(_sim_ok(s) and b.get("share_pos") is not None and b["share_pos"] >= need)}
    res["diagnostics"] = {_kname(k): diagnostics(eps, df, cap, k) for k in CHECKPOINTS}
    res["episodes"] = episode_table(eps, rules, ons[("R5", 0.05)], pxv)
    return res

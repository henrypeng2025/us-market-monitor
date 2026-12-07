"""第 3 次运行：按设计说明书第 12.1 节跑第二到七组检验。

输入：一份 capture（逐日指标分数）和 Ctx（前瞻收益、回撤等）。所有方案都在同一份分数上重新组合，
所以一次运行可以比较几十个方案。输出只有汇总统计。
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from monitor.rules import MIN_COVERAGE, READINGS, STATE_RULES

from . import metrics as M
from . import recombine as rc
from .evaluate import DD_EVENT, H1M, H3M, H6M, H12M, clusters, spearman

PERIODS3 = [("全部", None, None), ("1990–2007", None, "2007-12-31"), ("2008–2016", "2008-01-01", "2016-12-31"),
            ("2017 年以后", "2017-01-01", None)]
# 选和验分开（第 12.1 节第六组）
SPLITS = {"bottom": (("1990-01-01", "2007-12-31"), ("2008-01-01", None)),
          "short_trend": (("2000-01-01", "2007-12-31"), ("2008-01-01", None)),
          "other": (("2008-01-01", "2016-12-31"), ("2017-01-01", None))}
CRISES = [("海湾战争", "1990-07-01", "1990-10-31"), ("俄罗斯违约、LTCM", "1998-07-01", "1998-10-31"),
          ("互联网泡沫破裂", "2000-03-01", "2002-10-31"), ("金融危机", "2007-10-01", "2009-03-31"),
          ("欧债危机、闪崩", "2010-04-01", "2010-07-31"), ("美债降级", "2011-04-01", "2011-10-31"),
          ("油价暴跌、人民币贬值", "2015-05-01", "2016-02-29"), ("加息与贸易摩擦", "2018-09-01", "2018-12-31"),
          ("新冠疫情", "2020-02-01", "2020-03-31"), ("加息熊市", "2022-01-01", "2022-10-31"),
          ("日元套息交易平仓", "2024-07-01", "2024-08-31"), ("关税冲击", "2025-02-01", "2025-04-30")]


def log(msg):
    print(msg, flush=True)


# ------------------------------------------------------------------ 一张"成绩单"
def scorecard(df, c: M.Ctx, start=None, end=None, top_thr=70, bottom_thr=60) -> dict:
    return {"short": M.trend(df, c, "short_trend", H1M, start, end),
            "mid": M.trend(df, c, "mid_trend", H3M, start, end),
            "trigger": M.top(df, c, start, end, thr=top_thr),
            "top_total": M.top(df, c, start, end, thr=top_thr, col="top_risk", need_cov=False),
            "fragility": M.top(df, c, start, end, thr=top_thr, col="top_fragility", need_cov=False),
            "bottom": M.bottom(df, c, start, end, thr=bottom_thr),
            "systemic": M.systemic(df, c, start, end),
            "state": M.state(df, c, start, end),
            "tier": M.tier(df, c, start or "1993-02-01", end)}


def by_period(df, c, **kw) -> dict:
    return {name: scorecard(df, c, a, b, **kw) for name, a, b in PERIODS3}


# ------------------------------------------------------------------ 第二组
def group2(df, c) -> dict:
    out = by_period(df, c)
    # 三段方向是否一致
    cons = {}
    for key, f in (("短期趋势：分数比 20 日线更能预测之后 1 个月涨跌",
                    lambda s: _gt(s["short"].get("sp_ret"), s["short"].get("naive_sp_ret"))),
                   ("中期趋势：分数比 200 日线更能预测之后 3 个月涨跌",
                    lambda s: _gt(s["mid"].get("sp_ret"), s["mid"].get("naive_sp_ret"))),
                   ("顶部触发信号 ≥ 70 之后半年跌 10% 的概率高于平时",
                    lambda s: _gt(s["trigger"].get("lift_6m"), 1.0)),
                   ("底部形成 ≥ 60 之后半年上涨的比例高于回撤期间随便哪天",
                    lambda s: _gt(s["bottom"].get("win6_pct"), s["bottom"].get("ctrl_win6_pct"))),
                   ("系统性风险 L4–L5 之后 3 个月跌 10% 的概率高于 L1–L3",
                    lambda s: _gt(s["systemic"].get("p_hi"), s["systemic"].get("p_lo"))),
                   ("仓位档位的夏普比率高于买入持有",
                    lambda s: _gt(s["tier"].get("sharpe"), s["tier"].get("bh_sharpe")))):
        vals = {name: f(out[name]) for name, _a, _b in PERIODS3[1:]}
        have = [v for v in vals.values() if v is not None]
        cons[key] = {"periods": vals, "verdict": ("三段一致" if have and len(set(have)) == 1 and len(have) >= 2
                                                  else ("只有一段有数" if len(have) <= 1 else "不稳"))}
    return {"periods": out, "consistency": cons}


def _gt(a, b):
    return None if a is None or b is None else bool(a > b)


# ------------------------------------------------------------------ 第三组
PRIMARY = {"short_trend": ("short", "sp_ret", 1), "mid_trend": ("mid", "sp_ret", 1),
           "top_trigger": ("trigger", "lift_6m", 1), "top_fragility": ("fragility", "lift_6m", 1),
           "bottom": ("bottom", "win6_pct", 1), "systemic": ("systemic", "sp_level_dd", 1)}


def group3(cap, c, base_df) -> dict:
    out = {"ablation": {}, "special": {}, "triggers": {}, "single": []}
    base_sc = scorecard(base_df, c)
    for key, spec in READINGS.items():
        sec, met, sign = PRIMARY[key]
        rows = []
        for dk, (dname, w, items) in spec["dims"].items():
            if len(spec["dims"]) <= 1:
                continue
            df = rc.apply(cap, rc.Scheme(name=f"去掉{dname}", drop_dims=((key, dk),)))
            sc = scorecard(df, c)
            b, v = base_sc[sec].get(met), sc[sec].get(met)
            rows.append({"dim": dk, "name": dname, "weight": round(w, 3), "items": len(items), "metric": met,
                         "base": b, "without": v, "extra": _extra_metrics(sec, sc[sec]),
                         "simplify_candidate": None if b is None or v is None else bool(v * sign >= b * sign)})
        out["ablation"][key] = {"name": spec["name"], "rows": rows, "base_extra": _extra_metrics(sec, base_sc[sec])}
    specials = [("顶部风险合成比例改为 0.5 / 0.5", rc.Scheme(top_weights=(0.5, 0.5)), "top_total"),
                ("顶部风险只用触发信号", rc.Scheme(top_weights=(0.0, 1.0)), "top_total"),
                ("底部条件型指标不只在回撤时计分", rc.Scheme(no_bottom_conditional=True), "bottom"),
                ("去掉底部封顶规则", rc.Scheme(bottom_cap=False), "bottom"),
                ("宽度背离远离高点时不再固定记 25", rc.Scheme(no_breadth_div_fixed=True), "trigger"),
                ("系统性风险降级不用等 10 天", rc.Scheme(downgrade_days=1), "systemic")]
    for name, sch, sec in specials:
        df = rc.apply(cap, sch)
        sc = scorecard(df, c)
        out["special"][name] = {"section": sec, "base": _extra_metrics(sec, base_sc[sec]),
                                "variant": _extra_metrics(sec, sc[sec]),
                                "tier_base": _tier_brief(base_sc["tier"]), "tier_variant": _tier_brief(sc["tier"])}
    out["triggers"] = hard_trigger_stats(cap, c, base_df)
    out["single"] = single_indicator(cap, c)
    return out


def _extra_metrics(sec, d):
    keys = {"short": ("days", "sp_ret", "sp_vol", "strong_minus_weak_pct"),
            "mid": ("days", "sp_ret", "sp_vol", "strong_minus_weak_pct"),
            "trigger": ("days", "clusters", "lift_6m", "false_clusters", "warned_share_pct"),
            "top_total": ("days", "clusters", "lift_6m", "false_clusters", "warned_share_pct"),
            "fragility": ("days", "clusters", "lift_6m", "warned_share_pct"),
            "bottom": ("days", "clusters", "win6_pct", "newlow_pct"),
            "systemic": ("p_hi", "p_lo", "sp_level_dd", "monotonic")}[sec]
    return {k: d.get(k) for k in keys}


def _tier_brief(t):
    return {k: t.get(k) for k in ("cagr_pct", "max_dd_pct", "sharpe", "avg_exposure_pct")}


def hard_trigger_stats(cap, c, df) -> dict:
    ids = sorted({t[0] for day in cap.triggers for t in day})
    out = {}
    pos = {d: i for i, d in enumerate(df.index)}
    for tid in ids:
        sig = pd.Series([any(t[0] == tid for t in day) for day in cap.triggers], index=df.index)
        cl = clusters(sig)
        firsts = [a for a, _b in cl]
        dd3 = [c.dd63.get(a, np.nan) for a in firsts]
        leads = []
        for e in c.episodes:
            if e["peak"] not in pos:
                continue
            i = pos[e["peak"]]
            win = df.index[max(0, i - H6M):min(len(df.index), i + H6M)]
            hits = [d for d in win if sig.get(d, False)]
            if hits:
                leads.append(pos[hits[0]] - i)
        valid = [x for x in dd3 if np.isfinite(x)]
        out[tid] = {"days": int(sig.sum()), "episodes": len(cl),
                    "first": str(firsts[0].date()) if firsts else None,
                    "p_dd10_3m_after_pct": M._p(np.mean([x <= DD_EVENT for x in valid])) if valid else None,
                    "mean_dd3m_after_pct": M._p(np.mean(valid)) if valid else None,
                    "days_vs_peak": leads}
    return out


TARGET = {"short_trend": ("r", H1M, 1), "mid_trend": ("r", H3M, 1), "top_fragility": ("dd", H6M, -1),
          "top_trigger": ("dd", H6M, -1), "bottom": ("r", H6M, 1), "systemic": ("dd", H3M, -1)}


def single_indicator(cap, c) -> list:
    out = []
    for key, spec in READINGS.items():
        kind, h, sign = TARGET[key]
        tgt = c.r[h] if kind == "r" else (c.dd126 if h == H6M else c.dd63)
        for dk, (_dn, _w, items) in spec["dims"].items():
            for iid, name, *_ in items:
                s = cap.S[iid]
                n = int((s.notna() & tgt.notna()).sum())
                out.append({"reading": key, "dim": dk, "id": iid, "name": name, "days": n,
                            "sp": None if n < 250 else spearman(s, tgt * sign)})
    return out


# ------------------------------------------------------------------ 第四组：历次大跌
def group4(df, c, label="") -> list:
    close = c.spx
    pos = {d: i for i, d in enumerate(df.index)}
    lvl = df["level_rule"].fillna("L0").str[1].astype(int)
    ret_t = M.tier_returns(df, c)
    ret_b = c.spy_ret.dropna()
    rows = []
    for name, a, b in CRISES:
        a, b = pd.Timestamp(a), pd.Timestamp(b)
        w = close[(close.index >= a - pd.Timedelta(days=45)) & (close.index <= b)]
        if len(w) < 10 or w.index[0] < df.index[0] - pd.Timedelta(days=5):
            rows.append({"name": name, "note": "回测区间之外"})
            continue
        peak = w.idxmax()
        w2 = close[(close.index >= peak) & (close.index <= b + pd.Timedelta(days=30))]
        trough = w2.idxmin()
        depth = close[trough] / close[peak] - 1
        if peak not in pos or trough not in pos:
            rows.append({"name": name, "note": "日期不在回测区间"})
            continue
        ip, it = pos[peak], pos[trough]
        pre = df.iloc[max(0, ip - H6M):ip + 1]
        post = df.iloc[ip:]
        r = {"name": name, "peak": str(peak.date()), "trough": str(trough.date()), "depth_pct": M._p(depth),
             "cov_at_peak": {k: _f(df[f"cov_{k}"].iat[ip]) for k in ("short_trend", "mid_trend", "top_trigger",
                                                                       "bottom", "systemic")},
             "pre_max_trigger": _f(pre["top_trigger"].where(pre["cov_top_trigger"] >= MIN_COVERAGE).max()),
             "pre_max_top": _f(pre["top_risk"].max()),
             "pre_trigger70": bool((pre["top_trigger"].where(pre["cov_top_trigger"] >= MIN_COVERAGE) >= 70).any()),
             "pre_max_level": _lv(lvl.iloc[max(0, ip - H6M):ip + 1].max()),
             "level_at_peak": df["level_rule"].iat[ip], "state_at_peak": df["market_state"].iat[ip],
             "tier_at_peak": _f(df["tier"].iat[ip])}
        # 只在这次行情里找：前高前 6 个月到谷底后 6 个月；找不到记"未到"，这段没有数记 None
        end = it + H6M + 1
        has_lvl = lambda x: x > 0  # noqa: E731
        r["days_to_L3"] = _first_after(lvl.iloc[max(0, ip - H6M):end], lambda x: x >= 3, ip, pos, has_lvl)
        r["days_to_L4"] = _first_after(lvl.iloc[max(0, ip - H6M):end], lambda x: x >= 4, ip, pos, has_lvl)
        tiers = df["tier"].astype(float)
        r["days_to_tier3"] = _first_after(tiers.iloc[ip:end], lambda x: x >= 3, ip, pos)
        r["days_to_tier4"] = _first_after(tiers.iloc[ip:end], lambda x: x >= 4, ip, pos)
        r["days_to_bear"] = _first_after(df["market_state"].iloc[ip:end], lambda x: x == "熊市", ip, pos,
                                         lambda x: x not in (None, "", "未定"))
        bot = df["bottom"].where(df["cov_bottom"] >= MIN_COVERAGE)
        r["bottom60_vs_trough"] = _first_after(bot.iloc[ip:end], lambda x: x >= 60, it, pos)
        r["max_bottom_near_trough"] = _f(bot.iloc[max(ip, it - 21):it + H3M].max())
        r["tier_le2_after_trough"] = _first_after(tiers.iloc[it:it + 2 * H12M + 1], lambda x: x <= 2, it, pos)
        lo, hi = peak, df.index[min(len(df.index) - 1, it + H3M)]
        r["dd_tier_pct"] = M._p(_mdd(ret_t, lo, hi))
        r["dd_bh_pct"] = M._p(_mdd(ret_b, lo, hi))
        end12 = df.index[min(len(df.index) - 1, it + H12M)]
        r["ret_tier_pct"] = M._p(_cum(ret_t, peak, end12))
        r["ret_bh_pct"] = M._p(_cum(ret_b, peak, end12))
        rows.append(r)
    return rows


def _f(x):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), 1)


def _lv(n):
    return None if n is None or not np.isfinite(n) or n == 0 else f"L{int(n)}"


NOT_REACHED = "未到"


def _first_after(s: pd.Series, cond, ref_i, pos, valid=None):
    """第一次满足条件的日子相对 ref_i 的交易日数；窗口里有数但没满足记"未到"，完全没数记 None。"""
    seen = False
    for d, v in s.items():
        if v is None or (isinstance(v, float) and np.isnan(v)) or (valid is not None and not valid(v)):
            continue
        seen = True
        try:
            ok = cond(v)
        except TypeError:
            ok = False
        if ok:
            return pos[d] - ref_i
    return NOT_REACHED if seen else None


def _mdd(ret, lo, hi):
    r = ret[(ret.index >= lo) & (ret.index <= hi)]
    if not len(r):
        return None
    eq = (1 + r).cumprod()
    return float((eq / eq.cummax() - 1).min())


def _cum(ret, lo, hi):
    r = ret[(ret.index > lo) & (ret.index <= hi)]
    return float((1 + r).prod() - 1) if len(r) else None


# ------------------------------------------------------------------ 第五组：稳健性
def _scale(x, f):
    return round(x * f, 1)


def robustness_schemes() -> list:
    S, B = STATE_RULES["bull"], STATE_RULES["bear"]
    out = []
    for f in (0.8, 0.9, 1.1, 1.2):
        tag = f"{'+' if f > 1 else '−'}{abs(round((f - 1) * 100))}%"
        out += [("顶部门槛 70", tag, rc.Scheme(state={"bull_exit": {"top_min": _scale(70, f)}}), {"top_thr": _scale(70, f)}),
                ("底部门槛 60", tag, rc.Scheme(state={"bear_exit": {"bottom_min": _scale(60, f)}}),
                 {"bottom_thr": _scale(60, f)}),
                ("等级分界 20/40/60/80", tag, rc.Scheme(level_scale=f), {}),
                ("牛熊宽度线 55% / 40%", tag, rc.Scheme(state={"bull": {"above200_min": _scale(S["above200_min"], f)},
                                                          "bear": {"above200_max": _scale(B["above200_max"], f)}}), {}),
                ("中期趋势线 60 / 35", tag, rc.Scheme(state={"bull": {"mid_min": _scale(S["mid_min"], f)},
                                                         "bear": {"mid_max": _scale(B["mid_max"], f)}}), {}),
                ("状态确认 20 天", tag, rc.Scheme(state={"bull": {"days": int(round(20 * f))},
                                                     "bear": {"days": int(round(20 * f))}}), {}),
                ("降级等待 10 天", tag, rc.Scheme(downgrade_days=int(round(10 * f))), {})]
    return out


def brief(sc) -> dict:
    t, b, s, st, tr = sc["trigger"], sc["bottom"], sc["systemic"], sc["state"], sc["tier"]
    return {"trigger_lift6": t.get("lift_6m"), "trigger_naive_lift6": t.get("naive200_lift_6m"),
            "trigger_warned_pct": t.get("warned_share_pct"), "trigger_clusters": t.get("clusters"),
            "bottom_win6": b.get("win6_pct"), "bottom_ctrl_win6": b.get("ctrl_win6_pct"),
            "bottom_newlow": b.get("newlow_pct"), "bottom_ctrl_newlow": b.get("ctrl_newlow_pct"),
            "bottom_clusters": b.get("clusters"),
            "sys_p_hi": s.get("p_hi"), "sys_p_lo": s.get("p_lo"), "sys_sp": s.get("sp_level_dd"),
            "bear_days": st.get("bear_days"), "bear_max_run": st.get("bear_max_run"),
            "bear_near_high_pct": st.get("bear_near_high_pct"), "changes_per_year": st.get("changes_per_year"),
            "tier_sharpe": tr.get("sharpe"), "bh_sharpe": tr.get("bh_sharpe"), "tier_mdd": tr.get("max_dd_pct"),
            "tier_cagr": tr.get("cagr_pct"), "tier_exposure": tr.get("avg_exposure_pct")}


def directions(b: dict) -> dict:
    return {"trigger": _gt(b["trigger_lift6"], 1.0),
            "bottom": None if b["bottom_win6"] is None else bool(b["bottom_win6"] > (b["bottom_ctrl_win6"] or 0)
                                                                 and (b["bottom_newlow"] or 0) < (b["bottom_ctrl_newlow"] or 100)),
            "systemic": _gt(b["sys_p_hi"], b["sys_p_lo"]),
            "tier": _gt(b["tier_sharpe"], b["bh_sharpe"])}


def group5(cap, c, base_df) -> dict:
    base = brief(scorecard(base_df, c))
    rows = []
    for fam, tag, sch, kw in robustness_schemes():
        df = rc.apply(cap, sch)
        b = brief(scorecard(df, c, **kw))
        rows.append({"family": fam, "shift": tag, "brief": b, "dirs": directions(b)})
    eq = brief(scorecard(rc.apply(cap, rc.Scheme(equal_weights=True)), c))
    delays = {d: M.tier(base_df, c, "1993-02-01", None, delay=d) for d in (1, 5)}
    base_dirs = directions(base)
    fams = {}
    for r in rows:
        f = fams.setdefault(r["family"], {"same": True})
        for k, v in r["dirs"].items():
            if base_dirs[k] is not None and v is not None and v != base_dirs[k]:
                f["same"] = False
                f.setdefault("flipped", set()).add(k)
    for f in fams.values():
        if "flipped" in f:
            f["flipped"] = sorted(f["flipped"])
    return {"base": base, "base_dirs": base_dirs, "rows": rows, "families": fams, "equal_weights": eq,
            "equal_dirs": directions(eq), "delays": {str(k): _tier_brief(v) | {"bh_sharpe": v.get("bh_sharpe")}
                                                     for k, v in delays.items()}}


# ------------------------------------------------------------------ 第六组：规则比较
def alternatives(candidates: dict | None = None) -> list:
    alts = [("熊市出口", "B 加备用出口：标普收于上升的 200 日线之上连续 20 天", rc.Scheme(bear_exit="B")),
            ("熊市出口", "C 加备用出口：中期趋势连续 20 天不低于 50", rc.Scheme(bear_exit="C")),
            ("熊市出口", "D 熊市最长 120 个交易日", rc.Scheme(bear_exit="D"))]
    for bull in (50, 55, 60):
        for bear in (35, 40, 45):
            if (bull, bear) == (55, 40):
                continue
            alts.append(("牛熊宽度线", f"牛市线 {bull}% / 熊市线 {bear}%",
                         rc.Scheme(state={"bull": {"above200_min": bull}, "bear": {"above200_max": bear}})))
    alts += [("系统性风险参与定档", "B 等级只在 L4、L5 时参与定档", rc.Scheme(tier_mode="B")),
             ("系统性风险参与定档", "C 等级不参与定档", rc.Scheme(tier_mode="C")),
             ("趋势只看价格", "短期趋势只保留价格维度", rc.Scheme(price_only=("short_trend",))),
             ("趋势只看价格", "中期趋势只保留价格维度", rc.Scheme(price_only=("mid_trend",)))]
    for name, items in (candidates or {}).items():
        alts.append(("候选数据", name, rc.Scheme(add_items=items)))
    return alts


QUESTION = {"熊市出口": ("other", "tier_sharpe"), "牛熊宽度线": ("other", "tier_sharpe"),
            "系统性风险参与定档": ("other", "tier_sharpe"), "候选数据": ("other", None)}


def _primary(q, label, sc):
    if q == "趋势只看价格":
        sec = "short" if "短期" in label else "mid"
        return sc[sec].get("sp_ret")
    if q == "候选数据":
        return sc["systemic"].get("sp_level_dd") if "日元" in label else sc["fragility"].get("lift_6m")
    return sc["tier"].get("sharpe")


def _split(q, label):
    if q == "趋势只看价格":
        return SPLITS["short_trend"] if "短期" in label else SPLITS["other"]
    return SPLITS["other"]


def group6(cap, c, base_df, candidates=None, n_boot=500, seed=7) -> dict:
    alts = alternatives(candidates)
    rows = []
    rng = np.random.default_rng(seed)
    base_cache = {}
    for q, label, sch in alts:
        t0 = time.time()
        df = rc.apply(cap, sch)
        (s0, s1), (v0, v1) = _split(q, label)
        res = {"question": q, "label": label}
        for tag, a, b in (("select", s0, s1), ("validate", v0, v1), ("all", None, None)):
            if (a, b) not in base_cache:
                base_cache[(a, b)] = scorecard(base_df, c, a, b)
            sb, sv = base_cache[(a, b)], scorecard(df, c, a, b)
            res[tag] = {"base": _primary(q, label, sb), "variant": _primary(q, label, sv),
                        "base_brief": brief(sb), "variant_brief": brief(sv)}
        res["better_both"] = all(res[t]["variant"] is not None and res[t]["base"] is not None
                                 and res[t]["variant"] > res[t]["base"] for t in ("select", "validate"))
        if q in ("熊市出口", "牛熊宽度线", "系统性风险参与定档"):
            res["boot_validate"] = sharpe_diff_boot(df, base_df, c, v0, v1, n_boot, rng)
            res["loo"] = leave_one_out(df, base_df, c, s0, s1)
            res["crisis_2000"] = _window_tier(df, c, "2000-03-01", "2002-12-31")
        if q == "趋势只看价格":
            key, h = ("short_trend", H1M) if "短期" in label else ("mid_trend", H3M)
            res["boot_validate"] = corr_diff_boot(df, base_df, c, key, h, v0, v1, n_boot, rng)
        if q == "候选数据" and "日元" in label:
            res["aug2024"] = _max_level(df, "2024-07-15", "2024-09-15")
            res["aug2024_base"] = _max_level(base_df, "2024-07-15", "2024-09-15")
        res["seconds"] = round(time.time() - t0, 1)
        rows.append(res)
    return {"rows": rows, "n_compared": len(alts)}


def _max_level(df, a, b):
    s = df["level_rule"][(df.index >= pd.Timestamp(a)) & (df.index <= pd.Timestamp(b))].dropna()
    return None if s.empty else f"L{int(s.str[1].astype(int).max())}"


def _window_tier(df, c, a, b):
    ret = M.tier_returns(df, c)
    return {"max_dd_pct": M._p(_mdd(ret, pd.Timestamp(a), pd.Timestamp(b))),
            "ret_pct": M._p(_cum(ret, pd.Timestamp(a), pd.Timestamp(b)))}


def _year_blocks(idx):
    years = pd.Series(idx.year, index=idx)
    return {y: np.where(years.values == y)[0] for y in sorted(set(years.values))}


def corr_diff_boot(df, base_df, c, key, h, a, b, n, rng) -> dict:
    """验证段里，方案减现行规则的“分数和之后涨跌的秩相关”之差，按年整块重抽样 n 次。"""
    sv = df[key].where(df[f"cov_{key}"] >= MIN_COVERAGE)
    sb = base_df[key].where(base_df[f"cov_{key}"] >= MIN_COVERAGE)
    f = c.r[h]
    x = pd.concat([M._cut(sv, a, b), M._cut(sb, a, b), M._cut(f, a, b)], axis=1).dropna()
    if len(x) < 252:
        return {}
    blocks = _year_blocks(x.index)
    keys = list(blocks)
    xv, xb, xf = x.iloc[:, 0].to_numpy(), x.iloc[:, 1].to_numpy(), x.iloc[:, 2].to_numpy()

    def rc_(u, w):
        ru, rw = pd.Series(u).rank().to_numpy(), pd.Series(w).rank().to_numpy()
        if ru.std() == 0 or rw.std() == 0:
            return 0.0
        return float(np.corrcoef(ru, rw)[0, 1])

    real = rc_(xv, xf) - rc_(xb, xf)
    diffs = []
    for _ in range(n):
        pick = rng.choice(keys, size=len(keys), replace=True)
        ii = np.concatenate([blocks[k] for k in pick])
        diffs.append(rc_(xv[ii], xf[ii]) - rc_(xb[ii], xf[ii]))
    diffs = np.array(diffs)
    return {"diff": round(float(real), 3), "p5": round(float(np.percentile(diffs, 5)), 3),
            "p95": round(float(np.percentile(diffs, 95)), 3), "share_pos": round(float((diffs > 0).mean()), 3)}


def sharpe_diff_boot(df, base_df, c, a, b, n, rng) -> dict:
    """验证段里，方案减现行规则的夏普比率差，按年整块重抽样 n 次。"""
    rv = M.tier_returns(df, c)
    rb = M.tier_returns(base_df, c)
    j = rv.index.intersection(rb.index)
    ex_v = (rv[j] - c.rf.reindex(j).fillna(0))
    ex_b = (rb[j] - c.rf.reindex(j).fillna(0))
    ex_v, ex_b = M._cut(ex_v, a, b), M._cut(ex_b, a, b)
    if len(ex_v) < 252:
        return {}
    blocks = _year_blocks(ex_v.index)
    keys = list(blocks)
    xv, xb = ex_v.values, ex_b.values

    def sh(x):
        s = x.std()
        return x.mean() / s * np.sqrt(252) if s > 0 else 0.0

    real = sh(xv) - sh(xb)
    diffs = []
    for _ in range(n):
        pick = rng.choice(keys, size=len(keys), replace=True)
        ii = np.concatenate([blocks[k] for k in pick])
        diffs.append(sh(xv[ii]) - sh(xb[ii]))
    diffs = np.array(diffs)
    return {"diff": round(float(real), 3), "p5": round(float(np.percentile(diffs, 5)), 3),
            "p95": round(float(np.percentile(diffs, 95)), 3), "share_pos": round(float((diffs > 0).mean()), 3)}


def leave_one_out(df, base_df, c, a, b) -> dict:
    """选的那段里，轮流拿掉一次大跌（前高到谷底后 3 个月），看方案是否仍比现行规则好。"""
    rv, rb = M.tier_returns(df, c), M.tier_returns(base_df, c)
    out, wins, n = [], 0, 0
    for name, ca, cb in CRISES:
        mask = (rv.index >= pd.Timestamp(ca)) & (rv.index <= pd.Timestamp(cb) + pd.Timedelta(days=92))
        if not mask.any():
            continue
        if b and pd.Timestamp(ca) > pd.Timestamp(b) or a and pd.Timestamp(cb) < pd.Timestamp(a):
            continue
        pv = M.perf(rv[~mask], c.rf, a, b).get("sharpe")
        pb = M.perf(rb[~mask], c.rf, a, b).get("sharpe")
        if pv is None or pb is None:
            continue
        n += 1
        wins += int(pv > pb)
        out.append({"excluded": name, "variant": pv, "base": pb})
    return {"n": n, "variant_better": wins, "rows": out}


# ------------------------------------------------------------------ 第七组：能信几分
def group7(df, c, n_boot=1000, n_rand=1000, seed=11) -> dict:
    rng = np.random.default_rng(seed)
    out = {"bootstrap": {}, "random": {}}
    # 信号的命中情况，按年整块重抽样
    trig_ok = (df["cov_top_trigger"] >= MIN_COVERAGE) & c.dd126.notna()
    bot_ok = (df["cov_bottom"] >= MIN_COVERAGE) & c.r[H6M].notna()
    top_ok = df["top_risk"].notna() & c.dd126.notna()
    specs = {
        "触发信号 ≥ 70：之后半年跌 10% 的概率 ÷ 平时": (trig_ok, df["top_trigger"] >= 70, c.dd126 <= DD_EVENT, "lift"),
        "顶部风险总分 ≥ 70（覆盖率不足）：同上": (top_ok, df["top_risk"] >= 70, c.dd126 <= DD_EVENT, "lift"),
        "底部形成 ≥ 60：之后半年上涨的比例": (bot_ok, df["bottom"] >= 60, c.r[H6M] > 0, "rate"),
        "底部形成 ≥ 60：之后 3 个月再创新低的比例": (bot_ok, df["bottom"] >= 60, c.nl63 > 0.5, "rate"),
        # 底部信号只会出现在回撤里，所以再做一组只在回撤 10% 以上的日子里随机放的对照（和第二组的对照组口径一致）
        "底部形成 ≥ 60：之后半年上涨的比例（只和回撤 10% 以上的日子比）":
            (bot_ok & (c.dd_now >= 0.10), df["bottom"] >= 60, c.r[H6M] > 0, "rate"),
        "底部形成 ≥ 60：之后 3 个月再创新低的比例（只和回撤 10% 以上的日子比）":
            (bot_ok & (c.dd_now >= 0.10), df["bottom"] >= 60, c.nl63 > 0.5, "rate"),
    }
    for name, (ok, sig, hit, kind) in specs.items():
        ok = ok.fillna(False)
        if ok.sum() < 250:
            continue
        idx = df.index[ok.values]
        s = sig.reindex(idx).fillna(False).values.astype(bool)
        h = hit.reindex(idx).fillna(False).values.astype(bool)
        if s.sum() == 0:
            continue
        real = _stat(s, h, kind)
        blocks = _year_blocks(idx)
        keys = list(blocks)
        vals = []
        for _ in range(n_boot):
            pick = rng.choice(keys, size=len(keys), replace=True)
            ii = np.concatenate([blocks[k] for k in pick])
            v = _stat(s[ii], h[ii], kind)
            if v is not None:
                vals.append(v)
        out["bootstrap"][name] = {"value": _r3(real), "p5": _r3(np.percentile(vals, 5)) if vals else None,
                                  "p95": _r3(np.percentile(vals, 95)) if vals else None,
                                  "low_confidence": bool(vals and (np.percentile(vals, 95) - np.percentile(vals, 5))
                                                         > (1.0 if kind == "lift" else 0.3))}
        # 随机对照：同样多、同样长的信号段随机放到有数的日子里
        sig_full = pd.Series(s, index=idx)
        cl = clusters(sig_full)
        posi = {d: i for i, d in enumerate(idx)}
        lens = [posi[b] - posi[a] + 1 for a, b in cl]
        hcum = np.concatenate([[0], np.cumsum(h)])
        n = len(idx)
        rnd = []
        for _ in range(n_rand):
            tot_hit = tot = 0
            for L in lens:
                st = rng.integers(0, max(1, n - L))
                tot_hit += hcum[st + L] - hcum[st]
                tot += L
            rate = tot_hit / tot if tot else np.nan
            rnd.append(rate / h.mean() if kind == "lift" and h.mean() > 0 else rate)
        rnd = np.array(rnd)
        better = (rnd >= real).mean() if kind != "rate" or "新低" not in name else (rnd <= real).mean()
        out["random"][name] = {"value": _r3(real), "clusters": len(cl), "random_median": _r3(np.median(rnd)),
                               "random_p95": _r3(np.percentile(rnd, 95 if "新低" not in name else 5)),
                               "share_random_as_good": round(float(better), 3)}
    return out


def _stat(s, h, kind):
    if s.sum() == 0:
        return None
    rate = h[s].mean()
    if kind == "lift":
        base = h.mean()
        return rate / base if base > 0 else None
    return rate


def _r3(x):
    return None if x is None or not np.isfinite(x) else round(float(x), 3)

"""第九组（设计说明书第 12.1 节，2026-12-07 用户提出，第 5 次运行之前写定）：确认后降仓、底部确认后加仓。

三个减仓信号（R2 宏观与信用确认、R5 任一确认、系统性风险 L4 以上）× 三个降仓比例（20%、40%、60%）
× 两种加回（A 回到 100%；B 底部形成 ≥ 60 后融资到 110%，趋势走坏才减回）= 18 个方案。
过关标准四条：选、验两段夏普和收益 ÷ 最大回撤都高于买入持有；整段年化少不超过 1 个百分点；
验段按年重抽样夏普更高的比例不低于 1 − 5%/18；轮流拿掉每一次大跌后仍更好。只输出汇总统计。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from monitor.rules import MIN_COVERAGE

from . import group8 as G8
from . import metrics as M
from .groups import CRISES, sharpe_diff_boot

SIGNALS = ("R2", "R5", "L4")
SIGNAL_NAMES = {"R2": "R2 宏观与信用确认", "R5": "R5 任一确认（跌过 10%）", "L4": "系统性风险 L4 以上"}
SIGNAL_K = {"R2": 0.05, "R5": 0.10}
CAPS = (0.2, 0.4, 0.6)
MODES = ("A", "B")
MODE_NAMES = {"A": "解除后回到 100%", "B": "底部确认后融资 110%，趋势走坏（连续 10 天收在 50 日线之下）才减回"}
BOOST = 1.1
TREND_BREAK_DAYS = 10       # 融资加仓：标普连续 10 个交易日收在 50 日线之下才减回 100%
N9 = len(SIGNALS) * len(CAPS) * len(MODES)
NEED = 1 - 0.05 / N9
PERIODS = {"R2": {"select": ("1993-02-01", "2007-12-31"), "validate": ("2008-01-01", None), "all": ("1993-02-01", None)},
           "R5": {"select": ("1993-02-01", "2007-12-31"), "validate": ("2008-01-01", None), "all": ("1993-02-01", None)},
           "L4": {"select": ("2008-01-01", "2016-12-31"), "validate": ("2017-01-01", None), "all": ("2008-01-01", None)}}
MAX_CAGR_GAP = 1.0           # 整段年化最多比买入持有少 1 个百分点


def exposure_path(entry: np.ndarray, exit_extra: np.ndarray, px: np.ndarray, sma50: np.ndarray, b60: np.ndarray,
                  cap: float, mode: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """逐日仓位。返回 (仓位, 是否在降仓, 是否在融资加仓)。

    降仓开始：entry 当天成立（且底部形成没到 60）。
    降仓解除：底部形成 ≥ 60，或连续 10 个交易日收在 50 日线之上，或 exit_extra（回调结束 / 等级回到 L3 以下）。
    B：底部形成 ≥ 60 的日子（且不在降仓）起用融资加到 110%，一直持有到标普连续 10 个交易日收在 50 日线之下
       （从加仓那天之后算）才回到 100%；期间再降仓就按降仓。因趋势走坏减回后，要等底部形成先回落到 60 以下、
       再重新达到 60，才会再加仓。（2026-12-07 用户更正：不是固定持有 6 个月。）
    """
    n = len(px)
    e = np.ones(n)
    on_a = np.zeros(n, bool)
    on_b = np.zeros(n, bool)
    on, streak = False, 0
    boosting, below, blocked = False, 0, False
    for i in range(n):
        has50 = np.isfinite(sma50[i])
        above = has50 and px[i] > sma50[i]
        under = has50 and px[i] < sma50[i]
        streak = streak + 1 if above else 0
        if on and (b60[i] or streak >= 10 or exit_extra[i]):
            on = False
        if not on and entry[i] and not b60[i]:
            on = True
        if on:
            boosting = False
            e[i] = cap
            on_a[i] = True
            continue
        if mode != "B":
            continue
        if not b60[i]:
            blocked = False
        if boosting:
            below = below + 1 if under else 0
            if below >= TREND_BREAK_DAYS:
                boosting, blocked = False, True
        elif b60[i] and not blocked:
            boosting, below = True, 0
        if boosting:
            e[i] = BOOST
            on_b[i] = True
    return e, on_a, on_b


def signal_inputs(df: pd.DataFrame, cap, c: M.Ctx) -> dict:
    """三个信号每天的"开始"和"另外的解除"条件，以及共用的价格、50 日线、底部形成 ≥ 60。"""
    idx = df.index
    spx = c.spx
    pxv = spx.reindex(idx)
    sma50 = spx.dropna().rolling(50, min_periods=50).mean().reindex(idx)
    b60 = (df["bottom"].where(df["cov_bottom"] >= MIN_COVERAGE) >= 60).fillna(False).to_numpy(bool)
    rules = G8.rule_series(df, cap, spx)
    eps = [e for e in G8.find_episodes(spx) if e["start"] >= idx[0]]
    epf = G8.episode_frame(eps, idx, spx)
    in_ep, dep = epf["in_ep"].to_numpy(bool), epf["depth"].to_numpy(float)
    p, s = pxv.to_numpy(float), sma50.to_numpy(float)
    below50 = np.isfinite(s) & (p < s)
    out = {"px": p, "sma50": s, "b60": b60, "eps": eps}
    for sig in ("R2", "R5"):
        r = rules[sig].to_numpy(float)
        k = SIGNAL_K[sig]
        out[sig] = (in_ep & (dep >= k - 1e-12) & (r == 1) & below50, ~in_ep)
    lv = df["level_rule"].dropna().str[1].astype(int).reindex(idx).to_numpy(float)
    l4 = np.where(np.isfinite(lv), lv >= 4, False)
    out["L4"] = (l4 & below50, ~l4)          # 和 R2、R5 一样要求在 50 日线之下，否则解除后第二天又会立刻降仓
    out["level_first"] = str(df["level_rule"].dropna().index[0].date()) if df["level_rule"].notna().any() else None
    return out


def _cut_mask(idx, a, b):
    m = np.ones(len(idx), bool)
    if a:
        m &= idx >= pd.Timestamp(a)
    if b:
        m &= idx <= pd.Timestamp(b)
    return m


def _beats(p: dict, q: dict) -> bool:
    if None in (p.get("sharpe"), q.get("sharpe"), p.get("calmar"), q.get("calmar")):
        return False
    return p["sharpe"] > q["sharpe"] and p["calmar"] > q["calmar"]


def leave_one_out(ret: pd.Series, bh: pd.Series, c: M.Ctx, a, b) -> dict:
    rows = []
    for name, ca, cb in CRISES:
        lo, hi = pd.Timestamp(ca), pd.Timestamp(cb) + pd.Timedelta(days=92)
        if (b and lo > pd.Timestamp(b)) or (a and hi < pd.Timestamp(a)):
            continue
        keep = ~((ret.index >= lo) & (ret.index <= hi))
        keep_b = ~((bh.index >= lo) & (bh.index <= hi))
        pv = M.perf(ret[keep], c.rf, a, b)
        pb = M.perf(bh[keep_b], c.rf, a, b)
        rows.append({"excluded": name, "sharpe": pv.get("sharpe"), "sharpe_bh": pb.get("sharpe"),
                     "calmar": pv.get("calmar"), "calmar_bh": pb.get("calmar"), "still_better": _beats(pv, pb)})
    return {"n": len(rows), "still_better": sum(1 for r in rows if r["still_better"]), "rows": rows}


def crisis_rows(ret: pd.Series, bh: pd.Series, a) -> list:
    out = []
    for name, ca, cb in CRISES:
        lo, hi = pd.Timestamp(ca), pd.Timestamp(cb) + pd.Timedelta(days=92)
        if a and hi < pd.Timestamp(a):
            continue
        x = ret[(ret.index >= lo) & (ret.index <= hi)]
        y = bh[(bh.index >= lo) & (bh.index <= hi)]
        if len(x) < 5:
            continue
        mdd = lambda r: float(((1 + r).cumprod() / (1 + r).cumprod().cummax() - 1).min())  # noqa: E731
        out.append({"name": name, "dd": G8._p(mdd(x)), "dd_bh": G8._p(mdd(y)),
                    "ret": G8._p(float((1 + x).prod() - 1)), "ret_bh": G8._p(float((1 + y).prod() - 1))})
    return out


def evaluate(e: np.ndarray, on_a: np.ndarray, on_b: np.ndarray, sig: str, df: pd.DataFrame, c: M.Ctx,
             boot: int, rng, tier_e: pd.Series | None = None) -> dict:
    idx = df.index
    es = pd.Series(e, index=idx)
    ret = M.tier_returns(G8._exp_frame(es), c)
    ones = pd.Series(1.0, index=idx)
    bh = M.tier_returns(G8._exp_frame(ones), c)
    per = PERIODS[sig]
    out = {"periods": {k: [v[0], v[1]] for k, v in per.items()}}
    for tag, (a, b) in per.items():
        out[tag] = M.perf(ret, c.rf, a, b, exposure=es)
        out[tag + "_bh"] = M.perf(bh, c.rf, a, b)
        m = _cut_mask(idx, a, b)
        out[tag]["cut_days_pct"] = G8._p(on_a[m].mean()) if m.any() else None
        out[tag]["boost_days_pct"] = G8._p(on_b[m].mean()) if m.any() else None
    c1 = _beats(out["select"], out["select_bh"]) and _beats(out["validate"], out["validate_bh"])
    ga, gb = out["all"].get("cagr_pct"), out["all_bh"].get("cagr_pct")
    c2 = ga is not None and gb is not None and ga >= gb - MAX_CAGR_GAP
    bt = sharpe_diff_boot(G8._exp_frame(es), G8._exp_frame(ones), c, *per["validate"], boot, rng) if boot else {}
    c3 = bt.get("share_pos") is not None and bt["share_pos"] >= NEED
    loo = leave_one_out(ret, bh, c, *per["all"])
    c4 = loo["n"] > 0 and loo["still_better"] == loo["n"]
    out.update({"boot_validate": bt, "loo": loo, "crises": crisis_rows(ret, bh, per["all"][0]),
                "checks": {"two_periods": bool(c1), "cagr_gap": bool(c2), "bootstrap": bool(c3), "leave_one_out": bool(c4)},
                "adopt": bool(c1 and c2 and c3 and c4)})
    if tier_e is not None:
        ov = np.minimum(tier_e.to_numpy(float), e)
        ovs = pd.Series(ov, index=idx)
        rov = M.tier_returns(G8._exp_frame(ovs), c)
        rt = M.tier_returns(G8._exp_frame(tier_e), c)
        a, b = per["all"]
        out["overlay"] = {"all": M.perf(rov, c.rf, a, b, exposure=ovs), "tier": M.perf(rt, c.rf, a, b, exposure=tier_e)}
    return out


def run(cap, df: pd.DataFrame, c: M.Ctx, boot: int = 1000, seed: int = 99) -> dict:
    rng = np.random.default_rng(seed)
    inp = signal_inputs(df, cap, c)
    tier_e = (pd.to_numeric(df["exposure"], errors="coerce") / 100).fillna(1.0)
    res = {"definition": {"signals": SIGNAL_NAMES, "caps": [int(x * 100) for x in CAPS], "modes": MODE_NAMES,
                          "n": N9, "need": round(NEED, 4), "max_cagr_gap": MAX_CAGR_GAP,
                          "periods": {s: {k: list(v) for k, v in p.items()} for s, p in PERIODS.items()}},
           "level_first": inp["level_first"], "rows": []}
    for sig in SIGNALS:
        entry, extra = inp[sig]
        for cp in CAPS:
            for mode in MODES:
                e, on_a, on_b = exposure_path(entry, extra, inp["px"], inp["sma50"], inp["b60"], cp, mode)
                r = evaluate(e, on_a, on_b, sig, df, c, boot, rng, tier_e)
                r.update({"signal": sig, "cap": int(cp * 100), "mode": mode})
                res["rows"].append(r)
    res["adopted"] = [f"{r['signal']}·{r['cap']}%·{r['mode']}" for r in res["rows"] if r["adopt"]]
    return res

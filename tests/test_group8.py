"""第八组（两种判断）：回调识别、报警开关、整组在假数据上跑通且报告只有汇总统计。"""
import numpy as np
import pandas as pd
import pytest

from backtest import group8 as G8
from backtest import metrics as M
from backtest import recombine as rc
from backtest import report8


def _path(segments, start="2000-01-03"):
    """按 (天数, 终点价格) 线性连起来的价格路径。"""
    px = [100.0]
    for n, target in segments:
        px += list(np.linspace(px[-1], target, n + 1)[1:])
    return pd.Series(px, index=pd.bdate_range(start, periods=len(px)))


def test_find_episodes_depth_and_end():
    # 300 天涨到 130；跌 7% 后回到新高；再跌 22% 后回到新高
    s = _path([(300, 130), (10, 120.9), (20, 131), (40, 102.18), (200, 140)])
    eps = G8.find_episodes(s)
    assert len(eps) == 2
    a, b = eps
    assert abs(a["depth"] - 0.07) < 1e-3 and a["ended"] and a["deep"][G8.DEEP] is False
    assert 0.05 in a["cross"] and 0.08 not in a["cross"]
    assert abs(b["depth"] - 0.22) < 1e-3 and b["deep"][G8.DEEP] is True and b["deep"][G8.DEEP2] is True
    assert set(b["cross"]) == {0.05, 0.08, 0.10}
    assert b["cross"][0.05] < b["cross"][0.08] < b["cross"][0.10] < b["deep_date"]
    assert b["peak"] < b["start"] < b["low"] < b["end"]


def test_unfinished_episode_outcome_unknown_unless_already_deep():
    s = _path([(300, 130), (20, 120)])          # 跌了约 7.7%，数据结束时还没结束
    e = G8.find_episodes(s)[-1]
    assert not e["ended"] and e["deep"][G8.DEEP] is None
    s2 = _path([(300, 130), (30, 105)])         # 已经跌了 19%，跌深已成定局
    e2 = G8.find_episodes(s2)[-1]
    assert not e2["ended"] and e2["deep"][G8.DEEP] is True and e2["deep"][G8.DEEP2] is None
    br = G8.base_rates([e, e2])
    assert br["checkpoints"]["5%"]["15%"]["n"] == 1     # 未定的不计入


def test_alert_on_and_off():
    s = _path([(300, 130), (40, 104), (60, 125), (100, 140)])
    eps = G8.find_episodes(s)
    idx = s.index
    epf = G8.episode_frame(eps, idx, s)
    sma50 = s.rolling(50, min_periods=50).mean()
    rule = pd.Series(1.0, index=idx)
    no_bottom = pd.Series(False, index=idx)
    on = G8.alert_on(rule, 0.08, epf, s, sma50, no_bottom)
    first = on[on].index[0]
    assert epf.loc[first, "depth"] >= 0.08 - 1e-9 and s[first] < sma50[first]
    assert not on.iloc[-1]                              # 回调结束后解除
    # 底部形成到 60 当天解除，之后不再报警
    b60 = pd.Series(False, index=idx)
    b60[first + pd.Timedelta(days=7):] = True
    on2 = G8.alert_on(rule, 0.08, epf, s, sma50, b60)
    assert on2.sum() < on.sum() and not on2[first + pd.Timedelta(days=7):].any()
    # 规则不成立就不报警
    assert not G8.alert_on(pd.Series(0.0, index=idx), 0.08, epf, s, sma50, no_bottom).any()


def test_judge_perm_and_adoption_logic():
    rng = np.random.default_rng(0)
    fl = np.array([True] * 6 + [False] * 30)
    dp = np.array([True] * 6 + [False] * 30)
    assert G8.perm_share(fl, dp, 2000, rng) < 0.001                       # 完美分开：随机几乎做不到
    st = G8._judge_stats(fl, dp)
    assert st["p_flag_pct"] == 100.0 and st["p_noflag_pct"] == 0.0 and st["hit_pct"] == 100.0 and st["false"] == 0
    assert G8.perm_share(np.ones(5, bool), np.ones(5, bool), 10, rng) is None   # 全部成立，无从比较


@pytest.fixture(scope="module")
def world():
    from backtest import capture as bcap
    from backtest import engine
    from tests.test_norgate import fake_world
    d, ng = fake_world(500)
    acc = __import__("backtest.norgate", fromlist=["x"]).BreadthAccumulator(ng.days)
    for t in ng.stocks:
        acc.add(ng.stocks[t], ng.members[t])
    raw = {"fred": dict(d.fred), "cboe": d.cboe, "prices": d.prices, "aaii": None, "pcr": None, "cape": None,
           "margin": None, "etf": {}, "breadth": acc.frame()}
    cap = bcap.capture(engine.build_data(raw, "norgate"), start="2024-11-01", progress=0)
    base = rc.apply(cap)
    spx = d.prices["^GSPC"]["Close"]
    ctx = M.make_ctx(base.index, spx, d.prices["SPY"]["Close"] if "SPY" in d.prices else None, d.fred.get("DTB3"))
    return cap, base, ctx


def test_group8_runs_on_fake_world(world):
    cap, base, ctx = world
    res = G8.run(cap, base, ctx, boot=50, n_perm=200)
    assert res["base_1950"]["data_from"] == str(ctx.spx.dropna().index[0].date())     # 没有长历史时照实写起点
    longer = pd.concat([pd.Series(ctx.spx.dropna().iloc[0], index=pd.bdate_range("2015-01-01", "2015-12-31")), ctx.spx])
    res2 = G8.run(cap, base, ctx, boot=0, n_perm=50, spx_long=longer)
    assert res2["base_1950"]["data_from"] == "2015-01-01"
    for k in ("base_1990", "base_1950", "judge", "judge20", "path", "sim", "warning", "top_sim", "diagnostics", "episodes"):
        assert k in res, k
    assert len(res["sim"]) == len(G8.RULES) * len(G8.CHECKPOINTS) * len(G8.CAPS)
    assert set(res["rule_days"]) == set(G8.RULES)
    text = "\n".join(report8.render(res))
    for h in ("8.1 要点", "8.2", "8.3", "8.4", "8.5", "8.6"):
        assert h in text, h
    # 逐次列出里只有日期、跌幅和是否成立
    for e in res["episodes"]:
        assert set(e) <= {"peak", "start5", "low", "depth_pct", "days_to_5", "ended", "deep", "flags5", "r5_alert_depth_pct"}
        assert all(v in (True, False, None) for v in e["flags5"].values())


def test_rules_use_only_known_data(world):
    """规则逐日的值只依赖当天及以前：把最后 30 天的数据删掉，前面每天的值不变。"""
    cap, base, ctx = world
    full = G8.rule_series(base, cap, ctx.spx)
    cut = base.index[-31]
    spx_cut = ctx.spx[ctx.spx.index <= cut]
    part = G8.rule_series(base[base.index <= cut], _cut_cap(cap, cut), spx_cut)
    for r in G8.RULES:
        a, b = full[r][full[r].index <= cut], part[r]
        assert ((a == b) | (a.isna() & b.isna())).all(), r


def _cut_cap(cap, cut):
    from dataclasses import replace
    keep = cap.S.index <= cut
    n = int(keep.sum())
    return replace(cap, S=cap.S[keep], alt=cap.alt[keep], X=cap.X[keep], triggers=cap.triggers[:n])

"""第 3 次运行：在逐日指标分数上重新组合，默认方案必须和重算引擎逐日一致。"""
import numpy as np
import pandas as pd
import pytest

from backtest import capture as bcap
from backtest import engine
from backtest import recombine as rc
from tests.test_norgate import fake_world


@pytest.fixture(scope="module")
def world():
    d, ng = fake_world(500)
    acc = __import__("backtest.norgate", fromlist=["x"]).BreadthAccumulator(ng.days)
    for t in ng.stocks:
        acc.add(ng.stocks[t], ng.members[t])
    fred = dict(d.fred)
    raw = {"fred": fred, "cboe": d.cboe, "prices": d.prices, "aaii": None, "pcr": None, "cape": None,
           "margin": None, "etf": {}, "breadth": acc.frame()}
    data = engine.build_data(raw, "norgate")
    df, _ = engine.run_engine(data, start="2024-11-01", show_values=False, progress=0)
    cap = bcap.capture(engine.build_data(raw, "norgate"), start="2024-11-01", progress=0)
    return df, cap


def test_default_scheme_matches_engine(world):
    df, cap = world
    out = rc.apply(cap)
    for k in rc.READING_KEYS + ["top_risk"]:
        a, b = df[k].astype(float), out[k].astype(float)
        assert ((a - b).abs().fillna(0) <= 0.05).all() and (a.isna() == b.isna()).all(), k
    for k in ("cov_short_trend", "cov_bottom", "cov_systemic", "top_cov"):
        assert ((df[k].astype(float) - out[k].astype(float)).abs() <= 0.05).all(), k
    for k in ("level_rule", "market_state", "tier"):
        assert list(df[k].fillna("x")) == list(out[k].fillna("x")), k
    assert cap.checks["cond_mismatch"] == 0


def test_schemes_change_things(world):
    _df, cap = world
    base = rc.apply(cap)
    eq = rc.apply(cap, rc.Scheme(equal_weights=True))
    assert (eq["short_trend"] != base["short_trend"]).any()
    drop = rc.apply(cap, rc.Scheme(drop_dims=(("short_trend", "breadth"),)))
    assert drop["cov_short_trend"].max() <= 100 and (drop["short_trend"] != base["short_trend"]).any()
    lv = rc.apply(cap, rc.Scheme(level_scale=0.5))
    assert (lv["level_rule"].dropna().str[1].astype(int) >= base["level_rule"].dropna().str[1].astype(int)).all()
    po = rc.apply(cap, rc.Scheme(price_only=("short_trend",)))
    assert (po["cov_short_trend"] >= base["cov_short_trend"] - 1e-9).all()
    # 临时替换的参数在组合结束后还原
    import monitor.scoring as ms
    import monitor.state as mst
    from monitor.rules import LEVELS, STATE_RULES
    rc.apply(cap, rc.Scheme(level_scale=1.2, state={"bull": {"above200_min": 50}}, bear_exit="B", downgrade_days=5))
    assert ms.LEVELS == LEVELS and mst.R is STATE_RULES and ms.DOWNGRADE_DAYS == 10
    assert mst.exit_signal.__module__ == "monitor.state"

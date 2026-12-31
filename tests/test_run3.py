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


def test_reading_frame_matches_pipeline_rounding_exactly():
    """分数落在 x.x5 边界上时（真实数据里很常见），重新组合必须和管线逐位一致（第 3 次运行自检差了 24 个）。"""
    import numpy as np
    import pandas as pd

    from backtest import recombine as rc
    from monitor import scoring as ms
    from monitor.rules import READINGS

    rng = np.random.default_rng(1)
    vals = [0, 25, 50, 100, 12.5, 37.5, 62.5, 75, 87.5, 33.3, 66.7, 40, 60, 20, 80, 0.15, 2.25, 41.45]
    ids = sorted({it[0] for r in READINGS.values() for _n, _w, items in r["dims"].values() for it in items})
    S = pd.DataFrame({i: rng.choice(vals + [np.nan] * 3, 800) for i in ids},
                     index=pd.bdate_range("2000-01-03", periods=800))
    sch = rc.Scheme("x")
    orig = ms.score_entry
    ms.score_entry = lambda e, a: None if e is None or pd.isna(e) else float(e)
    try:
        for key in READINGS:
            fr = rc.reading_frame(S, key, sch)
            for d in S.index:
                r = ms.compute_reading(key, {i: S.at[d, i] for i in ids})
                a = fr.at[d, "score"]
                assert (r["score"] is None) == pd.isna(a), (key, d)
                assert r["score"] is None or r["score"] == a, (key, d, r["score"], a)
                assert r["coverage"] == fr.at[d, "coverage"], (key, d)
    finally:
        ms.score_entry = orig


def test_previous_bottom_only_from_older_version(monkeypatch, tmp_path):
    """第 9 次运行核对第十三组用：只认上一版留下的逐日计分，这一版自己的缓存不算。"""
    import pickle
    from backtest import data as bdata
    from backtest import run3
    monkeypatch.setattr(bdata, "CACHE", tmp_path)
    assert run3.previous_bottom() is None
    want = pd.DataFrame({"bottom": [1.0, 2.0]})
    monkeypatch.setattr(run3.rc, "apply", lambda cap: want)
    (tmp_path / "capture_norgate.pkl").write_bytes(pickle.dumps({"key": {"v": "run8-1"}, "cap": 1}))
    assert run3.previous_bottom().tolist() == [1.0, 2.0]
    (tmp_path / "capture_norgate.pkl").write_bytes(pickle.dumps({"key": {"v": run3.RUN3_VERSION}, "cap": 1}))
    assert run3.previous_bottom() is None

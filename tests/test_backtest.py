"""第三期回测程序的测试：发布时点处理、重算引擎、检验统计、报告。用合成数据，不联网。"""
import numpy as np
import pandas as pd

from backtest import data as bdata
from backtest import engine, evaluate, report
from tests.test_synthetic import synth


def test_fixed_lags():
    idx = pd.DatetimeIndex(["2024-03-01", "2024-03-04"])          # 周五、周一
    s = pd.Series([1.0, 2.0], index=idx)
    out, st = bdata.availability_series(s, ("bday", 1))
    assert list(out.index) == [pd.Timestamp("2024-03-04"), pd.Timestamp("2024-03-05")]
    assert st == {"first_release": 0, "fixed_lag": 2}
    m = pd.Series([4.0], index=pd.DatetimeIndex(["2020-03-01"]))
    out, _ = bdata.availability_series(m, ("month", 40))
    assert out.index[0] == pd.Timestamp("2020-04-10")
    out, _ = bdata.availability_series(pd.Series([1.0], index=pd.DatetimeIndex(["2020-03-01"])), ("month", 36))
    assert out.index[0] == pd.Timestamp("2020-04-06")


def test_first_release_with_fallback():
    idx = pd.DatetimeIndex(["2005-01-07", "2015-01-09", "2015-01-16"])
    latest = pd.Series([0.5, 0.6, 0.7], index=idx)                 # 修订后的数值
    first = pd.DataFrame({"value": [0.1, 0.2, 0.3],
                          "published": pd.to_datetime(["2011-05-25", "2015-01-14", "2015-01-21"])}, index=idx)
    out, st = bdata.availability_series(latest, ("days", 5), first, max_gap=14)
    # 2005 年那一点的"首次公布"其实是 ALFRED 开始存档的日子，相差太远，改用固定滞后和最新数值
    assert out[pd.Timestamp("2005-01-12")] == 0.5
    assert out[pd.Timestamp("2015-01-14")] == 0.2 and out[pd.Timestamp("2015-01-21")] == 0.3
    assert st == {"first_release": 2, "fixed_lag": 1}


def test_no_lookahead_through_compute():
    """数据按公布日期入账后，管线的 compute 在公布之前看不到它。"""
    from monitor.indicators import compute
    d = synth()
    sahm = pd.Series([0.6], index=pd.DatetimeIndex(["2026-10-01"]))
    d.fred["SAHMREALTIME"], _ = bdata.availability_series(sahm, ("month", 40))      # 2026-11-10 才可用
    _, extra_before = compute(d, pd.Timestamp("2026-11-09"))
    _, extra_after = compute(d, pd.Timestamp("2026-11-10"))
    assert extra_before.get("sahm") != 0.6 and extra_after.get("sahm") == 0.6


def _engine_output(variant="none"):
    d = synth()
    if variant == "sector_proxy":
        d = engine.SectorProxyData(d.fred, d.cboe, d.prices, {t: d.prices[t] for t in engine.SECTOR_SPDRS})
    else:
        d.constituents = {}
    return engine.run_engine(d, start="2024-11-01", progress=0)


def test_engine_runs_and_matches_pipeline_columns():
    df, first = _engine_output()
    assert len(df) > 400
    for k in engine.READING_KEYS:
        assert k in df.columns and f"cov_{k}" in df.columns
    assert df["level_rule"].notna().any() and df["market_state"].notna().all()
    assert set(df["tier"].dropna().unique()) <= {1, 2, 3, 4, 5}
    assert df["cov_short_trend"].max() < 100      # 没有成分股宽度，覆盖率不满
    assert "st_spx_20" in first and "br_above20" not in first


def test_sector_proxy_breadth():
    df, first = _engine_output("sector_proxy")
    assert "br_above20" in first and "br_sectors200" in first
    assert df["cov_short_trend"].max() > _engine_output()[0]["cov_short_trend"].max()


def test_forward_measures():
    c = pd.Series([100, 110, 99, 120, 108, 130.0], index=pd.bdate_range("2024-01-01", periods=6))
    dd = evaluate.fwd_maxdd(c, 2)
    assert round(dd.iloc[0], 4) == round(99 / 110 - 1, 4)          # 峰 110 谷 99
    assert dd.iloc[1] == 99 / 110 - 1 and np.isnan(dd.iloc[-1])
    nl = evaluate.new_low_within(c, 2, lookback=2)
    assert nl.iloc[1] == 1.0 and np.isnan(nl.iloc[-1])            # 之后 99、120，跌破前两天最低 100
    assert nl.iloc[2] == 0.0                                        # 之后 120、108 不低于 99
    sig = pd.Series([True, True, False, False, False, True], index=c.index)
    assert evaluate.clusters(sig, gap=2) == [(c.index[0], c.index[1]), (c.index[5], c.index[5])]
    eps = evaluate.drawdown_episodes(pd.Series([100, 95, 89, 101, 90.0], index=pd.bdate_range("2024-01-01", periods=5)))
    assert len(eps) == 2 and eps[0]["peak"] == pd.Timestamp("2024-01-01") and round(eps[0]["depth"], 2) == -0.11


def test_evaluation_and_report_render():
    df, first = _engine_output()
    d = synth()
    spx, spy, vix = d.close("^GSPC"), d.close("SPY"), d.cboe["VIX"]
    dtb3 = pd.Series(4.0, index=spx.index)
    res = {
        "generated_utc": "x", "rules_version": "v0.4", "variant": "none", "variant_title": "t", "variant_note": "n",
        "variant_gap": "g", "date_range": ["a", "b"], "days": len(df),
        "coverage": evaluate.coverage_table(df), "indicator_first_dates": first, "indicators_never": ["v_fwdpe"],
        "trend_short": evaluate.eval_trend(df, spx, "short_trend", 21),
        "trend_mid": evaluate.eval_trend(df, spx, "mid_trend", 63),
        "top": evaluate.eval_top(df, spx, vix), "bottom": evaluate.eval_bottom(df, spx, vix),
        "systemic": evaluate.eval_systemic(df, spx), "strategy": evaluate.simulate(df, spy, spx, vix, dtb3),
        "snapshots": {}, "state_share": {"震荡": 1}, "tier_share": {"2": 1}, "fred_info": {}, "data_log": [],
        "yearly": evaluate.yearly_profile(df), "crisis_months": evaluate.crisis_months(df),
        "state_diag": evaluate.state_diagnostics(df),
    }
    s = res["strategy"]["periods"][0]["strategies"]
    assert set(s) == {"仓位档位表", "买入持有", "200 日线规则", "VIX 阈值规则（≤25 满仓）"}
    assert s["买入持有"]["avg_exposure_pct"] == 100.0
    text = report.render(res)
    assert "仓位档位" in text and "数据覆盖" in text

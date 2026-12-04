"""用合成数据跑通整条计算链（本地无法联网时使用）。"""
import json
import numpy as np
import pandas as pd

from monitor import run, sources
from monitor.indicators import Data
from monitor.scoring import interp, run_level_state, level_of


def synth():
    rng = np.random.default_rng(0)
    bd = pd.bdate_range("2023-11-01", "2026-12-03")
    def walk(start, vol, drift=0.0):
        return pd.Series(start * np.exp(np.cumsum(rng.normal(drift, vol, len(bd)))), index=bd)
    def ohlcv(close):
        return pd.DataFrame({"Open": close * 0.999, "High": close * 1.006, "Low": close * 0.994,
                             "Close": close, "Volume": 1e9 * (1 + rng.random(len(close)))})
    prices = {t: ohlcv(walk(100, 0.01, 0.0003)) for t in sorted(set(sources.INDEX_TICKERS + sources.SECTOR_SPDRS))}
    prices["^GSPC"] = ohlcv(walk(4500, 0.009, 0.0005))
    prices["^MOVE"] = ohlcv(walk(95, 0.02))
    members = {f"S{i:03d}": ohlcv(walk(50, 0.015, 0.0002)) for i in range(450)}
    fred = {}
    lvl = {"BAMLH0A0HYM2": 3.2, "BAMLC0A0CM": 0.9, "BAA10Y": 1.8, "DFII10": 1.9, "DGS2": 4.0, "T10Y3M": 0.3,
           "SOFR": 4.0, "IORB": 4.05, "RRPONTSYD": 200, "DTWEXBGS": 120}
    for sid, v in lvl.items():
        fred[sid] = pd.Series(v + np.cumsum(rng.normal(0, 0.01, len(bd))), index=bd)
    wk = pd.date_range("1993-01-08", "2026-11-27", freq="W-FRI")
    fred["STLFSI4"] = pd.Series(rng.normal(0, 1, len(wk)), index=wk)
    fred["NFCI"] = pd.Series(-0.5 + rng.normal(0, 0.05, len(wk)), index=wk)
    wed = pd.date_range("2018-01-03", "2026-12-02", freq="W-WED")
    fred["WALCL"] = pd.Series(6.6e6 + np.cumsum(rng.normal(0, 1e4, len(wed))), index=wed)
    fred["WTREGEN"] = pd.Series(8e5 + rng.normal(0, 3e4, len(wed)), index=wed)
    sat = pd.date_range("2018-01-06", "2026-11-28", freq="W-SAT")
    fred["ICSA"] = pd.Series(220000 + rng.normal(0, 8000, len(sat)), index=sat)
    ms = pd.date_range("2018-01-01", "2026-11-01", freq="MS")
    fred["SAHMREALTIME"] = pd.Series(0.2 + rng.normal(0, 0.05, len(ms)), index=ms)
    vix = pd.Series(16 + np.abs(np.cumsum(rng.normal(0, 0.3, len(bd)))) % 10, index=bd)
    vix.iloc[-30:-20] = 30  # 制造一段 VIX 期限结构倒挂
    cboe = {"VIX": vix, "VIX3M": vix * 0 + 20, "VVIX": vix * 5, "SKEW": vix * 0 + 140}
    return Data(fred, cboe, prices, members)


def test_interp():
    assert interp(4, [(3, 0), (5, 50), (8, 100)]) == 25
    assert interp(9, [(3, 0), (5, 50), (8, 100)]) == 100
    assert interp(20, [(25, 0), (16, 50), (11, 100)]) == 50 * (25 - 20) / 9
    assert level_of(19.9) == "L1" and level_of(40) == "L3"


def test_level_state():
    rows = [{"date": i, "systemic_score": 25, "systemic_coverage": 90,
             "triggers": [{"rule": "x", "min_level": "L3"}] if i < 3 else []} for i in range(16)]
    out = run_level_state(rows)
    assert out[2]["level_rule"] == "L3"
    assert out[11]["level_rule"] == "L3" and out[11]["downgrade_days"] == 9
    assert out[12]["level_rule"] == "L2"


def test_full_run(tmp_path, monkeypatch):
    data = synth()
    monkeypatch.setattr(run, "collect", lambda: (data, sources.FetchLog()))
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setenv("BACKFILL_DAYS", "60")
    run.BACKFILL_DAYS = 60
    assert run.main() == 0
    out = json.loads((tmp_path / "latest.json").read_text())
    r = out["readings"]
    for k in ("short_trend", "mid_trend", "top_trigger", "bottom", "systemic"):
        assert r[k]["score"] is not None, k
        assert 0 <= r[k]["score"] <= 100
    assert r["top_fragility"]["score"] is None          # 全部外部指标
    assert r["short_trend"]["missing_external"] == ["fl_etf20"]
    assert r["systemic"]["coverage"] == 100.0
    assert out["systemic_level"]["rule_level"] in ("L1", "L2", "L3", "L4", "L5")
    assert out["key_levels"]["^GSPC"]["close_location"] is not None
    hist = (tmp_path / "history" / "readings.csv").read_text().splitlines()
    assert len(hist) == 61
    # 二次运行：live 行保留
    assert run.main() == 0
    print(json.dumps({k: (v["score"], v["coverage"]) for k, v in r.items()}, ensure_ascii=False))
    print(out["systemic_level"])
    print(out["provisional_state"])

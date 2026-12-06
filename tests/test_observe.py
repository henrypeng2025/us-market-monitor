"""观察数据（日元、CFTC）：计算正确；字段名有变体也能认出；失败只记提示、不让运行变成不完整；不进评分。"""
import datetime as dt

import pandas as pd
import pytest

from monitor import observe
from monitor.rules import READINGS
from monitor.run import CORE_PREFIXES
from monitor.sources import FetchLog


def test_jpy_summary_math():
    idx = pd.bdate_range("2026-10-01", periods=30)
    close = pd.Series([150.0] * 8 + [160.0] * 16 + [152.0, 151.0, 150.0, 149.0, 148.0, 144.0], index=idx)
    out = observe.jpy_summary(close)
    assert out["usd_jpy"] == 144.0
    assert out["data_date"] == str(idx[-1].date())
    assert out["usdjpy_chg_5d_pct"] == round((144 / 152 - 1) * 100, 2)        # 5 个交易日前（倒数第 6 根）是 152
    assert out["usdjpy_chg_21d_pct"] == round((144 / 160 - 1) * 100, 2)       # 21 个交易日前（倒数第 22 根）是 160
    assert out["yen_chg_5d_pct"] == round((152 / 144 - 1) * 100, 2)          # 美元兑日元下跌 = 日元升值，为正
    assert out["yen_chg_5d_pct"] > 0 > out["usdjpy_chg_5d_pct"]


def test_jpy_summary_needs_a_month():
    assert observe.jpy_summary(pd.Series([150.0] * 21, index=pd.bdate_range("2026-11-01", periods=21))) is None


def _rows(n=160, date_key="report_date_as_yyyy_mm_dd", long_key="asset_mgr_positions_long",
          short_key="asset_mgr_positions_short", oi_key="open_interest_all"):
    rows = []
    for i in range(n):
        d = pd.Timestamp("2023-12-05") + pd.Timedelta(weeks=i)
        rows.append({date_key: d.strftime("%Y-%m-%dT00:00:00.000"), long_key: str(1_000_000 + 1000 * i),
                     short_key: "200000", oi_key: "2000000",
                     "asset_mgr_positions_long_pct": "50.0", "change_in_asset_mgr_long": "10",
                     "asset_mgr_positions_spread": "5", "market_and_exchange_names": observe.CFTC_NAME})
    return rows[::-1]                      # 接口按日期倒序返回


def test_cftc_summary_math_and_order():
    out = observe.cftc_summary(_rows())
    last_long = 1_000_000 + 1000 * 159
    assert out["data_date"] == str((pd.Timestamp("2023-12-05") + pd.Timedelta(weeks=159)).date())
    assert out["net_long_contracts"] == last_long - 200_000
    assert out["net_long_pct_oi"] == round((last_long - 200_000) / 2_000_000 * 100, 2)
    assert out["chg_4w_pct_points"] == round(4 * 1000 / 2_000_000 * 100, 2)
    assert out["pct_rank_3y"] == 100.0 and out["weeks_in_window"] == 156     # 单调上升，最新一周最高
    assert out["fields"]["long"] == "asset_mgr_positions_long"               # 没有误取 _pct / change / spread


def test_cftc_field_variants():
    out = observe.cftc_summary(_rows(n=10, date_key="Report_Date_as_YYYY-MM-DD", long_key="Asset_Mgr_Positions_Long_All",
                                     short_key="Asset_Mgr_Positions_Short_All", oi_key="Open_Interest_All"))
    assert out["net_long_pct_oi"] > 0
    assert out["pct_rank_3y"] is None                                         # 不足一年，不给分位


def test_cftc_missing_fields_raises():
    with pytest.raises(ValueError):
        observe.cftc_summary([{"report_date_as_yyyy_mm_dd": "2026-12-01", "open_interest_all": "1"}])


def test_failures_are_warnings_not_core(monkeypatch):
    """观察数据失败时：记在日志里，来源名不属于核心来源（所以只算提示，不让运行变成不完整），结果为 None。"""
    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(observe, "_cftc_rows", boom)
    import yfinance
    monkeypatch.setattr(yfinance, "download", boom)
    monkeypatch.setattr(observe.time, "sleep", lambda s: None)
    log = FetchLog()
    out = observe.build(log, dt.date(2026, 12, 4))
    assert out["jpy"] is None and out["cftc_asset_mgr_spx"] is None and out["note"]
    assert len(log.entries) == 2 and not any(e["ok"] for e in log.entries)
    assert not any(e["source"].startswith(CORE_PREFIXES) for e in log.entries)


def test_not_scored():
    ids = {iid for spec in READINGS.values() for _d, (_n, _w, items) in spec["dims"].items() for iid, *_ in items}
    assert not any("jpy" in i or "cftc" in i for i in ids)

"""杠杆 ETF 资金流的解析与计算检查（假数据，不联网）。"""
import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import leveraged_flows as L  # noqa: E402

ET = L.ET
DAYS = pd.bdate_range("2015-06-01", "2026-12-11")      # 工作日当交易日历（够算 2016 年以来的百分位）


def proshares_csv(ticker, shares_k, nav, name="ProShares Test"):
    """按 ProShares 文件的样子造 CSV：最新的在最上面，份额以千份计。"""
    rows = ["Date,ProShares Name,Ticker,NAV,Prior NAV,NAV Change (%),NAV Change ($),Shares Outstanding (000),Assets Under Management"]
    prev = None
    recs = []
    for d, s, n in zip(DAYS, shares_k, nav):
        pn = prev if prev is not None else n
        recs.append(f"{d:%m/%d/%Y},{name},{ticker},{n:.4f},{pn:.4f},{(n / pn - 1) * 100:.5f},{n - pn:.4f},{s:.0f},{n * s * 1000:.0f}")
        prev = n
    return "\n".join(rows + recs[::-1]) + "\n"


def direxion_csv(ticker, trade_date, shares, net_assets, bear=False):
    lines = [f'"Direxion Test {ticker}"', f'"{ticker}"', f'"Shares Outstanding:{shares}"', "",
             '"TradeDate","AccountTicker","StockTicker","SecurityDescription","Shares","Price","MarketValue","Cusip","HoldingsPercent"']
    td = f"{trade_date:%m/%d/%Y} 12:00:00 AM"
    if bear:
        parts = [("", "CASH FUND A", 0.40), ("", "CASH FUND B", 0.50), ("", "SWAP ASSET LEG", -2.10), ("", "SWAP ASSET LEG", -0.90)]
    else:
        parts = [("AAA", "STOCK A", 0.30), ("BBB", "STOCK B", 0.25), ("CCC", "STOCK C", 0.20), ("", "CASH FUND", 0.10),
                 ("", "SWAP ASSET LEG", 1.20), ("", "TINY", 0.001)]
    for tk, desc, w in parts:
        mv = net_assets * w
        lines.append(f'"{td}","{ticker}","{tk}","{desc}","1000.0000","1.0000","{mv:.4f}","000000000","{w * 100:.10f}"')
    return "\n".join(lines) + "\n"


def test_parse_proshares_scales_shares_and_sorts():
    n = len(DAYS)
    df = L.parse_proshares(proshares_csv("TQQQ", np.full(n, 600000.0), np.linspace(40, 50, n)))
    assert df.index.is_monotonic_increasing and len(df) == n
    assert df["shares"].iloc[-1] == 600_000_000
    assert abs(df["tna"].iloc[-1] - 50 * 600_000_000) < 1


def test_parse_proshares_rejects_wrong_header():
    with pytest.raises(ValueError):
        L.parse_proshares("Date,NAV,Shares\n12/10/2026,1,2\n")


def test_parse_direxion_net_assets_from_rows():
    rec = L.parse_direxion(direxion_csv("SOXL", dt.date(2026, 12, 11), 401100060, 12.27e9), "SOXL")
    assert rec["trade_date"] == "2026-12-11" and rec["shares"] == 401100060
    assert abs(rec["net_assets"] / 12.27e9 - 1) < 1e-6
    assert abs(rec["nav"] - 12.27e9 / 401100060) < 1e-6


def test_parse_direxion_bear_fund_cash_and_swaps_only():
    rec = L.parse_direxion(direxion_csv("SOXS", dt.date(2026, 12, 11), 24368272, 1.3416e9, bear=True), "SOXS")
    assert abs(rec["net_assets"] / 1.3416e9 - 1) < 1e-6


def test_parse_direxion_rejects_inconsistent_rows_and_wrong_ticker():
    bad = direxion_csv("SOXL", dt.date(2026, 12, 11), 1000, 1e9).replace('"30.0000000000"', '"10.0000000000"') \
        .replace('"25.0000000000"', '"5.0000000000"').replace('"20.0000000000"', '"2.0000000000"')
    with pytest.raises(ValueError):
        L.parse_direxion(bad, "SOXL")
    with pytest.raises(ValueError):
        L.parse_direxion(direxion_csv("SOXL", dt.date(2026, 12, 11), 1000, 1e9), "TECL")


def test_daily_flows_reverse_split_is_not_a_flow():
    idx = pd.to_datetime(["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"])
    # 12-09 1:20 并股：份额 ÷20、净值 ×20；12-10 真流入 1 万份
    df = pd.DataFrame({"shares": [2e6, 2e6, 1e5, 1.1e5], "nav": [5.0, 5.0, 100.0, 100.0]}, index=idx)
    df["tna"] = df["shares"] * df["nav"]
    fl = L.daily_flows(df)
    assert abs(fl.loc["2026-12-09", "flow"]) < 1e-6 and bool(fl.loc["2026-12-09", "split"])
    assert abs(fl.loc["2026-12-10", "flow"] - 1e4 * 100) < 1e-6
    assert abs(fl.loc["2026-12-09", "ret"] - 1.0) < 1e-9


def _prosh_frames(extra_week_inflow=0.0):
    """全部 ProShares 基金：份额不变，最后一周 TQQQ 每天多 extra_week_inflow 千份。"""
    n = len(DAYS)
    out = {}
    for t, (issuer, g, lev) in L.FUNDS.items():
        if issuer != "ProShares":
            continue
        shares = np.full(n, 100000.0)
        if t == "TQQQ" and extra_week_inflow:
            shares[-5:] += extra_week_inflow * np.arange(1, 6)
        nav = 20 + np.sin(np.arange(n) / 50.0)
        out[t] = L.parse_proshares(proshares_csv(t, shares, nav))
    return out


def test_compute_week_window_and_missing_direxion_history():
    prosh = _prosh_frames(extra_week_inflow=1000.0)          # 本周 5 天 TQQQ 净增 5000 千份
    # Direxion 文件标的日期是下一个交易日：12-07 的文件是 12-04 收盘，12-14（周一）的文件是 12-11 收盘
    direx = L.merge_direxion(None, [
        {"ticker": "SOXL", "trade_date": "2026-12-07", "shares": 4e8, "net_assets": 1.2e10, "nav": 30.0, "fetched_utc": "x"},
        {"ticker": "SOXL", "trade_date": "2026-12-14", "shares": 4.2e8, "net_assets": 1.26e10, "nav": 30.0, "fetched_utc": "y"},
    ])
    r = L.compute(prosh, direx, [])
    assert r["end_date"] == "2026-12-11"
    assert r["windows"]["week"] == {"start": "2026-12-04", "first": "2026-12-07", "days": 5}
    tq = r["funds"]["TQQQ"]["windows"]["week"]
    nav_end = prosh["TQQQ"]["nav"].iloc[-1]
    assert tq["ok"] and abs(tq["flow"] - (1000 * 1000 * sum(prosh["TQQQ"]["nav"].iloc[-5:]))) < 1e3
    assert tq["flow"] > 4.9e6 * nav_end * 0.9
    # SOXL 有 12-04 和 12-11 两条记录：本周（12-04 之后）可以算，中间隔了几天也照算；20 日不够
    sx = r["funds"]["SOXL"]["windows"]
    assert sx["week"]["ok"] and abs(sx["week"]["flow"] - 2e7 * 30.0) < 1e-3
    assert sx["week"]["end"] is None and sx["week"]["approx_start"] is None
    assert not sx["20"]["ok"] and "不够" in sx["20"]["why"]
    semi = next(g for g in r["groups"] if g["group"] == "semi" and g["side"] == "long")
    assert semi["windows"]["week"]["included"] == ["SOXL", "USD"]
    assert semi["windows"]["20"]["missing"] == ["SOXL"]
    # 没有记录的 Direxion 基金：窗口里标缺，不估计
    assert not r["funds"]["SPXL"]["windows"]["week"]["ok"]
    assert r["totals"]["net"]["week"] is not None
    # 百分位：TQQQ 本周的流入在平稳的历史里应在最高端
    p = next(p for p in r["percentiles"] if p["group"] == "ndx" and p["side"] == "long" and p["window"] == 5)
    assert p["pctile"] > 99


def test_compute_end_date_ignores_one_stale_file():
    prosh = _prosh_frames()
    prosh["ROM"] = prosh["ROM"].iloc[:-1]                    # ROM 的文件晚一天：截至它自己的最新一天，照算
    prosh["USD"] = prosh["USD"].iloc[:-2]                    # USD 晚两天：标缺
    r = L.compute(prosh, None, [])
    assert r["end_date"] == "2026-12-11"
    assert r["funds"]["ROM"]["windows"]["week"]["ok"] and r["funds"]["ROM"]["windows"]["week"]["end"] == "2026-12-10"
    assert not r["funds"]["USD"]["windows"]["week"]["ok"]
    assert any("ROM" in n and "USD" in n for n in r["notes"])


def test_render_and_show_staleness():
    r = L.compute(_prosh_frames(extra_week_inflow=500.0), None, [])
    r.update(generated_et="2026-12-12 01:40", direxion_first={})
    sat = dt.datetime(2026, 12, 12, 5, 0, tzinfo=ET)
    txt = L.show(r, "", sat)
    assert txt.startswith("== 杠杆 ETF 资金流") and "纳指 100 多头" in txt and "本周" in txt
    nxt = L.show(r, "", dt.datetime(2026, 12, 19, 5, 0, tzinfo=ET))
    assert nxt.startswith("【不可用】")
    assert L.show(None, "读不到分支", sat).startswith("【不可用】")


def test_privacy_scan_passes_on_output(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import json
    import privacy_check
    r = L.compute(_prosh_frames(), None, [])
    f = tmp_path / "latest.json"
    f.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    assert privacy_check.scan([f]) == []


def test_direxion_dates_and_one_day_lag():
    cal = pd.DatetimeIndex(DAYS)
    assert L.direxion_data_date(pd.Timestamp("2026-12-11"), cal) == pd.Timestamp("2026-12-10")
    assert L.direxion_data_date(pd.Timestamp("2026-12-14"), cal) == pd.Timestamp("2026-12-11")   # 日历还没到的周一
    assert L.direxion_data_date(pd.Timestamp("2026-12-15"), cal) == pd.Timestamp("2026-12-14")
    # 周六取数：ProShares 到周五，Direxion 最新的文件是周五标的（周四收盘）→ 本周截至周四，照算并注明
    direx = L.merge_direxion(None, [
        {"ticker": "SOXL", "trade_date": "2026-12-07", "shares": 4e8, "net_assets": 1.2e10, "nav": 30.0, "fetched_utc": "x"},
        {"ticker": "SOXL", "trade_date": "2026-12-11", "shares": 4.1e8, "net_assets": 1.23e10, "nav": 30.0, "fetched_utc": "y"},
    ])
    r = L.compute(_prosh_frames(), direx, [])
    w = r["funds"]["SOXL"]["windows"]["week"]
    assert w["ok"] and w["end"] == "2026-12-10" and abs(w["flow"] - 1e7 * 30.0) < 1e-3
    semi = next(g for g in r["groups"] if g["group"] == "semi" and g["side"] == "long")
    assert "SOXL" in semi["windows"]["week"]["included"] and semi["aum_bn"] > 12
    assert any("Direxion 基金截至 2026-12-10" in n for n in r["notes"])
    r.update(generated_et="2026-12-12 01:40", direxion_first={"SOXL": "2026-12-07"})
    assert "SOXL 截至 12-10" in L.render(r)
    # 晚两个交易日以上就不算
    direx2 = L.merge_direxion(None, [
        {"ticker": "SOXL", "trade_date": "2026-12-01", "shares": 4e8, "net_assets": 1.2e10, "nav": 30.0, "fetched_utc": "x"},
        {"ticker": "SOXL", "trade_date": "2026-12-10", "shares": 4.1e8, "net_assets": 1.23e10, "nav": 30.0, "fetched_utc": "y"},
    ])
    w2 = L.compute(_prosh_frames(), direx2, [])["funds"]["SOXL"]["windows"]["week"]
    assert not w2["ok"] and "只到 2026-12-09" in w2["why"]

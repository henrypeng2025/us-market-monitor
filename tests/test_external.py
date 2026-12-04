import numpy as np
import pandas as pd

from monitor.external import _shiller_date, eps_4w_change, parse_factset
from monitor.indicators import Data, compute

SAMPLE = (
    "• Valuation: The forward 12-month P/E ratio for the S&P 500 is  17.1. This P/E ratio is  below the 5-year "
    "average (19.8). For Q3 2026 (with 93% of S&P 500 companies reporting actual results), 84% ... "
    "Since the end of the third quarter (September 30), the price of the index has decreased by 6.2% while the "
    "forward 12-month EPS estimate has increased by 4.4%. "
    "Companies that have reported positive earnings surprises for Q3 2026 have seen an average price decrease of "
    "-0.4% two days before the earnings release through two days after."
)


def test_parse_factset():
    r = parse_factset(SAMPLE)
    assert r["fwd_pe"] == 17.1
    assert r["anchor"] == "September 30"
    assert r["price_chg"] == -6.2 and r["eps_chg"] == 4.4
    assert r["beat_quarter"] == "Q3 2026" and r["beat_reaction"] == -0.4
    assert r["pct_reported"] == 93


def test_parse_factset_variants():
    txt = ("The forward 12- month P/E ratio for the S&P 500 is 19.0. Topic: Since December 31, the price of the index "
           "has increased by 7.4%, while the forward 12-month EPS estimate has increased by 33.6%. Valuation: Since the "
           "end of the third quarter (September 30), the price of the index has increased by 1.2% while the forward "
           "12- month EPS estimate has increased by 1.5%. Companies that have reported positive earnings surprises for "
           "Q3 2026 have seen an average change in price of -0.2% two days before the earnings release.")
    r = parse_factset(txt)
    assert r["fwd_pe"] == 19.0
    assert r["anchor"] == "September 30" and r["eps_chg"] == 1.5     # 取估值一节（最后一处）
    assert r["beat_reaction"] == -0.2 and r["beat_quarter"] == "Q3 2026"


def test_parse_factset_less_than():
    r = parse_factset("Since the end of the second quarter (June 30), the price of the index has decreased by less than "
                      "0.1% (through Wednesday), while the forward 12-month EPS estimate has increased by 1.6% "
                      "(through Wednesday).")
    assert r["anchor"] == "June 30" and r["price_chg"] == -0.1 and r["eps_chg"] == 1.6


def test_parse_factset_missing_parts():
    r = parse_factset("Nothing useful here. The forward 12-month P/E ratio for the S&P 500 is 99.0.")
    assert r["fwd_pe"] is None and r["eps_chg"] is None and r["beat_reaction"] is None


def test_eps_4w_same_anchor_and_anchor_switch():
    idx = pd.to_datetime(["2026-10-23", "2026-10-30", "2026-11-20", "2026-12-04", "2027-01-08"])
    fs = pd.DataFrame({"eps_chg": [1.0, 1.5, 4.4, 5.0, 0.5],
                       "anchor": ["September 30"] * 4 + ["December 31"]}, index=idx)
    s = eps_4w_change(fs)
    # 11-20 对 10-23（28 天前，同一起点）
    assert abs(s[pd.Timestamp("2026-11-20")] - ((1.044 / 1.01) - 1) * 100) < 1e-9
    # 12-04 对 10-30 是 35 天、对 11-20 只有 14 天：取 35 天那期
    assert abs(s[pd.Timestamp("2026-12-04")] - ((1.05 / 1.015) - 1) * 100) < 1e-9
    # 换了起点（December 31）：不换算，缺失
    assert pd.Timestamp("2027-01-08") not in s.index


def test_shiller_date():
    assert _shiller_date(2026.1) == pd.Timestamp("2026-10-01")
    assert _shiller_date(2026.01) == pd.Timestamp("2026-01-01")
    assert _shiller_date("Date") is None
    assert _shiller_date(float("nan")) is None


def test_compute_new_indicators():
    days = pd.bdate_range("2026-06-01", "2026-12-03")
    spx = pd.Series(np.linspace(6000, 7400, len(days)), index=days)
    px = pd.DataFrame({"Open": spx, "High": spx * 1.01, "Low": spx * 0.99, "Close": spx, "Volume": 1e9})
    weeks = pd.date_range("2026-10-01", "2026-12-03", freq="W-THU")
    aaii = pd.DataFrame({"bull": 40.0, "neutral": 20.0, "bear": 40.0}, index=weeks)
    aaii.iloc[-1] = [45.0, 20.0, 35.0]
    pcr = pd.Series(0.65, index=days[-30:])
    cape = pd.Series([38.0, 39.0], index=pd.to_datetime(["2026-10-01", "2026-11-01"]))
    fs = pd.DataFrame({"fwd_pe": [17.1], "anchor": ["September 30"], "price_chg": [-6.2], "eps_chg": [4.4],
                       "beat_reaction": [np.nan], "beat_quarter": [None], "pct_reported": [99.0]},
                      index=pd.to_datetime(["2026-11-27"]))
    dfii = pd.Series([1.9, 2.0], index=pd.to_datetime(["2026-11-26", "2026-12-02"]))
    data = Data({"DFII10": dfii}, {}, {"^GSPC": px}, {}, aaii=aaii, pcr=pcr, cape=cape, factset=fs)
    res, extra = compute(data, days[-1])
    assert abs(res["s_aaii_spread"]["value"] - (0 + 0 + 0 + 10) / 4) < 1e-9
    assert res["b_aaii_bear"]["value"] == 35.0
    assert abs(res["s_pcr10"]["value"] - 0.65) < 1e-9
    assert res["v_cape"]["value"] == 39.0
    assert res["v_fwdpe"]["value"] == 17.1
    assert abs(res["v_erp"]["value"] - (100 / 17.1 - 1.9)) < 1e-3
    assert "e_beat_reaction" not in res      # 财报季外没有这一项，记缺失
    assert "e_eps4w" not in res              # 只有一期，算不出 4 周变化

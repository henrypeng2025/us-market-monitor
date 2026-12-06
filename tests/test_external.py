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


def test_parse_factset_ref_close_variants():
    base = "The forward 12-month P/E ratio for the S&P 500 is 17.1. The bottom-up target price for the S&P 500 is 9,099.54, "
    assert parse_factset(base + "which is 26.8% above the closing price of 7,175.83. At the sector level")["ref_close"] == 7175.83
    assert parse_factset(base + "which is 21.0% above the closing price (on Wednesday) of 7498.96. At")["ref_close"] == 7498.96
    assert parse_factset(base + "which is 21.3% above the (Wednesday) closing price of 7,651.54. At")["ref_close"] == 7651.54
    assert parse_factset(base + "no price sentence here.")["ref_close"] is None


def _fixture(ref_close=7000.0, cape_price=7200.0):
    days = pd.bdate_range("2026-06-01", "2026-12-03")
    spx = pd.Series(np.linspace(6000, 7400, len(days)), index=days)
    px = pd.DataFrame({"Open": spx, "High": spx * 1.01, "Low": spx * 0.99, "Close": spx, "Volume": 1e9})
    weeks = pd.date_range("2026-10-01", "2026-12-03", freq="W-THU")
    aaii = pd.DataFrame({"bull": 40.0, "neutral": 20.0, "bear": 40.0}, index=weeks)
    aaii.iloc[-1] = [45.0, 20.0, 35.0]
    pcr = pd.Series(0.65, index=days[-30:])
    cape = pd.DataFrame({"cape": [38.0, 39.0], "price": [7300.0, cape_price]},
                        index=pd.to_datetime(["2026-10-01", "2026-11-01"]))
    fs = pd.DataFrame({"fwd_pe": [17.1], "ref_close": [ref_close], "anchor": ["September 30"], "price_chg": [-6.2],
                       "eps_chg": [4.4], "beat_reaction": [np.nan], "beat_quarter": [None], "pct_reported": [99.0]},
                      index=pd.to_datetime(["2026-11-27"]))
    dfii = pd.Series([1.9, 2.0], index=pd.to_datetime(["2026-11-26", "2026-12-02"]))
    margin = pd.DataFrame({"debit_musd": [1000000.0, 1250000.0, 1300000.0],
                           "available_from": pd.to_datetime(["2025-11-21", "2026-11-21", "2026-12-21"])},
                          index=pd.to_datetime(["2025-10-31", "2026-10-31", "2026-11-30"]))
    return days, dict(fred={"DFII10": dfii}, cboe={}, prices={"^GSPC": px}, constituents={}, aaii=aaii, pcr=pcr,
                      cape=cape, factset=fs, margin=margin)


def test_compute_new_indicators():
    days, kw = _fixture()
    res, extra = compute(Data(**kw), days[-1])
    assert abs(res["s_aaii_spread"]["value"] - (0 + 0 + 0 + 10) / 4) < 1e-9
    assert res["b_aaii_bear"]["value"] == 35.0
    assert abs(res["s_pcr10"]["value"] - 0.65) < 1e-9
    # CAPE 与远期市盈率按当日收盘折算：月度/公布值 × 当日收盘 ÷ 各自对应的价格
    assert abs(res["v_cape"]["value"] - 39.0 * 7400 / 7200) < 1e-3
    assert res["v_cape"]["data_date"] == "2026-11-01"
    pe = 17.1 * 7400 / 7000
    assert abs(res["v_fwdpe"]["value"] - pe) < 1e-3
    assert abs(res["v_erp"]["value"] - (100 / pe - 2.0)) < 1e-3      # 实际利率取 asof 之前最新的一期
    assert "e_beat_reaction" not in res      # 财报季外没有这一项，记缺失
    assert "e_eps4w" not in res              # 只有一期，算不出 4 周变化
    # 融资余额同比：11 月数据 12-21 才可用，12-03 只能用 10 月的
    assert abs(res["s_margin_yoy"]["value"] - 25.0) < 1e-9 and res["s_margin_yoy"]["data_date"] == "2026-10-31"
    assert extra["margin"]["month"] == "2026-10"


def test_compute_without_reference_prices_falls_back_to_published():
    days, kw = _fixture(ref_close=np.nan, cape_price=np.nan)
    res, _ = compute(Data(**kw), days[-1])
    assert res["v_cape"]["value"] == 39.0 and "未折算" in res["v_cape"]["source"]
    assert res["v_fwdpe"]["value"] == 17.1 and "未折算" in res["v_fwdpe"]["source"]


def test_margin_not_used_before_available_or_without_year_ago():
    days, kw = _fixture()
    res, _ = compute(Data(**kw), pd.Timestamp("2026-11-20"))        # 10 月数据 11-21 才可用
    assert "s_margin_yoy" not in res
    kw["margin"] = kw["margin"].iloc[1:]                              # 没有上年同月
    res, _ = compute(Data(**kw), days[-1])
    assert "s_margin_yoy" not in res


def test_load_finra_margin(tmp_path):
    from monitor.external import load_finra_margin
    from monitor.sources import FetchLog
    f = tmp_path / "finra_margin.csv"
    f.write_text("month,debit_musd,available_from,source,entered_utc\n"
                 "2025-10,1183654,2025-11-21,x,y\n2026-10,1448360,2026-11-21,x,y\nbad,1,2026-01-01,x,y\n")
    df = load_finra_margin(FetchLog(), f)
    assert list(df.index) == [pd.Timestamp("2025-10-31"), pd.Timestamp("2026-10-31")]
    assert df["debit_musd"].iloc[-1] == 1448360
    assert load_finra_margin(FetchLog(), tmp_path / "none.csv") is None


def _navhist_xlsx(rows, header=("Date", "NAV", "Shares Outstanding", "Total Net Assets")):
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Fund Name:", "State Street SPDR S&P 500 ETF Trust"])
    ws.append(["Ticker Symbol:", "SPY"])
    ws.append([])
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    ws.append([])
    ws.append(["Past performance is not a reliable indicator of future performance."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_ssga_navhist_and_flows():
    import pytest
    from monitor.external import etf_daily_flows, parse_ssga_navhist
    bd = pd.bdate_range("2026-08-03", periods=90)
    shares = [1_000_000 + 5_000 * i for i in range(90)]
    rows = [(d.strftime("%d-%b-%Y"), 500.0, sh, 500.0 * sh) for d, sh in zip(bd, shares)][::-1]     # 文件里最新的在最上面
    df = parse_ssga_navhist(_navhist_xlsx(rows))
    assert len(df) == 90 and df.index.is_monotonic_increasing and df.index[-1] == bd[-1]
    flow = etf_daily_flows(df)
    assert len(flow) == 89 and abs(flow.iloc[-1] - 5_000 * 500.0) < 1e-6
    with pytest.raises(ValueError):
        parse_ssga_navhist(_navhist_xlsx(rows, header=("Date", "NAV", "Market Price", "Total Net Assets")))
    with pytest.raises(ValueError):
        parse_ssga_navhist(_navhist_xlsx(rows[:30]))                 # 历史太短
    bad = [(d, nav, sh, tna * 3) for d, nav, sh, tna in rows]         # 净资产与净值 × 份额对不上
    with pytest.raises(ValueError):
        parse_ssga_navhist(_navhist_xlsx(bad))


def test_etf_flows_split_day_not_counted_as_inflow():
    from monitor.external import etf_daily_flows
    bd = pd.bdate_range("2026-01-05", periods=80)
    shares = np.full(80, 1_000_000.0)
    nav = np.full(80, 280.0)
    shares[40:] *= 2          # 第 40 天 1 拆 2：份额翻倍、净值减半
    nav[40:] /= 2
    shares[41:] += 10_000     # 次日有 1 万份真实申购
    df = pd.DataFrame({"nav": nav, "shares": shares, "tna": nav * shares}, index=bd)
    flow = etf_daily_flows(df)
    assert abs(flow.loc[bd[40]]) < 1e-6                       # 拆股日不算流入
    assert abs(flow.loc[bd[41]] - 10_000 * 140.0) < 1e-6
    # 拆股当天同时有申购：只把超出拆股比例的部分算作流入
    shares2 = shares.copy()
    shares2[40:] += 4_000
    df2 = pd.DataFrame({"nav": nav, "shares": shares2, "tna": nav * shares2}, index=bd)
    assert abs(etf_daily_flows(df2).loc[bd[40]] - 4_000 * 140.0) < 1e-6


def test_backup_doc_reads_every_export_wrapper(tmp_path):
    """文档导出结果存成文件时的几种包装都要能读，包括前面多一段提示文字的情况。"""
    import base64
    import json
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import backup_doc
    blob = "<h1>标题</h1>".encode("utf-8")
    inner = {"verdict": "allow", "rev": 51, "data": {"name": "Tab 1.html", "format": "html", "bytes": len(blob),
                                                     "bytes_b64": base64.b64encode(blob).decode()}}
    notice = "<artifact-content-authored-by-others/>\nThis result includes Artifact content written by people other than the user."
    variants = {
        "plain": json.dumps(inner),
        "list": json.dumps([{"type": "text", "text": json.dumps(inner)}]),
        "list_with_notice": json.dumps([{"type": "text", "text": notice}, {"type": "text", "text": json.dumps(inner)}]),
        "text_with_notice": notice + "\n" + json.dumps(inner) + "\n\nThis doc takes suggestions.",
        "list_one_text_with_notice": json.dumps([{"type": "text", "text": notice + json.dumps(inner)}]),
    }
    for name, raw in variants.items():
        f = tmp_path / f"{name}.txt"
        f.write_text(raw, encoding="utf-8")
        got = backup_doc.load_export(str(f))
        assert got["bytes"] == blob and got["rev"] == 51 and got["format"] == "html", name
    bad = tmp_path / "bad.txt"
    bad.write_text(json.dumps([{"type": "text", "text": notice}]), encoding="utf-8")
    try:
        backup_doc.load_export(str(bad))
        raise AssertionError("应当报错")
    except SystemExit as e:
        assert "没有找到导出结果" in str(e)


def test_commit_and_push_goes_to_main_from_any_branch(tmp_path):
    """备份脚本的推送：不管当前在哪个分支、远端有没有新提交，都落到 origin 的 main。"""
    import subprocess
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from gitpush import commit_and_push

    def run(cwd, *args):
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    origin, a, b = tmp_path / "origin.git", tmp_path / "a", tmp_path / "b"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(a)], check=True, capture_output=True)
    for k, v in (("user.name", "t"), ("user.email", "t@example.com")):
        run(a, "config", k, v)
    (a / "f.txt").write_text("1\n")
    run(a, "add", "."); run(a, "commit", "-q", "-m", "init"); run(a, "push", "-q", "origin", "HEAD:main")
    subprocess.run(["git", "clone", "-q", str(origin), str(b)], check=True, capture_output=True)

    # 1) 当前在 claude/ 工作分支、没有上游、没有设提交身份
    run(b, "checkout", "-q", "-b", "claude/run-1")
    (b / "reports").mkdir(); (b / "reports" / "r1.txt").write_text("report 1\n")
    run(b, "add", "reports")
    assert commit_and_push(b, "Back up report: r1") == (True, "pushed")
    assert "Back up report: r1" in run(origin, "log", "--format=%s", "main")
    # 2) 没有改动
    assert commit_and_push(b, "noop") == (True, "nothing")
    # 3) 远端先有了别人的提交（管线刚推过数据）：变基后仍然推到 main，两边的提交都在
    (a / "data.txt").write_text("pipeline\n")
    run(a, "pull", "-q", "--rebase", "origin", "main"); run(a, "add", "."); run(a, "commit", "-q", "-m", "data: run")
    run(a, "push", "-q", "origin", "HEAD:main")
    (b / "reports" / "r2.txt").write_text("report 2\n")
    run(b, "add", "reports")
    assert commit_and_push(b, "Back up report: r2") == (True, "pushed")
    log = run(origin, "log", "--format=%s", "main").splitlines()
    assert log[0] == "Back up report: r2" and "data: run" in log and "Back up report: r1" in log
    # 4) 推不上去（远端不存在）时如实返回失败
    run(b, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    (b / "reports" / "r3.txt").write_text("report 3\n")
    run(b, "add", "reports")
    ok, detail = commit_and_push(b, "Back up report: r3", tries=2)
    assert not ok and "推送到 main 失败" in detail

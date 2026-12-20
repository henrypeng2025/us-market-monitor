"""AAII：Excel 历史停在 2026-09-10 之后，最近几周从结果网页补上（网页日期是周三，加 1 天对齐 Excel 的周四）。"""
import datetime as dt

import pandas as pd
import pytest

from monitor import external, sources
from monitor.indicators import Data


def _row(label, bull, neu, bear, bg="ffffff"):
    return (f'<tr align="center" bgcolor="{bg}"> <td align="left" class="tableTxt">{label}</td> '
            f'<td align="right" class="tableTxt">{bull}% </td> <td align="right" class="tableTxt">{neu}%</td> '
            f'<td align="right" class="tableTxt">{bear}% </td> </tr>')


def _page(rows):
    head = ('<table width="600px" border="0" class="bordered"> <tr align="center" style="font-weight: bold;"> '
            '<td class="tableSubHd2" align="left"><font color="white">Reported Date</font></td> '
            '<td class="tableSubHd2"><font color="white">Bullish</font></td> '
            '<td class="tableSubHd2"><font color="white">Neutral</font></td> '
            '<td class="tableSubHd2"><font color="white">Bearish</font></td> </tr> ')
    return "<html><body>" + head + " ".join(_row(*r) for r in rows) + " </table></body></html>"


# 2026-12-20 网页上的前四行（真实数值）
DEC = [("Dec 16", 39.2, 20.6, 40.2), ("Dec 9", 41.5, 22.6, 35.8), ("Dec 2", 42.7, 22.6, 34.7), ("Nov 25", 37.1, 17.5, 45.4)]


def test_parse_page_aligns_to_thursday():
    df = external.parse_aaii_page(_page(DEC), dt.date(2026, 12, 20))
    assert [d.date().isoformat() for d in df.index] == ["2026-11-26", "2026-12-03", "2026-12-10", "2026-12-17"]
    assert df.loc["2026-12-17", "bear"] == 40.2 and df.loc["2026-12-17", "bull"] == 39.2
    # 与 12-18 main 上 Excel 算出的值一致：4 周多空差均值约 1.12，最新看空 40.2
    assert round((df["bull"] - df["bear"]).iloc[-4:].mean(), 1) == 1.1


def test_parse_page_year_boundary():
    rows = [("Jan 6", 40.0, 30.0, 30.0), ("Dec 30", 41.0, 29.0, 30.0), ("Dec 23", 42.0, 28.0, 30.0)]
    df = external.parse_aaii_page(_page(rows), dt.date(2027, 1, 8))
    assert [d.date().isoformat() for d in df.index] == ["2026-12-24", "2026-12-31", "2027-01-07"]
    # 新年头几天、网页还没更新：最上面一行是去年 12 月
    df2 = external.parse_aaii_page(_page(rows[1:]), dt.date(2027, 1, 2))
    assert df2.index[-1].date().isoformat() == "2026-12-31"


def test_parse_page_rejects_gaps_stale_and_missing():
    with pytest.raises(ValueError, match="不连续"):
        external.parse_aaii_page(_page([DEC[0], DEC[2]]), dt.date(2026, 12, 20))
    with pytest.raises(ValueError, match="超过 3 周"):
        external.parse_aaii_page(_page(DEC), dt.date(2027, 1, 20))
    with pytest.raises(ValueError, match="没找到"):
        external.parse_aaii_page("<html>Access denied</html>", dt.date(2026, 12, 20))


def _hist(end="2026-09-10", weeks=60):
    idx = pd.date_range(end=end, periods=weeks, freq="W-THU")
    return pd.DataFrame({"bull": 40.0, "neutral": 30.0, "bear": 30.0}, index=idx)


def test_merge_appends_newer_weeks_and_checks_overlap():
    hist = _hist()
    rows = [(f"{(dt.date(2026, 12, 16) - dt.timedelta(days=7 * k)):%b} {(dt.date(2026, 12, 16) - dt.timedelta(days=7 * k)).day}",
             40.0, 30.0, 30.0) for k in range(22)]                      # Dec 16 往前 22 周，含 Sep 9（= Excel 的 09-10）
    page = external.parse_aaii_page(_page(rows), dt.date(2026, 12, 20))
    df, detail = external.merge_aaii(hist, page)
    assert df.index[-1].date().isoformat() == "2026-12-17" and df.index.is_monotonic_increasing
    assert len(df) == len(hist) + 14                                   # 09-17 … 12-17
    assert "Excel 到 2026-09-10" in detail and "重叠" in detail and "网页补 14 周到 2026-12-17" in detail
    assert "偏大" not in detail
    page.loc[page.index[0], "bear"] = 35.0                              # 重叠周对不上 → 日志提示核对
    page.loc[page.index[0], "bull"] = 35.0
    _, detail = external.merge_aaii(hist, page)
    assert "偏大" in detail


def test_merge_page_only_and_hist_only():
    page = external.parse_aaii_page(_page(DEC), dt.date(2026, 12, 20))
    df, detail = external.merge_aaii(None, page)
    assert len(df) == 4 and "只有网页" in detail
    hist = _hist()
    df, detail = external.merge_aaii(hist, None)
    assert df is hist and "Excel 到" in detail


def test_fetch_aaii_falls_back_and_logs(monkeypatch):
    page = external.parse_aaii_page(_page(DEC), dt.date(2026, 12, 20))
    monkeypatch.setattr(external, "_aaii_excel", lambda: (_ for _ in ()).throw(ValueError("返回的不是 Excel 文件")))
    monkeypatch.setattr(external, "_aaii_page", lambda: page)
    log = sources.FetchLog()
    df = external.fetch_aaii(log)
    e = log.entries[-1]
    assert df is not None and e["ok"] and e["last_date"] == "2026-12-17" and "不是 Excel" in e["detail"]

    monkeypatch.setattr(external, "_aaii_page", lambda: (_ for _ in ()).throw(RuntimeError("GET failed")))
    log = sources.FetchLog()
    assert external.fetch_aaii(log) is None and not log.entries[-1]["ok"]
    assert "Excel" in log.entries[-1]["detail"] and "网页" in log.entries[-1]["detail"]


def test_indicators_use_page_weeks():
    from test_synthetic import synth
    from monitor.indicators import compute
    base = synth()
    asof = base.prices["^GSPC"].index[-1]
    page = external.parse_aaii_page(_page(DEC), dt.date(2026, 12, 20))
    page.index = page.index - (page.index[-1] - asof)                  # 挪到合成数据的日期上
    hist = _hist(end=str((page.index[0] - pd.Timedelta(days=70)).date()))
    df, _ = external.merge_aaii(hist, page)
    data = Data(base.fred, base.cboe, base.prices, base.constituents, aaii=df, pcr=base.pcr, cape=base.cape,
                factset=base.factset, margin=base.margin, etf=base.etf)
    ind, extra = compute(data, asof)
    assert round(ind["s_aaii_spread"]["value"], 1) == 1.1 and ind["b_aaii_bear"]["value"] == 40.2

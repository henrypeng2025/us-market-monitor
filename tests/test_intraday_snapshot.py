"""盘中快照的计算检查（假数据，不联网）。"""
import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import intraday_snapshot as S  # noqa: E402

D = dt.date(2026, 12, 8)


def minute_bars(n=135, start=7235.0):
    idx = pd.date_range("2026-12-08 09:30", periods=n, freq="1min", tz="America/New_York")
    close = start + np.concatenate([np.linspace(0, 26, 15), np.linspace(26, -5, n - 15)])
    return pd.DataFrame({"Open": close - 0.5, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 0}, index=idx)


def test_opening_range_and_breakout():
    m = S.to_et_index(minute_bars())
    r = S.opening_range(m, D)
    assert r["ok"] and r["open_bar"] == "09:30" and r["last_bar"] == "11:44"
    assert r["or30"]["complete"] and r["or60"]["complete"]
    assert abs(r["or30"]["high"] - (7235 + 26 + 1)) < 1e-6 and r["or30"]["high_time"] == "09:44"
    # 60 分钟区间低点在 10:29；之后继续走低 → 向下跌破
    assert r["after_or60"]["broke_down"] and not r["after_or60"]["broke_up"]
    assert r["or60"]["now_vs"] == "下方"


def test_opening_range_incomplete_before_1030():
    r = S.opening_range(S.to_et_index(minute_bars(n=40)), D)
    assert r["or30"]["complete"] and not r["or60"]["complete"] and "after_or60" not in r


def test_no_bars_today():
    r = S.opening_range(S.to_et_index(minute_bars()), dt.date(2026, 12, 9))
    assert not r["ok"]


def daily(prev, last, vol=1000.0, today=True):
    dates = pd.to_datetime(["2026-12-04", "2026-12-07"] + (["2026-12-08"] if today else []))
    closes = [prev * 0.99, prev] + ([last] if today else [])
    return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": [vol] * len(dates)}, index=dates)


def test_day_change_requires_today_bar():
    assert S.day_change(daily(100, 101, today=False), D) is None
    c = S.day_change(daily(100, 101), D)
    assert abs(c["pct"] - 1.0) < 1e-9 and c["prev_date"] == "2026-12-07"


def test_missing_previous_day():
    """2026-12-23 Yahoo 漏了 12-22：前收改用管线存下的收盘，没有就不给涨跌，不拿更早的收盘充数。"""
    want = dt.date(2026, 12, 7)
    assert S.previous_session(D) == want and S.previous_session(dt.date(2026, 12, 28)) == dt.date(2026, 12, 24)
    full = daily(100, 101)
    gap = full.drop(full.index[1])                                 # 只剩 12-04 和今天
    assert S.day_change(full, D, want) == S.day_change(full, D)    # 没缺时和以前一样
    c = S.day_change(gap, D, want, {"2026-12-04": 99.0, "2026-12-07": 100.0})
    assert abs(c["pct"] - 1.0) < 1e-9 and c["prev_date"] == "2026-12-07" and c["prev_filled"]
    c = S.day_change(gap, D, want, {"2026-12-04": 198.0 / 2 * 1.01, "2026-12-07": 101.0})   # 期间除息，口径差 1%
    assert abs(c["prev_close"] - 100.0) < 1e-9
    for known in (None, {}, {"2026-12-07": 100.0}, {"2026-12-04": 198.0, "2026-12-07": 200.0}):
        c = S.day_change(gap, D, want, known)
        assert c["ok"] is False and "2026-12-07" in c["reason"] and "pct" not in c and c["last"] == 101
    rows = {r["item"]: r["reading"] for r in S.confirmations(0.5, {}, {"^TNX": {"ok": False, "last": 4.9}, "DX-Y.NYB": {"ok": False, "last": 101.0},
                                                                       "^VIX": {"ok": False, "last": 15.0}})}
    assert rows == {"10 年美债收益率": "4.900%（较前收未获取）", "美元指数": "101.00（较前收未获取）"}


def test_breadth_and_confirmations():
    ch = {"A": S.day_change(daily(100, 101, 300), D), "B": S.day_change(daily(100, 99, 100), D),
          "C": S.day_change(daily(100, 98, 100), D), "D": S.day_change(daily(100, 100, 50), D)}
    br = S.breadth(ch, 5)
    assert (br["advancers"], br["decliners"], br["unchanged"]) == (1, 2, 1)
    assert abs(br["up_volume_share"] - 60.0) < 1e-9
    q = {"RSP": {"pct": -0.5, "last": 1, "prev_close": 1}, "^VIX": {"pct": -2.0, "last": 22.5, "prev_close": 23.0},
         "^VIX3M": {"last": 24.0}, "HYG": {"pct": 0.1, "last": 80, "prev_close": 79.9},
         "^TNX": {"last": 4.996, "prev_close": 5.004}}
    rows = {r["item"]: r["verdict"] for r in S.confirmations(-0.13, br, q)}
    assert rows["涨跌家数"] == "同向"            # 指数跌、下跌家数多
    assert rows["上涨成交量占比"] == "背离"      # 指数跌、上涨成交量占 60%
    assert rows["等权标普 RSP 相对标普"] == "同向"
    assert rows["VIX"] == "背离"                # 指数跌、VIX 也跌
    assert rows["高收益债 ETF HYG"] == "背离"
    assert rows["10 年美债收益率"] == "只列数值"


def test_render_rejects_old_snapshot():
    s = {"source": "Yahoo", "generated_et": "2026-12-07 11:30", "generated_utc": "x", "et_date": "2026-12-07"}
    txt = S.render(s, dt.datetime(2026, 12, 8, 11, 46, tzinfo=S.ET), 60)
    assert "不可用" in txt


def _latest(slot, started_et, complete=True):
    return {"asof": "2026-12-07", "run": {"slot": slot, "started_et": started_et, "complete": complete}}


def test_gate_waits_until_midday_pipeline_done():
    at = lambda h, m: dt.datetime(2026, 12, 8, h, m, tzinfo=S.ET)  # noqa: E731
    # 今天中午那次还没跑（上一次是前一晚）：管线随时可能启动 → 等
    assert S.pipeline_would_run(_latest("evening", "2026-12-07 17:30"), at(11, 0))
    # 中午那次已完整跑完：到傍晚之前不会再跑 → 可以取数
    assert S.pipeline_would_run(_latest("midday", "2026-12-08 11:12"), at(11, 30)) is None
    # 中午那次不完整：40 分钟内不会重跑 → 可以；快到 40 分钟 → 等
    assert S.pipeline_would_run(_latest("midday", "2026-12-08 11:10", False), at(11, 20)) is None
    assert S.pipeline_would_run(_latest("midday", "2026-12-08 11:10", False), at(11, 46))


def test_loop_plan():
    at = lambda h, m: dt.datetime(2026, 12, 9, h, m, tzinfo=S.ET)  # noqa: E731
    assert S.plan(at(10, 28), None) == ("sleep", at(10, 40))          # 早启动：等到 10:40
    assert S.plan(at(10, 40), None) == ("take", None)
    assert S.plan(at(10, 41), at(10, 40)) == ("sleep", at(11, 0))
    assert S.plan(at(11, 20), at(10, 40)) == ("take", None)           # 11:15 那次还没取
    assert S.plan(at(11, 41), at(11, 40)) == ("done", None)           # 时刻表取完
    assert S.plan(at(11, 46), None) == ("take", None)                 # 晚启动、今天还没取过
    assert S.plan(at(11, 46), at(11, 41)) == ("done", None)           # 别的运行刚取过
    assert S.plan(at(12, 6), None) == ("done", None)                  # 过了 11:52
    assert S.plan(dt.datetime(2026, 12, 12, 11, 0, tzinfo=S.ET), None) == ("done", None)  # 周六

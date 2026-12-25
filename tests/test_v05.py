"""规则 v0.5：熊市的另一条入口（E2）和出口（XC）、修断两条、仓位上限表、R5 并入管线、标签改名、版本衔接。

和回测第 7 次运行（XC+E2 加修断）的逐日对照不在这里：回测代码在 backtest 分支。2026-12-25 用 400 段随机行情、
60 万个交易日对过，市场状态和仓位上限没有一天不同。
"""
import json

import pandas as pd
import pytest

from monitor import judge, r5, run, sources
from monitor.position import tier_of
from monitor.state import BEAR, BEAR_ALT, describe, run_market_state


def _day(i, mid=55, close=110.0, sma=100.0, slope=1.0, a200=60.0, dd=5.0, **kw):
    d = {"date": f"d{i:03d}", "mid": mid, "mid_cov": 100, "top": 40.0, "top_cov": 90, "bottom": 10.0, "bottom_cov": 100,
         "level_rule": "L1", "close": close, "sma200": sma, "slope": slope, "above200": a200, "hy3m_chg": -10.0,
         "spx_dd": dd}
    d.update(kw)
    return d


def _bull(n=20):
    return [_day(i, 70, dd=0.0) for i in range(n)]


def _states(out):
    return [d["market_state"] for d in out]


def test_bear_alt_entry_takes_two_days_from_bull():
    days = _bull() + [_day(20, 55, close=80, dd=21.0), _day(21, 55, close=79, dd=22.0)]
    out = run_market_state(days)
    assert _states(out)[19:] == ["牛市", "趋势转换", "熊市"]
    assert "满 20%" in out[20]["state_event"] and "另一条入口" in out[21]["state_event"]
    assert out[21]["bear_low"] == 79
    # 跌满 20% 但还在 200 日线之上，或者没跌满，都不算
    assert _states(run_market_state(_bull() + [_day(20, 55, close=101, dd=21.0)]))[-1] == "牛市"
    assert _states(run_market_state(_bull() + [_day(20, 55, close=80, dd=19.99)]))[-1] == "牛市"
    assert _states(run_market_state(_bull() + [_day(20, 55, close=80, dd=None)]))[-1] == "牛市"      # 缺数据不算成立


def test_xc_exit_and_minimum_bear_days():
    enter = _bull() + [_day(20, 55, close=80, dd=21.0), _day(21, 55, close=80, dd=21.0)]
    # 判熊后马上站回 200 日线、中期趋势一直不低于 50：满 20 个交易日之前不看出熊信号
    out = run_market_state(enter + [_day(22 + i, 55, close=105, dd=8.0) for i in range(20)])
    assert out[40]["market_state"] == "熊市" and out[40]["state_days"] == 20
    assert out[41]["market_state"] == "趋势转换" and "不低于 50" in out[41]["state_event"]
    # 底部形成到 60 在头 20 天里同样不算
    out = run_market_state(enter + [_day(22 + i, 45, close=80, dd=21.0, bottom=70.0) for i in range(20)])
    assert out[40]["market_state"] == "熊市" and out[41]["market_state"] == "趋势转换"
    # 中期趋势有一天低于 50，或收在 200 日线之下，XC 都不成立
    tail = [_day(22 + i, 55, close=105, dd=8.0) for i in range(19)]
    assert _states(run_market_state(enter + tail + [_day(41, 49.9, close=105, dd=8.0)]))[-1] == "熊市"
    assert _states(run_market_state(enter + tail + [_day(41, 55, close=99, dd=12.0)]))[-1] == "熊市"


def test_lock_after_bear():
    enter = _bull() + [_day(20, 55, close=80, dd=21.0), _day(21, 55, close=78, dd=23.0)]
    bear = [_day(22 + i, 45, close=80, dd=21.0) for i in range(19)]
    end = [_day(41, 45, close=82, dd=20.5, bottom=65.0)]                       # 熊市结束，最低收盘 78
    out = run_market_state(enter + bear + end + [_day(42 + i, 45, close=79, dd=22.0) for i in range(5)])
    assert _states(out)[41:] == ["趋势转换"] * 6                                # 仍跌满 20%，但没跌破 78：锁着
    assert out[-1]["bear_lock"] == 78 and out[-1]["bear_low"] is None
    assert any("修断" in c["cond"] for c in out[-1]["state_checks"][BEAR_ALT])
    assert any("修断" in c["cond"] for c in out[-1]["state_checks"][BEAR])
    assert "78.00" in describe(out[-1], None)["explain"]
    # 跌破 78 当天解锁并重新判熊
    out = run_market_state(enter + bear + end + [_day(42, 45, close=77.9, dd=23.1)])
    assert out[-1]["market_state"] == "熊市" and out[-1]["bear_lock"] is None and out[-1]["bear_low"] == 77.9
    # 创 52 周收盘新高也解锁
    out = run_market_state(enter + bear + end + [_day(42, 45, close=120, dd=0.0)])
    assert out[-1]["bear_lock"] is None


@pytest.mark.parametrize("cut", [21, 22, 30, 41, 42, 44])
def test_seed_keeps_bear_memory(cut):
    """每天的运行只重算近半年，窗口之前的最低收盘和锁要靠历史表带过来。"""
    days = (_bull() + [_day(20, 55, close=80, dd=21.0), _day(21, 55, close=78, dd=23.0)]
            + [_day(22 + i, 45, close=80, dd=21.0) for i in range(19)] + [_day(41, 45, close=82, dd=20.5, bottom=65.0)]
            + [_day(42 + i, 45, close=79, dd=22.0) for i in range(4)] + [_day(46, 45, close=77, dd=24.0)])
    ref = run_market_state([dict(d) for d in days])
    p = ref[cut - 1]
    seed = {"state": p["market_state"], "since": p["state_since"], "days": p["state_days"], "prev": p["state_prev"],
            "mids": [d["mid"] for d in days[:cut]], "bear_low": p["bear_low"], "bear_lock": p["bear_lock"]}
    tail = run_market_state([dict(d) for d in days[cut:]], seed)
    keys = ("market_state", "state_days", "state_since", "bear_low", "bear_lock")
    assert [[d[k] for k in keys] for d in tail] == [[d[k] for k in keys] for d in ref[cut:]]
    assert ref[-1]["market_state"] == "熊市"


def test_cap_table_is_what_the_user_set():
    lv = ("L1", "L2", "L3", "L4", "L5")
    want = {"牛市": [110, 110, 100, 60, 40], "震荡": [100, 100, 80, 60, 40], "未定": [100, 100, 80, 60, 40],
            "趋势转换": [80, 80, 80, 60, 40], "熊市": [60, 60, 60, 60, 40]}
    for st, caps in want.items():
        assert [tier_of(x, st)[1] for x in lv] == caps, st


def _old_latest(tmp_path, **kw):
    d = {"rules_version": "v0.4", "asof": "2026-12-24", "extra": {}, "run": {},
         "indicators": {"s_aaii_spread": {"score": 40.0, "value": 1.1, "data_date": "2026-12-24", "source": "AAII 情绪调查"}}}
    d.update(kw)
    (tmp_path / "latest.json").write_text(json.dumps(d, ensure_ascii=False))


def test_guards_still_work_across_v04_and_v05(tmp_path, monkeypatch):
    """换到 v0.5 后的第一次运行，数据变差时照样保留上一次的结果，照样沿用非核心指标。"""
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.delenv("FORCE_WRITE", raising=False)
    monkeypatch.delenv("NO_CARRY", raising=False)
    _old_latest(tmp_path)
    now = run.now_utc()
    assert run.keep_previous_if_worse(now, sources.FetchLog(), pd.Timestamp("2026-12-23"), {}) is True
    assert run.carry_over_previous(pd.Timestamp("2026-12-24"), {}, {}, sources.FetchLog()) == ["s_aaii_spread"]
    _old_latest(tmp_path, rules_version="v0.3")
    assert run.keep_previous_if_worse(now, sources.FetchLog(), pd.Timestamp("2026-12-23"), {}) is False


def test_r5_error_never_breaks_the_run(tmp_path):
    res, on = r5.section(tmp_path, {"asof": "2026-12-24"})                       # 没有历史表
    assert res["status"] == "无法判断" and on == {} and "无法判断" in res["text"]


def test_label_rename_is_not_an_event():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import highlight_check as h
    base = {"level_rule": "L2", "market_state": "趋势转换"}
    a, b = dict(base, date="2026-12-24"), dict(base, date="2026-12-28")
    new = {"top_risk": {"label": judge.TOP_LABEL_TRIGGER}}
    assert h.day_events(a, b, {}, {"top_risk": {"label": "顶部预警"}}, new) == []
    assert [e["title"] for e in h.day_events(a, b, {}, {"top_risk": {"label": ""}}, new)] == ["顶部标签变化：无 → 触发信号偏高"]

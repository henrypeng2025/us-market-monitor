"""第十组：熊市新入口、新出口和新仓位表的单元测试（不需要 Norgate）。"""
from __future__ import annotations

import monitor.state as mstate
from backtest import recombine as rc


def _day(i, mid, close, sma, slope, above, dd=0.0, bottom=30.0, hy=-10.0):
    return {"date": f"2020-01-{i:04d}", "mid": mid, "mid_cov": 100.0, "top": 40.0, "top_cov": 100.0,
            "bottom": bottom, "bottom_cov": 100.0, "level_rule": "L1", "close": close, "sma200": sma,
            "slope": slope, "above200": above, "hy3m_chg": hy, "spx_dd": dd}


def _run(days, sch):
    with rc.patched(sch):
        out = mstate.run_market_state([dict(d) for d in days])
    return [d["market_state"] for d in out]


def _bull_then_below(n_below=30):
    days = [_day(i, 70, 110, 100, 1.0, 70) for i in range(30)]                       # 先进入牛市
    days += [_day(30 + i, 55, 90, 100, -0.5, 60, dd=10) for i in range(n_below)]     # 收在下降的 200 日线之下，宽度还不差
    return days


def test_current_rules_stay_bull_when_breadth_ok():
    st = _run(_bull_then_below(), rc.Scheme())
    assert st[25] == "牛市" and st[-1] == "牛市"          # 现行入口要宽度 < 40%，所以一直不判熊


def test_e1_enters_bear_after_20_days_below_falling_200():
    st = _run(_bull_then_below(), rc.Scheme(bear_entry="E1"))
    first = st.index("熊市")
    assert st[first - 1] == "趋势转换" and first == 30 + 20      # 第 20 天成立 → 当天转换，第二天判熊


def test_e2_enters_bear_on_20pct_drawdown_below_200():
    days = [_day(i, 70, 110, 100, 1.0, 70) for i in range(30)]
    days += [_day(30, 55, 95, 100, 0.5, 60, dd=12), _day(31, 55, 85, 100, 0.5, 60, dd=21),
             _day(32, 55, 85, 100, 0.5, 60, dd=21)]
    st = _run(days, rc.Scheme(bear_entry="E2"))
    assert st[30] == "牛市" and st[31] == "趋势转换" and st[32] == "熊市"


def _bear_then_recover(exit_code):
    days = [_day(i, 30, 80, 100, -1.0, 20, dd=25, hy=50) for i in range(25)]        # 现行入口全部满足 → 熊市
    days += [_day(25 + i, 55, 105, 100, 0.3, 50, dd=5) for i in range(25)]           # 收在上升的 200 日线之上，中期趋势 55
    return _run(days, rc.Scheme(bear_exit=exit_code))


def test_current_bear_never_exits_without_bottom_signal():
    st = _bear_then_recover("A")
    assert st[24] == "熊市" and st[-1] == "熊市"


def test_xb_and_xc_exit_bear_when_trend_recovers():
    for code in ("B", "C2"):
        st = _bear_then_recover(code)
        assert st[24] == "熊市" and "熊市" not in st[-3:], code


def test_new_entries_and_exits_do_not_flip_flop():
    st = _run(_bull_then_below(60) + [_day(90 + i, 60, 110, 100, 0.5, 60) for i in range(40)],
              rc.Scheme(bear_entry="E1", bear_exit="B"))
    changes = sum(1 for a, b in zip(st, st[1:]) if a != b)
    assert changes <= 5


def test_patches_restored():
    before = (mstate.entry_checks, mstate.exit_signal)
    _run(_bull_then_below(), rc.Scheme(bear_entry="E1", bear_exit="C2"))
    assert (mstate.entry_checks, mstate.exit_signal) == before


def test_new_table():
    t = rc.NEW_TABLE_20261208
    assert [rc.table_cap(f"L{i}", "牛市", t) for i in range(1, 6)] == [110, 110, 100, 60, 40]
    assert [rc.table_cap(f"L{i}", "震荡", t) for i in range(1, 6)] == [100, 100, 80, 60, 40]
    assert [rc.table_cap(f"L{i}", "趋势转换", t) for i in range(1, 6)] == [80, 80, 80, 60, 40]
    assert [rc.table_cap(f"L{i}", "熊市", t) for i in range(1, 6)] == [60, 60, 60, 60, 40]
    assert rc.table_cap("L2", "未定", t) == 100 and rc.table_cap(None, "牛市", t) == 100

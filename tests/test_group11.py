"""第十一组：修断（熊市至少 20 个交易日；结束后创新高前只有跌破前低才重新判熊）的单元测试（不需要 Norgate）。"""
from __future__ import annotations

import numpy as np
import pandas as pd

import monitor.state as mstate
from backtest import group11 as G11
from backtest import recombine as rc


def _day(i, mid, close, sma, slope, above, dd=10.0, bottom=30.0, hy=50.0):
    return {"date": f"2020-01-{i:04d}", "mid": mid, "mid_cov": 100.0, "top": 40.0, "top_cov": 100.0,
            "bottom": bottom, "bottom_cov": 100.0, "level_rule": "L1", "close": close, "sma200": sma,
            "slope": slope, "above200": above, "hy3m_chg": hy, "spx_dd": dd}


def _run(days, sch):
    with rc.patched(sch):
        out = mstate.run_market_state([dict(d) for d in days])
    return [d["market_state"] for d in out]


def _stale(i, close=85.0, bottom=65.0, dd=25.0):
    """现行熊市入口仍然全部满足（中期趋势低、200 日线下、宽度差、信用利差扩大），底部信号亮着。"""
    return _day(i, 30, close, 100, -1.0, 20, dd=dd, bottom=bottom)


def _flip_days(n_stale=40):
    days = [_day(i, 30, 80, 100, -1.0, 20, dd=25) for i in range(25)]      # 第 19 天现行入口全部满足 → 熊市
    days += [_stale(25 + i) for i in range(n_stale)]                          # 底部 ≥ 60，入口条件还都成立
    return days


def _breaks(st):
    """熊市中间夹着一天别的状态、第二天又是熊市的次数。"""
    return sum(1 for a, b, c in zip(st, st[1:], st[2:]) if a == "熊市" and b != "熊市" and c == "熊市")


def test_current_rules_flip_every_other_day():
    st = _run(_flip_days(), rc.Scheme())
    assert _breaks(st) >= 10                     # 第 6 次运行发现的毛病


def test_fix_keeps_bear_20_days_then_stays_out():
    st = _run(_flip_days(), rc.Scheme(bear_fix=True))
    first = st.index("熊市")
    run = 0
    while st[first + run] == "熊市":
        run += 1
    assert run == rc.MIN_BEAR_DAYS               # 满 20 个交易日才看底部信号
    assert "熊市" not in st[first + run:]         # 入口条件还成立，但没跌破前低、没创新高，不再判熊
    assert _breaks(st) == 0


def test_fix_reenters_on_new_low():
    days = _flip_days() + [_stale(65 + i, close=75, bottom=30) for i in range(5)]   # 收盘 75 跌破那段熊市的最低 80
    st = _run(days, rc.Scheme(bear_fix=True))
    assert st[64] != "熊市" and st[65] == "熊市"


def test_fix_released_by_new_high():
    days = _flip_days() + [_stale(65, close=90, bottom=30, dd=0.0)]               # 创 52 周收盘新高，锁解开
    days += [_stale(66 + i, close=85, bottom=30) for i in range(5)]
    st = _run(days, rc.Scheme(bear_fix=True))
    assert "熊市" not in st[45:65] and "熊市" in st[65:]


def test_lock_includes_exit_day_close():
    days = [_day(i, 30, 80, 100, -1.0, 20, dd=25) for i in range(25)]
    days += [_stale(25 + i, close=82, bottom=30) for i in range(20)]
    days += [_stale(45, close=70, bottom=65)]                                       # 底部信号在创新低那天出现 → 退出
    days += [_stale(46 + i, close=75, bottom=30) for i in range(5)]                 # 75 低于此前的 80，但不低于退出那天的 70
    st = _run(days, rc.Scheme(bear_fix=True))
    assert st[44] == "熊市" and st[45] == "趋势转换" and "熊市" not in st[46:]


def test_xc_e2_fix_no_flip():
    days = [_day(i, 70, 110, 100, 1.0, 70, dd=0.0, hy=-10) for i in range(30)]               # 牛市
    days += [_day(30 + i, 40, 80, 100, -0.5, 45, dd=25, hy=-10) for i in range(25)]         # E2：跌 20% 以上、200 日线下
    days += [_day(55 + i, 40, 85, 100, -0.5, 45, dd=22, bottom=65, hy=-10) for i in range(40)]
    st = _run(days, rc.Scheme(bear_exit="C2", bear_entry="E2", bear_fix=True))
    unfixed = _run(days, rc.Scheme(bear_exit="C2", bear_entry="E2"))
    assert _breaks(unfixed) >= 5 and _breaks(st) == 0
    first = st.index("熊市")
    end = first + st[first:].index("趋势转换")
    assert st[end - 1] == "熊市" and end - first >= rc.MIN_BEAR_DAYS and end == 55   # 底部信号第一天亮就退出
    assert "熊市" not in st[end:]                 # E2 的条件还成立，但没跌破前低、没创新高，不再判熊


def test_default_scheme_untouched_and_patches_restored():
    before = (mstate.entry_checks, mstate.exit_signal)
    a = _run(_flip_days(), rc.Scheme())
    with rc.patched(rc.Scheme()):
        assert (mstate.entry_checks, mstate.exit_signal) == before
    _run(_flip_days(), rc.Scheme(bear_exit="C2", bear_entry="E2", bear_fix=True))
    assert (mstate.entry_checks, mstate.exit_signal) == before
    assert a == _run(_flip_days(), rc.Scheme())


def _series(states, closes, dds):
    idx = pd.bdate_range("2010-01-04", periods=len(states))
    return (pd.Series(states, index=idx), pd.Series(closes, index=idx, dtype=float),
            pd.Series(dds, index=idx, dtype=float))


def test_fix_checks_counts():
    B, T = "熊市", "趋势转换"
    # 熊 25 天（最低 80）→ 退出一天 → 没跌破、没新高又判熊 10 天 → 退出 → 跌破前低后判熊 25 天
    states = [B] * 25 + [T] + [B] * 10 + [T] * 3 + [B] * 25 + [T]
    closes = [80.0] * 25 + [85] + [85] * 10 + [85, 70, 70] + [70] * 25 + [72]
    st, px, dd = _series(states, closes, [0.2] * len(states))
    fx = G11.fix_checks(st, px, dd)
    assert fx["one_day_breaks"] == 1 and fx["bad_reentries"] == 1 and fx["short_bears"] == 1
    assert fx["reentry_next_day_all"] == 1


def test_fix_checks_new_high_is_legit():
    B, T = "熊市", "牛市"
    states = [B] * 25 + [T] * 5 + [B] * 25
    dds = [0.2] * 25 + [0.1, 0.0, 0.05, 0.1, 0.2] + [0.2] * 25
    st, px, dd = _series(states, [80.0] * 25 + [100] * 5 + [90] * 25, dds)
    fx = G11.fix_checks(st, px, dd)
    assert fx["bad_reentries"] == 0 and fx["one_day_breaks"] == 0 and fx["short_bears"] == 0


def test_segments():
    st = pd.Series(["牛市"] * 10 + ["趋势转换"] * 2 + ["熊市"] * 30 + ["牛市"] * 20,
                   index=pd.bdate_range("2010-01-04", periods=62))
    seg = G11.segments(st)
    assert seg["牛市"] == {"segments": 2, "avg_days": 15.0} and seg["熊市"]["avg_days"] == 30.0
    assert seg["全部"]["segments"] == 4 and np.isclose(seg["全部"]["avg_days"], 15.5)

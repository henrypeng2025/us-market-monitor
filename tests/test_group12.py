"""第十二组：三处"连续 20 个交易日"换写法、卡点诊断的单元测试（不需要 Norgate）。"""
from __future__ import annotations

import pandas as pd

import monitor.state as mstate
from backtest import group12 as G12
from backtest import recombine as rc


def _day(i, mid, close, sma, slope, above, dd=10.0, bottom=30.0, hy=50.0):
    return {"date": f"2020-01-{i:04d}", "mid": mid, "mid_cov": 100.0, "top": 40.0, "top_cov": 100.0,
            "bottom": bottom, "bottom_cov": 100.0, "level_rule": "L1", "close": close, "sma200": sma,
            "slope": slope, "above200": above, "hy3m_chg": hy, "spx_dd": dd}


def _bull(i, mid=70.0):
    return _day(i, mid, 110, 100, 1.0, 70, dd=0.0, hy=-10)


def _path():
    """牛市 → 跌（现行熊市入口，跌幅不到 20%，不触发 E2）→ 回升（XC 出口）→ 再走牛。"""
    days = [_bull(i) for i in range(30)]
    days += [_day(30 + i, 30, 92, 100, -0.5, 30, dd=12) for i in range(40)]
    days += [_day(70 + i, 55, 105, 100, 0.2, 50, dd=5) for i in range(40)]
    days += [_bull(110 + i) for i in range(40)]
    return days


def _run_days(days, sch):
    with rc.patched(sch):
        return mstate.run_market_state([dict(d) for d in days])


def _states(days, sch):
    return [d["market_state"] for d in _run_days(days, sch)]


def _df(days, sch):
    out = _run_days(days, sch)
    idx = pd.bdate_range("2010-01-04", periods=len(out))
    return pd.DataFrame({"market_state": [d["market_state"] for d in out],
                         "state_event": [d["state_event"] for d in out],
                         "state_checks": [rc._compact_checks(d.get("state_checks")) for d in out]}, index=idx)


def test_window_ok():
    assert rc.window_ok([60.0] * 20, 60, True) and not rc.window_ok([60.0] * 19 + [59.9], 60, True)
    assert not rc.window_ok([70.0] * 19, 60, True)                                   # 不满 20 天
    assert rc.window_ok([70.0] * 10, 60, True, ("run", 10))
    k = ("kofn", 20, 17, 5)
    assert rc.window_ok([70.0] * 17 + [56.0] * 3, 60, True, k)
    assert not rc.window_ok([70.0] * 16 + [56.0] * 4, 60, True, k)                  # 只有 16 天满足
    assert not rc.window_ok([70.0] * 19 + [54.0], 60, True, k)                      # 有一天离门槛超过 5 分
    assert rc.window_ok([30.0] * 18 + [39.0] * 2, 35, False, k)                     # 熊市一侧：不高于 35，其余不高于 40
    assert not rc.window_ok([30.0] * 19 + [41.0], 35, False, k)


def test_explicit_20_is_identical():
    days = _path()
    a = _states(days, G12.scheme("W20"))
    b = _states(days, G12.scheme("W20", window=G12.EXPLICIT20))
    assert a == b
    assert a[19] == "牛市" and a[30] == "趋势转换" and a[49] == "熊市" and a[89] == "趋势转换"


def test_shorter_window_enters_earlier():
    days = _path()
    w20, w10, a10 = (_states(days, G12.scheme(c)) for c in ("W20", "W10", "A10"))
    assert w20.index("牛市") == 19 and w10.index("牛市") == 9 and a10.index("牛市") == 19     # A10 不改牛市入口
    assert w20.index("熊市") == 49 and w10.index("熊市") == 39 and a10.index("熊市") == 39
    # W10 的 XC 出口：回升第 10 天（第 79 天）就满足，熊市也已满 20 天
    assert w10[78] == "熊市" and w10[79] == "趋势转换"
    # A10 的 XC 出口仍是 20 天：回升第 20 天（第 89 天）
    assert a10[88] == "熊市" and a10[89] == "趋势转换"


def test_k17_tolerates_one_dip():
    days = [_bull(i, mid=58.0 if i == 10 else 70.0) for i in range(40)]
    w20 = _states(days, G12.scheme("W20"))
    k17 = _states(days, G12.scheme("K17"))
    assert w20.index("牛市") == 30                 # 第 10 天跌到 58，连续 20 天要从第 11 天重新数
    assert k17.index("牛市") == 19                 # 20 天里 19 天满足，那一天离 60 不到 5 分
    days2 = [_bull(i, mid=50.0 if i == 10 else 70.0) for i in range(40)]
    assert _states(days2, G12.scheme("K17")).index("牛市") == 30     # 离门槛超过 5 分，不能放过


def test_patches_restored():
    before = (mstate.entry_checks, mstate.exit_signal, mstate.R)
    for code in ("W15", "K17", "A10"):
        _states(_path(), G12.scheme(code))
    assert (mstate.entry_checks, mstate.exit_signal, mstate.R) == before


def test_binding_mid_trend_last():
    df = _df(_path(), G12.scheme("W20"))
    b = G12.bindings(df)
    bear = [x for x in b if x["state"] == "熊市"]
    bull = [x for x in b if x["state"] == "牛市"]
    assert bear[0]["last"] == ["中期趋势"]           # 200 日线早就在下降，等的是中期趋势满 20 天
    assert bull[0]["last"] == ["中期趋势"]


def test_binding_slope_last():
    days = [_bull(i) for i in range(30)]
    days += [_day(30 + i, 30, 92, 100, 0.3, 30, dd=12) for i in range(30)]     # 200 日线还在上升
    days += [_day(60 + i, 30, 92, 100, -0.2, 30, dd=12) for i in range(10)]    # 第 60 天 200 日线转为下降
    df = _df(days, G12.scheme("W20"))
    st = df["market_state"].tolist()
    assert st.index("熊市") == 60
    bear = [x for x in G12.bindings(df) if x["state"] == "熊市"]
    assert bear[0]["last"] == ["200 日线下降"]
    assert G12.binding_counts(G12.bindings(df))["熊市"] == {"entries": 1, "counts": {"200 日线下降": 1}}


def test_binding_e2():
    days = [_bull(i) for i in range(30)]
    days += [_day(30 + i, 40, 80, 100, -0.5, 45, dd=25, hy=-10) for i in range(25)]    # E2：跌 20% 以上、200 日线下
    df = _df(days, G12.scheme("W20"))
    bear = [x for x in G12.bindings(df) if x["state"] == "熊市"]
    assert bear and bear[0]["last"] == [G12.E2_LABEL]


def test_bull_stats():
    idx = pd.bdate_range("2010-01-04", periods=300)
    st = pd.Series(["趋势转换"] * 260 + ["牛市"] * 10 + ["趋势转换"] * 5 + ["牛市"] * 25, index=idx)
    px = pd.Series([100.0] * 260 + [110.0] * 40, index=idx)
    s = G12.bull_stats(st, px)
    assert s["bull_segments"] == 2 and s["short_bulls"] == 1       # 最后一段没结束，不算
    assert s["bull_rise_from_low_median_pct"] == 10.0

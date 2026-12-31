"""第十四组：价格等级、逐次统计、仓位叠加、五条判定的单元测试（不需要 Norgate）。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backtest import group8 as G8
from backtest import group14 as G14
from backtest import report14


def _s(v, start="2000-01-03"):
    return pd.Series(np.asarray(v, float), index=pd.bdate_range(start, periods=len(v)))


def _ramp(a, b, n):
    return list(np.linspace(a, b, n + 1)[1:])


def _slow_bear():
    """缓涨一年多 → 慢跌 30%（200 日线拐头）→ 涨回新高。"""
    return _s([100.0] + _ramp(100, 130, 299) + _ramp(130, 91, 200) + _ramp(91, 140, 200))


def _crash():
    """缓涨 → 15 天急跌 15%（200 日线还在上升）→ 很快涨回新高。"""
    return _s([100.0] + _ramp(100, 130, 299) + _ramp(130, 110.5, 15) + _ramp(110.5, 135, 40))


def _naive(s, d4=.08, d5=.10, win=20, rel=10):
    """按说明书的文字逐日重写一遍，用来核对程序。"""
    out, lvl = [], 0
    for i in range(len(s)):
        w = s.iloc[:i + 1]
        if len(w) < 200:
            out.append(0)
            continue
        c, hi = w.iloc[-1], w.iloc[-252:].max()
        m50, m200 = w.iloc[-50:].mean(), w.iloc[-200:].mean()
        dd = 1 - c / hi
        last = w.iloc[-(rel + 49):]
        above = len(w) >= rel + 49 and all(w.iloc[j] > w.iloc[j - 49:(j + 1) or None].mean() if j != -1 else c > m50 for j in range(-rel, 0))
        if lvl and (above or dd <= 1e-9):
            lvl = 0
        falling = len(w) >= 200 + win and m200 < w.iloc[-200 - win:-win].mean()
        if c < m50 and c < m200:
            if dd >= d5 - 1e-12 and falling:
                lvl = 5
            elif dd >= d4 - 1e-12:
                lvl = max(lvl, 4)
        out.append(lvl)
        del last
    return out


def test_levels_match_written_definition():
    rng = np.random.default_rng(3)
    s = _s(100 * np.exp(np.cumsum(rng.normal(0.0001, 0.013, 1500))))
    got = G14.price_levels(s)
    assert got.tolist() == _naive(s)
    assert set(got.unique()) == {0, 4, 5}


def test_slow_bear_goes_l4_then_l5_and_never_steps_down():
    s = _slow_bear()
    lv = G14.price_levels(s)
    on = lv[lv > 0]
    assert on.iloc[0] == 4 and 5 in on.values
    i4, i5 = int(np.argmax(lv.values >= 4)), int(np.argmax(lv.values == 5))
    assert i4 < i5
    dd = 1 - s / s.cummax()
    assert dd.iloc[i4] >= 0.08 and dd.iloc[i4 - 1] < 0.0999
    first_off = i5 + int(np.argmax(lv.values[i5:] < 5))
    assert lv.iloc[first_off] == 0                                  # L5 一直保持到解除，不会先退回 L4
    m50 = s.rolling(50).mean()
    assert (s.iloc[first_off - 9:first_off + 1] > m50.iloc[first_off - 9:first_off + 1]).all()   # 连续 10 天在 50 日线上方
    assert lv.iloc[-1] == 0


def test_crash_only_l4():
    lv = G14.price_levels(_crash())
    assert 4 in lv.values and 5 not in lv.values                     # 200 日线还在上升，L5 不亮


def test_no_lookahead():
    s = _slow_bear()
    full = G14.price_levels(s)
    for k in (320, 400, 450, 520, 600):
        assert G14.price_levels(s.iloc[:k]).tolist() == full.iloc[:k].tolist()


def test_bottom_and_stress_flags():
    s = _slow_bear()
    base = G14.price_levels(s)
    i5 = int(np.argmax(base.values == 5))
    b60 = pd.Series(False, index=s.index)
    b60.iloc[i5 + 20] = True
    z = G14.price_levels(s, b60=b60)
    assert z.iloc[i5 + 19] == 5 and z.iloc[i5 + 20] == 0              # 底部形成到 60 那天解除
    i4 = int(np.argmax(base.values >= 4))
    st = pd.Series(False, index=s.index)
    st.iloc[i4 + 1] = True
    c = G14.price_levels(s, stress=st)
    assert c.iloc[i4] == 4 and c.iloc[i4 + 1] == 5                    # 原来的等级到 L4：升 L5，之后保持
    st2 = pd.Series(False, index=s.index)
    st2.iloc[i4 - 5] = True
    assert G14.price_levels(s, stress=st2).iloc[i4 - 5] == 0          # L4 没亮时不起作用


def test_episode_stats():
    s = _slow_bear()
    eps = G8.find_episodes(s)
    rows = G14.episode_rows(eps, G14.price_levels(s), s)
    assert len(rows) == 1 and rows[0]["deep"]
    q4, q5 = rows[0]["l4"], rows[0]["l5"]
    assert q4["date"] < q5["date"] and 0.08 <= q4["at"] < 0.10 and q5["at"] >= 0.10
    assert abs(q4["further"] - (1 - 91 / s[q4["date"]])) < 1e-9
    st = G14.event_stats(rows)
    assert st["base_pct"] == 100.0 and st["l4"]["fired"] == 1 and st["l5"]["deep_early"] == 1
    assert st["l5"]["p_further5_pct"] == 100.0 and st["l4_only"] == {"n": 0, "deep": 0}
    assert G14.event_stats(rows, "2010-01-01")["episodes"] == 0


def test_late_l5_not_counted_as_early():
    r = {"start": pd.Timestamp("2000-01-03"), "deep": True, "l4": {"at": 0.12, "further": 0.2, "first3": 0.2},
         "l5": {"at": 0.32, "further": 0.03, "first3": 0.03}}
    q = {"start": pd.Timestamp("2001-01-03"), "deep": False, "l4": {"at": 0.09, "further": 0.0, "first3": 0.0}, "l5": None}
    st = G14.event_stats([r, q])
    assert st["l5"]["fired"] == 1 and st["l5"]["fired_early"] == 0 and st["l5"]["p_deep_early_pct"] is None
    assert not G14.ordered(st)                                       # 没有提前亮过的 L5，次序无从谈起
    assert st["deep_early_l4_pct"] == 100.0


def test_caps_overlay():
    idx = pd.bdate_range("2010-01-04", periods=6)
    df = pd.DataFrame({"level_rule": ["L1", "L4", "L5", None, "L2", "L3"],
                       "market_state": ["牛市", "牛市", "熊市", "趋势转换", "震荡", "震荡"]}, index=idx)
    b3 = G14.state_caps(df)
    assert b3.round(2).tolist() == [1.1, 1.0, 0.6, 0.8, 1.0, 0.8]     # 原来的 L4、L5 按 L3 查；没有等级按 L2、最多 100%
    lv = pd.Series([0, 4, 5, 4, 5, 0], index=idx)
    assert G14.level_caps(b3, lv).round(2).tolist() == [1.1, 0.6, 0.4, 0.6, 0.4, 0.8]


def _ev(base, p4, p5, f5, fired5=8, early=90.0):
    return {"episodes": 40, "deep": 9, "base_pct": base, "deep_early_l4_pct": early,
            "l4": {"p_deep_early_pct": p4, "fired": 17}, "l5": {"p_deep_early_pct": p5, "p_further5_pct": f5, "fired": fired5}}


def _row(code="甲", **kw):
    r = {"code": code, "events": {"1990 年以来": _ev(20, 50, 80, 70), "1990–2007": _ev(16, 44, 100, 100),
                                 "2008 年以后": _ev(26, 60, 75, 60), "1928–1949": _ev(30, 50, 60, 55)},
         "crit4": {"ok": True}, "robust": [{"ok": True}] * 8, "loo": {"n": 11, "ok_n": 11},
         "random": {"n": 1000, "share_as_good_pct": 0.5}}
    r.update(kw)
    return r


def test_judge_each_condition():
    ok = _row()
    G14.judge(ok)
    assert ok["passed"] and all(ok["checks"][k] for k in ("c1", "c2", "c3", "c4", "c5"))

    def fails(key, **kw):
        r = _row(**kw)
        G14.judge(r)
        assert not r["passed"] and not r["checks"][key], key
        assert all(r["checks"][k] for k in ("c1", "c2", "c3", "c4", "c5") if k != key), key

    ev = ok["events"]
    fails("c1", events={**ev, "1990 年以来": _ev(20, 50, 80, 70, early=70.0)})
    fails("c2", events={**ev, "1990 年以来": _ev(20, 50, 58, 70)})          # L5 不到 60%
    fails("c2", events={**ev, "1990 年以来": _ev(20, 85, 80, 70)})          # 次序不对
    fails("c2", events={**ev, "1990 年以来": _ev(20, 50, 80, 55)})          # 再跌 5% 的比例不够
    fails("c2", events={**ev, "2008 年以后": _ev(26, 20, 75, 60)})          # 后一段 L4 不高于全部回调
    fails("c3", events={**ev, "1928–1949": _ev(30, 50, 60, 45)})
    fails("c3", events={**ev, "1928–1949": _ev(30, 50, 60, 80, fired5=4)})   # 次数不够，没法检验
    fails("c3", events={k: v for k, v in ev.items() if k != "1928–1949"})
    fails("c4", crit4={"ok": False})
    fails("c5", robust=[{"ok": True}] * 7 + [{"ok": False}])
    fails("c5", loo={"n": 11, "ok_n": 10})
    fails("c5", random={"n": 1000, "share_as_good_pct": 1.7})


def test_no_proxy_never_passes():
    """没有代理版时第 4、5 条没法检验：数字再好也不能写成"过关"。"""
    r = _row()
    G14.judge(r, has_proxy=False)
    assert not r["passed"] and not r["checks"]["c4"] and not r["checks"]["c5"]
    assert r["checks"]["c1"] and r["checks"]["c2"] and r["checks"]["c3"]
    assert G14.choose([r, {**r, "code": "乙"}, {**r, "code": "丙"}]) is None

    full = {"episodes": 40, "deep": 9, "base_pct": 20.0, "deep_early_l4_pct": 90.0}
    lv = {"fired": 8, "fired_early": 7, "deep_early": 6, "p_deep_early_pct": 85.0, "median_at_pct": 9.0, "median_further_pct": 5.0,
          "p_further5_pct": 70.0, "p_further10_pct": 40.0}
    ev = {k: {**full, "l4": lv, "l5": lv} for k in ("1990 年以来", "1990–2007", "2008 年以后", "2023 年以后", "1928–1949")}
    rows = [{**r, "code": c, "name": G14.NAMES[c], "events": ev, "robust": []} for c in G14.CODES]
    q = {"date": "1937-09-07", "at_pct": 14.0, "further_pct": 40.0}
    rows[0]["table"] = [{"peak": "1990-07-16", "depth_pct": 19.9, "ended": True, "deep": True, "l4": q, "l5": None}]
    rows[0]["table_unseen"] = [{"peak": "1937-03-10", "depth_pct": 50.0, "ended": True, "deep": True, "l4": q, "l5": None}]
    d = {"early_min": 80.0, "p5_min": 60.0, "further_min": 60.0, "unseen_min_l5": 5, "unseen_further_min": 50.0, "random_max_pct": 1.67}
    for px in (False, True):
        t = "\n".join(report14.render({"rows": rows, "chosen": None, "definition": {**d, "has_proxy": px}}))
        assert ("不下结论" in t) is (not px) and ("没法检验 | 没法检验" in t) is (not px)
        assert ("按写定的规矩不改" in t) is px and "1937-09-07" in t and "五条都过。" not in t
        assert "2023 年以后" in t and "Yahoo 的错数" not in t


def test_table_rows_deep_but_never_fired():
    d = pd.Timestamp
    q = {"date": d("1930-05-01"), "at": 0.1, "further": 0.2}
    rows = [{"start": d("1930-04-20"), "peak": d("1930-04-10"), "depth": 0.3, "ended": True, "deep": True, "l4": q, "l5": None},
            {"start": d("1934-02-20"), "peak": d("1934-02-06"), "depth": 0.2, "ended": True, "deep": True, "l4": None, "l5": None},
            {"start": d("1943-08-01"), "peak": d("1943-07-14"), "depth": 0.1, "ended": True, "deep": False, "l4": None, "l5": None},
            {"start": d("1990-08-06"), "peak": d("1990-07-16"), "depth": 0.2, "ended": True, "deep": True, "l4": q, "l5": None}]
    assert [x["peak"] for x in G14.table_rows(rows, *G14.UNSEEN, deep_too=True)] == ["1930-04-10", "1934-02-06"]
    assert [x["peak"] for x in G14.table_rows(rows)] == ["1990-07-16"]


def test_crit4_margins():
    b = {"1993 年起": {"max_dd_pct": -37.66, "sharpe": 0.55, "cagr_pct": 10.17}, "1993–2007": {"sharpe": 0.5}, "2008 年起": {"sharpe": 0.6}}
    bo = {"2008 年起": {"max_dd_pct": -31.0, "sharpe": 0.58, "cagr_pct": 9.8}}
    a = {"1993 年起": {"max_dd_pct": -34.60, "sharpe": 0.55, "cagr_pct": 9.2}, "1993–2007": {"sharpe": 0.5}, "2008 年起": {"sharpe": 0.6}}
    ao = {"2008 年起": {"max_dd_pct": -30.0, "sharpe": 0.58, "cagr_pct": 9.0}}
    assert G14.crit4(a, b, ao, bo)["ok"]
    assert not G14.crit4({**a, "1993 年起": {**a["1993 年起"], "max_dd_pct": -34.70}}, b, ao, bo)["dd_proxy"]      # 只浅 2.96
    assert not G14.crit4({**a, "1993 年起": {**a["1993 年起"], "cagr_pct": 9.1}}, b, ao, bo)["cagr"]
    assert not G14.crit4({**a, "1993–2007": {"sharpe": 0.49}}, b, ao, bo)["sharpe_halves"]
    assert not G14.crit4(a, b, {"2008 年起": {**ao["2008 年起"], "max_dd_pct": -31.0}}, bo)["dd_official"]


def _choice(code, passed, h1, h2, dd, sh=0.6):
    return {"code": code, "passed": passed, "proxy": {"1993–2007": {"sharpe": h1}, "2008 年起": {"sharpe": h2},
                                                     "1993 年起": {"sharpe": sh, "max_dd_pct": dd}}}


def test_choose():
    jia = _choice("甲", True, 0.5, 0.6, -34)
    assert G14.choose([jia, _choice("乙", True, 0.5, 0.7, -33), _choice("丙", False, 0.9, 0.9, -20)]) == "甲"     # 乙只有一段更好
    assert G14.choose([jia, _choice("乙", True, 0.55, 0.65, -34), _choice("丙", True, 0.6, 0.7, -35)]) == "乙"    # 丙回撤更深
    assert G14.choose([_choice("甲", False, 0.5, 0.6, -34), _choice("乙", True, 0.6, 0.7, -30),
                       _choice("丙", True, 0.6, 0.7, -30)]) is None                                              # 甲没过就都不改


def test_long_history_cache_may_be_stale(monkeypatch):
    """长历史的缓存停在早些时候：近年必须用这次回测的收盘，不能把最近几周当成"没亮"。"""
    s = _slow_bear()
    seen = {}

    def stop(long):
        seen["long"] = long
        raise RuntimeError("够了")
    monkeypatch.setattr(G14.G8, "find_episodes", stop)
    head = _s(_ramp(50, 99, 300), start="1998-01-05")
    head = head[head.index < s.index[0]]
    stale = pd.concat([head, s.iloc[:200] + 5])
    import types

    import pytest
    with pytest.raises(RuntimeError):
        G14.run(None, None, types.SimpleNamespace(spx=s), spx_long=stale)
    assert seen["long"].iloc[len(head):].equals(s) and len(seen["long"]) == len(head) + len(s)


def test_report_renders_empty_and_error():
    assert "没有算出来" in "\n".join(report14.render({"error": "x"}))

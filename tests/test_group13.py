"""第十三组：重新算底部形成、到线统计、加回仓位；CFTC 新算法。都不需要 Norgate。"""
from __future__ import annotations

import types

import numpy as np
import pandas as pd

from backtest import capture as bcap
from backtest import cftc
from backtest import data as bdata
from backtest import group13 as G13
from backtest import recombine as rc
from monitor.rules import READINGS

BOTTOM_IDS = [it[0] for _k, (_n, _w, items) in READINGS["bottom"]["dims"].items() for it in items]


def _cap(n=120, seed=4, active=True):
    """随机的底部形成指标分数 + 随机的 50 日线上方占比；b_thrust50 按管线的算法算出来。"""
    idx = pd.bdate_range("2010-01-04", periods=n)
    rng = np.random.default_rng(seed)
    S = pd.DataFrame(np.nan, index=idx, columns=bcap.IIDS)
    for c in BOTTOM_IDS:
        S[c] = rng.choice([0, 20, 50, 80, 100], n).astype(float)
    a50 = pd.Series(np.clip(45 + 40 * np.sin(np.arange(n) / 9) + rng.normal(0, 4, n), 1, 95), index=idx)
    act = np.ones(n) if active else np.zeros(n)
    for i in range(n):
        w, now = a50.iloc[max(0, i - 19):i + 1], a50.iloc[i]
        S.iloc[i, S.columns.get_loc("b_thrust50")] = 0 if not act[i] else (
            100 if (w.min() < 15 and now >= 50) else (50 if (w.min() < 15 and now >= 30) else 0))
    S.iloc[5, S.columns.get_loc("b_thrust50")] = np.nan                 # 有一天没数
    X = pd.DataFrame({"cond_active": act}, index=idx)
    return types.SimpleNamespace(S=S, alt=S * np.nan, X=X), a50


def test_current_reading_reproduced_exactly():
    cap, a50 = _cap()
    # 三天恐慌、背离都满分而后三个维度偏低：总分本来 65.8，按规则封顶在 60
    vals = {"b_above50": 100, "b_vix": 100, "b_vix_term": 100, "b_aaii_bear": 100, "b_drawdown": 100, "b_div_breadth": 100,
            "b_div_vix": 100, "b_div_hy": 100, "b_thrust50": 50, "b_zweig": 20, "b_hy_from_peak": 50, "b_stl_from_peak": 20, "b_repair": 50}
    for k, v in vals.items():
        cap.S.iloc[30:33, cap.S.columns.get_loc(k)] = float(v)
    f = G13.bottom_reading(cap, a50, G13.SPEC["现行"])
    want = rc.reading_frame(cap.S, "bottom", rc.Scheme(), cap.alt, cap.X["cond_active"] == 0)
    assert f["score"].tolist() == want["score"].tolist()
    assert f["coverage"].tolist() == want["coverage"].tolist()
    assert (f["score"][f["capped"]] == 60).all() and f["capped"].any()


def test_thrust_recomputed_and_variants():
    cap, a50 = _cap()
    old = cap.S["b_thrust50"]
    assert G13.thrust_scores(cap, a50, 20, 15, 30, 50).equals(old)
    assert np.isnan(G13.thrust_scores(cap, a50, 40, 15, 30, 50).iloc[5])          # 没数的日子仍然没数
    wide = G13.thrust_scores(cap, a50, 40, 15, 30, 50)
    assert (wide.fillna(0) >= old.fillna(0)).all() and (wide > old).any()          # 放宽时间只会更多
    c = G13.thrust_scores(cap, a50, 20, 25, 40, 50)
    i = next(k for k in range(20, 120) if 40 <= a50.iloc[k] < 50 and a50.iloc[k - 19:k + 1].min() < 25)
    assert c.iloc[i] == 50
    off, b50 = _cap(active=False)
    assert (G13.thrust_scores(off, b50, 40, 25, 30, 50).dropna() == 0).all()       # 近 3 个月没跌过 10%：照旧记 0


def test_panic_max_uses_only_past_days():
    cap, a50 = _cap()
    f1 = G13.bottom_reading(cap, a50, G13.SPEC["现行"])
    f20 = G13.bottom_reading(cap, a50, {**G13.SPEC["现行"], "panic": 20})
    want = [f1["dim_panic"].iloc[max(0, i - 19):i + 1].max() for i in range(len(f1))]
    assert np.allclose(f20["dim_panic"], want)
    short = types.SimpleNamespace(S=cap.S.iloc[:80], alt=cap.alt.iloc[:80], X=cap.X.iloc[:80])
    g = G13.bottom_reading(short, a50.iloc[:80], G13.SPEC["乙"])
    assert g["score"].tolist() == G13.bottom_reading(cap, a50, G13.SPEC["乙"])["score"].iloc[:80].tolist()


def test_capped_days_do_not_count_for_yi():
    idx = pd.bdate_range("2010-01-04", periods=3)
    f = pd.DataFrame({"score": [60.0, 65.0, 60.0], "coverage": [100.0, 100.0, 50.0], "capped": [True, False, False]}, index=idx)
    assert G13.signal_of(f, G13.SPEC["现行"]).tolist() == [True, True, False]
    assert G13.signal_of(f, G13.SPEC["乙"]).tolist() == [False, True, False]


def test_crisis_hits():
    idx = pd.bdate_range("2010-01-04", periods=400)
    sig = pd.Series(False, index=idx)
    sig.iloc[[150, 310]] = True
    cr = [{"name": "a", "ip": 100, "it": 200}, {"name": "b", "ip": 250, "it": 300}, {"name": "c", "ip": 330, "it": 390}]
    h = G13.crisis_hits(sig, cr)
    assert h["n"] == 3 and h["hits"] == 1 and h["too_early"] == 1                  # a 早了 50 天而且窗口里没到；b 谷底后 10 天
    assert [r["vs_trough"] for r in h["rows"]] == [-50, 10, None]


def test_crit_parts():
    acc = {"全部": {"win6_pct": 91.0, "ctrl_win6_pct": 57.0, "newlow_pct": 25.0},
           "1990–2007": {"win6_pct": 90.0, "ctrl_win6_pct": 40.0}, "2008–2016": {"win6_pct": 95.0, "ctrl_win6_pct": 63.0},
           "2017 年以后": {"win6_pct": 85.0, "ctrl_win6_pct": 80.0}}
    assert G13.crit2(acc, acc, 70.0)["ok"]
    assert not G13.crit2(acc, None, 70.0)["ok"]                                    # 没有代理版不能算过
    assert not G13.crit2({**acc, "2017 年以后": {"days": 0, "ctrl_win6_pct": 80.0}}, acc, 70.0)["ok"]   # 某段没有到线的日子
    assert not G13.crit2(acc, acc, 91.0)["ok"]
    h = {"too_early": 3}
    assert G13.crit3("甲", acc, h, 1)["ok"] and not G13.crit3("乙", acc, h, 1)["ok"]


def test_early_add_window():
    idx = pd.bdate_range("2010-01-04", periods=9)
    px = pd.Series([100, 90, 80, 85, 88, 79, 84, 86, 101.0], index=idx)
    c = types.SimpleNamespace(spx=px, dd_now=1 - px / px.cummax())
    df = pd.DataFrame({"market_state": ["牛市", "熊市", "熊市", "熊市", "熊市", "熊市", "熊市", "震荡", "牛市"]}, index=idx)
    sig = pd.Series([False, False, False, True, False, False, True, False, False], index=idx)
    # 第 4 天到线（之前最低 80）；第 6 天收 79 跌破，停；第 7 天又到线；第 8 天变成震荡，停
    assert G13.early_add(sig, df, c).tolist() == [False, False, False, True, True, False, True, False, False]


# ------------------------------------------------------------------ CFTC
def _tff(weeks=260, start="2015-01-06"):
    """总持仓平时 200 万张，每季到期那周冲到 260 万张；净多头一直 90 万张。"""
    d = pd.date_range(start, periods=weeks, freq="W-TUE")
    fr = cftc.third_fridays(d[0], d[-1] + pd.Timedelta(days=30))
    oi = [2_600_000 if any(0 <= (f - x).days < 10 for f in fr) else 2_000_000 for x in d]
    return pd.DataFrame({"date": d, "long": 1_200_000.0, "short": 300_000.0, "oi": np.array(oi, float)})


def test_third_fridays():
    f = cftc.third_fridays("2026-01-01", "2026-12-31")
    assert [str(x.date()) for x in f] == ["2026-03-20", "2026-06-19", "2026-09-18", "2026-12-18"]


def test_new_ratio_is_stable_over_rolls():
    r = cftc.ratios(_tff())
    assert r["new"].dropna().round(6).nunique() == 1 and abs(r["new"].dropna().iloc[0] - 45) < 1e-9
    assert r["old"].min() < 35 and r["old"].max() == 45
    assert r["new"].iloc[:12].isna().all()                                         # 不满 13 周没有数
    assert (r["avail"] - r["date"]).dt.days.eq(3).all()
    k = cftc.roll_check(_tff())
    assert k["rolls"] >= 15 and k["spikes"] == k["rolls"] and k["median_oi_rise_pct"] == 30.0
    assert k["median_old_change_pp"] < -10 and k["median_new_change_pp"] == 0 and k["median_net_change_pct"] == 0


def test_twice_a_week_reports_collapse_to_one():
    df = _tff(40)
    extra = df.copy()
    extra["date"] = extra["date"] - pd.Timedelta(days=2)                            # 周日那份
    extra["oi"] = 9e6
    both = pd.concat([df, extra], ignore_index=True)
    a, b = cftc.ratios(df), cftc.ratios(both)
    assert a["new"].fillna(-1).round(9).tolist() == b["new"].fillna(-1).round(9).tolist()


def test_old_cache_is_refetched(monkeypatch, tmp_path):
    """第 9 次运行前的缓存里 CFTC 只有旧占比（Series）：只重取这一项，其余照用。"""
    import pickle
    monkeypatch.setattr(bdata, "CACHE", tmp_path)
    old = {"fred": {"DFF": 1}, "cftc": pd.Series([1.0]), "_log": [{"source": "CFTC 旧", "ok": True}, {"source": "FRED DFF", "ok": True}]}
    (tmp_path / "raw_extra.pkl").write_bytes(pickle.dumps(old))
    df, calls = _tff(30), []

    def fetch(log):
        calls.append(1)
        log.add("CFTC 资管机构持仓（全部历史）", True, "x", "2026-12-01")
        return df
    monkeypatch.setattr(bdata, "fetch_cftc_history", fetch)
    log = types.SimpleNamespace(entries=[])
    ex = bdata.collect_extra(log)
    assert ex["cftc"] is df and ex["fred"] == {"DFF": 1} and len(calls) == 1
    assert [e["source"] for e in log.entries] == ["FRED DFF", "CFTC 资管机构持仓（全部历史）"]
    assert isinstance(bdata.collect_extra(types.SimpleNamespace(entries=[]))["cftc"], pd.DataFrame) and len(calls) == 1

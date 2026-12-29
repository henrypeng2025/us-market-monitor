"""Yahoo 各批日线各停各的时候，每个代码沿用取到过的最新几根；完整性按交易日历判断。

背景：2026-12-15 晚上到次日早上，Yahoo 先是给新的成分股，后来成分股和 ETF 退回前一天，第二天早上又换成标普退回前一天。
合成数据的最后一个交易日是 2026-12-03（周四），下面把这一晚搬到 12-03 晚上和 12-04 早上重演。
"""
import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

from monitor import calendar_us, external, recent, run, sources
from test_synthetic import synth

TOOLS = str(Path(__file__).resolve().parents[1] / "tools")


# ---------- 交易日历 ----------
def test_calendar_matches_nyse():
    """2026–2028 年逐日核对 https://www.nyse.com/markets/hours-calendars （2026-12-16 查）。"""
    nyse = {
        2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
        2027: "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
        2028: "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25",       # 元旦是周六，不补休
    }
    for y, days in nyse.items():
        assert sorted(f"{d:%m-%d}" for d in calendar_us.holidays(y)) == days.split()


def test_last_closed_session():
    f = lambda s: str(calendar_us.last_closed_session(dt.datetime.fromisoformat(s)))
    assert f("2026-12-15 17:16") == "2026-12-15"
    assert f("2026-12-15 16:29") == "2026-12-14"       # 16:30 之前不算当天
    assert f("2026-12-16 06:47") == "2026-12-15"
    assert f("2026-12-14 07:00") == "2026-12-11"       # 周一早上
    assert f("2026-12-25 20:00") == "2026-12-24"       # 圣诞节
    assert f("2026-12-28 07:00") == "2026-12-24"       # 周末加圣诞节
    assert f("2027-01-04 07:00") == "2026-12-31"


# ---------- 补日线 ----------
def _df(closes, start="2026-11-30"):
    idx = pd.bdate_range(start, periods=len(closes))
    c = pd.Series([float(x) for x in closes], index=idx)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e9})


def _cache(tmp_path, frames, group="members"):
    recent.save(tmp_path / "c.json", {group: frames})
    return recent.load(tmp_path / "c.json")[group]


CUT = dt.date(2026, 12, 4)


def test_fill_appends_missing_days(tmp_path):
    full = {"A": _df([10, 11, 12, 13, 14]), "B": _df([20, 21, 22, 23, 24])}
    c = _cache(tmp_path, full, "index")
    now = {"A": full["A"].iloc[:-1], "B": full["B"]}
    got = recent.fill(now, c, "index", CUT)
    assert got["filled"] == {"A": ("2026-12-03", "2026-12-04")} and not got["rejected"]
    pd.testing.assert_frame_equal(now["A"], full["A"], check_freq=False)
    assert now["B"] is full["B"]                                   # 已经是最新的不动
    # 已收盘的界限之后不补
    now = {"A": full["A"].iloc[:-1]}
    assert not recent.fill(now, c, "index", dt.date(2026, 12, 3))["filled"]


def test_fill_rescales_when_adjustment_changed(tmp_path):
    """缺的那天除息或拆股：缓存是新口径，这次的历史是旧口径，按重合日期的比例换算后再接。"""
    old_basis = _df([100, 102, 104, 106, 105])
    for f in (0.99, 0.5):                                          # 除息 1%；一拆二
        new_basis = old_basis.copy()
        new_basis[["Open", "High", "Low", "Close"]] *= f
        new_basis.iloc[-1, :4] = old_basis.iloc[-1, :4] * f
        c = _cache(tmp_path, {"A": new_basis})
        now = {"A": old_basis.iloc[:-1]}
        assert "A" in recent.fill(now, c, "members", CUT)["filled"]
        assert (now["A"]["Close"] / new_basis["Close"] - 1).abs().max() < 1e-4


def test_fill_rejects_what_it_cannot_verify(tmp_path):
    full = _df([10, 11, 12, 13, 14])
    c = _cache(tmp_path, {"A": full})
    broken = full.iloc[:-1].copy()
    broken.iloc[-2, 3] *= 1.05                                     # 重合日期的比例不一致
    now = {"A": broken}
    got = recent.fill(now, c, "members", CUT)
    assert "对不上" in got["rejected"]["A"] and now["A"] is broken
    now = {"A": _df(range(1, 60), start="2026-08-03")}             # 停得太早，接不上
    assert "接不上" in recent.fill(now, c, "members", CUT)["rejected"]["A"]
    assert recent.fill({}, c, "members", CUT) == {"filled": {}, "gaps": {}, "rejected": {}}     # 整个代码没取到：不补


def test_fill_middle_gap(tmp_path):
    """中间缺一天（2026-12-23 那晚）：按缺口前的比例换算后补上，复权口径变了也一样。"""
    full = _df([10, 11, 12, 13, 14])
    for f in (1.0, 0.99):
        now_basis = full.copy()
        now_basis.iloc[:-1, :4] *= f                               # 最后一天除息：之前的历史按 f 缩小
        c = _cache(tmp_path, {"A": full.iloc[:-1]})                # 缓存是前一晚存的，还是旧口径
        now = {"A": now_basis.drop(now_basis.index[-2])}
        got = recent.fill(now, c, "members", CUT)
        assert got["gaps"] == {"A": ["2026-12-03"]} and not got["filled"] and not got["rejected"]
        assert (now["A"]["Close"] / now_basis["Close"] - 1).abs().max() < 1e-4 and len(now["A"]) == 5
        assert "中间缺 2026-12-03" in recent.describe(got)
    broken = full.drop(full.index[-2]).copy()
    broken.iloc[1, 3] *= 1.05
    now = {"A": broken}
    assert "对不上" in recent.fill(now, _cache(tmp_path, {"A": full}), "members", CUT)["rejected"]["A"] and now["A"] is broken


def test_cache_is_never_replaced_by_older_bars(tmp_path):
    full = {"A": _df([10, 11, 12, 13, 14]), "B": _df([20, 21, 22, 23, 24])}
    p = tmp_path / "c.json"
    recent.save(p, {"members": full})
    before = recent.load(p)
    recent.save(p, {"members": {"A": full["A"].iloc[:-1]}}, before)     # A 变旧了，B 没取到
    assert recent.load(p) == before
    assert recent.load(tmp_path / "没有这个文件.json") == {"index": {}, "members": {}}
    p.write_text("坏的", encoding="utf-8")
    assert recent.load(p) == {"index": {}, "members": {}}


# ---------- 重演 12-15 晚上 ----------
@pytest.fixture
def night(tmp_path, monkeypatch):
    """假的数据源：state 里说哪些停在前一天，其余照常。返回 go(美东时间, 停住的东西)。"""
    data = synth()
    state = {"stale": set()}
    cut = lambda df, on: df.iloc[:-1] if on else df

    def fake_yahoo(tickers, log, label="", **kw):
        idx = "指数" in label
        src = data.prices if idx else data.constituents
        out = {}
        for t in tickers:
            if "gap" in state["stale"] and t not in KEEP_GAP:
                out[t] = src[t].drop(src[t].index[-2]).copy()
                continue
            on = ("spx" if t in ("^GSPC", "^NDX", "^MOVE") else "etf") in state["stale"] if idx else "members" in state["stale"]
            out[t] = cut(src[t], on).copy()
        log.add(label, True, "", str(max(d.index[-1] for d in out.values()).date()))
        return out

    monkeypatch.setattr(sources, "fetch_yahoo", fake_yahoo)
    monkeypatch.setattr(sources, "fetch_fred", lambda sid, log, start=None: data.fred.get(sid))
    monkeypatch.setattr(sources, "fetch_cboe", lambda name, log: cut(data.cboe[name], "vix" in state["stale"]))
    monkeypatch.setattr(sources, "fetch_sp500_list", lambda log: sorted(data.constituents))
    for f in ("fetch_aaii", "fetch_shiller", "load_finra_margin"):
        monkeypatch.setattr(external, f, lambda log: None)
    for f in ("fetch_cboe_pcr", "fetch_factset"):
        monkeypatch.setattr(external, f, lambda log, start: None)
    monkeypatch.setattr(external, "fetch_etf_shares", lambda a, b, log: {})
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setattr(run, "BACKFILL_DAYS", 30)
    monkeypatch.setenv("RUN_EVENT", "schedule")
    monkeypatch.delenv("FORCE_WRITE", raising=False)

    def go(et, stale=(), slot="recheck"):       # 默认用 recheck：合成数据没有认沽/认购比，傍晚时段会因此标不完整
        state["stale"] = set(stale)
        utc = dt.datetime.fromisoformat(et).replace(tzinfo=run.ET).astimezone(dt.timezone.utc)
        monkeypatch.setenv("MONITOR_NOW_UTC", utc.isoformat())
        monkeypatch.setenv("RUN_SLOT", slot)
        assert run.main() == 0
        return json.loads((tmp_path / "latest.json").read_text())
    go.dir = tmp_path
    return go


KEEP_GAP = ("S000", "S001", "S002")            # 2026-12-23 那晚也有 3 只成分股没缺


def _score(x):
    return {k: v["score"] for k, v in x["readings"].items()}


def test_replay_of_the_night(night):
    D, P = "2026-12-03", "2026-12-02"
    truth = None
    a = night("2026-12-03 19:45", {"vix"})                         # 成分股新、VIX 旧
    assert a["asof"] == D and a["indicators"]["t_vix"]["data_date"] == P and not a["run"]["complete"]
    b = night("2026-12-03 21:12", {"vix", "etf", "members"})       # 成分股和 ETF 退回前一天：宽度不变
    assert b["breadth"] == a["breadth"] and b["indicators"]["st_rsp_20"]["data_date"] == D
    assert _score(b) == _score(a)
    assert any("标普 500 成分股：Yahoo 这次给的日线偏旧" in w and f"停在 {P}" in w for w in b["run"]["warnings"])
    c = night("2026-12-03 21:59", {"etf", "members"})              # VIX 到了：要收下新的 VIX，同时留住新的宽度
    assert c["indicators"]["t_vix"]["data_date"] == D and c["breadth"] == a["breadth"]
    assert c["run"]["complete"] and "last_attempt" not in c["run"]
    d = night("2026-12-04 06:47", {"spx"})                         # 第二天早上换成标普退回前一天
    assert d["asof"] == D and d["run"]["complete"] and d["key_levels"] == c["key_levels"]
    assert _score(d) == _score(c)
    truth = night("2026-12-04 10:40", (), "midday")                # 全部正常：和补出来的结果一样
    assert truth["asof"] == D and _score(truth) == _score(c) and truth["sigma_pct"] == c["sigma_pct"]
    assert not truth["run"]["warnings"] or not any("偏旧" in w for w in truth["run"]["warnings"])
    assert not (night.dir / "daily" / f"{P}.json").exists()        # 前一天的记录没有被碰


def test_missing_day_in_the_middle(night):
    """重演 12-23 晚上：Yahoo 漏掉前一个交易日。有缓存就补上，读数不变；没有缓存就不给宽度、标不完整。"""
    before = night("2026-12-02 21:59")
    assert before["asof"] == "2026-12-02"
    a = night("2026-12-03 18:16", {"gap"})
    assert a["asof"] == "2026-12-03" and a["run"]["complete"], a["run"]["issues"]
    assert any("中间缺 2026-12-02" in w for w in a["run"]["warnings"])
    truth = night("2026-12-03 20:00")
    assert _score(a) == _score(truth) and a["breadth"] == truth["breadth"]
    # 没有缓存
    (night.dir / "cache" / "recent_bars.json").unlink()
    for f in ("latest.json", "history/readings.csv"):
        (night.dir / f).unlink()
    b = night("2026-12-03 18:16", {"gap"})
    assert not b["run"]["complete"] and any("Yahoo 日线缺 2026-12-02" in x and "只成分股" in x for x in b["run"]["issues"])
    assert b["indicators"]["br_above200"]["value"] is None and b["indicators"]["br_above20"]["value"] is None


def test_behind_calendar_is_incomplete_and_retried(night, tmp_path_factory):
    """没有缓存可补时：标普停在前一天，不能判为完整，并且当天早上会再试。"""
    x = night("2026-12-04 06:47", {"spx", "etf", "members", "vix"})
    assert x["asof"] == "2026-12-02" and not x["run"]["complete"]
    assert "数据只更新到 2026-12-02，应到 2026-12-03" in x["run"]["issues"]
    sys.path.insert(0, TOOLS)
    import should_run as g
    at = lambda s: dt.datetime.fromisoformat(s).replace(tzinfo=run.ET)
    assert g.decide("schedule", at("2026-12-04 07:05"), x)["run"] is False      # 刚跑过 18 分钟
    assert g.decide("schedule", at("2026-12-04 07:35"), x)["run"] is True
    # 休市日不误报：感恩节早上，应到的是周三
    assert g.expected_asof(at("2026-11-27 07:00")).isoformat() == "2026-11-25"


def test_stale_index_without_cache_does_not_overwrite(night):
    """缓存丢了也不会倒退：整份结果仍有"不比上次旧"这道保险。"""
    good = night("2026-12-03 22:30")
    (night.dir / "cache" / "recent_bars.json").unlink()
    x = night("2026-12-04 06:47", {"spx"})
    att = x["run"].pop("last_attempt")
    assert x == good and att["kept_previous"] and att["asof"] == "2026-12-02"


def test_cache_problem_does_not_stop_the_run(night, monkeypatch):
    monkeypatch.setattr(recent, "fill", lambda *a, **k: 1 / 0)
    x = night("2026-12-03 22:30")
    assert x["asof"] == "2026-12-03" and any(run.FILL_SOURCE in w for w in x["run"]["warnings"])


def test_cache_file_is_small_and_public_safe(night):
    night("2026-12-03 22:30")
    p = night.dir / "cache" / "recent_bars.json"
    sys.path.insert(0, TOOLS)
    import privacy_check
    assert privacy_check.scan([p]) == [] and p.stat().st_size < 120_000
    raw = json.loads(p.read_text())
    assert set(raw) == {"index", "members"} and all(len(v) <= recent.KEEP_DAYS for g in raw.values() for v in g.values())

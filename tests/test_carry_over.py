"""AAII 抓取的格式判断；重跑只缺非核心指标时沿用上一次的值，而不是整份结果被挡掉。

背景：2026-12-18 美东晚上起 AAII 返回的内容不是 Excel，之后几次重跑已经拿到当天的 VIX，只因少了 2 个 AAII 指标，
被"少了指标就保留上一次"挡掉，最后留下的是 VIX 停在前一天、标着不完整的那次结果。
"""
import json

import pandas as pd
import pytest

from monitor import external, run, sources
from monitor.indicators import Data
from monitor.rules import RULES_VERSION
from test_synthetic import synth


class _Resp:
    def __init__(self, content, status=200, ctype="application/vnd.ms-excel"):
        self.content, self.status_code, self.headers = content, status, {"Content-Type": ctype}


def test_excel_engine_by_magic_bytes():
    assert external._excel_engine(_Resp(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest")) == "xlrd"
    assert external._excel_engine(_Resp(b"PK\x03\x04rest")) == "openpyxl"
    with pytest.raises(ValueError) as e:
        external._excel_engine(_Resp(b"<!DOCTYPE html><html><head><title>Just a moment...</title>", 403, "text/html"))
    assert "不是 Excel" in str(e.value) and "403" in str(e.value) and "text/html" in str(e.value)


def _aaii(index) -> pd.DataFrame:
    weeks = pd.date_range(end=index[-1] - pd.Timedelta(days=1), periods=60, freq="W-THU")
    return pd.DataFrame({"bull": 42.0, "neutral": 28.0, "bear": 30.0}, index=weeks)


_KEEP = object()


def _data(base: Data, cboe=None, aaii=_KEEP, prices=None, constituents=None) -> Data:
    return Data(base.fred, cboe if cboe is not None else base.cboe, prices if prices is not None else base.prices,
                constituents if constituents is not None else base.constituents,
                aaii=base.aaii if aaii is _KEEP else aaii, pcr=base.pcr, cape=base.cape, factset=base.factset,
                margin=base.margin, etf=base.etf)


def _setup(tmp_path, monkeypatch, data):
    holder = {"data": data}
    monkeypatch.setattr(run, "collect", lambda: (holder["data"], sources.FetchLog()))
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setenv("RUN_EVENT", "schedule")
    monkeypatch.setenv("RUN_SLOT", "evening")
    monkeypatch.delenv("FORCE_WRITE", raising=False)
    monkeypatch.delenv("NO_CARRY", raising=False)
    run.BACKFILL_DAYS = 60
    return holder


def test_rerun_with_fresh_vix_but_no_aaii_replaces_stale_result(tmp_path, monkeypatch):
    """第一次 VIX 停在前一天（不完整）；重跑 VIX 到了当天但 AAII 没取到：用重跑的结果，AAII 沿用上一次、日期不变。"""
    base = synth()
    base = _data(base, aaii=_aaii(base.prices["^GSPC"].index))
    stale_cboe = {k: (v.iloc[:-1] if k in ("VIX", "VIX3M") else v) for k, v in base.cboe.items()}
    holder = _setup(tmp_path, monkeypatch, _data(base, cboe=stale_cboe))
    assert run.main() == 0
    first = json.loads((tmp_path / "latest.json").read_text())
    asof = first["asof"]
    assert first["indicators"]["t_vix"]["data_date"] < asof
    assert any("VIX 只更新到" in i for i in first["run"]["issues"])
    aaii_date = first["indicators"]["s_aaii_spread"]["data_date"]

    holder["data"] = _data(base, aaii=None)
    assert run.main() == 0
    second = json.loads((tmp_path / "latest.json").read_text())
    assert "last_attempt" not in second["run"]                            # 没有被挡掉
    assert second["asof"] == asof and second["indicators"]["t_vix"]["data_date"] == asof
    assert not any("VIX 只更新到" in i for i in second["run"]["issues"])
    for iid in ("s_aaii_spread", "b_aaii_bear"):
        e = second["indicators"][iid]
        assert e["score"] == first["indicators"][iid]["score"]
        assert e["data_date"] == first["indicators"][iid]["data_date"]   # 数据日期照旧
        assert run.CARRY_SOURCE in e["source"]
    assert second["extra"]["aaii"]["date"] == aaii_date
    assert any(w.startswith(run.CARRY_SOURCE) for w in second["run"]["warnings"])


def test_core_data_missing_is_still_kept_not_carried(tmp_path, monkeypatch):
    """核心数据（成分股）这次没取到时不沿用，照旧保留上一次的完整结果。"""
    import copy
    base = synth()
    holder = _setup(tmp_path, monkeypatch, base)
    assert run.main() == 0
    first = json.loads((tmp_path / "latest.json").read_text())
    worse = copy.copy(base)
    worse.constituents = {}
    worse._breadth = None
    holder["data"] = worse
    assert run.main() == 0
    second = json.loads((tmp_path / "latest.json").read_text())
    assert second["run"]["last_attempt"]["kept_previous"] is True
    assert "br_above200" in second["run"]["last_attempt"]["lost"]


def _write_latest(tmp_path, asof, indicators, rules=RULES_VERSION):
    (tmp_path / "latest.json").write_text(json.dumps({
        "rules_version": rules, "asof": asof, "indicators": indicators,
        "extra": {"aaii": {"date": "2026-12-10", "bull": 40.0, "neutral": 30.0, "bear": 30.0}}}, ensure_ascii=False))


AAII = {"score": 40.0, "value": 1.1, "data_date": "2026-12-10", "source": "AAII 情绪调查（4 周均值）", "fixed_score": None}
BREADTH = {"score": 55.0, "value": 60.0, "data_date": "2026-12-17", "source": "标普 500 成分股自算（503 只）",
           "fixed_score": None}


@pytest.mark.parametrize("prev_asof,aaii_date,expect", [
    ("2026-12-18", "2026-12-10", {"s_aaii_spread"}),          # 同一数据日：非核心沿用，核心不沿用
    ("2026-12-17", "2026-12-10", {"s_aaii_spread"}),          # 换了数据日、那期调查 8 天前：沿用
    ("2026-12-17", "2026-11-20", set()),                      # 那期调查 28 天前，超过周度 16 天：作废
])
def test_carry_rules(tmp_path, monkeypatch, prev_asof, aaii_date, expect):
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.delenv("NO_CARRY", raising=False)
    _write_latest(tmp_path, prev_asof, {"s_aaii_spread": dict(AAII, data_date=aaii_date), "br_above200": BREADTH})
    ind, extra, log = {}, {}, sources.FetchLog()
    got = set(run.carry_over_previous(pd.Timestamp("2026-12-18"), ind, extra, log))
    assert got == expect and set(ind) == expect
    if expect:
        assert ind["s_aaii_spread"]["data_date"] == aaii_date and run.CARRY_SOURCE in ind["s_aaii_spread"]["source"]
        assert extra["aaii"]["date"] == "2026-12-10" and log.entries[-1]["source"] == run.CARRY_SOURCE


def test_no_carry_when_rules_changed_or_value_present(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "DATA", tmp_path)
    _write_latest(tmp_path, "2026-12-18", {"s_aaii_spread": AAII}, rules="v0.0")
    assert run.carry_over_previous(pd.Timestamp("2026-12-18"), {}, {}, sources.FetchLog()) == []
    _write_latest(tmp_path, "2026-12-18", {"s_aaii_spread": AAII})
    ind = {"s_aaii_spread": {"value": 5.0, "data_date": "2026-12-17", "source": "AAII 情绪调查（4 周均值）"}}
    assert run.carry_over_previous(pd.Timestamp("2026-12-18"), ind, {}, sources.FetchLog()) == []
    assert ind["s_aaii_spread"]["value"] == 5.0                               # 这次取到的值不被覆盖

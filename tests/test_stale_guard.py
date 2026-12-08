"""重跑拿到更旧的数据时不覆盖已有结果；完整性检查和采集日志如实写出落后的数据。

背景：2026-12-07 美东 20:14 的一次重跑，Yahoo 只给了标普、纳指当天的日线，ETF 和 503 只成分股都停在 12-04，
15 个指标退回 12-04 的数据但照样有分数，把 19:13 那次的结果覆盖掉，盘后报告用了这次的读数。
"""
import json

import pandas as pd

from monitor import run, sources
from monitor.indicators import Data, compute
from test_synthetic import synth


def _rebuild(data: Data, prices=None, constituents=None, cboe=None) -> Data:
    """换掉部分原始数据，其余照旧（缓存一并清掉）。"""
    return Data(data.fred, cboe if cboe is not None else data.cboe,
                prices if prices is not None else data.prices,
                constituents if constituents is not None else data.constituents,
                aaii=data.aaii, pcr=data.pcr, cape=data.cape, factset=data.factset, margin=data.margin, etf=data.etf)


def _drop_last_day(frames: dict, keep=()) -> dict:
    return {t: (df if t in keep else df.iloc[:-1]) for t, df in frames.items()}


def _setup(tmp_path, monkeypatch, data):
    holder = {"data": data}
    monkeypatch.setattr(run, "collect", lambda: (holder["data"], sources.FetchLog()))
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setenv("RUN_EVENT", "schedule")
    monkeypatch.setenv("RUN_SLOT", "evening")
    monkeypatch.delenv("FORCE_WRITE", raising=False)
    run.BACKFILL_DAYS = 60
    return holder


def test_stale_rerun_keeps_previous_result(tmp_path, monkeypatch):
    """指数有当天的日线、ETF 和成分股停在前一天：指标都还在，但数据日期倒退，保留上一次的结果。"""
    data = synth()
    holder = _setup(tmp_path, monkeypatch, data)
    assert run.main() == 0
    first = json.loads((tmp_path / "latest.json").read_text())
    hist1 = (tmp_path / "history" / "readings.csv").read_text()
    asof = first["asof"]
    assert first["indicators"]["st_rsp_20"]["data_date"] == asof

    holder["data"] = _rebuild(data, prices=_drop_last_day(data.prices, keep=("^GSPC", "^NDX", "^MOVE")),
                              constituents=_drop_last_day(data.constituents))
    assert run.main() == 0
    second = json.loads((tmp_path / "latest.json").read_text())
    att = second["run"].pop("last_attempt")
    assert att["kept_previous"] is True and att["asof"] == asof
    assert "数据日期比上一次早" in att["reason"] and not att["lost"]
    assert {"st_rsp_20", "br_above200", "rr_xly_xlp20", "br_sectors200"} <= set(att["stale"])
    assert "st_spx_20" not in att["stale"]                            # 标普自己没有倒退
    assert second == first                                            # 读数原样保留
    assert (tmp_path / "history" / "readings.csv").read_text() == hist1
    assert not (tmp_path / "daily" / f"{asof}.json").read_text().count("last_attempt")


def test_older_asof_keeps_previous_result(tmp_path, monkeypatch):
    """这次连标普当天的日线都没有，数据日退回前一天：不覆盖已有的结果。"""
    data = synth()
    holder = _setup(tmp_path, monkeypatch, data)
    assert run.main() == 0
    first = json.loads((tmp_path / "latest.json").read_text())

    holder["data"] = _rebuild(data, prices=_drop_last_day(data.prices), constituents=_drop_last_day(data.constituents))
    assert run.main() == 0
    second = json.loads((tmp_path / "latest.json").read_text())
    att = second["run"].pop("last_attempt")
    assert att["kept_previous"] is True and att["asof"] < first["asof"]
    assert "比已有结果的" in att["reason"]
    assert second == first


def test_fresher_rerun_is_written(tmp_path, monkeypatch):
    """反过来：上一次是旧数据，这次更新到当天，照常写入（不会被保护挡住）。"""
    data = synth()
    holder = _setup(tmp_path, monkeypatch, _rebuild(data, prices=_drop_last_day(data.prices, keep=("^GSPC", "^NDX", "^MOVE")),
                                                    constituents=_drop_last_day(data.constituents)))
    assert run.main() == 0
    first = json.loads((tmp_path / "latest.json").read_text())
    assert first["indicators"]["st_rsp_20"]["data_date"] < first["asof"]
    assert any("Yahoo 日线的指标不是" in x for x in first["run"]["issues"])
    assert any("成分股宽度不是" in x for x in first["run"]["issues"])

    holder["data"] = data
    assert run.main() == 0
    second = json.loads((tmp_path / "latest.json").read_text())
    assert "last_attempt" not in second["run"]
    assert second["indicators"]["st_rsp_20"]["data_date"] == second["asof"]
    assert not any("Yahoo 日线" in x or "成分股宽度" in x for x in second["run"]["issues"])


def test_regressed_indicators():
    prev = {"a": {"score": 50, "data_date": "2026-12-07"}, "b": {"score": 50, "data_date": "2026-12-04"},
            "c": {"score": None, "data_date": "2026-12-07"}, "d": {"score": 10, "data_date": "2026-12-07"}}
    new = {"a": {"score": 60, "data_date": "2026-12-04"}, "b": {"score": 50, "data_date": "2026-12-07"},
           "c": {"score": 40, "data_date": "2026-12-04"}}
    assert run.regressed_indicators(prev, new) == ["a"]        # d 是少了指标，由另一条处理


def test_vix_and_vix3m_reported_separately():
    """VIX 没更新、VIX3M 已更新时，只报 VIX；以前看比值的日期，会把 VIX3M 也报成没更新。"""
    data = synth()
    asof = data.prices["^GSPC"].index[-1]
    a = str(asof.date())
    cboe = dict(data.cboe, VIX=data.cboe["VIX"].iloc[:-1])
    ind, extra = compute(_rebuild(data, cboe=cboe), asof)
    issues, _ = run.assess_run(sources.FetchLog(), asof, ind, extra, "evening")
    assert any(x.startswith("VIX 只更新到") for x in issues)
    assert not any(x.startswith("VIX3M") for x in issues)
    assert extra["vix3m_date"] == a and extra["vix_term_date"] < a

    cboe = dict(data.cboe, VIX3M=data.cboe["VIX3M"].iloc[:-1])
    ind, extra = compute(_rebuild(data, cboe=cboe), asof)
    issues, _ = run.assess_run(sources.FetchLog(), asof, ind, extra, "evening")
    assert any(x.startswith("VIX3M 只更新到") for x in issues)
    assert not any(x.startswith("VIX 只更新到") for x in issues)


def _fake_frame(idx, tickers):
    cols = pd.MultiIndex.from_product([tickers, ["Open", "High", "Low", "Close", "Volume"]])
    return pd.DataFrame(1.0, index=idx, columns=cols)


def test_fetch_yahoo_retries_lagging_tickers(monkeypatch):
    """批量下载里个别代码最后一根落后：逐个重试，拿到更新的就替换；仍落后就在日志里写明，日期不再用最新的掩盖。"""
    import yfinance
    idx = pd.bdate_range("2026-11-02", "2026-12-07")
    state = {"single_fresh": True}

    def fake_download(t, **kw):
        if isinstance(t, list):
            df = _fake_frame(idx, t)
            for x in t:
                if x != "^GSPC":
                    df.loc[idx[-1], (x, slice(None))] = float("nan")   # 只有指数有当天的日线
            return df
        n = len(idx) if state["single_fresh"] else len(idx) - 1
        return pd.DataFrame(1.0, index=idx[:n], columns=["Open", "High", "Low", "Close", "Volume"])

    monkeypatch.setattr(yfinance, "download", fake_download)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)

    log = sources.FetchLog()
    out = sources.fetch_yahoo(["^GSPC", "RSP", "XLY"], log, label="Yahoo 指数与 ETF", strict=True)
    assert all(df.index[-1] == idx[-1] for df in out.values())
    e = log.entries[-1]
    assert e["ok"] and e["last_date"] == "2026-12-07" and "早于" not in e["detail"]

    state["single_fresh"] = False
    log = sources.FetchLog()
    out = sources.fetch_yahoo(["^GSPC", "RSP", "XLY"], log, label="Yahoo 指数与 ETF", strict=True)
    e = log.entries[-1]
    assert out["RSP"].index[-1] == idx[-2]
    assert e["last_date"] == "2026-12-04"                  # 最多代码所在的日期，不是最新的那个
    assert "2 个最后一根早于 2026-12-07" in e["detail"] and "RSP" in e["detail"]

    # 成分股：整批都停在前一天，靠参考日期（标普的最后一根）才看得出落后
    members = [f"S{i:03d}" for i in range(70)]
    log = sources.FetchLog()
    sources.fetch_yahoo(members, log, label="Yahoo 标普 500 成分股", ref_date=idx[-1])
    e = log.entries[-1]
    assert e["last_date"] == "2026-12-04" and "70 个最后一根早于 2026-12-07" in e["detail"]

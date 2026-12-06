"""Norgate 读取部分的测试：用假的 norgatedata 模块，不需要 Norgate 软件，也不碰真实数据。"""
import json
import sys
import types

import numpy as np
import pandas as pd

from backtest import data as bdata
from backtest import local, norgate
from monitor import sources
from tests.test_synthetic import synth


def _frame(s: pd.Series, col="Close"):
    return pd.DataFrame({col: s})


class FakeNG(types.ModuleType):
    """模仿 norgatedata 1.0.77 用到的几个函数。"""

    class StockPriceAdjustmentType:
        TOTALRETURN = 4

    class PaddingType:
        NONE = 0

    def __init__(self, days, stocks, members, extras, ok=True):
        super().__init__("norgatedata")
        self.days, self.stocks, self.members, self.extras, self.ok = days, stocks, members, extras, ok
        self.spx = pd.Series(4000 * np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, len(days)))), index=days)

    def status(self):
        return self.ok

    def watchlists(self):
        return ["S&P 500 Current & Past", "S&P 500 Current"]

    def watchlist_symbols(self, name):
        return list(self.stocks) + ["NOPRICE", "BROKEN"] if name == "S&P 500 Current & Past" else []

    def price_timeseries(self, sym, stock_price_adjustment_setting=None, padding_setting=None, start_date=None,
                         timeseriesformat=None):
        if sym == "BROKEN":
            raise RuntimeError("x")
        if sym == "$SPX":
            return _frame(self.spx)
        if sym in self.extras:
            return _frame(self.extras[sym])
        return _frame(self.stocks[sym]) if sym in self.stocks else None

    def index_constituent_timeseries(self, sym, index, padding_setting=None, start_date=None, timeseriesformat=None):
        m = self.members.get(sym)
        return None if m is None else pd.DataFrame({"Index Constituent": m})

    def database(self, name):
        rows = {"Economic": [
            {"symbol": "%HYOAS", "securityname": "ICE BofA US High Yield Index Option-Adjusted Spread"},
            {"symbol": "%HYBBOAS", "securityname": "ICE BofA BB US High Yield Index Option-Adjusted Spread"},
            {"symbol": "%IGOAS", "securityname": "ICE BofA US Corporate Index Option-Adjusted Spread"},
            {"symbol": "%PCREQ", "securityname": "CBOE Equity Put/Call Ratio"}],
            "US Indices": [{"symbol": "$MOVE", "securityname": "ICE BofAML MOVE Index"}]}
        return rows.get(name, [])


def fake_world(n_members=500):
    d = synth()
    days = d.prices["^GSPC"].index
    rng = np.random.default_rng(2)
    stocks, members = {}, {}
    half = len(days) // 2
    for i in range(n_members + 20):
        stocks[f"S{i:03d}"] = pd.Series(50 * np.exp(np.cumsum(rng.normal(0, 0.015, len(days)))), index=days)
        m = np.ones(len(days))
        if n_members - 10 <= i < n_members:
            m[half:] = 0                       # 中途被剔除
        elif n_members <= i < n_members + 10:
            m[:half] = 0                       # 中途入选
        elif i >= n_members + 10:
            m[:] = 0                           # 回测期内从未入选
        members[f"S{i:03d}"] = pd.Series(m, index=days)
    early = pd.bdate_range("2020-01-01", days[-1])
    extras = {"%HYOAS": pd.Series(350.0, index=early), "%IGOAS": pd.Series(95.0, index=early),
              "%PCREQ": pd.Series(0.6, index=early), "$MOVE": pd.Series(90.0, index=early)}
    return d, FakeNG(days, stocks, members, extras)


def test_accumulator_matches_pipeline_breadth():
    d = synth()
    want = d.breadth()
    acc = norgate.BreadthAccumulator(want.index)
    for t, df in d.constituents.items():
        acc.add(df["Close"], pd.Series(1.0, index=df.index))
    got = acc.frame()
    for c in want.columns:
        assert np.allclose(got[c].to_numpy(float), want[c].to_numpy(float), equal_nan=True), c


def test_membership_window_uses_full_history():
    days = pd.bdate_range("2024-01-01", periods=300)
    close = pd.Series(np.linspace(10, 40, 300), index=days)          # 一路上涨
    member = pd.Series(0.0, index=days)
    member.iloc[250:] = 1                                             # 第 251 天才入选
    acc = norgate.BreadthAccumulator(days)
    assert acc.add(close, member)
    f = acc.frame()
    assert f["n"].iloc[:250].sum() == 0 and (f["n"].iloc[250:] == 1).all()
    assert f["above200"].iloc[250] == 100                             # 入选当天 200 日线已经能算（用了入选前的历史）
    assert np.isnan(f["above200"].iloc[100])
    assert not acc.add(close, pd.Series(0.0, index=days))             # 从未入选的不计


def test_find_extras_and_merge_units():
    d, ng = fake_world(20)
    fx = norgate.find_extras(ng)
    assert fx["found"]["hy_oas"][0] == "%HYOAS"                       # BB 子指数被排除
    assert fx["found"]["ig_oas"][0] == "%IGOAS" and fx["found"]["move"][0] == "$MOVE"
    assert fx["found"]["pcr_equity"][0] == "%PCREQ"
    extras = norgate.fetch_extras(ng, fx["found"])
    raw = {"fred": dict(d.fred), "prices": dict(d.prices), "pcr": None}
    out = norgate.merge_into_raw(raw, pd.DataFrame(), extras, fx["found"], {})
    hy = out["fred"]["BAMLH0A0HYM2"]
    base_start = d.fred["BAMLH0A0HYM2"].index[0]
    assert hy.index[0] < base_start and hy[hy.index < base_start].max() == 3.5     # 基点换成百分点
    assert (hy[hy.index >= base_start] == d.fred["BAMLH0A0HYM2"]).all()             # 免费数据有的日子不动
    assert out["norgate_extras"]["hy_oas"]["filled"] > 0
    assert out["prices"]["^MOVE"]["Close"].index[0] < d.prices["^MOVE"].index[0]
    assert out["pcr"].iloc[0] == 0.6
    assert raw["fred"]["BAMLH0A0HYM2"] is d.fred["BAMLH0A0HYM2"]                    # 不改动免费数据本身


def test_fetch_breadth_counts_and_checks(monkeypatch):
    d, ng = fake_world(500)
    b, stats = norgate.fetch_breadth(ng, ng.days, progress=None)
    assert stats["used"] == 510 and stats["never_member_in_window"] == 10
    assert stats["no_price"] == 1 and stats["errors"] == 1
    assert (b["n"] == 500).all()
    monkeypatch.setattr(norgate, "MIN_USED", 500)
    fx = norgate.find_extras(ng)
    items = norgate.checks(b, stats, norgate.fetch_extras(ng, fx["found"]), fx["found"], start="2023-11-01")
    assert all(c["ok"] for c in items[:3])
    assert not items[3]["ok"]                     # 假数据的高收益利差从 2020 年开始，不满足"1997 年以前"


def test_local_run_end_to_end(monkeypatch, tmp_path, capsys):
    d, ng = fake_world(500)
    monkeypatch.setitem(sys.modules, "norgatedata", ng)
    monkeypatch.setattr(norgate, "MIN_USED", 500)
    monkeypatch.setattr(bdata, "CACHE", tmp_path / ".cache")
    monkeypatch.setattr(local, "NG_CACHE", tmp_path / ".cache" / "norgate.pkl")
    monkeypatch.setattr(local, "OUT", tmp_path / "回测结果")
    fred = dict(d.fred)
    fred["DTB3"] = pd.Series(4.0, index=d.prices["^GSPC"].index)
    raw = {"fred": fred, "fred_info": {}, "cboe": d.cboe, "prices": d.prices, "aaii": None, "pcr": None, "cape": None,
           "margin": None, "etf": {}, "_created": "test"}
    log = sources.FetchLog()
    log.add("测试", True, "", "2026-12-03")
    monkeypatch.setattr(bdata, "collect", lambda **kw: (raw, log))
    assert local.main(["--start", "2024-11-01", "--no-open"]) == 0
    out = capsys.readouterr().out
    assert "短期" not in out and "[year]" not in out                    # 屏幕上不打印任何读数
    res = json.loads((tmp_path / "回测结果" / "summary.json").read_text(encoding="utf-8"))
    assert res["private"] is True and res["snapshots"] == {} and res["crisis_months"] == {}
    assert res["variant"] == "norgate" and res["norgate_breadth"]["used"] == 510
    assert "br_above20" in res["indicator_first_dates"]
    text = (tmp_path / "回测结果" / "报告.md").read_text(encoding="utf-8")
    assert "Norgate" in text and "关键日期抽查" in text and "不列逐日读数" in text
    assert (tmp_path / "回测结果" / "数据检查.md").exists()
    # 第二次运行：Norgate 读过的数据和逐日结果都用缓存
    assert local.main(["--start", "2024-11-01", "--no-open"]) == 0
    assert "直接用" in capsys.readouterr().out


def test_local_stops_when_norgate_not_ready(monkeypatch, tmp_path):
    d, ng = fake_world(5)
    ng.ok = False
    monkeypatch.setitem(sys.modules, "norgatedata", ng)
    monkeypatch.setattr(local, "OUT", tmp_path / "回测结果")
    assert local.main(["--no-open"]) == 2
    assert not (tmp_path / "回测结果").exists()


def test_package_runs_from_zip(tmp_path):
    """打出来的包解压到别处也能单独运行（不依赖仓库里的其他文件）；Norgate 没开时按说明停下。"""
    import subprocess
    import zipfile
    sys.path.insert(0, str(norgate.__file__).rsplit("/backtest/", 1)[0] + "/tools")
    import build_local_package as blp
    z = blp.build(tmp_path / "pkg.zip")
    names = zipfile.ZipFile(z).namelist()
    assert all(n.isascii() for n in names)
    assert not any(".cache" in n or "results" in n or "fred_key" in n for n in names)
    for need in ("RUN_BACKTEST.bat", "README.txt", "requirements-local.txt", "backtest/local.py", "monitor/indicators.py"):
        assert f"{blp.TOP}/{need}" in names
    bat = zipfile.ZipFile(z).read(f"{blp.TOP}/RUN_BACKTEST.bat")
    assert bat.isascii() and b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b"")
    zipfile.ZipFile(z).extractall(tmp_path / "x")
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "norgatedata.py").write_text("def status():\n    return False\n")
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(stub), "PYTHONUTF8": "1", "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-m", "backtest.local", "--no-open"], cwd=tmp_path / "x" / blp.TOP,
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 2, r.stderr[-500:]
    assert "Norgate Data Updater 没有打开" in r.stdout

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
        if name == "S&P 500 Current":
            return [s for s in self.stocks if self.members[s].iloc[-1] > 0.5]
        return list(self.stocks) + ["NOPRICE", "BROKEN"] if name == "S&P 500 Current & Past" else []

    def security_name(self, sym):
        return {"S000": "Enron Corp", "S001": "Lehman Brothers Holdings Inc"}.get(sym, f"Company {sym}")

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
            "US Indices": [{"symbol": "$MOVE", "securityname": "ICE BofAML MOVE Index"},
                           {"symbol": "#SPXA200R", "securityname": "S&P 500 % of Stocks Above 200 Day Moving Average"},
                           {"symbol": "#SPXNH", "securityname": "S&P 500 52 Week New Highs"}],
            "World Indices": [{"symbol": "$VIX3M", "securityname": "Cboe S&P 500 3-Month Volatility Index"},
                              {"symbol": "$RUT", "securityname": "Russell 2000 Index"},
                              {"symbol": "$BKX", "securityname": "KBW Nasdaq Bank Index"},
                              {"symbol": "$VIX", "securityname": "Cboe Volatility Index"}]}
        return rows.get(name, [])

    def databases(self):
        return ["US Equities", "US Equities Delisted", "US Indices", "World Indices", "Economic"]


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
              "%PCREQ": pd.Series(0.6, index=early), "$MOVE": pd.Series(90.0, index=early),
              "$VIX3M": pd.Series(21.0, index=early),
              "$RUT": pd.Series(2000 * np.exp(np.cumsum(rng.normal(0, 0.012, len(early)))), index=early),
              "$BKX": pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.015, len(early)))), index=early)}
    ng = FakeNG(days, stocks, members, extras)
    # Norgate 自己算的 200 日线上方占比：按同样的股票算一遍（0–1 表示），核对应该完全一致
    acc = norgate.BreadthAccumulator(days)
    for t in stocks:
        acc.add(stocks[t], members[t])
    ng.extras["#SPXA200R"] = acc.frame()["above200"].dropna() / 100
    return d, ng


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
    assert fx["found"]["vix3m"][0] == "$VIX3M" and fx["found"]["breadth200"][0] == "#SPXA200R"
    extras = norgate.fetch_extras(ng, fx["found"])
    raw = {"fred": dict(d.fred), "prices": dict(d.prices), "pcr": None, "cboe": dict(d.cboe)}
    out = norgate.merge_into_raw(raw, pd.DataFrame(), extras, fx["found"], {})
    hy = out["fred"]["BAMLH0A0HYM2"]
    base_start = d.fred["BAMLH0A0HYM2"].index[0]
    assert hy.index[0] < base_start and hy[hy.index < base_start].max() == 3.5     # 基点换成百分点
    assert (hy[hy.index >= base_start] == d.fred["BAMLH0A0HYM2"]).all()             # 免费数据有的日子不动
    assert out["norgate_extras"]["hy_oas"]["filled"] > 0
    assert out["prices"]["^MOVE"]["Close"].index[0] < d.prices["^MOVE"].index[0]
    assert out["pcr"].iloc[0] == 0.6
    assert out["cboe"]["VIX3M"].index[0] < d.cboe["VIX3M"].index[0]
    assert raw["cboe"]["VIX3M"] is d.cboe["VIX3M"]
    assert raw["fred"]["BAMLH0A0HYM2"] is d.fred["BAMLH0A0HYM2"]                    # 不改动免费数据本身


def test_fetch_breadth_counts_and_checks(monkeypatch):
    d, ng = fake_world(500)
    b, stats = norgate.fetch_breadth(ng, ng.days, progress=None)
    assert stats["used"] == 510 and stats["never_member_in_window"] == 10
    assert stats["no_price"] == 1 and stats["errors"] == 1
    assert (b["n"] == 500).all()
    monkeypatch.setattr(norgate, "MIN_USED", 500)
    fx = norgate.find_extras(ng)
    ex = norgate.fetch_extras(ng, fx["found"])
    items = {c["item"]: c for c in norgate.checks(b, stats, ex, fx["found"], start="2023-11-01")}
    assert all(c["ok"] for c in list(items.values())[:3])
    assert items["附加数据：MOVE"]["ok"] is False                     # 假数据从 2020 年开始，不满足"1995 年以前"
    core = items["和 Norgate 自己算的 200 日线上方占比核对"]
    assert core["ok"] is True and "相关系数 1.000" in core["detail"]
    trial = {c["item"]: c for c in norgate.checks(b, stats, ex, fx["found"], start="2023-11-01", trial=True)}
    assert trial["附加数据：MOVE"]["ok"] is True                      # 试用版只看有没有，不看起点
    # 利差找不到时只是说明，不算不通过
    fx["found"]["hy_oas"] = None
    ex.pop("hy_oas")
    items = {c["item"]: c for c in norgate.checks(b, stats, ex, fx["found"])}
    assert items["附加数据：高收益 OAS"]["ok"] is None


def _local_env(monkeypatch, tmp_path, ng, d):
    monkeypatch.setitem(sys.modules, "norgatedata", ng)
    monkeypatch.setattr(bdata, "CACHE", tmp_path / ".cache")
    monkeypatch.setattr(local, "NG_CACHE", tmp_path / ".cache" / "norgate.pkl")
    monkeypatch.setattr(local, "OUT", tmp_path / "回测结果")
    monkeypatch.setattr(local, "TRIAL_OUT", tmp_path / "回测结果_试用")
    fred = dict(d.fred)
    fred["DTB3"] = pd.Series(4.0, index=d.prices["^GSPC"].index)
    raw = {"fred": fred, "fred_info": {}, "cboe": d.cboe, "prices": d.prices, "aaii": None, "pcr": None, "cape": None,
           "margin": None, "etf": {}, "_created": "test"}
    log = sources.FetchLog()
    log.add("测试", True, "", "2026-12-03")
    monkeypatch.setattr(bdata, "collect", lambda **kw: (raw, log))
    _no_network(monkeypatch, d)


def _fake_cftc(idx, rng):
    d = pd.date_range(idx[0], idx[-1], freq="W-TUE")
    net = 800_000 + np.cumsum(rng.normal(0, 8_000, len(d)))
    return pd.DataFrame({"date": d, "long": net + 300_000, "short": 300_000.0, "oi": rng.normal(2_000_000, 60_000, len(d))})


def _no_network(monkeypatch, d):
    """第 3 次运行另外要的免费数据和管线记录：换成假数据，不上网。"""
    from backtest import consistency
    idx = d.prices["^GSPC"].index
    rng = np.random.default_rng(5)
    early = pd.bdate_range("2012-01-02", idx[0] - pd.Timedelta(days=1))   # 第八组基础概率用的长历史：在前面接一段假价格
    head = pd.Series(d.prices["^GSPC"]["Close"].iloc[0] * np.exp(-np.cumsum(rng.normal(0, 0.01, len(early)))[::-1]),
                     index=early)
    monkeypatch.setattr(bdata, "spx_long", lambda log, **kw: pd.concat([head, d.prices["^GSPC"]["Close"]]))
    walk = lambda s, v: pd.Series(s * np.exp(np.cumsum(rng.normal(0, v, len(idx)))), index=idx)  # noqa: E731
    extra = {"fred": {"DEXJPUS": walk(140, 0.006), "DGS7": walk(3, 0.01), "DGS10": walk(3.5, 0.01),
                      "DFF": pd.Series(4.0, index=idx), "DFEDTAR": pd.Series(4.0, index=idx[idx < "2024-06-01"]),
                      "IOER": pd.Series(4.1, index=idx), "DTWEXM": walk(100, 0.003),
                      "REAINTRATREARAT10Y": walk(1.5, 0.02).resample("MS").last()},
             "VWEHX": walk(5, 0.003), "cftc": _fake_cftc(idx, rng)}
    monkeypatch.setattr(bdata, "collect_extra", lambda log, refresh=False: extra)
    live = None
    monkeypatch.setattr(consistency, "fetch_live", lambda log=None: (live, {}))


def test_local_trial_mode(monkeypatch, tmp_path, capsys):
    """试用版（只有近 2 年）：自动识别，门槛放宽，结果写到"回测结果_试用"并注明只用来测通。"""
    d, ng = fake_world(500)
    _local_env(monkeypatch, tmp_path, ng, d)
    assert local.main(["--no-open"]) == 0
    assert "试用版" in capsys.readouterr().out
    res = json.loads((tmp_path / "回测结果_试用" / "summary.json").read_text(encoding="utf-8"))
    assert res["trial"] is True
    assert res["date_range"][0] > "2024-08-01"                   # 前 210 个交易日留作起算
    assert "只用来测通" in (tmp_path / "回测结果_试用" / "报告.md").read_text(encoding="utf-8")
    assert not (tmp_path / "回测结果").exists()


def test_local_run_end_to_end(monkeypatch, tmp_path, capsys):
    """第 3 次运行全过程：数据检查补充项、第二到七组、代理版、和管线对数，只输出汇总统计。"""
    d, ng = fake_world(500)
    monkeypatch.setattr(norgate, "TRIAL_IF_AFTER", "2099-01-01")      # 当作完整版
    monkeypatch.setattr(norgate, "MIN_USED", 500)
    _local_env(monkeypatch, tmp_path, ng, d)
    assert local.main(["--start", "2024-01-02", "--no-open", "--quick"]) == 0
    out = capsys.readouterr().out
    assert "短期" not in out and "[year]" not in out                    # 屏幕上不打印任何读数
    res = json.loads((tmp_path / "回测结果" / "summary.json").read_text(encoding="utf-8"))
    for k in ("group2", "group3", "group4", "group5", "group6", "group7", "group8", "group9", "group11", "group12", "group13", "group14", "cftc", "proxy", "proxy_checks", "selfcheck"):
        assert k in res and "error" not in (res[k] if isinstance(res[k], dict) else {}), k
    assert res["selfcheck"]["mismatch"] == 0 and res["selfcheck"]["cond_mismatch"] == 0
    assert res["norgate_breadth"]["used"] == 510
    assert 15 <= len(res["group6"]["rows"]) <= 17                      # 15 个写定的方案 + 两项候选数据（假数据太短时没有）
    assert "error" not in res["proxy"]
    g11 = res["group11"]
    assert [r["code"] for r in g11["rows"]] == ["X0+E0", "X0+E0+修断", "XC+E2+修断"] and g11["definition"]["has_proxy"]
    assert all("fix" in r["official"] or r["official"].get("note") for r in g11["rows"])
    assert "official" in g11["positions"] and "proxy" in g11["positions"]
    assert len(g11["positions"]["proxy"]["rows"]) == 8
    g12 = res["group12"]
    assert [r["code"] for r in g12["rows"]] == ["W20", "W15", "W10", "K17", "A10"] and g12["definition"]["has_proxy"]
    assert g12["selfcheck"]["ok"] and g12["selfcheck"]["vs_run7_official"] == 0 and g12["selfcheck"]["explicit20_proxy"] == 0
    assert all("binding" in r and "proxy" in r["binding"] for r in g12["rows"])
    assert len(g12["positions"]["proxy"]["rows"]) == 6
    g13 = res["group13"]
    assert [r["code"] for r in g13["rows"]] == ["现行", "甲", "乙", "丙"] and g13["definition"]["has_proxy"]
    assert g13["selfcheck"]["bottom_diff"] == 0 and g13["selfcheck"]["thrust_diff"] == 0 and g13["selfcheck"]["ok"]
    assert "run8_days" not in g13["selfcheck"]                        # 第一次运行没有上次的缓存
    g14 = res["group14"]
    assert [r["code"] for r in g14["rows"]] == ["甲", "乙", "丙"] and g14["definition"]["has_proxy"]
    assert all(len(r["robust"]) == 8 and "checks" in r for r in g14["rows"])
    assert {x["name"] for x in g14["positions"]["proxy"]["rows"]} >= {"v0.5 现行做法", "v0.5 + 甲", "v0.5 + R5 降到 40%"}
    assert res["cftc"]["weeks"] > 100
    text = (tmp_path / "回测结果" / "报告.md").read_text(encoding="utf-8")
    assert "state_checks" not in json.dumps(res, ensure_ascii=False)           # 逐日条件只在内存里用，不写出
    for h in ("第十四组：L4、L5 换成价格确认", "14.2 五条标准逐条看", "14.4 1990 年以来每次亮的时候", "14.6 第 ⑤ 条的明细", "第十三组：底部确认为什么漏掉一半以上", "13.2 先查原因", "13.4 初步确认", "CFTC 资管机构持仓：新算法", "第十二组：确认天数", "12.2 五种写法比一比", "12.3 卡点", "12.6 新仓位表配每种写法的代价", "第十一组：修正后复核", "11.2 三种规则比一比", "11.3 修断有没有生效", "11.5 仓位的代价", "第九组：确认后降仓", "第八组：两种判断", "一、要点", "二、第二组", "三、第三组", "四、第四组", "五、第五组", "六、第六组", "七、第七组", "八、代理版", "九、第一组补充"):
        assert h in text, h
    chk = (tmp_path / "回测结果" / "数据检查.md").read_text(encoding="utf-8")
    assert "著名退市股" in chk and "安然" in chk and "幸存者偏差" in chk and "自检" in chk
    # 第二次运行：Norgate 读过的数据和逐日计分都用缓存
    assert local.main(["--start", "2024-01-02", "--no-open", "--quick"]) == 0
    o2 = capsys.readouterr().out
    assert "直接用" in o2 and "用上次的逐日计分" in o2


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


def test_local_trial_without_fred(monkeypatch, tmp_path):
    """FRED 全部下载失败（没有密钥、网站拦截）时也能跑完，只是那些指标缺失。"""
    d, ng = fake_world(500)
    _local_env(monkeypatch, tmp_path, ng, d)
    raw, log = bdata.collect()
    raw["fred"] = {}
    monkeypatch.setattr(bdata, "collect", lambda **kw: (raw, log))
    assert local.main(["--no-open"]) == 0
    assert (tmp_path / "回测结果_试用" / "summary.json").exists()


def test_rereads_when_history_grows(monkeypatch, tmp_path, capsys):
    """试用版读过之后升级成正式订阅（历史变长），再运行时自动重新读，不用 7 天内的旧缓存。"""
    d, ng = fake_world(500)
    _local_env(monkeypatch, tmp_path, ng, d)
    assert local.main(["--no-open"]) == 0
    ng.spx = pd.concat([pd.Series(3000.0, index=pd.bdate_range("2023-06-01", "2023-10-31")), ng.spx])
    capsys.readouterr()
    local.main(["--no-open"])                 # 假数据的股票没有补上更早的日子，检查会不通过；这里只看是否重新读取
    assert "重新读取" in capsys.readouterr().out

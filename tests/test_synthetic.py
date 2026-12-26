"""用合成数据跑通整条计算链（本地无法联网时使用）。"""
import json
import numpy as np
import pandas as pd

from monitor import run, sources
from monitor.indicators import Data
from monitor.scoring import interp, run_level_state, level_of


def synth_etf(bd, growth=0.0005):
    """道富净值历史的合成版：净值不变，份额每天按 growth 增长（即每天净流入占比约 growth）。"""
    from monitor.rules import ETF_FLOWS
    funds = sorted({t for g in ETF_FLOWS["groups"].values() for t in g} | set(ETF_FLOWS["score_basket"]))
    out = {}
    for i, t in enumerate(funds):
        shares = 1e8 * (1 + i) * (1 + growth) ** np.arange(len(bd))
        out[t] = pd.DataFrame({"nav": 100.0, "shares": shares, "tna": shares * 100.0}, index=bd)
    return out


def synth(with_etf=False):
    rng = np.random.default_rng(0)
    bd = pd.bdate_range("2023-11-01", "2026-12-03")
    def walk(start, vol, drift=0.0):
        return pd.Series(start * np.exp(np.cumsum(rng.normal(drift, vol, len(bd)))), index=bd)
    def ohlcv(close):
        return pd.DataFrame({"Open": close * 0.999, "High": close * 1.006, "Low": close * 0.994,
                             "Close": close, "Volume": 1e9 * (1 + rng.random(len(close)))})
    prices = {t: ohlcv(walk(100, 0.01, 0.0003)) for t in sorted(set(sources.INDEX_TICKERS + sources.SECTOR_SPDRS))}
    prices["^GSPC"] = ohlcv(walk(4500, 0.009, 0.0005))
    prices["^MOVE"] = ohlcv(walk(95, 0.02))
    members = {f"S{i:03d}": ohlcv(walk(50, 0.015, 0.0002)) for i in range(450)}
    fred = {}
    lvl = {"BAMLH0A0HYM2": 3.2, "BAMLC0A0CM": 0.9, "BAA10Y": 1.8, "DFII10": 1.9, "DGS2": 4.0, "T10Y3M": 0.3,
           "SOFR": 4.0, "IORB": 4.05, "RRPONTSYD": 200, "DTWEXBGS": 120}
    for sid, v in lvl.items():
        fred[sid] = pd.Series(v + np.cumsum(rng.normal(0, 0.01, len(bd))), index=bd)
    wk = pd.date_range("1993-01-08", "2026-11-27", freq="W-FRI")
    fred["STLFSI4"] = pd.Series(rng.normal(0, 1, len(wk)), index=wk)
    fred["NFCI"] = pd.Series(-0.5 + rng.normal(0, 0.05, len(wk)), index=wk)
    wed = pd.date_range("2018-01-03", "2026-12-02", freq="W-WED")
    fred["WALCL"] = pd.Series(6.6e6 + np.cumsum(rng.normal(0, 1e4, len(wed))), index=wed)
    fred["WTREGEN"] = pd.Series(8e5 + rng.normal(0, 3e4, len(wed)), index=wed)
    sat = pd.date_range("2018-01-06", "2026-11-28", freq="W-SAT")
    fred["ICSA"] = pd.Series(220000 + rng.normal(0, 8000, len(sat)), index=sat)
    ms = pd.date_range("2018-01-01", "2026-11-01", freq="MS")
    fred["SAHMREALTIME"] = pd.Series(0.2 + rng.normal(0, 0.05, len(ms)), index=ms)
    vix = pd.Series(16 + np.abs(np.cumsum(rng.normal(0, 0.3, len(bd)))) % 10, index=bd)
    vix.iloc[-30:-20] = 30  # 制造一段 VIX 期限结构倒挂
    cboe = {"VIX": vix, "VIX3M": vix * 0 + 20, "VVIX": vix * 5, "SKEW": vix * 0 + 140}
    return Data(fred, cboe, prices, members, etf=synth_etf(bd[-300:]) if with_etf else None)


def test_interp():
    assert interp(4, [(3, 0), (5, 50), (8, 100)]) == 25
    assert interp(9, [(3, 0), (5, 50), (8, 100)]) == 100
    assert interp(20, [(25, 0), (16, 50), (11, 100)]) == 50 * (25 - 20) / 9
    assert level_of(19.9) == "L1" and level_of(40) == "L3"


def test_level_state():
    rows = [{"date": i, "systemic_score": 25, "systemic_coverage": 90,
             "triggers": [{"rule": "x", "min_level": "L3"}] if i < 3 else []} for i in range(16)]
    out = run_level_state(rows)
    assert out[2]["level_rule"] == "L3"
    assert out[11]["level_rule"] == "L3" and out[11]["downgrade_days"] == 9 and out[11]["downgrade_floor"] == "L2"
    assert out[12]["level_rule"] == "L2" and out[12]["downgrade_days"] == 0


def test_level_state_seed_continues_count():
    """窗口从降级计数中途开始：带上前一天的状态，结果应与不切窗口时一致。"""
    full = [{"date": i, "systemic_score": 25, "systemic_coverage": 90,
             "triggers": [{"rule": "x", "min_level": "L3"}] if i < 3 else []} for i in range(16)]
    ref = run_level_state([dict(r) for r in full])
    cut = 8
    seed = {k: ref[cut - 1][k] for k in ("level_rule", "downgrade_days", "downgrade_floor")}
    tail = run_level_state([dict(r) for r in full[cut:]], seed)
    assert [r["level_rule"] for r in tail] == [r["level_rule"] for r in ref[cut:]]
    assert [r["downgrade_days"] for r in tail] == [r["downgrade_days"] for r in ref[cut:]]
    # 不带种子就是冷启动：第一天直接取当日等级
    assert run_level_state([dict(r) for r in full[cut:]])[0]["level_rule"] == "L2"


def test_level_state_low_coverage_freezes():
    rows = [{"date": 0, "systemic_score": 45, "systemic_coverage": 90, "triggers": []},
            {"date": 1, "systemic_score": 10, "systemic_coverage": 50, "triggers": []}]
    out = run_level_state(rows)
    assert out[1]["level_rule"] == "L3" and out[1]["downgrade_days"] == 0


def test_hard_trigger_sofr_rule():
    from monitor.scoring import hard_trigger_checks, hard_triggers
    # 月末两三天的跳升（13、12、9bp）：旧规则差一点触发，新规则看 10 日中位数，不触发
    assert not hard_triggers({"sofr_iorb_bp_last3": [13, 12, 11], "sofr_iorb_median10": 3.0})
    # 持续压力：10 日中位数高于 10bp
    t = hard_triggers({"sofr_iorb_bp_last3": [11, 12, 11], "sofr_iorb_median10": 11.0})
    assert t and t[0]["min_level"] == "L3" and "中位数" in t[0]["rule"]
    # 急性压力：连续 3 天高于 25bp（2019 年 9 月那种）
    t = hard_triggers({"sofr_iorb_bp_last3": [33, 315, 45], "sofr_iorb_median10": 8.0})
    assert t and "连续 3 天" in t[0]["rule"]
    assert not hard_triggers({"sofr_iorb_bp_last3": [60, 75, 20], "sofr_iorb_median10": 5.0})
    # 其余几条
    ids = {c["id"]: c for c in hard_trigger_checks({"hy_oas": 8.5, "stlfsi4": 2.0, "stlfsi4_p95": 1.5,
                                                    "vix_term_above1_streak": 5, "sahm": 0.5})}
    assert ids["hy_oas"]["min_level"] == "L4" and ids["stlfsi4"]["min_level"] == "L4"
    assert ids["vix_term"]["triggered"] and ids["sahm"]["triggered"] and not ids["sofr_iorb"]["triggered"]
    assert all(not c["triggered"] for c in hard_trigger_checks({}))


def _day(i, mid, close=110.0, sma=100.0, slope=1.0, a200=60.0, **kw):
    d = {"date": f"d{i:03d}", "mid": mid, "mid_cov": 100, "top": 40.0, "top_cov": 90, "bottom": 10.0, "bottom_cov": 100,
         "level_rule": "L1", "close": close, "sma200": sma, "slope": slope, "above200": a200, "hy3m_chg": -10.0}
    d.update(kw)
    return d


def test_market_state_machine():
    from monitor.state import run_market_state
    days = [_day(i, 70) for i in range(25)]                 # 牛市条件第 20 天满足
    days += [_day(25, 49)]                                   # 跌破 50 → 趋势转换
    days += [_day(26 + i, 55) for i in range(60)]            # 60 个交易日都不满足任何进入条件
    days += [_day(86, 55)]                                   # 观察期满 → 震荡
    out = run_market_state(days)
    assert [d["market_state"] for d in out[:19]] == ["未定"] * 19
    assert out[19]["market_state"] == "牛市" and out[19]["state_event"].startswith("满足牛市")
    assert out[24]["market_state"] == "牛市" and out[24]["state_days"] == 6
    assert out[25]["market_state"] == "趋势转换" and "跌破 50" in out[25]["state_event"] and out[25]["state_prev"] == "牛市"
    assert out[84]["market_state"] == "趋势转换" and out[84]["state_days"] == 60
    assert out[85]["market_state"] == "震荡" and "观察满" in out[85]["state_event"]
    assert out[86]["market_state"] == "震荡" and out[86]["state_days"] == 2


def test_market_state_other_paths():
    from monitor.state import run_market_state
    # 牛市 → 顶部风险高且中期趋势 4 周掉 10 分以上 → 趋势转换（中期趋势仍在 50 以上）
    days = [_day(i, 80) for i in range(25)] + [_day(25, 68, top=72.0)]
    out = run_market_state(days)
    assert out[25]["market_state"] == "趋势转换" and "顶部风险" in out[25]["state_event"]
    # 顶部风险覆盖率不足时不触发
    days = [_day(i, 80) for i in range(25)] + [_day(25, 68, top=72.0, top_cov=50)]
    assert run_market_state(days)[25]["market_state"] == "牛市"
    # 熊市：全部条件满足才进入；满 20 个交易日以后，底部形成达到 60 → 趋势转换
    bear = dict(close=90.0, sma=100.0, slope=-1.0, a200=30.0, level_rule="L3")
    days = [_day(i, 30, **bear) for i in range(39)] + [_day(39, 30, bottom=65.0, **bear)]
    out = run_market_state(days)
    assert out[19]["market_state"] == "熊市" and out[38]["state_days"] == 20 and out[39]["market_state"] == "趋势转换"
    # 熊市缺一条（风险等级 L2 且信用利差在收窄）不进入
    weak = dict(bear, level_rule="L2")
    assert run_market_state([_day(i, 30, **weak) for i in range(25)])[-1]["market_state"] == "未定"
    # 震荡：30 天在 35–60 且 200 日线走平；进入满 10 天后连续 10 天高于 60 才触发转换
    days = [_day(i, 50, slope=0.2) for i in range(30)] + [_day(30 + i, 65, slope=0.2) for i in range(12)]
    out = run_market_state(days)
    assert out[29]["market_state"] == "震荡"
    assert out[38]["market_state"] == "震荡" and out[39]["market_state"] == "趋势转换"
    # 200 日线不平就不算震荡
    assert run_market_state([_day(i, 50, slope=1.0) for i in range(40)])[-1]["market_state"] == "未定"
    # 覆盖率不足或缺数据的日子：状态不变，也不计入天数
    days = [_day(i, 70) for i in range(20)] + [_day(20, 10, mid_cov=50), _day(21, None), _day(22, 70)]
    out = run_market_state(days)
    assert [d["market_state"] for d in out[20:]] == ["牛市"] * 3 and out[22]["state_days"] == 2


def test_market_state_seed_matches_uncut_run():
    from monitor.state import run_market_state
    days = [_day(i, 70) for i in range(25)] + [_day(25, 49)] + [_day(26 + i, 62) for i in range(30)]
    ref = run_market_state([dict(d) for d in days])
    cut = 30
    seed = {"state": ref[cut - 1]["market_state"], "since": ref[cut - 1]["state_since"], "days": ref[cut - 1]["state_days"],
            "prev": ref[cut - 1]["state_prev"], "mids": [d["mid"] for d in days[:cut]]}
    tail = run_market_state([dict(d) for d in days[cut:]], seed)
    assert [d["market_state"] for d in tail] == [d["market_state"] for d in ref[cut:]]
    assert [d["state_days"] for d in tail] == [d["state_days"] for d in ref[cut:]]
    assert ref[-1]["market_state"] == "牛市"                 # 62 连续 20 天后重新满足牛市条件


def test_judge_rules():
    from monitor import judge
    assert judge.move_verdict(0.3, 1.0) == "上涨" and judge.move_verdict(-0.3, 1.0) == "下跌"
    assert judge.move_verdict(0.29, 1.0) == "持平" and judge.move_verdict(0.5, None) is None
    assert judge.fmt_move(-0.8, 1.161) == "下跌 −0.80%（0.7σ）"
    assert judge.signal_short_trend(55) == "偏多" and judge.signal_short_trend(45) == "偏空"
    assert judge.signal_short_trend(50) == "中性"
    assert judge.signal_close_location(0.7) == "偏多" and judge.signal_close_location(0.2) == "偏空"
    t = judge.tendency(["偏多", "偏多", "偏多"], coverage=85)
    assert t["tendency"] == "偏多" and t["confidence"] == "中"       # 三个同向本应为高，校准前封顶为中
    assert judge.tendency(["偏多", "偏空", "偏多"])["confidence"] == "中"
    t = judge.tendency(["偏多", "偏空", "中性"])
    assert t["tendency"] == "中性" and t["confidence"] == "低"
    assert judge.tendency(["偏多", "偏多", "中性"], coverage=60)["confidence"] == "低"
    assert judge.intraday_check("偏空", -0.5, 1.0, True)["result"] == "符合"
    assert judge.intraday_check("偏空", -0.5, 1.0, False)["result"] == "部分符合"
    assert judge.intraday_check("偏空", 0.5, 1.0, True)["result"] == "不符"
    assert judge.intraday_check("中性", 0.1, 1.0, None)["result"] == "符合"
    assert judge.review_day("偏多", 0.5, 1.0, None)["result"] == "正确"
    assert judge.review_day("偏多", -0.5, 1.0, 0.6)["result"] == "过早"
    assert judge.review_day("偏多", -0.5, 1.0, 0.4)["result"] == "误报"
    assert judge.review_day("偏空", 0.5, 1.0, -0.6)["result"] == "过早"
    assert judge.review_day("中性", 1.2, 1.0, None)["result"] == "漏报"
    assert judge.review_day("中性", 0.6, 1.0, None)["result"] == "未兑现"
    assert judge.review_day("偏多", 0.1, 1.0, None)["result"] == "未兑现"
    assert judge.top_label(80, 61) == "触发信号偏高" and judge.top_label(75, 40) == "高脆弱、未触发"
    assert judge.top_label(50, 40) == ""
    assert judge.band("trend", 70) == "强上升趋势" and judge.band("trend", 29.9) == "下降趋势"
    assert judge.band("top", 50) == "风险在积累" and judge.band("bottom", 10) == "未见底部特征"


def test_gate_time_slots():
    import datetime as dt
    from zoneinfo import ZoneInfo
    sys_path_tools()
    import should_run as g
    et = ZoneInfo("America/New_York")

    def at(s):
        return dt.datetime.fromisoformat(s).replace(tzinfo=et)

    done = {"run": {"slot": "evening", "started_et": "2026-12-03 17:16", "complete": True}}
    half = {"run": {"slot": "evening", "started_et": "2026-12-03 17:16", "complete": False}}
    assert g.decide("push", at("2026-12-04 03:00"), None)["run"] is True
    # 早上：只在前一晚不完整时补跑
    assert g.decide("schedule", at("2026-12-04 07:30"), done)["run"] is False
    assert g.decide("schedule", at("2026-12-04 07:30"), half) == {"run": True, "slot": "recheck", "reason": "上一次运行不完整，盘前报告前补跑"}
    assert g.decide("schedule", at("2026-12-04 08:50"), half)["run"] is False        # 离盘前报告太近
    assert g.decide("schedule", at("2026-12-04 09:40"), done)["run"] is False        # 不在任何时段
    # 上午：每天一次
    assert g.decide("schedule", at("2026-12-04 10:45"), done) == {"run": True, "slot": "midday", "reason": "本时段第一次运行"}
    mid = {"run": {"slot": "midday", "started_et": "2026-12-04 10:46", "complete": True}}
    assert g.decide("schedule", at("2026-12-04 11:05"), mid)["run"] is False
    assert g.decide("schedule", at("2026-12-04 11:31"), done)["slot"] == "midday"    # 晚到也跑，把前一交易日的记录补齐
    assert g.decide("schedule", at("2026-12-04 11:31"), done)["run"] is True
    assert g.decide("schedule", at("2026-12-04 15:50"), done)["run"] is False        # 临近收盘不再跑
    # 傍晚：跑到完整为止
    assert g.decide("schedule", at("2026-12-04 16:15"), mid)["run"] is False         # 收盘数据还没稳定
    assert g.decide("schedule", at("2026-12-04 17:15"), mid)["slot"] == "evening"
    eve = {"run": {"slot": "evening", "started_et": "2026-12-04 17:16", "complete": True}}
    eve_half = {"run": {"slot": "evening", "started_et": "2026-12-04 17:16", "complete": False}}
    assert g.decide("schedule", at("2026-12-04 18:45"), eve)["run"] is False
    assert g.decide("schedule", at("2026-12-04 18:45"), eve_half)["run"] is True
    assert g.decide("schedule", at("2026-12-07 17:20"), eve)["run"] is True          # 换了一天
    assert g.decide("schedule", at("2026-12-04 17:40"), eve_half)["run"] is False    # 不完整的刚跑过 24 分钟，先不重跑
    assert g.decide("schedule", at("2026-12-04 20:05"), eve_half)["run"] is True     # 盘后报告之后也继续补，供下一份报告用
    assert g.decide("schedule", at("2026-12-04 23:50"), mid)["slot"] == "evening"    # 傍晚的时间点全被漏掉时，夜里还能跑
    # 周六：只在不完整时补跑
    assert g.decide("schedule", at("2026-12-05 02:30"), eve)["run"] is False
    assert g.decide("schedule", at("2026-12-05 02:30"), eve_half)["slot"] == "weekend"
    assert g.decide("schedule", at("2026-12-05 12:00"), eve_half)["run"] is False
    # 补跑时段：前一晚根本没跑成（结果完整但日期过期）也要补
    stale = {"asof": "2026-12-03", "run": {"slot": "midday", "started_et": "2026-12-04 10:46", "complete": True}}
    fresh = {"asof": "2026-12-04", "run": {"slot": "evening", "started_et": "2026-12-04 17:16", "complete": True}}
    r = g.decide("schedule", at("2026-12-05 02:30"), stale)
    assert r["run"] is True and r["slot"] == "weekend" and "2026-12-03" in r["reason"] and "2026-12-04" in r["reason"]
    assert g.decide("schedule", at("2026-12-05 02:30"), fresh)["run"] is False
    assert g.decide("schedule", at("2026-12-07 07:05"), fresh)["run"] is False       # 周一早上，上一个工作日是周五
    assert g.decide("schedule", at("2026-12-08 07:05"), fresh)["run"] is True        # 周二早上，周一晚上没跑成
    assert g.expected_asof(at("2026-12-07 07:05")).isoformat() == "2026-12-04"
    # 休市日：补跑过一次、结果仍是旧日期，就不再反复跑
    tried = {"asof": "2026-12-03", "run": {"slot": "recheck", "started_et": "2026-12-07 06:10", "complete": True}}
    assert g.decide("schedule", at("2026-12-07 07:05"), tried)["run"] is False
    # 工作流里排的时间点（UTC），加上 0–120 分钟的延迟，冬令时和夏令时都有足够多的点落进各时段
    utc = dt.timezone.utc
    import re
    from pathlib import Path
    wf = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
    crons = re.findall(r'- cron: "([\d,]+) ([\d\-]+) \* \* ([\d\-]+)"', wf)
    assert len(crons) == 5

    def points(day):                      # 这一天（UTC 日期）里所有会触发的时间点
        d = dt.date.fromisoformat(day)
        out = []
        for mins, hours, dows in crons:
            a, _, b = hours.partition("-")
            lo, _, hi = dows.partition("-")
            cron_dow = (d.weekday() + 1) % 7          # cron：周日 0 … 周六 6
            if not int(lo) <= cron_dow <= int(hi or lo):
                continue
            for h in range(int(a), int(b or a) + 1):
                out += [dt.datetime(d.year, d.month, d.day, h, int(m), tzinfo=utc) for m in mins.split(",")]
        return out

    for day in ("2026-12-07", "2026-07-06"):              # 周一：冬令时、夏令时
        nxt = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
        for delay in (0, 30, 60, 90, 120):
            hit = {"recheck": 0, "midday": 0, "evening": 0}
            for p0 in points(day) + points(nxt):
                et_t = (p0 + dt.timedelta(minutes=delay)).astimezone(et)
                if et_t.date().isoformat() == day and g.slot_of(et_t) in hit:
                    hit[g.slot_of(et_t)] += 1
            assert hit["recheck"] >= 3 and hit["midday"] >= 15 and hit["evening"] >= 20, (day, delay, hit)
        # 睡前报告（美东 11:45）之前、盘后报告（美东 20:15）之前，各至少有 4 个不延迟的时间点
        early = [(p0.astimezone(et)) for p0 in points(day) + points(nxt)]
        early = [x for x in early if x.date().isoformat() == day]
        assert sum(g.slot_of(x) == "midday" and x.time() < dt.time(11, 40) for x in early) >= 4
        assert sum(g.slot_of(x) == "evening" and x.time() < dt.time(20, 0) for x in early) >= 10
    for day in ("2026-12-05", "2026-07-11"):              # 周六
        for delay in (0, 30, 60):
            n = sum(g.slot_of((p0 + dt.timedelta(minutes=delay)).astimezone(et)) == "weekend" for p0 in points(day))
            assert n >= 2, (day, delay, n)
    assert g.slot_of(dt.datetime(2026, 12, 8, 0, 30, tzinfo=utc).astimezone(et)) == "evening"
    assert g.slot_of(dt.datetime(2026, 7, 7, 0, 30, tzinfo=utc).astimezone(et)) == "evening"
    # 周六
    assert g.slot_of(dt.datetime(2026, 12, 5, 7, 30, tzinfo=utc).astimezone(et)) == "weekend"
    assert g.slot_of(dt.datetime(2026, 7, 11, 6, 45, tzinfo=utc).astimezone(et)) == "weekend"


def sys_path_tools():
    import sys
    from pathlib import Path
    p = str(Path(__file__).resolve().parents[1] / "tools")
    if p not in sys.path:
        sys.path.insert(0, p)


def test_trim_unclosed_and_cutoff():
    import datetime as dt
    idx = pd.to_datetime(["2026-12-02", "2026-12-03", "2026-12-04"])
    frames = {"A": pd.DataFrame({"Close": [1.0, 2.0, 3.0]}, index=idx)}
    utc = dt.timezone.utc
    # 美东 11:00（盘中）：今天这根不算
    cut = run.session_cutoff(dt.datetime(2026, 12, 4, 16, 0, tzinfo=utc))
    assert cut == dt.date(2026, 12, 3)
    assert run.trim_unclosed(frames, cut) == 1 and len(frames["A"]) == 2
    # 美东 16:29 仍不算，16:30 起算
    assert run.session_cutoff(dt.datetime(2026, 12, 4, 21, 29, tzinfo=utc)) == dt.date(2026, 12, 3)
    assert run.session_cutoff(dt.datetime(2026, 12, 4, 21, 30, tzinfo=utc)) == dt.date(2026, 12, 4)
    # 夏令时：美东 16:30 = 20:30 UTC
    assert run.session_cutoff(dt.datetime(2026, 7, 6, 20, 30, tzinfo=utc)) == dt.date(2026, 7, 6)


def test_rules_rendering_in_sync():
    sys_path_tools()
    import render_rules
    assert render_rules.OUT.exists(), "先运行 python tools/render_rules.py"
    assert render_rules.OUT.read_text(encoding="utf-8") == render_rules.render()


def test_full_run(tmp_path, monkeypatch):
    data = synth()
    monkeypatch.setattr(run, "collect", lambda: (data, sources.FetchLog()))
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setenv("BACKFILL_DAYS", "60")
    monkeypatch.setenv("RUN_EVENT", "schedule")
    monkeypatch.setenv("RUN_SLOT", "evening")
    run.BACKFILL_DAYS = 60
    assert run.main() == 0
    out = json.loads((tmp_path / "latest.json").read_text())
    r = out["readings"]
    for k in ("short_trend", "mid_trend", "top_trigger", "bottom", "systemic"):
        assert r[k]["score"] is not None, k
        assert 0 <= r[k]["score"] <= 100
    assert r["top_fragility"]["score"] is None          # 合成数据里没有估值与情绪指标
    assert r["short_trend"]["missing_external"] == [] and "fl_etf20" in r["short_trend"]["missing_pipeline"]
    assert r["systemic"]["coverage"] == 100.0
    assert out["systemic_level"]["rule_level"] in ("L1", "L2", "L3", "L4", "L5")
    assert out["key_levels"]["^GSPC"]["close_location"] is not None
    # 新增的输出
    assert out["market_state"]["state"] in ("牛市", "熊市", "震荡", "趋势转换", "未定")
    assert out["provisional_state"]["state"] == out["market_state"]["state"]
    assert len(out["hard_trigger_checks"]) == 5
    assert set(out["observations"]) == {"note", "jpy", "cftc_asset_mgr_spx"}   # 观察数据：只记录、不计分
    j = out["judgement"]
    assert j["session"]["result"] in ("上涨", "下跌", "持平") and j["session"]["log_text"]
    assert j["next_session"]["signal_1_short_trend"]["verdict"] in ("偏多", "偏空", "中性")
    assert out["run"]["slot"] == "evening" and out["run"]["complete"] is False      # 合成数据没有认沽/认购比
    assert out["indicators"]["s_margin_yoy"]["status"] == "manual"
    assert out["indicators"]["fl_etf20"]["status"] == "missing"       # 合成数据默认不带道富的份额文件
    pos = out["position"]
    assert pos["tier"] in (1, 2, 3, 4, 5) and pos["exposure_cap_pct"] in (110, 100, 80, 60, 40)
    assert pos["level"] == out["systemic_level"]["rule_level"] and pos["state"] == out["market_state"]["state"]
    assert "prev_tier" in pos and len(pos["table"]) == 5 and set(pos["cap_table"]) == {"牛市", "震荡", "趋势转换", "熊市"}
    assert out["r5"]["status"] in ("成立", "未成立") and "R5" in out["r5"]["text"]
    hist = pd.read_csv(tmp_path / "history" / "readings.csv", dtype={"date": str})
    assert len(hist) == 60 and hist["live"].tolist()[-1] == 1 and hist["live"].sum() == 1
    for c in ("market_state", "state_days", "spx_o2c_pct", "sigma_session_pct", "rules_version", "downgrade_floor",
              "bear_low", "bear_lock", "r5_on"):
        assert c in hist.columns
    first = hist.copy()

    # 第二次运行（推送测试）：同一天的实时标记保留
    monkeypatch.setenv("RUN_EVENT", "push")
    assert run.main() == 0
    hist2 = pd.read_csv(tmp_path / "history" / "readings.csv", dtype={"date": str})
    assert hist2["live"].tolist()[-1] == 1 and len(hist2) == 60

    # 窗口缩短后再跑：窗口之前的行原样保留，窗口内用前一行留下的状态接着算，结果与完整重算一致
    monkeypatch.setenv("BACKFILL_DAYS", "20")
    run.BACKFILL_DAYS = 20
    assert run.main() == 0
    hist3 = pd.read_csv(tmp_path / "history" / "readings.csv", dtype={"date": str})
    assert len(hist3) == 60
    assert set(hist["r5_on"].dropna().astype(int)) <= {0, 1} and hist["r5_on"].notna().all()
    for c in ("level_rule", "downgrade_days", "market_state", "state_days", "bear_low", "bear_lock"):
        assert hist3[c].fillna("").astype(str).tolist() == first[c].fillna("").astype(str).tolist(), c


def test_report_tool_commands(tmp_path, monkeypatch):
    """报告用工具的每个子命令都能在管线结果上跑通。"""
    import subprocess
    import sys
    from pathlib import Path
    data = synth()
    monkeypatch.setattr(run, "collect", lambda: (data, sources.FetchLog()))
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setenv("RUN_EVENT", "schedule")
    run.BACKFILL_DAYS = 40
    assert run.main() == 0
    tool = str(Path(__file__).resolve().parents[1] / "tools" / "report_tool.py")
    env = dict(__import__("os").environ, MONITOR_DATA_DIR=str(tmp_path))

    def call(*args):
        r = subprocess.run([sys.executable, tool, *args], capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr[-800:]
        return r.stdout

    out = call("brief")
    for word in ("== 读数 ==", "硬触发逐条检查", "== 市场状态 ==", "信号一", "== 关键价位 ==", "== 仓位档位", "总敞口上限", "== R5 下跌确认提示",
                 "== ETF 资金流", "未获取（道富的净值历史文件没有取到"):
        assert word in out
    assert "倾向：" in call("premarket", "--signal3", "中性")
    assert "写入日志：" in call("intraday", "--tendency", "偏空", "--open", "7400", "--now", "7370", "--base-case", "yes")
    row = call("logrow")
    assert "维度子分：短期 " in row and "收盘结果" in row and "仓位第 " in row
    assert "准确率" in call("review", "--tendency", "2026-12-01=偏多", "--tendency", "2026-12-02=中性")
    res = call("rescore", "--set", "fl_etf20=0.35@2026-12-03")
    assert "资金流 54.4（1/1）" in res and "覆盖率 100%" in res
    assert "未采用" in call("rescore", "--set", "fl_etf20=0.35@2026-11-01")     # 过期的数字不计分
    assert "没有更早的交易日文件" in call("changes")
    # 造一个前一交易日的文件：把两个维度子分改掉，应分别出现在两个榜里
    prev = json.loads((tmp_path / "latest.json").read_text())
    prev["asof"] = "2026-12-02"
    prev["readings"]["systemic"]["dims"]["credit"]["score"] -= 5        # 今天信用子分更高 → 向风险方向
    prev["readings"]["mid_trend"]["dims"]["price"]["score"] -= 7        # 今天价格子分更高 → 向改善方向
    (tmp_path / "daily" / "2026-12-02.json").write_text(json.dumps(prev, ensure_ascii=False))
    ch = call("changes")
    risk, better = ch.split("向改善方向变化最大的维度")[0], ch.split("向改善方向变化最大的维度")[1]
    assert "系统性风险·信用" in risk and "+5.0" in risk
    assert "中期趋势·价格" in better and "+7.0" in better


def test_json_safe():
    import numpy as np
    out = run.json_safe({"a": float("nan"), "b": [np.float64(1.5), np.int64(2), float("inf")], "c": pd.Timestamp("2026-12-03"),
                         "d": {"e": None, "f": "x"}})
    assert out == {"a": None, "b": [1.5, 2, None], "c": "2026-12-03 00:00:00", "d": {"e": None, "f": "x"}}
    json.dumps(out, allow_nan=False)


def test_position_tiers():
    from monitor.position import build, tier_of
    assert [tier_of("L1", st)[0] for st in ("牛市", "震荡", "未定", "趋势转换", "熊市", None)] == [1, 2, 2, 3, 4, 2]
    assert [tier_of(lv, "牛市")[0] for lv in ("L1", "L2", "L3", "L4", "L5")] == [1, 1, 2, 4, 5]
    assert tier_of("L2", "熊市")[0] == 4 and tier_of("L5", "牛市")[0] == 5 and tier_of(None, "牛市")[0] is None
    p = build("L3", "趋势转换", {"score": 6.1, "coverage": 100}, "L2", "牛市")
    assert (p["tier"], p["exposure_cap_pct"], p["margin"]) == (3, 80, "不允许，逐步还清")
    assert p["changed"] and p["prev_tier"] == 1 and "收紧" in p["change_text"]
    assert "未到 60" in build("L4", "震荡", {"score": 30, "coverage": 100})["value_add_now"]
    assert "例外条件成立" in build("L3", "熊市", {"score": 60, "coverage": 100})["value_add_now"]
    assert "无法判断" in build("L4", "熊市", {"score": 80, "coverage": 50})["value_add_now"]      # 覆盖率不足不算
    assert build(None, "牛市", None)["tier"] is None


def test_etf_flows_in_full_run(tmp_path, monkeypatch):
    """带道富份额数据时：资金流指标计分，面板写进 extra，brief 和 changes 能打印。"""
    import subprocess
    import sys
    from pathlib import Path
    data = synth(with_etf=True)
    monkeypatch.setattr(run, "collect", lambda: (data, sources.FetchLog()))
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setenv("RUN_EVENT", "schedule")
    run.BACKFILL_DAYS = 30
    assert run.main() == 0
    out = json.loads((tmp_path / "latest.json").read_text())
    ind = out["indicators"]["fl_etf20"]
    expect = ((1.0005 ** 20) - 1) * 100                       # 20 天份额增长 ÷ 20 天前净资产
    assert ind["status"] == "ok" and abs(ind["value"] - expect) < 0.01 and ind["data_date"] == "2026-12-03"
    assert out["readings"]["short_trend"]["coverage"] == 100.0
    fl = out["extra"]["etf_flows"]
    assert fl["score"]["funds"] == ["SPY"] and [g["name"] for g in fl["groups"]] == ["宽基", "行业", "信用债", "国债与现金"]
    assert all(not g["missing"] and abs(g["flow20_pct"] - expect) < 0.02 for g in fl["groups"])
    assert abs(fl["funds"]["XLK"]["flow60_pct"] - ((1.0005 ** 60) - 1) * 100) < 0.02 and fl["funds"]["XLK"]["nav_chg20_pct"] == 0
    tool = str(Path(__file__).resolve().parents[1] / "tools" / "report_tool.py")
    env = dict(__import__("os").environ, MONITOR_DATA_DIR=str(tmp_path))
    r = subprocess.run([sys.executable, tool, "brief"], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr[-800:]
    assert "计分指标：SPY 近 20 日净流入" in r.stdout and "国债与现金（BIL、SPTL" in r.stdout
    assert "fl_etf20" not in r.stdout.split("== 没有数值的指标 ==")[1]


def test_worse_rerun_keeps_previous_result(tmp_path, monkeypatch):
    """同一数据日的重跑少了指标（例如成分股宽度没取到），保留上一次的结果，只记下这次尝试。"""
    import copy
    import os as _os
    data = synth()
    holder = {"data": data}
    monkeypatch.setattr(run, "collect", lambda: (holder["data"], sources.FetchLog()))
    monkeypatch.setattr(run, "DATA", tmp_path)
    monkeypatch.setenv("RUN_EVENT", "schedule")
    monkeypatch.setenv("RUN_SLOT", "evening")
    run.BACKFILL_DAYS = 60
    assert run.main() == 0
    first = json.loads((tmp_path / "latest.json").read_text())
    hist1 = (tmp_path / "history" / "readings.csv").read_text()
    assert first["breadth"] is not None

    worse = copy.copy(data)
    worse.constituents = {}
    worse._breadth = None
    holder["data"] = worse
    assert run.main() == 0
    second = json.loads((tmp_path / "latest.json").read_text())
    att = second["run"].pop("last_attempt")
    assert att["kept_previous"] is True and "成分股" in att["reason"]
    assert second == first                                           # 读数原样保留
    assert (tmp_path / "history" / "readings.csv").read_text() == hist1

    # 控制重跑间隔：按这次尝试计时
    import datetime as dt
    from zoneinfo import ZoneInfo
    sys_path_tools()
    import should_run as g
    et = ZoneInfo("America/New_York")
    latest = dict(first, run=dict(first["run"], slot="workflow_dispatch", started_et="2026-12-04 19:51", complete=False,
                                  last_attempt={"slot": "evening", "started_et": "2026-12-04 20:22", "kept_previous": True}))
    at = lambda s: dt.datetime.fromisoformat(s).replace(tzinfo=et)
    assert g.decide("schedule", at("2026-12-04 20:40"), latest)["run"] is False     # 18 分钟前刚试过
    assert g.decide("schedule", at("2026-12-04 21:05"), latest)["run"] is True

    # 强制写入
    monkeypatch.setenv("FORCE_WRITE", "1")
    assert run.main() == 0
    assert json.loads((tmp_path / "latest.json").read_text())["breadth"] is None
    _os.environ.pop("FORCE_WRITE", None)

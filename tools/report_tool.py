"""报告用工具：读数、等级、状态、判定都从数据管线取，报告不手算。

在仓库根目录运行：

  python tools/report_tool.py brief
      打印 data/latest.json 的要点：数据日期与运行是否完整、各读数与维度子分、顶部标签、风险等级与降级进度、
      硬触发逐条检查、市场状态与进入条件、仓位档位、ETF 资金流、当日对账、下一交易日的 σ 与前两个倾向信号、缺失指标。

  python tools/report_tool.py premarket --signal3 偏多|偏空|中性
      盘前倾向与置信度（信号一、二取管线结果，信号三由报告判定后传入），并给出写入日志的"三个信号读数"。

  python tools/report_tool.py intraday --tendency 偏空 --open 7400 --now 7380 --label 11:45 --base-case yes|no
      盘中验证：开盘到报告时点的涨跌、σ 倍数、判定结果，以及写入日志的文字。

  python tools/report_tool.py logrow
      评分日志一行所需的各栏（数字全部来自管线，原样抄入）。

  python tools/report_tool.py changes
      边际变化榜：最新交易日与上一个交易日相比，各读数、维度子分、指标得分的变化，
      分"向风险方向"和"向改善方向"各列前 5 个维度。

  python tools/report_tool.py review --tendency 2026-12-01=偏多 --tendency 2026-12-02=中性 ...
      周报错误复盘：逐日结果（正确 / 误报 / 漏报 / 过早 / 未兑现）与准确率。

  python tools/report_tool.py rescore --set e_beat_reaction=0.4@2026-12-03 [--set 指标=数值@数据日期 ...]
      管线缺某个指标、报告从官方来源拿到时，按同一套规则重算读数与覆盖率（不改仓库里的文件）。

规则数字全部在 monitor/rules.py，这里不重复。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from monitor import judge, position  # noqa: E402
from monitor.rules import (DOWNGRADE_DAYS, JUDGE, LEVEL_NAMES, MAX_AGE_DAYS, MIN_COVERAGE,  # noqa: E402
                           READINGS, RULES_VERSION, SAME_SCORING, TOP_WEIGHTS)
from monitor.scoring import compute_reading, level_of  # noqa: E402

DATA = Path(os.environ.get("MONITOR_DATA_DIR") or ROOT / "data")     # 测试时可指到别的目录
LATEST = DATA / "latest.json"
HISTORY = DATA / "history" / "readings.csv"
# 维度子分在日志里的书写顺序（评分规则页"维度子分写法"）
DIM_ORDER = {
    "short_trend": ("短期", ["price", "breadth", "risk", "flows"]),
    "mid_trend": ("中期", ["price", "breadth", "credit"]),
    "top": ("顶部", [("top_fragility", "valuation"), ("top_fragility", "sentiment"), ("top_trigger", "divergence"),
                   ("top_trigger", "credit_rates"), ("top_trigger", "volatility"), ("top_trigger", "earnings_policy")]),
    "bottom": ("底部", ["panic", "divergence", "thrust", "credit_confirm", "repair"]),
    "systemic": ("系统", ["credit", "funding", "banks", "recession", "contagion"]),
}
# 不由管线采集的指标的频率（用于 rescore 检查时效）；其余按日频
OVERRIDE_FREQ = {"s_margin_yoy": "monthly", "fl_etf20": "daily", "v_cape": "monthly", "v_fwdpe": "weekly",
                 "v_erp": "weekly", "e_eps4w": "weekly", "e_beat_reaction": "weekly", "s_aaii_spread": "weekly",
                 "b_aaii_bear": "weekly", "s_stlfsi": "weekly", "s_nfci": "weekly", "s_netliq13w": "weekly",
                 "s_claims": "weekly", "s_sahm": "monthly", "s_dxy1m": "weekly", "b_stl_from_peak": "weekly"}


def load() -> dict:
    if not LATEST.exists():
        sys.exit("找不到 data/latest.json：数据管线不可用")
    return json.loads(LATEST.read_text(encoding="utf-8"))


def n(v, d=1):
    return "未获取" if v is None else f"{v:.{d}f}"


def fmt_reading(r: dict) -> str:
    dims = "；".join(f"{d['name']} {n(d['score'])}（{d['valid']}/{d['total']}）" for d in r["dims"].values())
    tag = "【低置信度】" if r["low_confidence"] else ""
    return f"{r['name']} {n(r['score'])}{tag}　覆盖率 {r['coverage']:.0f}%　{dims}"


def cmd_brief(a):
    L = load()
    run, j, lvl, ms = L.get("run", {}), L["judgement"], L["systemic_level"], L["market_state"]
    p = print
    p(f"规则版本 {L['rules_version']}　数据日期（asof）{L['asof']}　生成于 {L['generated_utc']}（美东 {run.get('started_et', '?')} 开始，"
      f"时段 {run.get('slot') or run.get('event')}）")
    p("运行完整" if run.get("complete") else "运行不完整：" + "；".join(run.get("issues", [])))
    for w in run.get("warnings", []):
        p("  提示：" + w)
    att = run.get("last_attempt") or {}
    if att.get("kept_previous"):
        p(f"  提示：美东 {att.get('started_et', '?')} 那次重跑的结果比现有的差，没有采用（{att.get('reason', '')}）；"
          "以上读数仍是上面这次运行的")
    p("\n== 读数 ==")
    R = L["readings"]
    for k in ("short_trend", "mid_trend", "top_fragility", "top_trigger", "bottom", "systemic"):
        p(fmt_reading(R[k]))
    t = L["top_risk"]
    p(f"顶部风险 {n(t['score'])} = {TOP_WEIGHTS['fragility']} × 脆弱度 {n(t['fragility'])} + {TOP_WEIGHTS['trigger']} × 触发信号 "
      f"{n(t['trigger'])}　覆盖率 {t.get('coverage', 0):.0f}%　标签：{t.get('label') or '无'}")
    b = j["bands"]
    p("解读区间：" + "；".join(f"{lab} {b[k] or '未获取'}" for lab, k in (("短期", "short_trend"), ("中期", "mid_trend"),
                                                                       ("顶部风险", "top_risk"), ("底部", "bottom"))))
    if j.get("trend_conflict"):
        p("短期与中期方向相反：" + j["trend_conflict"])
    for x in j.get("narrow_rally", []):
        p("窄幅上涨：" + x)
    for x in j.get("single_dimension", []):
        p(f"单维度信号，未确认：{x['reading']} {x['reading_score']}，只有{x['dimension']}子分 {x['dimension_score']} 达到 "
          f"{JUDGE['single_dim_extreme']}")
    p(f"标普距 52 周高点回撤 {n(j.get('spx_drawdown_pct'), 2)}%："
      + ("展开底部形成与下跌性质分析" if j.get("bottom_expand") else f"不足 {JUDGE['bottom_expand_drawdown']}%，各写一行"))

    p("\n== 系统性风险等级 ==")
    p(f"规则等级 {lvl['rule_level']}（{lvl.get('rule_level_name')}）　加权分对应 {lvl['weighted_level']}　当日等级 {lvl['computed_level']}　"
      f"降级进度 {lvl['downgrade_progress']}" + (f"（期满降到 {lvl['downgrade_to']}）" if lvl.get("downgrade_to") else ""))
    p("降级规则：" + lvl.get("downgrade_rule", ""))
    if lvl.get("last_trigger_dates_in_window"):
        p("窗口内硬触发最后成立日：" + "；".join(f"{k} {v}" for k, v in lvl["last_trigger_dates_in_window"].items()))
    p("硬触发逐条检查：")
    for c in L["hard_trigger_checks"]:
        extra = ""
        if c["id"] == "sofr_iorb":
            extra = f"；近 3 日 {c.get('last3')}"
        if c["id"] == "vix_term":
            extra = f"；已连续 {c.get('streak_days')} 天大于 1"
        val = "未获取" if c["value"] is None else f"{c['value']}{' ' + c['unit'] if c.get('unit') else ''}"
        p(f"  {'【成立】' if c['triggered'] else '未成立'} {c['rule']}：当前 {val}，阈值 {c['threshold']}{extra}，数据日期 {c.get('data_date')}")

    p("\n== 市场状态 ==")
    lc = ms.get("last_change") or {}
    p(f"{ms['state']}　自 {ms.get('since') or '窗口之前'} 起第 {ms.get('trading_days_in_state')} 个交易日"
      + (f"　此前为{ms['previous_state']}" if ms.get("previous_state") else "")
      + (f"　最近一次变化 {lc.get('date')}：{lc.get('reason')}" if lc else ""))
    if ms.get("observation_days_left") is not None:
        p(f"观察期还剩 {ms['observation_days_left']} 个交易日")
    p(ms.get("explain", ""))
    for st, checks in (ms.get("entry_checks") or {}).items():
        ok = sum(1 for c in checks if c["ok"])
        p(f"  {st}进入条件 {ok}/{len(checks)}：" + "；".join(f"{'✓' if c['ok'] else '✗'} {c['cond']}（{c['value']}）" for c in checks))

    pos = L.get("position") or {}
    p(f"\n== 仓位档位（你 {pos.get('confirmed', '?')} 确认的纪律；系统不读持仓，不是买卖建议）==")
    if pos.get("tier") is None:
        p(pos.get("basis") or "管线结果里没有仓位档位（旧版数据）")
    else:
        p(f"第 {pos['tier']} 档（{pos['when']}）：总敞口上限 {pos['exposure_cap_pct']}%　融资：{pos['margin']}　"
          f"价值仓补仓：{pos['value_add_now']}")
        p("依据：" + pos["basis"])
        if pos.get("changed"):
            p("较前一交易日：" + pos["change_text"])
        elif pos.get("prev_tier") is not None:
            p("较前一交易日：未变")
        wk = last_week_tier(L["asof"])
        if wk:
            p(wk)

    r5 = L.get("r5")
    if r5:
        p("\n== R5 下跌确认提示（只作提示，不改变仓位档位）==")
        p(r5.get("text") or f"无法判断：{r5.get('reason')}")

    fl = (L.get("extra") or {}).get("etf_flows")
    p("\n== ETF 资金流（道富 SPDR 系列，按每日份额 × 净值计算）==")
    if not fl:
        p("未获取（道富的净值历史文件没有取到，或数据日超过 6 天）")
    else:
        sc = fl["score"]
        p(f"数据日期 {fl['date']}（通常在下一个交易日上午更新，所以可能比 asof 早一天）")
        p(f"计分指标：{'、'.join(sc['funds'])} 近 {sc['window']} 日净流入 {sc['flow_bn']:+.2f} 十亿美元，占 {sc['window']} 日前净资产 "
          f"{sc['flow_pct']:+.2f}%")
        p("分组（净流入占比 %，括号内为十亿美元）：")
        for g in fl["groups"]:
            cells = "　".join(f"{k} 日 {n(g.get(f'flow{k}_pct'), 2)}%（{n(g.get(f'flow{k}_bn'), 2)}）" for k in (5, 20, 60))
            p(f"  {g['name']}（{'、'.join(g['funds']) or '无'}；净资产 {n(g['aum_bn'])}）：{cells}"
              + (f"　缺：{'、'.join(g['missing'])}" if g.get("missing") else ""))
        p("各基金近 20 日（净流入占比 % / 净值涨跌 %）："
          + "；".join(f"{t} {n(v.get('flow20_pct'), 2)} / {n(v.get('nav_chg20_pct'), 2)}" for t, v in fl["funds"].items()))
        p("范围：" + fl["not_covered"] + "；这些只能上网查，查到的只作文字解读。")

    s, nx = j["session"], j["next_session"]
    p("\n== 当日对账（asof 这个交易日）==")
    p(f"{s['date']} 标普开盘到收盘 {n(s['open_to_close_pct'], 2)}%，σ = {n(s['sigma_pct'], 3)}%（VIX {s.get('sigma_vix_date')} 收盘 ÷ "
      f"{JUDGE['sigma_divisor']}），结果：{s.get('log_text') or '无法判定'}")
    p(f"收盘位置 {n(s['close_location'], 3)}（{s.get('close_strength')}）　成交量相对前一交易日 {n(s['volume_vs_prev'], 3)}　"
      f"放量下跌日：{'是' if s.get('distribution_day') else '否'}")
    p("\n== 下一个交易日 ==")
    p(f"预期波幅 σ = {n(nx['sigma_pct'], 3)}%（VIX {nx.get('sigma_vix_date')} 收盘）")
    s1, s2 = nx["signal_1_short_trend"], nx["signal_2_close_location"]
    p(f"信号一 短期趋势 {n(s1['value'])} → {s1['verdict']}；信号二 收盘位置 {n(s2['value'], 3)} → {s2['verdict']}；信号三由盘前报告判定")

    p("\n== 关键价位 ==")
    for tkr, k in (L.get("key_levels") or {}).items():
        p(f"{tkr} {k['date']}：开 {k['open']} 高 {k['high']} 低 {k['low']} 收 {k['close']}（{k['change_pct']:+.2f}%）　"
          f"20 日线 {k['sma20']}　50 日线 {k['sma50']}　200 日线 {k['sma200']}　52 周收盘高点 {k['high_52w']}")

    p("\n== 没有数值的指标 ==")
    miss = [(i, v) for i, v in L["indicators"].items() if v["status"] != "ok"]
    for i, v in miss:
        why = {"missing": "管线未取到", "manual": "人工录入的数据缺失或过期", "external": "管线不采集"}[v["status"]]
        p(f"  {i} {v['name']}（{v['reading']}·{v['dimension']}）：{why}")
    if not miss:
        p("  无")
    bad = [e for e in L.get("fetch_log", []) if not e["ok"]]
    if bad:
        p("\n== 失败的数据源 ==")
        for e in bad:
            p(f"  {e['source']}：{e['detail'][:100]}")


def last_week_tier(asof: str) -> str | None:
    """上周最后一个交易日落在哪一档（按 readings.csv 当天的规则等级和市场状态查表），周报比较用。"""
    if not HISTORY.exists():
        return None
    d = dt.date.fromisoformat(asof)
    monday = d - dt.timedelta(days=d.weekday())
    rows = [r for r in read_history() if r["date"] < monday.isoformat()]
    if not rows:
        return None
    r = rows[-1]
    tier, cap = position.tier_of(r.get("level_rule") or None, r.get("market_state") or None)
    if tier is None:
        return None
    return f"上周最后一个交易日（{r['date']}，{r.get('level_rule')}、{r.get('market_state') or '状态缺失'}）：第 {tier} 档，上限 {cap}%"


def cmd_premarket(a):
    L = load()
    nx = L["judgement"]["next_session"]
    s1, s2 = nx["signal_1_short_trend"], nx["signal_2_close_location"]
    res = judge.tendency([s1["verdict"], s2["verdict"], a.signal3], coverage=s1.get("coverage"))
    print(f"数据日期 {L['asof']}　今日预期波幅 σ = {n(nx['sigma_pct'], 3)}%（VIX {nx.get('sigma_vix_date')} 收盘 ÷ {JUDGE['sigma_divisor']}）")
    print(f"倾向：{res['tendency']}　置信度：{res['confidence']}" + ("　（" + "；".join(res["notes"]) + "）" if res["notes"] else ""))
    print(f"三个信号读数：短期 {n(s1['value'], 0)} {s1['verdict']} / 收盘位置 {n(s2['value'], 2)} {s2['verdict']} / 事件{a.signal3}")
    k = (L.get("key_levels") or {}).get("^GSPC") or {}
    if k and nx.get("sigma_pct"):
        c, sg = k["close"], nx["sigma_pct"] / 100
        m = JUDGE["move_sigma"]
        print(f"以前收 {c} 为基准：±{m}σ = {c * (1 - m * sg):.1f} / {c * (1 + m * sg):.1f}；±1σ = {c * (1 - sg):.1f} / {c * (1 + sg):.1f}")


def cmd_intraday(a):
    L = load()
    sigma = L["judgement"]["next_session"]["sigma_pct"]
    if not sigma:
        sys.exit("管线没有 σ：按评分规则页，拿不到 VIX 时按 1.0% 计并注明")
    pct = (a.now / a.open - 1) * 100
    base = {"yes": True, "no": False}.get(a.base_case)
    res = judge.intraday_check(a.tendency, pct, sigma, base)
    sign = "+" if pct > 0 else ("−" if pct < 0 else "")
    print(f"开盘 {a.open} → {a.label} {a.now}：{sign}{abs(pct):.2f}%，σ = {sigma:.3f}%，{abs(pct) / sigma:.1f}σ，走势判定：{res['move']}")
    print(f"盘中验证：{res['result']}")
    print(f"写入日志：{res['result']}：开盘→{a.label} {sign}{abs(pct):.2f}%（{abs(pct) / sigma:.1f}σ）")


def cmd_logrow(a):
    L = load()
    R, lvl, ms, t = L["readings"], L["systemic_level"], L["market_state"], L["top_risk"]

    def dim(rk, dk):
        return n(R[rk]["dims"][dk]["score"], 0).replace("未获取", "—")

    parts = []
    for key, (label, dims) in DIM_ORDER.items():
        vals = [dim(*d) if isinstance(d, tuple) else dim(key, d) for d in dims]
        parts.append(f"{label} " + "/".join(vals))
    trig = "；".join(x["rule"] for x in lvl["hard_triggers_today"]) or "无"
    pos = L.get("position") or {}
    tier_text = f"；仓位第 {pos['tier']} 档，上限 {pos['exposure_cap_pct']}%" if pos.get("tier") else ""
    level_text = (f"{lvl['rule_level']}（加权分对应 {lvl['weighted_level']}；降级进度 {lvl['downgrade_progress']}；今日硬触发：{trig}"
                  f"{tier_text}）")
    cov = (f"短期 {R['short_trend']['coverage']:.0f}% / 中期 {R['mid_trend']['coverage']:.0f}% / 脆弱度 {R['top_fragility']['coverage']:.0f}% / "
           f"触发 {R['top_trigger']['coverage']:.0f}% / 底部 {R['bottom']['coverage']:.0f}% / 系统 {R['systemic']['coverage']:.0f}%")
    state = ms["state"] + (f"（自 {ms['since']}）" if ms.get("since") else "")
    row = [("美东日期", L["asof"]), ("市场状态", state), ("风险等级", level_text),
           ("短期趋势", n(R["short_trend"]["score"])), ("中期趋势", n(R["mid_trend"]["score"])),
           ("顶部风险", n(t["score"])), ("顶部脆弱度", n(t["fragility"])), ("顶部触发", n(t["trigger"])),
           ("底部形成", n(R["bottom"]["score"])), ("系统性风险", n(R["systemic"]["score"])),
           ("覆盖率", cov), ("维度子分", "；".join(parts))]
    print(f"评分日志一行（规则 {L['rules_version']}，数字全部来自数据管线，原样抄入；悉尼时间和一句话结论由报告填写）：")
    for k, v in row:
        print(f"  {k}：{v}")
    s = L["judgement"]["session"]
    print(f"\n盘前判断记录的“收盘结果”栏（{s['date']}）：{s.get('log_text') or '无法判定'}")


# 分数升高代表风险增加的读数；趋势类相反；底部形成不分方向，单列
RISK_UP = {"top_fragility", "top_trigger", "systemic"}
RISK_DOWN = {"short_trend", "mid_trend"}


def cmd_changes(a):
    L = load()
    asof = L["asof"]
    days = sorted(p.stem for p in (DATA / "daily").glob("*.json") if p.stem < asof)
    if not days:
        print("data/daily/ 里没有更早的交易日文件，无法比较；改用 data/history/readings.csv 里前一交易日的读数")
        return
    P = json.loads((DATA / "daily" / f"{days[-1]}.json").read_text(encoding="utf-8"))
    print(f"比较 {asof}（规则 {L['rules_version']}）与 {P['asof']}（规则 {P.get('rules_version')}）")
    if L["rules_version"] != P.get("rules_version"):
        if {L["rules_version"], P.get("rules_version")} <= set(SAME_SCORING):
            print("两天的规则版本不同，但六个读数的算法没变，读数可以直接比较；变的是熊市的进出条件、仓位上限表和顶部标签的名字")
        else:
            print("注意：两天的规则版本不同，下面的变化里含规则改动的影响，报告里要写明")
    print("\n读数变化：")
    for k, r in L["readings"].items():
        o = (P.get("readings") or {}).get(k) or {}
        d = None if r["score"] is None or o.get("score") is None else r["score"] - o["score"]
        print(f"  {r['name']} {n(r['score'])}（前一日 {n(o.get('score'))}，{'—' if d is None else f'{d:+.1f}'}）")
    t, o = L["top_risk"]["score"], (P.get("top_risk") or {}).get("score")
    print(f"  顶部风险 {n(t)}（前一日 {n(o)}，{'—' if t is None or o is None else f'{t - o:+.1f}'}）")
    pos, ppos = L.get("position") or {}, P.get("position") or {}
    if pos.get("tier"):
        if pos.get("changed"):
            print(f"\n仓位档位：{pos['change_text']}")
        else:
            print(f"\n仓位档位：第 {pos['tier']} 档（上限 {pos['exposure_cap_pct']}%），较前一交易日未变"
                  + ("" if ppos.get("tier") or pos.get("prev_tier") else "（前一日的文件里没有档位）"))
    fl, pfl = (L.get("extra") or {}).get("etf_flows"), (P.get("extra") or {}).get("etf_flows")
    if fl:
        now_v, old_v = fl["score"]["flow_pct"], (pfl or {}).get("score", {}).get("flow_pct")
        print(f"ETF 资金流（{'、'.join(fl['score']['funds'])} 近 {fl['score']['window']} 日净流入占比，数据日 {fl['date']}）：{now_v:+.2f}%"
              + (f"（前一日文件 {old_v:+.2f}%，数据日 {pfl['date']}）" if old_v is not None else "（前一日文件里没有）"))
    moves, bottom = [], []
    for k, r in L["readings"].items():
        for dk, d in r["dims"].items():
            od = (((P.get("readings") or {}).get(k) or {}).get("dims") or {}).get(dk) or {}
            if d["score"] is None or od.get("score") is None:
                continue
            diff = round(d["score"] - od["score"], 1)
            item = (f"{r['name']}·{d['name']}", d["score"], od["score"], diff)
            if k in RISK_UP:
                moves.append((diff, item))
            elif k in RISK_DOWN:
                moves.append((-diff, item))
            else:
                bottom.append(item)
    worse = sorted([m for m in moves if m[0] > 0], key=lambda m: -m[0])[:5]
    better = sorted([m for m in moves if m[0] < 0], key=lambda m: m[0])[:5]
    for title, rows in (("向风险方向变化最大的维度", worse), ("向改善方向变化最大的维度", better)):
        print(f"\n{title}（趋势类下降、顶部与系统性风险类上升算向风险方向）：")
        for _s, (name, now, old, diff) in rows:
            print(f"  {name} {now}（前一日 {old}，{diff:+.1f}）")
        if not rows:
            print("  无")
    print("\n底部形成各维度（不分方向）：")
    for name, now, old, diff in bottom:
        print(f"  {name} {now}（前一日 {old}，{diff:+.1f}）")
    ind = []
    for i, v in L["indicators"].items():
        o = (P.get("indicators") or {}).get(i) or {}
        if v["score"] is None or o.get("score") is None or v["score"] == o["score"]:
            continue
        ind.append((abs(v["score"] - o["score"]), f"{v['reading']}·{v['name']}：数值 {o.get('value')} → {v['value']}，"
                                                  f"得分 {o['score']} → {v['score']}（{v['score'] - o['score']:+.1f}）"))
    print("\n得分变化最大的指标：")
    for _d, line in sorted(ind, key=lambda x: -x[0])[:8]:
        print("  " + line)
    if not ind:
        print("  无")


def read_history() -> list[dict]:
    if not HISTORY.exists():
        sys.exit("找不到 data/history/readings.csv")
    with open(HISTORY, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cmd_review(a):
    hist = read_history()
    idx = {r["date"]: i for i, r in enumerate(hist)}
    counts, rows = {}, []
    for item in a.tendency:
        date, _, tend = item.partition("=")
        if date not in idx:
            rows.append((date, tend, "无法判定", "历史表里没有这一天"))
            continue
        i = idx[date]
        r = hist[i]
        o2c, sigma, close = _f(r.get("spx_o2c_pct")), _f(r.get("sigma_session_pct")), _f(r.get("spx_close"))
        nxt = hist[i + JUDGE["early_days"]] if i + JUDGE["early_days"] < len(hist) else None
        next2 = None if (nxt is None or close is None or _f(nxt.get("spx_close")) is None) else (
            _f(nxt["spx_close"]) / close - 1) * 100
        res = judge.review_day(tend, o2c, sigma, next2)
        counts[res["result"]] = counts.get(res["result"], 0) + 1
        detail = f"{res.get('text') or ''}" + (f"；之后 {JUDGE['early_days']} 个交易日累计 {next2:+.2f}%" if next2 is not None else "")
        rows.append((date, tend, res["result"], detail + ("；" + res["note"] if res.get("note") else "")))
    print("日期　倾向　结果　依据")
    for r in rows:
        print("　".join(r))
    skipped = counts.pop("无法判定", 0)
    judged = sum(counts.values())
    if judged:
        print(f"\n可判定 {judged} 天：" + "，".join(f"{k} {v}" for k, v in counts.items())
              + f"；准确率 = 正确 ÷ 可判定天数 = {counts.get('正确', 0) / judged:.0%}"
              + (f"；另有 {skipped} 天无法判定，不计入" if skipped else ""))
    elif skipped:
        print(f"\n{skipped} 天全部无法判定")


def cmd_rescore(a):
    L = load()
    asof = dt.date.fromisoformat(L["asof"])
    ind, known = {}, {}
    for spec in READINGS.values():
        for _dn, _w, items in spec["dims"].values():
            for iid, iname, *_ in items:
                known[iid] = iname
    for iid, v in L["indicators"].items():
        if v["status"] != "ok":
            continue
        ind[iid] = {"fixed_score": v["fixed_score"]} if v.get("fixed_score") is not None else {"value": v["value"]}
    for item in a.set or []:
        try:
            iid, rest = item.split("=", 1)
            val, date = rest.split("@", 1)
            val, d = float(val), dt.date.fromisoformat(date)
        except ValueError:
            sys.exit(f"写法不对：{item}（应为 指标=数值@数据日期，如 e_beat_reaction=0.4@2026-12-03）")
        if iid not in known:
            sys.exit(f"规则里没有指标 {iid}")
        age, limit = (asof - d).days, MAX_AGE_DAYS[OVERRIDE_FREQ.get(iid, "daily")]
        if age < 0:
            sys.exit(f"{iid} 的数据日期 {d} 晚于 asof {asof}")
        if age > limit:
            print(f"【未采用】{iid} {known[iid]}：数据日期 {d} 距 asof {age} 天，超过时效 {limit} 天，按规则记未获取")
            continue
        was = L["indicators"][iid]
        print(f"采用 {iid} {known[iid]} = {val}（数据日期 {d}；管线原值 {was['value']}，状态 {was['status']}）")
        if was["status"] == "ok":
            print("  注意：管线已有这个指标的数值。只有管线数值明显有误、且有官方来源时才覆盖，并在报告里写明。")
        if iid in ("s_hy", "s_stlfsi", "s_sofr_iorb", "s_vix_term", "s_sahm"):
            print("  注意：这个指标同时用于硬触发；硬触发是否成立以 brief 的逐条检查为准，这里不重判。")
        ind[iid] = {"value": val}
    out = {k: compute_reading(k, ind) for k in READINGS}
    frag, trig = out["top_fragility"]["score"], out["top_trigger"]["score"]
    top = None if frag is None or trig is None else round(TOP_WEIGHTS["fragility"] * frag + TOP_WEIGHTS["trigger"] * trig, 1)
    print(f"\n重算结果（规则 {RULES_VERSION}，括号内为管线原值）：")
    for k, r in out.items():
        o = L["readings"][k]
        print(f"  {fmt_reading(r)}　（原 {n(o['score'])}，覆盖率 {o['coverage']:.0f}%）")
    print(f"  顶部风险 {n(top)}（原 {n(L['top_risk']['score'])}）　标签：{judge.top_label(frag, trig) or '无'}")
    sys_new, sys_old = out["systemic"]["score"], L["readings"]["systemic"]["score"]
    if sys_new != sys_old:
        lv = L["systemic_level"]
        print(f"  系统性风险加权分对应等级 {level_of(sys_new)}（管线规则等级 {lv['rule_level']}，降级进度 {lv['downgrade_progress']}）："
              f"高于规则等级则当天升级；低于时不改规则等级，降级计数以管线为准（连续 {DOWNGRADE_DAYS} 个交易日）")
    low = [r["name"] for r in out.values() if r["coverage"] < MIN_COVERAGE]
    if low:
        print("  低置信度（覆盖率低于 %d%%）：%s" % (MIN_COVERAGE, "、".join(low)))
    if a.json:
        Path(a.json).write_text(json.dumps({"readings": out, "top_risk": top}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写入 {a.json}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("brief").set_defaults(fn=cmd_brief)
    p = sub.add_parser("premarket")
    p.add_argument("--signal3", required=True, choices=[judge.BULLISH, judge.BEARISH, judge.NEUTRAL])
    p.set_defaults(fn=cmd_premarket)
    p = sub.add_parser("intraday")
    p.add_argument("--tendency", required=True, choices=[judge.BULLISH, judge.BEARISH, judge.NEUTRAL])
    p.add_argument("--open", type=float, required=True)
    p.add_argument("--now", type=float, required=True)
    p.add_argument("--label", default="11:45")
    p.add_argument("--base-case", choices=["yes", "no", "unknown"], default="unknown")
    p.set_defaults(fn=cmd_intraday)
    sub.add_parser("logrow").set_defaults(fn=cmd_logrow)
    sub.add_parser("changes").set_defaults(fn=cmd_changes)
    p = sub.add_parser("review")
    p.add_argument("--tendency", action="append", required=True, metavar="YYYY-MM-DD=倾向")
    p.set_defaults(fn=cmd_review)
    p = sub.add_parser("rescore")
    p.add_argument("--set", action="append", metavar="指标=数值@数据日期")
    p.add_argument("--json", help="把重算结果另存为 JSON 文件")
    p.set_defaults(fn=cmd_rescore)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()

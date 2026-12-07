"""第八组（两种判断）的报告段落。只用汇总统计；逐次列出的回调只有标普的日期、跌幅和各规则是否成立。"""
from __future__ import annotations

from .group8 import CAPS, CHECKPOINTS, RULE_NAMES, RULES, WARN_SIGNALS, _kname

KS = [_kname(k) for k in CHECKPOINTS]


def _t(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        out.append("| " + " | ".join("—" if v is None else str(v) for v in r) + " |")
    return "\n".join(out)


def _pc(v):
    return "—" if v is None else f"{v}%"


def _since(b):
    f = (b or {}).get("from")
    return f"{f[:4]} 年以来" if f else "回测区间内"


def _pp(v):
    return "—" if v is None else (f"多 {v} 个百分点" if v >= 0 else f"少 {-v} 个百分点")


def _yn(v):
    return "—" if v is None else ("是" if v else "否")


def _frac(a, b):
    return "—" if b in (None, 0) else f"{a}/{b}"


def render(g: dict) -> list:
    L = ["## 第八组：两种判断（第 4 次运行新增，先看这一节）\n"]
    if not g or "error" in g:
        L.append(f"没有算出来：{(g or {}).get('error', '没有结果')}\n")
        return L
    d = g.get("definition", {})
    L.append("> 规则、判断点和采用条件都在跑之前写进了设计说明书第 12.1 节第八组，跑完没有改。"
             f"回调 = 标普收盘距 52 周最高收盘的回撤第一次达到 5% 开始、重新创 52 周新高结束；"
             f"判断点 = 跌幅第一次达到 {'、'.join(d.get('checkpoints', KS))} 的那一天；"
             f"跌得深 = 最终跌幅达到 {d.get('deep', '15%')}（{d.get('deep2', '20%')} 只作参考）。"
             f"{d.get('select_end', '2007-12-31')[:4]} 年以前的回调用来选，之后的用来验。\n")
    L += _summary(g)
    L += _base(g)
    L += _judge(g)
    L += _path(g)
    L += _sim(g)
    L += _warning(g)
    L += _episodes(g)
    L += _diag(g)
    return L


# ------------------------------------------------------------------ 要点
def _summary(g) -> list:
    L = ["### 8.1 要点\n"]
    b = (g.get("base_1990") or {}).get("checkpoints", {})
    since = _since(g.get("base_1990"))
    parts = []
    for k in KS:
        x = (b.get(k) or {}).get("15%") or {}
        if x.get("n"):
            parts.append(f"跌到 {k} 的 {x['n']} 次里 {x['deep']} 次最终跌到 15%（{_pc(x['pct'])}）")
    if parts:
        L.append(f"- 不看系统（{since}）：{'；'.join(parts)}。这是任何判断要超过的起点。")
    adopted = [(k, r) for k in KS for r in RULES if ((g.get("judge") or {}).get(k, {}).get(r) or {}).get("adopt")]
    if adopted:
        L.append("- 第二种判断达到采用条件的：" + "、".join(f"{RULE_NAMES[r]}（判断点 {k}）" for k, r in adopted) + "。")
    else:
        L.append("- 第二种判断：5 条规则 × 3 个判断点，没有一个同时满足四条采用条件。")
    best = []
    for k in KS:
        rows = [(r, (g.get("judge") or {}).get(k, {}).get(r) or {}) for r in RULES]
        rows = [(r, x) for r, x in rows if x.get("p_flag_pct") is not None and (x.get("hit_pct") or 0) >= 50]
        if rows:
            r, x = max(rows, key=lambda t: (t[1]["p_flag_pct"], t[1].get("hit_pct") or 0))
            best.append(f"判断点 {k}：{RULE_NAMES[r]} 成立时 {_pc(x['p_flag_pct'])} 跌深（不成立时 {_pc(x['p_noflag_pct'])}），"
                        f"认出 {x['flagged_deep']}/{x['deep']} 次跌深，误报 {x['false']} 次")
    if best:
        L.append("- 命中过半的规则里，成立时跌深比例最高的：" + "；".join(best) + "。")
    sims = [s for s in g.get("sim", []) if s.get("adopt")]
    if sims:
        L.append("- 降仓方案达到采用条件的：" + "、".join(f"{s['rule']}·{s['k']}·上限 {s['cap']}%" for s in sims) + "。")
    else:
        L.append("- 降仓方案：没有达到采用条件的（只有第二种判断先过关的规则才有资格）。")
    ts = g.get("top_sim") or {}
    L.append(f"- 事前预警的降仓方案（顶部风险总分 ≥ 70 时上限 80%）：{'达到' if ts.get('adopt') else '没达到'}采用条件。")
    L.append("")
    return L


# ------------------------------------------------------------------ 基础概率
def _base(g) -> list:
    L = ["### 8.2 不看系统时：跌到判断点以后，最终跌深的比例\n"]
    rows = []
    for tag, extra in (("base_1990", "（回测区间）"), ("base_1950", "（只用标普价格，更长的历史）")):
        b = g.get(tag) or {}
        label = _since(b) + extra
        for k in KS:
            x = (b.get("checkpoints") or {}).get(k) or {}
            a, c = x.get("15%") or {}, x.get("20%") or {}
            rows.append([label, k, x.get("reached"), _frac(a.get("deep"), a.get("n")), _pc(a.get("pct")),
                         _frac(c.get("deep"), c.get("n")), _pc(c.get("pct")), _pc(x.get("median_further_pct"))])
    L.append(_t(["区间", "判断点", "回调次数", "最终到 15%", "比例", "最终到 20%", "比例", "之后还跌（中位数）"], rows))
    for tag in ("base_1990", "base_1950"):
        b = g.get(tag) or {}
        label = _since(b)
        if b.get("by_depth"):
            L.append(f"\n{label}一共 {b.get('episodes')} 次回调（还没结束的 {b.get('unfinished', 0)} 次），按最终跌幅："
                     + "，".join(f"{k} {v} 次" for k, v in b["by_depth"].items()) + "。")
    if (g.get("base_1950") or {}).get("data_from"):
        L.append(f"（标普价格数据从 {g['base_1950']['data_from']} 起；52 周高点要先攒够 200 个交易日。）")
    L.append("")
    return L


# ------------------------------------------------------------------ 判断点当天
def _judge(g) -> list:
    L = ["### 8.3 第二种判断：判断点当天能不能分出深浅（最终跌到 15%）\n",
         "命中 = 跌深的回调里，判断点当天规则就成立的比例；误报 = 成立了却没跌深的次数。"
         f"随机一样好 = 同样多的“成立”随机分给这些回调，做到一样好的比例，门槛 {round(5 / 15, 2)}%（5% ÷ 15 次比较）。"
         "逐次留出 = 轮流拿掉一次跌深的回调后，成立时跌深的比例仍高于不成立时的次数。\n"]
    for k in KS:
        rows = []
        for r in RULES:
            x = (g.get("judge") or {}).get(k, {}).get(r) or {}
            if "note" in x:
                rows.append([RULE_NAMES[r], x.get("n"), None, None, None, None, None, None, None, None, None, x["note"]])
                continue
            s, v = x.get("select") or {}, x.get("validate") or {}
            ps = x.get("perm_share")
            rows.append([RULE_NAMES[r], x.get("n"), x.get("deep"), x.get("flagged"), _pc(x.get("p_flag_pct")),
                         _pc(x.get("p_noflag_pct")), _pc(x.get("hit_pct")), x.get("false"),
                         f"{_pc(s.get('p_flag_pct'))} / {_pc(s.get('p_noflag_pct'))}",
                         f"{_pc(v.get('p_flag_pct'))} / {_pc(v.get('p_noflag_pct'))}",
                         "—" if ps is None else f"{round(ps * 100, 2)}%",
                         f"{x.get('loo_same')}/{x.get('loo_n')}；{'达到' if x.get('adopt') else '没达到'}"])
        L.append(f"**判断点 {k}**\n")
        L.append(_t(["规则", "可检验", "跌深", "成立", "成立时跌深", "不成立时跌深", "命中", "误报",
                     "选段（成立/不成立）", "验段（成立/不成立）", "随机一样好", "逐次留出；采用条件"], rows))
        L.append("")
    rows = []
    for k in KS:
        for r in RULES:
            x = (g.get("judge20") or {}).get(k, {}).get(r) or {}
            if "note" in x or not x:
                continue
            rows.append([k, RULE_NAMES[r], x.get("n"), x.get("deep"), _pc(x.get("p_flag_pct")), _pc(x.get("p_noflag_pct")),
                         _pc(x.get("hit_pct")), x.get("false")])
    if rows:
        L.append("**参考：最终跌到 20%（1990 年以来只有几次，只作参考）**\n")
        L.append(_t(["判断点", "规则", "可检验", "跌到 20%", "成立时", "不成立时", "命中", "误报"], rows))
        L.append("")
    days = g.get("rule_days") or {}
    if days:
        L.append("各规则有数的起点：" + "；".join(f"{r} {v.get('first') or '没有数'}" for r, v in days.items()) + "。\n")
    return L


# ------------------------------------------------------------------ 逐日报警
def _path(g) -> list:
    L = ["### 8.4 逐日报警：第一次报警时已经跌了多少\n",
         "报警 = 回调已到判断点、规则成立、标普在 50 日线之下；解除 = 底部形成 ≥ 60、连续 10 天收在 50 日线之上、或回调结束。"
         "跌幅都相对起跌前的 52 周高点。\n"]
    rows = []
    for k in KS:
        for r in RULES:
            x = (g.get("path") or {}).get(k, {}).get(r) or {}
            rows.append([k, RULE_NAMES[r], _frac(x.get("deep_alerted"), x.get("deep_n")),
                         _frac(x.get("deep_alerted_early"), x.get("deep_n")),
                         _pc(x.get("deep_median_depth_at_alert_pct")), _pc(x.get("deep_median_further_pct")),
                         _frac(x.get("shallow_alerted"), x.get("shallow_n")),
                         _pc(x.get("shallow_median_depth_at_alert_pct")), _pc(x.get("shallow_median_rebound_pct"))])
    L.append(_t(["判断点", "规则", "跌深的：报了警", "跌到 15% 之前报警", "报警时已跌（中位）", "之后还跌（中位）",
                 "没跌深的：报了警", "报警时已跌（中位）", "之后到回调结束涨了（中位）"], rows))
    L.append("")
    return L


# ------------------------------------------------------------------ 降到多少
def _perf(x):
    x = x or {}
    return f"{_pc(x.get('cagr_pct'))} / {_pc(x.get('max_dd_pct'))} / {x.get('sharpe', '—')}"


def _sim(g) -> list:
    L = ["### 8.5 降到多少：按规则降仓的模拟（1993 年起，用 SPY 含分红）\n",
         f"报警期间总仓位上限 {'、'.join(f'{int(c * 100)}%' for c in CAPS)}，平时 100%。“年化 / 最大回撤 / 夏普”。"
         "最后两组数：每次回调从前高到回调结束，方案比对照多赚（正数）或少赚（负数）的百分点，分跌深和没跌深两类各自加总。"
         f"采用门槛：只看第二种判断先过关的规则；选、验两段夏普不低于对照、最大回撤更小，按年重抽样里夏普更高的比例不低于 "
         f"{g.get('sim_need')}（{g.get('sim_m')} 个方案）。\n"]
    sims = g.get("sim") or []
    if sims:
        a0 = sims[0]["alone"]
        o0 = sims[0]["overlay"]
        L.append(f"对照：买入持有 全段 {_perf(a0.get('all_ref'))}，验段 {_perf(a0.get('validate_ref'))}；"
                 f"现行档位 全段 {_perf(o0.get('all_ref'))}，验段 {_perf(o0.get('validate_ref'))}。\n")
    rows = []
    for s in sims:
        a, o = s["alone"], s["overlay"]
        b = a.get("boot_validate") or {}
        rows.append([s["rule"], s["k"], f"{s['cap']}%", _pc(s.get("alert_pct")), _pc((a.get("all") or {}).get("avg_exposure_pct")),
                     _perf(a.get("all")), _perf(a.get("validate")), a.get("deep_saved_pp"), a.get("shallow_cost_pp"),
                     _perf(o.get("all")), _perf(o.get("validate")),
                     "—" if not s.get("candidate") else f"{b.get('share_pos')}；{'达到' if s.get('adopt') else '没达到'}"])
    L.append(_t(["规则", "判断点", "上限", "报警天数占比", "平均仓位", "单独用：全段", "单独用：验段", "跌深的回调里",
                 "没跌深的回调里", "合用现行档位：全段", "合用：验段", "重抽样；采用"], rows))
    L.append("")
    return L


# ------------------------------------------------------------------ 第一种判断
def _warning(g) -> list:
    L = ["### 8.6 第一种判断：事前预警（跌到 5% 之前 6 个月内有没有报警）\n",
         "误报段 = 信号段开始后 6 个月内没有跌深的回调开始、也不在一次还没跌到 15% 的跌深回调里。\n"]
    rows = []
    for k, name in WARN_SIGNALS.items():
        x = (g.get("warning") or {}).get(k) or {}
        rows.append([name, _frac(x.get("deep_warned"), x.get("deep_n")), x.get("deep_median_lead_days"),
                     _frac(x.get("shallow_warned"), x.get("shallow_n")), x.get("clusters"), x.get("false_clusters")])
    L.append(_t(["信号", "跌深的回调：提前报警", "提前天数（中位）", "没跌深的回调：也报了警", "信号段", "误报段"], rows))
    ts = g.get("top_sim") or {}
    a = ts.get("alone") or {}
    b = a.get("boot_validate") or {}
    L.append(f"\n降仓方案（顶部风险总分 ≥ 70 时上限 80%，降到 60 以下解除）：总分从 {ts.get('first_day_with_data') or '—'} 起有数，"
             f"报警天数占 {_pc(ts.get('alert_pct'))}。全段 {_perf(a.get('all'))}（买入持有 {_perf(a.get('all_ref'))}）；"
             f"验段 {_perf(a.get('validate'))}（买入持有 {_perf(a.get('validate_ref'))}）；"
             f"跌深的回调里比买入持有 {_pp(a.get('deep_saved_pp'))}，没跌深的回调里 {_pp(a.get('shallow_cost_pp'))}；"
             f"重抽样 {b.get('share_pos')}；"
             f"{'达到' if ts.get('adopt') else '没达到'}采用条件。\n")
    return L


# ------------------------------------------------------------------ 逐次列出
def _episodes(g) -> list:
    rows = []
    for e in g.get("episodes") or []:
        f = e.get("flags5") or {}
        rows.append([e["peak"], e["start5"], e["low"], _pc(e["depth_pct"]) + ("" if e["ended"] else "（未结束）"),
                     e["days_to_5"], *[_yn(f.get(r)) for r in RULES], _pc(e.get("r5_alert_depth_pct"))])
    if not rows:
        return []
    return ["### 8.7 逐次列出：最终跌幅 10% 以上的回调（只有标普的日期和跌幅、各规则是否成立）\n",
            _t(["前高", "跌到 5%", "谷底", "最终跌幅", "前高到 5% 的交易日", "R1", "R2", "R3", "R4", "R5",
                "R5 第一次报警时已跌（判断点 5%）"], rows), ""]


# ------------------------------------------------------------------ 诊断
def _diag(g) -> list:
    dg = g.get("diagnostics") or {}
    if not dg:
        return []
    names = list((dg.get(KS[0]) or {}).keys())
    rows = []
    for n in names:
        rows.append([n] + [f"{(dg.get(k, {}).get(n) or {}).get('auc', '—')}（{(dg.get(k, {}).get(n) or {}).get('n', 0)} 次）"
                           for k in KS])
    return ["### 8.8 诊断：判断点当天各读数分深浅的能力（只作参考，不据此挑指标）\n",
            "数值 = 跌深的回调里这个读数比没跌深的高的概率。0.5 = 分不出；越接近 1 说明跌深时它越高，越接近 0 说明跌深时它越低。"
            "回调次数少，相差 0.1 以内基本是噪音。\n",
            _t(["读数"] + [f"判断点 {k}" for k in KS], rows), ""]

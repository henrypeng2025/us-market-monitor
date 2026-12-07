"""第十组（市场状态改法和新仓位表）的报告段落。只用汇总统计。"""
from __future__ import annotations

from .group10 import DEEP, DEEP_PROXY, ENTRY_NAMES, EXIT_NAMES, POS_PERIODS

SHORT = {"互联网泡沫破裂": "2000–02", "金融危机": "2007–09", "新冠疫情": "2020", "加息熊市": "2022"}


def _t(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        out.append("| " + " | ".join("—" if v is None else str(v) for v in r) + " |")
    return "\n".join(out)


def _pc(v):
    return "—" if v is None else f"{v}%"


def _ok(v):
    return "✓" if v else "✗"


def _pair(o, p, key, pct=True):
    f = _pc if pct else (lambda v: "—" if v is None else v)
    return f"{f((o or {}).get(key))} / {f((p or {}).get(key))}"


def _p4(x):
    x = x or {}
    if x.get("note"):
        return x["note"]
    return f"{_pc(x.get('cagr_pct'))} / {_pc(x.get('max_dd_pct'))} / {x.get('sharpe', '—')} / {x.get('calmar', '—')}"


def _first(d):
    if not d:
        return "—"
    if d.get("first_bear_day") is not None:
        return str(d["first_bear_day"])
    return "没判熊" if d.get("state_known") else "没数"


def render(g: dict) -> list:
    L = ["## 第十组：市场状态改法和新仓位表（第 6 次运行新增，先看这一节）\n",
         "> 方案、过关标准和选法在跑之前写进了设计说明书第 12.1 节第十组，跑完没有改。XB、XC 和第 3 次运行第六组的"
         "方案 B、C 相近，那部分结果已经看过；E1、E2 是新的。\n"]
    if not g or "error" in g:
        L.append(f"没有算出来：{(g or {}).get('error', '没有结果')}\n")
        return L
    d = g.get("definition") or {}
    rows = g.get("rows") or []
    by = {r["code"]: r for r in rows}
    cur, ch = by.get("X0+E0"), by.get(g.get("chosen") or "")

    L.append("### 10.1 结论\n")
    passed = [r["code"] for r in rows if r.get("passed")]
    L.append(f"- 四条都过的组合：{'、'.join(passed) if passed else '没有'}。")
    if ch:
        tag = "过关，按写定的选法选中" if g.get("chosen_passed") else "没有一个过关，按规矩不改；下面的仓位比较用它只作参考"
        L.append(f"- 选中：{ch['code']}（出口 {EXIT_NAMES[ch['exit']]}；入口 {ENTRY_NAMES[ch['entry']]}）——{tag}。")
        o, co = ch["official"], (cur or {}).get("official") or {}
        L.append(f"- 和现行规则比（正式版 2008 年以后）：熊市日里离高点不到 3% 的占比 {_pc(co.get('bear_near_high_pct'))} → "
                 f"{_pc(o.get('bear_near_high_pct'))}；熊市天数 {co.get('bear_days')} → {o.get('bear_days')}；"
                 f"最长一段 {co.get('bear_max_run')} → {o.get('bear_max_run')} 天；每年切换 {co.get('changes_per_year')} → "
                 f"{o.get('changes_per_year')} 次；判熊以后标普还跌（中位）{_pc(co.get('median_further_fall_pct'))} → "
                 f"{_pc(o.get('median_further_fall_pct'))}。")
        dp = (ch.get("deep") or {})
        L.append("- 四次大跌前高后第几个交易日判熊（" + "、".join(SHORT[k] for k in DEEP) + "）：现行 "
                 + " / ".join(_first(((cur or {}).get("deep") or {}).get(k)) for k in DEEP) + "；选中 "
                 + " / ".join(_first(dp.get(k)) for k in DEEP) + f"（{SHORT[DEEP_PROXY]} 用代理版）。")
    if not d.get("has_proxy"):
        L.append("- 注意：代理版没有算出来，第 3 条（2000–02）无法检验，所以没有组合能过关。")
    L.append("")

    L.append("### 10.2 九种组合\n")
    L.append(f"过关标准：① 熊市日离 52 周高点不到 3% 的占比 ≤ {d.get('near_high_max')}%；② 新高日判为熊市 ≤ "
             f"{d.get('new_high_bear_max')}%；③ 四次大跌至少 {d.get('deep_need')} 次在最低点之前判熊，且 2000–02 比现行早；"
             f"④ 每年切换 ≤ {d.get('switch_max')} 次。①②④ 正式版（2008 年以后）和代理版（1991 年以后）都要满足，"
             "表里写成“正式 / 代理”。“前高后第几天判熊”的四个数依次是 " + "、".join(SHORT[k] for k in DEEP) + "。\n")
    trs = []
    for r in rows:
        o, p, ck = r.get("official") or {}, r.get("proxy") or {}, r.get("checks") or {}
        trs.append([r["code"], _pair(o, p, "bear_near_high_pct"), _pair(o, p, "new_high_bear_pct"),
                    _pair(o, p, "changes_per_year", pct=False),
                    " / ".join(_first((r.get("deep") or {}).get(k)) for k in DEEP),
                    f"{o.get('bear_days')} / {p.get('bear_days', '—')}", f"{o.get('bear_periods')} / {p.get('bear_periods', '—')}",
                    _pc(o.get("median_further_fall_pct")), o.get("false_bears"),
                    "".join(_ok(ck.get(k)) for k in ("c1", "c2", "c3", "c4")), "过" if r.get("passed") else "没过"])
    L.append(_t(["组合", "熊市日离高点<3%", "新高日判熊", "每年切换", "前高后第几天判熊", "熊市天数", "熊市段数",
                 "判熊后还跌（中位，正式）", "假熊市（正式）", "①②③④", "结论"], trs))
    L.append("\n假熊市：判熊以后到退出，标普没有再跌 5% 以上的熊市段数。“没判熊”= 最低点之前一直没有判为熊市；"
             "“没数”= 那时还没有市场状态。\n")
    L.append("出口：" + "；".join(f"{k} {v}" for k, v in EXIT_NAMES.items()) + "。")
    L.append("入口：" + "；".join(f"{k} {v}" for k, v in ENTRY_NAMES.items()) + "。\n")

    for label, r in (("选中的组合 " + (ch["code"] if ch else ""), ch), ("现行规则 X0+E0", cur)):
        if not r or (r is ch and ch is cur):
            continue
        per = [x for x in (r.get("proxy_periods") or []) if x["start"] < "2008-01-01"] + (r.get("official_periods") or [])
        if not per:
            continue
        L.append(f"### 逐段熊市：{label}\n")
        L.append("2008 年以前来自代理版，2008 年以后来自正式版；只列标普自己的日期和涨跌。\n")
        L.append(_t(["开始", "结束", "交易日", "判熊时已跌", "之后还跌", "最低点", "最低点后第几天退出", "退出时离低点涨了"],
                    [[x["start"], x.get("end") or "还没结束", x["days"], _pc(x.get("dd_at_start_pct")),
                      _pc(x.get("further_fall_pct")), x.get("trough"), x.get("exit_after_trough_days"),
                      _pc(x.get("rise_at_exit_pct"))] for x in per]))
        L.append("")

    pos = g.get("positions") or {}
    L.append("### 10.3 新仓位表的代价\n")
    L.append("按仓位上限持有 SPY，融资成本和交易成本同第九组；新表 = 第 14 节“已定、待实施”的表（等级没数按 L2、最多 100%）。"
             "每格是 年化 / 最大回撤 / 夏普 / 收益 ÷ 最大回撤。只看代价，不按夏普取舍。\n")
    for ver, title in (("proxy", "代理版（1993–2007 年也有市场状态，看全程用这个）"), ("official", "正式版（2008 年以前没有市场状态）")):
        pr = (pos.get(ver) or {}).get("rows") or []
        if not pr:
            continue
        L.append(f"**{title}**\n")
        L.append(_t(["做法"] + list(POS_PERIODS) + ["平均仓位（1993 起）", "每年调仓", "融资天数"],
                    [[x["name"]] + [_p4(x.get(k)) for k in POS_PERIODS]
                     + [_pc((x.get("1993 年起") or {}).get("avg_exposure_pct")),
                        (x.get("1993 年起") or {}).get("changes_per_year"),
                        _pc((x.get("1993 年起") or {}).get("margin_days_pct"))] for x in pr]))
        L.append("")
    pr = (pos.get("proxy") or pos.get("official") or {}).get("rows") or []
    keep = [x for x in pr if x["name"][:1] in ("1", "4", "5", "6") or x["name"].endswith("买入持有")]
    if keep:
        L.append("**每次大跌：回撤 / 前高起一年左右的收益**（" + ("代理版" if pos.get("proxy") else "正式版") + "）\n")
        names = [c["name"] for c in (keep[0].get("crises") or [])]
        trs = []
        for nm in names:
            row = [nm]
            for x in keep:
                cr = next((c for c in x.get("crises") or [] if c["name"] == nm), None)
                row.append(f"{_pc(cr['dd'])} / {_pc(cr['ret'])}" if cr else "—")
            trs.append(row)
        L.append(_t(["大跌"] + [x["name"].split(" ")[0] if x["name"][:1].isdigit() else "买入持有" for x in keep], trs))
        L.append("\n列名的数字对应上面表里的做法编号。\n")
    L.append("怎么用：新表是你按自己的风险偏好定的，回测不推翻它，只把代价摆清楚。R5 要不要叠加（第 5、6 种），你看完再定；"
             "它在第 5 次运行四条过了三条，没过的是重抽样。\n")
    return L

"""第十四组（L4、L5 换成价格确认）的报告段落。只用汇总统计和标普自己的日期、涨跌。"""
from __future__ import annotations

from .group14 import CODES, NAMES
from .report10 import _p4, _pc, _t

CRIT = (("c1", "① 亮得早"), ("c2", "② 亮了以后更深"), ("c3", "③ 没看过的年份"), ("c4", "④ 减仓有用"), ("c5", "⑤ 稳、不是碰巧"))


def _ok(v):
    return "✓" if v else "✗"


def _yes(v):
    return "满足" if v else "**不满足**"


def _ev_rows(ev: dict, order) -> list:
    out = []
    for k in order:
        x = ev.get(k)
        if not x:
            continue
        for lv in ("l4", "l5"):
            q = x[lv]
            out.append([k if lv == "l4" else "", f"{x['episodes']} 次，{x['deep']} 次跌深（{_pc(x['base_pct'])}）" if lv == "l4" else "",
                        lv.upper(), q["fired"], f"{q['deep_early']}/{q['fired_early']}（{_pc(q['p_deep_early_pct'])}）",
                        _pc(q["median_at_pct"]), _pc(q["median_further_pct"]), _pc(q["p_further5_pct"]), _pc(q["p_further10_pct"])])
    return out


def _c4(r: dict, base: dict) -> str:
    c = r.get("crit4") or {}
    a, b = (r.get("proxy") or {}).get("1993 年起") or {}, base.get("1993 年起") or {}
    return (f"最大回撤 {_pc(b.get('max_dd_pct'))} → {_pc(a.get('max_dd_pct'))}（代理版浅 3 个百分点以上：{_yes(c.get('dd_proxy'))}；"
            f"正式版更浅：{_yes(c.get('dd_official'))}）；夏普 {b.get('sharpe')} → {a.get('sharpe')}（两版不低：{_yes(c.get('sharpe'))}；"
            f"前后两段都不低：{_yes(c.get('sharpe_halves'))}）；年化 {_pc(b.get('cagr_pct'))} → {_pc(a.get('cagr_pct'))}"
            f"（少不超过 1 个百分点：{_yes(c.get('cagr'))}）")


def render(g: dict) -> list:
    L = ["## 第十四组：L4、L5 换成价格确认（第 9 次运行新增，先看这一节）\n",
         "> 新定义、三个候选和五条过关标准在跑之前写进了设计说明书第 12.1 节第十四组，跑完没有改。甲的门槛是看着 1950–2022 年的"
         "标普走势挑的，所以第 ①、② 条在这段历史上会过是事先就知道的；真正没看过的是 1928–1949 年、2023 年以后、和 v0.5 叠加的效果。\n"]
    if not g or "error" in g:
        L.append(f"没有算出来：{(g or {}).get('error', '没有结果')}\n")
        return L
    d = g.get("definition") or {}
    rows = g.get("rows") or []
    by = {r["code"]: r for r in rows}
    sc = g.get("selfcheck") or {}
    pro = ((g.get("positions") or {}).get("proxy") or (g.get("positions") or {}).get("official") or {}).get("rows") or []
    base = next((x for x in pro if x["name"] == "v0.5 现行做法"), {})

    L.append("### 14.1 结论\n")
    ch = g.get("chosen")
    px = bool(d.get("has_proxy"))
    if not px:
        L.append("- **没有代理版，④、⑤ 没法检验，这次不下结论。**①、②、③ 只用公开的标普收盘，不受影响（乙、丙的 ①、② 还要用到计分，也只供参考）。")
    elif ch:
        L.append(f"- **{ch}（{NAMES[ch]}）五条都过，按写定的选法选中它。** 改不改每日管线，由你决定。")
    else:
        L.append("- **没有过关，按写定的规矩不改：L4、L5 保持现行，R5 照旧只作提示。**")
    for r in rows:
        ck = r.get("checks") or {}
        crit = CRIT if px else CRIT[:3]
        miss = [n for k, n in crit if not ck.get(k)]
        L.append(f"- {r['code']}（{r['name']}）：" + (("五条都过。" if px else "①、②、③ 都过。") if not miss else f"没过 {'、'.join(miss)}。")
                 + ("" if ck.get("c3_testable") else "其中 ③ 是没法检验（没有 1928–1949 年的数据，或 L5 亮过不到 5 次），按没过算。"))
    v, r8 = sc.get("v05_proxy") or {}, sc.get("run8") or {}
    if px:
        L.append(f"- 自检：v0.5 现行做法代理版 1993 年起 年化 {_pc(v.get('cagr_pct'))}、最大回撤 {_pc(v.get('max_dd_pct'))}、夏普 "
             f"{v.get('sharpe')}；第 8 次运行是 {_pc(r8.get('cagr_pct'))}、{_pc(r8.get('max_dd_pct'))}、{r8.get('sharpe')}。"
             + ("一致。" if sc.get("same") else "**不一致。**如果这次的数据比第 8 次多了几周，小数点后有点差别是正常的；差得多就先不看这一组。"))
    cur = (by.get("甲") or {}).get("current") or {}
    if cur.get("date"):
        L.append(f"- 按新定义（甲），数据最后一天 {cur['date']} 在 " + (f"**{cur['level']}**，从 {cur['since']} 起。" if cur.get("level") else "L4 以下。"))
    L.append("")

    L.append("### 14.2 五条标准逐条看\n")
    L.append(_t(["候选"] + [n for _k, n in CRIT],
                [[f"{r['code']} {r['name']}"] + [_ok((r.get("checks") or {}).get(k)) if px or k in ("c1", "c2", "c3") else "没法检验" for k, _n in CRIT]
                 for r in rows]))
    L.append("" if px else "\n下面 ④、⑤ 两行是拿正式版的数字算的，只用来检查程序。\n")
    for r in rows:
        ck, ev = r.get("checks") or {}, r.get("events") or {}
        al, un = ev.get("1990 年以来") or {}, ev.get("1928–1949")
        L.append(f"**{r['code']}：{r['name']}**\n")
        L.append(f"- ① 1990 年以来 {al.get('deep')} 次跌深的回调，L4 在跌到 15% 之前就亮的占 {_pc(al.get('deep_early_l4_pct'))}（要不低于 {d.get('early_min'):g}%）。")
        L.append(f"- ② 最终跌到 15% 的比例：全部回调 {_pc(al.get('base_pct'))}，L4 {_pc((al.get('l4') or {}).get('p_deep_early_pct'))}，"
                 f"L5 {_pc((al.get('l5') or {}).get('p_deep_early_pct'))}（L5 要不低于 {d.get('p5_min'):g}%）；L5 亮了以后再跌 5% 以上的 "
                 f"{_pc((al.get('l5') or {}).get('p_further5_pct'))}（要不低于 {d.get('further_min'):g}%）。前后两段分开看见下表。")
        if un:
            L.append(f"- ③ 1928–1949 年：全部回调 {_pc(un['base_pct'])}，L4 {_pc(un['l4']['p_deep_early_pct'])}，L5 {_pc(un['l5']['p_deep_early_pct'])}；"
                     f"L5 亮过 {un['l5']['fired']} 次（至少 {d.get('unseen_min_l5')} 次才算数），之后再跌 5% 以上的 {_pc(un['l5']['p_further5_pct'])}"
                     f"（要不低于 {d.get('unseen_further_min'):g}%）。")
        else:
            L.append("- ③ 没有 1928–1949 年的标普数据，没法检验。")
        L.append(f"- ④ {_c4(r, base)}。")
        loo, rnd = r.get("loo") or {}, r.get("random") or {}
        bad = [x["name"] for x in r.get("robust") or [] if not x["ok"]]
        lb = [x["excluded"] for x in loo.get("rows") or [] if not x["ok"]]
        L.append(f"- ⑤ 八种挪动：{'都保持' if not bad else '没保持的有 ' + '、'.join(bad)}；轮流拿掉大跌：{loo.get('ok_n')}/{loo.get('n')} 次夏普不低于 v0.5"
                 + (f"（{'、'.join(lb)} 那次不满足）" if lb else "") + f"；随机挪动 {rnd.get('n')} 次，夏普一样好的占 {_pc(rnd.get('share_as_good_pct'))}"
                 f"（要低于 {d.get('random_max_pct')}%），最大回撤一样浅的占 {_pc(rnd.get('share_dd_as_good_pct'))}（只列出）。\n")

    a = by.get("甲") or {}
    L.append("### 14.3 亮了以后标普还跌多少（甲）\n")
    L.append("跌深 = 最终跌到 15%。“最终跌深”只算第一次亮时还没跌到 15% 的；“亮时已跌”“之后还跌”是中位数；"
             "“之后还跌”算到这次回调的最低点。全部只用标普收盘。1928–1949 年和 2023 年以后是定门槛时没看过的（2023 年以后已含在 2008 年以后里）。\n")
    head = ["时段", "跌到 5% 的回调", "等级", "亮过", "最终跌深", "亮时已跌", "之后还跌", "再跌 5% 以上", "再跌 10% 以上"]
    L.append(_t(head, _ev_rows(a.get("events") or {}, ("1928–1949", "1950–1989", "1990–2007", "2008 年以后", "2023 年以后", "1990 年以来"))))
    cr = g.get("current_rule")
    if cr:
        L.append(f"\n**对照：现行 L4、L5（看金融体系压力）的同样统计**，{cr['from']} 起才有等级：\n")
        L.append(_t(head, _ev_rows({"有等级以来": cr["events"]}, ("有等级以来",))))
    sg = (a.get("segments") or {}).get("1990 年以来") or {}
    L.append(f"\n1990 年以来，甲的 L4 或 L5 平均每年亮 {sg.get('per_year')} 次、每次约 {sg.get('avg_days')} 个交易日，占全部日子的 {_pc(sg.get('l4_or_5_pct'))}"
             f"（其中 L5 占 {_pc(sg.get('l5_pct'))}）。\n")

    L.append("### 14.4 每次亮的时候（甲）\n")
    L.append("只列标普自己的日期和涨跌。“还跌”= 从那天收盘到这次回调最低收盘。1990 年以来：\n")
    cell = lambda q: "没亮" if not q else f"{q['date']}，已跌 {_pc(q['at_pct'])}，还跌 {_pc(q['further_pct'])}"  # noqa: E731
    lst = lambda xs: _t(["前高", "最终跌幅", "L4", "L5"],  # noqa: E731
                        [[x["peak"], _pc(x["depth_pct"]) + ("" if x["ended"] else "（还没结束）"), cell(x["l4"]), cell(x["l5"])] for x in xs])
    L.append(lst(a.get("table") or []))
    un = a.get("table_unseen") or []
    if un:
        ue = (a.get("events") or {}).get("1928–1949") or {}
        L.append(f"\n没看过的 1928–1949 年（亮过 L4 的，加上跌深但没亮的）。{ue.get('deep')} 次跌深里，L4 在跌到 15% 之前亮的有 "
                 f"{(ue.get('l4') or {}).get('deep_early')} 次、L5 有 {(ue.get('l5') or {}).get('deep_early')} 次，样本很小：\n")
        L.append(lst(un))
        if any(x["peak"] == "1938-10-10" for x in un):
            L.append("\n1938-10-10 那个前高是 Yahoo 的错数：那天大约记成 13.9，另一份公开数据（Ding、Granger、Engle 1993 的标普日收益）是 12.91。"
                     "2026-12-31 换那份数据重算过：这次的前高应是 1938-11-09，最终跌 45.8%；第 ③ 条照样过。")
    df = a.get("diffs") or {}
    dp, sh = df.get("deep") or {}, df.get("shallow") or {}
    L.append(f"\n从前高到回调结束，甲比 v0.5 现行做法：跌深的 {dp.get('n')} 次平均{_more(dp.get('mean_pp'))}；没跌深的 {sh.get('n')} 次平均{_more(sh.get('mean_pp'))}。")
    ov = a.get("r5_overlap") or {}
    L.append(f"和 R5 的重合（2008 年以后）：R5 成立的 {ov.get('r5_days')} 天里 {_pc(ov.get('r5_covered_pct'))} 同时在 L4、L5；"
             f"L4、L5 的 {ov.get('l4_days')} 天里 {_pc(ov.get('l4_covered_pct'))} 同时有 R5。\n")

    L.append("### 14.5 仓位做法比一比（只看代价）\n")
    L.append("每格是 年化 / 最大回撤 / 夏普 / 收益 ÷ 最大回撤。成本同第九组。\n")
    for ver, title in (("proxy", "代理版（1993–2007 年也有市场状态，看全程用这个）"), ("official", "正式版（2008 年以前没有市场状态，只看 2008 年起）")):
        pr = ((g.get("positions") or {}).get(ver) or {}).get("rows") or []
        if not pr:
            continue
        cols = ("1993 年起", "1993–2007", "2008–2016", "2017 年以后") if ver == "proxy" else ("2008 年起", "2008–2016", "2017 年以后")
        L.append(f"**{title}**\n")
        L.append(_t(["做法"] + list(cols) + ["平均仓位", "每年调仓"],
                    [[x["name"]] + [_p4(x.get(k)) for k in cols] + [_pc((x.get(cols[0]) or {}).get("avg_exposure_pct")),
                                                                  (x.get(cols[0]) or {}).get("changes_per_year")] for x in pr]))
        L.append("")
    if pro:
        pick = [x for x in pro if x["name"] in ("v0.5 现行做法", "v0.5 + 甲", "v0.5 + R5 降到 40%")]
        names = [q["name"] for q in (pick[0].get("crises") or [])] if pick else []
        if names:
            L.append("**各次大跌期间（行情开始到结束后 3 个月）：回撤 / 收益**\n")
            tr = []
            for i, nm in enumerate(names):
                bh = pick[0]["crises"][i]
                tr.append([nm, f"{_pc(bh['dd_bh'])} / {_pc(bh['ret_bh'])}"] + [f"{_pc(x['crises'][i]['dd'])} / {_pc(x['crises'][i]['ret'])}" for x in pick])
            L.append(_t(["行情", "买入持有"] + [x["name"] for x in pick], tr))
            L.append("")

    L.append("### 14.6 第 ⑤ 条的明细（甲）\n")
    L.append(_t(["挪动", "全部回调", "L4 跌深", "L5 跌深", "L5 后再跌 5% 以上", "年化 / 最大回撤 / 夏普", "保持"],
                [[x["name"], _pc(x["base_pct"]), _pc(x["p4_pct"]), _pc(x["p5_pct"]), _pc(x["further5_pct"]),
                  f"{_pc(x['cagr_pct'])} / {_pc(x['max_dd_pct'])} / {x['sharpe']}", _ok(x["ok"])] for x in a.get("robust") or []]))
    loo = a.get("loo") or {}
    L.append("")
    L.append(_t(["拿掉", "夏普 甲 / v0.5", "最大回撤 甲 / v0.5", "不低于"],
                [[x["excluded"], f"{x['sharpe']} / {x['sharpe_base']}", f"{_pc(x['max_dd_pct'])} / {_pc(x['max_dd_base_pct'])}", _ok(x["ok"])]
                 for x in loo.get("rows") or []]))
    rnd, bt = a.get("random") or {}, a.get("boot") or {}
    L.append(f"\n随机挪动：真实夏普 {rnd.get('real_sharpe')}、最大回撤 {_pc(rnd.get('real_max_dd_pct'))}；随机的中位数 {rnd.get('median_sharpe')}、"
             f"{_pc(rnd.get('median_max_dd_pct'))}。按年重抽样（只列出，不设门槛）：夏普比 v0.5 高的占 {bt.get('share_pos', '—')}，"
             f"差 {bt.get('diff', '—')}（90% 区间 {bt.get('p5', '—')} 至 {bt.get('p95', '—')}）。\n")
    L.append("怎么用：过了也只算比较可信，经你同意才改每日管线；上线等于把“下跌确认”变成强制减仓，R5 提示的去留到时再定。\n")
    return L


def _more(v):
    if v is None:
        return "—"
    return f"多赚 {v} 个百分点" if v >= 0 else f"少赚 {abs(v)} 个百分点"


__all__ = ["render", "CODES"]

"""第十三组（底部确认为什么漏掉一半以上）和 CFTC 新算法的报告段落。只用汇总统计。"""
from __future__ import annotations

from .group13 import DIM_NAMES, DIMS, NAMES, PERIODS, SPEC
from .groups import PERIODS3
from .report10 import _p4, _pc, _t

CRIT = (("c1", "① 抓到更多"), ("c2", "② 够准"), ("c3", "③ 不抄在半山腰"), ("c4", "④ 稳"))


def _ok(v):
    return "✓" if v else "✗"


def _day(v):
    return "—" if v is None else ("谷底当天" if v == 0 else (f"谷底后 {v}" if v > 0 else f"谷底前 {-v}"))


def render(g: dict) -> list:
    L = ["## 第十三组：底部确认为什么漏掉一半以上（第 9 次运行新增）\n",
         "> 方案和采用条件 2026-12-22 写进了设计说明书第 12.1 节第十三组，跑完没有改。第五组已经试过把 60 分挪到 54 分和 48 分，"
         "50 分是看过那些数以后才提出的，所以甲就算过了，可信度也要打折扣。\n"]
    if not g or "error" in g:
        L.append(f"没有算出来：{(g or {}).get('error', '没有结果')}\n")
        return L
    d = g.get("definition") or {}
    rows = g.get("rows") or []
    by = {r["code"]: r for r in rows}
    ck0 = g.get("selfcheck") or {}

    L.append("### 13.1 结论\n")
    ch = g.get("chosen")
    if not d.get("has_proxy"):
        L.append("- **没有代理版，第 ② 条里和代理版比的那一项没法检验，这次不下结论。** 下面的数字只供参考。")
    elif ch:
        L.append(f"- **{ch}（{NAMES[ch]}）过关，按写定的选法选它。** 改不改由你决定。")
    else:
        L.append("- **三种改法都没过，底部形成的规则不改。**")
    for r in rows:
        if r["code"] == "现行":
            continue
        miss = [n for k, n in CRIT if not (r.get("checks") or {}).get(k)]
        L.append(f"- {r['code']}（{r['name']}）：" + ("四条都过。" if not miss else f"没过 {'、'.join(miss)}。"))
    s = f"- 自检：重新算的现行底部形成和管线计分比，{ck0.get('bottom_days')} 天里 {ck0.get('bottom_diff')} 天不同；宽度推力重算 {ck0.get('thrust_diff')} 天不同"
    if "run8_days" in ck0:
        s += (f"；和第 8 次运行留下的逐日结果比，{ck0['run8_days']} 天里 {ck0['run8_diff']} 天不同"
              + (f"、最多差 {ck0.get('run8_max_diff')} 分（Norgate 重新读取会带来很小的差别）" if ck0["run8_diff"] else ""))
    s += "；汇总数和第 8 次" + ("一样。" if ck0.get("run8_summary_same") else "不完全一样（数据区间不同时会这样）。")
    L.append(s + ("**通过。**" if ck0.get("ok") else "**没通过，这一组先不作数。**"))
    L.append("")

    L.append("### 13.2 先查原因：为什么没到 60 分\n")
    L.append(f"每次大跌看谷底前 {d.get('before')} 个交易日到谷底后 {d.get('after')} 个交易日。五个维度依次是："
             + "、".join(f"{v}（权重 {DIMS[k][1]:.0%}）" for k, v in DIM_NAMES.items()) + "。\n")
    trs, trs2 = [], []
    for x in g.get("why") or []:
        nm = f"{x['name']}（谷底 {x['trough']}，{_pc(x['depth_pct'])}）"
        if x.get("note"):
            trs.append([nm, x["note"], None, None, None])
            continue
        b = x["best"]
        trs.append([nm, b["score"], _day(b["vs_trough"]), " / ".join("—" if b["dims"].get(k) is None else str(b["dims"][k]) for k in DIMS),
                    x.get("if_same_day")])
        trs2.append([x["name"]] + [("—" if not x["peaks"].get(k) else f"{x['peaks'][k]['max']}（{_day(x['peaks'][k]['vs_trough'])}）") for k in DIMS]
                    + [_pc(x.get("above50_min_pct")), x.get("days_from_first_below15_to_50"), x.get("days_from_last_below15_to_50")])
    L.append(_t(["大跌", "总分最高", "在哪天", "那天五个维度", "各维度最高分同一天出现时的总分"], trs))
    L.append("\n每个维度各自的最高分和它出现的日子；最后三列是 50 日线上方占比最低到多少、从第一次跌破 15% 和最后一次低于 15% 到回到 50% 各用了多少个交易日"
             "（“—”= 没跌破 15%，或这段时间里没回到 50%）：\n")
    L.append(_t(["大跌"] + [DIM_NAMES[k] for k in DIMS] + ["占比最低", "跌破到回升", "最后低于到回升"], trs2))
    L.append("")

    L.append("### 13.3 三种改法比一比\n")
    L.append(f"采用条件（四条都要满足）：① 到线的大跌不少于 {d.get('hits_min')} 次；② 之后半年上涨全段不低于 {d.get('win_min'):g}%，三段都高于对照，"
             "代理版也高于对照，还要高于“VIX 高于 30”；③ 3 个月再创新低，乙、丙不高于 20%、甲不高于 35%，比谷底早 21 个交易日以上就到线的次数不能多"
             f"（甲最多多 2 次）；④ 挪动以后仍满足 ②、③。“VIX 高于 30”的日子之后半年上涨 {_pc(d.get('vix30_win6_pct'))}。\n")
    trs = []
    for r in rows:
        o, h, ck = r["official"], r["hits"], r.get("checks") or {}
        al, pr = o.get("全部") or {}, ((r.get("proxy") or {}).get("全部") or {})
        trs.append([f"{r['code']}（看 {r['line']} 分）", f"{h['hits']}/{h['n']}", h["too_early"], f"{al.get('days', 0)} 天，{al.get('clusters', 0)} 段",
                    f"{_pc(al.get('win6_pct'))}（对照 {_pc(al.get('ctrl_win6_pct'))}）", f"{_pc(pr.get('win6_pct'))}（{_pc(pr.get('ctrl_win6_pct'))}）",
                    f"{_pc(al.get('newlow_pct'))}（对照 {_pc(al.get('ctrl_newlow_pct'))}）",
                    "—" if r["code"] == "现行" else "".join(_ok(ck.get(k)) for k, _n in CRIT)])
    L.append(_t(["写法", "到线的大跌", "过早到线", "信号", "半年上涨", "代理版", "3 个月再创新低", "①②③④"], trs))
    L.append("\n分三段看半年上涨（对照）：\n")
    ns = [n for n, _a, _b in PERIODS3[1:]]
    L.append(_t(["写法"] + ns, [[r["code"]] + [f"{_pc((r['official'].get(n) or {}).get('win6_pct'))}（{_pc((r['official'].get(n) or {}).get('ctrl_win6_pct'))}），"
                                              f"{(r['official'].get(n) or {}).get('days', 0)} 天" for n in ns] for r in rows]))
    L.append("\n逐次大跌第一次到线的日子（相对谷底的交易日，负数 = 谷底之前；“没到”= 这段时间没到线）：\n")
    nm = [x["name"] for x in (rows[0]["hits"]["rows"] if rows else [])]
    L.append(_t(["大跌"] + [r["code"] for r in rows],
                [[n] + [("没到" if not r["hits"]["rows"][i]["hit"] and r["hits"]["rows"][i]["vs_trough"] is None else r["hits"]["rows"][i]["vs_trough"])
                        for r in rows] for i, n in enumerate(nm)]))
    trs = [[r["code"], x["name"], x["hits"], x["too_early"], f"{x['days'] or 0} 天，{x['clusters'] or 0} 段", _pc(x["win6_pct"]), _pc(x["newlow_pct"]),
            _ok(x["c2"]), _ok(x["c3"])] for r in rows for x in r.get("robust") or []]
    L.append("\n第 ④ 条的挪动：\n")
    L.append(_t(["写法", "挪动", "到线的大跌", "过早到线", "信号", "半年上涨", "3 个月再创新低", "②", "③"], trs))
    L.append("")

    pos = (by.get("甲") or {}).get("positions") or {}
    L.append("### 13.4 初步确认时先加回一部分，代价和好处（只列出）\n")
    L.append(f"从底部形成到 {SPEC['甲']['line']} 分那天起，把 v0.5 仓位表的上限提高 10 个或 20 个百分点（最多到 100%）；标普跌破到线前的最低收盘、创新高、"
             "或市场状态变成牛市、震荡就停。每格是 年化 / 最大回撤 / 夏普 / 收益 ÷ 最大回撤。\n")
    for ver, title in (("proxy", "代理版"), ("official", "正式版")):
        if pos.get(ver):
            L.append(f"**{title}**\n")
            L.append(_t(["做法"] + list(PERIODS) + ["提高上限的日子"], [[x["name"]] + [_p4(x.get(k)) for k in PERIODS] + [_pc(x.get("add_days_pct"))]
                                                                      for x in pos[ver]]))
            L.append("")
    return L


# ------------------------------------------------------------------ CFTC
def render_cftc(c: dict, g6: dict, info: dict) -> list:
    L = ["## CFTC 资管机构持仓：新算法（第 9 次运行新增）\n",
         "> 旧算法是净多头 ÷ 当天总持仓，季度换月时总持仓冲高，占比会失真。新算法改成 ÷ 近 13 周总持仓的中位数（2026-12-25 你同意）。"
         "值不值得计分，照第六组原来写定的采用条件判，不放宽。\n"]
    if not c or c.get("note"):
        return L + [f"{(c or {}).get('note', '没有结果')}。这一项这次没有检验。\n"]
    r = c.get("roll") or {}
    if r.get("note"):
        L.append(f"- 换月核对：{r['note']}。")
    else:
        L.append(f"- 换月核对：{r['from']} 到 {r['to']} 共 {r['rolls']} 次季度换月，其中 {r['spikes']} 次（{_pc(r['spike_pct'])}）总持仓比平时高 10% 以上，"
                 f"升幅中位数 {_pc(r['median_oi_rise_pct'])}。旧占比在换月时下降的有 {_pc(r['old_drop_share_pct'])}，中位数 {r['median_old_change_pp']} 个百分点；"
                 f"新占比中位数变化 {r['median_new_change_pp']} 个百分点。按绝对值比，旧占比偏离 {r['median_abs_old_pp']} 个百分点，新占比 {r['median_abs_new_pp']} 个百分点。")
        L.append(f"- 同一周净多头合约数的变化中位数 {_pc(r['median_net_change_pct'])}：换月时机构的净仓位本身{'变化不大' if abs(r['median_net_change_pct'] or 0) < 5 else '也在变'}。")
    L.append(f"- 最新一周（{c['last_date']}）：净多头 {c['net_contracts']:,} 张，旧占比 {c['old_pct']}%，新占比 {c['new_pct']}%。")
    row = next((x for x in (g6 or {}).get("rows") or [] if "CFTC" in x.get("label", "")), None)
    if row:
        a = ((info or {}).get("cftc") or {}).get("c_cftc") or {}
        L.append(f"- 加进顶部脆弱度的“情绪与拥挤”以后，6 个月倍数：选的那段 {_v(row['select']['base'])} → {_v(row['select']['variant'])}，"
                 f"验的那段 {_v(row['validate']['base'])} → {_v(row['validate']['variant'])}。"
                 + ("**两段都更好**，但还要看第六节的完整采用条件。" if row.get("better_both") else "**没有两段都更好，继续只记录、不计分。**")
                 + (f"（锚点 {a['anchors']}，从 {a['first']} 起有数。）" if a else ""))
    else:
        L.append("- 这次试跑不跑第六组，值不值得计分看你电脑上的结果。" if g6 is None else "- 数据不够，没能和第六组一起比。")
    if r.get("recent"):
        L.append("\n最近几次换月：\n")
        L.append(_t(["到期日", "总持仓比平时", "旧占比变化（百分点）", "新占比变化（百分点）"],
                    [[x["expiry"], _pc(x["oi_rise_pct"]), x["old_pp"], x["new_pp"]] for x in r["recent"]]))
    L.append("")
    return L


def _v(x):
    return "—" if x is None else x

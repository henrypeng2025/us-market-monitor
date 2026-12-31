"""第 3 次运行的报告（Markdown）。只用汇总统计；逐日读数一概不出现。"""
from __future__ import annotations

from monitor.rules import READINGS

from . import report8, report9, report10, report11, report12, report13, report14
from .groups import PERIODS3

DIRS = {"trigger": "顶部触发信号有用（倍数 > 1）", "bottom": "底部形成好于回撤期间随便哪天",
        "systemic": "L4–L5 比 L1–L3 危险", "tier": "仓位档位的夏普高于买入持有"}


LABEL = {"days": "天数", "clusters": "信号段", "lift_6m": "6 个月倍数", "false_clusters": "误报段", "warned_share_pct": "事前预警%",
         "win6_pct": "半年上涨%", "newlow_pct": "再创新低%", "p_hi": "L4–5 跌 10%", "p_lo": "L1–3 跌 10%",
         "sp_level_dd": "等级与回撤相关", "monotonic": "等级越高越危险", "sp_ret": "与之后涨跌相关", "sp_vol": "与之后波动相关",
         "strong_minus_weak_pct": "偏强减偏弱%"}


def _kv(d: dict) -> str:
    return "；".join(f"{LABEL.get(k, k)} {('是' if v else '否') if isinstance(v, bool) else ('—' if v is None else v)}"
                    for k, v in d.items() if k != "days")


def _t(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        out.append("| " + " | ".join("—" if v is None else str(v) for v in r) + " |")
    return "\n".join(out)


def _yn(v):
    return "—" if v is None else ("是" if v else "否")


def _tier_tie(b: dict) -> bool:
    ts, bs = (b or {}).get("tier_sharpe"), (b or {}).get("bh_sharpe")
    return ts is not None and bs is not None and abs(ts - bs) < 0.02


def _need(g) -> float:
    return round(1 - 0.05 / max(1, g.get("n_compared") or 1), 3)


def adopted(r: dict, need: float) -> bool:
    """采用条件：选和验两段都更好，而且按年重抽样里方案更好的比例不低于按比较次数提高后的门槛。"""
    b = r.get("boot_validate") or {}
    return bool(r.get("better_both")) and b.get("share_pos") is not None and b["share_pos"] >= need


def _v(x):
    return "—" if x is None else x


def _arrow(a, b):
    return f"{'—' if a is None else a} → {'—' if b is None else b}"


def _pc(v):
    return "—" if v is None else f"{v}%"


def render(res: dict) -> str:
    L = [f"# 美股监控系统回测：第二到九组、第十一到十四组 + 代理版（程序版本 {res.get('version')}）\n",
         f"规则版本 {res.get('rules_version')}；回测区间 {res['date_range'][0]} 至 {res['date_range'][1]}，"
         f"{res['days']} 个交易日；运行用时 {round(res.get('seconds', 0) / 60)} 分钟。\n",
         "> 计分从 v0.4 的程序出发，和前几次运行可以直接比；现在每日管线用的 v0.5（熊市的新入口、新出口、修断、新仓位表）"
         "在第十一、十二、十四组里叠加，写作“v0.5 现行做法”。其余各组说的“现行”是 v0.4。\n",
         "> 按设计说明书第 12.1 节进行。所有方案都只在回测里比较，每日管线的规则一条没改；规则改不改，"
         "等你看过证据并同意后再定。本报告只含汇总统计，不含任何逐日数据。\n"]
    if "group14" in res:
        L += report14.render(res.get("group14") or {})
    if "group13" in res:
        L += report13.render(res.get("group13") or {})
    if "cftc" in res:
        L += report13.render_cftc(res.get("cftc") or {}, res.get("group6") or {}, res.get("candidates_info") or {})
    if "group12" in res:
        L += report12.render(res.get("group12") or {})
    if "group11" in res:
        L += report11.render(res.get("group11") or {})
    if "group10" in res:
        L += report10.render(res.get("group10") or {})
    if "group9" in res:
        L += report9.render(res.get("group9") or {})
    if "group8" in res:
        L += report8.render(res.get("group8") or {})
    L += _summary(res)
    L += _g2(res.get("group2") or {})
    L += _g3(res.get("group3") or {})
    L += _g4(res.get("group4") or [], "## 四、第四组：历次大跌逐次复盘")
    L += _g5(res.get("group5") or {})
    L += _g6(res.get("group6") or {}, res.get("candidates_info") or {})
    L += _g7(res.get("group7") or {}, res)
    L += _proxy(res)
    L += _consistency(res.get("consistency") or {})
    L += _appendix(res)
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ 要点
TRIGGER_NAMES = {"hy_oas": "高收益 OAS 高于 6% / 8%", "stlfsi4": "STLFSI4 高于历史 95% 分位", "sofr_iorb": "SOFR − IORB",
                 "vix_term": "VIX ÷ VIX3M 连续 5 天大于 1", "sahm": "实时 Sahm 规则达到 0.5"}


def _summary(res) -> list:
    L = ["## 一、要点\n"]
    a = (((res.get("group2") or {}).get("periods") or {}).get("全部")) or {}
    if a:
        b, t, sy, st, tr = a.get("bottom", {}), a.get("trigger", {}), a.get("systemic", {}), a.get("state", {}), a.get("tier", {})
        L.append(f"- 现行规则（全段）：底部形成 ≥ 60 共 {_v(b.get('clusters'))} 段，之后半年上涨 {_pc(b.get('win6_pct'))}"
                 f"（对照 {_pc(b.get('ctrl_win6_pct'))}），3 个月内再创新低 {_pc(b.get('newlow_pct'))}（对照 {_pc(b.get('ctrl_newlow_pct'))}）；"
                 f"触发信号 ≥ 70 的 6 个月倍数 {_v(t.get('lift_6m'))}（200 日线 {_v(t.get('naive200_lift_6m'))}），事前预警 "
                 f"{_v(t.get('warned'))}/{_v(t.get('episodes'))} 次；L4–L5 / L1–L3 之后 3 个月跌 10% 的概率 {_pc(sy.get('p_hi'))} / "
                 f"{_pc(sy.get('p_lo'))}；熊市 {_v(st.get('bear_days'))} 天、最长连续 {_v(st.get('bear_max_run'))} 天，其中离高点不到 3% 的占 "
                 f"{_pc(st.get('bear_near_high_pct'))}；仓位档位 1993 年起夏普 {_v(tr.get('sharpe'))}、最大回撤 {_pc(tr.get('max_dd_pct'))}"
                 f"（买入持有 {_v(tr.get('bh_sharpe'))}、{_pc(tr.get('bh_max_dd_pct'))}）。")
    g6 = (res.get("group6") or {}).get("rows") or []
    good = [r for r in g6 if r.get("better_both")]
    if good:
        L.append("\n**选的那段和验的那段都比现行规则好的方案**（是否采用还要看稳健性、随机波动和逐次留出，见第五、六、七节）：\n")
        for r in good:
            b = r.get("boot_validate") or {}
            extra = f"；验的那段夏普差 {b.get('diff')}（按年重抽样 90% 区间 {b.get('p5')} 至 {b.get('p95')}）" if b else ""
            loo = r.get("loo") or {}
            extra += f"；轮流拿掉一次大跌 {loo.get('n')} 次里有 {loo.get('variant_better')} 次仍更好" if loo.get("n") else ""
            if not b:
                extra += "；这一项没有做重抽样检验，达不到第六节的采用条件"
            elif b.get("share_pos") is not None:
                need = _need(res.get("group6") or {})
                extra += (f"；重抽样里方案更好的比例 {b['share_pos']}，" +
                          ("达到采用门槛" if b["share_pos"] >= need else f"没到采用门槛 {need}"))
            if r["question"] == "趋势只看价格" and max(r["validate"]["base"], r["validate"]["variant"]) < 0:
                extra += "；而且两种算法和之后涨跌的相关都是负的，只是负得少一点"
            L.append(f"- {r['question']}：{r['label']}（主要指标 选 {r['select']['base']} → {r['select']['variant']}，"
                     f"验 {r['validate']['base']} → {r['validate']['variant']}{extra}）")
    else:
        L.append("- 第六组没有一个方案在选和验两段都比现行规则好。")
    need = _need(res.get("group6") or {})
    ok = [r["label"] for r in g6 if adopted(r, need)]
    L.append("- 第六组达到采用条件（两段都更好，且按年重抽样里方案更好的比例 ≥ " + str(need) + "）的方案："
             + ("、".join(ok) if ok else "没有，按规矩保留现行规则") + "。")
    g5 = (res.get("group5") or {}).get("families") or {}
    flipped = [f"{k}（{('、'.join(DIRS.get(x, x) for x in v.get('flipped', [])))}）" for k, v in g5.items() if not v.get("same")]
    L.append("- 第五组稳健性：" + ("门槛挪动 ±10%、±20% 后结论方向都不变。" if not flipped else
                                "挪动后结论方向会翻转的门槛：" + "；".join(flipped) + "。"))
    if flipped and _tier_tie((res.get("group5") or {}).get("base") or {}):
        L.append("  其中只翻了“档位夏普高于买入持有”的，是因为现行规则这两个夏普本来就只差不到 0.02，不说明门槛本身不稳。")
    cons = ((res.get("group2") or {}).get("consistency") or {})
    unstable = [k for k, v in cons.items() if v["verdict"] == "不稳"]
    if unstable:
        L.append("- 第二组三段方向不一致（标为“不稳”）：" + "；".join(unstable) + "。")
    g7 = (res.get("group7") or {}).get("random") or {}
    weak = [k for k, v in g7.items() if v.get("share_random_as_good") is not None and v["share_random_as_good"] > 0.05]
    if weak:
        L.append("- 第七组随机对照：随机放同样多、同样长的信号也常常做得一样好（超过 5% 的随机结果不差于真实信号）的："
                 + "；".join(weak) + "。")
    L.append("")
    return L


# ------------------------------------------------------------------ 第二组
def _g2(g) -> list:
    L = ["## 二、第二组：逐个读数，和朴素基准比\n"]
    if "error" in g:
        return L + [f"出错：{g['error']}\n"]
    P = g.get("periods") or {}
    names = [p[0] for p in PERIODS3]
    rows = []
    for nm in names:
        s = P.get(nm) or {}
        sh, md = s.get("short", {}), s.get("mid", {})
        rows.append([nm, sh.get("days"), sh.get("sp_ret"), sh.get("naive_sp_ret"), sh.get("sp_vol"),
                     md.get("days"), md.get("sp_ret"), md.get("naive_sp_ret"), md.get("sp_vol")])
    L.append("**趋势强度**：分数和之后涨跌的相关（越高越好），对比朴素基准（短期用标普相对 20 日线，中期用相对 200 日线）；"
             "以及分数和之后波动的相关（负数 = 分数低时之后波动大）。\n")
    L.append(_t(["时段", "短期天数", "短期 相关", "20 日线 相关", "短期 与波动", "中期天数", "中期 相关", "200 日线 相关",
                 "中期 与波动"], rows))
    rows = []
    for nm in names:
        s = P.get(nm) or {}
        t, tt = s.get("trigger", {}), s.get("top_total", {})
        rows.append([nm, t.get("valid_from"), t.get("days"), t.get("clusters"), t.get("lift_6m"), t.get("naive200_lift_6m"),
                     t.get("false_clusters"), _pc(t.get("warned_share_pct")), tt.get("lift_6m"), _pc(tt.get("warned_share_pct"))])
    L.append("\n**顶部风险**：≥ 70 之后 6 个月内跌 10% 的概率是平时的几倍（倍数），朴素基准为标普跌破 200 日线；"
             "误报段数；10% 以上回撤前 6 个月内有预警的比例。总分的脆弱度覆盖率不到 70%，只作参考。\n")
    L.append(_t(["时段", "触发信号有数起", "信号天数", "信号段", "倍数", "200 日线倍数", "误报段", "事前预警",
                 "总分倍数", "总分事前预警"], rows))
    rows = []
    for nm in names:
        b = (P.get(nm) or {}).get("bottom", {})
        rows.append([nm, b.get("days"), b.get("clusters"), _pc(b.get("win6_pct")), _pc(b.get("ctrl_win6_pct")),
                     _pc(b.get("newlow_pct")), _pc(b.get("ctrl_newlow_pct")), _pc(b.get("mean6_pct"))])
    L.append("\n**底部形成 ≥ 60**：之后 6 个月上涨的比例、3 个月内再创新低的比例，对照组是回撤 10% 以上的所有日子。\n")
    L.append(_t(["时段", "天数", "信号段", "半年上涨", "对照", "再创新低", "对照", "半年平均收益"], rows))
    rows = []
    for nm in names:
        s = (P.get(nm) or {}).get("systemic", {})
        lv = s.get("levels") or {}
        rows.append([nm, s.get("days")] + [_lvcell(lv.get(f"L{k}")) for k in range(1, 6)] +
                    [_pc(s.get("p_lo")), _pc(s.get("p_hi")), s.get("sp_level_dd")])
    L.append("\n**系统性风险等级**：各等级之后 3 个月跌 10% 的概率（括号里是天数）。\n")
    L.append(_t(["时段", "天数", "L1", "L2", "L3", "L4", "L5", "L1–L3", "L4–L5", "等级与回撤的相关"], rows))
    rows = []
    for nm in names:
        s = (P.get(nm) or {}).get("state", {})
        if s and not s.get("bear_days") and not s.get("bull_days") and s.get("unknown_days"):
            rows.append([nm, f"全部未定（{s.get('unknown_days')} 天）"] + [None] * 7)
            continue
        rows.append([nm, s.get("bear_days"), s.get("bear_max_run"), _pc(s.get("bear_near_high_pct")),
                     s.get("bull_days"), s.get("bull_deep_dd_days"), s.get("changes_per_year"),
                     f"{s.get('bear_false_exits')}/{s.get('bear_exits')}" if s.get("bear_exits") is not None else None,
                     _pc(s.get("new_high_bull_pct"))])
    L.append("\n**市场状态**：熊市天数和最长连续天数；熊市里标普离 52 周高点不到 3% 的比例；牛市里已回撤 15% 以上的天数；"
             "每年切换次数；退出熊市后 3 个月内又跌 10% 的次数 / 退出次数；创新高的日子判为牛市的比例。\n")
    L.append(_t(["时段", "熊市天数", "最长连续", "熊市离高点<3%", "牛市天数", "牛市回撤>15%", "每年切换", "退出后又跌",
                 "新高判牛市"], rows))
    rows = []
    for nm in names:
        t = (P.get(nm) or {}).get("tier", {})
        rows.append([nm, _pc(t.get("cagr_pct")), _pc(t.get("max_dd_pct")), t.get("sharpe"), _pc(t.get("bh_cagr_pct")),
                     _pc(t.get("bh_max_dd_pct")), t.get("bh_sharpe"), _pc(t.get("avg_exposure_pct")), t.get("no_tier_days")])
    L.append("\n**仓位档位**：按各档总敞口上限持有 SPY（1993 年起；没有档位的日子按满仓计），对比买入持有。\n")
    L.append(_t(["时段", "年化", "最大回撤", "夏普", "买入持有年化", "买入持有回撤", "买入持有夏普", "平均仓位", "无档位天数"], rows))
    cons = g.get("consistency") or {}
    if cons:
        L.append("\n**三段方向是否一致**（1990–2007、2008–2016、2017 年以后）：\n")
        L.append(_t(["结论", "1990–2007", "2008–2016", "2017 年以后", "判断"],
                    [[k] + [_yn(v["periods"].get(p)) for p in ("1990–2007", "2008–2016", "2017 年以后")] + [v["verdict"]]
                     for k, v in cons.items()]))
    L.append("")
    return L


def _lvcell(x):
    if not x or not x.get("days"):
        return "—"
    return f"{x.get('p_dd10_3m_pct')}%（{x['days']}）"


# ------------------------------------------------------------------ 第三组
def _g3(g) -> list:
    L = ["## 三、第三组：逐个维度和特殊规则\n"]
    if "error" in g:
        return L + [f"出错：{g['error']}\n"]
    L.append("**维度逐一去掉**（其余维度按原权重重新折算）：主要指标不变或更好的，列为简化候选。主要指标：趋势看分数和之后涨跌的相关，"
             "顶部看 6 个月倍数，底部看半年上涨比例，系统性风险看等级与回撤的相关。\n")
    for key, a in (g.get("ablation") or {}).items():
        rows = [[r["name"], r["weight"], r["items"], r["base"], r["without"], _yn(r["simplify_candidate"])]
                for r in a["rows"]]
        if rows:
            L.append(f"*{a['name']}*\n")
            L.append(_t(["去掉的维度", "权重", "指标数", "现行", "去掉后", "简化候选"], rows))
            L.append("")
    sp = g.get("special") or {}
    if sp:
        L.append("**特殊规则有和没有**：\n")
        rows = []
        for name, v in sp.items():
            b, x = v["base"], v["variant"]
            rows.append([name, _kv(b), _kv(x),
                         f"{v['tier_base'].get('sharpe')} → {v['tier_variant'].get('sharpe')}"])
        L.append(_t(["改法", "现行", "改后", "仓位档位夏普"], rows))
        L.append("")
    tr = g.get("triggers") or {}
    if tr:
        L.append("**五条硬触发**：触发过几段、第一次是哪天、触发后 3 个月的回撤，以及相对每次 10% 以上回撤前高的天数"
                 "（负数 = 前高之前就触发）。\n")
        L.append(_t(["硬触发", "天数", "段数", "第一次", "之后 3 个月跌 10% 的比例", "之后 3 个月平均最大回撤", "相对前高（交易日）"],
                    [[TRIGGER_NAMES.get(k, k), v["days"], v["episodes"], v["first"], _pc(v["p_dd10_3m_after_pct"]),
                      _pc(v["mean_dd3m_after_pct"]), "、".join(str(x) for x in v["days_vs_peak"]) or "—"]
                     for k, v in tr.items()]))
        L.append("")
    single = g.get("single") or []
    if single:
        L.append("**65 个指标各自的预测力**（只作诊断，不据此逐个增减指标）：分数和对应目标的秩相关（趋势看之后涨跌，顶部看之后 6 个月回撤，"
                 "底部看之后半年收益，系统性风险看之后 3 个月回撤；正数 = 方向对）。\n")
        names = {k: v["name"] for k, v in READINGS.items()}
        L.append(_t(["读数", "指标", "有数天数", "相关"],
                    [[names[r["reading"]], r["name"], r["days"], r["sp"]] for r in single]))
        L.append("")
    return L


# ------------------------------------------------------------------ 第四组
def _g4(rows, title) -> list:
    L = [title + "\n"]
    if isinstance(rows, dict) and "error" in rows:
        return L + [f"出错：{rows['error']}\n"]
    L.append("每次看：前高之前 6 个月的顶部信号和风险等级，前高之后多少个交易日升到 L3、L4、降到第 3、4 档、判为熊市；"
             "底部形成到 60 比谷底早（负）还是晚几天；谷底之后多少天回到第 1、2 档；按档位持有和买入持有的回撤、"
             "前高起 1 年左右的收益。只在这次行情里找（前高前 6 个月到谷底后 6 个月；回到第 1–2 档看谷底后 2 年），"
             "找不到记“未到”，那时还没有这个读数记“—”。读数覆盖率不到 70% 的，结论不算数（最后一列）。\n")
    out = []
    for r in rows:
        if r.get("note"):
            out.append([r["name"], r["note"]] + [None] * 14)
            continue
        low = [k for k, v in (r.get("cov_at_peak") or {}).items() if v is None or v < 70]
        out.append([r["name"], f"{r['peak']} → {r['trough']}", _pc(r["depth_pct"]),
                    ("—" if r["pre_max_trigger"] is None else f"{r['pre_max_trigger']}") + ("（≥70）" if r["pre_trigger70"] else ""),
                    r["pre_max_top"],
                    r["pre_max_level"], r["days_to_L3"], r["days_to_L4"], r["days_to_tier3"], r["days_to_tier4"],
                    r["days_to_bear"], r["bottom60_vs_trough"], r["tier_le2_after_trough"],
                    f"{_pc(r['dd_tier_pct'])} / {_pc(r['dd_bh_pct'])}", f"{_pc(r['ret_tier_pct'])} / {_pc(r['ret_bh_pct'])}",
                    "、".join(_rn(k) for k in low) or "都够"])
    L.append(_t(["行情", "前高 → 谷底", "跌幅", "前 6 个月触发信号最高", "顶部总分最高", "风险等级最高", "到 L3", "到 L4",
                 "到第 3 档", "到第 4 档", "判熊市", "底部到 60", "回到第 1–2 档", "回撤 档位/持有", "收益 档位/持有",
                 "覆盖率不足的读数"], out))
    L.append("")
    return L


def _rn(k):
    return {"short_trend": "短期", "mid_trend": "中期", "top_trigger": "触发", "bottom": "底部", "systemic": "系统性",
            "top_fragility": "脆弱度", "market_state": "市场状态", "tier": "仓位档位"}.get(k, k)


DIR_SHORT = {"trigger": "触发信号", "bottom": "底部", "systemic": "系统性", "tier": "档位夏普"}


# ------------------------------------------------------------------ 第五组
def _g5(g) -> list:
    L = ["## 五、第五组：稳健性\n"]
    if "error" in g:
        return L + [f"出错：{g['error']}\n"]
    b = g.get("base") or {}
    L.append("门槛各挪 ±10%、±20%，看结论方向在不在。四个方向：" + "；".join(DIRS.values()) + "。"
             f"现行规则：触发信号倍数 {_v(b.get('trigger_lift6'))}，底部半年上涨 {_pc(b.get('bottom_win6'))}（对照 "
             f"{_pc(b.get('bottom_ctrl_win6'))}），L4–L5 / L1–L3 {_pc(b.get('sys_p_hi'))} / {_pc(b.get('sys_p_lo'))}，"
             f"仓位档位夏普 {_v(b.get('tier_sharpe'))}（买入持有 {_v(b.get('bh_sharpe'))}），熊市离高点 <3% {_pc(b.get('bear_near_high_pct'))}。\n")
    rows = []
    for r in g.get("rows") or []:
        x = r["brief"]
        d = r["dirs"]
        rows.append([r["family"], r["shift"], x.get("trigger_lift6"), _pc(x.get("bottom_win6")), x.get("bottom_clusters"),
                     f"{_pc(x.get('sys_p_hi'))} / {_pc(x.get('sys_p_lo'))}", x.get("bear_days"),
                     _pc(x.get("bear_near_high_pct")), x.get("changes_per_year"), x.get("tier_sharpe"), _pc(x.get("tier_mdd")),
                     "、".join(DIR_SHORT.get(k, k) for k, v in d.items() if v is not None and g["base_dirs"].get(k) is not None
                              and v != g["base_dirs"][k]) or "不变"])
    L.append(_t(["门槛", "挪动", "触发倍数", "底部半年上涨", "底部信号段", "L4–5 / L1–3", "熊市天数", "熊市离高点<3%",
                 "每年切换", "档位夏普", "档位回撤", "翻转的方向"], rows))
    fam = g.get("families") or {}
    L.append("\n通过标准：挪动 20% 以内方向不变。" + "；".join(f"{k}：{'通过' if v.get('same') else '不通过'}" for k, v in fam.items()) + "。")
    if _tier_tie(b):
        L.append(f"\n注意：现行规则的档位夏普 {b.get('tier_sharpe')} 和买入持有 {b.get('bh_sharpe')} 只差不到 0.02，"
                 "本来就几乎一样，所以“档位夏普”这个方向稍一挪就翻；只因为这一项翻转的，不说明那个门槛本身不稳。")
    eq = g.get("equal_weights") or {}
    if eq:
        L.append(f"\n维度权重全部改成等权：触发信号倍数 {_v(eq.get('trigger_lift6'))}，底部半年上涨 {_pc(eq.get('bottom_win6'))}，"
                 f"L4–L5 / L1–L3 {_pc(eq.get('sys_p_hi'))} / {_pc(eq.get('sys_p_lo'))}，档位夏普 {_v(eq.get('tier_sharpe'))}。")
    de = g.get("delays") or {}
    if de:
        L.append("\n信号推迟生效：" + "；".join(f"推迟 {k} 天 夏普 {v.get('sharpe')}、最大回撤 {_pc(v.get('max_dd_pct'))}"
                                           for k, v in de.items()) + "。")
    L.append("")
    return L


# ------------------------------------------------------------------ 第六组
def _g6(g, cinfo) -> list:
    L = ["## 六、第六组：规则比较\n"]
    if "error" in g:
        return L + [f"出错：{g['error']}\n"]
    L.append(f"跑之前写定的 {g.get('n_compared')} 个新方案加现行规则。选和验分开：熊市出口、牛熊线、定档方式和候选数据用 2008–2016 年选、"
             "2017 年以后验；短期趋势用 2000–2007 年选、2008 年以后验。主要指标：前三个问题看仓位档位的夏普比率，"
             "趋势看分数和之后涨跌的相关，日元看系统性风险等级与回撤的相关，CFTC 看脆弱度的 6 个月倍数。\n")
    rows = []
    need = _need(g)
    for r in g.get("rows") or []:
        b = r.get("boot_validate") or {}
        loo = r.get("loo") or {}
        vb = r["validate"]["variant_brief"]
        rows.append([r["question"], r["label"], _arrow(r['select']['base'], r['select']['variant']),
                     _arrow(r['validate']['base'], r['validate']['variant']), _arrow(r['all']['base'], r['all']['variant']),
                     _yn(r.get("better_both")),
                     f"{b.get('diff')}（{b.get('p5')}–{b.get('p95')}）" if b else "—",
                     b.get("share_pos") if b else "—",
                     f"{loo.get('variant_better')}/{loo.get('n')}" if loo.get("n") else "—",
                     "是" if adopted(r, need) else "否",
                     vb.get("bear_days"), _pc(vb.get("bear_near_high_pct")), _pc(vb.get("tier_mdd"))])
    L.append(_t(["问题", "方案", "选（现行 → 方案）", "验（现行 → 方案）", "全段", "两段都更好", "验的差（90% 区间）",
                 "重抽样里方案更好的比例", "逐次留出仍更好", "达到采用条件", "验：熊市天数", "验：熊市离高点<3%",
                 "验：档位回撤"], rows))
    ok = [r["label"] for r in g.get("rows") or [] if adopted(r, need)]
    L.append("\n达到采用条件的方案：" + ("、".join(ok) if ok else "没有。按规矩保留现行规则") + "。")
    for r in g.get("rows") or []:
        if r.get("aug2024"):
            L.append(f"\n日元方案：2024 年 7–9 月风险等级最高 {r['aug2024']}（现行 {r.get('aug2024_base')}）。")
    if cinfo:
        L.append("\n候选数据的锚点（只按 2008–2016 年定）：" + "；".join(
            f"{k} 起 {v.get('first')}，锚点 {v.get('anchors')}" for part in cinfo.values() for k, v in part.items()
            if isinstance(v, dict)) + "。")
    L.append("\n采用条件：选和验两段都比现行好，通过第五组，而且好出的幅度超过第七组算出的随机波动"
             f"（比较了 {g.get('n_compared')} 个方案，单个方案要求重抽样里方案更好的比例不低于 "
             f"{round(1 - 0.05 / max(1, g.get('n_compared') or 1), 3)}）。一个都没通过就保留现行规则。\n")
    return L


# ------------------------------------------------------------------ 第七组
def _g7(g, res) -> list:
    L = ["## 七、第七组：结论能信几分\n"]
    if "error" in g:
        return L + [f"出错：{g['error']}\n"]
    bs = g.get("bootstrap") or {}
    if bs:
        L.append("**区间**（按日历年整块重抽样 1000 次，5%–95%）：\n")
        L.append(_t(["结论", "数值", "5%", "95%", "可信度"],
                    [[k, v["value"], v["p5"], v["p95"], "低" if v["low_confidence"] else "一般"] for k, v in bs.items()]))
    rd = g.get("random") or {}
    if rd:
        L.append("\n**随机对照**：把同样多、同样长的信号段随机放到有数的日子里，重复 1000 次。"
                 "“随机不差于真实的比例”越小越好，超过 5% 的不能当依据。\n")
        L.append(_t(["信号", "真实", "信号段", "随机中位数", "随机里最好的 5% 的分界", "随机不差于真实的比例"],
                    [[k, v["value"], v["clusters"], v["random_median"], v["random_p95"], v["share_random_as_good"]]
                     for k, v in rd.items()]))
    n5 = len(((res.get("group5") or {}).get("rows")) or [])
    n6 = (res.get("group6") or {}).get("n_compared") or 0
    n3 = sum(len(a["rows"]) for a in ((res.get("group3") or {}).get("ablation") or {}).values())
    L.append(f"\n**比较次数**：第三组 {n3} 个去掉维度的方案、6 条特殊规则，第五组 {n5} 个门槛挪动，第六组 {n6} 个规则方案。"
             "方案越多越容易有碰巧胜出的，所以第六组的采用门槛按比较次数提高（见上一节）。\n")
    return L


# ------------------------------------------------------------------ 代理版
def _proxy(res) -> list:
    L = ["## 八、代理版（2007 年以前用代理补数据）\n"]
    pc = res.get("proxy_checks") or []
    if pc:
        L.append("每个代理先在和原数据重叠的时段核对：同一口径下相关系数不低于 0.7、波动比在 0.5–2 之间才用，只用在原数据开始之前。\n")
        L.append(_t(["代理", "来源", "重叠天数", "相关系数", "波动比", "用不用", "补上的天数"],
                    [[r["proxy"], r["source"], r.get("overlap"), r.get("corr"), r.get("std_ratio"),
                      "用" if r.get("used") else ("不用：" + (r.get("why") or "对不上")), r.get("days_added")] for r in pc]))
    p = res.get("proxy") or {}
    if "error" in p:
        return L + [f"\n代理版出错：{p['error']}\n"]
    if not p:
        return L + ["\n没有跑代理版。\n"]
    cov = p.get("coverage") or {}
    if cov:
        L.append("\n加代理后各读数覆盖率达标（≥ 70%）的起点：" + "；".join(
            f"{_rn(k)} "
            f"{(v or {}).get('first_ok') or (v or {}).get('first_known') or (v or {}).get('first') or '—'}"
            for k, v in cov.items()) + "。正式结论仍以不含代理的版本为准，代理版的结论标为可信度低。\n")
    L += _g2(p.get("group2") or {})[1:]
    L += _g4(p.get("group4") or [], "**代理版的历次大跌复盘**")
    rows = []
    for r in p.get("group6") or []:
        c, cb = r["crisis_2000"], r["crisis_2000_base"]
        sv, sb = r.get("state_2000") or {}, r.get("state_2000_base") or {}
        rows.append([r["question"], r["label"],
                     f"{sb.get('bear_days', '—')}（{_pc(sb.get('bear_pct'))}） → {sv.get('bear_days', '—')}（{_pc(sv.get('bear_pct'))}）",
                     _arrow(sb.get("first_bear_day"), sv.get("first_bear_day")),
                     f"{_pc(cb.get('max_dd_pct'))} → {_pc(c.get('max_dd_pct'))}",
                     f"{_pc(cb.get('ret_pct'))} → {_pc(c.get('ret_pct'))}",
                     f"{r['tier_1993_base'].get('sharpe')} → {r['tier_1993'].get('sharpe')}"])
    if rows:
        L.append("\n**第六组方案在代理版上**：重点看 2000–2002 年（现行 → 方案）。代理版的仓位档位 2002 年才有（系统性风险覆盖率"
                 "那时才够），所以这段主要看市场状态：2000-03-24 前高到 2002 年底判熊市的天数和占比，以及前高后第几个交易日"
                 "第一次判熊市；回撤和收益只反映 2002 年那一段。在正式版胜出、却让这段明显变差的方案，列为存疑。\n")
        L.append(_t(["问题", "方案", "判熊市天数（占比）", "第一次判熊市", "2000–02 回撤", "2000–02 收益", "1993 年起夏普"], rows))
    L.append("")
    return L


# ------------------------------------------------------------------ 第一组：和每日管线对数
def _consistency(c) -> list:
    L = ["## 九、第一组补充：回测和每日管线一致吗\n"]
    if not c or c.get("note"):
        return L + [(c or {}).get("note", "没有做") + "\n"]
    L.append(f"对比 2026 年 6 月以来 {c.get('days')} 个交易日。差异的原因：{c.get('reasons')}\n")
    rows = [[_rn(k) if k != "top_fragility" else "脆弱度", v.get("days"), v.get("mean_abs_diff"), _pc(v.get("within2_pct")),
             v.get("max_abs_diff"), v.get("max_date"), v.get("live_only")] for k, v in (c.get("readings") or {}).items()]
    L.append(_t(["读数", "比的天数", "平均差（分）", "差 2 分以内", "最大差", "最大差的日子", "只有管线有数的天数"], rows))
    if c.get("level"):
        L.append(f"\n风险等级相同的日子 {_pc(c['level'].get('same_pct'))}；市场状态相同的日子 {_pc((c.get('state') or {}).get('same_pct'))}"
                 "（市场状态有记忆，起点不同，不同是预期之内）。")
    ind = c.get("indicators") or []
    if ind:
        L.append("\n有每日快照的日子里，差超过 5 分或一边缺数的指标：\n")
        L.append(_t(["日期", "指标", "管线", "回测", "管线分数", "回测分数", "管线数据日期", "说明"],
                    [[r["date"], r.get("name") or r["id"], r["live"], r["backtest"], r.get("live_score"),
                      r.get("backtest_score"), r.get("live_data_date"), r.get("note")] for r in ind[:80]]))
    L.append("")
    return L


def _appendix(res) -> list:
    L = ["## 附：覆盖率和自检\n"]
    sc = res.get("selfcheck") or {}
    L.append(f"重新组合和管线计分的自检：抽查 {sc.get('days')} 天、{sc.get('values')} 个读数，不一致 {sc.get('mismatch')} 个；"
             f"底部条件型指标照抄的计算与管线核对 {sc.get('cond_checked')} 个数，不一致 {sc.get('cond_mismatch')} 个。\n")
    cov = res.get("coverage") or {}
    rows = []
    for k, v in cov.items():
        if "by_decade" in v:
            rows.append([_rn(k) if k in ("short_trend", "mid_trend", "top_trigger", "bottom", "systemic") else
                         {"top_fragility": "脆弱度"}.get(k, k), v.get("first_ok")] +
                        [_pc(v["by_decade"].get(f"{d}0 年代")) for d in (199, 200, 201, 202)])
    L.append(_t(["读数", "最早达标日", "1990 年代", "2000 年代", "2010 年代", "2020 年代"], rows))
    return L

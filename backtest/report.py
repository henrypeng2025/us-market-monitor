"""把检验结果写成给人看的中文报告（Markdown）。只含汇总统计。"""
from __future__ import annotations

from .data import FRED_TIMING

LAG_TEXT = {"bday": "次 {n} 个工作日", "days": "数据日后 {n} 天", "month": "所属月份 1 日后 {n} 天"}
READING_NAMES = {"short_trend": "短期趋势", "mid_trend": "中期趋势", "top_fragility": "顶部脆弱度",
                 "top_trigger": "顶部触发信号", "bottom": "底部形成", "systemic": "系统性风险"}


def _f(x, unit="%"):
    return "—" if x is None else f"{x:g}{unit}"


def _table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join("—" if c is None else str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def verdicts(res) -> list[str]:
    """按事先定好的标准给出机械判断，不做主观取舍。"""
    out = []
    for key, label in (("trend_short", "短期趋势（看之后 1 个月）"), ("trend_mid", "中期趋势（看之后 3 个月）")):
        parts = []
        for p in res[key]["periods"]:
            if p.get("spearman_score") is None or p.get("spearman_200dma") is None:
                continue
            better = p["spearman_score"] > p["spearman_200dma"]
            parts.append(f"{p['period']}{'强于' if better else '不如'}200 日线（相关 {p['spearman_score']} 对 {p['spearman_200dma']}）")
        if parts:
            out.append(f"**{label}**：分数和之后涨跌的相关性，" + "；".join(parts) + "。")
    for p in res["top"]["periods"]:
        if "signals" not in p or p["period"] != "全部":
            continue
        for key, naive_key, tag, label in (
                ("触发信号 ≥ 70", "（触发信号有数的日子）", "trigger", "顶部触发信号"),
                ("顶部风险 ≥ 70（覆盖率不足）", None, "top", "顶部风险总分")):
            s = p["signals"].get(key, {})
            naive = [v.get("lift_6m") for k, v in p["signals"].items() if k.startswith("朴素") and v.get("lift_6m")
                     and ((naive_key in k) if naive_key else ("有数的日子" not in k))]
            best = max(naive) if naive else None
            if not s.get("days"):
                out.append(f"**{label}（全部）**：没有出现过 ≥70。")
                continue
            out.append(f"**{label}（{s['valid_from']} 起）**：≥70 之后 6 个月内出现 10% 回撤的概率 {_f(s.get('p_dd10_6m_pct'))}，"
                       f"是同期平时（{_f(s['base_6m_pct'])}）的 {s.get('lift_6m')} 倍，同期朴素信号最好的是 {best} 倍；"
                       f"{p['signal_clusters'].get(tag)} 段信号里 {p['false_alarm_clusters'].get(tag)} 段是误报；"
                       f"{len(p['episodes'].get(tag, []))} 次 10% 以上回撤，事前 6 个月内预警了 {_f(p['warned_share_pct'].get(tag))}。"
                       + ("脆弱度用免费数据最多只有 50% 覆盖率，总分仅供参考。" if tag == "top" else ""))
    for p in res["bottom"]["periods"]:
        if "signals" not in p or p["period"] != "全部":
            continue
        s, base = p["signals"].get("底部形成 ≥ 60", {}), p["signals"].get("对照：回撤 10% 以上的所有日子", {})
        if s.get("days"):
            out.append(f"**底部形成（全部）**：≥60 之后 6 个月上涨的比例 {_f(s.get('fwd126_win_pct'))}，"
                       f"回撤中的随便哪一天是 {_f(base.get('fwd126_win_pct'))}；之后 3 个月再创新低的概率 "
                       f"{_f(s.get('p_new_low_3m_pct'))}，对照组 {_f(base.get('p_new_low_3m_pct'))}。")
        else:
            out.append("**底部形成（全部）**：有效期内没有出现过 ≥60。")
    for p in res["systemic"]["periods"]:
        if p["period"] != "全部" or "levels" not in p:
            continue
        out.append(f"**系统性风险（全部）**：等级越高、之后 3 个月回撤越大——{'成立' if p['monotonic'] else '不完全成立'}"
                   f"（等级与之后回撤的相关 {p['spearman_level_vs_dd']}）。")
    for p in res["strategy"]["periods"]:
        if p["period"] != "全部":
            continue
        st = p["strategies"]
        t, bh = st["仓位档位表"], st["买入持有"]
        others = {k: v for k, v in st.items() if k not in ("仓位档位表",)}
        best_sharpe = max(others.items(), key=lambda kv: kv[1]["sharpe"])
        out.append(f"**仓位档位模拟（{p['from']} 起）**：年化 {_f(t['cagr_pct'])}、最大回撤 {_f(t['max_dd_pct'])}、夏普 {t['sharpe']}；"
                   f"买入持有 {_f(bh['cagr_pct'])}、{_f(bh['max_dd_pct'])}、{bh['sharpe']}；"
                   f"对照组里夏普最高的是{best_sharpe[0]}（{best_sharpe[1]['sharpe']}）。")
    return out


def render(res: dict) -> str:
    L = []
    L.append(f"# 美股监控系统回测结果（{res['variant_title']}）\n")
    L.append(f"生成于 {res['generated_utc']}；规则版本 {res['rules_version']}；回测区间 {res['date_range'][0]} 至 "
             f"{res['date_range'][1]}，共 {res['days']} 个交易日。\n")
    if res.get("variant") == "norgate":
        L.append("> 这是第三期第 3 步的结果：免费数据 + Norgate。" + res["variant_note"] + "\n")
    else:
        L.append("> 这是第三期第 1 步的结果：只用免费数据。" + res["variant_note"] + "\n")
    L.append("## 一、结论\n")
    L += [f"- {v}" for v in verdicts(res)]
    L.append("\n**这份结果能信几分**\n")
    L.append("- 评分规则的锚点是凭经验定的，不是用这段历史拟合出来的，所以整段历史对现行规则来说都算\"样本外\"；"
             "但规则设计时参考过 2008、2020、2022 年等著名行情，不能算完全没见过。")
    L.append("- 1990 年以来 10% 以上的回撤只有二十来次，20% 以上的只有几次，样本很小；分组统计用的是逐日数据，相邻日子高度重叠，"
             "\"独立样本数\"一栏是更诚实的样本量。")
    L.append("- 很多指标的免费历史很短（见第二节），早年的读数覆盖率不够，按系统规则不下结论，这些日子在检验里剔除了。")
    L.append("- 只检验，不调参：本报告没有改动任何规则。是否校准，等第一期过关后拿这些证据逐条讨论。\n")

    L.append("## 二、数据覆盖\n")
    rows = []
    for k, name in READING_NAMES.items():
        c = res["coverage"].get(k, {})
        by = c.get("by_decade", {})
        rows.append([name, c.get("first_ok_date")] + [_f((by.get(d) or {}).get("share_ok_pct")) for d in
                                                      ("1990s", "2000s", "2010s", "2020s")])
    L.append("覆盖率达到管线门槛（70%）的日子占比，按年代：\n")
    L.append(_table(["读数", "最早达标日", "1990 年代", "2000 年代", "2010 年代", "2020 年代"], rows))
    never = res.get("indicators_never") or []
    if never:
        L.append(f"\n整个回测期都没有数据的指标（{len(never)} 个）：" + "、".join(never) + "。")
    L.append("\n各指标最早有分数的日期：" + "；".join(f"{k} {v}" for k, v in sorted(res["indicator_first_dates"].items(),
                                                                         key=lambda kv: kv[1])) + "。\n")

    for key, title in (("trend_short", "三、短期趋势"), ("trend_mid", "四、中期趋势")):
        r = res[key]
        L.append(f"## {title}（看之后 {r['horizon_days']} 个交易日）\n")
        for p in r["periods"]:
            if "bands" not in p:
                L.append(f"- {p['period']}：{p.get('note')}")
                continue
            L.append(f"**{p['period']}**（{p['days']} 天，约 {p['independent_samples']} 个独立样本）："
                     f"分数与之后涨跌的相关 {p['spearman_score']}，200 日线距离的相关 {p['spearman_200dma']}；"
                     f"偏强以上减偏弱以下的平均收益差 {_f(p['strong_minus_weak_pct'])}，"
                     f"200 日线上方减下方 {_f(p['above_minus_below_200dma_pct'])}；分数与之后波动的相关 {p['spearman_score_vs_vol']}。\n")
            L.append(_table(["分档", "天数", "之后平均收益", "中位数", "上涨比例", "之后年化波动"],
                            [[b["band"], b["days"], _f(b.get("fwd_mean_pct")), _f(b.get("fwd_median_pct")),
                              _f(b.get("up_share_pct")), _f(b.get("fwd_vol_pct"))] for b in p["bands"]]))
            L.append("")

    L.append("## 五、顶部风险（之后 3 个月、6 个月内出现 10% 以上回撤）\n")
    L.append(f"脆弱度的免费数据最高只有 {_f(res['top'].get('fragility_cov_max'))} 覆盖率（缺 FactSet 估值和 FINRA 融资），"
             "按系统的 70% 门槛一天都不合格。所以这里触发信号按覆盖率达标的日子检验；总分和脆弱度照算，但只能参考。\n")
    for p in res["top"]["periods"]:
        if "signals" not in p:
            L.append(f"- {p['period']}：{p.get('note')}")
            continue
        L.append(f"**{p['period']}**（每个信号只在自己有数的日子里统计，\"平时\"是同一批日子的概率）\n")
        L.append(_table(["信号", "有数的日子从", "信号天数", "信号段", "3 个月内回撤 10%", "平时", "倍数",
                         "6 个月内回撤 10%", "平时", "倍数"],
                        [[k, v.get("valid_from"), v.get("days"), v.get("clusters"), _f(v.get("p_dd10_3m_pct")),
                          _f(v.get("base_3m_pct")), v.get("lift_3m"), _f(v.get("p_dd10_6m_pct")), _f(v.get("base_6m_pct")),
                          v.get("lift_6m")] for k, v in p["signals"].items()]))
        for tag, label in (("trigger", "触发信号 ≥ 70"), ("top", "顶部风险总分 ≥ 70")):
            eps = p["episodes"].get(tag) or []
            if eps:
                L.append(f"\n每次 10% 以上回撤，前高之前 6 个月内有没有出现{label}（括号里是提前的交易日数）：\n")
                L.append(_table(["前高", "谷底", "深度", "事前预警"],
                                [[e["peak"], e["trough"], _f(e["depth_pct"]),
                                  f"有（{e['lead_days']}）" if e["warned"] else "没有"] for e in eps]))
        L.append("")

    L.append("## 六、底部形成（之后 3/6/12 个月的收益，以及 3 个月内是否再创新低）\n")
    for p in res["bottom"]["periods"]:
        if "signals" not in p:
            L.append(f"- {p['period']}：{p.get('note')}")
            continue
        L.append(f"**{p['period']}**\n")
        L.append(_table(["信号", "天数", "信号段", "3 个月", "上涨比例", "6 个月", "上涨比例", "12 个月", "上涨比例", "3 个月内再创新低"],
                        [[k, v.get("days"), v.get("clusters"), _f(v.get("fwd63_mean_pct")), _f(v.get("fwd63_win_pct")),
                          _f(v.get("fwd126_mean_pct")), _f(v.get("fwd126_win_pct")), _f(v.get("fwd252_mean_pct")),
                          _f(v.get("fwd252_win_pct")), _f(v.get("p_new_low_3m_pct"))] for k, v in p["signals"].items()]))
        L.append("")

    L.append("## 七、系统性风险（各等级之后 3 个月的回撤与波动）\n")
    for p in res["systemic"]["periods"]:
        if "levels" not in p:
            L.append(f"- {p['period']}：{p.get('note')}")
            continue
        L.append(f"**{p['period']}**：等级越高回撤越大——{'成立' if p['monotonic'] else '不完全成立'}；"
                 f"等级与之后回撤的相关 {p['spearman_level_vs_dd']}。\n")
        L.append(_table(["等级", "天数", "平均最大回撤", "中位数", "最差 10%", "回撤 10% 的概率", "之后年化波动"],
                        [[x["level"], x["days"], _f(x.get("dd3m_mean_pct")), _f(x.get("dd3m_median_pct")),
                          _f(x.get("dd3m_worst10_pct")), _f(x.get("p_dd10_3m_pct")), _f(x.get("vol3m_pct"))]
                         for x in p["levels"]]))
        L.append("")

    s = res["strategy"]
    L.append("## 八、按仓位档位表持仓的模拟\n")
    why = "（SPY 上市）" if s["start"] <= "1993-02-01" else "（回测起点）"
    L.append(f"{s['note']} 模拟从 {s['start']} 开始{why}，其中 {s['no_tier_days']} 天没有仓位档位。"
             "这不是回测你的实际操作：只看总敞口上限，不含选股、七档估值和补仓规则。\n")
    for p in s["periods"]:
        L.append(f"**{p['period']}**（{p['from']} 至 {p['to']}）\n")
        L.append(_table(["方法", "年化收益", "年化波动", "最大回撤", "夏普", "收益÷回撤", "平均仓位", "每年调仓次数"],
                        [[k, _f(v["cagr_pct"]), _f(v["vol_pct"]), _f(v["max_dd_pct"]), v["sharpe"], v["calmar"],
                          _f(v["avg_exposure_pct"]), v["changes_per_year"]] for k, v in p["strategies"].items()]))
        L.append("")

    if res.get("private"):
        L.append("## 九、关键日期抽查\n")
        L.append("Norgate 版不列逐日读数（许可规定：由 Norgate 数据算出的逐日指标不能离开你的电脑），只看上面的汇总统计。\n")
    else:
        L += _snapshots(res)
    L.append("\n市场状态各自占的天数：" + "；".join(f"{k} {v}" for k, v in res["state_share"].items()) +
             "。仓位档位各自占的天数：" + "；".join(f"第 {k} 档 {v}" for k, v in res["tier_share"].items()) + "。\n")
    L += _rest(res)
    return "\n".join(L) + "\n"


def _snapshots(res) -> list[str]:
    L = ["## 九、关键日期抽查\n"]
    L.append(_table(["日期", "短期", "中期", "顶部风险", "底部", "系统性", "等级", "市场状态", "档位"],
                    [[d, v.get("short_trend"), v.get("mid_trend"), v.get("top_risk"), v.get("bottom"), v.get("systemic"),
                      v.get("level_rule"), v.get("market_state"), v.get("tier")] for d, v in res["snapshots"].items()]))
    return L


def _rest(res) -> list[str]:
    L = []
    sd = res.get("state_diag") or {}
    L.append("## 十、市场状态诊断\n")
    L.append("每种状态最长连续了多少个交易日：\n")
    L.append(_table(["状态", "最长连续天数", "从", "到"],
                    [[k, v["days"], v["from"], v["to"]] for k, v in (sd.get("longest") or {}).items()]))
    L.append(f"\n判为熊市的 {sd.get('bear_days')} 天里，标普离 52 周高点不到 3% 的有 {sd.get('bear_near_high_days')} 天；"
             f"判为牛市的 {sd.get('bull_days')} 天里，标普已从高点回撤 15% 以上的有 {sd.get('bull_deep_dd_days')} 天。"
             "这两个数越大，说明状态判断越滞后。\n")
    L.append("## 十一、逐年概况\n")
    L.append("每年各读数的平均覆盖率，以及风险等级、市场状态、仓位档位各占多少天。\n")
    L.append(_table(["年份", "短期", "中期", "脆弱度", "触发", "底部", "系统性", "等级", "市场状态", "档位", "平均仓位"],
                    [[y["year"], y["cov_short_trend"], y["cov_mid_trend"], y["cov_top_fragility"], y["cov_top_trigger"],
                      y["cov_bottom"], y["cov_systemic"], "、".join(f"{k} {v}" for k, v in y["levels"].items()),
                      "、".join(f"{k} {v}" for k, v in y["states"].items()),
                      "、".join(f"{k} {v}" for k, v in y["tiers"].items()), _f(y["avg_exposure_pct"])]
                     for y in res["yearly"]]))
    if res["crisis_months"]:
        L.append("\n**几次大跌期间的月末读数**\n")
    for name, rows in res["crisis_months"].items():
        L.append(f"{name}\n")
        L.append(_table(["月末", "短期", "中期", "顶部", "触发", "底部", "系统性", "系统覆盖率", "等级", "状态", "档位"],
                        [[r["date"], r["short"], r["mid"], r["top"], r["trigger"], r["bottom"], r["systemic"],
                          r["cov_systemic"], r["level"], r["state"], r["tier"]] for r in rows]))
        L.append("")

    L.append("## 十二、还没有检验的部分\n")
    L.append("- 下跌性质分类：管线还没有把它量化（由报告按说明书第 9 节判断），没法回测。")
    if res.get("variant") != "norgate":
        L.append("- 成分股宽度：要等 Norgate 的无幸存者偏差数据。" + res["variant_gap"])
    L.append("- FactSet 远期市盈率、盈利修正、超预期反应：免费历史只有几十周，回测期内基本缺失。")
    L.append("- FINRA 融资余额：管线只录入了最近 13 个月，回测期内基本缺失。")
    L.append("- 日元汇率和 CFTC 资管机构持仓两项候选：放在下一步，和现有规则比较时一起做。\n")

    L.append("## 附：数据按什么时间入账\n")
    rows = []
    for sid, spec in FRED_TIMING.items():
        kind, n = spec["lag"]
        info = res["fred_info"].get(sid, {})
        fr = (f"首次公布值 {info.get('first_release', 0)} 个，固定滞后 {info.get('fixed_lag', 0)} 个"
              if spec.get("first_release") else "—")
        rows.append([sid, LAG_TEXT[kind].format(n=n), fr, info.get("first_date"),
                     "失败：" + info["error"][:60] if info.get("error") else "正常"])
    L.append(_table(["FRED 序列", "可用时间", "首次公布值", "数据起点", "下载"], rows))
    ice = res["fred_info"].get("BAMLH0A0HYM2", {})
    ng = res.get("norgate_extras")
    if ng is not None:
        L.append("\nNorgate 附加数据（免费数据有的日子用免费数据，和管线一致；更早的历史用 Norgate 补）：\n")
        L.append(_table(["项目", "Norgate 代码", "名称", "起始", "最新", "补上的天数"],
                        [[v.get("label"), v.get("symbol") or "没找到", v.get("name"), v.get("first"), v.get("last"),
                          v.get("filled")] for v in ng.values()]))
        L.append("\n高收益和投资级利差：Norgate 的数据目录里只有\"CCC 级及以下\"的高收益利差，口径不同，不拿来顶替，2023 年以前照旧缺失。")
        b = res.get("norgate_breadth") or {}
        L.append(f"\n成分股宽度：名单“{b.get('watchlist')}”{b.get('symbols')} 只股票，用上 {b.get('used')} 只。"
                 + ("FRED 数据用公开下载（没有首次公布值，NFCI、首次申领、实时 Sahm 用的是修订后的数值）。"
                    if any((i or {}).get("mode") == "csv" for i in res["fred_info"].values()) else "") + "\n")
    ice_text = ("ICE BofA 利差在 FRED 上只保留近 3 年，用 2026-03-02 的存档版本补了 "
                f"{ice.get('vintage_rows')} 个更早的数据点。" if ice.get("vintage_rows") else
                f"ICE BofA 利差在 FRED 上只保留近 3 年（从 {ice.get('first_date')} 起）。" if ng is not None else
                f"ICE BofA 利差在 FRED 上只保留近 3 年（从 {ice.get('first_date')} 起），存档版本也一样，所以更早的高收益和"
                "投资级利差全部缺失；Norgate 也没有这两项（它只有\"CCC 级及以下\"的高收益利差，口径不同，不拿来顶替）。")
    L.append("\n其余数据：收盘价、Cboe 指数（VIX、VIX3M、SKEW）、Cboe 认沽/认购比当天可用；AAII 调查当天公布；"
             "道富 ETF 份额次一个工作日；Shiller CAPE 所属月份 1 日后 36 天。" + ice_text + "\n")
    L.append("数据采集记录：\n")
    L.append(_table(["来源", "结果", "最新日期"], [[e["source"], "成功" if e["ok"] else "失败", e.get("last_date")]
                                              for e in res["data_log"]]))
    return L

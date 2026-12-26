"""从 monitor/rules.py 生成 docs/design/评分规则_程序版.md。

程序实际执行的是 rules.py。这份文件把它逐项列成表，用来和设计说明书"评分规则"标签页逐行核对：
两边不一致时，以改动记录为准找出哪一边漏改。tests/ 里有一项测试保证本文件与 rules.py 同步。

用法：python tools/render_rules.py          重新生成
      python tools/render_rules.py --check  只检查是否同步（不同步时退出码 1）
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from monitor import rules as R  # noqa: E402

OUT = ROOT / "docs" / "design" / "评分规则_程序版.md"
SRC = {"pipeline": "管线自动采集", "manual": "人工录入（data/manual/）", "external": "管线不采集"}


def g(x) -> str:
    return f"{x:g}"


def anchors(a) -> str:
    return "；".join(f"{g(x)} → {g(y)}" for x, y in a)


def render() -> str:
    L = [f"# 评分规则（程序版）{R.RULES_VERSION}", "",
         "由 tools/render_rules.py 从 monitor/rules.py 生成，不要手改。程序计分和判定用的就是这些数字；",
         "文字说明以设计说明书“评分规则”标签页为准，两边的数字必须一致。", "",
         "计分：每个指标按锚点线性插值，超出两端按端点封顶；维度分 = 有效指标得分的平均；",
         "读数 = 有效维度分按权重加权 ÷ 有效维度权重之和；覆盖率 = 有效指标权重之和 ÷ 全部权重"
         "（指标权重 = 维度权重 ÷ 该维度指标数）。", ""]
    n = 0
    for key, spec in R.READINGS.items():
        L += [f"## {spec['name']}（{key}）", "", "| 维度（权重） | 指标 | 代号 | 计分锚点（数值 → 分数） | 单位 | 来源 |",
              "| --- | --- | --- | --- | --- | --- |"]
        for dkey, (dname, w, items) in spec["dims"].items():
            for iid, iname, anc, unit, src in items:
                n += 1
                L.append(f"| {dname}（{w:.1%}） | {iname} | {iid} | {anchors(anc)} | {unit} | {SRC[src]} |")
        L.append("")
    L += [f"共 {n} 个计分指标。", "",
          "## 合成与特殊规则", "",
          f"- 顶部风险 = {g(R.TOP_WEIGHTS['fragility'])} × 脆弱度 + {g(R.TOP_WEIGHTS['trigger'])} × 触发信号。",
          f"- 底部形成：{'、'.join(R.READINGS['bottom']['dims'][d][0] for d in R.BOTTOM_CONDITIONAL_DIMS)}两个维度只在近 3 个月"
          "（63 个交易日）内出现过 10% 以上回撤时计分，否则记 0（规则结果，不算缺失）。",
          f"- 底部形成封顶：{'、'.join(R.READINGS['bottom']['dims'][d][0] for d in R.BOTTOM_CAP_DIMS)}三个维度加权合计低于 40 时，总分最高 60。",
          "- 宽度背离指标：标普距 52 周高点超过 3% 时固定记 25 分。",
          f"- 时效（按数据所属日期的自然日）：日频 {R.MAX_AGE_DAYS['daily']} 天、周频 {R.MAX_AGE_DAYS['weekly']} 天、"
          f"月频 {R.MAX_AGE_DAYS['monthly']} 天；过期记未获取，不计分。",
          f"- 覆盖率低于 {R.MIN_COVERAGE}% 的读数为低置信度，不参与风险等级和市场状态的判定。", "",
          "## 系统性风险等级", "",
          "- 等级：" + "；".join(f"{name}（{R.LEVEL_NAMES[name]}）{lo}–{min(up, 100)}"
                               for (up, name), lo in zip(R.LEVELS, [0] + [u for u, _ in R.LEVELS[:-1]]))
          + "（含下限、不含上限，100 归 L5）。",
          f"- 升级当天生效；当日等级（加权分对应等级与硬触发要求等级中较高者）连续 {R.DOWNGRADE_DAYS} 个交易日低于规则等级，"
          "期满后降到这段时间里出现过的最高当日等级。", ""]
    H = R.HARD_TRIGGERS
    (hi, hil), (lo, lol) = H["hy_oas"]
    s, v = H["sofr_iorb"], H["vix_term"]
    L += ["硬触发（任一条成立，当日等级至少到对应档位）：", "",
          f"- 高收益 OAS 高于 {g(lo)}%：至少 {lol}；高于 {g(hi)}%：至少 {hil}。",
          f"- STLFSI4 高于其有数据以来（1993 年底起）的 {H['stlfsi4_quantile'][0]:.0%} 分位：至少 {H['stlfsi4_quantile'][1]}。",
          f"- SOFR − IORB 近 {s['median_window']} 个交易日的中位数高于 {g(s['median_bp'])} 个基点，"
          f"或连续 {s['acute_days']} 个交易日高于 {g(s['acute_bp'])} 个基点：至少 {s['level']}。",
          f"- VIX ÷ VIX3M 连续 {v['days']} 天大于 {g(v['ratio'])}：至少 {v['level']}。",
          f"- 实时 Sahm 规则达到 {g(H['sahm'][0])}：至少 {H['sahm'][1]}。", ""]
    S = R.STATE_RULES
    b, e, r_, bx, ex, rx = S["bull"], S["bear"], S["range"], S["bull_exit"], S["bear_exit"], S["range_exit"]
    al = S["bear_alt"]
    L += ["## 市场状态（趋势强度指中期趋势）", "",
          "| 状态 | 进入条件（全部满足） | 转换信号 |", "| --- | --- | --- |",
          f"| 牛市 | 中期趋势连续 {b['days']} 个交易日不低于 {b['mid_min']}；标普收于 200 日线之上且 200 日线近 20 个交易日上升；"
          f"200 日线上方占比高于 {b['above200_min']}% | 中期趋势跌破 {bx['mid_below']}；或顶部风险不低于 {bx['top_min']} 且中期趋势"
          f"较 {bx['lookback']} 个交易日前下降超过 {bx['mid_drop']} 分 |",
          f"| 熊市 | 中期趋势连续 {e['days']} 个交易日不高于 {e['mid_max']}；标普收于 200 日线之下且 200 日线近 20 个交易日下降；"
          f"200 日线上方占比低于 {e['above200_max']}%；系统性风险规则等级至少 L3 或高收益 OAS 近 3 个月扩大。"
          f"或者另一条入口：标普距 52 周最高收盘跌 {al['drawdown_min']}% 以上，且收于 200 日线之下 | "
          f"底部形成不低于 {ex['bottom_min']}；或中期趋势连续 {ex['mid_days']} 个交易日不低于 {ex['mid_min']} 且标普收于 200 日线之上 |",
          f"| 震荡 | 中期趋势连续 {r_['days']} 个交易日在 {r_['low']}–{r_['high']} 之间；200 日线近 20 个交易日变化的绝对值小于 "
          f"{g(r_['flat_slope_pct'])}% | 进入震荡满 {rx['days']} 个交易日后，中期趋势连续 {rx['days']} 个交易日高于 {rx['above']} "
          f"或低于 {rx['below']} |",
          f"| 趋势转换 | 出现上面任一转换信号（当天生效） | 牛市、熊市、震荡哪个的进入条件先全部满足就进入哪个；"
          f"满 {S['transition_max_days']} 个交易日都不满足，记为震荡 |", "",
          "每个交易日最多变一次状态；中期趋势覆盖率不足或缺关键数据的日子状态不变。", "",
          f"- 牛市或震荡里，熊市的另一条入口成立也算转换信号：当天先转为趋势转换，下一个交易日仍满足才判熊市。",
          f"- 修断 1：熊市至少保持 {S['bear_min_days']} 个交易日，这期间不看转换信号。",
          "- 修断 2：熊市结束以后，标普创出 52 周收盘新高之前，只有收盘跌破那段熊市的最低收盘，才重新判熊市。", ""]
    J = R.JUDGE
    L += ["## 报告判定", "",
          f"- 当日预期波幅 σ(%) = 前一交易日 VIX 收盘 ÷ {g(J['sigma_divisor'])}。",
          f"- 涨跌判定：≥ +{g(J['move_sigma'])}σ 为上涨，≤ −{g(J['move_sigma'])}σ 为下跌，其间为持平。",
          f"- 盘前信号一（短期趋势）：≥ {J['tendency_bull']} 偏多，≤ {J['tendency_bear']} 偏空，其间中性。",
          "- 盘前信号二（前一交易日收盘位置）：上三分之一偏多，下三分之一偏空，中间中性。",
          f"- 倾向：两个以上信号同向即为该倾向，否则中性。置信度：三个同向为高，两个同向为中，其余为低；"
          f"短期趋势覆盖率低于 {R.MIN_COVERAGE}% 一律为低；锚点回测校准前最高为{J['max_confidence']}。",
          f"- 顶部标签：触发信号达到 {J['top_warning_trigger']} 写“触发信号偏高”；脆弱度达到 {J['top_fragile']} 而触发信号未到写“高脆弱、未触发”。",
          f"- 放量下跌日：标普下跌至少 {g(J['distribution_drop_pct'])}% 且成交量高于前一交易日。",
          f"- 窄幅上涨：价格子分不低于 {J['narrow_price_min']} 而宽度子分低于 {J['narrow_breadth_max']}。",
          f"- 单维度信号：顶部触发信号或系统性风险低于 50，而其中只有一个维度子分达到 {J['single_dim_extreme']}。",
          f"- 标普回撤达到 {J['bottom_expand_drawdown']}% 才展开底部形成与下跌性质分析。",
          f"- 错误复盘：倾向与收盘结果一致为正确；偏多或偏空而方向相反为误报，其中之后 {J['early_days']} 个交易日按倾向方向累计变动超过 "
          f"{g(J['early_sigma'])}σ 的记为过早；中性而开盘到收盘涨跌超过 {g(J['miss_sigma'])}σ 为漏报；其余为未兑现。", "",
          "## 解读区间", ""]
    names = {"trend": "短期与中期趋势", "top": "顶部风险", "bottom": "底部形成"}
    for k, bands in R.BANDS.items():
        L.append(f"- {names[k]}：" + "；".join(f"{lab}（≥ {lo}）" for lo, lab in bands) + "。")
    F = R.ETF_FLOWS
    L += ["", "## ETF 资金流", "",
          "- 数据：道富（State Street SPDR）基金页面公布的净值历史文件（每日净值、份额、净资产）。",
          "- 每日净流入 = 当日份额变化 × 当日净值；拆股或并股日先按比例还原。",
          "- N 日净流入占比 = N 日净流入合计 ÷ N 日前的净资产；一组基金按合计计算。",
          f"- 计分（fl_etf20）：{'、'.join(F['score_basket'])}，{F['score_window']} 日。",
          "- 只做文字分析、不计分的分组（" + "、".join(f"{w} 日" for w in F["windows"]) + "）："
          + "；".join(f"{k}（{'、'.join(v)}）" for k, v in F["groups"].items()) + "。",
          f"- 范围：{F['not_covered']}。"]
    P = R.POSITION
    L += ["", f"## 仓位档位（用户 {P['confirmed']} 确认）", "",
          "| 档 | 适用情形 | 总敞口上限 | 融资 | 价值仓补仓 |", "| --- | --- | --- | --- | --- |"]
    for t in R.POSITION_TIERS:
        L.append(f"| {t['tier']} | {t['when']} | {t['exposure_cap']}% | {t['margin']} | {t['value_add']} |")
    L += ["",
          "总敞口上限按市场状态和风险等级查下表；110%、100%、80%、60%、40% 分别是第 1 到第 5 档，融资和价值仓补仓照上表各档的规定。", "",
          "| 市场状态 | " + " | ".join(P["levels"]) + " |", "| --- |" + " --- |" * len(P["levels"])]
    for st, row in P["cap_table"].items():
        L.append(f"| {st}" + ("（含未定）" if st == P["default_state"] else "") + " | " + " | ".join(f"{c}%" for c in row) + " |")
    L += ["",
          f"- 第 4 档的例外：底部形成读数不低于 {P['bottom_resume']} 且覆盖率不低于 {R.MIN_COVERAGE}%。",
          "- 系统不读持仓，只给出当前落在哪一档。",
          "- R5 下跌确认提示（monitor/r5.py）只作提示，不改变档位。"]
    return "\n".join(L) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        ok = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("同步" if ok else "不同步：请运行 python tools/render_rules.py")
        return 0 if ok else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"已生成 {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

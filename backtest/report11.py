"""第十一组（修正后复核）的报告段落。只用汇总统计。"""
from __future__ import annotations

from .group10 import DEEP, DEEP_PROXY, POS_PERIODS
from .group11 import CUR, CUR_FIX, NEW, STATES
from .report10 import SHORT, _first, _p4, _pair, _pc, _t


def _ok(v):
    return "✓" if v else "✗"


def _fx(o, p, key):
    a = ((o or {}).get("fix") or {}).get(key)
    b = ((p or {}).get("fix") or {}).get(key)
    return f"{'—' if a is None else a} / {'—' if b is None else b}"


def render(g: dict) -> list:
    L = ["## 第十一组：修正后复核（第 7 次运行新增，先看这一节）\n",
         "> 方案、修断规则和过关标准在跑之前写进了设计说明书第 12.1 节第十一组，你确认后才改程序，跑完没有改。"
         "XC+E2 的成绩第 6 次运行已经看到，所以这次只算复核，可信度比事先写定的低。\n"]
    if not g or "error" in g:
        L.append(f"没有算出来：{(g or {}).get('error', '没有结果')}\n")
        return L
    d = g.get("definition") or {}
    rows = g.get("rows") or []
    by = {r["code"]: r for r in rows}
    cur, cf, new = by.get(CUR) or {}, by.get(CUR_FIX) or {}, by.get(NEW) or {}

    L.append("### 11.1 结论\n")
    if g.get("passed"):
        L.append("- **XC+E2 加修断四条都过。** 按写定的用法：12 月 20 日第一期过关后，经你同意，和新仓位表一起写进每日管线。")
    else:
        ck = new.get("checks") or {}
        miss = [n for k, n in (("c1", "第 1 条"), ("c2", "第 2 条"), ("c3", "第 3 条"), ("c4", "第 4 条")) if not ck.get(k)]
        L.append(f"- **XC+E2 加修断没过**（没过的：{'、'.join(miss) or '—'}）。按写定的用法：熊市入口、出口保持现行。")
    fo = cf.get("fix_ok") or {}
    L.append(f"- 现行规则加修断：第 1、2 条不比不修的差 {_ok(fo.get('no_worse_c1c2'))}；四次大跌判熊不变晚 "
             f"{_ok(fo.get('deep_not_later'))}；修断生效 {_ok(fo.get('fix_effective'))}。"
             + ("三项都满足，修断可以经你同意写进管线。" if fo.get("ok") else "没有三项都满足，修断先不进管线，拿结果回来讨论。"))
    if not d.get("has_proxy"):
        L.append("- 注意：代理版没有算出来，第 3 条（2000–02）无法检验，所以不能算过关。")
    o, co = new.get("official") or {}, cur.get("official") or {}
    if o and co and not o.get("note"):
        L.append(f"- XC+E2 加修断和不修的现行规则比（正式版 2008 年以后）：熊市日离高点不到 3% 的占比 "
                 f"{_pc(co.get('bear_near_high_pct'))} → {_pc(o.get('bear_near_high_pct'))}；熊市天数 {co.get('bear_days')} → "
                 f"{o.get('bear_days')}；最长一段 {co.get('bear_max_run')} → {o.get('bear_max_run')} 个交易日；每年切换 "
                 f"{co.get('changes_per_year')} → {o.get('changes_per_year')} 次；判熊以后标普还跌（中位）"
                 f"{_pc(co.get('median_further_fall_pct'))} → {_pc(o.get('median_further_fall_pct'))}。")
    L.append("")

    L.append("### 11.2 三种规则比一比\n")
    L.append(f"过关标准（只用来判 XC+E2 加修断）：① 熊市日离 52 周高点不到 3% 的占比 ≤ {d.get('near_high_max')}%；"
             f"② 新高日判为熊市 ≤ {d.get('new_high_bear_max')}%；③ 四次大跌至少 {d.get('deep_need')} 次在最低点之前判熊，"
             "且 2000–02 比现行早；④ 修断生效（见 11.3）。①②④ 正式版（2008 年以后）和代理版（1991 年以后）都要满足，"
             "表里写成“正式 / 代理”。切换次数只列出来，不设门槛。“前高后第几天判熊”的四个数依次是 "
             + "、".join(SHORT[k] for k in DEEP) + f"（{SHORT[DEEP_PROXY]} 用代理版）。\n")
    trs = []
    for r in rows:
        o, p, ck = r.get("official") or {}, r.get("proxy") or {}, r.get("checks") or {}
        concl = ("过" if r.get("passed") else "没过") if r["code"] == NEW else (
            "只作参考" if r["code"] == CUR else ("不变差" if (r.get("fix_ok") or {}).get("ok") else "有变差"))
        trs.append([r.get("name", r["code"]), _pair(o, p, "bear_near_high_pct"), _pair(o, p, "new_high_bear_pct"),
                    _pair(o, p, "changes_per_year", pct=False),
                    " / ".join(_first((r.get("deep") or {}).get(k)) for k in DEEP),
                    f"{o.get('bear_days')} / {p.get('bear_days', '—')}", f"{o.get('bear_periods')} / {p.get('bear_periods', '—')}",
                    _pc(o.get("median_further_fall_pct")), o.get("false_bears"),
                    "".join(_ok(ck.get(k)) for k in ("c1", "c2", "c3", "c4")) if r["code"] == NEW else "—", concl])
    L.append(_t(["规则", "熊市日离高点<3%", "新高日判熊", "每年切换", "前高后第几天判熊", "熊市天数", "熊市段数",
                 "判熊后还跌（中位，正式）", "假熊市（正式）", "①②③④", "结论"], trs))
    L.append("\n假熊市：判熊以后到退出，标普没有再跌 5% 以上的熊市段数。“没判熊”= 最低点之前一直没有判为熊市；"
             "“没数”= 那时还没有市场状态。")
    L.append(f"\nXC+E2：熊市出口{d.get('exit_xc', '')}；熊市入口{d.get('entry_e2', '')}。"
             "修断：" + "；".join(f"{i + 1}. {x}" for i, x in enumerate(d.get("fix") or [])) + "。\n")

    L.append("### 11.3 修断有没有生效\n")
    L.append("“一天一断”= 退出熊市第二天、没跌破前低也没创新高又判回熊市（第 6 次运行发现的毛病）。"
             "“这段熊市的最低收盘”含退出那天的收盘。每格“正式 / 代理”。\n")
    trs = []
    for r in rows:
        o, p = r.get("official") or {}, r.get("proxy") or {}
        trs.append([r.get("name", r["code"]), _fx(o, p, "one_day_breaks"), _fx(o, p, "short_bears"),
                    _fx(o, p, "bad_reentries"), _fx(o, p, "reentry_next_day_all")])
    L.append(_t(["规则", "一天一断", f"不满 {d.get('min_bear_days', 20)} 个交易日的熊市", "没跌破前低、没创新高就判回熊市",
                 "退出第二天就判回（含跌破前低的）"], trs))
    for r in rows:
        if r["code"] == CUR:
            continue
        for ver, v in (("正式", r.get("official") or {}), ("代理", r.get("proxy") or {})):
            fx = v.get("fix") or {}
            if fx.get("bad_reentry_starts") or fx.get("short_bear_starts"):
                L.append(f"\n- {r.get('name')}（{ver}）有问题的熊市段开始日："
                         + "、".join((fx.get("bad_reentry_starts") or []) + (fx.get("short_bear_starts") or [])))
    L.append("")

    L.append("### 11.4 每种状态平均维持多久（正式版 2008 年以后 / 代理版）\n")
    trs = []
    for r in rows:
        so = (r.get("official") or {}).get("segments") or {}
        sp = (r.get("proxy") or {}).get("segments") or {}
        cells = [r.get("name", r["code"])]
        for s in list(STATES) + ["全部"]:
            a, b = so.get(s) or {}, sp.get(s) or {}
            cells.append(f"{a.get('segments', '—')} 段 {a.get('avg_days') or '—'} 天 / "
                         f"{b.get('segments', '—')} 段 {b.get('avg_days') or '—'} 天")
        trs.append(cells)
    L.append(_t(["规则"] + list(STATES) + ["全部"], trs))
    L.append("\n“天”是交易日；区间两头被截断的段也算在内。\n")

    for r in (new, cf):
        per = [x for x in (r.get("proxy_periods") or []) if x["start"] < "2008-01-01"] + (r.get("official_periods") or [])
        if not per:
            continue
        L.append(f"### 逐段熊市：{r.get('name')}\n")
        L.append("2008 年以前来自代理版，2008 年以后来自正式版；只列标普自己的日期和涨跌。\n")
        L.append(_t(["开始", "结束", "交易日", "判熊时已跌", "之后还跌", "最低点", "最低点后第几天退出", "退出时离低点涨了"],
                    [[x["start"], x.get("end") or "还没结束", x["days"], _pc(x.get("dd_at_start_pct")),
                      _pc(x.get("further_fall_pct")), x.get("trough"), x.get("exit_after_trough_days"),
                      _pc(x.get("rise_at_exit_pct"))] for x in per]))
        L.append("")

    pos = g.get("positions") or {}
    L.append("### 11.5 仓位的代价\n")
    L.append("按仓位上限持有 SPY，融资成本和交易成本同第九组；新表 = 第 14 节“已定、待实施”的表（等级没数按 L2、最多 100%）。"
             "每格是 年化 / 最大回撤 / 夏普 / 收益 ÷ 最大回撤。只看代价，不按夏普取舍。"
             + ("" if g.get("passed") else "XC+E2 加修断没过，第 4–6 种只作参考。") + "\n")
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
    keep = [x for x in pr if x["name"][:1] in ("1", "2", "3", "4", "5", "6") or x["name"].endswith("买入持有")]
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
    L.append("怎么用：新表是你按自己的风险偏好定的，回测不推翻它，只把代价摆清楚。R5 要不要叠加（第 5、6 种），你看完再定。"
             "规则要改进每日管线，都等 12 月 20 日第一期过关后、经你同意再动。\n")
    return L

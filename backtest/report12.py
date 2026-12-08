"""第十二组（确认天数）的报告段落。只用汇总统计。"""
from __future__ import annotations

from .group10 import DEEP, DEEP_PROXY
from .group12 import BASE, POS_PERIODS, SCHEMES
from .report10 import SHORT, _first, _p4, _pair, _pc, _t

CODES = [s[0] for s in SCHEMES]


def _ok(v):
    return "✓" if v else "✗"


def _counts(b: dict, state: str) -> str:
    x = (b or {}).get(state) or {}
    n = x.get("entries")
    if not n:
        return "没有进入过"
    return f"{n} 次：" + "；".join(f"{k} {v}" for k, v in (x.get("counts") or {}).items())


def render(g: dict) -> list:
    L = ["## 第十二组：确认天数（第 8 次运行新增，先看这一节）\n",
         "> 方案和采用条件在跑之前写进了设计说明书第 12.1 节第十二组，你确认后才改程序，跑完没有改。"
         "这几段慢的回调是第 7 次运行看到以后才拿来测的，所以就算有写法过了，可信度也比事先写定的低。\n"]
    if not g or "error" in g:
        L.append(f"没有算出来：{(g or {}).get('error', '没有结果')}\n")
        return L
    d = g.get("definition") or {}
    rows = g.get("rows") or []
    by = {r["code"]: r for r in rows}
    base = by.get(BASE) or {}
    sc = g.get("selfcheck") or {}

    L.append("### 12.1 结论\n")
    ch = g.get("chosen")
    if ch:
        r = by[ch]
        L.append(f"- **{ch}（{r.get('name')}）四条都过，按写定的选法选中它。** 按写定的用法：12 月 20 日第一期过关后，"
                 "经你同意，和 XC+E2、修断、新仓位表一起写进每日管线。")
        others = [x["code"] for x in rows if x.get("passed") and x["code"] != ch]
        if others:
            L.append(f"- 也过了的：{'、'.join(others)}（判熊后还跌的中位数没有 {ch} 深，或一样深但切换更多）。")
    else:
        L.append("- **没有写法四条都过，保持连续 20 个交易日。** XC+E2 加修断照原样，12 月 20 日第一期过关后经你同意写进管线。")
    for r in rows:
        if r["code"] == BASE:
            continue
        ck = r.get("checks") or {}
        miss = [n for k, n in (("c1", "第 1 条"), ("c2", "第 2 条"), ("c3", "第 3 条"), ("c4", "第 4 条")) if not ck.get(k)]
        L.append(f"- {r['code']}：" + ("四条都过。" if not miss else f"没过 {'、'.join(miss)}。"))
    if not d.get("has_proxy"):
        L.append("- 注意：代理版没有算出来，第 1 条里的 2000–02 和两个版本分别看的几项都无法检验，所以都不能算过。")
    L.append(f"- 自检：W20 和第 7 次运行的 XC+E2 加修断逐日比，正式版 {sc.get('vs_run7_official')} 天不同、代理版 "
             f"{sc.get('vs_run7_proxy', '—')} 天不同；把 20 天写成参数再跑一遍，正式版 {sc.get('explicit20_official')} 天不同、"
             f"代理版 {sc.get('explicit20_proxy', '—')} 天不同。" + ("通过。" if sc.get("ok") else "**没通过，这一组的结果先不作数。**"))
    L.append("")

    L.append("### 12.2 五种写法比一比\n")
    L.append(f"采用条件（和 W20 比，四条都要满足）：① 第十一组四条照样都过；② 判熊后还跌的中位数正式版比 W20 深 "
             f"{d.get('fall_margin')} 个百分点以上、代理版不变浅，四次大跌判熊都不比 W20 晚；③ 假熊市段数、不满 "
             f"{d.get('short_bull')} 个交易日的牛市段数都不比 W20 多；④ 每年切换不比 W20 多 {d.get('switch_slack')} 次以上。"
             "每格“正式 / 代理”（正式版 2008 年以后，代理版 1991 年以后）。“前高后第几天判熊”依次是 "
             + "、".join(SHORT[k] for k in DEEP) + f"（{SHORT[DEEP_PROXY]} 用代理版）。\n")
    trs = []
    for r in rows:
        o, p, ck = r.get("official") or {}, r.get("proxy") or {}, r.get("checks") or {}
        trs.append([f"{r['code']} {r.get('name')}", _pair(o, p, "median_further_fall_pct"),
                    " / ".join(_first((r.get("deep") or {}).get(k)) for k in DEEP),
                    _pair(o, p, "false_bears", pct=False), _pair(o, p, "short_bulls", pct=False),
                    _pair(o, p, "changes_per_year", pct=False), _pair(o, p, "bear_near_high_pct"),
                    _pair(o, p, "new_high_bear_pct"), _pair(o, p, "bear_periods", pct=False),
                    "—" if r["code"] == BASE else "".join(_ok(ck.get(k)) for k in ("c1", "c2", "c3", "c4"))])
    L.append(_t(["写法", "判熊后还跌（中位）", "前高后第几天判熊", "假熊市段数", f"不满 {d.get('short_bull')} 天的牛市",
                 "每年切换", "熊市日离高点<3%", "新高日判熊", "熊市段数", "①②③④"], trs))
    L.append("\n假熊市：判熊以后到退出，标普没有再跌 5% 以上的熊市段。“没判熊”= 最低点之前一直没有判为熊市。\n")

    L.append("**牛市一侧（只列出，不参与取舍）**\n")
    trs = []
    for r in rows:
        o, p = r.get("official") or {}, r.get("proxy") or {}
        trs.append([r["code"], _pair(o, p, "new_high_bull_pct"), _pair(o, p, "bull_rise_from_low_median_pct"),
                    _pair(o, p, "bull_segments", pct=False)])
    L.append(_t(["写法", "新高日判为牛市", "判牛时离近一年最低收盘已涨（中位）", "牛市段数"], trs))
    L.append("")

    L.append("### 12.3 卡点：进入牛市、熊市时最后满足的是哪一条\n")
    L.append("每次进入，看几条进入条件里哪一条最后才满足（并列的都算）。“中期趋势”多，缩短天数才有用；"
             "“200 日线下降”“200 日线上方占比”多，缩短天数帮不上忙。“进入趋势转换时条件已全部满足”= 挡住它的只是每天最多变一次。\n")
    trs = []
    for r in rows:
        b = r.get("binding") or {}
        trs.append([r["code"], _counts(b.get("official"), "熊市"), _counts(b.get("proxy"), "熊市"),
                    _counts(b.get("official"), "牛市"), _counts(b.get("proxy"), "牛市")])
    L.append(_t(["写法", "进入熊市（正式）", "进入熊市（代理）", "进入牛市（正式）", "进入牛市（代理）"], trs))
    L.append("")

    slow = g.get("slow") or []
    L.append("### 12.4 W20 里判熊后再跌不到 5% 的那几段\n")
    if not slow:
        L.append("W20 里没有这样的熊市段。\n")
    else:
        L.append("每段从判熊之前的 52 周收盘新高算起，到 W20 退出熊市为止；2008 年以前用代理版。每格是 "
                 "前高后第几天判熊 / 判熊时已跌 / 之后还跌（到这段结束前的最低收盘）。只列标普自己的日期和涨跌。\n")
        trs = []
        for w in slow:
            cells = [f"{w['start']}（前高 {w['peak']}）", "、".join(w.get("w20_last") or []) or "—"]
            for code in CODES:
                x = (w.get("schemes") or {}).get(code) or {}
                cells.append("没判熊" if not x.get("bear") else
                             f"{x.get('day_after_peak')} / {_pc(x.get('dd_at_bear_pct'))} / {_pc(x.get('further_fall_pct'))}")
            trs.append(cells)
        L.append(_t(["W20 判熊那段", "W20 卡点"] + CODES, trs))
        L.append("")

    per = [x for x in (base.get("proxy_periods") or []) if x["start"] < "2008-01-01"] + (base.get("official_periods") or [])
    if ch:
        cper = [x for x in (by[ch].get("proxy_periods") or []) if x["start"] < "2008-01-01"] + (by[ch].get("official_periods") or [])
    else:
        cper = []
    for title, pp in ((f"逐段熊市：W20（{base.get('name')}）", per), (f"逐段熊市：{ch}", cper)):
        if not pp:
            continue
        L.append(f"### {title}\n")
        L.append("2008 年以前来自代理版，2008 年以后来自正式版；只列标普自己的日期和涨跌。\n")
        L.append(_t(["开始", "结束", "交易日", "判熊时已跌", "之后还跌", "最低点", "最低点后第几天退出", "退出时离低点涨了"],
                    [[x["start"], x.get("end") or "还没结束", x["days"], _pc(x.get("dd_at_start_pct")),
                      _pc(x.get("further_fall_pct")), x.get("trough"), x.get("exit_after_trough_days"),
                      _pc(x.get("rise_at_exit_pct"))] for x in pp]))
        L.append("")

    L.append("### 12.5 每种状态平均维持多久（正式版 2008 年以后 / 代理版）\n")
    states = ("牛市", "熊市", "震荡", "趋势转换", "全部")
    trs = []
    for r in rows:
        so = (r.get("official") or {}).get("segments") or {}
        sp = (r.get("proxy") or {}).get("segments") or {}
        cells = [r["code"]]
        for s in states:
            a, b = so.get(s) or {}, sp.get(s) or {}
            cells.append(f"{a.get('segments', '—')} 段 {a.get('avg_days') or '—'} 天 / "
                         f"{b.get('segments', '—')} 段 {b.get('avg_days') or '—'} 天")
        trs.append(cells)
    L.append(_t(["写法"] + list(states), trs))
    L.append("")

    pos = g.get("positions") or {}
    L.append("### 12.6 新仓位表配每种写法的代价（只列出，不参与取舍）\n")
    L.append("按新表（第 14 节“已定、待实施”）的仓位上限持有 SPY，成本同第九组。每格是 年化 / 最大回撤 / 夏普 / 收益 ÷ 最大回撤。\n")
    for ver, title in (("proxy", "代理版（1993–2007 年也有市场状态，看全程用这个）"), ("official", "正式版（2008 年以前没有市场状态）")):
        pr = (pos.get(ver) or {}).get("rows") or []
        if not pr:
            continue
        L.append(f"**{title}**\n")
        L.append(_t(["做法"] + list(POS_PERIODS) + ["平均仓位（1993 起）", "融资天数（1993 起）"],
                    [[x["name"]] + [_p4(x.get(k)) for k in POS_PERIODS]
                     + [_pc((x.get("1993 年起") or {}).get("avg_exposure_pct")),
                        _pc((x.get("1993 年起") or {}).get("margin_days_pct"))] for x in pr]))
        L.append("")
    L.append("怎么用：规则改不改，都等 12 月 20 日第一期过关后、经你同意再动；在那之前每日报告照现行规则。\n")
    return L

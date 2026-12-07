"""第九组（确认后降仓、底部确认后加仓）的报告段落。只用汇总统计。"""
from __future__ import annotations

from .group9 import MODE_NAMES, SIGNAL_NAMES


def _t(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        out.append("| " + " | ".join("—" if v is None else str(v) for v in r) + " |")
    return "\n".join(out)


def _pc(v):
    return "—" if v is None else f"{v}%"


def _yn(v):
    return "是" if v else "否"


def _p3(x):
    x = x or {}
    return f"{_pc(x.get('cagr_pct'))} / {_pc(x.get('max_dd_pct'))} / {x.get('sharpe', '—')} / {x.get('calmar', '—')}"


def render(g: dict) -> list:
    L = ["## 第九组：确认后降仓、底部确认后加仓（第 5 次运行新增，先看这一节）\n"]
    if not g or "error" in g:
        L.append(f"没有算出来：{(g or {}).get('error', '没有结果')}\n")
        return L
    d = g.get("definition", {})
    L.append("> 方案和过关标准在跑之前写进了设计说明书第 12.1 节第九组，跑完没有改。R2、R5 是看了第 4 次运行的结果才挑的，"
             "这段历史已经“见过”它们，就算过关也只算比较可信，最终要靠以后的实盘复盘确认。\n")
    L.append(f"减仓信号：{'；'.join(SIGNAL_NAMES.values())}。报警时总仓位降到 {'、'.join(f'{x}%' for x in d.get('caps', []))}，"
             "平时 100%；解除 = 底部形成 ≥ 60、连续 10 天收在 50 日线之上、或回调结束（L4 信号还包括等级回到 L3 以下）。"
             f"加回：A {MODE_NAMES['A']}；B {MODE_NAMES['B']}。共 {d.get('n')} 个方案。\n")
    L.append(f"过关标准（四条都要满足）：① 选、验两段夏普和收益 ÷ 最大回撤都高于买入持有；② 整段年化比买入持有少不超过 "
             f"{d.get('max_cagr_gap')} 个百分点；③ 验段按年重抽样，方案夏普更高的比例不低于 {d.get('need')}；"
             f"④ 轮流拿掉每一次大跌后仍更好。R2、R5 用 1993–2007 年选、2008 年以后验；L4 用 2008–2016 年选、2017 年以后验"
             f"（等级从 {g.get('level_first') or '—'} 起有数）。\n")
    ad = g.get("adopted") or []
    L.append("### 9.1 结论\n")
    L.append(f"- 达到全部四条的方案：{'、'.join(ad) if ad else '没有'}。")
    rows = g.get("rows") or []
    part = [r for r in rows if not r.get("adopt") and sum(1 for v in (r.get("checks") or {}).values() if v) >= 3]
    if part:
        L.append("- 只差一条的：" + "；".join(
            f"{r['signal']}·{r['cap']}%·{r['mode']}（没过：{'、'.join(_CHK[k] for k, v in r['checks'].items() if not v)}）"
            for r in part) + "。")
    L.append("")
    L += _table(rows)
    L += _crises(rows)
    L += _overlay(rows)
    return L


_CHK = {"two_periods": "两段都更好", "cagr_gap": "年化差距", "bootstrap": "重抽样", "leave_one_out": "逐次留出"}


def _table(rows) -> list:
    L = ["### 9.2 逐个方案（年化 / 最大回撤 / 夏普 / 收益 ÷ 最大回撤）\n"]
    seen = set()
    for r in rows:
        if r["signal"] in seen:
            continue
        seen.add(r["signal"])
        p = r.get("periods") or {}
        L.append(f"对照（买入持有）{SIGNAL_NAMES[r['signal']]}：选段 {p.get('select', ['', ''])[0][:4]}–"
                 f"{(p.get('select', ['', ''])[1] or '')[:4]} {_p3(r.get('select_bh'))}；验段 {p.get('validate', [''])[0][:4]} 起 "
                 f"{_p3(r.get('validate_bh'))}；整段 {_p3(r.get('all_bh'))}。")
    L.append("")
    out = []
    for r in rows:
        a = r.get("all") or {}
        b = r.get("boot_validate") or {}
        lo = r.get("loo") or {}
        ck = r.get("checks") or {}
        out.append([SIGNAL_NAMES[r["signal"]], f"{r['cap']}%", r["mode"], _p3(r.get("select")), _p3(r.get("validate")),
                    _p3(a), _pc(a.get("avg_exposure_pct")), a.get("changes_per_year"), _pc(a.get("cut_days_pct")),
                    _pc(a.get("boost_days_pct")), b.get("share_pos"), f"{lo.get('still_better')}/{lo.get('n')}",
                    "".join("✓" if ck.get(k) else "✗" for k in ("two_periods", "cagr_gap", "bootstrap", "leave_one_out")),
                    "过关" if r.get("adopt") else "没过"])
    L.append(_t(["信号", "降到", "加回", "选段", "验段", "整段", "平均仓位", "每年调仓", "降仓天数", "融资天数",
                 "重抽样夏普更高", "逐次留出", "①②③④", "结论"], out))
    L.append("\n①②③④ 依次是：两段都更好、年化差距不超过 1 个百分点、重抽样、逐次留出。\n")
    return L


def _crises(rows) -> list:
    """每个信号挑降到 40%、两种加回，列出各次大跌期间的回撤和收益（从这次行情开始到结束后 3 个月）。"""
    L = ["### 9.3 各次大跌期间（行情开始到结束后 3 个月）：回撤 / 收益，方案对买入持有\n"]
    pick = [r for r in rows if r["cap"] == 40]
    if not pick:
        return []
    names = []
    for r in pick:
        for x in r.get("crises") or []:
            if x["name"] not in names:
                names.append(x["name"])
    head = ["行情", "买入持有"] + [f"{r['signal']}·40%·{r['mode']}" for r in pick]
    out = []
    for n in names:
        bh = None
        cells = []
        for r in pick:
            x = next((y for y in r.get("crises") or [] if y["name"] == n), None)
            if x and bh is None:
                bh = f"{_pc(x['dd_bh'])} / {_pc(x['ret_bh'])}"
            cells.append(None if not x else f"{_pc(x['dd'])} / {_pc(x['ret'])}")
        out.append([n, bh] + cells)
    L.append(_t(head, out))
    L.append("")
    return L


def _overlay(rows) -> list:
    L = ["### 9.4 和现行档位合用（取较严的一档，只作参考）：整段 年化 / 最大回撤 / 夏普 / 收益 ÷ 最大回撤\n"]
    out = []
    for r in rows:
        o = r.get("overlay") or {}
        out.append([SIGNAL_NAMES[r["signal"]], f"{r['cap']}%", r["mode"], _p3(o.get("all")), _p3(o.get("tier"))])
    L.append(_t(["信号", "降到", "加回", "合用", "现行档位单独"], out))
    L.append("\n合用时现行档位的上限更严就按档位，所以 B 的 110% 只在第 1 档时才会出现。\n")
    return L

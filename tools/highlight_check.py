"""重大事项检查（只读，不联网，不改任何文件）。

用户 2026-12-15 要求：美股报告里出现重大事情时在最前面 highlight。这个脚本只用仓库里已有的数据
（data/history/readings.csv、data/daily/*.json、data/latest.json，以及 tools/r5_check.py 的算法），
找出"和上一个交易日比变了什么"，按两级列出：

  【重大】会改变操作依据的：仓位档位变化、市场状态变化、风险等级升到 L4/L5、R5 新成立或解除、
          底部形成升到 60 以上、标普或纳指单日收盘涨跌 3% 以上。
  【关注】值得知道、但不改变结论的：其余的风险等级变化、硬触发新成立、VIX 收盘从 30 以下升到 30 以上、
          标普或纳指单日收盘涨跌 2%–3%、顶部标签变化、底部形成跌回 60 以下。
  降低风险方向的变化另加【解除】标签。

只看变化：已经持续的状态（例如 R5 一直成立、趋势转换）不算新事项，列在"持续中"。
系统判断的门槛都沿用现有规则（monitor/rules.py、r5_check.py）；只有单日涨跌 2% / 3% 和 VIX 30 是这次新定的。

用法（在仓库根目录）：
  python tools/highlight_check.py --report 盘后    # 美股每日完整趋势报告：asof 这天和前一个交易日比
  python tools/highlight_check.py --report 盘前    # asof 是前一个交易日，它的变化昨晚盘后报告已报，这里只列为"已报"
  python tools/highlight_check.py --report 睡前    # 同盘前
  python tools/highlight_check.py --report 周报    # 本周每个交易日的事项回顾，加上本周末和上周末比
  加 --asof YYYY-MM-DD 可以回看某一天（只读历史记录）。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from monitor.position import tier_of  # noqa: E402
from monitor.rules import POSITION_TIERS  # noqa: E402
import r5_check  # noqa: E402

BIG_MOVE, MID_MOVE, VIX_LINE, BOTTOM_LINE, MIN_COV = 3.0, 2.0, 30.0, 60.0, 85.0
LEVEL_RANK = {"L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5}
READING_COLS = [("短期趋势", "short_trend", "cov_short"), ("中期趋势", "mid_trend", "cov_mid"),
                ("顶部触发信号", "top_trigger", "cov_trigger"), ("底部形成", "bottom", "cov_bottom"),
                ("系统性风险", "systemic", "cov_systemic"), ("顶部脆弱度", "top_fragility", "cov_fragility")]


def _f(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def load_rows() -> list[dict]:
    by = {}
    with open(ROOT / "data/history/readings.csv", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            by[row["date"]] = row          # 同一天多行取最后一行（和 r5_check 一致）
    return [by[d] for d in sorted(by)]


def load_daily(date: str) -> dict | None:
    p = ROOT / "data/daily" / f"{date}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def r5_by_day() -> dict[str, dict]:
    """借用 r5_check 的算法，拿到每一天的 R5 状态（成立与否、当天是否解除及原因）。"""
    captured: list = []
    orig = r5_check.load_days

    def grab(root=r5_check.ROOT):
        days = orig(root)
        captured.extend(days)
        return days

    r5_check.load_days = grab
    try:
        r5_check.compute()
    finally:
        r5_check.load_days = orig
    out, prev_on = {}, False
    for d in captured:
        on = bool(d.get("on"))
        out[d["date"]] = {"on": on, "new": on and not prev_on, "released": d.get("released"),
                          "depth": d.get("depth"), "close": d.get("close")}
        prev_on = on
    return out


def cap_of(tier):
    return next((x["exposure_cap"] for x in POSITION_TIERS if x["tier"] == tier), None)


def item(level, title, what, judge, rule, watch, tag=None):
    return {"level": level, "tag": tag, "title": title, "what": what, "judge": judge, "rule": rule, "watch": watch}


def day_events(prev: dict, cur: dict, r5: dict, dprev: dict | None, dcur: dict | None) -> list[dict]:
    d, p = cur["date"], prev["date"]
    ev = []
    lv0, lv1 = prev.get("level_rule") or None, cur.get("level_rule") or None
    st0, st1 = prev.get("market_state") or None, cur.get("market_state") or None
    t0, t1 = tier_of(lv0, st0)[0], tier_of(lv1, st1)[0]

    # 1 仓位档位
    if t0 and t1 and t0 != t1:
        loosen = t1 < t0
        ev.append(item("重大", f"仓位档位{'放宽' if loosen else '收紧'}：第 {t0} 档 → 第 {t1} 档",
                       f"美东 {d} 收盘后，风险等级 {lv1}、市场状态 {st1}（{p}：{lv0}、{st0}）",
                       f"总敞口上限 {cap_of(t0)}% → {cap_of(t1)}%",
                       "按你确认的仓位档位表（取风险等级和市场状态里较严的一档）；系统不读持仓，加不加、减不减由你决定",
                       "等级和状态任何一个再变，档位跟着变", tag="解除" if loosen else None))
    # 2 市场状态
    if st0 and st1 and st0 != st1:
        why = (cur.get("state_event") or "").strip()
        ev.append(item("重大", f"市场状态变化：{st0} → {st1}",
                       f"美东 {d}" + (f"，原因：{why}" if why else ""),
                       f"市场状态 {st0} → {st1}",
                       "状态决定仓位档位的一半（另一半是风险等级）",
                       "看报告\"市场状态\"一节里各状态进入条件还差多少",
                       tag="解除" if st1 in ("牛市",) else None))
    # 3 风险等级
    if lv0 in LEVEL_RANK and lv1 in LEVEL_RANK and lv0 != lv1:
        up = LEVEL_RANK[lv1] > LEVEL_RANK[lv0]
        big = up and LEVEL_RANK[lv1] >= 4
        ev.append(item("重大" if big else "关注", f"系统性风险规则等级{'升' if up else '降'}到 {lv1}（前一交易日 {lv0}）",
                       f"美东 {d}，系统性风险读数 {_f(cur.get('systemic'))}"
                       + (f"，硬触发：{cur.get('hard_triggers')}" if cur.get("hard_triggers") else ""),
                       f"规则等级 {lv0} → {lv1}",
                       "升级当天生效；降级要连续 10 个交易日低于原等级", "看报告\"风险等级与硬触发\"一节",
                       tag=None if up else "解除"))
    # 4 R5
    rc, rp = r5.get(d) or {}, r5.get(p) or {}
    if rc.get("new"):
        dep = rc.get("depth")
        ev.append(item("重大", "R5 下跌确认提示：新成立",
                       f"美东 {d}，标普距前高 −{dep * 100:.1f}%" if dep else f"美东 {d}",
                       "R5 由未成立变为成立", "只是提示，不改变仓位档位；降不降由你决定（框里下面照抄 R5 原文）",
                       "解除条件见 R5 原文"))
    if rc.get("released") and rp.get("on"):
        ev.append(item("重大", "R5 下跌确认提示：解除", f"美东 {d}，原因：{rc['released']}",
                       "R5 由成立变为未成立", "R5 不改变仓位档位，解除后也不改", "之后标普再跌满 10% 并确认才会重新成立",
                       tag="解除"))
    # 5 底部形成 60
    b0, b1 = _f(prev.get("bottom")), _f(cur.get("bottom"))
    if b0 is not None and b1 is not None:
        if b0 < BOTTOM_LINE <= b1:
            ev.append(item("重大", f"底部形成升到 {b1:.1f}（60 以上）", f"美东 {d}，前一交易日 {b0:.1f}",
                           "底部形成跨过 60", "60 是 R5 的解除条件之一，也是熊市（第 4 档）里价值仓恢复补仓的条件",
                           "看能不能连续守住 60"))
        elif b0 >= BOTTOM_LINE > b1:
            ev.append(item("关注", f"底部形成跌回 {b1:.1f}（60 以下）", f"美东 {d}，前一交易日 {b0:.1f}",
                           "底部形成跌破 60", "底部特征减弱", "看报告\"下跌性质与底部形成\"一节"))
    # 6 指数单日涨跌
    moves = []
    c0, c1 = _f(prev.get("spx_close")), _f(cur.get("spx_close"))
    if c0 and c1:
        moves.append(("标普 500", (c1 / c0 - 1) * 100, c1))
    ndx = ((dcur or {}).get("key_levels") or {}).get("^NDX") or {}
    if ndx.get("date") == d and _f(ndx.get("change_pct")) is not None:
        moves.append(("纳指 100", _f(ndx["change_pct"]), _f(ndx.get("close"))))
    for name, chg, close in moves:
        if abs(chg) >= BIG_MOVE:
            ev.append(item("重大", f"{name} 单日收盘{'大涨' if chg > 0 else '大跌'} {chg:+.2f}%",
                           f"美东 {d} 收盘 {close:.2f}", "单日涨跌达到 3%（冲击级别）",
                           "这是事实提示，不直接改变等级和档位；起因上网查，标来源", "看第二天是延续还是收复"))
        elif abs(chg) >= MID_MOVE:
            ev.append(item("关注", f"{name} 单日收盘{'上涨' if chg > 0 else '下跌'} {chg:+.2f}%",
                           f"美东 {d} 收盘 {close:.2f}", "单日涨跌 2%–3%",
                           "事实提示，不改变等级和档位；起因上网查，标来源", "看第二天是否延续"))
    # 7 VIX 30
    v0, v1 = _f(prev.get("vix")), _f(cur.get("vix"))
    if v0 is not None and v1 is not None and v0 < VIX_LINE <= v1:
        ev.append(item("关注", f"VIX 收盘升到 {v1:.2f}（上一交易日 {v0:.2f}）", f"美东 {d}",
                       "VIX 从 30 以下收到 30 以上", "事实提示；VIX 是系统性风险和底部形成的计分项之一",
                       "看能不能很快回到 30 以下"))
    # 8 硬触发
    h0, h1 = (prev.get("hard_triggers") or "").strip(), (cur.get("hard_triggers") or "").strip()
    if h1 and h1 != h0:
        ev.append(item("关注", "硬触发新成立", f"美东 {d}：{h1}", "硬触发会把风险等级至少抬到对应档",
                       "看报告\"风险等级与硬触发\"一节", "看是否持续"))
    # 9 顶部标签
    lab0 = (((dprev or {}).get("top_risk") or {}).get("label"))
    lab1 = (((dcur or {}).get("top_risk") or {}).get("label"))
    if dprev and dcur and (lab0 or "无") != (lab1 or "无"):
        ev.append(item("关注", f"顶部标签变化：{lab0 or '无'} → {lab1 or '无'}", f"美东 {d}",
                       f"顶部标签 {lab0 or '无'} → {lab1 or '无'}", "顶部风险只作背景，不是择时信号",
                       "看报告\"评分总表\"里顶部脆弱度和触发信号", tag="解除" if not lab1 else None))
    order = {"重大": 0, "关注": 1}
    ev.sort(key=lambda e: order[e["level"]])
    return ev


def system_issues(latest: dict) -> list[str]:
    out = []
    run = latest.get("run") or {}
    if run and run.get("complete") is False:
        why = "；".join(str(x) for x in (run.get("issues") or [])[:3]) or "原因见 brief"
        out.append(f"数据管线这次采集不完整：{why}")
    for k, r in (latest.get("readings") or {}).items():
        cov = _f(r.get("coverage"))
        if cov is not None and cov * (100 if cov <= 1 else 1) < MIN_COV:
            out.append(f"{r.get('name', k)} 覆盖率 {cov * (100 if cov <= 1 else 1):.0f}%，低于 85%（只列数值，不据此下结论）")
    return out


def ongoing(cur: dict, r5: dict) -> list[str]:
    out = []
    rc = r5.get(cur["date"]) or {}
    if rc.get("on"):
        out.append("R5 下跌确认提示：成立（框里照抄 tools/r5_check.py 的原文）")
    st = cur.get("market_state")
    if st and st != "牛市":
        days = cur.get("state_days")
        out.append(f"市场状态：{st}（自 {cur.get('state_since') or '?'} 起，第 {int(float(days)) if _f(days) else '?'} 个交易日）")
    lv = cur.get("level_rule")
    if LEVEL_RANK.get(lv, 0) >= 3:
        out.append(f"系统性风险规则等级：{lv}")
    return out


def fmt(e: dict) -> list[str]:
    head = f"【{e['level']}】" + (f"【{e['tag']}】" if e.get("tag") else "") + e["title"]
    return [head, f"  发生了什么：{e['what']}", f"  系统判断：{e['judge']}",
            f"  按已定规则：{e['rule']}", f"  接下来看：{e['watch']}"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True, choices=["盘前", "睡前", "盘后", "周报"])
    ap.add_argument("--asof", default=None, help="回看某一天（YYYY-MM-DD），默认用 data/latest.json 的 asof")
    a = ap.parse_args()
    latest = json.loads((ROOT / "data/latest.json").read_text(encoding="utf-8"))
    if a.asof and a.asof != latest["asof"]:
        latest = load_daily(a.asof) or {"asof": a.asof}
    asof = latest["asof"]
    rows = [r for r in load_rows() if r["date"] <= asof]
    if len(rows) < 2 or rows[-1]["date"] != asof:
        print(f"【重大事项检查】无法判断：readings.csv 里找不到 asof {asof} 这一天或它的前一个交易日。"
              "报告首页框里写\"重大事项：无法判断（数据管线记录不全）\"。")
        return
    r5 = r5_by_day()
    cur, prev = rows[-1], rows[-2]
    L = []
    if a.report == "周报":
        d = dt.date.fromisoformat(asof)
        monday = (d - dt.timedelta(days=d.weekday())).isoformat()
        week = [i for i, r in enumerate(rows) if r["date"] >= monday]
        L.append(f"【重大事项检查】美股 周报　本周 {rows[week[0]]['date']} 至 {asof}（每个交易日和它的前一个交易日比）")
        allev = []
        for i in week:
            if i == 0:
                continue
            for e in day_events(rows[i - 1], rows[i], r5, load_daily(rows[i - 1]["date"]), load_daily(rows[i]["date"])):
                e["title"] = f"{rows[i]['date']}　" + e["title"]
                allev.append(e)
        allev.sort(key=lambda e: 0 if e["level"] == "重大" else 1)
        L.append("本周出现过的事项：" + ("" if allev else "无"))
        for e in allev:
            L += fmt(e)
        base = [r for r in rows if r["date"] < monday]
        if base:
            b = base[-1]
            tb, tc = tier_of(b.get("level_rule") or None, b.get("market_state") or None)[0], \
                tier_of(cur.get("level_rule") or None, cur.get("market_state") or None)[0]
            L.append(f"本周末和上周末（{b['date']}）比：风险等级 {b.get('level_rule')} → {cur.get('level_rule')}；"
                     f"市场状态 {b.get('market_state')} → {cur.get('market_state')}；仓位档位 第 {tb} 档 → 第 {tc} 档")
        new_big = any(e["level"] == "重大" for e in allev)
    else:
        ev = day_events(prev, cur, r5, load_daily(prev["date"]), load_daily(cur["date"]))
        if a.report == "盘后":
            L.append(f"【重大事项检查】美股 盘后　asof {asof}（和前一个交易日 {prev['date']} 比）")
            L.append("新事项：" + ("" if ev else "无"))
            for e in ev:
                L += fmt(e)
            new_big = any(e["level"] == "重大" for e in ev)
        else:
            L.append(f"【重大事项检查】美股 {a.report}　asof {asof}（前一个交易日收盘的数据）")
            L.append(f"asof 这天的变化，昨晚的盘后报告已经作为新事项报过，这里不再算新事项，只在\"持续中\"下面列一行\"昨晚盘后已报\"：")
            L.append("  " + ("；".join(f"【{e['level']}】{e['title']}" for e in ev) if ev else "无"))
            L.append("本报告的新事项只来自隔夜或盘中的新情况，由报告按指令另查（管线数据里没有）。")
            new_big = False
    L.append("持续中：" + ("" if ongoing(cur, r5) else "无"))
    for s in ongoing(cur, r5):
        L.append("  " + s)
    issues = system_issues(latest)
    L.append("【系统】" + ("；".join(issues) if issues else "无"))
    L.append(f"管线数据里有新的【重大】：{'是' if new_big else '否'}")
    print("\n".join(L))


if __name__ == "__main__":
    main()

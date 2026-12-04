"""计分：锚点线性插值 → 维度平均 → 读数加权 → 覆盖率；系统性风险等级与硬触发。"""
from __future__ import annotations

from .rules import (BOTTOM_CAP_DIMS, DOWNGRADE_DAYS, HARD_TRIGGERS, LEVELS, MIN_COVERAGE, READINGS)

# 这个模块只用标准库：报告用的 tools/report_tool.py 也会导入它，不能依赖 numpy / pandas。


def interp(value: float, anchors: list[tuple[float, float]]) -> float:
    """锚点之间线性插值，超出两端按端点分数封顶。"""
    pts = sorted(anchors, key=lambda p: p[0])
    if value <= pts[0][0]:
        return float(pts[0][1])
    if value >= pts[-1][0]:
        return float(pts[-1][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= value <= x1:
            return float(y0 + (y1 - y0) * (value - x0) / (x1 - x0))
    return float(pts[-1][1])


def score_entry(entry: dict, anchors) -> float | None:
    if entry is None:
        return None
    if "fixed_score" in entry:
        return float(entry["fixed_score"])
    if entry.get("value") is None:
        return None
    return interp(entry["value"], anchors)


def compute_reading(key: str, ind: dict) -> dict:
    spec = READINGS[key]
    dims_out = {}
    total_w = 0.0
    valid_w = 0.0
    weighted = 0.0
    dim_w_valid = 0.0
    missing_external, missing_pipeline = [], []
    for dkey, (dname, dweight, items) in spec["dims"].items():
        scores = []
        for iid, iname, anchors, unit, src in items:
            w = dweight / len(items)
            total_w += w
            s = score_entry(ind.get(iid), anchors)
            if s is None:
                (missing_pipeline if src == "pipeline" else missing_external).append(iid)
                continue
            valid_w += w
            scores.append(s)
        dscore = sum(scores) / len(scores) if scores else None
        dims_out[dkey] = {"name": dname, "weight": round(dweight, 4), "score": None if dscore is None else round(dscore, 1),
                          "valid": len(scores), "total": len(items)}
        if dscore is not None:
            weighted += dscore * dweight
            dim_w_valid += dweight
    score = weighted / dim_w_valid if dim_w_valid else None
    note = []
    if key == "bottom" and score is not None:
        cap_w = sum(dims_out[d]["weight"] for d in BOTTOM_CAP_DIMS if dims_out[d]["score"] is not None)
        if cap_w:
            cap_avg = sum(dims_out[d]["score"] * dims_out[d]["weight"] for d in BOTTOM_CAP_DIMS
                          if dims_out[d]["score"] is not None) / cap_w
            if cap_avg < 40 and score > 60:
                score = 60.0
                note.append("确认层合计低于 40，按规则封顶 60")
    coverage = valid_w / total_w if total_w else 0.0
    return {
        "name": spec["name"],
        "score": None if score is None else round(score, 1),
        "coverage": round(coverage * 100, 1),
        "low_confidence": coverage * 100 < MIN_COVERAGE,
        "dims": dims_out,
        "missing_external": missing_external,
        "missing_pipeline": missing_pipeline,
        "note": "；".join(note),
    }


def level_of(score: float | None) -> str | None:
    if score is None:
        return None
    for upper, name in LEVELS:
        if score < upper:
            return name
    return "L5"


def lvl_num(level: str | None) -> int:
    return 0 if level is None else int(level[1])


def hard_trigger_checks(extra: dict) -> list[dict]:
    """逐条列出硬触发规则：当前数值、阈值、是否成立、最低等级。数值拿不到的 value 为 None、triggered 为 False。"""
    out = []
    hy = extra.get("hy_oas")
    (hi, hi_lvl), (lo, lo_lvl) = HARD_TRIGGERS["hy_oas"]
    out.append({"id": "hy_oas", "rule": f"高收益 OAS 高于 {lo:g}%（至少 {lo_lvl}）、高于 {hi:g}%（至少 {hi_lvl}）",
                "value": hy, "unit": "%", "threshold": lo, "triggered": hy is not None and hy > lo,
                "min_level": None if hy is None or hy <= lo else (hi_lvl if hy > hi else lo_lvl),
                "label": None if hy is None or hy <= lo else f"高收益 OAS 高于 {hi if hy > hi else lo:g}%",
                "data_date": extra.get("hy_oas_date")})
    q, lvl = HARD_TRIGGERS["stlfsi4_quantile"]
    st, p95 = extra.get("stlfsi4"), extra.get("stlfsi4_p95")
    trig = st is not None and p95 is not None and st > p95
    out.append({"id": "stlfsi4", "rule": f"STLFSI4 高于其历史 {q:.0%} 分位（至少 {lvl}）", "value": st, "unit": "点",
                "threshold": p95, "triggered": trig, "min_level": lvl if trig else None,
                "label": f"STLFSI4 高于历史 {q:.0%} 分位" if trig else None, "data_date": extra.get("stlfsi4_date")})
    sp = HARD_TRIGGERS["sofr_iorb"]
    med = extra.get("sofr_iorb_median10")
    lastn = extra.get("sofr_iorb_bp_last3") or []
    persistent = med is not None and med > sp["median_bp"]
    acute = len(lastn) >= sp["acute_days"] and all(x > sp["acute_bp"] for x in lastn[-sp["acute_days"]:])
    trig = persistent or acute
    out.append({"id": "sofr_iorb",
                "rule": (f"SOFR − IORB 近 {sp['median_window']} 个交易日中位数高于 {sp['median_bp']:g} 个基点，"
                         f"或连续 {sp['acute_days']} 天高于 {sp['acute_bp']:g} 个基点（至少 {sp['level']}）"),
                "value": med, "unit": "bp（近 10 日中位数）", "threshold": sp["median_bp"], "last3": lastn,
                "triggered": trig, "min_level": sp["level"] if trig else None,
                "label": None if not trig else ("SOFR − IORB 近 10 日中位数高于 10 个基点" if persistent
                                                else "SOFR − IORB 连续 3 天高于 25 个基点"),
                "data_date": extra.get("sofr_iorb_date")})
    vt = HARD_TRIGGERS["vix_term"]
    streak = extra.get("vix_term_above1_streak")
    trig = streak is not None and streak >= vt["days"]
    out.append({"id": "vix_term", "rule": f"VIX ÷ VIX3M 连续 {vt['days']} 天大于 {vt['ratio']:g}（至少 {vt['level']}）",
                "value": extra.get("vix_term_ratio"), "unit": "比值", "threshold": vt["ratio"], "streak_days": streak,
                "triggered": trig, "min_level": vt["level"] if trig else None,
                "label": f"VIX ÷ VIX3M 连续 {vt['days']} 天大于 1" if trig else None,
                "data_date": extra.get("vix_term_date")})
    th, lvl = HARD_TRIGGERS["sahm"]
    sahm = extra.get("sahm")
    trig = sahm is not None and sahm >= th
    out.append({"id": "sahm", "rule": f"实时 Sahm 规则达到 {th:g}（至少 {lvl}）", "value": sahm, "unit": "点",
                "threshold": th, "triggered": trig, "min_level": lvl if trig else None,
                "label": f"实时 Sahm 规则达到 {th:g}" if trig else None, "data_date": extra.get("sahm_date")})
    return out


def hard_triggers(extra: dict) -> list[dict]:
    """返回当日成立的硬触发及其最低等级。"""
    return [{"rule": c["label"], "value": c.get("last3") if c["id"] == "sofr_iorb" and c["value"] is None else c["value"],
             "min_level": c["min_level"]} for c in hard_trigger_checks(extra) if c["triggered"]]


def run_level_state(rows: list[dict], seed: dict | None = None) -> list[dict]:
    """按日期顺序计算"规则等级"。

    当日等级 = 加权分对应等级与当日成立的硬触发要求等级中较高者。
    升级：当日等级高于规则等级时，当天生效。
    降级：当日等级连续 DOWNGRADE_DAYS 个交易日低于规则等级，期满后降到这段时间里出现过的最高当日等级。
    覆盖率低于 MIN_COVERAGE 的日子不参与：等级和计数都保持不变。

    rows: [{"date", "systemic_score", "systemic_coverage", "triggers": [...]}]，按日期升序。
    seed: 窗口前一个交易日的状态 {"level_rule", "downgrade_days", "downgrade_floor"}；没有时从第一天冷启动。
    """
    rule = (seed or {}).get("level_rule") or None
    below = int((seed or {}).get("downgrade_days") or 0)
    below_max = lvl_num((seed or {}).get("downgrade_floor")) if below else 0
    for r in rows:
        raw = level_of(r["systemic_score"])
        trig = max((lvl_num(t["min_level"]) for t in r["triggers"]), default=0)
        computed = max(lvl_num(raw), trig)
        r["level_raw"] = raw
        r["level_computed"] = f"L{computed}" if computed else None
        if computed == 0 or r["systemic_coverage"] < MIN_COVERAGE:
            r["level_note"] = "覆盖率不足，等级不变" if rule else "数据不足"
        else:
            if rule is None or computed > lvl_num(rule):
                rule = f"L{computed}"
                below, below_max = 0, 0
            elif computed < lvl_num(rule):
                below += 1
                below_max = max(below_max, computed)
                if below >= DOWNGRADE_DAYS:
                    rule = f"L{below_max}"
                    below, below_max = 0, 0
            else:
                below, below_max = 0, 0
            r["level_note"] = ""
        r["level_rule"] = rule
        r["downgrade_days"] = below
        r["downgrade_floor"] = f"L{below_max}" if below and below_max else None
    return rows

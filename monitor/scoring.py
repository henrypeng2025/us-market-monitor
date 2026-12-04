"""计分：锚点线性插值 → 维度平均 → 读数加权 → 覆盖率；系统性风险等级与硬触发。"""
from __future__ import annotations

import numpy as np

from .rules import (BOTTOM_CAP_DIMS, DOWNGRADE_DAYS, LEVELS, READINGS)


def interp(value: float, anchors: list[tuple[float, float]]) -> float:
    pts = sorted(anchors, key=lambda p: p[0])
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return float(np.interp(value, xs, ys))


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
                (missing_external if src == "external" else missing_pipeline).append(iid)
                continue
            valid_w += w
            scores.append(s)
        dscore = float(np.mean(scores)) if scores else None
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
        "low_confidence": coverage < 0.70,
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


def hard_triggers(extra: dict) -> list[dict]:
    """返回当日成立的硬触发及其最低等级。"""
    out = []
    hy = extra.get("hy_oas")
    if hy is not None:
        if hy > 8:
            out.append({"rule": "高收益 OAS 高于 8%", "value": hy, "min_level": "L4"})
        elif hy > 6:
            out.append({"rule": "高收益 OAS 高于 6%", "value": hy, "min_level": "L3"})
    if extra.get("stlfsi4") is not None and extra.get("stlfsi4_p95") is not None and extra["stlfsi4"] > extra["stlfsi4_p95"]:
        out.append({"rule": "STLFSI4 高于历史 95% 分位", "value": extra["stlfsi4"], "min_level": "L4"})
    last3 = extra.get("sofr_iorb_bp_last3") or []
    if len(last3) == 3 and all(x > 10 for x in last3):
        out.append({"rule": "SOFR − IORB 连续 3 天高于 10 个基点", "value": last3, "min_level": "L3"})
    if extra.get("vix_term_above1_streak", 0) >= 5:
        out.append({"rule": "VIX ÷ VIX3M 连续 5 天大于 1", "value": extra["vix_term_above1_streak"], "min_level": "L3"})
    if extra.get("sahm") is not None and extra["sahm"] >= 0.5:
        out.append({"rule": "实时 Sahm 规则达到 0.5", "value": extra["sahm"], "min_level": "L3"})
    return out


def run_level_state(rows: list[dict]) -> list[dict]:
    """按日期顺序计算"规则等级"：升级即时；连续 DOWNGRADE_DAYS 个交易日低于当前档才降级。

    rows: [{"date", "systemic_score", "systemic_coverage", "triggers": [...]}]，按日期升序。
    """
    rule = None
    below = 0
    below_max = 0
    for r in rows:
        raw = level_of(r["systemic_score"])
        trig = max((lvl_num(t["min_level"]) for t in r["triggers"]), default=0)
        computed = max(lvl_num(raw), trig)
        r["level_raw"] = raw
        r["level_computed"] = f"L{computed}" if computed else None
        if computed == 0 or r["systemic_coverage"] < 70:
            r["level_rule"] = rule
            r["downgrade_days"] = below
            r["level_note"] = "覆盖率不足，等级不变" if rule else "数据不足"
            continue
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
        r["level_rule"] = rule
        r["downgrade_days"] = below
        r["level_note"] = ""
    return rows

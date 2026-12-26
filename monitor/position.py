"""仓位档位：按风险等级和市场状态查用户确认的档位表（monitor/rules.py 的 POSITION_TIERS）。

这一层不读持仓，也不做预测：只回答"按你定的纪律，现在落在哪一档"。
"""
from __future__ import annotations

from .rules import MIN_COVERAGE, POSITION, POSITION_TIERS


def tier_of(level: str | None, state: str | None) -> tuple[int | None, int | None]:
    """返回（档位，总敞口上限 %）。按市场状态 × 风险等级查上限表，上限对应到五档之一。

    风险等级缺失时无法定档；市场状态未定或缺失时按 POSITION["default_state"]（震荡）那一行查。
    """
    if level not in POSITION["levels"]:
        return None, None
    table = POSITION["cap_table"]
    row = table.get(state or "") or table[POSITION["default_state"]]
    cap = row[POSITION["levels"].index(level)]
    return next(t["tier"] for t in POSITION_TIERS if t["exposure_cap"] == cap), cap


def build(level: str | None, state: str | None, bottom: dict | None,
          prev_level: str | None = None, prev_state: str | None = None) -> dict:
    tier, cap = tier_of(level, state)
    out = {
        "confirmed": POSITION["confirmed"],
        "note": "用户自己确认的仓位纪律；系统不读持仓，只给出当前落在哪一档，不评价实际仓位，也不是买卖建议",
        "tier": tier, "level": level, "state": state,
        "table": POSITION_TIERS, "cap_table": POSITION["cap_table"],
    }
    if tier is None:
        out["basis"] = "风险等级缺失，无法定档"
        return out
    row = next(r for r in POSITION_TIERS if r["tier"] == tier)
    out.update({"when": row["when"], "exposure_cap_pct": row["exposure_cap"], "margin": row["margin"],
                "value_add": row["value_add"]})
    known = (state or "") in POSITION["cap_table"]
    out["basis"] = (f"市场状态 {state or '缺失'}" + ("" if known else f"（按{POSITION['default_state']}查）")
                    + f" × 风险等级 {level}，查表上限 {cap}% → 第 {tier} 档")
    if tier == 4:
        score = (bottom or {}).get("score")
        cov = (bottom or {}).get("coverage") or 0
        need = POSITION["bottom_resume"]
        if score is None or cov < MIN_COVERAGE:
            out["value_add_now"] = f"暂停（底部形成读数缺失或覆盖率不足，例外条件无法判断）"
        elif score >= need:
            out["value_add_now"] = f"例外条件成立：底部形成 {score} 不低于 {need}（怎么补，档位表没有规定）"
        else:
            out["value_add_now"] = f"暂停（底部形成 {score}，未到 {need}）"
    else:
        out["value_add_now"] = row["value_add"]
    if prev_level is not None or prev_state is not None:
        pt, _ = tier_of(prev_level, prev_state)
        out["prev_tier"] = pt
        out["changed"] = pt is not None and pt != tier
        if out["changed"]:
            prow = next(r for r in POSITION_TIERS if r["tier"] == pt)
            out["change_text"] = (f"第 {pt} 档（上限 {prow['exposure_cap']}%）→ 第 {tier} 档（上限 {row['exposure_cap']}%），"
                                  f"{'收紧' if tier > pt else '放宽'}")
    return out

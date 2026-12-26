"""报告判定：把"评分规则"页里报告判定规则的每一条写成函数，报告直接采用结果，不再手算。

阈值全部来自 rules.JUDGE / rules.BANDS，这里不写数字。
"""
from __future__ import annotations

from .rules import BANDS, JUDGE, MIN_COVERAGE, READINGS

UP, DOWN, FLAT = "上涨", "下跌", "持平"
BULLISH, BEARISH, NEUTRAL = "偏多", "偏空", "中性"


def band(kind: str, score: float | None) -> str | None:
    """解读区间：kind 为 trend / top / bottom。"""
    if score is None:
        return None
    for lower, label in BANDS[kind]:
        if score >= lower:
            return label
    return BANDS[kind][-1][1]


def move_verdict(pct: float | None, sigma: float | None) -> str | None:
    """涨跌判定：≥ +0.3σ 上涨，≤ −0.3σ 下跌，其间持平。"""
    if pct is None or not sigma:
        return None
    k = JUDGE["move_sigma"] * sigma
    return UP if pct >= k else (DOWN if pct <= -k else FLAT)


def fmt_move(pct: float | None, sigma: float | None) -> str | None:
    """写入日志的格式，如"下跌 −0.8%（0.7σ）"。"""
    v = move_verdict(pct, sigma)
    if v is None:
        return None
    sign = "+" if pct > 0 else ("−" if pct < 0 else "")
    return f"{v} {sign}{abs(pct):.2f}%（{abs(pct) / sigma:.1f}σ）"


def signal_short_trend(score: float | None) -> str | None:
    if score is None:
        return None
    return BULLISH if score >= JUDGE["tendency_bull"] else (BEARISH if score <= JUDGE["tendency_bear"] else NEUTRAL)


def signal_close_location(loc: float | None) -> str | None:
    """收盘位置 =（收盘 − 最低）÷（最高 − 最低）：上三分之一偏多，下三分之一偏空。"""
    if loc is None:
        return None
    return BULLISH if loc >= JUDGE["close_loc_bull"] else (BEARISH if loc <= JUDGE["close_loc_bear"] else NEUTRAL)


def close_strength(loc: float | None) -> str | None:
    if loc is None:
        return None
    return "强" if loc >= JUDGE["close_loc_bull"] else ("弱" if loc <= JUDGE["close_loc_bear"] else "中")


def tendency(signals: list[str | None], coverage: float | None = None) -> dict:
    """盘前倾向与置信度：两个以上信号同向即为该倾向，否则中性；
    三个同向为高、两个同向为中、其余为低；覆盖率低于 MIN_COVERAGE 一律为低；校准前最高为中。"""
    got = [s for s in signals if s in (BULLISH, BEARISH, NEUTRAL)]
    counts = {k: got.count(k) for k in (BULLISH, BEARISH, NEUTRAL)}
    if counts[BULLISH] >= 2:
        tend = BULLISH
    elif counts[BEARISH] >= 2:
        tend = BEARISH
    else:
        tend = NEUTRAL
    same = max(counts.values()) if got else 0
    conf = "高" if (same == 3 and len(got) == 3) else ("中" if same == 2 else "低")
    notes = []
    if len(got) < 3:
        notes.append(f"只有 {len(got)} 个信号可用")
    if coverage is not None and coverage < MIN_COVERAGE:
        conf = "低"
        notes.append(f"短期趋势覆盖率 {coverage:.0f}% 低于 {MIN_COVERAGE}%")
    order = ["低", "中", "高"]
    if order.index(conf) > order.index(JUDGE["max_confidence"]):
        conf = JUDGE["max_confidence"]
        notes.append("评分锚点尚未回测校准，置信度最高为" + JUDGE["max_confidence"])
    return {"tendency": tend, "confidence": conf, "counts": counts, "notes": notes}


def intraday_check(tend: str, pct: float, sigma: float, base_case_holds: bool | None) -> dict:
    """盘中验证：倾向与走势一致且基准情景触发条件成立为符合；方向相反为不符；其余为部分符合；
    中性倾向配持平走势为符合。"""
    v = move_verdict(pct, sigma)
    same = (tend == BULLISH and v == UP) or (tend == BEARISH and v == DOWN)
    opposite = (tend == BULLISH and v == DOWN) or (tend == BEARISH and v == UP)
    if tend == NEUTRAL and v == FLAT:
        res = "符合"
    elif same and base_case_holds:
        res = "符合"
    elif opposite:
        res = "不符"
    else:
        res = "部分符合"
    return {"result": res, "move": v, "text": fmt_move(pct, sigma)}


def review_day(tend: str, o2c_pct: float | None, sigma: float | None, next2_pct: float | None) -> dict:
    """周报错误复盘（单日）。

    正确：倾向与收盘结果一致（偏多配上涨、偏空配下跌、中性配持平）。
    过早：偏多或偏空而当天方向相反，但之后 2 个交易日按倾向方向累计变动超过 0.5σ。
    误报：偏多或偏空而当天方向相反，且不属于过早。
    漏报：中性而开盘到收盘涨跌超过 1σ。
    未兑现：其余情况（偏多或偏空而收盘持平；中性而涨跌在 0.3σ 到 1σ 之间）。
    """
    v = move_verdict(o2c_pct, sigma)
    if v is None or tend not in (BULLISH, BEARISH, NEUTRAL):
        return {"result": "无法判定", "move": v, "note": "缺开盘到收盘涨跌、σ 或倾向"}
    note = ""
    if (tend == BULLISH and v == UP) or (tend == BEARISH and v == DOWN) or (tend == NEUTRAL and v == FLAT):
        res = "正确"
    elif tend == NEUTRAL:
        res = "漏报" if abs(o2c_pct) > JUDGE["miss_sigma"] * sigma else "未兑现"
    elif v == FLAT:
        res = "未兑现"
    else:   # 方向相反
        if next2_pct is None:
            res, note = "误报", "之后 2 个交易日的数据还不全，是否属于过早待定"
        else:
            signed = next2_pct if tend == BULLISH else -next2_pct
            res = "过早" if signed > JUDGE["early_sigma"] * sigma else "误报"
    return {"result": res, "move": v, "text": fmt_move(o2c_pct, sigma), "note": note}


TOP_LABEL_TRIGGER = "触发信号偏高"      # v0.4 及以前叫"顶部预警"；它只说明触发信号偏高，不能预告顶部，v0.5 改名
OLD_LABELS = {"顶部预警": TOP_LABEL_TRIGGER}


def top_label(fragility: float | None, trigger: float | None) -> str:
    if trigger is not None and trigger >= JUDGE["top_warning_trigger"]:
        return TOP_LABEL_TRIGGER
    if fragility is not None and fragility >= JUDGE["top_fragile"]:
        return "高脆弱、未触发"
    return ""


def narrow_rally(readings: dict) -> list[str]:
    """窄幅上涨：短期或中期的价格子分在 70 以上、而对应宽度子分在 40 以下。"""
    out = []
    for key in ("short_trend", "mid_trend"):
        dims = readings[key]["dims"]
        p, b = dims["price"]["score"], dims["breadth"]["score"]
        if p is not None and b is not None and p >= JUDGE["narrow_price_min"] and b < JUDGE["narrow_breadth_max"]:
            out.append(f"{READINGS[key]['name']}：价格子分 {p}、宽度子分 {b}")
    return out


def single_dimension(readings: dict) -> list[dict]:
    """单维度信号：顶部触发信号或系统性风险里只有一个维度子分达到 70，而读数本身低于 50。
    报告写"单维度信号，未确认"。（底部形成不适用：上升趋势里"趋势修复"一项本来就是满分。）"""
    out = []
    for key in ("top_trigger", "systemic"):
        r = readings[key]
        if r["score"] is None or r["score"] >= 50:
            continue
        hot = [d for d in r["dims"].values() if d["score"] is not None and d["score"] >= JUDGE["single_dim_extreme"]]
        if len(hot) == 1:
            out.append({"reading": r["name"], "dimension": hot[0]["name"], "dimension_score": hot[0]["score"],
                        "reading_score": r["score"]})
    return out


def build(readings: dict, top: float | None, extra: dict) -> dict:
    """最新一日的全部判定结果，写入 latest.json 的 judgement。"""
    spx = (extra.get("key_levels") or {}).get("^GSPC") or {}
    o2c, c2c = spx.get("open_to_close_pct"), spx.get("change_pct")
    sig_sess, sig_next = extra.get("sigma_session_pct"), extra.get("sigma_pct")
    st, mt = readings["short_trend"], readings["mid_trend"]
    frag, trig = readings["top_fragility"]["score"], readings["top_trigger"]["score"]
    s1, s2 = signal_short_trend(st["score"]), signal_close_location(spx.get("close_location"))
    dd = extra.get("spx_drawdown_pct")
    out = {
        "session": {
            "date": spx.get("date"),
            "open_to_close_pct": o2c, "close_to_close_pct": c2c,
            "sigma_pct": sig_sess, "sigma_vix_date": extra.get("sigma_session_vix_date"),
            "sigma_multiple": None if (o2c is None or not sig_sess) else round(abs(o2c) / sig_sess, 2),
            "result": move_verdict(o2c, sig_sess),
            "log_text": fmt_move(o2c, sig_sess),
            "close_location": spx.get("close_location"), "close_strength": close_strength(spx.get("close_location")),
            "volume_vs_prev": spx.get("volume_vs_prev"), "distribution_day": spx.get("distribution_day"),
            "note": "当日对账用开盘到收盘的涨跌；σ 用前一交易日 VIX 收盘",
        },
        "next_session": {
            "sigma_pct": sig_next, "sigma_vix_date": extra.get("vix_date"),
            "signal_1_short_trend": {"value": st["score"], "coverage": st["coverage"], "verdict": s1},
            "signal_2_close_location": {"value": spx.get("close_location"), "verdict": s2},
            "signal_3_events": "由盘前报告按当天事件与美东 8:30 已公布数据判定，然后运行 "
                               "python tools/report_tool.py premarket --signal3 偏多|偏空|中性",
        },
        "bands": {
            "short_trend": band("trend", st["score"]), "mid_trend": band("trend", mt["score"]),
            "top_risk": band("top", top), "bottom": band("bottom", readings["bottom"]["score"]),
        },
        "trend_conflict": (None if st["score"] is None or mt["score"] is None else
                           ("中期偏强、短期偏弱：通常对应上升趋势中的回调" if mt["score"] >= 55 and st["score"] <= 45 else
                            ("中期偏弱、短期偏强：通常对应下降趋势中的反弹" if mt["score"] <= 45 and st["score"] >= 55 else ""))),
        "top_label": top_label(frag, trig),
        "narrow_rally": narrow_rally(readings),
        "single_dimension": single_dimension(readings),
        "bottom_expand": None if dd is None else bool(dd >= JUDGE["bottom_expand_drawdown"]),
        "spx_drawdown_pct": dd,
        "low_confidence": [r["name"] for r in readings.values() if r["low_confidence"]],
    }
    return out

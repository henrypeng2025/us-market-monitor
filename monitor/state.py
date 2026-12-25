"""市场状态（说明书第 9 节）：按交易日逐日推算，状态有记忆。

状态：牛市、熊市、震荡、趋势转换；系统刚启动、历史不够判断时为"未定"。
- 牛市、熊市、震荡：全部进入条件满足才进入，之后一直保持，直到出现该状态的转换信号。
- 趋势转换：出现转换信号的当天进入，是观察状态；之后哪个状态的进入条件先全部满足就进入哪个；
  满 STATE_RULES["transition_max_days"] 个交易日仍不满足任何进入条件，记为震荡。
- 每个交易日最多变一次状态。中期趋势覆盖率不足或缺关键数据的日子不参与，状态保持不变。

三个进入条件各自同时要求中期趋势（价格、宽度、信用三个维度的合成）、标普与 200 日线的关系、
200 日线上方占比（熊市另加系统性风险或信用利差），这就是说明书第 4 节"交叉验证"的执行方式。

v0.5（2026-12-22 用户同意）对熊市的改动，写法和回测第 7 次运行（XC+E2 加修断）逐日一致：
- 入口另有一条（E2）：标普距 52 周最高收盘跌 20% 以上，且收在 200 日线之下。牛市、震荡里 E2 成立当天先转为
  趋势转换，下一个交易日仍满足才判熊市（每天最多变一次）；
- 出口另有一条（XC）：中期趋势连续 20 个交易日不低于 50，且标普收在 200 日线之上；
- 修断：熊市至少保持 20 个交易日，这期间不看出熊信号；熊市结束后、标普创 52 周收盘新高之前，只有收盘跌破
  那段熊市的最低收盘（含结束那天），才重新判熊市。
修断要记住两个数，随状态一起存进历史表：bear_low 这段熊市到目前的最低收盘；bear_lock 上一段熊市的最低收盘
（锁着的时候才有值，解锁后为空）。
"""
from __future__ import annotations

from .rules import MIN_COVERAGE, STATE_RULES as R

BULL, BEAR, RANGE, TRANSITION, UNKNOWN = "牛市", "熊市", "震荡", "趋势转换", "未定"
BEAR_ALT = "熊市（另一条入口）"        # 只是进入条件表里的一行，不是状态


def _lvl(level: str | None) -> int:
    return 0 if not level else int(level[1])


def entry_checks(d: dict, mids: list[float], lock: float | None = None) -> dict:
    """三个状态的进入条件逐条核对。mids 为截至当日（含）的有效中期趋势读数；lock 为修断锁（见模块说明）。

    熊市有两组条件（BEAR 和 BEAR_ALT），任一组全部满足即可；锁着的时候两组都多一条不成立的条件。
    """
    b, e, g, alt = R["bull"], R["bear"], R["range"], R["bear_alt"]
    last_b = mids[-b["days"]:] if len(mids) >= b["days"] else None
    last_e = mids[-e["days"]:] if len(mids) >= e["days"] else None
    last_g = mids[-g["days"]:] if len(mids) >= g["days"] else None
    above_ma = d["close"] > d["sma200"]
    hy, dd = d.get("hy3m_chg"), d.get("spx_dd")
    locked = [] if lock is None else [
        {"cond": "修断：标普已创 52 周收盘新高，或收盘跌破上一段熊市的最低收盘", "ok": False,
         "value": f"上一段熊市最低收盘 {lock:.2f}"}]
    return {
        BULL: [
            {"cond": f"中期趋势连续 {b['days']} 个交易日不低于 {b['mid_min']}",
             "ok": last_b is not None and min(last_b) >= b["mid_min"],
             "value": None if last_b is None else f"近 {b['days']} 日最低 {min(last_b):.1f}"},
            {"cond": "标普收于 200 日线之上", "ok": above_ma, "value": f"{d['close']:.2f} 对 {d['sma200']:.2f}"},
            {"cond": "200 日线上升（近 20 个交易日变化大于 0）", "ok": d["slope"] > 0, "value": f"{d['slope']:+.2f}%"},
            {"cond": f"200 日线上方占比高于 {b['above200_min']}%", "ok": d["above200"] > b["above200_min"],
             "value": f"{d['above200']:.1f}%"},
        ],
        BEAR: [
            {"cond": f"中期趋势连续 {e['days']} 个交易日不高于 {e['mid_max']}",
             "ok": last_e is not None and max(last_e) <= e["mid_max"],
             "value": None if last_e is None else f"近 {e['days']} 日最高 {max(last_e):.1f}"},
            {"cond": "标普收于 200 日线之下", "ok": not above_ma, "value": f"{d['close']:.2f} 对 {d['sma200']:.2f}"},
            {"cond": "200 日线下降（近 20 个交易日变化小于 0）", "ok": d["slope"] < 0, "value": f"{d['slope']:+.2f}%"},
            {"cond": f"200 日线上方占比低于 {e['above200_max']}%", "ok": d["above200"] < e["above200_max"],
             "value": f"{d['above200']:.1f}%"},
            {"cond": "系统性风险规则等级至少 L3，或高收益 OAS 近 3 个月扩大",
             "ok": _lvl(d.get("level_rule")) >= 3 or (hy is not None and hy > 0),
             "value": f"{d.get('level_rule') or '无'}；OAS 3 个月变化 " + ("未获取" if hy is None else f"{hy:+.0f}bp")},
        ] + locked,
        BEAR_ALT: [
            {"cond": f"标普距 52 周最高收盘跌 {alt['drawdown_min']}% 以上",
             "ok": dd is not None and dd >= alt["drawdown_min"], "value": "未获取" if dd is None else f"跌 {dd:.2f}%"},
            {"cond": "标普收于 200 日线之下", "ok": d["close"] < d["sma200"],
             "value": f"{d['close']:.2f} 对 {d['sma200']:.2f}"},
        ] + locked,
        RANGE: [
            {"cond": f"中期趋势连续 {g['days']} 个交易日在 {g['low']}–{g['high']} 之间",
             "ok": last_g is not None and min(last_g) >= g["low"] and max(last_g) <= g["high"],
             "value": None if last_g is None else f"近 {g['days']} 日区间 {min(last_g):.1f}–{max(last_g):.1f}"},
            {"cond": f"200 日线接近走平（近 20 个交易日变化绝对值小于 {g['flat_slope_pct']}%）",
             "ok": abs(d["slope"]) < g["flat_slope_pct"], "value": f"{d['slope']:+.2f}%"},
        ],
    }


def exit_signal(state: str, d: dict, mids: list[float], days_in_state: int, bear_alt_ok: bool = False) -> str | None:
    """当前状态的转换信号；成立时返回说明文字，否则 None。

    bear_alt_ok：今天熊市的另一条入口（E2）是否全部满足。牛市、震荡里它成立也算转换信号。
    """
    if state == BULL:
        x = R["bull_exit"]
        if mids[-1] < x["mid_below"]:
            return f"中期趋势跌破 {x['mid_below']}（{mids[-1]:.1f}）"
        top, cov = d.get("top"), d.get("top_cov") or 0
        if top is not None and cov >= MIN_COVERAGE and top >= x["top_min"] and len(mids) > x["lookback"]:
            drop = mids[-1 - x["lookback"]] - mids[-1]
            if drop > x["mid_drop"]:
                return f"顶部风险 {top:.1f} 不低于 {x['top_min']}，且中期趋势 4 周下降 {drop:.1f} 分"
    elif state == BEAR:
        if days_in_state <= R["bear_min_days"]:
            return None                                     # 修断：熊市至少保持这么多个交易日
        x = R["bear_exit"]
        bot, cov = d.get("bottom"), d.get("bottom_cov") or 0
        if bot is not None and cov >= MIN_COVERAGE and bot >= x["bottom_min"]:
            return f"底部形成 {bot:.1f} 不低于 {x['bottom_min']}"
        if len(mids) >= x["mid_days"] and min(mids[-x["mid_days"]:]) >= x["mid_min"] and d["close"] > d["sma200"]:
            return f"中期趋势连续 {x['mid_days']} 个交易日不低于 {x['mid_min']}，且标普收在 200 日线之上"
    elif state == RANGE:
        x = R["range_exit"]
        if days_in_state >= x["days"] and len(mids) >= x["days"]:
            last = mids[-x["days"]:]
            if min(last) > x["above"]:
                return f"中期趋势连续 {x['days']} 个交易日高于 {x['above']}"
            if max(last) < x["below"]:
                return f"中期趋势连续 {x['days']} 个交易日低于 {x['below']}"
    if state in (BULL, RANGE) and bear_alt_ok:
        return f"标普距 52 周最高收盘跌 {d['spx_dd']:.2f}%（满 {R['bear_alt']['drawdown_min']}%），且收在 200 日线之下"
    return None


def _usable(d: dict) -> bool:
    return (d.get("mid") is not None and (d.get("mid_cov") or 0) >= MIN_COVERAGE
            and all(d.get(k) is not None for k in ("close", "sma200", "slope", "above200")))


def run_market_state(days: list[dict], seed: dict | None = None) -> list[dict]:
    """逐日推算市场状态，结果写回每个 day：market_state、state_since、state_days、state_prev、state_event、
    bear_low、bear_lock。

    days：按日期升序，每项含 date、mid、mid_cov、top、top_cov、bottom、bottom_cov、level_rule、
          close、sma200、slope（200 日线近 20 个交易日变化 %）、above200、hy3m_chg、
          spx_dd（标普距 52 周最高收盘的跌幅 %，正数）。
    seed：窗口前一个交易日的状态 {"state", "since", "days", "prev", "mids": [此前的有效中期趋势读数],
          "bear_low", "bear_lock"}。
    """
    seed = seed or {}
    state = seed.get("state") or UNKNOWN
    since = seed.get("since")
    n = int(seed.get("days") or 0)
    prev = seed.get("prev")
    mids = [float(m) for m in (seed.get("mids") or [])]
    low, lock = seed.get("bear_low"), seed.get("bear_lock")
    low, lock = (None if low is None else float(low)), (None if lock is None else float(lock))
    for d in days:
        event = None
        if not _usable(d):
            d.update(market_state=state, state_since=since, state_days=n, state_prev=prev,
                     state_event="", state_checks=None, state_valid=False, bear_low=low, bear_lock=lock)
            continue
        mids.append(float(d["mid"]))
        date = str(d["date"])[:10]
        dd = d.get("spx_dd")
        if lock is not None and (d["close"] < lock or (dd is not None and dd <= 1e-9)):
            lock = None                                     # 跌破上一段熊市的最低收盘，或创 52 周收盘新高：解锁
        checks = entry_checks(d, mids, lock)
        met = {BULL: all(c["ok"] for c in checks[BULL]), RANGE: all(c["ok"] for c in checks[RANGE]),
               BEAR: all(c["ok"] for c in checks[BEAR]) or all(c["ok"] for c in checks[BEAR_ALT])}
        if state == BEAR:
            low = d["close"] if low is None else min(low, d["close"])
        changed = False
        if state in (BULL, BEAR, RANGE):
            sig = exit_signal(state, d, mids, n + 1, all(c["ok"] for c in checks[BEAR_ALT]))
            if sig:
                if state == BEAR:
                    lock, low = low, None
                prev, state, since, n = state, TRANSITION, date, 1
                event = f"{prev}的转换信号：{sig}"
                changed = True
        if not changed:
            if state in (TRANSITION, UNKNOWN):
                new = next((s for s in (BULL, BEAR, RANGE) if met[s]), None)
                if new:
                    prev, state, since, n = state, new, date, 1
                    event = f"满足{new}的全部进入条件"
                    if new == BEAR:
                        low = d["close"]
                        if not all(c["ok"] for c in checks[BEAR]):
                            event = f"满足熊市的另一条入口：标普距 52 周最高收盘跌 {dd:.2f}%，且收在 200 日线之下"
                else:
                    n += 1
                    if state == TRANSITION and n > R["transition_max_days"]:
                        prev, state, since, n = state, RANGE, date, 1
                        event = f"趋势转换观察满 {R['transition_max_days']} 个交易日仍不满足任何进入条件，记为震荡"
            else:
                n += 1
        d.update(market_state=state, state_since=since, state_days=n, state_prev=prev,
                 state_event=event or "", state_checks=checks, state_valid=True, bear_low=low, bear_lock=lock)
    return days


def describe(day: dict, last_event: dict | None) -> dict:
    """把最新一日的状态整理成报告直接可用的结构。"""
    state = day.get("market_state") or UNKNOWN
    out = {
        "state": state,
        "since": day.get("state_since"),
        "trading_days_in_state": day.get("state_days"),
        "previous_state": day.get("state_prev"),
        "last_change": last_event,
        "entry_checks": day.get("state_checks"),
        "valid_today": bool(day.get("state_valid")),
        "bear_low": day.get("bear_low"),
        "bear_lock": day.get("bear_lock"),
    }
    if state == TRANSITION:
        out["observation_days_left"] = max(0, R["transition_max_days"] - (day.get("state_days") or 0))
        out["explain"] = ("观察状态：牛市、熊市、震荡哪个的进入条件先全部满足就进入哪个；"
                          f"满 {R['transition_max_days']} 个交易日仍都不满足则记为震荡。")
    elif state == UNKNOWN:
        out["explain"] = "历史不足以判断，等某个状态的进入条件全部满足。"
    elif state == BULL:
        x = R["bull_exit"]
        out["explain"] = (f"保持到出现转换信号：中期趋势跌破 {x['mid_below']}；或顶部风险不低于 {x['top_min']} "
                          f"且中期趋势 4 周下降超过 {x['mid_drop']} 分；或标普距 52 周最高收盘跌 "
                          f"{R['bear_alt']['drawdown_min']}% 以上且收在 200 日线之下。")
    elif state == BEAR:
        x, left = R["bear_exit"], R["bear_min_days"] - (day.get("state_days") or 0)
        out["explain"] = (f"保持到出现转换信号：底部形成不低于 {x['bottom_min']}；或中期趋势连续 {x['mid_days']} 个交易日不低于 "
                          f"{x['mid_min']} 且标普收在 200 日线之上。"
                          + (f"熊市至少保持 {R['bear_min_days']} 个交易日，还有 {left} 个交易日不看转换信号。" if left > 0 else ""))
    elif state == RANGE:
        x = R["range_exit"]
        out["explain"] = (f"保持到出现转换信号：中期趋势连续 {x['days']} 个交易日高于 {x['above']} 或低于 {x['below']}；"
                          f"或标普距 52 周最高收盘跌 {R['bear_alt']['drawdown_min']}% 以上且收在 200 日线之下。")
    if out["bear_lock"] is not None:
        out["explain"] += (f"修断：上一段熊市结束后标普还没创 52 周收盘新高，收盘跌破 {out['bear_lock']:.2f}"
                           "（那段熊市的最低收盘）之前不会再判熊市。")
    if not out["valid_today"]:
        out["explain"] = "今天中期趋势覆盖率不足或缺关键数据，状态保持不变。" + out.get("explain", "")
    return out

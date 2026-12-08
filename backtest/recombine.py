"""在 capture.py 存下的逐日指标分数上，按给定的"方案"重新组合出六个读数、风险等级、市场状态和仓位档位。

方案（Scheme）只描述和现行规则 v0.4 不同的地方；全部取默认值时，结果与 engine.run_engine() 逐日一致
（tests/test_run3.py 核对）。重新组合不重算指标，一个方案只要一两秒。

规则逻辑仍然调用 monitor/ 里的函数（run_level_state、run_market_state、tier_of）。要换门槛或出口时，
只在这次组合期间临时替换 monitor.state / monitor.scoring 里的参数，结束后立刻还原；管线代码不改。
"""
from __future__ import annotations

import contextlib
import copy
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import monitor.scoring as mscoring
import monitor.state as mstate
from monitor import position
from monitor.rules import (BOTTOM_CAP_DIMS, LEVELS, MIN_COVERAGE, POSITION, POSITION_TIERS, READINGS, STATE_RULES,
                           TOP_WEIGHTS)

from .capture import COND_BOTTOM, Capture

EXPOSURE = {t["tier"]: t["exposure_cap"] for t in POSITION_TIERS}
READING_KEYS = list(READINGS)


@dataclass
class Scheme:
    name: str = "现行 v0.4"
    drop_dims: tuple = ()                    # ((读数, 维度), ...) 去掉的维度
    equal_weights: bool = False              # 各读数里的维度改成等权
    bottom_cap: bool = True                  # 底部形成的封顶规则
    no_breadth_div_fixed: bool = False       # 宽度背离远离高点时不再固定记 25
    no_bottom_conditional: bool = False      # 底部条件型指标不再只在回撤时计分
    top_weights: tuple | None = None         # (脆弱度, 触发信号)
    level_scale: float = 1.0                 # 风险等级分界 20/40/60/80 同比例挪动
    downgrade_days: int | None = None
    state: dict = field(default_factory=dict)        # STATE_RULES 的覆盖，如 {"bull": {"above200_min": 50}}
    bear_exit: str = "A"                     # A 现行；B 200 日线备用出口；C 中期趋势备用出口；D 熊市最长 120 天；
                                             # C2 中期趋势不低于 50 连续 20 天且标普在 200 日线之上（第十组 XC）
    bear_entry: str = "E0"                   # 第十组：E0 现行；E1 连续 20 天收在下降的 200 日线之下；E2 回撤 ≥ 20% 且在 200 日线之下
    cap_table: dict | None = None            # 第十组：{市场状态: [L1..L5 的仓位上限 %]}；None 用现行档位表
    bear_fix: bool = False                   # 第十一组"修断"：熊市至少 20 个交易日；结束后标普创 52 周收盘新高之前，
                                             # 只有收盘跌破这段熊市的最低收盘才重新判熊市
    mid_window: dict | None = None           # 第十二组：三处"中期趋势连续 20 个交易日"的写法，键 bull / bear / xc，
                                             # 值 ("run", n) 连续 n 天，或 ("kofn", n, k, slack) 近 n 天里至少 k 天满足、
                                             # 其余离门槛不超过 slack 分；缺的键或 None 照现行（连续 20 天）
    keep_checks: bool = False                # 第十二组卡点诊断：输出逐日的牛市、熊市进入条件（只在本机内存里用，不写出）
    tier_mode: str = "A"                     # A 现行；B 等级只在 L4、L5 时参与定档；C 等级不参与定档
    bottom_resume: float | None = None       # 第 4 档恢复补仓的底部形成门槛（只影响报告用的统计）
    triggers: tuple | None = None            # 只启用这些硬触发；None 为全部
    add_items: dict = field(default_factory=dict)    # {(读数, 维度): {指标编号: 分数序列}} 候选指标
    price_only: tuple = ()                   # 只保留价格维度的读数，如 ("short_trend",)


# ------------------------------------------------------------------ 读数
def reading_frame(S: pd.DataFrame, key: str, sch: Scheme, alt: pd.DataFrame | None = None,
                  inactive: pd.Series | None = None) -> pd.DataFrame:
    spec = READINGS[key]
    dims = [(dk, w, [it[0] for it in items]) for dk, (_n, w, items) in spec["dims"].items()
            if (key, dk) not in sch.drop_dims and not (key in sch.price_only and dk != "price")]
    for (k, dk), extra in sch.add_items.items():
        if k == key:
            dims = [(d, w, cols + list(extra)) if d == dk else (d, w, cols) for d, w, cols in dims]
    if sch.equal_weights or key in sch.price_only:
        dims = [(d, 1.0 / len(dims), cols) for d, _w, cols in dims]
    # 算术和 monitor.scoring.compute_reading 完全一样：维度内用 Python 3.12 起 sum() 的补偿求和
    # （Neumaier），维度间逐项相加，最后用 Python 的 round。否则 x.x5 这种边界上会差 0.1 分
    # （第 3 次运行自检的 24 个不一致就是这个）。
    idx = S.index
    num = pd.Series(0.0, index=idx)
    den = pd.Series(0.0, index=idx)
    valid_w = pd.Series(0.0, index=idx)
    total_w = 0.0
    out = pd.DataFrame(index=idx)
    for dk, w, cols in dims:
        f = np.zeros(len(idx))
        comp = np.zeros(len(idx))
        cnt = np.zeros(len(idx))
        iw = w / len(cols)
        for c in cols:
            col = _col(S, alt, inactive, c, sch) if c in S.columns else _extra(sch, key, dk, c, idx)
            ok_c = col.notna()
            x = col.where(ok_c, 0.0).to_numpy(dtype=float)
            t = f + x
            comp = comp + np.where(np.abs(f) >= np.abs(x), (f - t) + x, (x - t) + f)
            f = t
            cnt = cnt + ok_c.to_numpy()
            total_w += iw
            valid_w = valid_w + iw * ok_c
        with np.errstate(invalid="ignore", divide="ignore"):
            ds = pd.Series(np.where(cnt > 0, (f + comp) / np.where(cnt > 0, cnt, 1), np.nan), index=idx)
        ok = ds.notna()
        num = num + (ds * w).where(ok, 0.0)
        den = den + w * ok
        out[f"dim_{dk}"] = ds
        out[f"dimw_{dk}"] = w
    score = (num / den.replace(0, np.nan))
    if key == "bottom" and sch.bottom_cap:
        cap_num = pd.Series(0.0, index=idx)
        cap_den = pd.Series(0.0, index=idx)
        for dk, w, _cols in dims:
            if dk in BOTTOM_CAP_DIMS:
                ds = _pyround(out[f"dim_{dk}"])
                ok = ds.notna()
                cap_num = cap_num + (ds * round(w, 4)).where(ok, 0.0)
                cap_den = cap_den + round(w, 4) * ok
        cap_avg = cap_num / cap_den.replace(0, np.nan)
        hit = (cap_avg < 40) & (score > 60)
        score = score.where(~hit, 60.0)
    out["score"] = _pyround(score)
    out["coverage"] = _pyround(valid_w / total_w * 100) if total_w else 0.0
    return out


def _pyround(x: pd.Series, nd: int = 1) -> pd.Series:
    """和管线一样用 Python 的 round（numpy 的 round 在 x.x5 上结果可能不同）。"""
    return x.map(lambda v: v if pd.isna(v) else round(float(v), nd))


def _col(S, alt, inactive, c, sch):
    s = S[c]
    if alt is not None:
        if sch.no_breadth_div_fixed and c == "d_breadth_div":
            s = alt[c].combine_first(s)
        if sch.no_bottom_conditional and c in COND_BOTTOM and inactive is not None:
            s = s.where(~inactive, alt[c])          # 不在回撤期的日子改用照常计算的数值（算不出就不计分）
    return s


def _extra(sch, key, dk, c, idx):
    return sch.add_items[(key, dk)][c].reindex(idx)


def all_readings(cap: Capture, sch: Scheme) -> dict[str, pd.DataFrame]:
    inactive = cap.X["cond_active"] == 0
    return {k: reading_frame(cap.S, k, sch, cap.alt, inactive) for k in READING_KEYS}


# ------------------------------------------------------------------ 临时替换规则参数
@contextlib.contextmanager
def patched(sch: Scheme):
    saved = (mscoring.LEVELS, mscoring.DOWNGRADE_DAYS, mstate.R, mstate.exit_signal, mstate.entry_checks)
    try:
        if sch.level_scale != 1.0:
            mscoring.LEVELS = [(u * sch.level_scale if u < 101 else u, n) for u, n in LEVELS]
        if sch.downgrade_days is not None:
            mscoring.DOWNGRADE_DAYS = sch.downgrade_days
        if sch.state:
            r = copy.deepcopy(STATE_RULES)
            for k, v in sch.state.items():
                if isinstance(v, dict):
                    r[k].update(v)
                else:
                    r[k] = v
            mstate.R = r
        entry_state = None
        win = sch.mid_window or {}
        base_entry = saved[4]
        if win.get("bull") or win.get("bear"):
            base_entry = _window_entry(win.get("bull"), win.get("bear"), saved[4])
            mstate.entry_checks = base_entry
        if sch.bear_entry != "E0" or sch.bear_fix:
            mstate.entry_checks, entry_state = _bear_entry_variant(sch.bear_entry, base_entry, sch.bear_fix)
        if sch.bear_exit != "A" or entry_state is not None:
            mstate.exit_signal = _bear_exit_variant(sch.bear_exit, saved[3], entry_state, win.get("xc"))
        yield
    finally:
        mscoring.LEVELS, mscoring.DOWNGRADE_DAYS, mstate.R, mstate.exit_signal, mstate.entry_checks = saved


def window_ok(mids: list, thr: float, ge: bool, spec=None) -> bool:
    """第十二组：中期趋势在最近一段时间里是否"持续"在门槛的一侧。

    ge 为真表示要求不低于 thr（牛市入口、XC 出口），否则要求不高于 thr（熊市入口）。
    spec 为 None 或 ("run", 20) 时就是现行的"连续 20 个交易日"；("run", n) 连续 n 天；
    ("kofn", n, k, slack) 近 n 天里至少 k 天满足，没满足的那几天离门槛不超过 slack 分。
    mids 为截至当日（含）的有效中期趋势读数。
    """
    kind, n = ("run", 20) if spec is None else (spec[0], int(spec[1]))
    if len(mids) < n:
        return False
    last = mids[-n:]
    if kind == "run":
        return min(last) >= thr if ge else max(last) <= thr
    if kind == "kofn":
        k, slack = int(spec[2]), float(spec[3])
        hits = sum(1 for m in last if (m >= thr if ge else m <= thr))
        edge = min(last) >= thr - slack if ge else max(last) <= thr + slack
        return hits >= k and edge
    raise ValueError(spec)


def window_text(spec=None) -> str:
    kind, n = ("run", 20) if spec is None else (spec[0], int(spec[1]))
    if kind == "run":
        return f"连续 {n} 个交易日"
    return f"近 {n} 个交易日里至少 {spec[2]} 天（其余离门槛不超过 {spec[3]:g} 分）"


def _window_entry(bull_spec, bear_spec, original):
    """第十二组：把牛市、现行熊市入口里"中期趋势连续 20 个交易日"那一条换成别的写法，其余条件照旧。"""
    def entry_checks(d, mids):
        checks = dict(original(d, mids))
        for st, spec, key, ge in ((mstate.BULL, bull_spec, "mid_min", True), (mstate.BEAR, bear_spec, "mid_max", False)):
            if spec is None:
                continue
            thr = mstate.R["bull" if st == mstate.BULL else "bear"][key]
            ok = window_ok(mids, thr, ge, spec)
            lst = list(checks[st])
            lst[0] = {"cond": f"中期趋势{window_text(spec)}{'不低于' if ge else '不高于'} {thr}", "ok": ok, "value": None}
            checks[st] = lst
        return checks
    return entry_checks


ENTRY_DESC_SHORT = "新熊市入口成立"
ENTRY_DESC = {"E1": "新熊市入口：标普连续 20 个交易日收在下降的 200 日线之下",
              "E2": "新熊市入口：标普距 52 周最高收盘跌了 20% 以上，且收在 200 日线之下"}
MIN_BEAR_DAYS = 20          # 修断第 1 条：熊市至少保持的交易日数
LOCK_DESC = "修断：上一段熊市结束后，标普还没创 52 周收盘新高，也没跌破那段熊市的最低收盘"


def _bear_entry_variant(kind: str, original, fix: bool = False):
    """第十组的熊市新入口（和现行入口二选一，任一全部满足就进入熊市），以及第十一组的修断锁。

    run_market_state 每个可用的交易日先调用一次 entry_checks、再调用 exit_signal，
    所以这里逐日更新"新入口今天是否成立"，供 exit_signal 在牛市、震荡时直接转出用。
    kind 为 E0 时没有新入口，只用来挂修断锁。

    修断锁（fix）：熊市结束那天由 exit_signal 记下这段熊市的最低收盘；之后标普创 52 周收盘新高、
    或收盘跌破这个最低收盘，锁才解开；锁着的时候熊市的进入条件（现行的和新入口）一律不成立。
    """
    st = {"n": 0, "ok": False, "fix": fix, "lock": None, "low": None, "prev_close": None, "close": None}

    def entry_checks(d, mids):
        checks = original(d, mids)
        st["prev_close"], st["close"] = st["close"], d["close"]
        below = d["close"] < d["sma200"]
        if kind == "E0":
            ok = False
        elif kind == "E1":
            st["n"] = st["n"] + 1 if (below and d["slope"] < 0) else 0
            ok = st["n"] >= 20
        elif kind == "E2":
            dd = d.get("spx_dd")
            ok = bool(below and dd is not None and dd >= 20)
        else:
            raise ValueError(kind)
        if fix and st["lock"] is not None:
            dd = d.get("spx_dd")
            if d["close"] < st["lock"] or (dd is not None and dd <= 1e-9):
                st["lock"] = None
        st["ok"] = ok and st["lock"] is None
        if st["lock"] is not None:
            checks = dict(checks)
            checks[mstate.BEAR] = list(checks[mstate.BEAR]) + [
                {"cond": LOCK_DESC, "ok": False, "value": f"那段熊市最低收盘 {st['lock']:.2f}"}]
        elif ok and not all(c["ok"] for c in checks[mstate.BEAR]):
            checks = dict(checks)
            checks[mstate.BEAR] = [{"cond": ENTRY_DESC[kind], "ok": True, "value": None}]
        return checks

    return entry_checks, st


def _bear_exit_variant(kind: str, original, entry_state: dict | None = None, xc_spec=None):
    """熊市的备用出口。现行出口（底部形成 ≥ 60）照旧保留，另加一条（kind 为 A 时不加）。

    entry_state 不为空时（第十组的新入口），牛市、震荡里新入口成立就发出转换信号，
    第二天由趋势转换按入口条件判为熊市（每天最多变一次）。
    entry_state["fix"] 为真时（第十一组修断）：熊市满 MIN_BEAR_DAYS 个交易日之前不看任何出熊信号；
    熊市结束那天把这段熊市的最低收盘交给入口一侧上锁。
    """
    streak = {"n": 0}
    fix = bool(entry_state and entry_state.get("fix"))

    def alternative(d, mids, days_in_state):
        if kind == "B":
            ok = d["close"] > d["sma200"] and d["slope"] > 0
            streak["n"] = streak["n"] + 1 if ok else 0
            if streak["n"] >= 20:
                return "备用出口：标普收于上升的 200 日线之上连续 20 个交易日"
        elif kind == "C":
            if len(mids) >= 20 and min(mids[-20:]) >= 50:
                return "备用出口：中期趋势连续 20 个交易日不低于 50"
        elif kind == "C2":
            if window_ok(mids, 50, True, xc_spec) and d["close"] > d["sma200"]:
                return f"备用出口：中期趋势{window_text(xc_spec)}不低于 50，且标普收在 200 日线之上"
        elif kind == "D":
            if days_in_state >= 120:
                return "备用出口：熊市已满 120 个交易日"
        return None

    def exit_signal(state, d, mids, days_in_state):
        if state == mstate.BEAR and entry_state is not None:
            low = entry_state["low"]
            if low is None:                     # 这段熊市第一次调用：进入那天的收盘也算
                pc = entry_state["prev_close"]
                low = d["close"] if pc is None else min(pc, d["close"])
            entry_state["low"] = min(low, d["close"])
        sig = original(state, d, mids, days_in_state)
        if (entry_state is not None and not sig and state in (mstate.BULL, mstate.RANGE)
                and entry_state["ok"]):
            sig = ENTRY_DESC_SHORT
        if state != mstate.BEAR:
            streak["n"] = 0
            return sig
        if not sig:
            sig = alternative(d, mids, days_in_state)
        if sig and fix and days_in_state <= MIN_BEAR_DAYS:
            return None
        if sig:
            streak["n"] = 0
            if entry_state is not None:
                if fix:
                    entry_state["lock"] = entry_state["low"]
                entry_state["low"] = None
        return sig

    return exit_signal


def tier_of(level, state, mode: str):
    if mode == "A":
        return position.tier_of(level, state)[0]
    st = POSITION["state_tier"].get(state or "")
    if mode == "C":
        return st
    # B：等级只在 L4、L5 时参与定档
    if level in ("L4", "L5"):
        lt = POSITION["level_tier"][level]
        return lt if st is None else max(lt, st)
    if level is None:
        return None
    return st if st is not None else 2


NEW_TABLE_20261208 = {"牛市": [110, 110, 100, 60, 40], "震荡": [100, 100, 80, 60, 40],
                      "趋势转换": [80, 80, 80, 60, 40], "熊市": [60, 60, 60, 60, 40]}


def table_cap(level, state, table: dict) -> float:
    """第十组的仓位上限表：市场状态 × 系统性风险等级。未定按震荡；等级没数按 L2 计，但最多 100%（没数据不借钱）。"""
    row = table.get(state or "", table["震荡"])
    if level is None or not isinstance(level, str) or len(level) < 2 or not level[1].isdigit():
        return float(min(row[1], 100))
    return float(row[int(level[1]) - 1])


def _none(v):
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else v


def _compact_checks(checks):
    """只留牛市、熊市两组进入条件的（条件文字, 是否满足），给第十二组的卡点诊断用；不含任何数值。"""
    if not checks:
        return None
    return {st: tuple((c["cond"], bool(c["ok"])) for c in checks.get(st) or ()) for st in (mstate.BULL, mstate.BEAR)}


# ------------------------------------------------------------------ 整套组合
def apply(cap: Capture, sch: Scheme | None = None) -> pd.DataFrame:
    sch = sch or Scheme()
    rd = all_readings(cap, sch)
    fw, tw = sch.top_weights or (TOP_WEIGHTS["fragility"], TOP_WEIGHTS["trigger"])
    frag, trig = rd["top_fragility"], rd["top_trigger"]
    top = (fw * frag["score"] + tw * trig["score"]).round(1)
    if sch.top_weights and fw == 0:
        top = trig["score"]
    elif sch.top_weights and tw == 0:
        top = frag["score"]
    top_cov = np.minimum(frag["coverage"].fillna(0), trig["coverage"].fillna(0))
    if sch.top_weights and fw == 0:
        top_cov = trig["coverage"]
    elif sch.top_weights and tw == 0:
        top_cov = frag["coverage"]
    X = cap.X
    rows = []
    for i, d in enumerate(cap.S.index):
        trg = [t for t in cap.triggers[i] if sch.triggers is None or t[0] in sch.triggers]
        rows.append({"date": d, "systemic_score": _none(rd["systemic"]["score"].iat[i]),
                     "systemic_coverage": float(rd["systemic"]["coverage"].iat[i]),
                     "triggers": [{"rule": t[0], "min_level": t[1]} for t in trg]})
    with patched(sch):
        rows = mscoring.run_level_state(rows)
        days = []
        for i, r in enumerate(rows):
            days.append({"date": str(r["date"].date()),
                         "mid": _none(rd["mid_trend"]["score"].iat[i]), "mid_cov": float(rd["mid_trend"]["coverage"].iat[i]),
                         "top": _none(top.iat[i]), "top_cov": float(top_cov.iat[i]),
                         "bottom": _none(rd["bottom"]["score"].iat[i]), "bottom_cov": float(rd["bottom"]["coverage"].iat[i]),
                         "level_rule": r["level_rule"], "close": _none(X["close"].iat[i]),
                         "sma200": _none(X["sma200"].iat[i]), "slope": _none(X["slope"].iat[i]),
                         "above200": _none(X["above200"].iat[i]), "hy3m_chg": _none(X["hy3m_chg"].iat[i]),
                         "spx_dd": _none(X["drawdown"].iat[i])})
        days = mstate.run_market_state(days)
    out = pd.DataFrame(index=cap.S.index)
    if sch.keep_checks:
        out["state_checks"] = [_compact_checks(d.get("state_checks")) for d in days]
    for k, f in rd.items():
        out[k] = f["score"]
        out[f"cov_{k}"] = f["coverage"]
    out["top_risk"] = top
    out["top_cov"] = top_cov
    out["level_raw"] = [r["level_raw"] for r in rows]
    out["level_rule"] = [r["level_rule"] for r in rows]
    out["market_state"] = [d["market_state"] for d in days]
    out["state_event"] = [d["state_event"] for d in days]
    tiers = [tier_of(r["level_rule"], d["market_state"], sch.tier_mode) for r, d in zip(rows, days)]
    out["tier"] = tiers
    if sch.cap_table:
        out["exposure"] = [table_cap(r["level_rule"], d["market_state"], sch.cap_table) for r, d in zip(rows, days)]
    else:
        out["exposure"] = [None if t is None else EXPOSURE[t] for t in tiers]
    out["exposure"] = out["exposure"].astype(float)
    out["spx_close"] = X["close"]
    out["spx_sma200"] = X["sma200"]
    out["vix"] = X["vix"]
    out["hard_triggers"] = ["；".join(t[0] for t in trg if sch.triggers is None or t[0] in sch.triggers)
                            for trg in cap.triggers]
    return out


def readings_cov_ok(df: pd.DataFrame, key: str) -> pd.Series:
    return df[key].where(df[f"cov_{key}"] >= MIN_COVERAGE)

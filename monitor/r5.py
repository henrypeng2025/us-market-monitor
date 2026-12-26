"""R5 下跌确认提示：逐日推算，只作提示，不改变仓位档位。

用户 2026-12-08 决定：R5 不写进仓位档位，只在报告最醒目的位置提示，降不降仓由用户决定。
第一期计数期间由只读脚本 tools/r5_check.py 计算；v0.5（2026-12-22 用户同意）起并入每日管线：
结果写在 latest.json 的 r5，逐日是否成立写在 readings.csv 的 r5_on，brief 里单列一段。
tools/r5_check.py 保留，调用的就是这里的函数，两边结果一样。

规则与回测 backtest/group8.py（第八组，判断点 10%）一致：
- 回调：标普收盘距最近 252 个交易日最高收盘跌到 5% 开始，收盘创 52 周新高结束；
  跌幅按起跌前的那个高点算。
- 报警开始（同一天全部满足）：在回调里且已跌 10% 以上；R2、R3、R4 至少一个成立；
  标普收在 50 日线之下；底部形成没有到 60。
    R2 宏观与信用确认：系统性风险的信用、资金与流动性、衰退三个维度，至少两个子分 ≥ 50
    R3 内部走坏：200 日线上方的成分股 < 40%，标普在 200 日线之下，且 200 日线近 20 日在下降
    R4 急跌冲击：标普距最近 15 个交易日最高收盘跌 5% 以上，且 VIX ≥ 30
- 报警解除（任一）：底部形成 ≥ 60；连续 10 个交易日收在 50 日线之上；回调结束（创 52 周新高）。
- 底部形成只在覆盖率达标时才算数。

数据：data/history/readings.csv 提供逐日的标普收盘、VIX、200 日线上方占比、底部形成；
R2 的维度子分和 R3 的 200 日线读数取 data/daily/<日期>.json（最新一天取 data/latest.json）。
某天缺这些文件时，那天的 R2/R3 记为"无数据"，和回测里缺数据的处理一样：只有成立的确认才算数。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .rules import MIN_COVERAGE

START, K, EPS = 0.05, 0.10, 1e-12
WIN_HIGH, WIN_SMA50, WIN_DROP, RELEASE_STREAK = 252, 50, 15, 10
R2_DIMS = (("credit", "信用"), ("funding", "资金与流动性"), ("recession", "衰退"))

HISTORY = ("按 1990 年以来的回测：10 次最终跌到 15% 以上的回调，R5 每次都在跌到 15% 之前报了警，"
           "报警时一般已跌约 12%，之后还会再跌约 10%；5 次只跌 10%–15% 的回调里误报 3 次，"
           "误报之后市场一般反弹约 12%。")
MEANING = ("按历史，这种情况下把仓位降到 4–6 成，大跌里一般少亏 10 多个百分点，中等回调里会少赚一些"
           "（例如 2025 年关税那段，降到 4 成收益 0.5%，不动 5.7%）。R5 没有通过重抽样检验，"
           "优势可能有运气成分，所以它只是提示，不改变仓位档位；降不降由你决定。")


def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def load_days(data: Path) -> list[dict]:
    """读 readings.csv，同一天有多行时取最后一行，按日期排序，去掉没有标普收盘的天。"""
    by = {}
    with open(data / "history" / "readings.csv", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            by[row["date"]] = row
    days = []
    for d in sorted(by):
        r = by[d]
        c = _f(r.get("spx_close"))
        if c is None:
            continue
        days.append({"date": d, "close": c, "vix": _f(r.get("vix")), "above200": _f(r.get("above200")),
                     "bottom": _f(r.get("bottom")), "cov_bottom": _f(r.get("cov_bottom")),
                     "live": r.get("live")})
    return days


def _snapshot(data: Path, date: str, latest: dict | None) -> dict | None:
    if latest and latest.get("asof") == date:
        return latest
    p = data / "daily" / f"{date}.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
    return None


def _ind(snap: dict, key: str):
    return _f(((snap.get("indicators") or {}).get(key) or {}).get("value"))


def confirmations(day: dict, snap: dict | None) -> dict:
    """当天 R2、R3、R4 各自是否成立（True / False / None=无数据），以及用到的数值。"""
    out = {}
    # R2
    dims = {}
    if snap:
        sd = (((snap.get("readings") or {}).get("systemic") or {}).get("dims") or {})
        for k, _name in R2_DIMS:
            dims[k] = _f((sd.get(k) or {}).get("score"))
    have = [v for v in dims.values() if v is not None]
    lit = sum(1 for v in have if v >= 50)
    out["R2"] = {"ok": (lit >= 2) if len(have) >= 2 else None, "dims": dims, "lit": lit, "have": len(have)}
    # R3
    a200 = day.get("above200")
    vs200 = _ind(snap, "mt_spx_200") if snap else None
    slope = _ind(snap, "mt_spx200_slope20") if snap else None
    ok3 = None
    if None not in (a200, vs200, slope):
        ok3 = a200 < 40 and vs200 < 0 and slope < 0
    out["R3"] = {"ok": ok3, "above200": a200, "spx_vs_200_pct": vs200, "sma200_slope20_pct": slope}
    # R4
    drop15, vix = day.get("drop15"), day.get("vix")
    ok4 = None
    if drop15 is not None and vix is not None:
        ok4 = drop15 >= 0.05 - EPS and vix >= 30
    out["R4"] = {"ok": ok4, "drop15_pct": None if drop15 is None else round(drop15 * 100, 2), "vix": vix}
    oks = [out[r]["ok"] for r in ("R2", "R3", "R4")]
    out["R5"] = True if any(o is True for o in oks) else (False if all(o is not None for o in oks) else None)
    return out


def _latest(data: Path) -> dict | None:
    try:
        return json.loads((data / "latest.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def walk(data: Path, latest: dict | None = None) -> tuple[list[dict], int | None, dict | None]:
    """逐日推算 R5。返回（逐日记录，当前这次报警从第几行开始，触发那天的情况）。

    逐日记录里 on 是当天收盘后 R5 是否成立，released 是当天解除的原因（没解除就没有这个键）。
    latest：最新一天的结果；不给就读 latest.json。管线在写 latest.json 之前调用，所以要直接传进来。
    """
    days = load_days(data)
    latest = latest if latest is not None else _latest(data)
    closes = [d["close"] for d in days]
    n = len(days)
    for i, d in enumerate(days):
        lo = max(0, i - WIN_HIGH + 1)
        d["high"] = max(closes[lo:i + 1])
        d["sma50"] = sum(closes[i - WIN_SMA50 + 1:i + 1]) / WIN_SMA50 if i >= WIN_SMA50 - 1 else None
        d["drop15"] = 1 - d["close"] / max(closes[i - WIN_DROP + 1:i + 1]) if i >= WIN_DROP - 1 else None
        cb = d.get("cov_bottom")
        d["b60"] = d["bottom"] is not None and d["bottom"] >= 60 and (cb is None or cb >= MIN_COVERAGE)
    # 回调（同 find_episodes / episode_frame）：创新高那天回调已结束
    ep = None
    for i, d in enumerate(days):
        if ep is not None and i > ep["start_i"] and d["close"] >= d["high"] - 1e-9:
            ep = None
            d["in_ep"], d["depth"], d["peak"] = False, None, None
            continue
        if ep is None and 1 - d["close"] / d["high"] >= START - EPS:
            lo = max(0, i - WIN_HIGH + 1)
            j = lo + max(range(i + 1 - lo), key=lambda t: closes[lo + t])
            ep = {"start_i": i, "peak_i": j, "peak_px": closes[j]}
        if ep is None:
            d["in_ep"], d["depth"], d["peak"] = False, None, None
        else:
            d["in_ep"], d["depth"] = True, 1 - d["close"] / ep["peak_px"]
            d["peak"] = (days[ep["peak_i"]]["date"], ep["peak_px"])
    # 报警（同 alert_on，判断点 10%）
    on, streak, since, trig = False, 0, None, None
    for i, d in enumerate(days):
        above = d["sma50"] is not None and d["close"] > d["sma50"]
        streak = streak + 1 if above else 0
        d["streak50"] = streak
        if on:
            why = ("底部形成到 60" if d["b60"] else "连续 10 个交易日收在 50 日线之上" if streak >= RELEASE_STREAK
                   else "标普创 52 周新高，回调结束" if not d["in_ep"] else None)
            if why:
                on, d["released"] = False, why
        elif (d["in_ep"] and d["depth"] >= K - EPS and d["sma50"] is not None and d["close"] < d["sma50"]
              and not d["b60"]):
            conf = confirmations(d, _snapshot(data, d["date"], latest))
            if conf["R5"] is True:
                on, since, trig = True, i, {"date": d["date"], "depth_pct": round(d["depth"] * 100, 2), "conf": conf,
                                            "backfilled": str(d.get("live")) == "0"}
        d["on"] = on
    return days, since if days and days[-1]["on"] else None, trig


def by_day(data: Path) -> dict[str, dict]:
    """每一天的 R5 状态：成立与否、是不是当天新成立、当天是否解除及原因。"""
    out, prev_on = {}, False
    for d in walk(data)[0]:
        on = bool(d.get("on"))
        out[d["date"]] = {"on": on, "new": on and not prev_on, "released": d.get("released"),
                          "depth": d.get("depth"), "close": d.get("close")}
        prev_on = on
    return out


def compute(data: Path, latest: dict | None = None, walked=None) -> dict:
    latest = latest if latest is not None else _latest(data)
    days, since, trig = walked or walk(data, latest)
    if not days:
        return {"status": "无法判断", "reason": "readings.csv 没有标普收盘数据"}
    n = len(days)
    last = days[-1]
    snap = _snapshot(data, last["date"], latest)
    kl = ((snap or {}).get("key_levels") or {}).get("^GSPC") or {}
    warn = []
    hi52 = _f(kl.get("high_52w"))
    if hi52 is not None and hi52 > last["high"] + 0.01:
        warn.append(f"仓库的逐日记录不足 252 天，52 周高点 {hi52:.2f} 不在记录里，回调的起点可能算得不准")
    if latest and latest.get("asof") and latest["asof"] != last["date"]:
        warn.append(f"readings.csv 最新一天是 {last['date']}，latest.json 是 {latest['asof']}")
    released = None
    for d in reversed(days):
        if d.get("released"):
            released = {"date": d["date"], "why": d["released"]}
            break
    res = {
        "asof": last["date"],
        "status": "成立" if last["on"] else "未成立",
        "since": days[since]["date"] if last["on"] and since is not None else None,
        "days_on": (n - since) if last["on"] and since is not None else 0,
        "trigger": trig if last["on"] else None,
        "last_release": released,
        "close": last["close"],
        "peak": last["peak"],
        "depth_pct": None if last["depth"] is None else round(last["depth"] * 100, 2),
        "high_52w": hi52 if hi52 is not None else last["high"],
        "sma50": _f(kl.get("sma50")) or last["sma50"],
        "below_sma50": last["sma50"] is not None and last["close"] < last["sma50"],
        "streak_above_sma50": last["streak50"],
        "bottom": last["bottom"],
        "today": confirmations(last, snap),
        "warnings": warn,
    }
    return res


def _n(v, d=1):
    return "无数据" if v is None else f"{v:.{d}f}"


def _ok(v):
    return {True: "成立", False: "不成立", None: "无数据"}[v]


def text(r: dict) -> str:
    if r.get("status") == "无法判断":
        return f"R5 下跌确认提示：无法判断（{r.get('reason')}）"
    t = r["today"]
    r2 = t["R2"]
    dims = "、".join(f"{nm} {_n(r2['dims'].get(k))}" for k, nm in R2_DIMS)
    conf_lines = [
        f"  R2 宏观与信用确认：{_ok(r2['ok'])}（{dims}；需至少两个 ≥ 50）",
        f"  R3 内部走坏：{_ok(t['R3']['ok'])}（200 日线上方占比 {_n(t['R3']['above200'])}%，需 < 40%；"
        f"标普相对 200 日线 {_n(t['R3']['spx_vs_200_pct'], 2)}%，需 < 0；200 日线近 20 日变化 "
        f"{_n(t['R3']['sma200_slope20_pct'], 2)}%，需 < 0）",
        f"  R4 急跌冲击：{_ok(t['R4']['ok'])}（距 15 日内最高收盘 −{_n(t['R4']['drop15_pct'], 1)}%，需 ≥ 5%；"
        f"VIX {_n(t['R4']['vix'], 2)}，需 ≥ 30）",
    ]
    peak = r["peak"]
    pos = (f"标普收盘 {r['close']:.2f}（{r['asof']}），" +
           (f"距前高 {peak[1]:.2f}（{peak[0]}）−{r['depth_pct']:.1f}%" if peak else "不在回调中（距 52 周高点不到 5%）") +
           f"；50 日线 {_n(r['sma50'], 2)}，{'在下方' if r['below_sma50'] else '在上方'}")
    lines = []
    if r["status"] == "成立":
        tr = r["trigger"]
        fired = [k for k in ("R2", "R3", "R4") if tr["conf"][k]["ok"] is True]
        t4 = tr["conf"]["R4"]
        why = []
        for k in fired:
            if k == "R4":
                why.append(f"R4 急跌冲击：15 日内跌 {t4['drop15_pct']:.1f}%，VIX {t4['vix']:.2f}")
            elif k == "R2":
                why.append(f"R2 宏观与信用确认：{tr['conf']['R2']['lit']} 个维度 ≥ 50")
            else:
                why.append("R3 内部走坏")
        lines += [
            f"【下跌确认提示 R5：成立】自美东 {r['since']} 起，已持续 {r['days_on']} 个交易日。",
            f"触发当天距前高 −{tr['depth_pct']:.1f}%，确认来自 " + "；".join(why) + "。"
            + ("（触发那天的读数是事后回填的，live=0；标普收盘和 VIX 不会被修订。）" if tr.get("backfilled") else ""),
            "现在：" + pos + "。",
            "解除条件（任一）："
            f"底部形成 ≥ 60（现 {_n(r['bottom'])}）；连续 10 个交易日收在 50 日线之上（现连续 {r['streak_above_sma50']} 天）；"
            f"标普收盘创 52 周新高（需 ≥ {r['high_52w']:.2f}）。",
            MEANING,
            HISTORY,
            "今天三种确认的读数（报警成立后不需要它们继续成立）：",
            *conf_lines,
            f"摘要用一句：R5 下跌确认提示成立（美东 {r['since']} 起，第 {r['days_on']} 个交易日），"
            "按历史可考虑降到 4–6 成，只是提示，降不降由你决定。",
        ]
    else:
        need = None if r["depth_pct"] is None else max(0.0, 10 - r["depth_pct"])
        lines += [
            "R5 下跌确认提示：未成立。" + pos + "。",
            "成立需要同一天：距前高跌 10% 以上"
            + ("" if need is None else f"（还差 {need:.1f} 个百分点）")
            + "、收在 50 日线下方、下面三种确认至少一种成立、底部形成 < 60。",
            *conf_lines,
        ]
        if r.get("last_release"):
            lr = r["last_release"]
            lines.append(f"上一次 R5 在美东 {lr['date']} 解除（{lr['why']}）。")
    for w in r.get("warnings") or []:
        lines.append(f"注意：{w}")
    return "\n".join(lines)


def section(data: Path, latest: dict) -> tuple[dict, dict]:
    """管线用：返回（写进 latest.json 的 r5，{日期: 当天是否成立}）。R5 只是提示，出错不能影响采集和计分。"""
    try:
        walked = walk(data, latest)
        res = compute(data, latest, walked)
        res["text"] = text(res)
        return res, {d["date"]: bool(d["on"]) for d in walked[0]}
    except Exception as e:  # noqa: BLE001
        res = {"status": "无法判断", "reason": f"计算出错：{e!r}"[:200]}
        res["text"] = text(res)
        return res, {}

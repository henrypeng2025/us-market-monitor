"""盘中快照：给"美股睡前趋势预判"（美东 11:45）准备盘中数据。

为什么要有它：睡前报告在云端运行，那里的 shell 连不上行情网站，只能上网搜；开盘 30/60 分钟的高低点、
涨跌家数、上涨成交量占比、RSP、HYG 的盘中读数，网页上要么没有，要么是几天前的缓存（2026-12-09 实测）。
GitHub Actions 能连上 Yahoo，所以由这里在报告前取一次数，报告只读结果。

它和每日管线完全分开：不改 monitor/、daily.yml、requirements.txt，不读写 data/latest.json 和 data/history/，
不参与任何评分、风险等级、市场状态和仓位档位；只写 data/intraday/。

取什么（都来自 Yahoo；每项记下最后一根分钟线的美东时间）：
  开盘区间   标普 500（^GSPC）当天 1 分钟线：开盘价、开盘后 30 / 60 分钟的高低点、之后有没有突破、当前位置
  宽度       标普 500 全部成分股的当天涨跌（相对前收）：上涨 / 下跌 / 持平家数、上涨成交量占比、成分股等权平均涨跌
  内部确认   RSP、SPY、HYG、VIX、VIX3M、10 年美债收益率（^TNX）、美元指数（DX-Y.NYB）、罗素 2000（IWM）、纳指 100（QQQ）
  行业       11 只行业 SPDR 的当天涨跌，领涨、领跌各 3 个

和每日管线错开（用户 2026-12-09 的条件：不能影响 12-20 第一期核对）：
  gate 先查每日管线（daily-data）是否正在运行或排队，再用管线自己的时段规则（tools/should_run.py 的 decide）
  推算接下来几分钟它会不会启动（今天中午那次还没跑完、或不完整待重跑时会）。任何一种情况都先等；
  等到美东 11:52 仍不行就跳过，原因写进 skip.json。两边从不同时向 Yahoo 取数。

结果只写到单独的 intraday-data 分支（定时运行）或 intraday-test 分支（试跑），不写 main 上的任何数据文件。

用法：
  python tools/intraday_snapshot.py precheck --event schedule|push   定时运行是否在美东 08:00–11:52 内（写 $GITHUB_OUTPUT）
  python tools/intraday_snapshot.py loop --event schedule|push --repo owner/name --branch intraday-data
                                                      定时：留下来按 10:40、11:00、11:15、11:30、11:40 取数到 11:52；试跑：立刻取一次
  python tools/intraday_snapshot.py gate --event schedule|push --repo owner/name [--out /tmp/intraday]
                                                      判断这次能不能取数（GitHub Actions 里用，结果写 $GITHUB_OUTPUT）
  python tools/intraday_snapshot.py run  [--out DIR]  取数，写 latest.json、<美东日期>.json
  python tools/intraday_snapshot.py publish --src DIR --branch intraday-data   把结果提交到单独的分支
  python tools/intraday_snapshot.py show --branch intraday-data   报告用：从分支读最新快照，打印文字版（不取行情）
  python tools/intraday_snapshot.py show --file data/intraday/latest.json         同上，读本地文件
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parents[1]
SP500_LIST_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"

INDEX = "^GSPC"
SECTORS = {
    "XLK": "信息技术", "XLF": "金融", "XLV": "医疗保健", "XLY": "可选消费", "XLP": "必需消费", "XLE": "能源",
    "XLI": "工业", "XLB": "材料", "XLU": "公用事业", "XLRE": "房地产", "XLC": "通信服务",
}
OTHERS = {
    "RSP": "等权标普 RSP", "SPY": "标普 500 ETF SPY", "HYG": "高收益债 ETF HYG", "IWM": "罗素 2000 ETF IWM",
    "QQQ": "纳指 100 ETF QQQ", "^VIX": "VIX", "^VIX3M": "VIX3M", "^TNX": "10 年美债收益率", "DX-Y.NYB": "美元指数",
}
OPEN_T = dt.time(9, 30)
OR30_END = dt.time(10, 0)
OR60_END = dt.time(10, 30)


# ---------------------------------------------------------------- 取数（只在 run 时用到 yfinance）

def _download(tickers: list[str], **kw):
    import yfinance as yf
    for attempt in range(3):
        try:
            df = yf.download(tickers, progress=False, group_by="ticker", threads=True, **kw)
            if df is not None and not df.empty:
                return df
        except Exception as e:  # noqa: BLE001
            print(f"[intraday] download failed ({attempt}): {e!r}", flush=True)
        time.sleep(4)
    return None


def _split(df, tickers: list[str]) -> dict:
    """yfinance 的多代码结果拆成 {代码: DataFrame}；去掉全空和收盘为空的行。"""
    import pandas as pd
    out = {}
    if df is None:
        return out
    for t in tickers:
        try:
            sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
            sub = sub.dropna(how="all")
            sub = sub[sub["Close"].notna()]
            if len(sub):
                out[t] = sub
        except Exception:  # noqa: BLE001
            pass
    return out


def _sp500_list() -> list[str]:
    import pandas as pd
    import requests
    for attempt in range(3):
        try:
            r = requests.get(SP500_LIST_URL, timeout=60)
            if r.status_code == 200:
                df = pd.read_csv(io.StringIO(r.text))
                return [str(t).strip().replace(".", "-") for t in df["Symbol"].dropna()]
        except Exception as e:  # noqa: BLE001
            print(f"[intraday] constituents list failed ({attempt}): {e!r}", flush=True)
        time.sleep(3)
    return []


# ---------------------------------------------------------------- 计算（纯函数，测试用假数据）

def to_et_index(df):
    """分钟线的时间统一成美东、无时区。"""
    import pandas as pd
    idx = pd.to_datetime(df.index)
    idx = idx.tz_localize("UTC").tz_convert(ET) if idx.tz is None else idx.tz_convert(ET)
    df = df.copy()
    df.index = idx.tz_localize(None)
    return df


def daily_dates(df):
    import pandas as pd
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert(ET).tz_localize(None)
    return [d.date() for d in idx]


def prev_close_from(known: dict | None, daily, got: dt.date, want: dt.date) -> float | None:
    """Yahoo 漏掉上一个交易日时，用每日管线存下的那天收盘（known: {日期: 收盘}）换算成这次的口径。

    两边在 Yahoo 给到的那一天（got）都有收盘价时才换算；差一成以上说明对不上（拆股等），不用。
    """
    try:
        ref, close = float(known[str(got)]), float(known[str(want)])
        here = float(daily["Close"].iloc[daily_dates(daily).index(got)])
    except (KeyError, TypeError, ValueError):
        return None
    f = ref / here if here else 0
    return close / f if 0.9 < f < 1.1 else None


def day_change(daily, et_date: dt.date, want_prev: dt.date | None = None, known: dict | None = None) -> dict | None:
    """日线（含今天这根未完成的）→ 今天的现价、前收、涨跌幅、成交量。今天没有这根日线就返回 None。

    want_prev 是按交易日历应该用的前收日期。2026-12-23 Yahoo 漏了 12-22，前收取成 12-21，涨跌幅变成两天合计；
    所以日期对不上时改用管线存下的收盘，没有就返回 {"ok": False, "reason": ...}，不拿更早的收盘充数。
    """
    dates = daily_dates(daily)
    if not dates or dates[-1] != et_date:
        return None
    prev = [i for i, d in enumerate(dates) if d < et_date]
    if not prev:
        return None
    p = float(daily["Close"].iloc[prev[-1]])
    prev_date, filled = dates[prev[-1]], False
    if want_prev is not None and prev_date != want_prev:
        p = prev_close_from(known, daily, prev_date, want_prev)
        if p is None:
            return {"ok": False, "reason": f"Yahoo 缺 {want_prev} 的收盘（只给到 {prev_date}），没有可用的前收",
                    "last": float(daily["Close"].iloc[-1])}
        prev_date, filled = want_prev, True
    c = float(daily["Close"].iloc[-1])
    v = float(daily["Volume"].iloc[-1]) if "Volume" in daily and daily["Volume"].iloc[-1] == daily["Volume"].iloc[-1] else 0.0
    return {"prev_close": p, "last": c, "pct": (c / p - 1) * 100 if p else None, "volume": v,
            "prev_date": str(prev_date), **({"prev_filled": True} if filled else {})}


def opening_range(minute, et_date: dt.date) -> dict:
    """标普 1 分钟线 → 开盘区间。minute 的时间已是美东、无时区。"""
    m = minute[[d.date() == et_date for d in minute.index]]
    m = m[[OPEN_T <= d.time() < dt.time(16, 0) for d in m.index]]
    if m.empty:
        return {"ok": False, "reason": "今天还没有分钟线（未开盘或非交易日）"}
    last_t = m.index[-1]
    now_t = last_t.time()

    def rng(end):
        s = m[[d.time() < end for d in m.index]]
        if s.empty:
            return None
        expected = (dt.datetime.combine(et_date, end) - dt.datetime.combine(et_date, OPEN_T)).seconds // 60
        return {"high": float(s["High"].max()), "low": float(s["Low"].min()),
                "high_time": s["High"].idxmax().strftime("%H:%M"), "low_time": s["Low"].idxmin().strftime("%H:%M"),
                "complete": now_t >= end, "bars": int(len(s)), "expected_bars": int(expected)}

    r30, r60 = rng(OR30_END), rng(OR60_END)
    last = float(m["Close"].iloc[-1])
    after = m[[d.time() >= OR60_END for d in m.index]]
    res = {
        "ok": True,
        "open": float(m["Open"].iloc[0]), "open_bar": m.index[0].strftime("%H:%M"),
        "last": last, "last_bar": last_t.strftime("%H:%M"),
        "day_high": float(m["High"].max()), "day_low": float(m["Low"].min()),
        "day_high_time": m["High"].idxmax().strftime("%H:%M"), "day_low_time": m["Low"].idxmin().strftime("%H:%M"),
        "or30": r30, "or60": r60, "bars": int(len(m)),
    }
    for key, r in (("or30", r30), ("or60", r60)):
        if r and r["complete"]:
            res[key]["now_vs"] = "上方" if last > r["high"] else ("下方" if last < r["low"] else "区间内")
    if r60 and r60["complete"] and not after.empty:
        res["after_or60"] = {
            "high": float(after["High"].max()), "low": float(after["Low"].min()),
            "broke_up": bool(after["High"].max() > r60["high"]), "broke_down": bool(after["Low"].min() < r60["low"]),
        }
    return res


def breadth(changes: dict[str, dict], n_list: int) -> dict:
    """成分股当天涨跌 → 宽度。changes: {代码: day_change 结果}（只含今天有日线的）。"""
    up = [c for c in changes.values() if c["pct"] is not None and c["pct"] > 1e-9]
    dn = [c for c in changes.values() if c["pct"] is not None and c["pct"] < -1e-9]
    un = len(changes) - len(up) - len(dn)
    vu, vd = sum(c["volume"] for c in up), sum(c["volume"] for c in dn)
    pcts = [c["pct"] for c in changes.values() if c["pct"] is not None]
    return {
        "n_list": n_list, "n_used": len(changes),
        "advancers": len(up), "decliners": len(dn), "unchanged": un,
        "up_volume_share": vu / (vu + vd) * 100 if (vu + vd) > 0 else None,
        "eq_weight_avg_pct": sum(pcts) / len(pcts) if pcts else None,
        "median_pct": sorted(pcts)[len(pcts) // 2] if pcts else None,
    }


def confirmations(spx_pct: float | None, br: dict, q: dict) -> list[dict]:
    """内部确认：各项是否与指数同向。q: {代码: 读数}。"""
    rows = []
    if spx_pct is None:
        return rows
    up = spx_pct > 0

    def at(k):
        t = (q.get(k) or {}).get("last_bar")
        return f"，{t}" if t else ""

    def verdict(agrees: bool | None):
        if agrees is None:
            return "未获取"
        return "同向" if agrees else "背离"

    if br.get("n_used"):
        rows.append({"item": "涨跌家数", "reading": f"上涨 {br['advancers']} / 下跌 {br['decliners']} / 持平 {br['unchanged']}"
                     f"（标普 500 成分股，取到 {br['n_used']}/{br['n_list']} 只）",
                     "verdict": verdict((br["advancers"] > br["decliners"]) == up)})
        if br.get("up_volume_share") is not None:
            rows.append({"item": "上涨成交量占比", "reading": f"{br['up_volume_share']:.1f}%（成分股）",
                         "verdict": verdict((br["up_volume_share"] > 50) == up)})
    rsp = q.get("RSP")
    if rsp and rsp.get("pct") is not None:
        rel = rsp["pct"] - spx_pct
        rows.append({"item": "等权标普 RSP 相对标普", "reading": f"RSP {rsp['pct']:+.2f}%{at('RSP')}，相对标普 {rel:+.2f} 个百分点"
                     + (f"；成分股等权平均 {br['eq_weight_avg_pct']:+.2f}%" if br.get("eq_weight_avg_pct") is not None else ""),
                     "verdict": verdict((rsp["pct"] > 0) == up)})
    vix = q.get("^VIX")
    if vix and vix.get("pct") is not None:
        extra = ""
        v3 = q.get("^VIX3M")
        if v3 and v3.get("last"):
            extra = f"；VIX/VIX3M {vix['last'] / v3['last']:.3f}（VIX3M 为 {at('^VIX3M')[1:] or '日线'}）"
        rows.append({"item": "VIX", "reading": f"{vix['last']:.2f}（{vix['last'] - vix['prev_close']:+.2f}{at('^VIX')}）{extra}",
                     "verdict": verdict((vix["pct"] < 0) == up)})
    hyg = q.get("HYG")
    if hyg and hyg.get("pct") is not None:
        rows.append({"item": "高收益债 ETF HYG", "reading": f"{hyg['last']:.2f}（{hyg['pct']:+.2f}%{at('HYG')}）",
                     "verdict": verdict((hyg["pct"] > 0) == up)})
    tnx = q.get("^TNX")
    if tnx and tnx.get("last") is not None:
        chg = f"{(tnx['last'] - tnx['prev_close']) * 100:+.1f}bp" if tnx.get("prev_close") else "较前收未获取"
        rows.append({"item": "10 年美债收益率", "reading": f"{tnx['last']:.3f}%（{chg}{at('^TNX')}）",
                     "verdict": "只列数值"})
    dxy = q.get("DX-Y.NYB")
    if dxy and dxy.get("last") is not None:
        chg = f"{dxy['pct']:+.2f}%" if dxy.get("pct") is not None else "较前收未获取"
        rows.append({"item": "美元指数", "reading": f"{dxy['last']:.2f}（{chg}{at('DX-Y.NYB')}）", "verdict": "只列数值"})
    return rows


# ---------------------------------------------------------------- run

def previous_session(et_date: dt.date) -> dt.date:
    sys.path.insert(0, str(ROOT))
    from monitor import calendar_us
    return calendar_us.previous_session(et_date)


def known_closes() -> dict[str, dict[str, float]]:
    """每日管线存下的最近几天收盘：{代码: {日期: 收盘}}。读 main 上最新的，读不到用本地文件；都没有就是空的。

    指数、ETF、成分股来自 data/cache/recent_bars.json；VIX 来自 data/history/readings.csv。
    """
    _sh("git", "fetch", "-q", "--depth", "1", "origin", "main")

    def text(rel):
        r = _sh("git", "show", f"FETCH_HEAD:{rel}")
        if r.returncode == 0:
            return r.stdout
        f = ROOT / rel
        return f.read_text(encoding="utf-8") if f.exists() else ""

    out: dict = {}
    try:
        for group in json.loads(text("data/cache/recent_bars.json") or "{}").values():
            for t, rows in group.items():
                out[t] = {d: (v[3] if len(v) > 3 else v[0]) for d, v in rows.items()}
    except (ValueError, AttributeError, TypeError, IndexError) as e:
        print(f"[intraday] 管线缓存读不出来：{e!r}", flush=True)
    try:
        rows = list(csv.DictReader(io.StringIO(text("data/history/readings.csv"))))[-6:]
        out["^VIX"] = {r["date"]: float(r["vix"]) for r in rows if r.get("vix")}
    except (KeyError, ValueError) as e:
        print(f"[intraday] 管线历史读不出来：{e!r}", flush=True)
    return out


def run(out_dir: Path, now_et: dt.datetime | None = None) -> int:
    now_et = now_et or dt.datetime.now(ET)
    et_date = now_et.date()
    want_prev, known = previous_session(et_date), known_closes()
    snap = {
        "kind": "intraday_snapshot", "version": 1,
        "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generated_et": now_et.strftime("%Y-%m-%d %H:%M"), "et_date": str(et_date),
        "source": "Yahoo，经 GitHub Actions 取数", "notes": [],
    }

    # 1. 标普分钟线 → 开盘区间
    mdf = _download([INDEX], period="1d", interval="1m", auto_adjust=False, prepost=False)
    mins = _split(mdf, [INDEX]).get(INDEX)
    if mins is None:
        snap["opening_range"] = {"ok": False, "reason": "标普分钟线下载失败"}
    else:
        snap["opening_range"] = opening_range(to_et_index(mins), et_date)

    # 2. 指数、ETF、VIX、利率、美元：日线（前收）+ 分钟线（最新时间）
    syms = [INDEX] + list(OTHERS) + list(SECTORS)
    ddf = _split(_download(syms, period="10d", interval="1d", auto_adjust=True), syms)
    idf = _split(_download(syms, period="1d", interval="1m", auto_adjust=True, prepost=False), syms)
    quotes = {}
    for s in syms:
        d = ddf.get(s)
        ch = day_change(d, et_date, want_prev, known.get(s)) if d is not None else None
        if ch is None:
            quotes[s] = {"ok": False, "reason": "没有今天的日线" if d is not None else "下载失败"}
            continue
        m = idf.get(s)
        if m is not None:
            m = to_et_index(m)
            m = m[[x.date() == et_date for x in m.index]]
        if m is not None and not m.empty:
            ch["last"] = float(m["Close"].iloc[-1])
            if ch.get("prev_close"):
                ch["pct"] = (ch["last"] / ch["prev_close"] - 1) * 100
            ch["last_bar"] = m.index[-1].strftime("%H:%M")
        else:
            ch["last_bar"] = None
        ch.setdefault("ok", True)       # 没有可用前收的，只留现价，不给涨跌
        quotes[s] = ch
    snap["quotes"] = quotes
    spx = quotes.get(INDEX, {})
    spx_pct = spx.get("pct") if spx.get("ok") else None
    if snap["opening_range"].get("ok") and spx.get("ok"):
        orr = snap["opening_range"]
        orr["prev_close"] = spx["prev_close"]
        orr["pct_vs_prev"] = (orr["last"] / spx["prev_close"] - 1) * 100
        orr["pct_vs_open"] = (orr["last"] / orr["open"] - 1) * 100
        d = ddf.get(INDEX)
        if d is not None and daily_dates(d)[-1] == et_date:
            orr["daily_open"] = float(d["Open"].iloc[-1])      # 日线给的开盘价，与第一根分钟线核对

    # 3. 成分股宽度
    tickers = _sp500_list()
    changes, stale = {}, []
    for i in range(0, len(tickers), 100):
        part = tickers[i:i + 100]
        got = _split(_download(part, period="5d", interval="1d", auto_adjust=True), part)
        for t in part:
            c = day_change(got[t], et_date, want_prev, known.get(t)) if t in got else None
            if c is None or c.get("ok") is False:
                stale.append(t)
            else:
                changes[t] = c
    br = breadth(changes, len(tickers))
    br["missing_sample"] = stale[:15]
    if tickers and br["n_used"] < 0.9 * len(tickers):
        br["warning"] = f"只取到 {br['n_used']}/{len(tickers)} 只成分股的今日数据，宽度读数可信度低"
    snap["breadth"] = br

    fixed = sum(bool(c.get("prev_filled")) for c in [*quotes.values(), *changes.values()])
    if fixed:
        snap["notes"].append(f"Yahoo 漏了 {want_prev} 的日线，{fixed} 个代码的前收改用每日管线存下的收盘")
    lost = [OTHERS.get(k, k) for k, v in quotes.items() if "前收" in str(v.get("reason"))]
    if lost:
        snap["notes"].append(f"Yahoo 漏了 {want_prev} 的日线，管线也没有存：" + "、".join(lost) + " 只有现价，没有涨跌")

    # 4. 内部确认与行业
    snap["confirmations"] = confirmations(spx_pct, br, quotes)
    sec = sorted(((s, quotes[s]["pct"]) for s in SECTORS if quotes.get(s, {}).get("ok")), key=lambda x: -x[1])
    snap["sectors"] = [{"etf": s, "name": SECTORS[s], "pct": p} for s, p in sec]

    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(snap, ensure_ascii=False, indent=1)
    (out_dir / "latest.json").write_text(text, encoding="utf-8")
    (out_dir / f"{et_date}.json").write_text(text, encoding="utf-8")
    print(render(snap), flush=True)
    return 0


# ---------------------------------------------------------------- show

def fmt(x, nd=2):
    return "—" if x is None else f"{x:,.{nd}f}"


def render(s: dict, now_et: dt.datetime | None = None, max_age: int | None = None) -> str:
    L = [f"盘中快照（{s['source']}）：生成于美东 {s['generated_et']}（UTC {s['generated_utc']}）"]
    if now_et is not None:
        gen = dt.datetime.strptime(s["generated_et"], "%Y-%m-%d %H:%M").replace(tzinfo=ET)
        age = (now_et - gen).total_seconds() / 60
        if s["et_date"] != str(now_et.date()):
            L.append(f"【不可用】快照是美东 {s['et_date']} 的，不是今天：本次不要使用，盘中数据写“未获取（盘中快照未更新）”。")
            return "\n".join(L)
        if max_age is not None and age > max_age:
            L.append(f"【注意】快照已是 {age:.0f} 分钟前的，超过 {max_age} 分钟：数字照用但注明时间，必要时上网补最新值。")
        else:
            L.append(f"距现在 {age:.0f} 分钟。")
    o = s.get("opening_range", {})
    L += [f"【说明】{n}。" for n in s.get("notes") or []]
    L.append("\n一、开盘区间（标普 500，1 分钟线）")
    if not o.get("ok"):
        L.append(f"  未获取：{o.get('reason')}")
    else:
        chk = ""
        if o.get("daily_open") and abs(o["daily_open"] / o["open"] - 1) > 0.0005:
            chk = f"【日线开盘价 {fmt(o['daily_open'])} 与第一根分钟线不一致，开盘价请另行核对】"
        L.append(f"  开盘 {fmt(o['open'])}（{o['open_bar']} 第一根分钟线）{chk}；最新 {fmt(o['last'])}（{o['last_bar']} 这一分钟）"
                 + (f"，较前收 {o['pct_vs_prev']:+.2f}%、较开盘 {o['pct_vs_open']:+.2f}%" if "pct_vs_prev" in o else ""))
        for k, name in (("or30", "开盘后 30 分钟（09:30–10:00）"), ("or60", "开盘后 60 分钟（09:30–10:30）")):
            r = o.get(k)
            if not r:
                L.append(f"  {name}：未获取")
                continue
            tail = "" if r["complete"] else "（区间还没走完）"
            gap = "" if r["bars"] >= 0.9 * r["expected_bars"] else f"（分钟线只有 {r['bars']}/{r['expected_bars']} 根，可能有缺口）"
            L.append(f"  {name}：高 {fmt(r['high'])}（{r['high_time']}）、低 {fmt(r['low'])}（{r['low_time']}）{tail}{gap}"
                     + (("；现价在区间内" if r["now_vs"] == "区间内" else f"；现价在区间{r['now_vs']}") if r.get("now_vs") else ""))
        a = o.get("after_or60")
        if a:
            moves = [x for x, f in (("向上突破过", a["broke_up"]), ("向下跌破过", a["broke_down"])) if f]
            L.append(f"  10:30 以后：高 {fmt(a['high'])}、低 {fmt(a['low'])}；" + ("、".join(moves) + " 60 分钟区间" if moves else "没有突破 60 分钟区间"))
        L.append(f"  当日到目前：高 {fmt(o['day_high'])}（{o['day_high_time']}）、低 {fmt(o['day_low'])}（{o['day_low_time']}）")
    L.append("\n二、内部确认（与标普同向 / 背离）")
    rows = s.get("confirmations") or []
    if not rows:
        L.append("  未获取")
    for r in rows:
        L.append(f"  {r['item']}：{r['reading']} → {r['verdict']}")
    br = s.get("breadth", {})
    if br.get("warning"):
        L.append(f"  【注意】{br['warning']}")
    q = s.get("quotes", {})
    missing = [OTHERS.get(k, k) for k in OTHERS if not q.get(k, {}).get("ok") and q.get(k, {}).get("last") is None]
    if missing:
        L.append("  没取到今天数据：" + "、".join(missing))
    L.append("\n三、其他")
    for k in ("IWM", "QQQ", "SPY"):
        v = q.get(k, {})
        if v.get("ok"):
            L.append(f"  {OTHERS[k]}：{fmt(v['last'])}（{v['pct']:+.2f}%，{v.get('last_bar') or '日线'}）")
    sec = s.get("sectors") or []
    if sec:
        L.append("  领涨行业：" + "、".join(f"{x['name']} {x['etf']} {x['pct']:+.2f}%" for x in sec[:3]))
        L.append("  领跌行业：" + "、".join(f"{x['name']} {x['etf']} {x['pct']:+.2f}%" for x in sec[-3:][::-1]))
    times = sorted({v.get("last_bar") for v in q.values() if v.get("ok") and v.get("last_bar")})
    if times:
        L.append(f"\n各项最后一根分钟线的美东时间：{times[0]}–{times[-1]}；成分股用 Yahoo 当天未完成的日线（截至快照时间）。")
    return "\n".join(L)


# ---------------------------------------------------------------- gate：和每日管线错开

GATE_START, GATE_END = dt.time(10, 38), dt.time(11, 52)
BUSY = {"queued", "in_progress", "waiting", "requested", "pending"}


def pipeline_would_run(latest: dict | None, now_et: dt.datetime, minutes: int = 6) -> str | None:
    """按每日管线自己的闸门规则推算：从现在起 minutes 分钟内，它的定时运行会不会真的跑。会就返回原因。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import should_run
    for m in range(0, minutes + 1):
        d = should_run.decide("schedule", now_et + dt.timedelta(minutes=m), latest)
        if d["run"]:
            return f"每日管线按它的时段规则 {m} 分钟内可能运行（{d['slot']}：{d['reason']}）"
    return None


def _sh(*args, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=cwd or ROOT, capture_output=True, text=True)


def pipeline_busy(repo: str) -> str | None:
    r = _sh("gh", "run", "list", "-R", repo, "--workflow", "daily.yml", "--limit", "10", "--json", "status,createdAt")
    if r.returncode != 0:
        return f"查不到每日管线的运行状态（{(r.stderr or r.stdout).strip()[:120]}），保守起见视为可能在运行"
    busy = [x for x in json.loads(r.stdout or "[]") if x.get("status") in BUSY]
    return f"每日管线有 {len(busy)} 次运行正在进行或排队" if busy else None


def main_latest() -> dict | None:
    """main 分支上最新的 data/latest.json（每日管线的闸门也读它）。"""
    _sh("git", "fetch", "-q", "--depth", "1", "origin", "main")
    r = _sh("git", "show", "FETCH_HEAD:data/latest.json")
    try:
        return json.loads(r.stdout) if r.returncode == 0 else None
    except ValueError:
        return None


def gate(event: str, repo: str, out_dir: Path, max_wait_min: int = 13) -> int:
    now = dt.datetime.now(ET)
    outputs = {"run": "false", "skip_record": "false", "reason": ""}

    def finish():
        lines = [f"{k}={v}" for k, v in outputs.items()]
        print("\n".join(lines), flush=True)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        return 0

    if event == "schedule" and (now.weekday() >= 5 or not (GATE_START <= now.time() <= GATE_END)):
        outputs["reason"] = f"美东 {now:%a %H:%M} 不在快照时段（周一至周五 10:38–11:52）"
        return finish()
    deadline = min(now + dt.timedelta(minutes=max_wait_min),
                   dt.datetime.combine(now.date(), GATE_END, tzinfo=ET) if event == "schedule" else now + dt.timedelta(minutes=max_wait_min))
    why = None
    while True:
        now = dt.datetime.now(ET)
        why = pipeline_busy(repo) or pipeline_would_run(main_latest(), now)
        if not why:
            outputs.update(run="true", reason="每日管线没有在运行，接下来几分钟也不会启动")
            return finish()
        print(f"[gate] 美东 {now:%H:%M:%S} 等待：{why}", flush=True)
        if now + dt.timedelta(seconds=30) > deadline:
            break
        time.sleep(30)
    outputs.update(skip_record="true", reason=f"为避免和每日管线同时取数，跳过：{why}")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "skip.json").write_text(json.dumps(
        {"et": now.strftime("%Y-%m-%d %H:%M"), "et_date": str(now.date()), "reason": outputs["reason"]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    return finish()


# ---------------------------------------------------------------- loop：一次启动，按时刻表取数到 11:52
# 2026-12-09 实测：GitHub 当天只启动了 18 个定时中的 2 个（美东 10:28、12:06），都不在时段内，快照一次没取。
# 所以改为：任何一次在美东 08:00–11:52 之间启动的运行都留下来，按下面的时刻表取数，直到 11:52。

TARGETS = [dt.time(10, 40), dt.time(11, 0), dt.time(11, 15), dt.time(11, 30), dt.time(11, 40)]
EARLIEST = dt.time(8, 0)


def plan(now: dt.datetime, last_taken: dt.datetime | None) -> tuple[str, dt.datetime | None]:
    """("take", None) 现在取一次；("sleep", 到几点)；("done", None) 今天不用再取。"""
    if now.weekday() >= 5 or now.time() > GATE_END:
        return "done", None
    ts = [dt.datetime.combine(now.date(), t, tzinfo=ET) for t in TARGETS]
    due = [t for t in ts if t <= now]
    if due and (last_taken is None or last_taken < due[-1]):
        return "take", None
    future = [t for t in ts if t > now]
    if future:
        return "sleep", future[0]
    if last_taken is None or now - last_taken > dt.timedelta(minutes=10):
        return "take", None
    return "done", None


def wait_for_pipeline(repo: str, deadline: dt.datetime) -> str | None:
    """等到每日管线不在运行、几分钟内也不会启动；到 deadline 还不行就返回原因。"""
    while True:
        now = dt.datetime.now(ET)
        why = pipeline_busy(repo) or pipeline_would_run(main_latest(), now)
        if not why:
            return None
        print(f"[wait] 美东 {now:%H:%M:%S} 等每日管线：{why}", flush=True)
        if now + dt.timedelta(seconds=30) > deadline:
            return why
        time.sleep(30)


def precheck(event: str) -> int:
    now = dt.datetime.now(ET)
    go = event != "schedule" or (now.weekday() < 5 and EARLIEST <= now.time() <= GATE_END)
    line = f"go={'true' if go else 'false'}"
    print(f"{line}（美东 {now:%a %H:%M}）", flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(line + "\n")
    return 0


def take_once(repo: str, branch: str, out_dir: Path, deadline: dt.datetime) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    why = wait_for_pipeline(repo, deadline)
    now = dt.datetime.now(ET)
    if why:
        (out_dir / "skip.json").write_text(json.dumps(
            {"et": now.strftime("%Y-%m-%d %H:%M"), "et_date": str(now.date()),
             "reason": f"为避免和每日管线同时取数，跳过：{why}"}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[loop] 美东 {now:%H:%M} 跳过：{why}", flush=True)
    else:
        try:
            run(out_dir)
            snap = json.loads((out_dir / "latest.json").read_text(encoding="utf-8"))
            (out_dir / "last_run.txt").write_text(render(snap), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            print(f"[loop] 取数出错：{e!r}", flush=True)
            (out_dir / "last_run.txt").write_text(f"美东 {now:%Y-%m-%d %H:%M} 取数出错：{e!r}", encoding="utf-8")
    publish(out_dir, branch)


def loop(event: str, repo: str, branch: str, out_dir: Path) -> int:
    if event != "schedule":       # 试跑：立刻取一次
        take_once(repo, branch, out_dir, dt.datetime.now(ET) + dt.timedelta(minutes=10))
        return 0
    snap, _, _ = read_branch(branch)
    last = None
    if snap and snap.get("et_date") == str(dt.datetime.now(ET).date()):
        last = dt.datetime.strptime(snap["generated_et"], "%Y-%m-%d %H:%M").replace(tzinfo=ET)
    while True:
        now = dt.datetime.now(ET)
        action, until = plan(now, last)
        print(f"[loop] 美东 {now:%H:%M:%S} → {action}" + (f" 到 {until:%H:%M}" if until else ""), flush=True)
        if action == "done":
            return 0
        if action == "sleep":
            time.sleep(max(5, min((until - now).total_seconds(), 600)))
            continue
        cap = dt.datetime.combine(now.date(), GATE_END, tzinfo=ET)
        take_once(repo, branch, out_dir, min(now + dt.timedelta(minutes=10), cap))
        last = dt.datetime.now(ET)


# ---------------------------------------------------------------- publish：提交到单独的分支

def publish(src: Path, branch: str) -> int:
    files = [f for f in sorted(src.glob("*")) if f.is_file() and f.suffix in (".json", ".txt")]
    if not files:
        print("[publish] 没有要提交的文件")
        return 0
    wt = Path("/tmp/intraday-publish")
    shutil.rmtree(wt, ignore_errors=True)
    _sh("git", "worktree", "prune")
    if _sh("git", "fetch", "-q", "--depth", "1", "origin", branch).returncode == 0:
        r = _sh("git", "worktree", "add", "--detach", str(wt), "FETCH_HEAD")
    else:   # 分支还不存在：建一个只放快照的空分支
        r = _sh("git", "worktree", "add", "--detach", str(wt), "HEAD")
        if r.returncode == 0:
            _sh("git", "checkout", "-q", "--orphan", branch, cwd=wt)
            _sh("git", "rm", "-rfq", ".", cwd=wt)
            (wt / "README.md").write_text("# intraday-data\n\n盘中快照（tools/intraday_snapshot.py 在 main 分支）。"
                                          "只给美股睡前趋势预判读，不参与评分。\n", encoding="utf-8")
    if r.returncode != 0:
        print(f"[publish] 建工作区失败：{r.stderr.strip()[:300]}")
        return 1
    dest = wt / "data" / "intraday"
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copy2(f, dest / f.name)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import privacy_check
    problems = privacy_check.scan([dest / f.name for f in files])
    if problems:
        print("[publish] 隐私检查未通过，不提交：" + "；".join(problems[:5]))
        return 1
    for k, v in (("user.name", "github-actions[bot]"), ("user.email", "41898282+github-actions[bot]@users.noreply.github.com")):
        if not _sh("git", "config", k, cwd=wt).stdout.strip():
            _sh("git", "config", k, v, cwd=wt)
    _sh("git", "add", "-A", ".", cwd=wt)
    if _sh("git", "diff", "--cached", "--quiet", cwd=wt).returncode == 0:
        print("[publish] 没有变化")
        return 0
    _sh("git", "commit", "-qm", f"intraday: {dt.datetime.now(ET):%Y-%m-%d %H:%M} ET", cwd=wt)
    for _ in range(4):
        r = _sh("git", "push", "-q", "origin", f"HEAD:refs/heads/{branch}", cwd=wt)
        if r.returncode == 0:
            print(f"[publish] 已推送到 {branch}")
            return 0
        _sh("git", "fetch", "-q", "--depth", "5", "origin", branch, cwd=wt)
        _sh("git", "rebase", "-q", "FETCH_HEAD", cwd=wt)
        time.sleep(3)
    print(f"[publish] 推送失败：{r.stderr.strip()[:300]}")
    return 1


def read_branch(branch: str) -> tuple[dict | None, dict | None, str]:
    """报告用：从分支读 latest.json 和 skip.json（只读，用 git，不取行情）。"""
    r = _sh("git", "fetch", "-q", "--depth", "1", "origin", branch)
    if r.returncode != 0:
        return None, None, f"读不到 {branch} 分支：{(r.stderr or r.stdout).strip()[:150]}"
    out = []
    for name in ("latest.json", "skip.json"):
        x = _sh("git", "show", f"FETCH_HEAD:data/intraday/{name}")
        try:
            out.append(json.loads(x.stdout) if x.returncode == 0 else None)
        except ValueError:
            out.append(None)
    return out[0], out[1], ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("gate")
    p.add_argument("--event", default="schedule")
    p.add_argument("--repo", required=True)
    p.add_argument("--out", default="/tmp/intraday")
    p = sub.add_parser("run")
    p.add_argument("--out", default=str(ROOT / "data" / "intraday"))
    p = sub.add_parser("precheck")
    p.add_argument("--event", default="schedule")
    p = sub.add_parser("loop")
    p.add_argument("--event", default="schedule")
    p.add_argument("--repo", required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--out", default="/tmp/intraday")
    p = sub.add_parser("publish")
    p.add_argument("--src", required=True)
    p.add_argument("--branch", required=True)
    p = sub.add_parser("show")
    p.add_argument("--branch", default=None, help="从这个分支读（报告用 intraday-data）")
    p.add_argument("--file", default=str(ROOT / "data" / "intraday" / "latest.json"))
    p.add_argument("--max-age", type=int, default=60, help="超过多少分钟算旧（默认 60）")
    a = ap.parse_args(argv)
    if a.cmd == "gate":
        return gate(a.event, a.repo, Path(a.out))
    if a.cmd == "run":
        return run(Path(a.out))
    if a.cmd == "precheck":
        return precheck(a.event)
    if a.cmd == "loop":
        return loop(a.event, a.repo, a.branch, Path(a.out))
    if a.cmd == "publish":
        return publish(Path(a.src), a.branch)
    now = dt.datetime.now(ET)
    if a.branch:
        snap, skip, err = read_branch(a.branch)
        if err:
            print(f"盘中快照不可用（{err}）：盘中数据按原办法上网取，拿不到的写“未获取”。")
            return 0
    else:
        f = Path(a.file)
        snap = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        skip = None
    if snap is None or snap.get("et_date") != str(now.date()):
        why = "今天还没有盘中快照"
        if skip and skip.get("et_date") == str(now.date()):
            why += f"（美东 {skip['et'][11:]}：{skip['reason']}）"
        print(f"【不可用】{why}：本次盘中数据按原办法上网取，拿不到的写“未获取（盘中快照未运行）”并注明上面的原因。")
        return 0
    print(render(snap, now, a.max_age))
    return 0


if __name__ == "__main__":
    sys.exit(main())

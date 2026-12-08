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

用法：
  python tools/intraday_snapshot.py run  [--out data/intraday]          取数，写 latest.json 和 <美东日期>.json
  python tools/intraday_snapshot.py show [--file data/intraday/latest.json] [--max-age 60]
                                                                        打印给报告用的文字版（只读，不联网）
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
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


def day_change(daily, et_date: dt.date) -> dict | None:
    """日线（含今天这根未完成的）→ 今天的现价、前收、涨跌幅、成交量。今天没有这根日线就返回 None。"""
    dates = daily_dates(daily)
    if not dates or dates[-1] != et_date:
        return None
    prev = [i for i, d in enumerate(dates) if d < et_date]
    if not prev:
        return None
    p = float(daily["Close"].iloc[prev[-1]])
    c = float(daily["Close"].iloc[-1])
    v = float(daily["Volume"].iloc[-1]) if "Volume" in daily and daily["Volume"].iloc[-1] == daily["Volume"].iloc[-1] else 0.0
    return {"prev_close": p, "last": c, "pct": (c / p - 1) * 100 if p else None, "volume": v,
            "prev_date": str(dates[prev[-1]])}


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
        rows.append({"item": "10 年美债收益率", "reading": f"{tnx['last']:.3f}%（{(tnx['last'] - tnx['prev_close']) * 100:+.1f}bp{at('^TNX')}）",
                     "verdict": "只列数值"})
    dxy = q.get("DX-Y.NYB")
    if dxy and dxy.get("pct") is not None:
        rows.append({"item": "美元指数", "reading": f"{dxy['last']:.2f}（{dxy['pct']:+.2f}%{at('DX-Y.NYB')}）", "verdict": "只列数值"})
    return rows


# ---------------------------------------------------------------- run

def run(out_dir: Path) -> int:
    now_et = dt.datetime.now(ET)
    et_date = now_et.date()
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
        ch = day_change(d, et_date) if d is not None else None
        if ch is None:
            quotes[s] = {"ok": False, "reason": "没有今天的日线" if d is not None else "下载失败"}
            continue
        m = idf.get(s)
        if m is not None:
            m = to_et_index(m)
            m = m[[x.date() == et_date for x in m.index]]
        if m is not None and not m.empty:
            ch["last"] = float(m["Close"].iloc[-1])
            ch["pct"] = (ch["last"] / ch["prev_close"] - 1) * 100
            ch["last_bar"] = m.index[-1].strftime("%H:%M")
        else:
            ch["last_bar"] = None
        ch["ok"] = True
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
            c = day_change(got[t], et_date) if t in got else None
            if c is None:
                stale.append(t)
            else:
                changes[t] = c
    br = breadth(changes, len(tickers))
    br["missing_sample"] = stale[:15]
    if tickers and br["n_used"] < 0.9 * len(tickers):
        br["warning"] = f"只取到 {br['n_used']}/{len(tickers)} 只成分股的今日数据，宽度读数可信度低"
    snap["breadth"] = br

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
    missing = [OTHERS.get(k, k) for k in OTHERS if not q.get(k, {}).get("ok")]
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--out", default=str(ROOT / "data" / "intraday"))
    p = sub.add_parser("show")
    p.add_argument("--file", default=str(ROOT / "data" / "intraday" / "latest.json"))
    p.add_argument("--max-age", type=int, default=60, help="超过多少分钟算旧（默认 60）")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(Path(a.out))
    f = Path(a.file)
    if not f.exists():
        print("盘中快照不存在：盘中数据按原办法上网取，拿不到的写“未获取”。")
        return 0
    print(render(json.loads(f.read_text(encoding="utf-8")), dt.datetime.now(ET), a.max_age))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""杠杆 ETF 资金流：给"美股周度战略趋势报告"第 6 节准备数据（2026-12-12 起）。

为什么要有它：周报的杠杆 ETF 流向原先只能上网查，当周的数据基本查不到（2026-12-12 的周报写"本周流向未获取"，
只找到 11-20 当周 SOXL 的一条旧新闻）。发行商每天都公布份额，"份额变化 × 净值"就是净流入——和管线算道富 SPDR
资金流是同一个办法（monitor/external.py 的 etf_daily_flows；这里的拆股、并股比例多加了几档，Direxion 常做 1:15、1:20 并股）。

数据来源（发行商官网的公开文件；不用 Yahoo、FRED、Cboe、道富，和每日管线、盘中快照不抢同一个数据源）：
  ProShares  每只基金的净值历史 CSV：日期、净值、份额（千份）、净资产，有多年的完整历史。
             https://accounts.profunds.com/etfdata/ByFund/<代码>-historical_nav.csv
  Direxion   每只基金的每日持仓 CSV：第 3 行是份额；每个持仓行的"市值 ÷ 占净资产比例"都等于净资产（2026-12-12 核对过
             SOXL、SOXS，股票、现金、互换各行算出来一致），净资产 ÷ 份额 = 净值。注意文件标的交易日 T 里装的是 T 的
             前一个交易日收盘的份额和净值（2026-12-12 用 Yahoo 收盘价核对：8 只全部吻合前一交易日收盘，差 0.02%–0.45%；
             和当天收盘差 0.6%–13%），所以按前一个交易日入账；当天收盘的份额要等下一个交易日的文件，周六的周报里
             Direxion 基金通常只到周四。只有当天，没有历史，所以从上线那天起
             每次运行记一次（结果分支上的 data/leveraged/direxion.csv）：近 5 日要攒满 6 个交易日，近 20 日 21 个，
             近 60 日 61 个；攒够之前这几只在对应窗口里标"缺"，不估计。
             https://www.direxion.com/holdings/<代码>.csv

覆盖：纳指 100、标普 500、半导体、罗素 2000、科技行业五组，每组分多头（2 倍、3 倍做多）和空头（2 倍、3 倍做空）。
不含单只股票的杠杆 ETF（发行商多，没有统一的免费份额历史），也不含 1 倍反向基金。

和每日管线完全分开：不改 monitor/、daily.yml、requirements.txt，不读写 main 上的 data/；结果只写到单独的
leveraged-data 分支（定时运行）或 leveraged-test 分支（试跑）。不参与任何评分、风险等级、市场状态和仓位档位；
周报里只作文字解读（设计说明书第 5 节：杠杆多头 ETF 净流入是候选指标，回测前不计分）。
第一期核对（美东 12-07 到 12-18）只看 main 上 daily-data 的运行，这里的运行不算。

用法：
  python tools/leveraged_flows.py run --branch leveraged-data [--out /tmp/leveraged] [--force]
        取数并计算，写 latest.json 和 direxion.csv（先从分支读已有的 Direxion 份额记录再合并）。
        不加 --force 时先只取 TQQQ、SOXL 两个文件：日期和分支上已有的结果相同，就不往下取（写 $GITHUB_OUTPUT changed=false）。
  python tools/leveraged_flows.py publish --src /tmp/leveraged --branch leveraged-data   提交到单独的分支
  python tools/leveraged_flows.py show --branch leveraged-data   报告用：从分支读最新结果，打印文字版（只读，不取数）
  python tools/leveraged_flows.py show --file DIR/latest.json    同上，读本地文件
  python tools/leveraged_flows.py verify --src /tmp/leveraged    试跑用：Direxion 算出的净值、ProShares 的净值和 Yahoo 收盘价对一对
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = "data/leveraged"          # 结果分支上的目录

PROSHARES_URL = "https://accounts.profunds.com/etfdata/ByFund/{t}-historical_nav.csv"
DIREXION_URL = "https://www.direxion.com/holdings/{t}.csv"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

# 代码: (发行商, 组, 杠杆倍数；负数为做空)
FUNDS: dict[str, tuple[str, str, int]] = {
    "TQQQ": ("ProShares", "ndx", 3), "QLD": ("ProShares", "ndx", 2),
    "SQQQ": ("ProShares", "ndx", -3), "QID": ("ProShares", "ndx", -2),
    "UPRO": ("ProShares", "spx", 3), "SSO": ("ProShares", "spx", 2), "SPXL": ("Direxion", "spx", 3),
    "SPXU": ("ProShares", "spx", -3), "SDS": ("ProShares", "spx", -2), "SPXS": ("Direxion", "spx", -3),
    "SOXL": ("Direxion", "semi", 3), "USD": ("ProShares", "semi", 2), "SOXS": ("Direxion", "semi", -3),
    "TNA": ("Direxion", "rut", 3), "URTY": ("ProShares", "rut", 3),
    "TZA": ("Direxion", "rut", -3), "SRTY": ("ProShares", "rut", -3),
    "TECL": ("Direxion", "tech", 3), "ROM": ("ProShares", "tech", 2), "TECS": ("Direxion", "tech", -3),
}
GROUPS = {"ndx": "纳指 100", "spx": "标普 500", "semi": "半导体", "rut": "罗素 2000", "tech": "科技行业"}
SIDES = {"long": "多头", "short": "空头"}
CALENDAR_REF = "TQQQ"                 # 交易日历取它的日期（ProShares 每个交易日都有一行）
GATE_REFS = ("TQQQ", "SOXL")
WINDOWS = ("week", 5, 20, 60)
PCTILE_SINCE = "2016-01-01"           # 历史百分位的起点（和管线 SPY 资金流锚点的取样起点一致）
SPLIT_RATIOS = [2, 3, 4, 5, 6, 8, 10, 15, 20, 25, 40, 50]
DIREXION_COLS = ["ticker", "trade_date", "shares", "net_assets", "nav", "fetched_utc"]


def side_of(t: str) -> str:
    return "long" if FUNDS[t][2] > 0 else "short"


# ---------------------------------------------------------------- 解析

def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False).str.strip(), errors="coerce")


def parse_proshares(text: str) -> pd.DataFrame:
    """ProShares 净值历史 CSV → 按日期升序的 nav、shares（份）、tna（美元）。表头不对就报错，不猜列。"""
    df = pd.read_csv(io.StringIO(text.lstrip("﻿")))
    cols = {str(c).strip(): c for c in df.columns}
    need = ["Date", "NAV", "Shares Outstanding (000)", "Assets Under Management"]
    miss = [c for c in need if c not in cols]
    if miss:
        raise ValueError(f"表头缺 {miss}")
    out = pd.DataFrame({"nav": _num(df[cols["NAV"]]).values,
                        "shares": (_num(df[cols["Shares Outstanding (000)"]]) * 1000).values,
                        "tna": _num(df[cols["Assets Under Management"]]).values},
                       index=pd.to_datetime(df[cols["Date"]].astype(str).str.strip(), format="%m/%d/%Y", errors="coerce"))
    out = out[out.index.notna()].dropna()
    out = out[(out["nav"] > 0) & (out["shares"] > 0) & (out["tna"] > 0)]
    out = out[~out.index.duplicated(keep="first")].sort_index()
    if len(out) < 70:
        raise ValueError(f"只有 {len(out)} 个交易日的数据，不足 70")
    tail = out.tail(20)          # 自洽性：净值 × 份额 ≈ 净资产（份额按千份取整，误差很小）
    if ((tail["nav"] * tail["shares"] / tail["tna"] - 1).abs() > 0.02).any():
        raise ValueError("净值 × 份额 与 净资产对不上")
    out.index.name = "date"
    return out


def parse_direxion(text: str, ticker: str) -> dict:
    """Direxion 每日持仓 CSV → {trade_date, shares, net_assets, nav}。

    第 3 行 "Shares Outstanding:401100060"；持仓表的 MarketValue ÷ (HoldingsPercent / 100) 每一行都等于基金净资产
    （股票、现金、互换各行一致）。取占比绝对值不小于 0.5% 的行，至少 2 行、八成以上互相差不到 0.5%，才采用。
    """
    lines = text.lstrip("﻿").splitlines()
    shares = None
    for ln in lines[:12]:
        m = re.search(r"Shares\s+Outstanding\s*:\s*([\d,\.]+)", ln, re.I)
        if m:
            shares = float(m.group(1).replace(",", ""))
            break
    if not shares or shares <= 0:
        raise ValueError("文件里没有找到份额")
    hi = next((i for i, ln in enumerate(lines) if ln.strip().strip('"').startswith("TradeDate")), None)
    if hi is None:
        raise ValueError("没有找到持仓表头")
    df = pd.read_csv(io.StringIO("\n".join(lines[hi:])))
    df.columns = [str(c).strip() for c in df.columns]
    for c in ("TradeDate", "MarketValue", "HoldingsPercent"):
        if c not in df.columns:
            raise ValueError(f"持仓表缺 {c} 列")
    if "AccountTicker" in df.columns:
        acct = set(df["AccountTicker"].dropna().astype(str).str.strip().str.upper())
        if acct and acct != {ticker.upper()}:
            raise ValueError(f"文件里的基金代码是 {sorted(acct)}，不是 {ticker}")
    raw_td = df["TradeDate"].astype(str).str.strip()
    td = pd.to_datetime(raw_td, format="%m/%d/%Y %I:%M:%S %p", errors="coerce")
    if td.isna().all():
        td = pd.to_datetime(raw_td, errors="coerce")
    dates = sorted(set(td.dropna().dt.date))
    if len(dates) != 1:
        raise ValueError(f"交易日不唯一或读不出：{dates[:3]}")
    mv, pct = _num(df["MarketValue"]), _num(df["HoldingsPercent"])
    ok = mv.notna() & pct.notna() & (pct.abs() >= 0.5) & (mv != 0)
    den = (mv[ok] / (pct[ok] / 100.0))
    den = den[den > 0]
    if len(den) < 2:
        raise ValueError("持仓行太少，算不出净资产")
    med = float(den.median())
    agree = (den / med - 1).abs() <= 0.005
    if agree.mean() < 0.8:
        raise ValueError(f"各持仓行算出的净资产不一致（只有 {agree.sum()}/{len(den)} 行一致）")
    na = float(den[agree].median())
    return {"ticker": ticker, "trade_date": str(dates[0]), "shares": shares, "net_assets": na, "nav": na / shares}


# ---------------------------------------------------------------- 计算

def direxion_data_date(label: pd.Timestamp, cal: pd.DatetimeIndex) -> pd.Timestamp:
    """Direxion 文件标的交易日 → 数据所属的交易日（前一个交易日）。日历还没有那天时按工作日往前推一天。"""
    prev_b = (label - pd.offsets.BDay(1)).normalize()
    if len(cal) and prev_b > cal[-1]:
        return prev_b
    before = cal[cal < label]
    return before[-1] if len(before) else pd.NaT


def daily_flows(df: pd.DataFrame) -> pd.DataFrame:
    """每一行相对上一行的净流入（美元）= (份额 − 上一行份额 × 拆并股比例) × 当行净值；另给按比例还原后的净值涨跌。

    行之间可以隔几天（Direxion 某天没取到），这一行的流入就包含中间那几天。第一行没有结果。
    """
    shares, nav = df["shares"], df["nav"]
    prev = shares.shift(1)
    s_ratio, n_ratio = shares / prev, nav / nav.shift(1)
    factor = pd.Series(1.0, index=df.index)
    for k in SPLIT_RATIOS:
        for f in (float(k), 1.0 / k):                        # f>1 拆股，f<1 并股
            hit = ((s_ratio / f - 1).abs() < 0.08) & ((n_ratio * f - 1).abs() < 0.12)
            factor[hit] = f
    out = pd.DataFrame({"flow": (shares - prev * factor) * nav, "ret": n_ratio * factor, "split": factor != 1.0})
    return out.iloc[1:]


def window_starts(cal: pd.DatetimeIndex, end: pd.Timestamp) -> dict:
    """各窗口的起点 S（窗口 = S 之后到 end 的交易日）。不够长的窗口不给。"""
    cal = cal[cal <= end]
    pos = len(cal) - 1
    out = {}
    monday = (end - pd.Timedelta(days=end.weekday())).normalize()
    before = cal[cal < monday]
    if len(before):
        out["week"] = {"start": before[-1], "days": int((cal > before[-1]).sum()), "first": cal[cal > before[-1]][0]}
    for n in WINDOWS[1:]:
        if pos - n >= 0:
            out[str(n)] = {"start": cal[pos - n], "days": n, "first": cal[pos - n + 1]}
    return out


def fund_window(df: pd.DataFrame, fl: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                cal: pd.DatetimeIndex, max_lag: int = 1) -> dict:
    """一只基金在 (start, end] 的净流入。

    要求有 start 当天或之前的数据；最新数据可以比 end 晚 max_lag 个交易日（Direxion 当天收盘的份额要下一个交易日
    才公布），这时窗口截止到它自己的最新一天，并在 "end" 里写明。
    """
    df = df[df.index <= end]
    if df.empty:
        return {"ok": False, "why": "没有数据"}
    fe = df.index[-1]
    lag = int(((cal > fe) & (cal <= end)).sum())
    if lag > max_lag:
        return {"ok": False, "why": f"数据只到 {fe.date()}"}
    before = df.index[df.index <= start]
    if not len(before):
        return {"ok": False, "why": f"份额记录从 {df.index[0].date()} 起，不够这个窗口"}
    s0 = before[-1]
    if s0 >= fe:
        return {"ok": False, "why": f"数据只到 {fe.date()}，窗口里没有新的记录"}
    part = fl[(fl.index > s0) & (fl.index <= fe)]
    flow = float(part["flow"].sum())
    base = float(df.loc[s0, "tna"])
    return {"ok": True, "flow": flow, "base": base, "pct": flow / base * 100 if base > 0 else None,
            "nav_chg_pct": (float(part["ret"].prod()) - 1) * 100, "approx_start": str(s0.date()) if s0 != start else None,
            "split": bool(part["split"].any()), "end": str(fe.date()) if fe != end else None}


def history_percentiles(frames: dict[str, pd.DataFrame], flows: dict[str, pd.DataFrame], end: pd.Timestamp) -> list[dict]:
    """每组每个方向里有完整历史的 ProShares 基金：近 5 日、20 日净流入占比在 2016 年以来的百分位。"""
    out = []
    for g in GROUPS:
        for side in SIDES:
            tks = [t for t in FUNDS if FUNDS[t][1] == g and side_of(t) == side and FUNDS[t][0] == "ProShares" and t in frames]
            if not tks:
                continue
            idx = None
            for t in tks:
                idx = frames[t].index if idx is None else idx.intersection(frames[t].index)
            idx = idx[idx <= end]
            if len(idx) < 300 or idx[-1] != end:
                continue
            flow = sum(flows[t]["flow"].reindex(idx).fillna(0.0) for t in tks)
            tna = sum(frames[t]["tna"].reindex(idx) for t in tks)
            for n in (5, 20):
                val = flow.rolling(n).sum() / tna.shift(n) * 100
                hist = val[val.index >= pd.Timestamp(PCTILE_SINCE)].dropna()
                if len(hist) < 250:
                    continue
                cur = float(hist.iloc[-1])
                out.append({"group": g, "side": side, "funds": tks, "window": n, "value_pct": cur,
                            "pctile": float(((hist < cur).sum() + 0.5 * (hist == cur).sum()) / len(hist) * 100), "since": str(hist.index[0].date()), "n": int(len(hist))})
    return out


def compute(prosh: dict[str, pd.DataFrame], direx: pd.DataFrame, errors: list[str]) -> dict:
    """ProShares 的净值历史 + Direxion 的份额记录 → 各组、各基金、各窗口的净流入。"""
    if not prosh:
        raise RuntimeError("ProShares 的文件一个都没取到，没有交易日历，无法计算")
    cal_src = prosh.get(CALENDAR_REF)
    cal = cal_src.index if cal_src is not None else pd.DatetimeIndex(sorted(set().union(*[f.index for f in prosh.values()])))
    frames: dict[str, pd.DataFrame] = dict(prosh)
    if direx is not None and not direx.empty:
        for t, g in direx.groupby("ticker"):
            d = g.copy()
            d.index = pd.DatetimeIndex([direxion_data_date(pd.Timestamp(x), cal) for x in d["trade_date"]])
            d = d[d.index.notna()]
            d = d[~d.index.duplicated(keep="last")].sort_index()
            frames[t] = pd.DataFrame({"nav": d["nav"].astype(float), "shares": d["shares"].astype(float),
                                      "tna": d["net_assets"].astype(float)})
    # 截止日：至少八成取到的 ProShares 基金都有数据的最新一天（个别文件更新慢时不拖累全部；慢的那几只在窗口里标"缺"）
    lasts = sorted((f.index[-1] for f in prosh.values()), reverse=True)
    end = lasts[max(0, -(-len(lasts) * 8 // 10) - 1)]
    notes = []
    if lasts[0] > end:
        notes.append(f"部分 ProShares 基金已有 {lasts[0].date()} 的数据，多数还没有，统一截至 {end.date()}")
    lag = [t for t, f in prosh.items() if f.index[-1] < end]
    if lag:
        notes.append(f"{'、'.join(lag)} 的 ProShares 文件没有更新到 {end.date()}：晚一个交易日的截至它自己的最新一天，更晚的标“缺”")
    dlast = [frames[t].index[-1] for t in frames if FUNDS[t][0] == "Direxion" and len(frames[t])]
    if dlast and max(dlast) > end:
        notes.append(f"Direxion 已有 {max(dlast).date()} 的份额，ProShares 还没发布那天的净值，统一截至 {end.date()}")
    elif dlast and max(dlast) < end:
        notes.append(f"Direxion 基金截至 {max(dlast).date()}：它当天收盘的份额要下一个交易日的文件才公布，"
                     f"所以比 ProShares（截至 {end.date()}）少最后一个交易日；分组合计把两者加在一起")
    wins = window_starts(cal, end)
    flows = {t: daily_flows(f) for t, f in frames.items() if len(f) >= 2}

    funds = {}
    for t, (issuer, g, lev) in FUNDS.items():
        f = frames.get(t)
        rec = {"issuer": issuer, "group": g, "side": side_of(t), "lev": lev, "windows": {}}
        if f is None:
            rec["error"] = "没有取到" if issuer == "ProShares" else "还没有份额记录"
            rec["windows"] = {k: {"ok": False, "why": rec["error"]} for k in wins}
            funds[t] = rec
            continue
        f = f[f.index <= end]
        fl = flows.get(t, pd.DataFrame(columns=["flow", "ret", "split"]))
        if not f.empty:
            rec.update(date=str(f.index[-1].date()), nav=float(f["nav"].iloc[-1]), aum_bn=float(f["tna"].iloc[-1]) / 1e9,
                       first_date=str(f.index[0].date()))
        for k, w in wins.items():
            rec["windows"][k] = fund_window(f, fl, w["start"], end, cal)
        funds[t] = rec

    groups = []
    for g, gname in GROUPS.items():
        for side, sname in SIDES.items():
            tks = [t for t in FUNDS if FUNDS[t][1] == g and side_of(t) == side]
            recent = {str(d.date()) for d in cal[cal <= end][-2:]}      # 截止日和前一个交易日
            cur = [funds[t]["aum_bn"] for t in tks if funds[t].get("date") in recent]
            row = {"group": g, "side": side, "name": f"{gname} {sname}", "funds": tks,
                   "aum_bn": sum(cur) if cur else None,
                   "windows": {}}
            for k in wins:
                inc = [t for t in tks if funds[t]["windows"].get(k, {}).get("ok")]
                flow = sum(funds[t]["windows"][k]["flow"] for t in inc)
                base = sum(funds[t]["windows"][k]["base"] for t in inc)
                row["windows"][k] = {
                    "flow_bn": flow / 1e9 if inc else None, "pct": flow / base * 100 if inc and base > 0 else None,
                    "included": inc, "missing": [t for t in tks if t not in inc],
                    "approx": [t for t in inc if funds[t]["windows"][k].get("approx_start")]}
            groups.append(row)

    totals = {}
    for side in SIDES:
        totals[side] = {}
        for k in wins:
            inc = [t for t in FUNDS if side_of(t) == side and funds[t]["windows"].get(k, {}).get("ok")]
            totals[side][k] = {"flow_bn": sum(funds[t]["windows"][k]["flow"] for t in inc) / 1e9 if inc else None,
                               "included": inc, "missing": [t for t in FUNDS if side_of(t) == side and t not in inc]}
    totals["net"] = {k: (None if totals["long"][k]["flow_bn"] is None or totals["short"][k]["flow_bn"] is None
                         else totals["long"][k]["flow_bn"] - totals["short"][k]["flow_bn"]) for k in wins}

    return {
        "end_date": str(end.date()),
        "windows": {k: {"start": str(w["start"].date()), "first": str(w["first"].date()), "days": w["days"]} for k, w in wins.items()},
        "groups": groups, "totals": totals, "funds": funds,
        "percentiles": history_percentiles(prosh, flows, end),
        "notes": notes, "errors": errors,
    }


# ---------------------------------------------------------------- 取数

def _get_text(url: str, timeout: int = 60, retries: int = 3) -> str:
    import requests
    last = None
    for i in range(retries):
        try:
            r = requests.get(url, headers=UA, timeout=timeout)
            if r.status_code == 200 and r.text.strip():
                return r.text
            last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:120]
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"下载失败（{last}）")


def fetch_one(t: str, now_utc: str) -> tuple[str, object]:
    issuer = FUNDS[t][0]
    if issuer == "ProShares":
        return "p", parse_proshares(_get_text(PROSHARES_URL.format(t=t)))
    rec = parse_direxion(_get_text(DIREXION_URL.format(t=t)), t)
    rec["fetched_utc"] = now_utc
    return "d", rec


def _sh(*args, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=cwd or ROOT, capture_output=True, text=True)


def read_branch_file(branch: str, name: str) -> str | None:
    if _sh("git", "fetch", "-q", "--depth", "1", "origin", branch).returncode != 0:
        return None
    r = _sh("git", "show", f"FETCH_HEAD:{DATA_DIR}/{name}")
    return r.stdout if r.returncode == 0 else None


def merge_direxion(old_csv: str | None, new: list[dict]) -> pd.DataFrame:
    old = pd.read_csv(io.StringIO(old_csv)) if old_csv else pd.DataFrame(columns=DIREXION_COLS)
    df = pd.concat([old[DIREXION_COLS] if not old.empty else old, pd.DataFrame(new, columns=DIREXION_COLS)], ignore_index=True)
    df = df.dropna(subset=["ticker", "trade_date", "shares", "nav"])
    df = df.drop_duplicates(["ticker", "trade_date"], keep="last").sort_values(["ticker", "trade_date"])
    return df.reset_index(drop=True)


def _output(**kv):
    lines = [f"{k}={v}" for k, v in kv.items()]
    print("\n".join(lines), flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def run(out_dir: Path, branch: str, force: bool) -> int:
    now = dt.datetime.now(dt.timezone.utc)
    now_utc = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    prev_latest = None
    txt = read_branch_file(branch, "latest.json")
    if txt:
        try:
            prev_latest = json.loads(txt)
        except ValueError:
            prev_latest = None
    got_p: dict[str, pd.DataFrame] = {}
    got_d: list[dict] = []
    errors: list[str] = []

    def take(t):
        try:
            kind, obj = fetch_one(t, now_utc)
            if kind == "p":
                got_p[t] = obj
            else:
                got_d.append(obj)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}（{FUNDS[t][0]}）：{str(e)[:120]}")
        time.sleep(0.5)

    for t in GATE_REFS:
        take(t)
    refs = {"TQQQ": str(got_p["TQQQ"].index[-1].date()) if "TQQQ" in got_p else None,
            "SOXL": next((d["trade_date"] for d in got_d if d["ticker"] == "SOXL"), None)}
    if not force and prev_latest and prev_latest.get("refs") == refs and all(refs.values()):
        print(f"[run] TQQQ（{refs['TQQQ']}）和 SOXL（{refs['SOXL']}）的文件和 {branch} 上已有的一样，没有新数据，不往下取")
        _output(changed="false")
        return 0
    for t in FUNDS:
        if t not in GATE_REFS:
            take(t)

    direx = merge_direxion(read_branch_file(branch, "direxion.csv"), got_d)
    try:
        res = compute(got_p, direx, errors)
    except Exception as e:  # noqa: BLE001
        print(f"[run] 计算失败：{e}；已取到的错误：{errors}")
        _output(changed="false")
        return 1
    now_et = now.astimezone(ET)
    res = {"kind": "leveraged_etf_flows", "version": 1, "generated_utc": now_utc,
           "generated_et": now_et.strftime("%Y-%m-%d %H:%M"), "refs": refs,
           "source": "ProShares 净值历史 CSV、Direxion 每日持仓 CSV（发行商官网），经 GitHub Actions 取数",
           "direxion_first": {t: str(g["trade_date"].min()) for t, g in direx.groupby("ticker")} if not direx.empty else {},
           **res}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "latest.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / f"{res['end_date']}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    direx.to_csv(out_dir / "direxion.csv", index=False)
    print(render(res), flush=True)
    _output(changed="true")
    return 0


# ---------------------------------------------------------------- 提交到单独的分支

def publish(src: Path, branch: str) -> int:
    files = [f for f in sorted(src.glob("*")) if f.is_file() and f.suffix in (".json", ".csv")]
    if not files:
        print("[publish] 没有要提交的文件")
        return 0
    wt = Path("/tmp/leveraged-publish")
    shutil.rmtree(wt, ignore_errors=True)
    _sh("git", "worktree", "prune")
    if _sh("git", "fetch", "-q", "--depth", "1", "origin", branch).returncode == 0:
        r = _sh("git", "worktree", "add", "--detach", str(wt), "FETCH_HEAD")
    else:   # 分支还不存在：建一个只放结果的空分支
        r = _sh("git", "worktree", "add", "--detach", str(wt), "HEAD")
        if r.returncode == 0:
            _sh("git", "checkout", "-q", "--orphan", branch, cwd=wt)
            _sh("git", "rm", "-rfq", ".", cwd=wt)
            (wt / "README.md").write_text(f"# {branch}\n\n杠杆 ETF 资金流（tools/leveraged_flows.py 在 main 分支）。"
                                          "只给美股周度战略趋势报告读，不参与评分。\n", encoding="utf-8")
    if r.returncode != 0:
        print(f"[publish] 建工作区失败：{r.stderr.strip()[:300]}")
        return 1
    dest = wt / DATA_DIR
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
    _sh("git", "commit", "-qm", f"leveraged: {dt.datetime.now(ET):%Y-%m-%d %H:%M} ET", cwd=wt)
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


# ---------------------------------------------------------------- 文字版

WLABEL = {"week": "本周", "5": "5 日", "20": "20 日", "60": "60 日"}
WEEKDAY = "一二三四五六日"


def _f(x, nd=2, sign=True):
    if x is None:
        return "—"
    return f"{x:+,.{nd}f}" if sign else f"{x:,.{nd}f}"


def render(r: dict, now_et: dt.datetime | None = None) -> str:
    L = []
    end = dt.date.fromisoformat(r["end_date"])
    L.append("== 杠杆 ETF 资金流（ProShares、Direxion 官网公布的每日份额 × 净值；不计分，只作文字解读）==")
    L.append(f"数据截至美东 {end}（周{WEEKDAY[end.weekday()]}）；取数时间 美东 {r['generated_et']}（GitHub Actions）")
    w = r["windows"]
    if "week" in w:
        L.append(f"本周 = {w['week']['first'][5:]} 至 {r['end_date'][5:]}（{w['week']['days']} 个交易日）；"
                 f"近 5 / 20 / 60 日 = 截至 {r['end_date'][5:]} 的最近 5 / 20 / 60 个交易日")
    keys = [k for k in ("week", "5", "20", "60") if k in w]
    L.append("分组净流入（十亿美元；括号内为占窗口起点净资产的 %；“缺”= 该窗口里这只基金还没有足够的份额记录）：")
    for g in r["groups"]:
        cells = []
        for k in keys:
            c = g["windows"][k]
            s = f"{WLABEL[k]} {_f(c['flow_bn'])}（{_f(c['pct'], 1)}%）"
            if c["missing"] and c["included"]:
                s += f"［缺 {'、'.join(c['missing'])}］"
            short = [t for t in c["included"] if r["funds"][t]["windows"][k].get("end")]
            if short:
                s += f"［{'、'.join(short)} 截至 {r['funds'][short[0]]['windows'][k]['end'][5:]}］"
            elif not c["included"]:
                s = f"{WLABEL[k]} 缺"
            cells.append(s)
        L.append(f"  {g['name']}（{'、'.join(g['funds'])}；净资产 {_f(g['aum_bn'], 1, False)}）：" + "　".join(cells))
    t = r["totals"]
    for side, name in (("long", "多头合计"), ("short", "空头合计")):
        L.append(f"  {name}：" + "　".join(f"{WLABEL[k]} {_f(t[side][k]['flow_bn'])}"
                                         + (f"［缺 {len(t[side][k]['missing'])} 只］" if t[side][k]["missing"] else "") for k in keys))
    L.append("  多头减空头：" + "　".join(f"{WLABEL[k]} {_f(t['net'][k])}" for k in keys)
             + "（正数 = 资金净流向做多杠杆）")
    k0 = "week" if "week" in w else (keys[0] if keys else None)
    if k0:
        cells = []
        for tk, f in r["funds"].items():
            c = f["windows"].get(k0, {})
            if c.get("ok"):
                cells.append(f"{tk} {_f(c['flow'] / 1e9)} / {_f(c['pct'], 1)}% / {_f(c['nav_chg_pct'], 1)}%"
                             + (f"（截至 {c['end'][5:]}）" if c.get("end") else "")
                             + ("（含拆并股，已还原）" if c.get("split") else ""))
            else:
                cells.append(f"{tk} 缺（{c.get('why') or f.get('error') or '无数据'}）")
        L.append(f"各基金{WLABEL[k0]}（净流入 十亿美元 / 占比 / 净值涨跌）：" + "；".join(cells))
    if r.get("percentiles"):
        L.append(f"历史位置（只用有完整历史的 ProShares 基金，{PCTILE_SINCE[:4]} 年以来；第 90 以上 = 历史上少见的大幅流入，第 10 以下 = 少见的大幅流出）：")
        for p in r["percentiles"]:
            L.append(f"  {GROUPS[p['group']]} {SIDES[p['side']]}（{'、'.join(p['funds'])}）近 {p['window']} 日 {_f(p['value_pct'], 1)}%，"
                     f"第 {p['pctile']:.0f} 百分位")
    dfirst = r.get("direxion_first") or {}
    if dfirst:
        L.append("Direxion 只公布当天的文件（里面是前一个交易日收盘的份额），系统从下面的文件日期起逐日记录"
                 "（近 5 日要 6 个交易日的记录，20 日要 21 个，60 日要 61 个）："
                 + "、".join(f"{t} {d}" for t, d in sorted(dfirst.items())))
    for n in r.get("notes") or []:
        L.append(f"注：{n}")
    if r.get("errors"):
        L.append("没取到：" + "；".join(r["errors"]))
    L.append("读法：杠杆 ETF 的资金常常逆着走势——价格大跌时多头流入多半是散户用杠杆抄底，继续下跌时可能被迫止损、放大波动；"
             "价格上涨时多头流出多是获利了结。空头基金流入代表对冲或做空需求上升。这些只作文字解读，不进入分数。")
    return "\n".join(L)


def read_branch(branch: str) -> tuple[dict | None, str]:
    r = _sh("git", "fetch", "-q", "--depth", "1", "origin", branch)
    if r.returncode != 0:
        return None, f"读不到 {branch} 分支：{(r.stderr or r.stdout).strip()[:150]}"
    x = _sh("git", "show", f"FETCH_HEAD:{DATA_DIR}/latest.json")
    if x.returncode != 0:
        return None, f"{branch} 分支上没有 {DATA_DIR}/latest.json"
    try:
        return json.loads(x.stdout), ""
    except ValueError as e:
        return None, f"latest.json 读不了：{e}"


def show(r: dict | None, err: str, now_et: dt.datetime) -> str:
    if r is None:
        return f"【不可用】杠杆 ETF 资金流快照不可用（{err}）：杠杆 ETF 按原办法上网查，拿不到的写“未获取”并注明原因。"
    end = dt.date.fromisoformat(r["end_date"])
    monday = now_et.date() - dt.timedelta(days=now_et.weekday())     # 周六、周日运行时就是刚结束这一周的周一
    if end < monday:
        return (f"【不可用】杠杆 ETF 资金流快照只到美东 {end}（最近一次取数 美东 {r.get('generated_et')}），不是本周的数据："
                f"杠杆 ETF 按原办法上网查，拿不到的写“未获取（快照只到 {end}）”。")
    text = render(r, now_et)
    friday = monday + dt.timedelta(days=4)
    if now_et.weekday() >= 5 and end < friday:
        text += f"\n注：数据截至周{WEEKDAY[end.weekday()]}——取数时 ProShares 还没发布之后的净值文件；之后的流向不在这里。"
    return text


# ---------------------------------------------------------------- 试跑核对（只在推送到测试分支时运行）

def verify(src: Path) -> int:
    """Direxion 算出的净值、ProShares 文件的净值，和 Yahoo 收盘价对一对：看日期口径（文件日期是不是当天收盘）。"""
    import yfinance as yf
    r = json.loads((src / "latest.json").read_text(encoding="utf-8"))
    direx = pd.read_csv(src / "direxion.csv")
    tks = list(FUNDS)
    px = yf.download(tks, period="1mo", interval="1d", auto_adjust=False, progress=False, group_by="ticker", threads=False)
    print("代码  发行商     文件日期     文件净值   当天收盘   前一交易日收盘   与当天差%   与前一天差%")
    for t in tks:
        try:
            c = px[t]["Close"].dropna()
        except Exception:  # noqa: BLE001
            print(f"{t:5s} 没有 Yahoo 收盘价")
            continue
        if FUNDS[t][0] == "Direxion":
            rows = direx[direx["ticker"] == t]
            if rows.empty:
                continue
            d, nav = rows["trade_date"].iloc[-1], float(rows["nav"].iloc[-1])
        else:
            f = r["funds"][t]
            d, nav = f.get("date"), f.get("nav")
        if not d or nav is None:
            continue
        ts = pd.Timestamp(d)
        idx = c.index.tz_localize(None) if c.index.tz is not None else c.index
        c.index = idx
        same = float(c.loc[ts]) if ts in c.index else None
        prior = c[c.index < ts]
        pv = float(prior.iloc[-1]) if len(prior) else None
        def diff(x):
            return f"{(nav / x - 1) * 100:+.2f}" if x else "—"
        print(f"{t:5s} {FUNDS[t][0]:10s} {d}  {nav:9.3f}  {same if same is not None else float('nan'):9.3f}  "
              f"{pv if pv is not None else float('nan'):12.3f}      {diff(same):>7s}     {diff(pv):>7s}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--branch", required=True, help="结果分支（读已有的 Direxion 份额记录、判断有没有新数据）")
    p.add_argument("--out", default="/tmp/leveraged")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("publish")
    p.add_argument("--src", required=True)
    p.add_argument("--branch", required=True)
    p = sub.add_parser("show")
    p.add_argument("--branch", default=None, help="从这个分支读（报告用 leveraged-data）")
    p.add_argument("--file", default=None)
    p = sub.add_parser("verify")
    p.add_argument("--src", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(Path(a.out), a.branch, a.force)
    if a.cmd == "publish":
        return publish(Path(a.src), a.branch)
    if a.cmd == "verify":
        return verify(Path(a.src))
    now = dt.datetime.now(ET)
    if a.branch:
        r, err = read_branch(a.branch)
    else:
        f = Path(a.file or "/tmp/leveraged/latest.json")
        r, err = (json.loads(f.read_text(encoding="utf-8")), "") if f.exists() else (None, f"没有文件 {f}")
    print(show(r, err, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())

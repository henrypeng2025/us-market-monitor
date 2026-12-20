"""观察数据：只记录、不计分（设计说明书第 12 节"回测候选"，2026-12-06 定）。

日元   Yahoo JPY=X（美元兑日元）日线。记录 5 个交易日、21 个交易日（约 1 个月）的涨跌幅，
       并换算成日元自身的升值幅度。美元兑日元下跌 = 日元升值；2024 年 8 月的套息交易平仓，
       开头就是日元几天内急升。
CFTC   金融期货持仓报告（Traders in Financial Futures，仅期货）里，资管机构在 E-mini 标普 500
       期货上的净多头占未平仓合约的比例。每周一次：报告日是周二，通常周五公布。

两项都不进评分规则（monitor/rules.py），不改任何锚点和权重；采集失败只记提示，不影响本次运行是否完整
（采集日志的来源名以"观察"开头，不在 run.CORE_PREFIXES 里）。第三期回测检验后，样本外确有改进才考虑计分。
"""
from __future__ import annotations

import datetime as dt
import time

import pandas as pd
import requests

from .sources import UA, FetchLog

JPY_TICKER = "JPY=X"
JPY_LABEL = "观察 美元兑日元（Yahoo JPY=X）"
CFTC_LABEL = "观察 CFTC 资管机构标普 500 期货持仓（TFF）"
CFTC_DATASET = "https://publicreporting.cftc.gov/resource/gpe5-46if.json"   # TFF，仅期货
CFTC_CODE = "13874A"                                                          # E-MINI S&P 500 - CME
CFTC_NAME = "E-MINI S&P 500 - CHICAGO MERCANTILE EXCHANGE"
CFTC_STALE_DAYS = 11      # 报告日（周二）到 cutoff 超过这么多天，说明这周的报告还没取到
JPY_STALE_DAYS = 4

NOTE = ("观察数据，只记录、不计分；第三期回测检验后才决定是否纳入评分（设计说明书第 12 节）。"
        "日元：美元兑日元下跌即日元升值，yen_chg_* 为正表示日元升值。"
        "CFTC：资管机构净多头 ÷ 未平仓合约，报告日为周二，通常周五公布。")


# ---------------- 日元 ----------------

def jpy_summary(close: pd.Series) -> dict | None:
    """close：美元兑日元收盘价（日期索引）。不足 22 个交易日返回 None。"""
    s = pd.to_numeric(close, errors="coerce").dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if len(s) < 22:
        return None
    last = float(s.iloc[-1])
    p5, p21 = float(s.iloc[-6]), float(s.iloc[-22])
    return {
        "usd_jpy": round(last, 3),
        "data_date": str(pd.Timestamp(s.index[-1]).date()),
        "usdjpy_chg_5d_pct": round((last / p5 - 1) * 100, 2),
        "usdjpy_chg_21d_pct": round((last / p21 - 1) * 100, 2),
        # 日元升值幅度：日元兑美元（1/usdjpy）的变化
        "yen_chg_5d_pct": round((p5 / last - 1) * 100, 2),
        "yen_chg_21d_pct": round((p21 / last - 1) * 100, 2),
        "source": "Yahoo JPY=X",
    }


def fetch_jpy(log: FetchLog, cutoff: dt.date) -> dict | None:
    import yfinance as yf

    for attempt in range(2):
        try:
            df = yf.download(JPY_TICKER, period="6mo", interval="1d", auto_adjust=False,
                             progress=False, threads=False)
            if df is None or df.empty:
                raise RuntimeError("empty")
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            close = df["Close"].dropna()
            close.index = pd.to_datetime(close.index).tz_localize(None)
            close = close[close.index <= pd.Timestamp(cutoff)]
            out = jpy_summary(close)
            if out is None:
                raise RuntimeError(f"only {len(close)} rows")
            age = (cutoff - dt.date.fromisoformat(out["data_date"])).days
            out["stale"] = age > JPY_STALE_DAYS
            log.add(JPY_LABEL, True, f"{out['usd_jpy']}" + ("，数据偏旧" if out["stale"] else ""), out["data_date"])
            return out
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(3)
    log.add(JPY_LABEL, False, repr(err))
    return None


# ---------------- CFTC ----------------

def _pick(keys: list[str], *need: str, avoid: tuple = ()) -> str | None:
    """在字段名里找同时含有 need 各词、且不含 avoid 各词的那个（字段名按 CFTC 公开数据的命名，大小写不敏感）。"""
    for k in keys:
        lk = k.lower()
        if all(n in lk for n in need) and not any(a in lk for a in avoid):
            return k
    return None


def cftc_frame(rows: list[dict]) -> tuple[pd.DataFrame, dict]:
    """把 CFTC 返回的记录整理成按报告日排序的表：date, long, short, oi。同时返回所用字段名。"""
    if not rows:
        raise ValueError("no rows")
    keys = sorted({k for r in rows for k in r})
    skip = ("pct", "change", "spread", "old", "other", "traders", "conc")
    f = {
        "date": _pick(keys, "report_date") or _pick(keys, "as_of_date"),
        "long": _pick(keys, "asset_mgr", "long", avoid=skip),
        "short": _pick(keys, "asset_mgr", "short", avoid=skip),
        "oi": _pick(keys, "open_interest", avoid=skip),
    }
    missing = [k for k, v in f.items() if v is None]
    if missing:
        raise ValueError(f"fields not found: {missing}; have {keys[:40]}")
    df = pd.DataFrame({
        "date": pd.to_datetime([str(r.get(f["date"], ""))[:10] for r in rows], errors="coerce"),
        "long": pd.to_numeric([r.get(f["long"]) for r in rows], errors="coerce"),
        "short": pd.to_numeric([r.get(f["short"]) for r in rows], errors="coerce"),
        "oi": pd.to_numeric([r.get(f["oi"]) for r in rows], errors="coerce"),
    }).dropna()
    df = df[df["oi"] > 0].drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    if df.empty:
        raise ValueError("no usable rows")
    return df, f


def cftc_summary(rows: list[dict]) -> dict:
    """4 周变化和 3 年分位都按日期取窗口，不按报告份数：CFTC 从 2026-12-16 起每周发两次（持仓日期周日、周二），
    按份数数会把"4 周"变成 2 周、"3 年"变成 1 年半。3 年分位用每周最后一份，免得改版后的半周数据权重翻倍。"""
    df, fields = cftc_frame(rows)
    pct = pd.Series(((df["long"] - df["short"]) / df["oi"] * 100).values, index=df["date"])
    last = df.iloc[-1]
    last_d = pct.index[-1]
    earlier = pct[pct.index <= last_d - pd.Timedelta(days=28)]
    chg = round(float(pct.iloc[-1] - earlier.iloc[-1]), 2) if len(earlier) else None
    window = pct[pct.index > last_d - pd.Timedelta(days=3 * 365)]
    weekly = window.groupby(window.index.to_period("W-SAT")).last()   # 每周最后一份
    rank = float((weekly <= pct.iloc[-1]).mean() * 100)
    span_days = (window.index[-1] - window.index[0]).days
    return {
        "data_date": str(last["date"].date()),
        "net_long_pct_oi": round(float(pct.iloc[-1]), 2),
        "net_long_contracts": int(last["long"] - last["short"]),
        "open_interest": int(last["oi"]),
        "chg_4w_pct_points": chg,
        "chg_4w_from": str(earlier.index[-1].date()) if len(earlier) else None,
        "pct_rank_3y": round(rank, 1) if span_days >= 364 else None,
        "weeks_in_window": int(len(weekly)),
        "contract": CFTC_NAME,
        "source": "CFTC TFF（仅期货）",
        "fields": fields,
    }


def _cftc_rows() -> list[dict]:
    """先按合约代码、报告日倒序取近 200 周；字段名对不上（HTTP 400）时退回不排序、按名称取全部再本地排序。"""
    queries = [
        {"$where": f"cftc_contract_market_code='{CFTC_CODE}'", "$order": "report_date_as_yyyy_mm_dd DESC",
         "$limit": "200"},
        {"$where": f"cftc_contract_market_code='{CFTC_CODE}'", "$limit": "5000"},
        {"$where": f"market_and_exchange_names='{CFTC_NAME}'", "$limit": "5000"},
    ]
    last_err = None
    for q in queries:
        try:
            r = requests.get(CFTC_DATASET, params=q, headers=UA, timeout=40)
            if r.status_code != 200:
                last_err = RuntimeError(f"HTTP {r.status_code}: {r.text[:120]}")
                continue
            rows = r.json()
            if rows:
                return rows
            last_err = RuntimeError("0 rows")
        except Exception as e:  # noqa: BLE001
            last_err = e
        time.sleep(2)
    raise RuntimeError(repr(last_err))


def fetch_cftc(log: FetchLog, cutoff: dt.date) -> dict | None:
    try:
        out = cftc_summary(_cftc_rows())
        age = (cutoff - dt.date.fromisoformat(out["data_date"])).days
        out["stale"] = age > CFTC_STALE_DAYS
        log.add(CFTC_LABEL, True,
                f"净多头占未平仓 {out['net_long_pct_oi']}%" + ("，本周报告还没取到" if out["stale"] else ""),
                out["data_date"])
        return out
    except Exception as e:  # noqa: BLE001
        log.add(CFTC_LABEL, False, repr(e))
        return None


def build(log: FetchLog, cutoff: dt.date) -> dict:
    """采集两项观察数据，写进 latest.json 的 observations 字段。任何一项失败都只留 None。"""
    return {"note": NOTE, "jpy": fetch_jpy(log, cutoff), "cftc_asset_mgr_spx": fetch_cftc(log, cutoff)}

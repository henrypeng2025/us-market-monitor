"""数据采集：FRED、Cboe 波动率指数、Yahoo 日线（指数、ETF、标普 500 成分股）。

每个函数返回 pandas Series（索引为日期）或 DataFrame，并记录来源与错误，绝不用估计值补缺。
"""
from __future__ import annotations

import io
import os
import time

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

FRED_SERIES = {
    # 代码: (说明, 频率)
    "BAMLH0A0HYM2": ("ICE BofA 高收益 OAS", "daily"),
    "BAMLC0A0CM": ("ICE BofA 投资级 OAS", "daily"),
    "BAA10Y": ("Moody's Baa 减 10 年国债", "daily"),
    "DFII10": ("10 年 TIPS 实际利率", "daily"),
    "DGS2": ("2 年国债收益率", "daily"),
    "T10Y3M": ("10 年减 3 个月国债利差", "daily"),
    "SOFR": ("SOFR", "daily"),
    "IORB": ("准备金利率 IORB", "daily"),
    "RRPONTSYD": ("隔夜逆回购（十亿美元）", "daily"),
    "DTWEXBGS": ("广义美元指数", "weekly"),  # 日度数据，但每周一才发布上周数据，按周频判断时效
    "STLFSI4": ("圣路易斯联储金融压力指数", "weekly"),
    "NFCI": ("芝加哥联储金融条件指数", "weekly"),
    "WALCL": ("美联储总资产（百万美元）", "weekly"),
    "WTREGEN": ("财政部一般账户（百万美元）", "weekly"),
    "ICSA": ("首次申领失业金", "weekly"),
    "SAHMREALTIME": ("实时 Sahm 规则", "monthly"),
}

CBOE_SERIES = {
    "VIX": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
    "VIX3M": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX3M_History.csv",
    "VVIX": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VVIX_History.csv",
    "SKEW": "https://cdn.cboe.com/api/global/us_indices/daily_prices/SKEW_History.csv",
}

INDEX_TICKERS = ["^GSPC", "^NDX", "^MOVE", "RSP", "SPY", "QQQ", "IWM", "IEF", "HYG", "KRE", "XLY", "XLP"]
SECTOR_SPDRS = ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
SP500_LIST_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"


class FetchLog:
    def __init__(self):
        self.entries: list[dict] = []

    def add(self, source: str, ok: bool, detail: str = "", last_date: str | None = None):
        self.entries.append({"source": source, "ok": ok, "detail": detail[:300], "last_date": last_date})
        print(f"[fetch] {source}: {'OK' if ok else 'FAIL'} {last_date or ''} {detail[:200]}", flush=True)


def _get(url: str, timeout: int = 60, retries: int = 3, headers: dict | None = None) -> requests.Response:
    last_exc = None
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=headers or UA, timeout=timeout)
            if r.status_code == 200:
                return r
            last_exc = RuntimeError(f"HTTP {r.status_code}")
        except Exception as e:  # noqa: BLE001
            last_exc = e
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"GET failed after {retries} tries: {last_exc!r}")


def fetch_fred(series_id: str, log: FetchLog, start: str = "2015-01-01") -> pd.Series | None:
    """优先用 FRED API（需环境变量 FRED_API_KEY），否则用公开 CSV 下载。"""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key and os.environ.get("GITHUB_ACTIONS") == "true":
        # GitHub Actions 访问不了 fred.stlouisfed.org 网站，只能走 API，没有密钥就直接跳过
        log.add(f"FRED {series_id}", False, "缺少 FRED_API_KEY，未采集")
        return None
    try:
        if key:
            url = ("https://api.stlouisfed.org/fred/series/observations"
                   f"?series_id={series_id}&api_key={key}&file_type=json&observation_start={start}")
            r = _get(url, timeout=60)
            obs = r.json()["observations"]
            s = pd.Series({pd.Timestamp(o["date"]): o["value"] for o in obs})
        else:
            url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start}"
            r = _get(url, timeout=90)
            df = pd.read_csv(io.StringIO(r.text))
            date_col = df.columns[0]
            s = pd.Series(df.iloc[:, 1].values, index=pd.to_datetime(df[date_col]))
        s = pd.to_numeric(s.replace(".", pd.NA), errors="coerce").dropna().sort_index()
        s.name = series_id
        if s.empty:
            raise RuntimeError("empty series")
        log.add(f"FRED {series_id}", True, "api" if key else "csv", str(s.index[-1].date()))
        return s
    except Exception as e:  # noqa: BLE001
        log.add(f"FRED {series_id}", False, repr(e))
        return None


def fetch_cboe(name: str, log: FetchLog) -> pd.Series | None:
    try:
        r = _get(CBOE_SERIES[name], timeout=60)
        df = pd.read_csv(io.StringIO(r.text))
        df.columns = [c.strip().upper() for c in df.columns]
        col = "CLOSE" if "CLOSE" in df.columns else df.columns[-1]
        s = pd.Series(pd.to_numeric(df[col], errors="coerce").values,
                      index=pd.to_datetime(df["DATE"], format="%m/%d/%Y")).dropna().sort_index()
        s = s[~s.index.duplicated(keep="last")]
        s.name = name
        log.add(f"Cboe {name}", True, "", str(s.index[-1].date()))
        return s
    except Exception as e:  # noqa: BLE001
        log.add(f"Cboe {name}", False, repr(e))
        return None


def fetch_sp500_list(log: FetchLog) -> list[str]:
    try:
        r = _get(SP500_LIST_URL, timeout=60)
        df = pd.read_csv(io.StringIO(r.text))
        tickers = [str(t).strip().replace(".", "-") for t in df["Symbol"].dropna()]
        log.add("标普 500 成分股名单", True, f"{len(tickers)} 只")
        return tickers
    except Exception as e:  # noqa: BLE001
        log.add("标普 500 成分股名单", False, repr(e))
        return []


RETRY_MAX = 60   # 缺失或落后的代码不超过这么多时才逐个重试


def fetch_yahoo(tickers: list[str], log: FetchLog, period: str = "3y", label: str = "Yahoo",
                strict: bool = False, ref_date: pd.Timestamp | None = None) -> dict[str, pd.DataFrame]:
    """返回 {ticker: DataFrame[Open, High, Low, Close, Volume]}，未复权收盘价用于指数，ETF/个股用复权价。

    批量下载偶尔会静默丢掉个别代码（例如 yfinance 缓存的 "database is locked"），
    所以批量后对缺失代码逐个单线程重试。strict=True 时缺任何一个即记为失败；
    否则缺失超过 2% 记为失败。缺失代码一律写入日志。

    Yahoo 还会给出"有数据但不是最新"的日线：2026-12-04 美东 20:22 和 12-07 20:14 两次，指数有当天的日线，
    ETF 和成分股却停在前一个交易日；2026-12-16 06:47 反过来，成分股是新的，指数停在前一天。
    所以再按参考日期（ref_date，最近一个已收盘的交易日；没给就用这一批里最新的日期）找出最后一根
    落后的代码，数量不多时逐个重试，取到更新的才替换。参考日期之后的日线（当天未收盘的那根）不算数。日志里的日期是这一批里最多代码所在的那一天，
    落后的代码单独写明，不再用最新的那个日期把落后的掩盖掉。"""
    import yfinance as yf

    out: dict[str, pd.DataFrame] = {}
    chunk = 100
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        for attempt in range(2):
            try:
                df = yf.download(part, period=period, auto_adjust=True, progress=False,
                                 group_by="ticker", threads=True)
                break
            except Exception as e:  # noqa: BLE001
                df = None
                print(f"[fetch] yahoo chunk {i} attempt {attempt} failed: {e!r}", flush=True)
                time.sleep(5)
        if df is None or df.empty:
            continue
        for t in part:
            try:
                sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(how="all")
                sub = sub[sub["Close"].notna()]
                if len(sub):
                    sub.index = pd.to_datetime(sub.index).tz_localize(None)
                    out[t] = sub[["Open", "High", "Low", "Close", "Volume"]].astype(float)
            except Exception:  # noqa: BLE001
                pass
    def _take(t, sub):
        sub = sub.dropna(how="all")
        sub = sub[sub["Close"].notna()]
        if len(sub):
            sub.index = pd.to_datetime(sub.index).tz_localize(None)
            if t in out and sub.index[-1] <= out[t].index[-1]:
                return          # 重试拿到的不比已有的新，保留已有的
            out[t] = sub[["Open", "High", "Low", "Close", "Volume"]].astype(float)

    def _ref():
        if ref_date is not None:
            return pd.Timestamp(ref_date)
        return max((d.index[-1] for d in out.values()), default=None)

    def _last(t):                # 参考日期及之前的最后一根；盘中运行时当天未收盘的那根不算
        idx = out[t].index
        idx = idx if ref is None else idx[idx <= ref]
        return idx[-1] if len(idx) else pd.Timestamp.min

    def _lagging(ref):
        return [] if ref is None else [t for t in tickers if t in out and _last(t) < ref]

    ref = _ref()
    missing0 = [t for t in tickers if t not in out]
    lagging0 = _lagging(ref)
    retry = missing0 + lagging0
    if 0 < len(retry) <= RETRY_MAX:
        msg = []
        if missing0:
            msg.append(f"缺 {len(missing0)} 个 {missing0[:10]}")
        if lagging0:
            msg.append(f"{len(lagging0)} 个最后一根早于 {ref.date()} {lagging0[:10]}")
        print(f"[fetch] {label} 批量{'，'.join(msg)}，逐个重试", flush=True)
        for t in retry:
            for attempt in range(3 if t in missing0 else 2):
                try:
                    df = yf.download(t, period=period, auto_adjust=True, progress=False, threads=False)
                    if df is not None and not df.empty:
                        if isinstance(df.columns, pd.MultiIndex):
                            df.columns = df.columns.get_level_values(0)
                        _take(t, df)
                except Exception as e:  # noqa: BLE001
                    print(f"[fetch] yahoo {t} attempt {attempt} failed: {e!r}", flush=True)
                if t in out and (ref is None or _last(t) >= ref):
                    break
                time.sleep(3)

    missing = [t for t in tickers if t not in out]
    ok = (not missing) if strict else (len(out) >= 0.98 * len(tickers))
    lagging = _lagging(ref)
    lasts = pd.Series([d.index[-1] for d in out.values()])
    common = lasts.mode().max() if len(lasts) else None      # 最多代码所在的日期
    detail = f"{len(out)}/{len(tickers)} 成功" + (f"，缺 {missing[:10]}" if missing else "")
    if lagging:
        detail += f"；{len(lagging)} 个最后一根早于 {ref.date()}：{lagging[:10]}"
    log.add(label, ok, detail, str(common.date()) if common is not None else None)
    return out

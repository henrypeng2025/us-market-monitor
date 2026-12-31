"""回测用的历史数据：免费来源的长历史，每条数据按"公布日期"入账。

做法：把每个序列的索引从"数据所属日期"换成"能用上的日期"（公布日期）。管线的 compute(data, asof) 只取
索引不晚于 asof 的数据，所以喂进去的永远是当时已经公布的数。三种来源的公布日期：

1. 首次公布值（ALFRED，FRED API 的 output_type=4）：每个数据点第一次公布的数值和公布日期。用于会被修订的
   序列（NFCI、STLFSI4、首次申领、实时 Sahm）。ALFRED 开始存档之前的老数据没有首次公布记录，改用下面的固定滞后。
2. 固定滞后：按发布惯例取保守值，例如日度利率和利差次一个工作日才公布。
3. 当天就有：收盘价、Cboe 指数、AAII（调查当天公布）。

原始数据只存在本地缓存（backtest/.cache/，不进仓库）。所有下载失败都记日志，不用估计值补缺。
"""
from __future__ import annotations

import io
import json
import os
import pickle
import time
from pathlib import Path

import pandas as pd

from monitor import external, sources
from monitor.rules import ETF_FLOWS

CACHE = Path(__file__).resolve().parent / ".cache"
BDAY = pd.offsets.BDay(1)

# FRED 序列的公布滞后。kind: "bday" 次 n 个工作日；"days" 加 n 个自然日；"month" 数据所属月份 1 日之后 n 个自然日
# first_release=True 的先取 ALFRED 首次公布值；max_gap 是"首次公布日期距数据日期"的合理上限，超过视为
# ALFRED 存档之前的数据，改用固定滞后。
FRED_TIMING = {
    "BAMLH0A0HYM2": {"lag": ("bday", 1)},
    "BAMLC0A0CM": {"lag": ("bday", 1)},
    "BAA10Y": {"lag": ("bday", 1)},
    "DFII10": {"lag": ("bday", 1)},
    "DGS2": {"lag": ("bday", 1)},
    "T10Y3M": {"lag": ("bday", 1)},
    "SOFR": {"lag": ("bday", 1)},
    "IORB": {"lag": ("days", 0)},              # 利率事先公布
    "RRPONTSYD": {"lag": ("days", 0)},         # 当天 13:15 公布
    "DTWEXBGS": {"lag": ("days", 7)},          # H.10 每周一公布上一周的数据，取最长的 7 天
    "WALCL": {"lag": ("days", 2)},             # 周三数据，周四收盘后公布，按周五可用
    "WTREGEN": {"lag": ("days", 2)},
    "STLFSI4": {"lag": ("days", 6), "first_release": True, "max_gap": 14},   # 周五数据，下周四公布
    "NFCI": {"lag": ("days", 5), "first_release": True, "max_gap": 14},      # 周五数据，下周三公布，每周整体重估
    "ICSA": {"lag": ("days", 5), "first_release": True, "max_gap": 14},      # 周六结束的一周，下周四公布
    "SAHMREALTIME": {"lag": ("month", 40), "first_release": True, "max_gap": 50},  # 失业率次月第一个周五公布
    "DTB3": {"lag": ("bday", 1)},              # 3 个月国库券，只用于模拟现金收益
}
# 第 3 次运行另外要用的序列：代理版（第 12.1 节末）和两项候选数据
EXTRA_FRED = {
    "DFF": {"lag": ("bday", 1)},               # 联邦基金实际利率（日），代理 SOFR
    "DFEDTAR": {"lag": ("days", 0)},           # 联邦基金目标利率（到 2008-12-15），代理 IORB
    "IOER": {"lag": ("days", 0)},              # 超额准备金利率（2008-10 到 2021-07），代理 IORB
    "DTWEXM": {"lag": ("days", 7)},            # 主要货币美元指数（已停更），代理广义美元指数
    "REAINTRATREARAT10Y": {"lag": ("month", 45)},   # 克利夫兰联储 10 年期实际利率（月），代理 TIPS
    "DGS7": {"lag": ("bday", 1)},              # 7 年、10 年国债收益率：推算中期国债回报，代理 IEF
    "DGS10": {"lag": ("bday", 1)},
    "DEXJPUS": {"lag": ("days", 7)},           # 美元兑日元（H.10，每周一公布上一周），候选数据
}
# ICE BofA 系列在 FRED 上从 2026-04 起只保留近 3 年；更早的历史用它被截短之前的存档版本补
ICE_SERIES = ("BAMLH0A0HYM2", "BAMLC0A0CM")
ICE_VINTAGE = "2026-03-02"

YAHOO_TICKERS = sorted(set(sources.INDEX_TICKERS + sources.SECTOR_SPDRS))
CBOE = ("VIX", "VIX3M", "SKEW")
PCR_ARCHIVE = "https://cdn.cboe.com/resources/options/volume_and_call_put_ratios/equitypc.csv"
PCR_LIVE_START = "2019-10-01"


def _apply_lag(index: pd.DatetimeIndex, lag: tuple[str, int]) -> pd.DatetimeIndex:
    kind, n = lag
    if kind == "bday":
        return index + pd.offsets.BDay(n)
    if kind == "days":
        return index + pd.Timedelta(days=n)
    if kind == "month":
        return index.to_period("M").to_timestamp() + pd.Timedelta(days=n)   # 所属月份的 1 日加 n 天
    raise ValueError(kind)


def availability_series(values: pd.Series, lag: tuple[str, int], first: pd.DataFrame | None = None,
                        max_gap: int | None = None) -> tuple[pd.Series, dict]:
    """把按数据日期索引的序列换成按"能用上的日期"索引。

    values: 最新数值（数据日期索引）。first: ALFRED 首次公布 DataFrame[value, published]（数据日期索引）。
    返回 (按可用日期索引的序列, 统计)。同一可用日期有多个数据点时保留数据日期最晚的那个。
    """
    stats = {"first_release": 0, "fixed_lag": 0}
    out_val, out_idx = [], []
    fallback_idx = _apply_lag(values.index, lag)
    fb = dict(zip(values.index, fallback_idx))
    use_first = {}
    if first is not None and len(first):
        for d, row in first.iterrows():
            gap = (row["published"] - d).days
            if max_gap is None or 0 <= gap <= max_gap:
                use_first[d] = (row["published"], float(row["value"]))
    for d, v in values.items():
        if d in use_first:
            pub, fv = use_first[d]
            out_idx.append(pub)
            out_val.append(fv)
            stats["first_release"] += 1
        else:
            out_idx.append(fb[d])
            out_val.append(float(v))
            stats["fixed_lag"] += 1
    s = pd.Series(out_val, index=pd.DatetimeIndex(out_idx))
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s, stats


# ------------------------------------------------------------------ FRED / ALFRED
KEY_FILE = Path(__file__).resolve().parent.parent / "fred_key.txt"   # 只在用户电脑上用：可选，不进仓库


def fred_key() -> str:
    """FRED 密钥：GitHub 上来自仓库密钥；用户电脑上可以放在 fred_key.txt（不放也能跑）。从不打印。"""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key and KEY_FILE.exists():
        words = KEY_FILE.read_text(encoding="utf-8-sig", errors="ignore").split()
        key = words[0] if words else ""
    return key


def _fred_api(params: dict) -> list[dict]:
    key = fred_key()
    if not key:
        raise RuntimeError("缺少 FRED_API_KEY")
    q = "&".join(f"{k}={v}" for k, v in params.items())
    url = f"https://api.stlouisfed.org/fred/series/observations?{q}&api_key={key}&file_type=json"
    for attempt in range(4):
        r = sources.requests.get(url, timeout=120)
        if r.status_code == 200:
            return r.json()["observations"]
        if r.status_code == 429:
            time.sleep(20)
            continue
        if r.status_code == 400:
            raise RuntimeError(f"HTTP 400：{r.text[:200]}")
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"FRED API 失败：HTTP {r.status_code}")


def _obs_series(obs: list[dict]) -> pd.Series:
    s = pd.Series({pd.Timestamp(o["date"]): o["value"] for o in obs})
    return pd.to_numeric(s.replace(".", pd.NA), errors="coerce").dropna().sort_index()


def _fred_csv(sid: str) -> pd.Series:
    """没有 FRED 密钥时的公开 CSV 下载（只有最新数值，没有首次公布值）。GitHub Actions 上访问不了。"""
    r = sources._get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd=1985-01-01", timeout=30, retries=2)
    df = pd.read_csv(io.StringIO(r.text))
    s = pd.Series(df.iloc[:, 1].values, index=pd.to_datetime(df.iloc[:, 0]))
    return pd.to_numeric(s.replace(".", pd.NA), errors="coerce").dropna().sort_index()


def fetch_fred_history(sid: str, log: sources.FetchLog) -> tuple[pd.Series | None, dict]:
    spec = FRED_TIMING.get(sid) or EXTRA_FRED[sid]
    info = {"series": sid}
    if not fred_key():
        try:
            latest = _fred_csv(sid)
            s, st = availability_series(latest, spec["lag"])
            info.update(st, first_date=str(latest.index[0].date()), mode="csv")
            log.add(f"FRED {sid}", True, json.dumps(info, ensure_ascii=False), str(latest.index[-1].date()))
            return s, info
        except Exception as e:  # noqa: BLE001
            log.add(f"FRED {sid}", False, repr(e))
            info["error"] = repr(e)[:200]
            return None, info
    try:
        latest = _obs_series(_fred_api({"series_id": sid, "observation_start": "1985-01-01"}))
        if sid in ICE_SERIES:
            try:
                old = _obs_series(_fred_api({"series_id": sid, "observation_start": "1985-01-01",
                                             "realtime_start": ICE_VINTAGE, "realtime_end": ICE_VINTAGE}))
                old = old[old.index < latest.index[0]] if len(latest) else old
                info["vintage_rows"] = int(len(old))
                latest = pd.concat([old, latest]).sort_index()
                latest = latest[~latest.index.duplicated(keep="last")]
            except Exception as e:  # noqa: BLE001
                info["vintage_error"] = repr(e)[:200]
        first = None
        if spec.get("first_release"):
            try:
                obs = _fred_api({"series_id": sid, "observation_start": "1985-01-01", "output_type": 4,
                                 "realtime_start": "1776-07-04", "realtime_end": "9999-12-31"})
                rows = [(pd.Timestamp(o["date"]), o["value"], pd.Timestamp(o["realtime_start"])) for o in obs]
                first = pd.DataFrame(rows, columns=["date", "value", "published"]).set_index("date")
                first["value"] = pd.to_numeric(first["value"].replace(".", pd.NA), errors="coerce")
                first = first.dropna()
                first = first[~first.index.duplicated(keep="first")]
            except Exception as e:  # noqa: BLE001
                info["first_release_error"] = repr(e)[:200]
        s, st = availability_series(latest, spec["lag"], first, spec.get("max_gap"))
        info.update(st)
        info["first_date"] = str(latest.index[0].date())
        log.add(f"FRED {sid}", True, json.dumps(info, ensure_ascii=False), str(latest.index[-1].date()))
        return s, info
    except Exception as e:  # noqa: BLE001
        log.add(f"FRED {sid}", False, repr(e))
        info["error"] = repr(e)[:200]
        return None, info


# ------------------------------------------------------------------ 认沽/认购比：2006–2019 存档 + 之后的每日统计
def fetch_pcr_history(log: sources.FetchLog) -> pd.Series | None:
    parts = []
    try:
        r = sources._get(PCR_ARCHIVE, timeout=90)
        lines = r.text.splitlines()
        start = next(i for i, l in enumerate(lines) if l.upper().startswith("DATE"))
        df = pd.read_csv(io.StringIO("\n".join(lines[start:])))
        df.columns = [c.strip().upper() for c in df.columns]
        col = next(c for c in df.columns if "P/C" in c or "RATIO" in c)
        a = pd.Series(pd.to_numeric(df[col], errors="coerce").values,
                      index=pd.to_datetime(df["DATE"], errors="coerce")).dropna()
        a = a[(a > 0.1) & (a < 3)]
        a = a[~a.index.isna()].sort_index()
        parts.append(a)
        log.add("Cboe 认沽/认购比存档", True, f"{len(a)} 天", str(a.index[-1].date()))
    except Exception as e:  # noqa: BLE001
        log.add("Cboe 认沽/认购比存档", False, repr(e))
    live = external.fetch_cboe_pcr(log, pd.Timestamp(PCR_LIVE_START).date())
    if live is not None:
        parts.append(live)
    if not parts:
        return None
    s = pd.concat(parts).sort_index()
    return s[~s.index.duplicated(keep="last")]


# ------------------------------------------------------------------ 道富 ETF 全部历史（不截断）
def fetch_etf_history(log: sources.FetchLog) -> dict[str, pd.DataFrame]:
    funds = sorted({t for g in ETF_FLOWS["groups"].values() for t in g} | set(ETF_FLOWS["score_basket"]))
    out = {}
    for tk in funds:
        try:
            r = sources._get(external.SSGA_NAVHIST.format(tk.lower()), timeout=90, retries=3)
            df = external.parse_ssga_navhist(r.content)
            df = df.copy()
            df.index = df.index + BDAY          # 份额和净值次一个工作日才公布
            out[tk] = df
        except Exception as e:  # noqa: BLE001
            log.add(f"道富 {tk}", False, repr(e)[:200])
    if out:
        firsts = {t: str((df.index[0] - BDAY).date()) for t, df in out.items()}
        log.add("道富 ETF 净值与份额（全部历史）", True, f"{len(out)}/{len(funds)}；起始 {json.dumps(firsts)}",
                str(max(df.index[-1] for df in out.values()).date()))
    return out


def fetch_shiller_history(log: sources.FetchLog) -> pd.DataFrame | None:
    df = external.fetch_shiller(log)
    if df is None:
        return None
    df = df.copy()
    df.index = _apply_lag(df.index, ("month", 36))   # 当月数据次月初才有，取所属月份 1 日之后 36 天
    return df


# ------------------------------------------------------------------ 汇总
def collect(refresh: bool = False, pcr: bool = True, cache_name: str = "raw.pkl") -> tuple[dict, sources.FetchLog]:
    """下载全部历史（有缓存就用缓存）。返回原始数据字典和采集日志。pcr=False 时不抓认沽/认购比（由 Norgate 提供）。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    pkl = CACHE / cache_name
    if pkl.exists() and not refresh:
        with pkl.open("rb") as f:
            raw = pickle.load(f)
        log = sources.FetchLog()
        log.entries = raw.pop("_log")
        print(f"[data] 使用缓存 {pkl}（{raw['_created']}）", flush=True)
        return raw, log
    log = sources.FetchLog()
    raw: dict = {"fred": {}, "fred_info": {}}
    csv_fail = 0
    for sid in FRED_TIMING:
        if not fred_key() and csv_fail >= 2:
            # 没有密钥、公开下载连续失败两次：FRED 网站在拦程序下载，后面的也会失败，直接跳过，免得每项等好几分钟
            raw["fred_info"][sid] = {"series": sid, "error": "FRED 网站拦截公开下载，已跳过（放 fred_key.txt 后重跑）"}
            log.add(f"FRED {sid}", False, "跳过：公开下载被拦截")
            continue
        s, info = fetch_fred_history(sid, log)
        raw["fred_info"][sid] = info
        if s is not None:
            raw["fred"][sid] = s
            csv_fail = 0
        elif info.get("mode") is None and not fred_key():
            csv_fail += 1
        time.sleep(0.6)
    if not fred_key() and csv_fail >= 2:
        print("[data] FRED 网站拦截了公开下载，FRED 的数据这次缺失。放 fred_key.txt 后重跑就有了。", flush=True)
    raw["cboe"] = {n: sources.fetch_cboe(n, log) for n in CBOE}
    prices = sources.fetch_yahoo(YAHOO_TICKERS, log, period="max", label="Yahoo 指数与 ETF（全部历史）")
    raw["prices"] = {t: df[df.index >= "1984-01-01"] for t, df in prices.items()}
    raw["aaii"] = external.fetch_aaii(log)
    raw["pcr"] = fetch_pcr_history(log) if pcr else None
    raw["cape"] = fetch_shiller_history(log)
    raw["margin"] = external.load_finra_margin(log)
    raw["etf"] = fetch_etf_history(log)
    raw["_created"] = pd.Timestamp.now("UTC").strftime("%Y-%m-%d %H:%M UTC")
    with pkl.open("wb") as f:
        pickle.dump({**raw, "_log": log.entries}, f)
    return raw, log


def fetch_cftc_history(log: sources.FetchLog) -> pd.DataFrame | None:
    """CFTC 金融期货持仓（TFF，仅期货）里资管机构在 E-mini 标普 500 上的持仓，全部历史：date、long、short、oi。
    占比怎么算、按哪天入账在 cftc.py。"""
    from monitor import observe
    try:
        r = sources._get(observe.CFTC_DATASET + "?" + "&".join(
            [f"$where=cftc_contract_market_code='{observe.CFTC_CODE}'", "$limit=50000"]), timeout=90)
        df, _f = observe.cftc_frame(r.json())
        log.add("CFTC 资管机构持仓（全部历史）", True, f"{len(df)} 份报告", str(df["date"].iloc[-1].date()))
        return df
    except Exception as e:  # noqa: BLE001
        log.add("CFTC 资管机构持仓（全部历史）", False, repr(e)[:200])
        return None


def fetch_yahoo_close(ticker: str, log: sources.FetchLog) -> pd.Series | None:
    """单只基金的复权收盘价全部历史（代理用）。"""
    try:
        got = sources.fetch_yahoo([ticker], log, period="max", label=f"Yahoo {ticker}（全部历史）")
        df = got.get(ticker)
        return None if df is None else df["Close"].dropna()
    except Exception as e:  # noqa: BLE001
        log.add(f"Yahoo {ticker}", False, repr(e)[:200])
        return None


def spx_long(log: sources.FetchLog, refresh: bool = False, cache_name: str = "spx_long.pkl"):
    """第八组的长期基础概率用：标普 500 收盘的全部历史（Yahoo ^GSPC，不截到 1984 年）。拿不到返回 None。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    pkl = CACHE / cache_name
    if pkl.exists() and not refresh:
        with pkl.open("rb") as f:
            return pickle.load(f)
    try:
        got = sources.fetch_yahoo(["^GSPC"], log, period="max", label="Yahoo ^GSPC（全部历史，第八组基础概率用）")
        s = got["^GSPC"]["Close"].dropna() if "^GSPC" in got else None
    except Exception:  # noqa: BLE001
        s = None
    if s is not None and len(s):
        with pkl.open("wb") as f:
            pickle.dump(s, f)
    return s


def collect_extra(log: sources.FetchLog, refresh: bool = False, cache_name: str = "raw_extra.pkl") -> dict:
    """第 3 次运行另外要的免费数据：代理版用的 FRED 序列和高收益债基金，两项候选数据的长历史。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    pkl = CACHE / cache_name
    if pkl.exists() and not refresh:
        with pkl.open("rb") as f:
            ex = pickle.load(f)
        entries = ex.pop("_log", [])
        if not isinstance(ex.get("cftc"), pd.DataFrame):      # 第 9 次运行前的缓存只存了旧占比，新算法要整张周表
            sub = sources.FetchLog()
            ex["cftc"] = fetch_cftc_history(sub)
            entries = [e for e in entries if not e["source"].startswith("CFTC")] + sub.entries
            if ex["cftc"] is not None:
                with pkl.open("wb") as f:
                    pickle.dump({**ex, "_log": entries}, f)
        log.entries += entries
        return ex
    sub = sources.FetchLog()
    ex = {"fred": {}, "fred_info": {}}
    for sid in EXTRA_FRED:
        s, info = fetch_fred_history(sid, sub)
        ex["fred_info"][sid] = info
        if s is not None:
            ex["fred"][sid] = s
        time.sleep(0.6)
    ex["VWEHX"] = fetch_yahoo_close("VWEHX", sub)
    ex["cftc"] = fetch_cftc_history(sub)
    ex["_created"] = pd.Timestamp.now("UTC").strftime("%Y-%m-%d %H:%M UTC")
    with pkl.open("wb") as f:
        pickle.dump({**ex, "_log": sub.entries}, f)
    log.entries += sub.entries
    return ex

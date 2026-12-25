"""第二批数据源：AAII 情绪、Cboe 认沽/认购比、Shiller CAPE、FactSet Earnings Insight（2026-12-04 接入）。

这些原先由报告运行时上网补取，2026-12-04 起改由管线直接采集。
- Cboe 与 FactSet 每次只能按日期逐个下载，所以把解析结果缓存在 data/cache/，每次只补新的日期。
- 解析失败或数值超出合理范围时记为缺失，不估计、不沿用旧值。
"""
from __future__ import annotations

import datetime as dt
import io
import math
import re
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from .sources import UA, FetchLog, _get

CACHE = Path(__file__).resolve().parent.parent / "data" / "cache"
ET = ZoneInfo("America/New_York")

AAII_URL = "https://www.aaii.com/files/surveys/sentiment.xls"
AAII_PAGE = "https://www.aaii.com/sentimentsurvey/sent_results"
# 2026-12-18 美东晚上起，同一地址返回的内容 pandas 认不出是 Excel（"Excel file format cannot be determined"）；
# 12-20 再查，地址又能下载到 Excel，但文件停在 2026-09-10（Last-Modified 同一天），不再更新。
# 所以历史仍从 Excel 取，最近约 20 周从 AAII 结果网页的表格补上（网页没有年份，按顺序推算）。
# 网页上的日期是调查截止的周三，Excel 用的是公布的周四：同一周的数值相同（12-16 网页 = 12-17 Excel，看空 40.2%），
# 所以网页日期加 1 天对齐 Excel，指标的数据日期口径不变。
AAII_HEADERS = {**UA, "Accept": "application/vnd.ms-excel,application/octet-stream,*/*;q=0.8",
                "Referer": "https://www.aaii.com/sentimentsurvey", "Accept-Language": "en-US,en;q=0.9"}
AAII_PAGE_HEADERS = {**UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}
AAII_PAGE_SHIFT = pd.Timedelta(days=1)


def _excel_engine(r: requests.Response) -> str:
    """按文件开头判断：OLE2（老 .xls）用 xlrd，ZIP（.xlsx）用 openpyxl；其他内容（多半是网页）直接报出来。"""
    head = r.content[:8]
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "xlrd"
    if head.startswith(b"PK"):
        return "openpyxl"
    snippet = re.sub(r"\s+", " ", r.content[:120].decode("utf-8", "replace")).strip()
    raise ValueError(f"返回的不是 Excel 文件：HTTP {r.status_code}，{r.headers.get('Content-Type', '?')}，"
                     f"{len(r.content)} 字节，开头：{snippet[:80]!r}")
SHILLER_PAGE = "https://shillerdata.com/"
CBOE_OPT_URL = "https://cdn.cboe.com/data/us/options/market_statistics/daily/{d}_daily_options"
FACTSET_URL = ("https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/"
               "Earnings%20Insight/EarningsInsight_{d:%m%d%y}.pdf")


def _today_et() -> dt.date:
    return dt.datetime.now(ET).date()


def _read_misses(path: Path) -> set[str]:
    return set(path.read_text().split()) if path.exists() else set()


# ---------------------------------------------------------------- AAII
def _aaii_clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    total = df.sum(axis=1)
    return df[(total > 98) & (total < 102)]


def _aaii_excel() -> pd.DataFrame:
    r = _get(AAII_URL, timeout=90, headers=AAII_HEADERS)
    raw = pd.read_excel(io.BytesIO(r.content), sheet_name="SENTIMENT", header=None, engine=_excel_engine(r))
    head = raw.iloc[:8].astype(str)
    if not (head[1].str.contains("Bullish").any() and head[3].str.contains("Bearish").any()):
        raise ValueError("表头不是预期的 Bullish / Neutral / Bearish 结构")
    dates = pd.to_datetime(raw[0], errors="coerce", format="mixed")     # 这一列混着表头文字和日期，逐格解析
    body = raw[dates.notna()].copy()
    body.index = dates[dates.notna()]
    return _aaii_clean(pd.DataFrame({
        "bull": pd.to_numeric(body[1], errors="coerce") * 100,
        "neutral": pd.to_numeric(body[2], errors="coerce") * 100,
        "bear": pd.to_numeric(body[3], errors="coerce") * 100,
    }))


_AAII_ROW = re.compile(
    r"<tr[^>]*>\s*<td[^>]*>\s*([A-Z][a-z]{2,8})\.?\s+(\d{1,2})\s*</td>"
    r"\s*<td[^>]*>\s*([\d.]+)\s*%\s*</td>\s*<td[^>]*>\s*([\d.]+)\s*%\s*</td>\s*<td[^>]*>\s*([\d.]+)\s*%\s*</td>",
    re.S)


def parse_aaii_page(html: str, today: dt.date) -> pd.DataFrame:
    """解析结果网页的"Reported Date / Bullish / Neutral / Bearish"表（新的在上），返回对齐到 Excel 日期（周四）的数据。

    网页只写月和日：第一行取不晚于今天的最近一个该月日，往下每行必须正好早 7 天，否则视为格式变了、整张表不用。
    """
    rows = _AAII_ROW.findall(html)
    if not rows:
        raise ValueError("网页里没找到 Reported Date / Bullish / Neutral / Bearish 表")
    out, prev = [], None
    for mon, day, bull, neu, bear in rows:
        month = dt.datetime.strptime(mon[:3], "%b").month
        if prev is None:
            year = today.year
            d = dt.date(year, month, int(day))
            if d > today:
                d = dt.date(year - 1, month, int(day))
            if (today - d).days > 21:
                raise ValueError(f"网页最新一行是 {d}，离今天 {today} 超过 3 周，可能不是最新的表")
        else:
            want = prev - dt.timedelta(days=7)
            d = dt.date(want.year, month, int(day))
            if d != want:
                raise ValueError(f"网页日期不连续：{prev} 下一行是 {mon} {day}（应为 {want}）")
        out.append((pd.Timestamp(d) + AAII_PAGE_SHIFT, float(bull), float(neu), float(bear)))
        prev = d
    df = pd.DataFrame(out, columns=["date", "bull", "neutral", "bear"]).set_index("date")
    return _aaii_clean(df)


def _aaii_page() -> pd.DataFrame:
    r = _get(AAII_PAGE, timeout=60, headers=AAII_PAGE_HEADERS)
    return parse_aaii_page(r.text, _today_et())


def merge_aaii(hist: pd.DataFrame | None, page: pd.DataFrame | None) -> tuple[pd.DataFrame, str]:
    """Excel 历史为主；网页上比 Excel 新的周补在后面。重叠的周比一下（网页四舍五入到 0.1%），差得多就在日志里写明。"""
    parts = []
    if hist is not None and len(hist):
        parts.append(f"Excel 到 {hist.index[-1].date()}（{len(hist)} 周）")
    if page is None or not len(page):
        return hist, "；".join(parts)
    if hist is None or not len(hist):
        return page, f"只有网页 {len(page)} 周（{page.index[0].date()} 至 {page.index[-1].date()}）"
    both = hist.index.intersection(page.index)
    if len(both):
        diff = (hist.loc[both] - page.loc[both]).abs().max().max()
        parts.append(f"与网页重叠 {len(both)} 周，最大差 {diff:.2f} 个百分点" + ("（偏大，请核对）" if diff > 0.2 else ""))
    newer = page[page.index > hist.index[-1]]
    if len(newer):
        parts.append(f"网页补 {len(newer)} 周到 {newer.index[-1].date()}")
    return pd.concat([hist, newer]).sort_index(), "；".join(parts)


def fetch_aaii(log: FetchLog) -> pd.DataFrame | None:
    """AAII 每周情绪调查：返回以调查日期（公布的周四）为索引的 bull、neutral、bear（单位：%）。"""
    hist = page = None
    errors = []
    try:
        hist = _aaii_excel()
    except Exception as e:  # noqa: BLE001
        errors.append(f"Excel：{e!r}")
    try:
        page = _aaii_page()
    except Exception as e:  # noqa: BLE001
        errors.append(f"网页：{e!r}")
    df, detail = merge_aaii(hist, page)
    if df is None or not len(df):
        log.add("AAII 情绪调查", False, "；".join(errors))
        return None
    log.add("AAII 情绪调查", True, "；".join([detail] + errors), str(df.index[-1].date()))
    return df


# ---------------------------------------------------------------- Shiller CAPE
def _shiller_date(v) -> pd.Timestamp | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or not 1800 < f < 2200:
        return None
    s = f"{f:.2f}"
    year, month = int(s[:4]), int(s[5:7])
    if not 1 <= month <= 12:
        return None
    return pd.Timestamp(year=year, month=month, day=1)


def fetch_shiller(log: FetchLog) -> pd.DataFrame | None:
    """Shiller 月度数据：cape（CAPE）和 price（表内当月标普价格，CAPE 的分子）。

    下载链接从 shillerdata.com 首页读取（旧的固定地址已停止更新）。price 用来把月度 CAPE 按当日收盘折算。"""
    try:
        page = _get(SHILLER_PAGE, timeout=60).text
        links = re.findall(r'((?:https?:)?//img1\.wsimg\.com/blobby/go/[^"\'\s]+?/ie_data\.xls[^"\'\s]*)', page)
        if not links:
            raise ValueError("首页里没找到 ie_data.xls 的链接")
        url = links[0] if links[0].startswith("http") else "https:" + links[0]
        raw = pd.read_excel(io.BytesIO(_get(url, timeout=120).content), sheet_name="Data", header=None)
        hdr_rows = raw.index[raw[0].astype(str).str.strip() == "Date"]
        if not len(hdr_rows):
            raise ValueError("没找到表头行 Date")
        hr = hdr_rows[0]
        cols = [str(c).strip() for c in raw.loc[hr]]
        ci = cols.index("CAPE")
        pi = cols.index("P") if "P" in cols else None
        out = {}
        for i in raw.index[raw.index > hr]:
            d = _shiller_date(raw.at[i, 0])
            c = pd.to_numeric(raw.at[i, ci], errors="coerce")
            if d is None or pd.isna(c) or not 5 < c < 80:
                continue
            price = pd.to_numeric(raw.at[i, pi], errors="coerce") if pi is not None else float("nan")
            out[d] = {"cape": float(c), "price": float(price) if pd.notna(price) and price > 0 else float("nan")}
        df = pd.DataFrame.from_dict(out, orient="index").sort_index()
        if df.empty:
            raise ValueError("没读到任何 CAPE 数值")
        log.add("Shiller CAPE", True, f"{len(df)} 个月；最新 {df['cape'].iloc[-1]:.2f}，表内价格 {df['price'].iloc[-1]:.2f}",
                str(df.index[-1].date()))
        return df
    except Exception as e:  # noqa: BLE001
        log.add("Shiller CAPE", False, repr(e))
        return None


def fetch_shiller_cape(log: FetchLog) -> pd.Series | None:
    """只要 CAPE 序列时用（取证分析脚本）。"""
    df = fetch_shiller(log)
    return None if df is None else df["cape"]


# ---------------------------------------------------------------- FINRA 融资余额（人工录入）
MANUAL = Path(__file__).resolve().parent.parent / "data" / "manual"
FINRA_FILE = MANUAL / "finra_margin.csv"
FINRA_COLUMNS = ["month", "debit_musd", "available_from", "source", "entered_utc"]


def load_finra_margin(log: FetchLog, path: Path | None = None) -> pd.DataFrame | None:
    """读取 data/manual/finra_margin.csv：FINRA 每月公布的客户融资账户借方余额（百万美元）。

    FINRA 网站拦截 GitHub 的访问，所以这份数据由周度报告核对后用 tools/add_manual.py 录入。
    返回以月末日期为索引的表：debit_musd、available_from（公布后可用的日期）。"""
    path = path or FINRA_FILE
    try:
        if not path.exists():
            log.add("FINRA 融资余额（人工录入）", False, "data/manual/finra_margin.csv 不存在")
            return None
        raw = pd.read_csv(path, dtype=str)
        df = pd.DataFrame({
            "debit_musd": pd.to_numeric(raw["debit_musd"], errors="coerce"),
            "available_from": pd.to_datetime(raw["available_from"], errors="coerce"),
        })
        df.index = pd.to_datetime(raw["month"] + "-01", errors="coerce") + pd.offsets.MonthEnd(0)
        df = df[df.index.notna()].dropna().sort_index()
        df = df[~df.index.duplicated(keep="last")]
        df = df[(df["debit_musd"] > 1e5) & (df["debit_musd"] < 1e7)]
        if df.empty:
            raise ValueError("没有有效行")
        log.add("FINRA 融资余额（人工录入）", True, f"{len(df)} 个月；最新 {df.index[-1]:%Y-%m} 借方余额 "
                f"{df['debit_musd'].iloc[-1]:,.0f} 百万美元", str(df.index[-1].date()))
        return df
    except Exception as e:  # noqa: BLE001
        log.add("FINRA 融资余额（人工录入）", False, repr(e))
        return None


# ---------------------------------------------------------------- Cboe 认沽/认购比
def fetch_cboe_pcr(log: FetchLog, start: dt.date) -> pd.Series | None:
    """Cboe 每日期权统计里的股票认沽/认购比（EQUITY PUT/CALL RATIO），带缓存。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    cpath, mpath = CACHE / "cboe_pcr.csv", CACHE / "cboe_pcr_missing.txt"
    cache = pd.read_csv(cpath, dtype={"date": str}) if cpath.exists() else pd.DataFrame(columns=["date", "equity", "total"])
    have, misses = set(cache["date"]), _read_misses(mpath)
    today = _today_et()
    new_rows, new_miss, errors = [], [], 0
    with requests.Session() as sess:
        sess.headers.update(UA)
        for d in pd.bdate_range(start, today):
            ds = d.strftime("%Y-%m-%d")
            if ds in have or ds in misses:
                continue
            try:
                r = sess.get(CBOE_OPT_URL.format(d=ds), timeout=30)
                if r.status_code == 200:
                    ratios = {x["name"]: x["value"] for x in r.json().get("ratios", [])}
                    eq = pd.to_numeric(ratios.get("EQUITY PUT/CALL RATIO"), errors="coerce")
                    tot = pd.to_numeric(ratios.get("TOTAL PUT/CALL RATIO"), errors="coerce")
                    if pd.notna(eq) and 0.1 < eq < 3:
                        new_rows.append({"date": ds, "equity": float(eq), "total": None if pd.isna(tot) else float(tot)})
                elif r.status_code in (403, 404) and (today - d.date()).days > 4:
                    new_miss.append(ds)   # 假日或无数据；超过 4 天仍没有就不再重试
            except Exception:  # noqa: BLE001
                errors += 1
            time.sleep(0.05)
    if new_rows:
        cache = pd.concat([cache, pd.DataFrame(new_rows)]).drop_duplicates("date", keep="last").sort_values("date")
        cache.to_csv(cpath, index=False)
    if new_miss:
        mpath.write_text("\n".join(sorted(misses | set(new_miss))) + "\n")
    if cache.empty:
        log.add("Cboe 认沽/认购比", False, f"无数据（错误 {errors} 次）")
        return None
    s = pd.Series(cache["equity"].astype(float).values, index=pd.to_datetime(cache["date"])).sort_index()
    log.add("Cboe 认沽/认购比", True, f"缓存 {len(s)} 天，本次新增 {len(new_rows)}，错误 {errors}", str(s.index[-1].date()))
    return s


# ---------------------------------------------------------------- FactSet Earnings Insight
_NUM = r"(\d+(?:\.\d+)?)"
FACTSET_PARSER_VERSION = 4   # 解析规则改动时加 1，缓存里旧版本解析的期数会重新下载解析


def parse_factset(text: str) -> dict:
    """从 Earnings Insight 正文里取关键数字；取不到的项为 None。"""
    t = re.sub(r"\s+", " ", text)
    t = re.sub(r"(\d)- (month|year|week|day)", r"\1-\2", t)   # PDF 换行把 "12-month" 断成 "12- month"
    t = t.replace("−", "-")
    out = {"fwd_pe": None, "ref_close": None, "anchor": None, "price_chg": None, "eps_chg": None,
           "beat_reaction": None, "beat_quarter": None, "pct_reported": None}
    m = re.search(r"forward 12-month P/E ratio for the S&P 500 is\s*" + _NUM, t)
    if m and 8 < float(m.group(1)) < 40:
        out["fwd_pe"] = float(m.group(1))
    # 报告引用的标普收盘价（市盈率对应的价格），三种写法：
    # "above the closing price of 7,175.83"、"above the closing price (on Wednesday) of 7498.96"、
    # "above the (Wednesday) closing price of 7,651.54"
    m = re.search(r"above the (?:\(\w+\) )?closing price(?: \(on \w+\))? of (\d[\d,]*(?:\.\d+)?)", t)
    if m:
        v = float(m.group(1).replace(",", ""))
        if 1000 < v < 30000:
            out["ref_close"] = v
    # 估值一节的标准句；同一期里可能还有"年初以来"之类的句子，取最后一处（估值一节在正文靠后）
    ms = list(re.finditer(r"Since (?:the end of the \w+ quarter )?\(?([A-Z][a-z]+ \d{1,2})\)?, the price of the index has "
                          r"(increased|decreased) by (?:less than )?" + _NUM + r"%[^.]{0,60}?forward 12-month EPS estimate "
                          r"has (increased|decreased) by (?:less than )?" + _NUM + "%", t))
    m = ms[-1] if ms else None
    if m:
        sp = 1 if m.group(2) == "increased" else -1
        se = 1 if m.group(4) == "increased" else -1
        out.update(anchor=m.group(1), price_chg=sp * float(m.group(3)), eps_chg=se * float(m.group(5)))
    m = re.search(r"positive earnings surprises for (Q\d \d{4}) have seen an average price (increase|decrease) of "
                  r"[+\-]?" + _NUM + "%", t)
    if m:
        sign = 1 if m.group(2) == "increase" else -1
        out.update(beat_quarter=m.group(1), beat_reaction=sign * float(m.group(3)))
    else:   # 另一种写法："have seen an average change in price of -0.2%"
        m = re.search(r"positive earnings surprises for (Q\d \d{4}) have seen an average change in price of "
                      r"([+\-]?\d+(?:\.\d+)?)%", t)
        if m:
            out.update(beat_quarter=m.group(1), beat_reaction=float(m.group(2)))
    m = re.search(r"with " + _NUM + r"% of S&P 500 companies reporting actual results", t)
    if m:
        out["pct_reported"] = float(m.group(1))
    return out


def fetch_factset(log: FetchLog, start: dt.date) -> pd.DataFrame | None:
    """FactSet 每周 Earnings Insight（通常周五发布）。解析结果缓存在 data/cache/factset.csv。"""
    try:
        from pdfminer.high_level import extract_text
    except ImportError as e:
        log.add("FactSet Earnings Insight", False, repr(e))
        return None
    import logging
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    CACHE.mkdir(parents=True, exist_ok=True)
    cpath, mpath = CACHE / "factset.csv", CACHE / "factset_missing.txt"
    cols = ["pdf_date", "fwd_pe", "ref_close", "anchor", "price_chg", "eps_chg", "beat_reaction", "beat_quarter",
            "pct_reported", "parser_version"]
    cache = pd.read_csv(cpath, dtype={"pdf_date": str}) if cpath.exists() else pd.DataFrame(columns=cols)
    for c in cols:
        if c not in cache.columns:
            cache[c] = 1 if c == "parser_version" else None
    stale = pd.to_numeric(cache["parser_version"], errors="coerce").fillna(1) < FACTSET_PARSER_VERSION
    have, misses = set(cache.loc[~stale, "pdf_date"]), _read_misses(mpath)
    today = _today_et()
    new_rows, new_miss, errors = [], [], []
    with requests.Session() as sess:
        sess.headers.update(UA)
        for d in pd.bdate_range(start, today):
            ds = d.strftime("%Y-%m-%d")
            if ds in have or ds in misses:
                continue
            try:
                r = sess.get(FACTSET_URL.format(d=d), timeout=60)
                if r.status_code == 200 and r.content[:4] == b"%PDF":
                    buf = io.BytesIO(r.content)
                    rec = parse_factset(extract_text(buf))
                    rec["pdf_date"] = ds
                    rec["parser_version"] = FACTSET_PARSER_VERSION
                    new_rows.append(rec)
                elif r.status_code in (403, 404) and (today - d.date()).days > 6:
                    new_miss.append(ds)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{ds}: {e!r}"[:120])
    if new_rows:
        cache = pd.concat([cache[cols], pd.DataFrame(new_rows)[cols]]).drop_duplicates("pdf_date", keep="last")
        cache = cache.sort_values("pdf_date")
        cache.to_csv(cpath, index=False)
    if new_miss:
        mpath.write_text("\n".join(sorted(misses | set(new_miss))) + "\n")
    if cache.empty:
        log.add("FactSet Earnings Insight", False, "无可用报告" + (f"；{errors[:2]}" if errors else ""))
        return None
    df = cache.copy()
    df.index = pd.to_datetime(df["pdf_date"])
    df = df.sort_index()
    for c in ("fwd_pe", "ref_close", "price_chg", "eps_chg", "beat_reaction", "pct_reported"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    last = df.iloc[-1]
    detail = (f"缓存 {len(df)} 期，本次新增 {len(new_rows)}；最新远期市盈率 {last['fwd_pe']}（对应收盘 {last['ref_close']}）"
              + (f"；错误 {len(errors)} 次" if errors else ""))
    ok = pd.notna(last["fwd_pe"])
    log.add("FactSet Earnings Insight", bool(ok), detail if ok else detail + "；最新一期没解析出远期市盈率",
            str(df.index[-1].date()))
    return df


def eps_4w_change(fs: pd.DataFrame) -> pd.Series:
    """远期 12 个月 EPS 近 4 周变化（%）。

    FactSet 每周给出"自上季末以来远期 EPS 累计变化"。同一个起点（anchor）下，
    取 21–35 天前、最接近 28 天的那期，用 (1+现值)/(1+旧值)−1 得到 4 周变化。
    跨季度换了起点时无法精确换算，记为缺失。
    """
    out = {}
    rows = fs.dropna(subset=["eps_chg", "anchor"])
    for t, r in rows.iterrows():
        prior = rows[(rows.index <= t - pd.Timedelta(days=21)) & (rows.index >= t - pd.Timedelta(days=35))
                     & (rows["anchor"] == r["anchor"])]
        if prior.empty:
            continue
        p = prior.iloc[(abs((prior.index - (t - pd.Timedelta(days=28))).days)).argmin()]
        out[t] = ((1 + r["eps_chg"] / 100) / (1 + p["eps_chg"] / 100) - 1) * 100
    return pd.Series(list(out.values()), index=pd.DatetimeIndex(list(out.keys())), dtype=float).sort_index()


# ---------------------------------------------------------------- 道富 ETF 净值、份额（算资金流）
SSGA_NAVHIST = ("https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/"
                "navhist-us-en-{}.xlsx")
SPLIT_RATIOS = [2, 3, 4, 5, 6, 8, 10]


def parse_ssga_navhist(content: bytes) -> pd.DataFrame:
    """道富基金页面的"净值历史"文件：Date / NAV / Shares Outstanding / Total Net Assets。

    返回按日期升序的 nav、shares、tna（美元）。表头不是预期结构时抛错，不猜列。
    """
    raw = pd.read_excel(io.BytesIO(content), header=None)
    first = raw[0].astype(str).str.strip()
    hdr = raw.index[first == "Date"]
    if not len(hdr):
        raise ValueError("没有找到 Date 表头行")
    h = hdr[0]
    names = [str(x).strip() for x in raw.loc[h, :3].tolist()]
    if names[1] != "NAV" or "Shares Outstanding" not in names[2] or "Total Net Assets" not in names[3]:
        raise ValueError(f"表头不是预期的 NAV / Shares Outstanding / Total Net Assets：{names}")
    body = raw.loc[h + 1:, :3]
    dates = pd.to_datetime(body[0], format="%d-%b-%Y", errors="coerce")
    if dates.notna().sum() == 0:
        dates = pd.to_datetime(body[0], errors="coerce")
    df = pd.DataFrame({"nav": pd.to_numeric(body[1], errors="coerce"),
                       "shares": pd.to_numeric(body[2], errors="coerce"),
                       "tna": pd.to_numeric(body[3], errors="coerce")})
    df.index = dates
    df = df[df.index.notna()].dropna()
    df = df[(df["nav"] > 0) & (df["shares"] > 0) & (df["tna"] > 0)]
    df = df[~df.index.duplicated(keep="first")].sort_index()
    if len(df) < 70:
        raise ValueError(f"只有 {len(df)} 个交易日的数据，不足 70")
    # 自洽性：净资产 ≈ 净值 × 份额（最近 20 行），不符说明列读错了
    tail = df.tail(20)
    if ((tail["nav"] * tail["shares"] / tail["tna"] - 1).abs() > 0.02).any():
        raise ValueError("净值 × 份额 与 净资产对不上")
    return df


def etf_daily_flows(df: pd.DataFrame) -> pd.Series:
    """每日净流入（美元）= 当日份额变化 × 当日净值。拆股或并股日先按比例还原前一日份额。"""
    shares, nav = df["shares"], df["nav"]
    prev = shares.shift(1)
    s_ratio, n_ratio = shares / prev, nav / nav.shift(1)
    factor = pd.Series(1.0, index=df.index)
    for k in SPLIT_RATIOS:
        for f in (float(k), 1.0 / k):                       # f>1 拆股，f<1 并股
            hit = ((s_ratio / f - 1).abs() < 0.08) & ((n_ratio * f - 1).abs() < 0.12)
            factor[hit] = f
    flow = (shares - prev * factor) * nav
    return flow.dropna()


def fetch_etf_shares(tickers: list[str], required: list[str], log: FetchLog) -> dict[str, pd.DataFrame] | None:
    """逐只下载道富的净值历史文件。required 里的基金缺一只就记为失败（计分指标不可用）。"""
    out, failed = {}, []
    for tk in tickers:
        try:
            r = _get(SSGA_NAVHIST.format(tk.lower()), timeout=90, retries=3 if tk in required else 2)
            out[tk] = parse_ssga_navhist(r.content).tail(900)
        except Exception as e:  # noqa: BLE001
            failed.append(f"{tk}（{str(e)[:60]}）")
        time.sleep(0.4)
    ok = all(t in out for t in required)
    last = max((df.index[-1] for df in out.values()), default=None)
    detail = f"{len(out)}/{len(tickers)} 只" + ("；缺：" + "、".join(failed) if failed else "")
    log.add("道富 ETF 净值与份额", ok, detail, None if last is None else str(last.date()))
    return out or None

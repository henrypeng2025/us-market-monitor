"""读取 Norgate 数据（只在用户自己的 Windows 电脑上运行，Norgate Data Updater 必须开着）。

Norgate 的许可：数据只能留在用户电脑上，AI 不能以任何方式接触数据本身（文件、日志、屏幕输出都算）；
订阅到期后，导出的数据和由它算出的逐日指标都要删除；回测统计属于"派生数据"，可以保留、可以给 Claude 看。
所以本模块：
  - 只在本机读取，算出的宽度序列只放在内存和本机缓存里；
  - 屏幕上只打印进度和数量（多少只股票、多少天），不打印任何数值；
  - 数据检查只报告"通过 / 不通过"和数量。

取三类数据：
  1. 标普 500 历史成分股宽度：对"S&P 500 Current & Past"名单里的每只股票（含已退市的），取全部历史收盘价
     （含分红调整，和管线用的 Yahoo 复权价一致）和逐日的"是否为标普 500 成分股"，按管线同样的口径算
     20/50/200 日线上方占比、52 周新高新低、涨跌家数。每只股票的均线用它的完整历史计算，只在它是成分股的日子计数。
  2. 附加数据的长历史：Cboe 股票认沽/认购比、MOVE、VIX3M（免费数据的起点之前的部分）。代码在 Norgate 里按名称查找，
     找到哪个用哪个；找不到的照实记为缺失。也按名称找总的高收益、投资级 OAS（Norgate 的数据目录里只列了
     "CCC 级及以下"的高收益 OAS，口径不同，不拿来顶替；找不到就照旧缺失）。
     另外找 Norgate 自己算的"标普 500 成分股在 200 日线上方的占比"，只用来核对我们算的宽度，不进回测。
  3. 交易日历：标普 500 指数（$SPX）的交易日。
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

MIN_USED = 1000               # 1990 年以来进出过标普 500 的股票约两千只，用上的少于一千只说明数据不对
N_RANGE = (480, 510)          # 每天的成分股数量
WATCHLIST = "S&P 500 Current & Past"
INDEX_NAME = "S&P 500"
START = "1988-06-01"          # 想要的起点（Platinum 只有 1990 年起的历史，取到多少算多少）
TRIAL_IF_AFTER = "2005-01-01"  # $SPX 的历史晚于这一天开始，说明是试用版（只有近 2 年）
EXTRA_DATABASES = ("Economic", "US Indices", "World Indices")
SKIP_DB_WORDS = ("equities", "futures", "forex", "commodit", "delisted")
# 附加数据按名称查找：每项给出"名称里必须同时出现的词"（不分大小写）和排除词
RATING_WORDS = [" bbb", " bb", " ccc", " aaa", " aa ", " a ", " b ", "single-b", "1-3", "3-5", "5-7", "7-10",
                "10-15", "15+", "euro", "emerging", "asia", "global", "effective yield", "total return", "sterling"]
EXTRA_SPECS = {
    "hy_oas": {"all": ["high yield", "option-adjusted"], "none": RATING_WORDS},
    "ig_oas": {"all": ["corporate", "option-adjusted"], "none": RATING_WORDS + ["high yield"]},
    "pcr_equity": {"all": ["equity", "put", "call"], "none": ["index", "total", "vix", "s&p", "etp"]},
    "move": {"all": ["move"], "none": ["remove", "movement"]},
    "vix3m": {"all": ["s&p 500", "3-month", "volatility"], "none": ["futures", "etf", "etn"]},
    "breadth200": {"all": ["s&p 500", "200"], "none": ["new high", "new low", "equal weight"], "any": ["above", "%"]},
    "rut": {"all": ["russell 2000"], "none": ["value", "growth", "equal", "total return", "net", "dividend", "volatility",
                                              "1000", "3000", "micro", "mid", "futures", "etf", "%", "above"]},
    "bkx": {"all": ["kbw", "bank"], "none": ["regional", "total return", "net", "volatility", "equal", "%", "futures"]},
}


def _ng():
    import norgatedata  # 只有装了 Norgate 软件的 Windows 电脑上才有
    return norgatedata


def check_ready() -> tuple[bool, str]:
    try:
        ng = _ng()
    except Exception as e:  # noqa: BLE001
        return False, f"没有装 norgatedata 程序包，或 Norgate Data Updater 没有打开（{type(e).__name__}）"
    try:
        ok = bool(ng.status())
    except Exception as e:  # noqa: BLE001
        return False, f"连不上 Norgate Data Updater（{type(e).__name__}）"
    return ok, "已连上 Norgate Data Updater" if ok else "Norgate Data Updater 没有打开，或还没登录"


def _close_series(ng, symbol: str, start: str = START) -> pd.Series | None:
    df = ng.price_timeseries(symbol, stock_price_adjustment_setting=ng.StockPriceAdjustmentType.TOTALRETURN,
                             padding_setting=ng.PaddingType.NONE, start_date=start, timeseriesformat="pandas-dataframe")
    if df is None or len(df) == 0 or "Close" not in df.columns:
        return None
    s = df["Close"].astype(float)
    s.index = pd.to_datetime(s.index).tz_localize(None) if getattr(s.index, "tz", None) else pd.to_datetime(s.index)
    return s[s > 0].dropna()


def _member_series(ng, symbol: str, start: str = START) -> pd.Series | None:
    df = ng.index_constituent_timeseries(symbol, INDEX_NAME, padding_setting=ng.PaddingType.NONE,
                                         start_date=start, timeseriesformat="pandas-dataframe")
    if df is None or len(df) == 0:
        return None
    cols = [c for c in df.columns if "constituent" in str(c).lower()] or list(df.columns[-1:])
    s = df[cols[0]].astype(float)
    s.index = pd.to_datetime(s.index)
    return s


def trading_days(ng) -> pd.DatetimeIndex:
    s = _close_series(ng, "$SPX")
    if s is None:
        raise RuntimeError("Norgate 里没有取到标普 500 指数（$SPX）的日线")
    return s.index


class BreadthAccumulator:
    """逐只股票累加，内存里只保留按日计数的数组，不保留每只股票的价格。"""

    COLS = ("above20", "above50", "above200", "valid20", "valid50", "valid200", "new_highs", "new_lows",
            "adv", "dec", "n", "ret_sum", "ret_n")

    def __init__(self, days: pd.DatetimeIndex):
        self.days = days
        self.acc = {c: np.zeros(len(days)) for c in self.COLS}
        self.used = 0

    def add(self, close: pd.Series, member: pd.Series) -> bool:
        """close：这只股票的完整历史收盘价；member：逐日是否为成分股（1/0）。"""
        if close is None or member is None or close.empty:
            return False
        c = close[~close.index.duplicated(keep="last")].sort_index()
        m = member[~member.index.duplicated(keep="last")].reindex(c.index).fillna(0) > 0.5
        if not m.any():
            return False
        out = {}
        for n in (20, 50, 200):
            sma = c.rolling(n, min_periods=n).mean()
            valid = sma.notna() & m
            out[f"valid{n}"] = valid
            out[f"above{n}"] = (c > sma) & valid
        hi = c.rolling(252, min_periods=200).max()
        lo = c.rolling(252, min_periods=200).min()
        hv = hi.notna() & m
        out["new_highs"] = (c >= hi) & hv
        out["new_lows"] = (c <= lo) & hv
        chg = c.diff()
        out["adv"] = (chg > 0) & m
        out["dec"] = (chg < 0) & m
        out["n"] = m
        r = c.pct_change()
        rv = r.notna() & m & (c.shift(1) > 0)
        for k, v in out.items():
            self.acc[k] += v.reindex(self.days).fillna(False).astype(float).to_numpy()
        self.acc["ret_sum"] += r.where(rv, 0.0).reindex(self.days).fillna(0.0).to_numpy()
        self.acc["ret_n"] += rv.reindex(self.days).fillna(False).astype(float).to_numpy()
        self.used += 1
        return True

    def ew_index(self) -> pd.Series:
        """成分股等权指数（每天成分股日收益的平均，连乘）。代理 RSP 用。"""
        r = pd.Series(self.acc["ret_sum"], index=self.days) / pd.Series(self.acc["ret_n"], index=self.days).replace(0, np.nan)
        return (1 + r.fillna(0)).cumprod()

    def frame(self) -> pd.DataFrame:
        a = self.acc
        out = pd.DataFrame(index=self.days)
        for n in (20, 50, 200):
            out[f"above{n}"] = a[f"above{n}"] / pd.Series(a[f"valid{n}"], index=self.days).replace(0, np.nan).to_numpy() * 100
        out["new_highs"] = a["new_highs"]
        out["new_lows"] = a["new_lows"]
        out["adv"] = a["adv"]
        out["dec"] = a["dec"]
        out["n"] = a["n"]
        ratio = out["adv"] / (out["adv"] + out["dec"]).replace(0, np.nan)
        out["adv_ratio_ema10"] = ratio.ewm(span=10, adjust=False).mean()
        return out


FAMOUS = {"安然": ["enron"], "世通": ["worldcom"], "贝尔斯登": ["bear stearns"], "雷曼兄弟": ["lehman"],
          "华盛顿互惠": ["washington mutual"]}
CURRENT_WATCHLIST = "S&P 500 Current"


def _name(ng, sym) -> str:
    try:
        return str(ng.security_name(sym) or "")
    except Exception:  # noqa: BLE001
        return ""


def fetch_breadth(ng, days: pd.DatetimeIndex, progress=print) -> tuple[pd.DataFrame, dict]:
    """历史成分股宽度，顺带做第一组数据检查要的几件事（都只留数量、名称和日期，不留价格）：
    著名退市股在不在、入选期间有没有价格；成分股单日涨跌超过 50% 的事件；只用今天的成分股算宽度（量化幸存者偏差）；
    成分股等权指数（代理版用，只在本机）。"""
    symbols = ng.watchlist_symbols(WATCHLIST)
    if not symbols:
        names = [w for w in (ng.watchlists() or []) if "S&P 500" in w]
        raise RuntimeError(f"Norgate 里没有名单“{WATCHLIST}”。含 S&P 500 的名单有：{names[:10]}")
    try:
        current = set(ng.watchlist_symbols(CURRENT_WATCHLIST) or [])
    except Exception:  # noqa: BLE001
        current = set()
    acc = BreadthAccumulator(days)
    acc_cur = BreadthAccumulator(days)
    no_price, no_member, never_member, errors = 0, 0, 0, 0
    famous = {k: {"found": False} for k in FAMOUS}
    big = []
    t0 = time.time()
    for i, sym in enumerate(symbols):
        try:
            c = _close_series(ng, sym)
            if c is None:
                no_price += 1
                continue
            m = _member_series(ng, sym)
            if m is None:
                no_member += 1
                continue
            if not acc.add(c, m):
                never_member += 1
                continue
            name = _name(ng, sym)
            low = name.lower()
            mm = m.reindex(c.index).fillna(0) > 0.5
            for k, words in FAMOUS.items():
                if any(w in low for w in words) and not famous[k]["found"]:
                    member_days = int((m > 0.5).sum())
                    priced = int(mm.sum())
                    famous[k] = {"found": True, "symbol": sym, "name": name, "member_days": member_days,
                                 "priced_member_days": priced}
            r = c.pct_change()
            ev = r[(r.abs() > 0.5) & mm]
            for d, v in ev.items():
                big.append({"name": name or sym, "symbol": sym, "date": str(d.date()), "direction": "涨" if v > 0 else "跌"})
            if sym in current:
                acc_cur.add(c, pd.Series(1.0, index=c.index))
        except Exception:  # noqa: BLE001
            errors += 1
        if progress and (i + 1) % 200 == 0:
            progress(f"[norgate] 成分股 {i + 1}/{len(symbols)}（{time.time() - t0:.0f} 秒）")
    b = acc.frame()
    b["ew_index"] = acc.ew_index()
    cur = acc_cur.frame() if acc_cur.used else None
    surv = None
    if cur is not None:
        d = (cur["above200"] - b["above200"]).dropna()
        surv = {"current_symbols": acc_cur.used,
                "by_decade": {f"{y}0 年代": round(float(v), 1) for y, v in d.groupby(d.index.year // 10).mean().items()},
                "by_period": {name: round(float(d[(d.index >= pd.Timestamp(a)) & (d.index <= pd.Timestamp(e))].mean()), 1)
                              for name, a, e in (("2000–2002 熊市", "2000-03-24", "2002-10-09"),
                                                 ("2007–2009 金融危机", "2007-10-09", "2009-03-09"),
                                                 ("2020 年新冠", "2020-02-19", "2020-03-23"))
                              if ((d.index >= pd.Timestamp(a)) & (d.index <= pd.Timestamp(e))).any()}}
    stats = {"watchlist": WATCHLIST, "symbols": len(symbols), "used": acc.used, "no_price": no_price,
             "no_membership": no_member, "never_member_in_window": never_member, "errors": errors,
             "famous": famous, "big_moves": big, "survivorship": surv}
    return b, stats


def discrepancy_periods(ours: pd.Series, theirs: pd.Series, limit: float = 5.0, gap: int = 5) -> dict:
    """我们算的 200 日线上方占比和 Norgate 自己算的相差超过 limit 个百分点的时段（只报日期和天数）。"""
    both = ours.dropna().index.intersection(theirs.dropna().index)
    if not len(both):
        return {"days": 0, "periods": []}
    b = theirs.reindex(both)
    if b.abs().max() <= 1.5:
        b = b * 100
    bad = (ours.reindex(both) - b).abs() > limit
    days = list(bad[bad].index)
    periods = []
    if days:
        pos = {d: i for i, d in enumerate(both)}
        st = pv = days[0]
        for d in days[1:]:
            if pos[d] - pos[pv] > gap:
                periods.append((st, pv))
                st = d
            pv = d
        periods.append((st, pv))
    return {"days": len(days), "overlap": len(both),
            "periods": [{"from": str(a.date()), "to": str(e.date()), "days": int(bad[a:e].sum())} for a, e in periods]}


def find_extras(ng) -> dict:
    """按名称在 Norgate 的数据库里找附加数据的代码。返回 {项目: (代码, 名称) 或 None}，以及所有候选（只含代码和名称）。"""
    found, candidates = {}, {}
    rows = []
    dbs = list(EXTRA_DATABASES)
    try:
        dbs += [d for d in (ng.databases() or []) if d not in dbs and not any(w in str(d).lower() for w in SKIP_DB_WORDS)]
    except Exception:  # noqa: BLE001
        pass
    for db in dbs:
        try:
            rows += [(db, r["symbol"], r["securityname"]) for r in (ng.database(db) or [])]
        except Exception:  # noqa: BLE001
            continue
    for key, spec in EXTRA_SPECS.items():
        hits = []
        for db, sym, name in rows:
            low = f" {str(name).lower()} "
            if (all(w in low for w in spec["all"]) and not any(w in low for w in spec["none"])
                    and (not spec.get("any") or any(w in low for w in spec["any"]))):
                hits.append((sym, name, db))
        hits.sort(key=lambda h: len(str(h[1])))          # 名称最短的通常是总指数（不是分评级、分期限的子指数）
        candidates[key] = hits[:10]
        found[key] = hits[0] if hits else None
    return {"found": found, "candidates": candidates}


def fetch_extras(ng, found: dict) -> dict[str, pd.Series]:
    out = {}
    for key, hit in found.items():
        if not hit:
            continue
        s = _close_series(ng, hit[0], start="1985-01-01")
        if s is not None and len(s):
            out[key] = s
    return out


def is_trial(days: pd.DatetimeIndex) -> bool:
    return len(days) > 0 and days[0] > pd.Timestamp(TRIAL_IF_AFTER)


def _compare_breadth(ours: pd.Series, theirs: pd.Series) -> dict | None:
    both = ours.dropna().index.intersection(theirs.dropna().index)
    if len(both) < 60:
        return None
    a, b = ours.reindex(both), theirs.reindex(both)
    if b.abs().max() <= 1.5:                       # Norgate 若用 0–1 表示，换成百分比
        b = b * 100
    return {"days": int(len(both)), "corr": float(a.corr(b)), "mad": float((a - b).abs().median())}


def checks(breadth: pd.DataFrame, stats: dict, extras: dict, found: dict, start: str = "1990-01-02",
           trial: bool = False) -> list[dict]:
    """数据检查：只报告通过与否、数量和一致程度，不含任何逐日数值。前 3 项不通过就不跑回测。"""
    b = breadth[breadth.index >= pd.Timestamp(start)]
    n = b["n"]
    out = []
    min_used = 400 if trial else MIN_USED
    out.append({"item": "名单里的股票有价格和成分股记录", "ok": stats["used"] >= min_used,
                "detail": f"名单 {stats['symbols']} 只，用上 {stats['used']} 只；无价格 {stats['no_price']}，"
                          f"无成分股记录 {stats['no_membership']}，回测期内从未入选 {stats['never_member_in_window']}，出错 {stats['errors']}"})
    lo, hi = N_RANGE
    bad = int(((n < lo) | (n > hi)).sum())
    out.append({"item": f"每天的成分股数量在 {lo}–{hi} 只之间", "ok": len(n) > 0 and bad <= max(5, len(n) // 200),
                "detail": f"{len(n)} 个交易日里有 {bad} 天不在这个范围；最少 {int(n.min()) if len(n) else 0} 只，最多 {int(n.max()) if len(n) else 0} 只"})
    zero = int((n == 0).sum())
    out.append({"item": "没有整天缺成分股数据的交易日", "ok": len(n) > 0 and zero == 0, "detail": f"{zero} 天为 0 只"})
    cmp = _compare_breadth(breadth["above200"], extras["breadth200"]) if extras.get("breadth200") is not None else None
    if cmp is None:
        out.append({"item": "和 Norgate 自己算的 200 日线上方占比核对", "ok": None,
                    "detail": "没找到 Norgate 的这项指标，或重叠天数不够，跳过"})
    else:
        out.append({"item": "和 Norgate 自己算的 200 日线上方占比核对", "ok": cmp["corr"] >= 0.95 and cmp["mad"] <= 5,
                    "detail": f"代码 {found['breadth200'][0]}，重叠 {cmp['days']} 天，相关系数 {cmp['corr']:.3f}，"
                              f"相差中位数 {cmp['mad']:.1f} 个百分点"})
    for key, need_from, expected_missing in (("pcr_equity", "1997-01-31", False), ("move", "2002-12-31", False),
                                             ("vix3m", "2008-06-30", False), ("hy_oas", "1997-12-31", True),
                                             ("ig_oas", "1997-12-31", True)):
        s, hit, label = extras.get(key), found.get(key), LABELS[key]
        if s is None:
            out.append({"item": f"附加数据：{label}", "ok": None if expected_missing else False,
                        "detail": ("没找到（Norgate 预计没有这项，照旧缺失，不影响运行）" if expected_missing else "没找到")
                        if not hit else f"找到代码 {hit[0]}，但没取到数据"})
        else:
            out.append({"item": f"附加数据：{label}", "ok": True if trial else s.index[0] <= pd.Timestamp(need_from),
                        "detail": f"代码 {hit[0]}（{hit[1]}），{len(s)} 天，起始 {s.index[0].date()}，最新 {s.index[-1].date()}"})
    return out


LABELS = {"hy_oas": "高收益 OAS", "ig_oas": "投资级 OAS", "pcr_equity": "股票认沽/认购比", "move": "MOVE",
          "vix3m": "VIX3M", "breadth200": "标普 500 成分股 200 日线上方占比（只用来核对）",
          "rut": "罗素 2000 指数（代理版用）", "bkx": "KBW 银行指数（代理版用）"}


def _fill(base: pd.Series | None, extra: pd.Series) -> tuple[pd.Series, int]:
    """免费数据有的日子用免费数据（和管线一致），没有的日子用 Norgate。返回合并后的序列和补上的天数。"""
    if base is None or base.empty:
        return extra.sort_index(), int(len(extra))
    add = extra[~extra.index.isin(base.index)]
    add = add[add.index < base.index[0]]          # 只补免费数据开始之前的历史，不在中间插数
    return pd.concat([add, base]).sort_index(), int(len(add))


def _to_percent(s: pd.Series, ref: pd.Series | None) -> pd.Series:
    """利差统一成百分点（FRED 的单位）。Norgate 若是基点（数值大一百倍），换算。"""
    if ref is not None and len(ref):
        both = s.index.intersection(ref.index)
        if len(both) >= 20:
            r = (s.reindex(both) / ref.reindex(both)).median()
            return s / 100 if r > 30 else s
    return s / 100 if s.median() > 30 else s


def merge_into_raw(raw: dict, breadth: pd.DataFrame, extras: dict, found: dict, stats: dict) -> dict:
    """把 Norgate 的宽度和附加数据并进回测用的原始数据（只在内存里；不写进免费数据的缓存）。"""
    from .data import availability_series
    out = dict(raw)
    out["fred"] = dict(raw["fred"])
    out["prices"] = dict(raw["prices"])
    out["breadth"] = breadth
    info = {}
    out["cboe"] = dict(raw["cboe"])
    for key in ("hy_oas", "ig_oas", "pcr_equity", "move", "vix3m"):
        hit, s = found.get(key), extras.get(key)
        row = {"label": LABELS[key], "symbol": hit[0] if hit else None, "name": hit[1] if hit else None,
               "first": None, "last": None, "filled": 0}
        if s is not None and len(s):
            row["first"], row["last"] = str(s.index[0].date()), str(s.index[-1].date())
            if key in ("hy_oas", "ig_oas"):
                sid = "BAMLH0A0HYM2" if key == "hy_oas" else "BAMLC0A0CM"
                ref = out["fred"].get(sid)
                ns, _ = availability_series(_to_percent(s, None if ref is None else ref.shift(-1, freq="B")), ("bday", 1))
                out["fred"][sid], row["filled"] = _fill(ref, ns)
            elif key == "pcr_equity":
                s = s[(s > 0.1) & (s < 3)]
                out["pcr"], row["filled"] = _fill(raw.get("pcr"), s)
            elif key == "vix3m":
                out["cboe"]["VIX3M"], row["filled"] = _fill(raw["cboe"].get("VIX3M"), s)
            else:
                base = raw["prices"].get("^MOVE")
                merged, row["filled"] = _fill(None if base is None else base["Close"], s)
                out["prices"]["^MOVE"] = pd.DataFrame({"Close": merged})
        info[key] = row
    out["norgate_extras"] = info
    out["norgate_breadth"] = stats
    return out


def extra_checks(ngd: dict) -> tuple[list[dict], list[str]]:
    """第一组还差的几项（第 12.1 节）：著名退市股、单日涨跌超过 50%、和 Norgate 自算宽度相差大的时段、幸存者偏差。
    返回（检查项，附在数据检查.md 后面的说明行）。"""
    st = ngd["stats"]
    items, lines = [], []
    fam = st.get("famous") or {}
    if fam:
        rows = []
        for k, v in fam.items():
            ok = bool(v.get("found")) and v.get("member_days", 0) > 0 and v.get("priced_member_days", 0) >= 0.95 * v["member_days"]
            rows.append(ok)
            lines.append(f"- {k}：" + (f"{v['name']}（{v['symbol']}），入选 {v['member_days']} 天，其中有价格的 "
                                       f"{v['priced_member_days']} 天" if v.get("found") else "名单里没找到"))
        items.append({"item": "著名退市股（安然、世通、贝尔斯登、雷曼、华盛顿互惠）都在名单里、入选期间有价格",
                      "ok": all(rows), "detail": f"{sum(rows)}/{len(rows)} 家通过"})
    big = st.get("big_moves")
    if big is not None:
        items.append({"item": "成分股单日涨跌超过 50% 的事件（逐次核对是不是真实的大涨大跌）", "ok": None,
                      "detail": f"共 {len(big)} 次，名单见下"})
        if big:
            lines.append("")
            lines.append("单日涨跌超过 50%（只列公司、日期和方向）：")
            lines += [f"- {b['date']} {b['name']} {b['direction']}" for b in sorted(big, key=lambda x: x["date"])[:200]]
    ex = ngd.get("extras") or {}
    if ex.get("breadth200") is not None:
        dp = discrepancy_periods(ngd["breadth"]["above200"], ex["breadth200"])
        items.append({"item": "和 Norgate 自算的 200 日线上方占比相差超过 5 个百分点的时段（逐段查原因）",
                      "ok": dp["days"] <= max(20, dp.get("overlap", 0) // 200),
                      "detail": f"{dp['days']} 天，{len(dp['periods'])} 段"})
        if dp["periods"]:
            lines.append("")
            lines.append("相差超过 5 个百分点的时段：")
            lines += [f"- {p['from']} 至 {p['to']}（{p['days']} 天）" for p in dp["periods"][:60]]
    sv = st.get("survivorship")
    if sv:
        items.append({"item": "幸存者偏差有多大：只用今天的成分股算历史宽度，200 日线上方占比平均高出多少个百分点", "ok": None,
                      "detail": "按年代 " + "；".join(f"{k} {v:+.1f}" for k, v in sv["by_decade"].items())
                                + ("；大跌期间 " + "；".join(f"{k} {v:+.1f}" for k, v in sv["by_period"].items())
                                   if sv["by_period"] else "")})
    return items, lines

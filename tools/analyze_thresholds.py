"""取证分析（2026-12-04）：为规则 v0.3 的两处改动和采集时间调整提供依据。

1. SOFR − IORB 硬触发：现行口径与几种替代口径在历史上各触发多少次、发生在什么时候。
2. Shiller CAPE：1990 年以来的分布，以及近 3 年有多少个月高于现行上限锚点 35。
3. FRED 各序列最近一次更新的时间（决定早间采集放在几点才有用）。
4. FactSet 报告里"收盘价"句子的写法（远期市盈率按当日股价折算时要用）。

在 GitHub Actions 里运行（需要 FRED_API_KEY），结果写入 data/logs/analysis_2026-12-04.txt。
"""
from __future__ import annotations

import io
import os
import re
import sys
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitor import external, sources  # noqa: E402

KEY = os.environ.get("FRED_API_KEY", "").strip()
OUT: list[str] = []


def p(*a):
    OUT.append(" ".join(str(x) for x in a))


def fred(sid: str, start: str = "2018-01-01") -> pd.Series:
    url = ("https://api.stlouisfed.org/fred/series/observations"
           f"?series_id={sid}&api_key={KEY}&file_type=json&observation_start={start}")
    obs = requests.get(url, timeout=60).json()["observations"]
    s = pd.Series({pd.Timestamp(o["date"]): o["value"] for o in obs})
    return pd.to_numeric(s.replace(".", pd.NA), errors="coerce").dropna().sort_index()


def episodes(flag: pd.Series, gap: int = 10) -> list[tuple[str, str, int]]:
    """把触发日合并成事件：两次触发相隔不超过 gap 个交易日算同一事件。"""
    idx = list(flag.index)
    pos = [i for i, v in enumerate(flag.values) if v]
    out, start, prev = [], None, None
    for i in pos:
        if start is None:
            start = prev = i
        elif i - prev > gap:
            out.append((str(idx[start].date()), str(idx[prev].date()), prev - start + 1))
            start = prev = i
        else:
            prev = i
    if start is not None:
        out.append((str(idx[start].date()), str(idx[prev].date()), prev - start + 1))
    return out


def part_sofr():
    p("=" * 20, "1. SOFR − IORB（2021-07-29 前用 IOER）")
    sofr, iorb, ioer = fred("SOFR"), fred("IORB", "2021-01-01"), fred("IOER")
    admin = pd.concat([ioer[ioer.index < iorb.index[0]], iorb]).sort_index()
    sp = ((sofr - admin.reindex(sofr.index, method="ffill")) * 100).dropna().round(1)
    p("样本", sp.index[0].date(), "→", sp.index[-1].date(), "共", len(sp), "个交易日")
    by = sp.groupby(sp.index.year)
    p("逐年：中位数 / 90% 分位 / 最大 / 高于 10bp 的天数")
    for y, g in by:
        p(f"  {y}: {g.median():6.1f} {g.quantile(.9):6.1f} {g.max():7.1f}  {int((g > 10).sum()):4d} 天 / {len(g)}")
    # 月末窗口：每月最后 1 个和下月第 1 个交易日
    month = pd.Series(sp.index.to_period("M"), index=sp.index)
    last_of_month = month != month.shift(-1)
    first_of_month = month != month.shift(1)
    me = (last_of_month | first_of_month).reindex(sp.index).fillna(False)
    p(f"高于 10bp 的天数：月末月初 {int((sp[me] > 10).sum())} 天（共 {int(me.sum())} 天），其余 {int((sp[~me] > 10).sum())} 天（共 {int((~me).sum())} 天）")
    above10, above15 = sp > 10, sp > 15

    def consec(flag, n):
        return flag.rolling(n).sum() == n

    variants = {
        "A 现行：连续 3 天 > 10bp": consec(above10, 3),
        "B 连续 5 天 > 10bp": consec(above10, 5),
        "C 连续 3 天 > 15bp": consec(above15, 3),
        "D 近 5 日中位数 > 10bp": sp.rolling(5).median() > 10,
        "E 近 10 日中位数 > 10bp": sp.rolling(10).median() > 10,
        "F 近 5 日中位数 > 15bp": sp.rolling(5).median() > 15,
        "G 近 20 日中有 10 天以上 > 10bp": above10.rolling(20).sum() >= 10,
        "J 连续 3 天 > 25bp": consec(sp > 25, 3),
        "K 连续 2 天 > 25bp": consec(sp > 25, 2),
        "H = E 或 J（10 日中位数 > 10bp，或连续 3 天 > 25bp）": (sp.rolling(10).median() > 10) | consec(sp > 25, 3),
        "I = E 或 K（10 日中位数 > 10bp，或连续 2 天 > 25bp）": (sp.rolling(10).median() > 10) | consec(sp > 25, 2),
    }
    for name, flag in variants.items():
        flag = flag.fillna(False)
        ep = episodes(flag)
        p(f"-- {name}: 触发 {int(flag.sum())} 天，{len(ep)} 次事件")
        for a, b, n in ep[:40]:
            seg = sp[a:b]
            p(f"     {a} → {b}（跨 {n} 个交易日，期间最高 {seg.max():.0f}bp，中位 {seg.median():.0f}bp）")
    p("最近 30 个交易日：", [f"{d.strftime('%m-%d')}:{v:.0f}" for d, v in sp.iloc[-30:].items()])
    for a, b in (("2018-12-24", "2019-01-10"), ("2019-06-26", "2019-07-24"), ("2020-03-09", "2020-03-25"),
                 ("2025-10-24", "2025-11-12"), ("2025-11-24", "2025-12-08"), ("2025-12-26", "2026-01-08")):
        p(f"{a} → {b}：", [f"{d.strftime('%m-%d')}:{v:.0f}" for d, v in sp[a:b].items()])
    p("10 日中位数的逐年最大值：", {int(y): float(g.max()) for y, g in sp.rolling(10).median().groupby(sp.index.year)})
    p("2019-09 前后：", [f"{d.strftime('%m-%d')}:{v:.0f}" for d, v in sp["2019-09-10":"2019-09-30"].items()])


def part_cape():
    p("=" * 20, "2. Shiller CAPE")
    log = sources.FetchLog()
    s = external.fetch_shiller_cape(log)
    if s is None:
        p("取不到"); return
    since90 = s[s.index >= "1990-01-01"]
    p("1990 年以来", len(since90), "个月：10%/25%/50%/75%/90%/95% 分位 =",
      [round(float(since90.quantile(q)), 1) for q in (.1, .25, .5, .75, .9, .95)], "最大", round(float(since90.max()), 1),
      "出现在", since90.idxmax().date())
    for yrs in (3, 5, 10):
        w = s.iloc[-12 * yrs:]
        p(f"近 {yrs} 年：高于 35 的月份 {int((w > 35).sum())}/{len(w)}，区间 {w.min():.1f}–{w.max():.1f}")
    p("最近 14 个月：", [f"{d.strftime('%Y-%m')}:{v:.1f}" for d, v in s.iloc[-14:].items()])
    page = requests.get(external.SHILLER_PAGE, headers=sources.UA, timeout=60).text
    link = re.findall(r'((?:https?:)?//img1\.wsimg\.com/blobby/go/[^"\'\s]+?/ie_data\.xls[^"\'\s]*)', page)[0]
    raw = pd.read_excel(io.BytesIO(requests.get("https:" + link if link.startswith("//") else link, headers=sources.UA,
                                                timeout=120).content), sheet_name="Data", header=None)
    p("表尾 6 行（日期、价格 P、CAPE）：")
    p(raw.dropna(how="all").iloc[-6:, [0, 1, 12]].to_string())


def part_fred_times():
    p("=" * 20, "3. FRED 各序列最近一次更新时间（美国中部时间）")
    for sid in sources.FRED_SERIES:
        try:
            j = requests.get(f"https://api.stlouisfed.org/fred/series?series_id={sid}&api_key={KEY}&file_type=json",
                             timeout=30).json()["seriess"][0]
            p(f"  {sid:14s} 最新数据 {j['observation_end']}  更新于 {j['last_updated']}  频率 {j['frequency_short']}")
        except Exception as e:  # noqa: BLE001
            p(f"  {sid}: {e!r}"[:160])
    p("本次分析运行时间（UTC）：", pd.Timestamp.utcnow())


def part_factset():
    p("=" * 20, "4. FactSet 报告里的收盘价句子")
    from pdfminer.high_level import extract_text
    for d in ("112026", "111326", "103026", "072426", "100226"):
        try:
            r = requests.get(external.FACTSET_URL.replace("{d:%m%d%y}", d), headers=sources.UA, timeout=60)
            t = re.sub(r"\s+", " ", extract_text(io.BytesIO(r.content)))
            hits = [t[max(0, m.start() - 110):m.end() + 60] for m in re.finditer(r"closing price", t)]
            p(f"-- {d}: {len(hits)} 处")
            for h in hits[:4]:
                p("    …" + h + "…")
        except Exception as e:  # noqa: BLE001
            p(f"-- {d}: {e!r}"[:160])


if __name__ == "__main__":
    second = os.environ.get("ANALYSIS_PART", "b")
    for fn in ((part_sofr, part_fred_times) if second == "b" else (part_sofr, part_cape, part_fred_times, part_factset)):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            p(f"[{fn.__name__} 失败] {e!r}")
    out = Path(__file__).resolve().parents[1] / "data" / "logs" / ("analysis_2026-12-04b.txt" if second == "b" else "analysis_2026-12-04.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(OUT) + "\n", encoding="utf-8")
    print("\n".join(OUT)[:3000])

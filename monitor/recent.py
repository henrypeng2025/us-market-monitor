"""最近几个交易日的日线小缓存：Yahoo 这次给的日线比以前取到过的旧时，用以前取到的补上。

为什么：Yahoo 有时会返回停在前一个交易日的日线，而且每一批各停各的。2026-12-15 晚上就是这样：
  美东 17:16–19:45  成分股和 ETF 是 12-15 的，VIX 还没更新
  美东 21:12–23:29  VIX 更新了，成分股和 ETF 却退回 12-14
  次日 06:47        成分股是 12-15 的，标普指数又退回 12-14
只靠"整份结果比上次差就不覆盖"，21:59 那次为了保住新的宽度，会把新的 VIX 一起拒掉。
所以在原始日线这一层补：每个代码各自留住取到过的最新几根，后面的计算都用补齐后的数据。

只存最近 KEEP_DAYS 个交易日；成分股只存收盘价（宽度只用收盘价）。全部是公开行情。
补之前核对口径：缓存和这次的数据要有共同的日期，共同日期上的收盘价比例要一致，否则不补。
比例一致但不等于 1，说明期间除权除息、复权口径变了，按比例把这次的历史价格换算过去再接上。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

KEEP_DAYS = 4            # 今天 + 前三天：要和这次的数据至少有一天重合才能核对口径
RATIO_TOL = 0.002        # 各共同日期上"缓存收盘 ÷ 这次收盘"的比例，彼此相差不超过 0.2%
PRICE = ["Open", "High", "Low", "Close"]
FIELDS = PRICE + ["Volume"]
GROUPS = {"index": FIELDS, "members": ["Close"]}      # index：指数和 ETF；members：标普 500 成分股


def load(path: Path) -> dict:
    """读缓存；没有文件、读不出来或格式不对都当作空缓存（等于没有这一步）。"""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return {g: {t: dict(rows) for t, rows in (raw.get(g) or {}).items()} for g in GROUPS}
    except (OSError, ValueError, AttributeError, TypeError):
        return {g: {} for g in GROUPS}


def save(path: Path, groups: dict[str, dict[str, pd.DataFrame]], cached: dict | None = None) -> None:
    """把每个代码最后 KEEP_DAYS 根日线写进缓存。一个代码一行，便于看改动。

    cached 是写之前的缓存：这次没取到的代码，或缓存比这次还新（没补上）的代码，保留缓存里原来的内容。
    """
    out = []
    for g, fields in GROUPS.items():
        merged = {t: rows for t, rows in ((cached or {}).get(g) or {}).items() if rows}
        for t, df in (groups.get(g) or {}).items():
            tail = df.iloc[-KEEP_DAYS:]
            rows = {str(d.date()): [_num(r[f]) for f in fields] for d, r in tail.iterrows() if pd.notna(r["Close"])}
            if rows and (t not in merged or max(rows) >= max(merged[t])):
                merged[t] = rows
        lines = [f"  {json.dumps(t)}: {json.dumps(merged[t], separators=(',', ':'))}" for t in sorted(merged)]
        out.append(f' {json.dumps(g)}: {{\n' + ",\n".join(lines) + "\n }")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{\n" + ",\n".join(out) + "\n}\n", encoding="utf-8")


def _num(x):
    if pd.isna(x):
        return None
    x = float(x)
    return int(x) if x == int(x) and abs(x) >= 1e6 else round(x, 4)


def fill(frames: dict[str, pd.DataFrame], cached: dict, group: str, cutoff) -> dict:
    """frames 里最后一根比缓存旧的代码，用缓存补到最新（原地修改）。cutoff 之后的日期不补。

    返回 {"filled": {代码: (原来的最后日期, 补到的日期)}, "rejected": {代码: 原因}}。
    """
    fields = GROUPS[group]
    limit = pd.Timestamp(cutoff)
    filled, rejected = {}, {}
    for t, rows in cached.items():
        df = frames.get(t)
        if df is None or df.empty:
            continue                        # 整个代码没取到：几根日线补不出均线，交给"保留上一次结果"处理
        old = pd.DataFrame.from_dict(rows, orient="index", columns=fields).astype(float)
        old.index = pd.to_datetime(old.index)
        old = old[(old.index <= limit) & old["Close"].notna()].sort_index()
        last = df.index[-1]
        new = old[old.index > last]
        if new.empty:
            continue
        common = old.index.intersection(df.index)
        if last not in common:
            rejected[t] = f"缓存和这次的数据接不上（这次停在 {last.date()}）"
            continue
        ratio = old.loc[common, "Close"] / df.loc[common, "Close"]
        f = float(ratio.loc[last])
        if not f > 0 or float((ratio / f - 1).abs().max()) > RATIO_TOL:
            rejected[t] = "重合日期的收盘价对不上"
            continue
        base = df.copy()
        if abs(f - 1) > 1e-4:               # 复权口径变了（除权除息）；很小的差别只是四舍五入
            base[PRICE] = base[PRICE] * f
        frames[t] = pd.concat([base, new.reindex(columns=base.columns)])
        filled[t] = (str(last.date()), str(new.index[-1].date()))
    return {"filled": filled, "rejected": rejected}


def describe(result: dict) -> str:
    """写进采集日志的一句话。"""
    parts = []
    by: dict = {}
    for t, key in result["filled"].items():
        by.setdefault(key, []).append(t)
    for (a, b), ts in sorted(by.items()):
        parts.append(f"{len(ts)} 个停在 {a}，用之前取到的补到 {b}（{'、'.join(sorted(ts)[:5])}{'等' if len(ts) > 5 else ''}）")
    if result["rejected"]:
        ts = sorted(result["rejected"])
        parts.append(f"{len(ts)} 个没有补：{ts[0]} {result['rejected'][ts[0]]}{'等' if len(ts) > 1 else ''}")
    return "；".join(parts)

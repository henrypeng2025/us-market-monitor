"""依据脚本：SPY 近 20 日净流入占净资产的历史分布，用来核对 fl_etf20 的计分锚点。

只能在能访问道富网站的环境运行（GitHub Actions）。结果写 data/logs/analysis_flows.txt。
用法：python tools/analyze_flows.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from monitor import external  # noqa: E402
from monitor.rules import ETF_FLOWS, READINGS  # noqa: E402
from monitor.sources import _get  # noqa: E402

out = []


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    out.append(s)


def main() -> int:
    n = ETF_FLOWS["score_window"]
    anchors = next(i[2] for d in READINGS["short_trend"]["dims"].values() for i in d[2] if i[0] == "fl_etf20")
    P(f"fl_etf20 现行锚点：{anchors}；窗口 {n} 日；计分篮子 {ETF_FLOWS['score_basket']}")
    funds = sorted({t for g in ETF_FLOWS["groups"].values() for t in g} | set(ETF_FLOWS["score_basket"]))
    frames = {}
    for t in funds:
        try:
            df = external.parse_ssga_navhist(_get(external.SSGA_NAVHIST.format(t.lower()), timeout=90).content)
            frames[t] = df
            fl = external.etf_daily_flows(df)
            big = fl[(fl.abs() / df["tna"].shift(1).reindex(fl.index)) > 0.25]
            P(f"{t}: {len(df)} 行，{df.index[0].date()} 至 {df.index[-1].date()}，净资产 {df['tna'].iloc[-1] / 1e9:.1f} 十亿美元"
              + (f"；单日净流入超过净资产 25% 的日子：{[str(d.date()) for d in big.index[-5:]]}" if len(big) else ""))
        except Exception as e:  # noqa: BLE001
            P(f"{t}: 失败 {e!r}"[:200])
    for t in ETF_FLOWS["score_basket"]:
        if t not in frames:
            P("计分篮子缺数据，无法统计")
            break
    else:
        flows = sum(external.etf_daily_flows(frames[t]) for t in ETF_FLOWS["score_basket"])
        tna = sum(frames[t]["tna"] for t in ETF_FLOWS["score_basket"])
        pct = (flows.rolling(n).sum() / tna.shift(n) * 100).dropna()
        P(f"\n{'、'.join(ETF_FLOWS['score_basket'])} 近 {n} 日净流入占 {n} 日前净资产（%）的分布：")
        P("起始     样本   p1     p5     p10    p25    p50    p75    p90    p95    p99    |值|>2 占比  落在锚点外占比")
        lo, hi = anchors[0][0], anchors[-1][0]
        for start in ("2005-01-01", "2012-01-01", "2016-01-01", "2021-01-01", "2024-01-01"):
            s = pct[pct.index >= start]
            q = s.quantile([.01, .05, .10, .25, .50, .75, .90, .95, .99])
            P(f"{start[:4]}起  {len(s):5d}  " + "  ".join(f"{v:5.2f}" for v in q) + f"   {(s.abs() > 2).mean() * 100:5.1f}%"
              f"      {((s < lo) | (s > hi)).mean() * 100:5.1f}%")
        P("最近 12 个数据日：" + "；".join(f"{d.date()} {v:+.2f}" for d, v in pct.tail(12).items()))
        # 与标普的关系：按净流入占比五等分，看之后 20 个交易日净值变化的中位数（只作描述）
        nav = frames[ETF_FLOWS["score_basket"][0]]["nav"]
        fwd = (nav.shift(-20) / nav - 1) * 100
        both = pd.DataFrame({"flow": pct, "fwd": fwd, "past": (nav / nav.shift(20) - 1) * 100}).dropna()
        both = both[both.index >= "2012-01-01"]
        both["bucket"] = pd.qcut(both["flow"], 5, labels=["最低 20%", "20–40%", "40–60%", "60–80%", "最高 20%"])
        P("\n2012 年起按净流入占比五等分（只作描述，不是回测）：同期 20 日净值变化中位数 / 之后 20 日净值变化中位数")
        for b, grp in both.groupby("bucket", observed=True):
            P(f"  {b}：净流入占比 {grp['flow'].min():+.2f} 至 {grp['flow'].max():+.2f}；同期 {grp['past'].median():+.2f}%；之后 {grp['fwd'].median():+.2f}%")
        P(f"净流入占比与同期 20 日净值变化的相关系数：{both['flow'].corr(both['past']):.2f}；与之后 20 日：{both['flow'].corr(both['fwd']):.2f}")
    (ROOT / "data" / "logs").mkdir(parents=True, exist_ok=True)
    (ROOT / "data" / "logs" / "analysis_flows.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

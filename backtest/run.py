"""回测入口：python -m backtest.run [--variant none|sector_proxy|all] [--start 1990-01-02] [--refresh]

输出到 backtest/results/<口径>/：summary.json（汇总统计）和 报告.md（给人看的中文报告）。
逐日结果只存本地缓存 backtest/.cache/，不进仓库。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from monitor.rules import RULES_VERSION
from monitor.run import json_safe

from . import data as bdata
from . import engine, evaluate, report

OUT = Path(__file__).resolve().parent / "results"
SNAP_DATES = ["2000-03-24", "2002-10-09", "2007-10-09", "2008-10-10", "2009-03-09", "2011-10-03", "2015-08-25",
              "2018-12-24", "2020-02-19", "2020-03-23", "2022-01-03", "2022-10-12", "2025-04-08"]
TITLES = {"none": "不含成分股宽度", "sector_proxy": "宽度用行业 ETF 代理", "norgate": "Norgate 历史成分股"}
NOTES = {"none": "成分股宽度指标记为缺失（免费数据只有当前成分股，算历史有幸存者偏差）。",
         "sector_proxy": "成分股宽度改用 9–11 只行业 SPDR 代算，1999 年以前没有，属于粗略代理。",
         "norgate": "成分股宽度按 Norgate 的历史成分股（含已退市股票）逐日计算；认沽/认购比、MOVE、VIX3M 在免费数据开始之前的历史"
                    "用 Norgate 补（找得到的话）；高收益和投资级利差 Norgate 没有，照旧缺失。"
                    "在用户电脑上运行，本报告只含汇总统计，不含任何逐日数据。"}
GAPS = {"none": "本版把这些指标记为缺失，短期、中期趋势和底部形成的覆盖率因此偏低。",
        "sector_proxy": "本版用行业 ETF 粗略代替，只有 9–11 个样本。",
        "norgate": "本版已用 Norgate 历史成分股。"}


def snapshot(df: pd.DataFrame) -> dict:
    out = {}
    for d in SNAP_DATES:
        ts = pd.Timestamp(d)
        sub = df[df.index <= ts]
        if sub.empty:
            continue
        row = sub.iloc[-1]
        out[str(sub.index[-1].date())] = {k: (None if pd.isna(row.get(k)) else row.get(k)) for k in
                                         ("short_trend", "mid_trend", "top_risk", "bottom", "systemic",
                                          "level_rule", "market_state", "tier")}
    return out


def code_hash() -> str:
    """影响逐日结果的代码（管线计分程序和回测的数据层、引擎）的指纹；没变就直接用缓存的逐日结果。"""
    import hashlib
    root = Path(__file__).resolve().parent.parent
    files = sorted((root / "monitor").glob("*.py")) + [root / "backtest" / "data.py", root / "backtest" / "engine.py"]
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()[:16]


def daily_results(raw: dict, variant: str, start: str, show_values: bool = True, extra_key=None):
    import pickle
    cache = bdata.CACHE / f"daily_{variant}.pkl"
    key = {"hash": code_hash(), "raw_created": raw.get("_created"), "start": start, "extra": extra_key}
    if cache.exists():
        with cache.open("rb") as f:
            saved = pickle.load(f)
        if saved.get("key") == key:
            print(f"[engine] {variant}：代码和数据都没变，使用缓存的逐日结果", flush=True)
            return saved["df"], saved["first_seen"]
    d = engine.build_data(raw, variant)
    df, first_seen = engine.run_engine(d, start=start, show_values=show_values)
    with cache.open("wb") as f:
        pickle.dump({"key": key, "df": df, "first_seen": first_seen}, f)
    return df, first_seen


def run_variant(raw: dict, log, variant: str, start: str) -> dict:
    df, first_seen = daily_results(raw, variant, start)
    return build_results(raw, log, variant, df, first_seen)


def build_results(raw: dict, log, variant: str, df: pd.DataFrame, first_seen: dict, private: bool = False) -> dict:
    """private=True（Norgate 数据）：不放任何逐日读数（关键日期抽查、大跌期间的月末读数），只留汇总统计。"""
    spx = raw["prices"]["^GSPC"]["Close"]
    spy = raw["prices"]["SPY"]["Close"]
    vix = raw["cboe"]["VIX"]
    dtb3 = raw["fred"].get("DTB3", pd.Series(dtype=float))
    from monitor.rules import READINGS
    all_ids = [i[0] for spec in READINGS.values() for _d, (_n, _w, items) in spec["dims"].items() for i in items]
    res = {
        "generated_utc": pd.Timestamp.now("UTC").strftime("%Y-%m-%d %H:%M UTC"),
        "rules_version": RULES_VERSION, "variant": variant, "variant_title": TITLES[variant],
        "variant_note": NOTES[variant], "variant_gap": GAPS[variant],
        "date_range": [str(df.index[0].date()), str(df.index[-1].date())], "days": int(len(df)),
        "coverage": evaluate.coverage_table(df),
        "indicator_first_dates": first_seen,
        "indicators_never": sorted(set(all_ids) - set(first_seen)),
        "trend_short": evaluate.eval_trend(df, spx, "short_trend", evaluate.H1M),
        "trend_mid": evaluate.eval_trend(df, spx, "mid_trend", evaluate.H3M),
        "top": evaluate.eval_top(df, spx, vix),
        "bottom": evaluate.eval_bottom(df, spx, vix),
        "systemic": evaluate.eval_systemic(df, spx),
        "strategy": evaluate.simulate(df, spy, spx, vix, dtb3),
        "private": private,
        "snapshots": {} if private else snapshot(df),
        "yearly": evaluate.yearly_profile(df),
        "state_diag": evaluate.state_diagnostics(df),
        "crisis_months": {} if private else evaluate.crisis_months(df),
        "state_share": {k: int(v) for k, v in df["market_state"].fillna("无").value_counts().items()},
        "tier_share": {str(int(k)): int(v) for k, v in df["tier"].dropna().value_counts().sort_index().items()},
        "fred_info": raw.get("fred_info", {}),
        "data_log": [{"source": e["source"], "ok": e["ok"], "last_date": e.get("last_date")} for e in log.entries],
    }
    if raw.get("norgate_extras") is not None:
        res["norgate_extras"] = raw["norgate_extras"]
        res["norgate_breadth"] = raw.get("norgate_breadth")
    if private:
        return res
    for y in res["yearly"]:
        print(f"[year] {y['year']} 覆盖率 短{y['cov_short_trend']:.0f} 中{y['cov_mid_trend']:.0f} 脆{y['cov_top_fragility']:.0f} "
              f"触{y['cov_top_trigger']:.0f} 底{y['cov_bottom']:.0f} 系{y['cov_systemic']:.0f}｜等级 {y['levels']}｜状态 {y['states']}"
              f"｜档位 {y['tiers']}｜平均仓位 {y['avg_exposure_pct']:.0f}%", flush=True)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", default="all", choices=["all", *engine.VARIANTS])
    ap.add_argument("--start", default="1990-01-02")
    ap.add_argument("--refresh", action="store_true", help="忽略缓存，重新下载全部数据")
    a = ap.parse_args(argv)
    raw, log = bdata.collect(refresh=a.refresh)
    if "^GSPC" not in raw.get("prices", {}) or "SPY" not in raw["prices"] or raw["cboe"].get("VIX") is None:
        print("核心数据（标普、SPY、VIX）缺失，停止", flush=True)
        return 1
    variants = engine.VARIANTS if a.variant == "all" else (a.variant,)
    for v in variants:
        res = run_variant(raw, log, v, a.start)
        out = OUT / v
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(json.dumps(json_safe(res), ensure_ascii=False, indent=1))
        (out / "报告.md").write_text(report.render(json_safe(res)), encoding="utf-8")
        print(f"[done] {v}：{res['date_range'][0]} 至 {res['date_range'][1]}，{res['days']} 天；结果写入 {out}", flush=True)
        for line in report.verdicts(json_safe(res)):
            print("  " + line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""主程序：采集 → 逐日计算（回填近半年）→ 计分 → 等级状态 → 写入 data/。

输出：
  data/latest.json            最新交易日的完整结果（报告优先读取）
  data/daily/YYYY-MM-DD.json  每个交易日一份
  data/history/readings.csv   逐日读数历史（live=1 为当天实时计算，live=0 为事后回填）
  data/logs/fetch_log.json    本次采集结果
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import external, sources
from .indicators import Data, compute
from .rules import LEVEL_NAMES, READINGS, RULES_VERSION
from .scoring import compute_reading, hard_triggers, run_level_state

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BACKFILL_DAYS = int(os.environ.get("BACKFILL_DAYS", "130"))


def collect() -> tuple[Data, sources.FetchLog]:
    log = sources.FetchLog()
    fred = {sid: sources.fetch_fred(sid, log, start="1990-01-01" if sid == "STLFSI4" else "2018-01-01")
            for sid in sources.FRED_SERIES}
    cboe = {name: sources.fetch_cboe(name, log) for name in sources.CBOE_SERIES}
    tickers = sorted(set(sources.INDEX_TICKERS + sources.SECTOR_SPDRS))
    prices = sources.fetch_yahoo(tickers, log, period="3y", label="Yahoo 指数与 ETF", strict=True)
    members = sources.fetch_sp500_list(log)
    constituents = sources.fetch_yahoo(members, log, period="2y", label="Yahoo 标普 500 成分股") if members else {}
    start = (datetime.now(timezone.utc) - pd.Timedelta(days=BACKFILL_DAYS * 7 // 5 + 70)).date()
    aaii = external.fetch_aaii(log)
    pcr = external.fetch_cboe_pcr(log, start)
    cape = external.fetch_shiller_cape(log)
    factset = external.fetch_factset(log, start)
    return Data(fred, cboe, prices, constituents, aaii=aaii, pcr=pcr, cape=cape, factset=factset), log


def indicator_table(ind: dict) -> dict:
    """把指标结果和规则合并成带名称、单位、得分的表。"""
    from .scoring import score_entry
    table = {}
    for rkey, spec in READINGS.items():
        for dkey, (dname, _w, items) in spec["dims"].items():
            for iid, iname, anchors, unit, src in items:
                e = ind.get(iid)
                s = score_entry(e, anchors)
                table[iid] = {
                    "reading": spec["name"], "dimension": dname, "name": iname, "unit": unit,
                    "anchors": anchors, "source_type": src,
                    "value": None if e is None else e.get("value"),
                    "data_date": None if e is None else e.get("data_date"),
                    "source": None if e is None else e.get("source"),
                    "score": None if s is None else round(s, 1),
                    "status": "ok" if s is not None else ("external" if src == "external" else "missing"),
                }
    return table


def provisional_state(hist: pd.DataFrame, extra: dict, ind: dict, level_rule: str | None,
                      top: float | None = None, top_cov: float | None = None) -> dict:
    """按说明书第 9 节、用中期趋势给出临时市场状态。

    牛市的转换信号之一是"顶部风险不低于 70 且中期趋势 4 周下降超过 10 分"；顶部风险总分现在由管线算出
    （融资余额缺失时脆弱度覆盖率约 83%），覆盖率低于 70% 时不据此改变状态。"""
    mt = hist["mid_trend"].dropna()
    spx = extra.get("key_levels", {}).get("^GSPC", {})
    slope = (ind.get("mt_spx200_slope20") or {}).get("value")
    a200 = (ind.get("br_above200") or {}).get("value")
    reasons = []
    if len(mt) < 20 or slope is None or a200 is None or not spx:
        return {"state": "数据不足", "reasons": ["中期趋势历史或 200 日线数据不足"]}
    above_ma = spx["close"] > spx["sma200"]
    last20, last30 = mt.iloc[-20:], mt.iloc[-30:]
    if (last20 >= 60).all() and above_ma and slope > 0 and a200 > 55:
        state = "牛市"
        reasons.append("中期趋势连续 20 日 ≥ 60，标普在上升的 200 日线上方，200 日线上方占比 > 55%")
        drop4w = mt.iloc[-1] - mt.iloc[-20]
        if top is not None and (top_cov or 0) >= 70 and top >= 70 and drop4w < -10:
            state = "趋势转换"
            reasons.append(f"顶部风险 {top:.1f} ≥ 70 且中期趋势 4 周下降 {-drop4w:.1f} 分，触发牛市的转换信号")
    elif (last20 <= 35).all() and not above_ma and slope < 0 and a200 < 40 and (
            (level_rule and int(level_rule[1]) >= 3) or ((ind.get("cr_hy3m_chg") or {}).get("value") or 0) > 0):
        state = "熊市"
        reasons.append("中期趋势连续 20 日 ≤ 35，标普在下降的 200 日线下方，宽度 < 40%，系统性风险 ≥ L3 或信用利差扩大")
    elif len(last30) >= 30 and last30.between(35, 60).all() and abs(slope) < 0.5:
        state = "震荡"
        reasons.append("中期趋势 30 日以上处于 35–60，200 日线 20 日变化不足 0.5%")
    else:
        state = "趋势转换或未定"
        reasons.append(f"不满足牛、熊、震荡的全部进入条件（中期趋势近 20 日区间 {last20.min():.0f}–{last20.max():.0f}，"
                       f"200 日线 20 日变化 {slope:.2f}%，200 日线上方占比 {a200:.0f}%）")
    return {"state": state, "reasons": reasons,
            "note": "临时判定：已计入顶部风险的转换条件；融资余额由报告补取后，报告按说明书第 9 节复核"}


def main() -> int:
    data, log = collect()
    spx = data.close("^GSPC")
    if spx is None or len(spx) < 260:
        print("标普 500 数据不足，停止", flush=True)
        (DATA / "logs").mkdir(parents=True, exist_ok=True)
        (DATA / "logs" / "fetch_log.json").write_text(json.dumps(log.entries, ensure_ascii=False, indent=1))
        return 1

    dates = list(spx.index[-BACKFILL_DAYS:])
    rows, daily = [], {}
    for asof in dates:
        ind, extra = compute(data, asof)
        readings = {k: compute_reading(k, ind) for k in READINGS}
        frag, trig = readings["top_fragility"]["score"], readings["top_trigger"]["score"]
        top = None if (frag is None or trig is None) else round(0.4 * frag + 0.6 * trig, 1)
        trg = hard_triggers(extra)
        rows.append({"date": asof, "systemic_score": readings["systemic"]["score"],
                     "systemic_coverage": readings["systemic"]["coverage"], "triggers": trg})
        daily[asof] = (ind, extra, readings, top, trg)
        print(f"[compute] {asof.date()} 短期 {readings['short_trend']['score']} 中期 {readings['mid_trend']['score']} "
              f"触发 {trig} 底部 {readings['bottom']['score']} 系统 {readings['systemic']['score']}", flush=True)
    rows = run_level_state(rows)

    # ---- 历史表 ----
    hist_rows = []
    for r in rows:
        ind, extra, readings, top, trg = daily[r["date"]]
        hist_rows.append({
            "date": str(r["date"].date()), "live": 0,
            "short_trend": readings["short_trend"]["score"], "mid_trend": readings["mid_trend"]["score"],
            "top_fragility": readings["top_fragility"]["score"], "top_trigger": readings["top_trigger"]["score"],
            "top_risk": top, "bottom": readings["bottom"]["score"], "systemic": readings["systemic"]["score"],
            "level_raw": r["level_raw"], "level_rule": r["level_rule"], "downgrade_days": r["downgrade_days"],
            "hard_triggers": "；".join(t["rule"] for t in trg),
            "cov_short": readings["short_trend"]["coverage"], "cov_mid": readings["mid_trend"]["coverage"],
            "cov_trigger": readings["top_trigger"]["coverage"], "cov_bottom": readings["bottom"]["coverage"],
            "cov_systemic": readings["systemic"]["coverage"],
            "spx_close": extra.get("spx_close"), "vix": extra.get("vix_close"), "sigma_pct": extra.get("sigma_pct"),
            "hy_oas": extra.get("hy_oas"), "above200": (extra.get("breadth") or {}).get("above200"),
        })
    hist_new = pd.DataFrame(hist_rows)
    # 只有定时运行（收盘后）算实时记录；推送测试和手动运行的结果仍算回填
    if os.environ.get("RUN_EVENT", "") == "schedule":
        hist_new.loc[hist_new.index[-1], "live"] = 1
    hpath = DATA / "history" / "readings.csv"
    hpath.parent.mkdir(parents=True, exist_ok=True)
    if hpath.exists():
        old = pd.read_csv(hpath, dtype={"date": str})
        keep_old = old[(old["live"] == 1) & (old["date"] != hist_new["date"].iloc[-1])]
        merged = pd.concat([hist_new[~hist_new["date"].isin(keep_old["date"])], keep_old,
                            old[~old["date"].isin(hist_new["date"]) & (old["live"] == 0)]])
    else:
        merged = hist_new
    merged = merged.sort_values("date").drop_duplicates("date", keep="first")
    merged.to_csv(hpath, index=False)

    # ---- 最新一日 ----
    last = rows[-1]
    asof = last["date"]
    ind, extra, readings, top, trg = daily[asof]
    hist_for_state = merged.copy()
    top_cov = min(readings["top_fragility"]["coverage"] or 0, readings["top_trigger"]["coverage"] or 0)
    state = provisional_state(hist_for_state, extra, ind, last["level_rule"], top=top, top_cov=top_cov)
    last_trigger_dates = {}
    for r in rows:
        for t in r["triggers"]:
            last_trigger_dates[t["rule"]] = str(r["date"].date())
    out = {
        "rules_version": RULES_VERSION,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asof": str(asof.date()),
        "note": "所有读数为数据管线按评分规则计算；status=external 的指标（FINRA 融资余额、ETF 资金流）需报告运行时上网补取后重新合成。回填历史（live=0）用的是当前已修订数据，非时点数据。",
        "readings": readings,
        "top_risk": {"score": top, "fragility": readings["top_fragility"]["score"], "trigger": readings["top_trigger"]["score"],
                     "note": "脆弱度没有有效指标，顶部风险总分无法计算" if top is None else ""},
        "systemic_level": {
            "rule_level": last["level_rule"], "rule_level_name": LEVEL_NAMES.get(last["level_rule"] or "", None),
            "weighted_level": last["level_raw"], "computed_level": last["level_computed"],
            "downgrade_progress": f"{last['downgrade_days']}/10", "hard_triggers_today": trg,
            "last_trigger_dates_in_window": last_trigger_dates,
            "window_start": str(rows[0]["date"].date()),
        },
        "provisional_state": state,
        "sigma_pct": extra.get("sigma_pct"),
        "key_levels": extra.get("key_levels"),
        "breadth": extra.get("breadth"),
        "extra": {k: v for k, v in extra.items() if k not in ("key_levels", "breadth")},
        "indicators": indicator_table(ind),
        "history_tail": merged.tail(15).to_dict(orient="records"),
        "fetch_log": log.entries,
    }
    (DATA / "daily").mkdir(parents=True, exist_ok=True)
    text = json.dumps(out, ensure_ascii=False, indent=1, default=str)
    (DATA / "latest.json").write_text(text)
    (DATA / "daily" / f"{asof.date()}.json").write_text(text)
    (DATA / "logs").mkdir(parents=True, exist_ok=True)
    (DATA / "logs" / "fetch_log.json").write_text(json.dumps(log.entries, ensure_ascii=False, indent=1))
    ok = sum(1 for e in log.entries if e["ok"])
    print(f"[done] asof {asof.date()}；采集 {ok}/{len(log.entries)} 成功；规则等级 {last['level_rule']}；"
          f"短期 {readings['short_trend']['score']} 中期 {readings['mid_trend']['score']} 系统 {readings['systemic']['score']}",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""重算引擎：逐个交易日调用管线的计分函数（monitor/，不做任何修改），算出当天的六个读数、风险等级、
市场状态和仓位档位。流程与 monitor/run.py 的 main() 相同，只是日期从 1990 年起、数据按公布日期喂入。

两种宽度口径（variant）：
  none          不用成分股宽度：免费数据只有当前的 503 只成分股，拿来算历史会有幸存者偏差，所以这些指标记为缺失，
                覆盖率照实降低（说明书第 12 节"不回填"）。
  sector_proxy  用 11 只行业 SPDR（2015 年前 9 只）代替成分股算 20/50/200 日线上方占比、新高新低和涨跌家数。
                这是粗略代理：只有 9–11 个样本，分数呈台阶状，结论要打折扣。买 Norgate 后换成真正的历史成分股。
"""
from __future__ import annotations

import time

import pandas as pd

from monitor import position
from monitor import state as mstate
from monitor.indicators import Data, compute
from monitor.rules import POSITION_TIERS, READINGS, RULES_VERSION
from monitor.run import top_risk_of
from monitor.scoring import compute_reading, hard_triggers, run_level_state
from monitor.sources import SECTOR_SPDRS

VARIANTS = ("none", "sector_proxy")          # 在 GitHub 上用免费数据跑的两种口径
LOCAL_VARIANTS = ("norgate",)                # 只在用户电脑上跑：宽度用 Norgate 历史成分股
READING_KEYS = list(READINGS)
EXPOSURE = {t["tier"]: t["exposure_cap"] for t in POSITION_TIERS}


class SectorProxyData(Data):
    """宽度改用行业 SPDR 计算。管线的宽度指标要求当天至少 400 只成分股，代理口径改为至少 9 只行业基金。"""

    def breadth(self):
        if self._breadth is not None:
            return self._breadth
        b = Data.breadth(self)
        if b is None:
            return None
        b = b.copy()
        ok = b["n"] >= 9
        b["n_proxy"] = b["n"]
        b["n"] = ok.map({True: 500, False: 0})
        self._breadth = b
        return b


class PrecomputedBreadthData(Data):
    """宽度直接用事先按历史成分股算好的逐日序列（Norgate），列与管线 Data.breadth() 相同。"""

    def __init__(self, *args, breadth: pd.DataFrame | None = None, **kw):
        super().__init__(*args, **kw)
        self._breadth = breadth

    def breadth(self):
        return self._breadth


def build_data(raw: dict, variant: str) -> Data:
    if variant not in VARIANTS + LOCAL_VARIANTS:
        raise ValueError(variant)
    prices = raw["prices"]
    if variant == "norgate":
        if raw.get("breadth") is None:
            raise ValueError("Norgate 口径需要 raw['breadth']")
        return PrecomputedBreadthData(raw["fred"], {k: v for k, v in raw["cboe"].items() if v is not None}, prices, {},
                                      aaii=raw.get("aaii"), pcr=raw.get("pcr"), cape=raw.get("cape"), factset=None,
                                      margin=raw.get("margin"), etf=raw.get("etf") or {}, breadth=raw["breadth"])
    if variant == "sector_proxy":
        cls, constituents = SectorProxyData, {t: prices[t] for t in SECTOR_SPDRS if t in prices}
    else:
        cls, constituents = Data, {}
    return cls(raw["fred"], {k: v for k, v in raw["cboe"].items() if v is not None}, prices, constituents,
               aaii=raw.get("aaii"), pcr=raw.get("pcr"), cape=raw.get("cape"), factset=None,
               margin=raw.get("margin"), etf=raw.get("etf") or {})


def run_engine(data: Data, start: str = "1990-01-02", end: str | None = None, progress: int = 500,
               show_values: bool = True) -> tuple[pd.DataFrame, dict]:
    """返回 (逐日结果, 每个指标第一次有分数的日期)。逐日结果只在内存和本地缓存里，不提交到仓库。"""
    spx = data.close("^GSPC")
    dates = spx.index[spx.index >= pd.Timestamp(start)]
    if end:
        dates = dates[dates <= pd.Timestamp(end)]
    rows, daily, first_seen = [], {}, {}
    t0 = time.time()
    for i, asof in enumerate(dates):
        ind, extra = compute(data, asof)
        readings = {k: compute_reading(k, ind) for k in READING_KEYS}
        top, top_cov = top_risk_of(readings)
        trg = hard_triggers(extra)
        rows.append({"date": asof, "systemic_score": readings["systemic"]["score"],
                     "systemic_coverage": readings["systemic"]["coverage"], "triggers": trg})
        for iid, e in ind.items():
            if iid not in first_seen and (e.get("value") is not None or e.get("fixed_score") is not None):
                first_seen[iid] = str(asof.date())
        lv = (extra.get("key_levels") or {}).get("^GSPC") or {}
        daily[asof] = {
            "readings": {k: (r["score"], r["coverage"], {d: v["score"] for d, v in r["dims"].items()})
                         for k, r in readings.items()},
            "top": top, "top_cov": top_cov,
            "close": lv.get("close"), "sma200": lv.get("sma200"),
            "slope": (ind.get("mt_spx200_slope20") or {}).get("value"),
            "above200": (ind.get("br_above200") or {}).get("value"),
            "hy3m_chg": (ind.get("cr_hy3m_chg") or {}).get("value"),
            "vix": extra.get("vix_close"),
        }
        if progress and (i + 1) % progress == 0 and not show_values:
            print(f"[engine] {i + 1}/{len(dates)}（{time.time() - t0:.0f} 秒）", flush=True)
        elif progress and (i + 1) % progress == 0:
            r = readings
            print(f"[engine] {i + 1}/{len(dates)} {asof.date()} 短期 {r['short_trend']['score']} 中期 {r['mid_trend']['score']} "
                  f"顶部 {top} 底部 {r['bottom']['score']} 系统 {r['systemic']['score']}（{time.time() - t0:.0f} 秒）", flush=True)
    rows = run_level_state(rows)

    state_days = []
    for r in rows:
        d = daily[r["date"]]
        rd = d["readings"]
        state_days.append({
            "date": str(r["date"].date()),
            "mid": rd["mid_trend"][0], "mid_cov": rd["mid_trend"][1],
            "top": d["top"], "top_cov": d["top_cov"],
            "bottom": rd["bottom"][0], "bottom_cov": rd["bottom"][1],
            "level_rule": r["level_rule"], "close": d["close"], "sma200": d["sma200"],
            "slope": d["slope"], "above200": d["above200"], "hy3m_chg": d["hy3m_chg"],
        })
    state_days = mstate.run_market_state(state_days)

    out = []
    for r, sd in zip(rows, state_days):
        d = daily[r["date"]]
        tier, lt, st = position.tier_of(r["level_rule"], sd["market_state"])
        row = {"date": r["date"], "rules_version": RULES_VERSION,
               "level_raw": r["level_raw"], "level_rule": r["level_rule"],
               "hard_triggers": "；".join(t["rule"] for t in r["triggers"]),
               "market_state": sd["market_state"], "state_event": sd["state_event"],
               "tier": tier, "exposure": None if tier is None else EXPOSURE[tier],
               "top_risk": d["top"], "top_cov": d["top_cov"],
               "spx_close": d["close"], "spx_sma200": d["sma200"], "vix": d["vix"]}
        for k, (score, cov, dims) in d["readings"].items():
            row[k] = score
            row[f"cov_{k}"] = cov
            for dk, dv in dims.items():
                row[f"dim_{k}_{dk}"] = dv
        out.append(row)
    df = pd.DataFrame(out).set_index("date")
    return df, first_seen

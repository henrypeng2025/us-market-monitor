"""第八组的免费数据试跑（在 GitHub Actions 上）：python -m backtest.try8

目的只是在发给用户之前，用真实的标普历史把第八组的程序跑一遍、查出问题。宽度用行业 SPDR 粗略代理
（1999 年以前没有），所以 R1、R3 和降仓模拟的结论不作数，正式结论以用户电脑上的 Norgate 版为准。
不看系统时的基础概率只用标普价格，和 Norgate 版完全相同。结果写到 backtest/results/free_group8/，只有汇总统计。
"""
from __future__ import annotations

import hashlib
import json
import pickle
import sys
import time
from pathlib import Path

from monitor.run import json_safe

from . import capture as bcap
from . import data as bdata
from . import engine
from . import group8 as G8
from . import group9 as G9
from . import metrics as M
from . import recombine as rc
from . import report8, report9

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "results" / "free_group8"
VARIANT = "sector_proxy"


def _hash() -> str:
    h = hashlib.sha256()
    for f in sorted((ROOT / "monitor").glob("*.py")) + [ROOT / "backtest" / n for n in ("capture.py", "data.py", "engine.py")]:
        h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()[:16]


def main(argv=None) -> int:
    t0 = time.time()
    raw, log = bdata.collect(refresh=False)
    if "^GSPC" not in raw.get("prices", {}) or "SPY" not in raw["prices"] or raw["cboe"].get("VIX") is None:
        print("核心数据（标普、SPY、VIX）缺失，停止", flush=True)
        return 1
    pkl = bdata.CACHE / f"capture_free_{VARIANT}.pkl"
    key = {"hash": _hash(), "raw": raw.get("_created")}
    cap = None
    if pkl.exists():
        with pkl.open("rb") as f:
            saved = pickle.load(f)
        if saved.get("key") == key:
            cap = saved["cap"]
            print("[try8] 逐日计分用缓存", flush=True)
    if cap is None:
        cap = bcap.capture(engine.build_data(raw, VARIANT), start="1990-01-02", label="（免费数据）")
        bdata.CACHE.mkdir(parents=True, exist_ok=True)
        with pkl.open("wb") as f:
            pickle.dump({"key": key, "cap": cap}, f)
    base = rc.apply(cap)
    spx = raw["prices"]["^GSPC"]["Close"]
    ctx = M.make_ctx(base.index, spx, raw["prices"]["SPY"]["Close"], raw["fred"].get("DTB3"))
    res = json_safe(G8.run(cap, base, ctx, spx_long=bdata.spx_long(log)))
    res["group9"] = json_safe(G9.run(cap, base, ctx))
    res["generated_utc"] = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    res["seconds"] = round(time.time() - t0)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    head = ["# 第八、九组免费数据试跑（只用来检查程序）\n",
            "> 宽度用行业 SPDR 粗略代理（1999 年以前没有），高收益利差 2023 年以前没有，所以 R1、R3 和降仓模拟的结论不作数，"
            "正式结论以你电脑上的 Norgate 版为准。不看系统时的基础概率只用标普价格，和 Norgate 版相同。"
            f"生成于 {res['generated_utc']}，用时 {round(res['seconds'] / 60)} 分钟。\n"]
    (OUT / "报告.md").write_text("\n".join(head + report9.render(res["group9"]) + report8.render(res)) + "\n",
                                 encoding="utf-8")
    print(f"[try8] 完成，写入 {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

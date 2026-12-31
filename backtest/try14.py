"""第十三、十四组和 CFTC 新算法的免费数据试跑（在 GitHub Actions 上）：python -m backtest.try14

目的是在发给用户之前，用真实的标普历史把程序跑一遍、查出问题。宽度用行业 SPDR 粗略代理（1999 年以前没有），
也没有代理版，所以第十三组整组、第十四组第 ④、⑤ 条的数字不作数，正式结论以用户电脑上的 Norgate 版为准。
例外：第十四组的逐次统计（第 ①、②、③ 条，含 1928–1949 年）和 CFTC 换月核对只用公开数据，和 Norgate 版相同。
结果写到 backtest/results/free_group14/，只有汇总统计。
"""
from __future__ import annotations

import json
import pickle
import sys
import time
from pathlib import Path

from monitor.run import json_safe

from . import capture as bcap
from . import cftc as bcftc
from . import data as bdata
from . import engine
from . import group13 as G13
from . import group14 as G14
from . import metrics as M
from . import recombine as rc
from . import report13, report14
from .try8 import VARIANT, _hash

OUT = Path(__file__).resolve().parent / "results" / "free_group14"


def main(argv=None) -> int:
    t0 = time.time()
    raw, log = bdata.collect(refresh=False)
    if "^GSPC" not in raw.get("prices", {}) or "SPY" not in raw["prices"] or raw["cboe"].get("VIX") is None:
        print("核心数据（标普、SPY、VIX）缺失，停止", flush=True)
        return 1
    data = engine.build_data(raw, VARIANT)
    pkl = bdata.CACHE / f"capture_free_{VARIANT}.pkl"       # 和 try8 同一份逐日计分缓存
    key = {"hash": _hash(), "raw": raw.get("_created")}
    cap = None
    if pkl.exists():
        with pkl.open("rb") as f:
            saved = pickle.load(f)
        if saved.get("key") == key:
            cap = saved["cap"]
            print("[try14] 逐日计分用缓存", flush=True)
    if cap is None:
        cap = bcap.capture(data, start="1990-01-02", label="（免费数据）")
        bdata.CACHE.mkdir(parents=True, exist_ok=True)
        with pkl.open("wb") as f:
            pickle.dump({"key": key, "cap": cap}, f)
    base = rc.apply(cap)
    ctx = M.make_ctx(base.index, raw["prices"]["^GSPC"]["Close"], raw["prices"]["SPY"]["Close"], raw["fred"].get("DTB3"))
    res = {"group14": json_safe(G14.run(cap, base, ctx, spx_long=bdata.spx_long(log))),
           "group13": json_safe(G13.run(cap, base, ctx, data.breadth())),
           "cftc": json_safe(bcftc.summary(bdata.fetch_cftc_history(log)))}
    res["generated_utc"] = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    res["total_seconds"] = round(time.time() - t0)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    head = ["# 第十三、十四组和 CFTC 新算法：免费数据试跑（主要用来检查程序）\n",
            "> 宽度用行业 SPDR 粗略代理（1999 年以前没有），高收益利差 2023 年以前没有，也没有代理版，所以第十三组整组、"
            "第十四组第 ④、⑤ 条的数字不作数，过没过关以你电脑上的 Norgate 版为准。第十四组的逐次统计（第 ①、②、③ 条，含 1928–1949 年）"
            f"和 CFTC 换月核对只用公开数据，和 Norgate 版相同。生成于 {res['generated_utc']}，用时 {res['total_seconds']} 秒。\n"]
    text = head + report14.render(res["group14"]) + report13.render(res["group13"]) + report13.render_cftc(res["cftc"], None, None)
    (OUT / "报告.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    print(f"[try14] 完成，写入 {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

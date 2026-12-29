"""只在 dev 分支用：拿真实数据，故意让 Yahoo 漏掉前一个交易日，看修好后的结果和不漏时是否一样。"""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from monitor import calendar_us, run, sources  # noqa: E402
import intraday_snapshot as S  # noqa: E402

os.environ.update(RUN_EVENT="schedule", RUN_SLOT="recheck", FORCE_WRITE="1")
last = calendar_us.last_closed_session(dt.datetime.now(S.ET))
gap = calendar_us.previous_session(last)
print(f"最新交易日 {last}，故意去掉 {gap}")

real, memo = sources.fetch_yahoo, {}
state = {"drop": False}


def fake(tickers, log, *a, **k):
    key = tuple(tickers)
    if key not in memo:
        memo[key] = real(tickers, log, *a, **k)
    else:
        log.add(k.get("label", "Yahoo"), True, "重用", str(last))
    out = {t: df.copy() for t, df in memo[key].items()}
    if state["drop"]:
        members = [t for t in out if t not in ("AAPL", "MSFT", "KO")] if len(out) > 100 else list(out)
        for t in members:
            out[t] = out[t][out[t].index != pd.Timestamp(gap)]
    return out


sources.fetch_yahoo = fake


def once(name, drop, cache=True):
    d = Path(tempfile.mkdtemp()) / "data"
    shutil.copytree(ROOT / "data", d)
    if not cache:
        (d / "cache" / "recent_bars.json").unlink()
        (d / "latest.json").unlink()
    run.DATA, state["drop"] = d, drop
    run.main()
    x = json.loads((d / "latest.json").read_text())
    print(f"\n== {name}：asof {x['asof']} 完整 {x['run']['complete']} {x['run']['issues']}")
    print("   提示", [w for w in x["run"]["warnings"] if "缺" in w])
    print("   ", {k: v["score"] for k, v in x["readings"].items()}, x["systemic_level"]["rule_level"], x["market_state"]["state"],
          x["position"]["exposure_cap_pct"], {k: x["breadth"][k] for k in ("above20", "above50", "above200", "n")} if x.get("breadth") else "宽度未给")
    return x


a = once("正常数据", False)
b = once("漏一天，有缓存", True)
once("漏一天，没有缓存", True, cache=False)
vals = lambda x: {k: v.get("value") for k, v in x["indicators"].items()}  # noqa: E731
diff = {k: (vals(a)[k], vals(b)[k]) for k in vals(a) if vals(a)[k] != vals(b)[k]}
print("\n管线：正常与补上之后，指标不同的有", len(diff), diff)
print("管线结论：", "一致" if a["readings"] == b["readings"] else "不一致")

# ---- 盘中快照 ----
raw, dl = S._download, {}


def fake_dl(tickers, **kw):
    key = (tuple(tickers), kw.get("interval"))
    if key not in dl:
        dl[key] = raw(tickers, **kw)
    df = dl[key]
    if snap["drop"] and kw.get("interval") == "1d" and df is not None:
        df = df[[d != gap for d in S.daily_dates(df)]]
    return df


S._download, snap = fake_dl, {"drop": False}
now = dt.datetime.combine(last, dt.time(15, 59), tzinfo=S.ET)
res = []
for drop in (False, True):
    snap["drop"] = drop
    o = Path(tempfile.mkdtemp())
    S.run(o, now)
    res.append(json.loads((o / "latest.json").read_text()))
n, g = res
print("\n快照说明：", g["notes"])
for r1, r2 in zip(n["confirmations"], g["confirmations"]):
    print("  ", "同" if r1 == r2 else "不同", r1["reading"], "|", r2["reading"], r1["verdict"], r2["verdict"])
print("  宽度", {k: (n["breadth"][k], g["breadth"][k]) for k in ("n_used", "advancers", "decliners", "up_volume_share")})
print("  行业", max(abs(x["pct"] - next(y["pct"] for y in g["sectors"] if y["etf"] == x["etf"])) for x in n["sectors"]))

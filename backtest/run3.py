"""第 3、4 次运行（设计说明书第 12.1 节）：第二到七组 + 代理版 + 第一组还差的几项检查；第 4 次运行加第八组（两种判断），第 5 次运行加第九组（确认后降仓、底部确认后加仓），第 6 次运行加第十组（市场状态改法和新仓位表），第 7 次运行把第十组换成第十一组（修正后复核），第 8 次运行加第十二组（确认天数），第 9 次运行加第十三组（底部确认为什么漏）、第十四组（L4、L5 换成价格确认）和 CFTC 新算法。

在用户电脑上由 local.py 调用。最耗时的是两次逐日计分（正式版、代理版各一次），结果缓存在本机
backtest/.cache/ 里；各组检验都在缓存的分数上重新组合，只输出汇总统计。
"""
from __future__ import annotations

import hashlib
import pickle
import time
from pathlib import Path

import pandas as pd

from monitor.rules import RULES_VERSION

from . import candidates as cands
from . import capture as bcap
from . import cftc as bcftc
from . import consistency
from . import data as bdata
from . import engine
from . import group8 as G8
from . import group9 as G9
from . import group11 as G11
from . import group12 as G12
from . import group13 as G13
from . import group14 as G14
from . import groups as G
from . import metrics as M
from . import proxy as bproxy
from . import recombine as rc

ROOT = Path(__file__).resolve().parent.parent
RUN3_VERSION = "run9-1"


def code_hash() -> str:
    h = hashlib.sha256()
    for sub in ("monitor", "backtest"):
        for f in sorted((ROOT / sub).glob("*.py")):
            if f.name in ("local.py", "report3.py", "report.py"):
                continue
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def cached_capture(raw: dict, name: str, key: dict, start: str, say) -> bcap.Capture:
    pkl = bdata.CACHE / f"capture_{name}.pkl"
    if pkl.exists():
        try:
            with pkl.open("rb") as f:
                saved = pickle.load(f)
            if saved.get("key") == key:
                say(f"      {name}：代码和数据都没变，用上次的逐日计分")
                return saved["cap"]
        except Exception:  # noqa: BLE001
            pass
    data = engine.build_data(raw, "norgate")
    cap = bcap.capture(data, start=start, label="（正式版）" if name == "norgate" else "（代理版）")
    bdata.CACHE.mkdir(parents=True, exist_ok=True)
    with pkl.open("wb") as f:
        pickle.dump({"key": key, "cap": cap}, f)
    return cap


def previous_bottom(name: str = "norgate") -> pd.Series | None:
    """上一次运行留在本机的逐日计分缓存里的底部形成（只在内存里用来核对第十三组，不写出）。
    要在 cached_capture 覆盖旧缓存之前读。没有缓存、或缓存就是这一版的，返回 None。"""
    pkl = bdata.CACHE / f"capture_{name}.pkl"
    if not pkl.exists():
        return None
    try:
        with pkl.open("rb") as f:
            saved = pickle.load(f)
        if (saved.get("key") or {}).get("v") == RUN3_VERSION:
            return None
        return rc.apply(saved["cap"])["bottom"]
    except Exception:  # noqa: BLE001
        return None


def run(merged: dict, log, extra: dict, ngd: dict, start: str = "1990-01-02", say=print,
        boot: int = 1000, quick: bool = False) -> dict:
    """返回第 3 次运行的全部汇总结果（只有汇总统计）。"""
    t0 = time.time()
    key = {"v": RUN3_VERSION, "code": code_hash(), "raw": merged.get("_created"), "norgate": ngd.get("created"),
           "start": start}
    say("\n[3/6] 正式版逐日计分（1990 年至今，只算一次，之后的方案都在这份结果上比较）。")
    prev_bottom = previous_bottom()
    cap = cached_capture(merged, "norgate", key, start, say)
    base = rc.apply(cap)
    selfcheck = bcap.sample_mismatch(cap, base)
    spx = merged["prices"]["^GSPC"]["Close"]
    spy = merged["prices"]["SPY"]["Close"] if "SPY" in merged["prices"] else None
    ctx = M.make_ctx(base.index, spx, spy, merged["fred"].get("DTB3"))
    res = {"version": RUN3_VERSION, "rules_version": RULES_VERSION,
           "date_range": [str(base.index[0].date()), str(base.index[-1].date())], "days": len(base),
           "selfcheck": {**selfcheck, **cap.checks}, "first_seen": cap.first_seen}

    say("\n[4/6] 第二到九组检验（几十个方案，每个一两秒；第九组是本次新增的确认后降仓、底部确认后加仓）。")
    cand, cand_info = cands.build(extra, base.index)
    res["candidates_info"] = cand_info
    raw_cftc = (extra or {}).get("cftc")
    try:
        res["cftc"] = bcftc.summary(raw_cftc if isinstance(raw_cftc, pd.DataFrame) else None)
    except Exception as e:  # noqa: BLE001
        res["cftc"] = {"note": f"出错：{type(e).__name__}: {e}"[:200]}
    long = bdata.spx_long(log)
    steps = [("group2", lambda: G.group2(base, ctx)), ("group3", lambda: G.group3(cap, ctx, base)),
             ("group4", lambda: G.group4(base, ctx)), ("group5", lambda: G.group5(cap, ctx, base)),
             ("group6", lambda: G.group6(cap, ctx, base, cand, n_boot=200 if quick else 500)),
             ("group7", lambda: G.group7(base, ctx, n_boot=200 if quick else boot, n_rand=200 if quick else boot)),
             ("group8", lambda: G8.run(cap, base, ctx, boot=200 if quick else boot, n_perm=1000 if quick else G8.N_PERM,
                                       spx_long=long)),
             ("group9", lambda: G9.run(cap, base, ctx, boot=200 if quick else boot))]
    for name, f in steps:
        t1 = time.time()
        try:
            res[name] = f()
        except Exception as e:  # noqa: BLE001
            res[name] = {"error": f"{type(e).__name__}: {e}"[:300]}
        say(f"      {name} 完成（{time.time() - t1:.0f} 秒）")
    res["coverage"] = _coverage(base)

    say("\n[5/6] 代理版：2007 年以前缺数据的指标换成代理，再计分一次；然后跑第十一到十四组。")
    pcap = pbase = None
    try:
        praw, prow, cut = bproxy.build(merged, extra, ngd.get("extras", {}))
        res["proxy_checks"] = prow
        pkey = dict(key, proxy=[r["proxy"] for r in prow if r.get("used")])
        pcap = cached_capture(praw, "proxy", pkey, start, say)
        pcap = bproxy.drop_pre_original(pcap, cut)
        pbase = rc.apply(pcap)
        res["proxy"] = {"group2": G.group2(pbase, ctx), "group4": G.group4(pbase, ctx), "coverage": _coverage(pbase),
                        "first_seen": pcap.first_seen,
                        "group6": _proxy_group6(pcap, ctx, pbase, cand)}
    except Exception as e:  # noqa: BLE001
        res["proxy"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        pcap = pbase = None

    say("      第十一组：现行规则、现行规则加修断、XC+E2 加修断（正式版 + 代理版）和新仓位表的代价。")
    t1 = time.time()
    try:
        res["group11"] = G11.run(cap, base, ctx, pcap, pbase)
    except Exception as e:  # noqa: BLE001
        res["group11"] = {"error": f"{type(e).__name__}: {e}"[:300]}
    say(f"      group11 完成（{time.time() - t1:.0f} 秒）")

    say("      第十二组：XC+E2 加修断的三处“连续 20 天”换成 15 天、10 天、20 天里 17 天、只改熊市入口 10 天，逐个比较。")
    t1 = time.time()
    try:
        res["group12"] = G12.run(cap, base, ctx, pcap, pbase)
    except Exception as e:  # noqa: BLE001
        res["group12"] = {"error": f"{type(e).__name__}: {e}"[:300]}
    say(f"      group12 完成（{time.time() - t1:.0f} 秒）")

    say("      第十三组：底部确认为什么漏掉一半以上，三种改法比一比（第 9 次运行新增）。")
    t1 = time.time()
    try:
        res["group13"] = G13.run(cap, base, ctx, merged["breadth"], pcap, pbase, prev_bottom=prev_bottom)
    except Exception as e:  # noqa: BLE001
        res["group13"] = {"error": f"{type(e).__name__}: {e}"[:300]}
    say(f"      group13 完成（{time.time() - t1:.0f} 秒）")

    say("      第十四组：L4、L5 换成价格确认，三个候选对 v0.5（第 9 次运行新增，要随机挪动几千次，约几分钟）。")
    t1 = time.time()
    try:
        res["group14"] = G14.run(cap, base, ctx, pcap, pbase, spx_long=long, n_random=100 if quick else G14.N_RANDOM,
                                 boot=200 if quick else boot)
    except Exception as e:  # noqa: BLE001
        res["group14"] = {"error": f"{type(e).__name__}: {e}"[:300]}
    say(f"      group14 完成（{time.time() - t1:.0f} 秒）")

    say("\n[6/6] 和每日管线对数（从公开仓库下载管线记录）。")
    live, daily = consistency.fetch_live(log)
    res["consistency"] = consistency.compare(base, cap, live, daily)
    res["seconds"] = round(time.time() - t0)
    return res


def _proxy_group6(pcap, ctx, pbase, cand) -> list:
    """第六组的方案在代理版上再跑一遍，重点看 2000–2002 年。"""
    out = []
    for q, label, sch in G.alternatives(cand):
        if q not in ("熊市出口", "牛熊宽度线", "系统性风险参与定档"):
            continue
        df = rc.apply(pcap, sch)
        out.append({"question": q, "label": label, "crisis_2000": G._window_tier(df, ctx, "2000-03-01", "2002-12-31"),
                    "crisis_2000_base": G._window_tier(pbase, ctx, "2000-03-01", "2002-12-31"),
                    "tier_1993": G._tier_brief(M.tier(df, ctx, "1993-02-01")),
                    "tier_1993_base": G._tier_brief(M.tier(pbase, ctx, "1993-02-01")),
                    "state_2000": _window_state(df, "2000-03-24", "2002-12-31"),
                    "state_2000_base": _window_state(pbase, "2000-03-24", "2002-12-31")})
    return out


def _window_state(df, a, b) -> dict:
    """一段时间里判熊市的天数、占比，以及从起点算第几个交易日第一次判熊市（档位在代理版 2002 年以前没有，只能看状态）。"""
    st = df["market_state"].fillna("未定")
    w = st[(st.index >= pd.Timestamp(a)) & (st.index <= pd.Timestamp(b))]
    if not len(w):
        return {}
    bear = w == "熊市"
    first = int(bear.to_numpy().argmax()) if bear.any() else None
    return {"days": int(len(w)), "bear_days": int(bear.sum()), "bear_pct": round(float(bear.mean() * 100), 1),
            "unknown_days": int((w == "未定").sum()), "first_bear_day": first}


def _coverage(df) -> dict:
    out = {}
    for k in rc.READING_KEYS:
        ok = df[f"cov_{k}"] >= 70
        out[k] = {"first_ok": str(ok[ok].index[0].date()) if ok.any() else None,
                  "by_decade": {f"{y}0 年代": round(float(v * 100), 1)
                                for y, v in ok.groupby(ok.index.year // 10).mean().items()}}
    st = df["market_state"].fillna("未定")
    known = st != "未定"
    out["market_state"] = {"first_known": str(known[known].index[0].date()) if known.any() else None}
    tier = df["tier"].notna()
    out["tier"] = {"first": str(tier[tier].index[0].date()) if tier.any() else None}
    return out

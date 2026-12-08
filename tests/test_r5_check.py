"""R5 下跌确认提示（tools/r5_check.py）：急跌后成立、确认没过不报、站上 50 日线 10 天解除、只读不写。"""
import csv
import importlib.util
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("r5_check", ROOT / "tools/r5_check.py")
r5 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r5)


def _write(root: Path, closes, vix, bottom=10.0, above200=50.0):
    (root / "data/history").mkdir(parents=True)
    (root / "data/daily").mkdir()
    idx = pd.bdate_range("2025-01-01", periods=len(closes))
    with open(root / "data/history/readings.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "live", "spx_close", "vix", "above200", "bottom", "cov_bottom"])
        for d, c, v in zip(idx, closes, vix):
            w.writerow([d.date(), 1, c, v, above200, bottom, 100])
    (root / "data/latest.json").write_text(json.dumps({"asof": str(idx[-1].date())}), encoding="utf-8")
    return [str(d.date()) for d in idx]


def _crash(rebound_days):
    up = [100 * 1.001 ** i for i in range(120)]
    peak = up[-1]
    down = [peak * (1 - 0.012 * (i + 1)) for i in range(10)]            # 10 天跌约 12%
    flat = [down[-1]] * 5
    back = [down[-1] * 1.01 ** (i + 1) for i in range(rebound_days)]   # 反弹，迟早站上 50 日线
    closes = up + down + flat + back
    vix = [15.0] * 120 + [36.0] * 10 + [25.0] * (5 + rebound_days)
    return closes, vix


def test_fires_after_sharp_drop(tmp_path):
    closes, vix = _crash(0)
    dates = _write(tmp_path, closes, vix)
    res = r5.compute(tmp_path)
    assert res["status"] == "成立"
    assert res["trigger"]["conf"]["R4"]["ok"] is True
    assert res["trigger"]["depth_pct"] >= 10
    assert res["since"] in dates[120:130]
    assert "下跌确认提示 R5：成立" in r5.text(res)


def test_no_confirmation_no_alert(tmp_path):
    closes, _ = _crash(0)
    _write(tmp_path, closes, [20.0] * len(closes))                      # VIX 不到 30，R2/R3 没有数据
    res = r5.compute(tmp_path)
    assert res["status"] == "未成立"
    assert "未成立" in r5.text(res)


def test_released_after_ten_days_above_sma50(tmp_path):
    closes, vix = _crash(40)
    _write(tmp_path, closes, vix)
    res = r5.compute(tmp_path)
    assert res["status"] == "未成立"
    assert res["last_release"]["why"] in ("连续 10 个交易日收在 50 日线之上", "标普创 52 周新高，回调结束")


def test_bottom_60_releases(tmp_path):
    closes, vix = _crash(0)
    _write(tmp_path, closes, vix)
    p = tmp_path / "data/history/readings.csv"
    rows = list(csv.reader(open(p, encoding="utf-8")))
    rows[-1][5] = "65"                                                   # 最后一天底部形成到 65
    with open(p, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)
    res = r5.compute(tmp_path)
    assert res["status"] == "未成立"
    assert res["last_release"]["why"] == "底部形成到 60"


def test_read_only(tmp_path):
    closes, vix = _crash(0)
    _write(tmp_path, closes, vix)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    r5.compute(tmp_path)
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after

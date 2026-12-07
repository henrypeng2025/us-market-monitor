"""第九组（确认后降仓、底部确认后加仓）：仓位路径的开关、融资加仓的期限、整组在假数据上跑通。"""
import numpy as np

from backtest import group9 as G9
from backtest import report9
from tests.test_group8 import world  # noqa: F401  （共用第八组测试的假数据）


def _arrays(n=400):
    px = np.full(n, 100.0)
    sma = np.full(n, 101.0)          # 一直在 50 日线之下
    return px, sma, np.zeros(n, bool), np.zeros(n, bool), np.zeros(n, bool)


def test_cut_and_release_by_50dma():
    px, sma, entry, extra, b60 = _arrays()
    entry[10] = True
    px[100:] = 105.0                  # 第 100 天起站上 50 日线
    e, on_a, on_b = G9.exposure_path(entry, extra, px, sma, b60, 0.4, "A")
    assert e[9] == 1.0 and e[10] == 0.4 and on_a[10:100].all()
    assert e[108] == 0.4 and e[109] == 1.0                 # 连续 10 天站上才解除
    assert not on_b.any() and e.max() == 1.0


def test_bottom_boost_holds_until_trend_breaks():
    px, sma, entry, extra, b60 = _arrays()
    entry[10] = True
    b60[50] = True
    px[51:200] = 105.0                # 底部之后站上 50 日线，趋势向上
    e, on_a, on_b = G9.exposure_path(entry, extra, px, sma, b60, 0.2, "B")
    assert e[49] == 0.2 and e[50] == G9.BOOST
    assert on_b[50:209].all()                                  # 不是固定 6 个月：趋势没坏就一直拿着
    assert e[208] == G9.BOOST and e[209] == 1.0                # 第 200 天起跌回 50 日线下，连续第 10 天减回
    ea, _a, onb_a = G9.exposure_path(entry, extra, px, sma, b60, 0.2, "A")
    assert ea[50] == 1.0 and not onb_a.any()                   # A 不融资


def test_no_reboost_until_bottom_signal_resets():
    px, sma, entry, extra, b60 = _arrays()
    b60[20:40] = True                 # 底部信号持续了 20 天，期间一直在 50 日线之下
    b60[100] = True                   # 回落后重新达到 60
    e, _a, on_b = G9.exposure_path(entry, extra, px, sma, b60, 0.4, "B")
    assert on_b[20:30].all() and not on_b[30:100].any()        # 第 10 天趋势走坏减回；信号还亮着也不立刻再加
    assert on_b[100]


def test_new_cut_overrides_boost_and_extra_exit():
    px, sma, entry, extra, b60 = _arrays()
    b60[20] = True
    px[21:60] = 105.0                 # 底部之后站上 50 日线；第 60 天跌回下方并报警
    entry[60] = True
    extra[90] = True
    e, on_a, on_b = G9.exposure_path(entry, extra, px, sma, b60, 0.6, "B")
    assert e[59] == G9.BOOST and e[60] == 0.6               # 融资期间又报警，按报警降仓
    assert e[89] == 0.6 and e[90] == 1.0                    # 回调结束 / 等级回到 L3 以下就解除
    assert not on_b[60:].any()


def test_group9_runs_on_fake_world(world):  # noqa: F811
    cap, base, ctx = world
    res = G9.run(cap, base, ctx, boot=30)
    assert len(res["rows"]) == G9.N9 == 18 and abs(res["definition"]["need"] - (1 - 0.05 / 18)) < 1e-4
    for r in res["rows"]:
        for k in ("select", "validate", "all", "select_bh", "validate_bh", "all_bh", "checks", "loo", "crises", "overlay"):
            assert k in r, k
        assert set(r["checks"]) == {"two_periods", "cagr_gap", "bootstrap", "leave_one_out"}
        assert r["adopt"] == all(r["checks"].values())
    text = "\n".join(report9.render(res))
    for h in ("第九组", "9.1 结论", "9.2", "9.3", "9.4"):
        assert h in text, h

"""全局测试设置。"""
import pytest


@pytest.fixture(autouse=True)
def _no_observation_network(request, monkeypatch):
    """整次运行的测试（monitor.run.main）不去真的下载观察数据（日元、CFTC），换成固定的空结果。
    test_observe.py 自己测这部分，不替换。"""
    if request.module.__name__.endswith("test_observe"):
        return
    from monitor import observe
    monkeypatch.setattr(observe, "build", lambda log, cutoff: {"note": observe.NOTE, "jpy": None,
                                                               "cftc_asset_mgr_spx": None})

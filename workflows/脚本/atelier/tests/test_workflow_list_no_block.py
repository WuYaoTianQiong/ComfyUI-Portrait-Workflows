"""`/workflows` 列工作流不能在请求路径上等 object_info 联网。

冷启动拉 ComfyUI 的 `/object_info` 实测约 3 秒（3156 个节点的大响应 + 首次
SSLContext）。它只影响 widget 顺序和必填默认值，拿不到有既有降级路径，
所以列表接口必须走"只读缓存"，而不是每次请求干等 3 秒。
"""

import app.services.comfyui_client as client
from app.services import workflow_parser as P


def test_list_mode_never_hits_network(monkeypatch):
    """列表模式内即使缓存为空也不触发联网，直接返回空 dict。"""
    from app.services.comfyui_client import get_object_info_if_cached

    monkeypatch.setattr(client, "_object_info", None)
    monkeypatch.setattr(client, "_object_info_at", 0.0)

    called = {"n": 0}

    def _boom(*_a, **_k):
        called["n"] += 1
        raise AssertionError("列表模式下不该联网拉 object_info")

    monkeypatch.setattr(client, "get_sync_client", _boom)

    with P.cached_object_info_only():
        assert P._object_info_for_parse() == {}
    assert called["n"] == 0
    assert get_object_info_if_cached() == {}


def test_list_mode_is_thread_local(monkeypatch):
    """列表模式只影响当前线程：生成线程仍要拿到完整 object_info 补默认值。"""
    import threading

    fake = {"KSampler": {"input": {"required": {}}}}
    monkeypatch.setattr(client, "_object_info", fake)
    monkeypatch.setattr(client, "_object_info_at", __import__("time").monotonic())

    seen: dict[str, object] = {}

    def worker():
        with P.cached_object_info_only():
            seen["inside"] = P._object_info_for_parse()

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    seen["outside"] = P._object_info_for_parse()

    assert seen["inside"] == fake
    assert seen["outside"] == fake
    # 上下文退出后本线程恢复完整路径
    assert getattr(P._list_mode, "cached_only", False) is False


def test_cached_object_info_returns_cache_only(monkeypatch):
    """缓存有效时直接返回，缓存过期也不联网（交给预热线程）。"""
    import time

    fake = {"A": {}}
    monkeypatch.setattr(client, "_object_info", fake)
    monkeypatch.setattr(client, "_object_info_at", time.monotonic())
    assert client.get_object_info_if_cached() == fake

    monkeypatch.setattr(client, "_object_info_at", time.monotonic() - 10_000)
    assert client.get_object_info_if_cached() == {}


def test_api_workflows_list_is_fast_without_object_info(api, monkeypatch):
    """列表接口在 object_info 不可用时也要立刻返回（走降级路径）。"""
    monkeypatch.setattr(client, "_object_info", None)
    monkeypatch.setattr(client, "_object_info_fail_until", 10**12)  # 模拟拉取失败

    import time

    started = time.monotonic()
    res = api.get("/api/workflows")
    elapsed = time.monotonic() - started

    assert res.status_code == 200
    assert elapsed < 2.0, f"列工作流耗时 {elapsed:.2f}s，说明又在等 object_info"

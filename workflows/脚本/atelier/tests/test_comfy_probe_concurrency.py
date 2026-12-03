"""ComfyUI 探活并发去重。

缓存过期那一刻会有多个轮询/多个页面同时进来。原先每个都自己去探一次
（5s × 2 次重试），实测同一秒里几个请求各卡 10 秒，用户看到"整站卡死"。
"""

import threading
import time

import app.services.comfyui_client as C


def _reset(monkeypatch):
    monkeypatch.setattr(C, "_online_cache", None)
    # 锁必须是全新的，避免别的用例留下锁状态
    monkeypatch.setattr(C, "_online_probe_lock", threading.Lock())


def test_concurrent_probes_are_deduplicated(monkeypatch):
    """10 个线程同时问 -> 只真正探活一次。"""
    _reset(monkeypatch)
    calls = {"n": 0}

    def slow_probe(timeout=5.0, retries=2):
        calls["n"] += 1
        time.sleep(0.3)
        return True

    monkeypatch.setattr(C, "_probe_online", slow_probe)

    results = []

    def worker():
        results.append(C.is_online())

    threads = [threading.Thread(target=worker) for _ in range(10)]
    started = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.time() - started

    assert calls["n"] == 1, f"并发探活了 {calls['n']} 次，应该只探一次"
    assert all(results)
    # 10 次串行探活要 3 秒；去重后应该 ≈ 一次
    assert elapsed < 1.5, f"总耗时 {elapsed:.2f}s，说明没去重"


def test_cache_hit_does_not_probe(monkeypatch):
    _reset(monkeypatch)
    calls = {"n": 0}
    monkeypatch.setattr(
        C, "_probe_online", lambda **kw: (calls.__setitem__("n", calls["n"] + 1), True)[1])
    monkeypatch.setattr(C, "_online_cache", (time.monotonic(), True))

    for _ in range(5):
        assert C.is_online() is True
    assert calls["n"] == 0


def test_stale_cache_falls_back_without_waiting_when_lock_held(monkeypatch):
    """探活卡住时，后到的请求按上次结果快速返回，不叠成十几秒。"""
    _reset(monkeypatch)
    monkeypatch.setattr(C, "_online_cache", (time.monotonic() - 10_000, True))

    held = C._online_probe_lock.acquire()  # 模拟别的线程正在探
    try:
        started = time.time()
        assert C.is_online() is True, "应回退到上次结果"
        elapsed = time.time() - started
        assert elapsed < C._ONLINE_PROBE_WAIT + 0.5, f"等待 {elapsed:.2f}s 过久"
    finally:
        if held:
            C._online_probe_lock.release()


def test_status_endpoint_not_blocked_by_probe(api, monkeypatch):
    """/system/status 在探活卡住时也要快速返回。

    把两个 ComfyUI 调用都打桩：不打桩就是在测真实连接（含首次 SSLContext
    与超时），测的就不是"探活去重"这件事了。
    """
    _reset(monkeypatch)
    # 有旧结果，但已过期 -> 会尝试探活
    monkeypatch.setattr(C, "_online_cache", (time.monotonic() - 10_000, True))
    monkeypatch.setattr(
        C, "_queue_snapshot",
        (time.monotonic(), {"queue_running": [], "queue_pending": []}))
    probes = {"n": 0}

    def slow_probe(timeout=5.0, retries=2):
        probes["n"] += 1
        time.sleep(0.8)
        return True

    monkeypatch.setattr(C, "_probe_online", slow_probe)

    started = time.time()
    res = api.get("/api/system/status")
    elapsed = time.time() - started

    assert res.status_code == 200
    # 只该等一次探活（或拿旧结果立即返回），绝不该叠加
    assert probes["n"] <= 1
    assert elapsed < 1.6, f"/system/status 耗时 {elapsed:.2f}s，探活被放大了"


def test_queue_snapshot_is_cached(monkeypatch):
    """状态栏读队列走 2 秒快照，不每次实时查询。"""
    monkeypatch.setattr(C, "_queue_snapshot", None)
    calls = {"n": 0}

    def fake_fetch(url, timeout=5):
        calls["n"] += 1
        return {"queue_running": [], "queue_pending": []}

    monkeypatch.setattr(C, "fetch_json", fake_fetch)
    for _ in range(5):
        C.get_queue_snapshot()
    assert calls["n"] == 1, f"队列被查了 {calls['n']} 次，快照没生效"

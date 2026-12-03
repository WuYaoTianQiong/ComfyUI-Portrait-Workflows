"""度量层：滚动窗口口径、慢调用告警、接口与 SSE 计数。

这一层是「发现」的基础设施，所以测试重点不是"函数能跑"，而是：
- 分位数口径不能被随手改（p95 用来判"这一轮是否拖住了进度"）；
- 观测绝不能影响业务（异常路径也要记，且不能把异常吞掉）；
- 同一个慢名字不能刷爆日志（ComfyUI 慢是常态时的可行性前提）。
"""
import logging

import pytest

from app.services import metrics


@pytest.fixture(autouse=True)
def _clean_metrics():
    metrics.reset()
    yield
    metrics.reset()


def test_summary_reports_percentiles_between_samples():
    for value in (10, 20, 30, 40, 1000):
        metrics.observe("writer.round", value)

    item = metrics.summary()["timings"]["writer.round"]
    assert item["n"] == 5
    assert item["last_ms"] == 1000
    assert item["max_ms"] == 1000
    assert item["p50_ms"] == 30          # 中位数看常态
    assert item["p95_ms"] == 1000        # 尾部看最坏，别被平均值抹平
    assert item["avg_ms"] == pytest.approx(220.0)


def test_timed_records_duration_even_when_block_raises():
    with pytest.raises(RuntimeError):
        with metrics.timed("comfy.push"):
            raise RuntimeError("ComfyUI 拒绝")

    assert metrics.summary()["timings"]["comfy.push"]["n"] == 1


def test_slow_call_warns_once_per_window(caplog):
    caplog.set_level(logging.WARNING, logger="atelier.metrics")
    metrics.observe("comfy.queue", 5000, budget_ms=1500)
    metrics.observe("comfy.queue", 5000, budget_ms=1500)

    slow = [r for r in caplog.records if "慢调用" in r.getMessage()]
    assert len(slow) == 1, "同一名字的慢告警要被节流，否则慢的时候日志先被刷爆"


def test_counters_and_gauges_are_separate_from_timings():
    metrics.incr("sse.publish")
    metrics.incr("sse.publish")
    metrics.set_gauge("sse.subscribers", 3)

    snap = metrics.summary()
    assert snap["counters"]["sse.publish"] == 2
    assert snap["gauges"]["sse.subscribers"] == 3
    assert "sse.publish" not in snap["timings"]


def test_log_summary_only_lists_observed_names():
    metrics.observe("writer.round", 1200)
    metrics.incr("sse.publish", 7)

    line = metrics.log_summary("测试汇总")
    assert "测试汇总" in line
    assert "writer.round p95=1200ms" in line
    assert "sse.publish=7" in line
    assert "comfy.queue" not in line


def test_metrics_endpoint_reads_memory_only(api):
    """接口只读内存：不查库、不访问 ComfyUI，所以离线也必须 200。"""
    metrics.observe("writer.round", 800)
    metrics.set_gauge("jobs.active", 2)

    resp = api.get("/api/system/metrics")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["timings"]["writer.round"]["p95_ms"] == 800
    assert body["gauges"]["jobs.active"] == 2
    assert "uptime_s" in body


def test_publish_updates_sse_gauge_and_counter(api):
    from app.services import job_state

    q = job_state.subscribe()
    try:
        assert metrics.summary()["gauges"]["sse.subscribers"] == 1
        job_state.publish({"id": 1, "status": "running", "items": []})
        snap = metrics.summary()
        assert snap["counters"]["sse.publish"] == 1
        assert job_state.last_publish_age() < 5
    finally:
        job_state.unsubscribe(q)
    assert metrics.summary()["gauges"]["sse.subscribers"] == 0

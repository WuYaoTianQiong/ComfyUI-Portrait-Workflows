"""后台车道度量：把「多慢、慢在哪」变成日志与接口。

为什么要这一层：试跑进度卡顿那次，真正花时间的是**发现**——靠人工计时 + 翻日志
才定位到「每轮按任务数串行外呼 + 25s 超时」。同类问题的成本几乎全在发现上，
所以把每条车道的耗时、外呼次数、慢调用沉成滚动窗口 + 周期汇总，
让下一次「环境变慢」变成日志里一眼可见的事实，而不是一次新的排查。

三条硬约束：
1. **不加明显开销**：只做 perf_counter 差值 + 定长 deque，不落库、不打网络；
2. **绝不拖垮业务**：观测自身出错一律吞掉 —— 度量不能把请求打挂；
3. **名字即契约**：`comfy.queue` / `writer.round` 这类名字会直接出现在日志与
   `/api/system/metrics` 里，改名等于改接口。

分组约定：`comfy.*` 是打给 ComfyUI 的外呼，`writer.*` 是状态写者，`maint.*` 是
低频维护（同步 / 巡检），`sse.*` 是推给前端的量，`submit.*` 是提交线程。
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Iterator

logger = logging.getLogger("atelier.metrics")

#: 每个名字保留多少样本。够算 p95，又不至于把内存当成日志用。
WINDOW = 120
#: 同一个名字的超预算告警最小间隔（秒）：慢是常态时不能刷爆日志。
WARN_INTERVAL = 30.0

_lock = threading.RLock()
_series: dict[str, deque[float]] = {}
_counters: dict[str, int] = {}
_gauges: dict[str, float] = {}
_last_warn: dict[str, float] = {}
_started_at = time.monotonic()


def observe(name: str, ms: float, budget_ms: float | None = None) -> None:
    """记录一次耗时（毫秒）；超预算时按名字节流告警。"""
    try:
        with _lock:
            window = _series.get(name)
            if window is None:
                window = deque(maxlen=WINDOW)
                _series[name] = window
            window.append(float(ms))
        if budget_ms is not None and ms > budget_ms:
            _warn_slow(name, ms, budget_ms)
    except Exception:  # noqa: BLE001 —— 度量永远不能把调用方打挂
        pass


def incr(name: str, n: int = 1) -> None:
    """累加计数（命中/失败/发布条数这类离散量）。"""
    try:
        with _lock:
            _counters[name] = _counters.get(name, 0) + int(n)
    except Exception:  # noqa: BLE001
        pass


def set_gauge(name: str, value: float) -> None:
    """记录当前值（订阅者数这类「此刻多少」的量）。"""
    try:
        with _lock:
            _gauges[name] = float(value)
    except Exception:  # noqa: BLE001
        pass


@contextmanager
def timed(name: str, budget_ms: float | None = None) -> Iterator[None]:
    """给一段同步代码计时；异常照常抛出，耗时照样记。"""
    started = time.perf_counter()
    try:
        yield
    finally:
        observe(name, (time.perf_counter() - started) * 1000.0, budget_ms)


def _warn_slow(name: str, ms: float, budget_ms: float) -> None:
    now = time.monotonic()
    with _lock:
        if now - _last_warn.get(name, -WARN_INTERVAL) < WARN_INTERVAL:
            return
        _last_warn[name] = now
    logger.warning("慢调用 %s：%.0fms（预算 %.0fms）", name, ms, budget_ms)


def _percentile(sorted_values: list[float], ratio: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, int(round((len(sorted_values) - 1) * ratio)))
    return sorted_values[index]


def _timings() -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for name, window in _series.items():
        values = sorted(window)
        if not values:
            continue
        out[name] = {
            "n": len(values),
            "last_ms": round(window[-1], 1),
            "avg_ms": round(sum(values) / len(values), 1),
            "p50_ms": round(_percentile(values, 0.5), 1),
            "p95_ms": round(_percentile(values, 0.95), 1),
            "max_ms": round(values[-1], 1),
        }
    return out


def summary() -> dict:
    """当前全部度量快照（只读内存，不查库、不访问 ComfyUI）。"""
    with _lock:
        return {
            "uptime_s": round(time.monotonic() - _started_at, 1),
            "timings": _timings(),
            "counters": dict(_counters),
            "gauges": dict(_gauges),
        }


#: 周期汇总里固定要看的几条：外呼三项 + 写者一轮 + 两个低频任务 + 提交/推送量。
_SUMMARY_KEYS = (
    "writer.round",
    "comfy.queue",
    "comfy.history",
    "comfy.progress",
    "comfy.object_info",
    "comfy.push",
    "maint.sync",
    "maint.integrity",
    "submit.task",
)


def log_summary(prefix: str = "度量汇总") -> str:
    """把关键车道的 p95 打一行 INFO 日志，顺带返回该行（便于测试断言）。"""
    snap = summary()
    timings = snap["timings"]
    parts: list[str] = []
    for key in _SUMMARY_KEYS:
        item = timings.get(key)
        if not item:
            continue
        parts.append(f"{key} p95={item['p95_ms']:.0f}ms/max={item['max_ms']:.0f}ms")
    counters = snap["counters"]
    if counters.get("sse.publish") is not None:
        parts.append(f"sse.publish={counters['sse.publish']}")
    for name in ("object_info.hit", "object_info.miss", "object_info.fail"):
        if counters.get(name):
            parts.append(f"{name}={counters[name]}")
    gauges = snap["gauges"]
    if "sse.subscribers" in gauges:
        parts.append(f"sse.subscribers={int(gauges['sse.subscribers'])}")
    if "jobs.active" in gauges:
        parts.append(f"jobs.active={int(gauges['jobs.active'])}")
    line = prefix + "：" + ("；".join(parts) if parts else "（暂无样本）")
    logger.info(line)
    return line


def reset() -> None:
    """清空全部度量；仅供测试与「慢调用基线」重采样使用。"""
    with _lock:
        _series.clear()
        _counters.clear()
        _gauges.clear()
        _last_warn.clear()

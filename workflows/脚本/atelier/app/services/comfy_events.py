"""ComfyUI /ws 事件源：把「状态」从轮询改成订阅。

为什么要这一层：进度与完成时刻的唯一真源就在 ComfyUI 的 ws 上
（`executing` / `progress` / `execution_*`），轮询只是它的劣化替代品 ——
成本随任务数线性增长，延迟等于一轮 HTTP 往返（本机实测 `/queue` 单次 **1.1s**，
跑图时更慢）。所以职责这样分：

    ws      → 「即时」：进度数字、完成时刻
    writer  → 「对账」：低频（5s）补齐漏掉的事件，ws 不可用时回到 1s 轮询

两者都指向同一个写入口（`job_state`），写入路径本身是幂等的，所以
「谁先到谁写、另一个对账」是安全的。

三条纪律：
1. **本模块不写库**。事件只做两件事：`publish_progress`（纯内存 + SSE）
   和 `request_refresh`（登记 + 叫醒写者线程）。状态推进的唯一写者仍是
   writer_loop —— 否则「单写者」这条前提就没了。
2. **连不上是常态**。指数退避 + 长放弃，绝不空转刷日志；功能自动退回轮询。
3. **二进制帧直接丢**（采样预览图），不解析、不进内存。
"""
from __future__ import annotations

import json
import logging
import threading
import time

from app.config import settings
from app.services import job_state, metrics
from app.services.comfyui_client import CLIENT_ID

logger = logging.getLogger("atelier.comfy_ws")

#: 断线重连退避（秒）：1 → 2 → 4 → … → 30
_BACKOFF = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
#: 连续失败到这个次数就先放弃一段时间，避免 ComfyUI 没开时无限重连刷日志
_GIVE_UP_AFTER = 6
_GIVE_UP_FOR = 300.0

_state_lock = threading.Lock()
_thread: threading.Thread | None = None
_connected = threading.Event()
_stop_event: threading.Event | None = None


def ws_url() -> str:
    """事件流地址。sid 与提交时带的 client_id 必须一致，否则收不到执行事件。"""
    base = settings.comfyui_api.rstrip("/")
    for prefix, ws_prefix in (("https://", "wss://"), ("http://", "ws://")):
        if base.startswith(prefix):
            base = ws_prefix + base[len(prefix):]
            break
    return f"{base}/ws?clientId={CLIENT_ID}"


def is_alive() -> bool:
    """ws 是否连着。写者用它决定「对账周期」用 5s 还是 1s。"""
    return _connected.is_set()


#: 每个任务最近一帧进度（值, 时刻）。这版 ComfyUI 对同一步会同时发
#: `progress` 与 `progress_state`，不去重就会把每一帧都推两遍。
_last_progress: dict[int, tuple[int, float]] = {}


def _publish(job_id: int, value: int, total: int, node: str) -> None:
    if total <= 0:
        return
    now = time.monotonic()
    prev = _last_progress.get(job_id)
    if prev is not None and prev[0] == value and now - prev[1] < 0.5:
        return
    if len(_last_progress) > 2000:
        _last_progress.clear()
    _last_progress[job_id] = (value, now)
    job_state.publish_progress(job_id, {
        "progress": max(0, min(value, total)),
        "max": total,
        "current_node": node,
    })


def _handle_progress(data: dict) -> None:
    """旧格式：`{value, max, prompt_id, node}`（一条一个数字）。"""
    pid = str(data.get("prompt_id") or "")
    job_id = job_state.job_for_pid(pid)
    if job_id is None:
        return
    try:
        value = int(data.get("value") or 0)
        total = int(data.get("max") or 0)
    except (TypeError, ValueError):
        return
    _publish(job_id, value, total, str(data.get("node") or ""))


def _handle_progress_state(data: dict) -> None:
    """本机这版 ComfyUI 的格式：`{prompt_id, nodes: {id: {value, max, state}}}`。

    一次采样里可能有多个节点在报进度（多采样器/多阶段）。取「正在跑」的那个；
    都在 pending 就跳过 —— 进度条不该被还没开始的节点带偏。
    """
    pid = str(data.get("prompt_id") or "")
    job_id = job_state.job_for_pid(pid)
    if job_id is None:
        return
    nodes = data.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        return
    best: tuple[int, int, str] | None = None
    for node_id, state in nodes.items():
        if not isinstance(state, dict):
            continue
        if str(state.get("state") or "") != "running":
            continue
        try:
            value = int(float(state.get("value") or 0))
            total = int(float(state.get("max") or 0))
        except (TypeError, ValueError):
            continue
        if total > 0:
            best = (value, total, str(node_id))
            break
    if best is None:
        return
    _publish(job_id, best[0], best[1], best[2])


def _request(job_id: int, pid: str, reason: str) -> None:
    metrics.incr(f"ws.{reason}")
    job_state.request_refresh(job_id, pid)


def handle_message(message: dict) -> None:
    """单条 ws 消息 → 内部动作。抽出来是为了能单测，不必真连一条连接。"""
    kind = message.get("type")
    data = message.get("data") or {}
    if not isinstance(data, dict):
        return

    if kind == "progress":
        _handle_progress(data)
        return
    if kind == "progress_state":
        _handle_progress_state(data)
        return

    pid = str(data.get("prompt_id") or "")
    if not pid:
        return
    job_id = job_state.job_for_pid(pid)
    if job_id is None:
        return

    if kind == "executing":
        # node 为 null = 这张图跑完了；node 有值只是「某个节点开始」，不能当完成
        if data.get("node") is None:
            _request(job_id, pid, "complete")
        return
    if kind in ("execution_success", "execution_error", "execution_interrupted"):
        _request(job_id, pid, "complete" if kind == "execution_success" else "failed")
        return


def _run(stop_event: threading.Event) -> None:
    """常驻循环：连接 → 收消息 → 断了退避重连。"""
    from websockets.sync.client import connect  # 延迟导入：没装也不该拖垮启动

    failures = 0
    while not stop_event.is_set():
        url = ws_url()
        try:
            with connect(url, max_size=None, open_timeout=5, close_timeout=1) as ws:
                _connected.set()
                metrics.set_gauge("ws.alive", 1)
                failures = 0
                metrics.incr("ws.connect")
                logger.info("已连接 ComfyUI 事件流：%s", url.split("?")[0])
                while not stop_event.is_set():
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        continue
                    if isinstance(raw, (bytes, bytearray)):
                        continue  # 采样预览帧：不解析
                    try:
                        message = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(message, dict):
                        metrics.incr("ws.event")
                        try:
                            handle_message(message)
                        except Exception:  # noqa: BLE001 —— 单条事件不能打断整条流
                            logger.exception("处理 ws 事件失败：%s", str(message)[:200])
        except Exception as exc:  # noqa: BLE001 —— 连接类异常统一退避
            metrics.incr("ws.fail")
            logger.debug("ComfyUI 事件流中断：%s", type(exc).__name__)
        finally:
            _connected.clear()
            metrics.set_gauge("ws.alive", 0)

        if stop_event.is_set():
            break
        failures += 1
        if failures >= _GIVE_UP_AFTER:
            logger.warning(
                "ComfyUI 事件流连续 %d 次连不上，%d 秒内不再重试（进度退回轮询，功能不受影响）",
                failures, int(_GIVE_UP_FOR),
            )
            if stop_event.wait(_GIVE_UP_FOR):
                break
            failures = 0
            continue
        if stop_event.wait(_BACKOFF[min(failures - 1, len(_BACKOFF) - 1)]):
            break


def start(stop_event: threading.Event) -> threading.Thread | None:
    """启动事件源（幂等）。`ATELIER_COMFYUI_WS=0` 时不启动，等价于旧行为。"""
    global _thread, _stop_event
    if not settings.comfyui_ws:
        logger.info("ComfyUI 事件流已按配置关闭（ATELIER_COMFYUI_WS=0），进度走轮询")
        return None
    with _state_lock:
        if _thread is not None and _thread.is_alive():
            return _thread
        _stop_event = stop_event
        _thread = threading.Thread(target=_run, args=(stop_event,), daemon=True, name="comfy-ws")
        _thread.start()
        return _thread


def stop() -> None:
    """仅供测试 / 关闭流程：通知线程退出并等它收尾。"""
    if _stop_event is not None:
        _stop_event.set()
    thread = _thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=3)


def reset_for_tests() -> None:
    global _thread, _stop_event
    with _state_lock:
        _thread = None
        _stop_event = None
    _connected.clear()

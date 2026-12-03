"""ComfyUI API 客户端 —— 所有与 ComfyUI 的 HTTP 交互"""
import atexit
import json
import logging
import threading
import time

import httpx

from app.config import settings
from app.services import metrics

logger = logging.getLogger("atelier.comfy")

COMFYUI_API = settings.comfyui_api

#: 我们这条事件流用的 sid。ComfyUI 的 executing/progress_state 只发给
#: 「发起这个 prompt 的 client_id」，所以提交与订阅必须是同一个值。
#: 注意：ComfyUI 只有一个 `server.client_id` 字段，谁最后提交就归谁 ——
#: 与官方 WebUI 混用时，对方那一份实时预览会暂时收不到（不影响它自己的队列）。
CLIENT_ID = "atelier-backend"

# 同步 HTTP 客户端复用。
# 旧实现每次请求都 `with httpx.Client(...)`，而 httpx 在 __init__ 里会同步构建
# SSLContext（Windows 证书库实测约 1.0–1.5s），缩略图缺图回退、每 30 秒的同步、
# 每 10 秒的状态轮询都要各付一次。这里只建一次，线程间共享（httpx.Client 可并发）。
# trust_env=False：目标固定是本机 ComfyUI；同时避开 Windows 上 NO_PROXY 含 `[::1]`
# 时 httpx 0.28 抛 "Invalid port: ':1]'" 的问题。
_sync_client: httpx.Client | None = None
_sync_client_lock = threading.Lock()


def get_sync_client() -> httpx.Client:
    """返回进程内共享的同步 httpx 客户端；调用方不要 close。"""
    global _sync_client
    with _sync_client_lock:
        if _sync_client is None or _sync_client.is_closed:
            _sync_client = httpx.Client(
                timeout=httpx.Timeout(30.0, connect=5.0),
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
                follow_redirects=True,
                trust_env=False,
            )
        return _sync_client


def close_sync_client() -> None:
    global _sync_client
    with _sync_client_lock:
        if _sync_client is not None and not _sync_client.is_closed:
            _sync_client.close()
        _sync_client = None


atexit.register(close_sync_client)

# object_info 缓存：成功缓存 5 分钟，失败缓存 30 秒。
# 失败也要缓存，否则 ComfyUI 无响应时每个节点类型都要各等一次超时。
_OBJECT_INFO_TTL = 300.0
_OBJECT_INFO_FAIL_TTL = 30.0
_OBJECT_INFO_TIMEOUT = 4.0
_object_info: dict | None = None
_object_info_at = 0.0
_object_info_fail_until = 0.0

# 探活结果的短缓存（见 is_online 的注释）：挡住前端 10s 轮询造成的重复长探测。
# 15s 略大于前端轮询间隔（App.vue refetchInterval=10s），使轮询基本都命中缓存；
# 代价是 ComfyUI 刚恢复时最多 15s 才被发现（原来 10s 轮询 + 6.5s 探测也要 16s）。
_ONLINE_TTL_SECONDS = 15.0
_online_cache: tuple[float, bool] | None = None
# 探活互斥：缓存过期时只让一个线程真探，其余等它写好的结果。
_online_probe_lock = threading.Lock()
#: 等别人探活的上限。**必须远小于一次完整探活**（5s × 2 次重试）：
#: 它只用来让"同时到达"的请求搭上同一趟探活，不能把等待放大成十几秒。
_ONLINE_PROBE_WAIT = 2.0


def get_object_info(force: bool = False, timeout: float | None = None) -> dict:
    """一次性拉取 ComfyUI 的 `/object_info` 并缓存，返回 {node_type: spec}。

    为什么整份拉取而不是按节点类型逐个请求 `/object_info/{node}`：
    逐个请求时，每个未缓存过的节点类型都要一次往返；ComfyUI 无响应（在跑图、
    或卡死）时每个都要等满超时 —— 实测冷启动列 11 个工作流要 57 秒。
    整份只取一次后，离线场景也最多只等一次超时，且 30 秒内不再重试。

    ⚠️ 这是**同步阻塞**调用，实测冷启动 3s 左右（大响应 + 首次 SSLContext）。
    请求路径上不要直接等它：需要"能给就给"的调用方用 `get_object_info_if_cached()`，
    预热交给 `warm_object_info()` 在后台线程做。

    `timeout` 给预热线程放宽用：ComfyUI 在跑图时这份 6 MB 的响应实测要 8s+，
    请求路径的 4s 超时必然失败 → 缓存永远填不上 → 每次提交都要再等一次超时
    （日志里那种 `POST /api/runs/text 7044ms`）。后台预热用长超时，提交才能命中缓存。
    """
    global _object_info, _object_info_at, _object_info_fail_until

    wait = _OBJECT_INFO_TIMEOUT if timeout is None else float(timeout)
    now = time.monotonic()
    if not force:
        if _object_info is not None and now - _object_info_at < _OBJECT_INFO_TTL:
            metrics.incr("object_info.hit")
            return _object_info
        if now < _object_info_fail_until:
            metrics.incr("object_info.hit")  # 失败窗口内的「空缓存」也算命中，不产生外呼
            return {}

    metrics.incr("object_info.miss")
    try:
        # 这份 6 MB 响应的耗时直接决定「点跑之后多久有反应」，
        # 慢的时候要能在度量里看见，而不是只表现为一次长 POST。
        with metrics.timed("comfy.object_info", budget_ms=3000):
            resp = get_sync_client().get(f"{COMFYUI_API}/object_info", timeout=wait)
            resp.raise_for_status()
            data = resp.json()
        _object_info = data if isinstance(data, dict) else {}
        _object_info_at = now
        _object_info_fail_until = 0.0
        return _object_info
    except Exception as exc:
        metrics.incr("object_info.fail")
        _object_info_fail_until = now + _OBJECT_INFO_FAIL_TTL
        logger.debug(
            "拉取 object_info 失败（%.0fs 内不再重试）：%s", _OBJECT_INFO_FAIL_TTL, type(exc).__name__
        )
        return {}


def get_object_info_if_cached() -> dict:
    """只取**已有缓存**，缓存空了绝不联网。

    给 `/workflows` 这类列表接口用：解析工作流时 object_info 只影响 widget
    顺序与默认值，拿不到就走既有降级路径（静态表 / 启发式排序），
    没必要让用户为一次 3 秒的联网等待买单。
    """
    if _object_info is not None and time.monotonic() - _object_info_at < _OBJECT_INFO_TTL:
        return _object_info
    return {}


_warm_lock = threading.Lock()
_warm_thread: threading.Thread | None = None
#: 预热用的长超时：跑图中的 ComfyUI 返回这份 6 MB 响应要 8s+，4s 必然失败。
_OBJECT_INFO_WARM_TIMEOUT = 20.0
#: 预热间隔要略小于 TTL，否则缓存每次过期那一刻的提交又要吃一次超时。
_OBJECT_INFO_WARM_INTERVAL = 240.0


def warm_object_info() -> threading.Thread:
    """后台预热 object_info（幂等，已在跑就复用）。

    启动时调一次，把冷启动那几秒挪到用户看不见的地方；之后按 TTL 周期续热 ——
    只热一次是不够的：缓存 300s 后过期，而请求路径的超时又短，一旦过期，
    恰好落在这个窗口里的提交就会白等一次超时（`POST /api/runs/text 7044ms`）。
    """
    global _warm_thread
    with _warm_lock:
        if _warm_thread is not None and _warm_thread.is_alive():
            return _warm_thread

        def _run() -> None:
            while True:
                try:
                    ok = bool(get_object_info(timeout=_OBJECT_INFO_WARM_TIMEOUT))
                except Exception:  # noqa: BLE001 —— 预热失败无所谓，用时自然会重试
                    ok = False
                    logger.debug("object_info 预热失败", exc_info=True)
                # 失败就快点重试（ComfyUI 可能刚启动/刚跑完），成功后按 TTL 续热
                time.sleep(_OBJECT_INFO_WARM_INTERVAL if ok else 30.0)

        _warm_thread = threading.Thread(target=_run, name="object-info-warm", daemon=True)
        _warm_thread.start()
        return _warm_thread


def fetch_json(url: str, timeout: int = 5) -> dict | None:
    """GET 请求 ComfyUI 并返回 JSON"""
    try:
        resp = get_sync_client().get(url, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


def post_comfyui(path: str, data: dict | None = None, timeout: int = 5) -> httpx.Response | None:
    """POST 请求 ComfyUI"""
    try:
        body = json.dumps(data).encode("utf-8") if data is not None else b""
        headers = {"Content-Type": "application/json"} if data is not None else {}
        return get_sync_client().post(
            f"{COMFYUI_API}{path}", content=body, headers=headers, timeout=timeout
        )
    except Exception:
        return None


def _comfy_rejection_detail(text: str, limit: int = 400) -> str:
    """把 ComfyUI 400 响应提炼成可展示的一句话（优先 node_errors）。"""
    try:
        data = json.loads(text)
    except Exception:
        return text.strip()[:limit]
    if not isinstance(data, dict):
        return text.strip()[:limit]

    parts: list[str] = []
    node_errors = data.get("node_errors")
    if isinstance(node_errors, dict):
        for node_id, info in node_errors.items():
            if not isinstance(info, dict):
                continue
            for err in (info.get("errors") or [])[:3]:
                if not isinstance(err, dict):
                    continue
                detail = str(err.get("details") or err.get("message") or "").strip()
                if detail:
                    parts.append(f"节点 {node_id}: {detail}")
    if not parts:
        err = data.get("error")
        if isinstance(err, dict):
            head = str(err.get("message") or "").strip()
            detail = str(err.get("details") or "").strip()
            if head or detail:
                parts.append("：".join(x for x in (head, detail) if x))
    return ("；".join(parts) or text.strip())[:limit]


def push_prompt(api_workflow: dict) -> dict:
    """将工作流推送到 ComfyUI，返回 {prompt_id, ...}

    **必须带 client_id**：ComfyUI 在开始执行时会把 `extra_data.client_id` 写进
    `server.client_id`，之后 `executing` / `progress_state` / `executed` 这些事件
    就只发给这个 sid。不带的话 `server.client_id = None`，这些事件**一条都不发**
    （源码 execution.py:744），我们的事件流就只能靠对账兜底了。
    """
    payload = json.dumps({"prompt": api_workflow, "client_id": CLIENT_ID}).encode("utf-8")
    logger.debug("提交 ComfyUI：nodes=%d first=%s", len(api_workflow), list(api_workflow.keys())[:10])

    try:
        with metrics.timed("comfy.push", budget_ms=3000):
            resp = get_sync_client().post(
                f"{COMFYUI_API}/prompt",
                content=payload,
                headers={"Content-Type": "application/json"},
                timeout=30,
            )
        if resp.status_code != 200:
            logger.error("ComfyUI 拒绝任务：HTTP %s %s", resp.status_code, resp.text[:500])
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as e:
        logger.error("ComfyUI 返回错误：%s %s", e.response.status_code, e.response.text[:500])
        detail = _comfy_rejection_detail(e.response.text)
        raise RuntimeError(
            f"ComfyUI 拒绝任务（HTTP {e.response.status_code}）：{detail}"
        ) from e
    except httpx.HTTPError as e:
        raise RuntimeError(f"ComfyUI 连接失败: {e}")


def is_online(timeout: float = 5.0, retries: int = 2) -> bool:
    """真实探活。不要用 get_queue() 判断在线：它在失败时返回 {}，会让状态永远是 online。

    `timeout` 5s + 重试 2 次：ComfyUI 刚重启、加载模型或跑图重负载时，`/queue` 可能
    在 2 秒内不应答；旧的 2s 单次探活会把这种"忙"误判成"离线"，前端于是禁用提交按钮
    （实测 2026-11-04 就遇到：状态报 offline，但提交与出图都正常）。

    探活结果按 `_ONLINE_TTL_SECONDS`（15s）短缓存：离线时一次探活实测要 **8.2s**
    （反代 502 / 连接等到超时），而前端每 10s 轮询 `/api/system/status`，
    不缓存就是每次轮询都卡满一次超时 —— 顶栏「参考图库」入口实测要等 8s 才出现。
    15s 略大于轮询间隔，让轮询基本都命中缓存。

    **并发去重**：缓存过期的那一刻，多个轮询/多个页面会同时进来。原先每个都
    自己去探一次（5s × 2 次重试），实测同一秒里几个请求各卡 10 秒，用户看到
    "整站卡死"。现在用 `_online_probe_lock` 串行化：先进来的去探，后进来的
    等它（最多等一轮），然后直接读它写好的结果 —— 一次过期只探一次。
    等锁拿不到（探活卡住）时**按上次结果快速返回**，绝不叠加等待。
    """
    global _online_cache
    now = time.monotonic()
    if _online_cache is not None and (now - _online_cache[0]) < _ONLINE_TTL_SECONDS:
        return _online_cache[1]

    # 有人正在探活：最多等它一小会儿，等锁一释放就立刻读它写好的结果。
    # 关键是不能"拿不到锁就自己再探一次"——并发时每个请求各卡 5s×2，
    # 叠起来就是当初的十几秒卡顿。`acquire(timeout=...)` 在锁释放时立即返回，
    # 所以这里等的时长 ≈ 别人剩余的那部分探活时间，不是固定超时。
    if not _online_probe_lock.acquire(timeout=_ONLINE_PROBE_WAIT):
        return _online_cache[1] if _online_cache else False
    try:
        # 双检：可能在我们拿锁之前，别的线程已经探完并写好缓存
        now = time.monotonic()
        if _online_cache is not None and (now - _online_cache[0]) < _ONLINE_TTL_SECONDS:
            return _online_cache[1]
        ok = _probe_online(timeout=timeout, retries=retries)
        _online_cache = (time.monotonic(), ok)
        return ok
    finally:
        _online_probe_lock.release()


def _probe_online(timeout: float, retries: int) -> bool:
    """真正打一次 `/queue`；`is_online` 的缓存层与它分开，便于测试直接绕过缓存。

    只有**超时**才重试：超时可能只是 ComfyUI 在跑图/加载模型（忙），值得再等一次。
    连接被拒、DNS 失败、反代 502 都是"确定不可用"，重试只会把接口拖成 8~9 秒
    （实测离线时 `/api/system/status` 要 8.2s，顶栏入口跟着晚 8s 才出现）。
    """
    for attempt in range(max(1, retries)):
        try:
            resp = get_sync_client().get(f"{COMFYUI_API}/queue", timeout=timeout)
            if resp.status_code < 500:
                return True
                # 5xx：ComfyUI 或它前面的反代明确报上游不可用，再试也不会变好
                return False
        except httpx.TimeoutException:
            pass
        except Exception:
            return False
        if attempt + 1 < retries:
            time.sleep(0.3)
    return False


def get_queue() -> dict:
    """获取 ComfyUI 队列状态（ComfyUI 重负载时响应较慢，提高超时）"""
    result = fetch_json(f"{COMFYUI_API}/queue", timeout=30)
    return result or {}


#: 状态栏用的队列快照缓存：`/system/status` 每 10s 被轮询，它只需要
#: running/pending 的**长度**，没必要每次都等一次最长 30s 的实时查询
#: （实测重负载下单次 4s，且无超时上限）。2 秒的新鲜度对状态栏完全够。
_QUEUE_SNAPSHOT_TTL = 2.0
_QUEUE_SNAPSHOT_TIMEOUT = 2.0
_queue_snapshot: tuple[float, dict] | None = None
_queue_snapshot_lock = threading.Lock()


def get_queue_snapshot() -> dict:
    """给状态栏用的轻量队列快照：短超时 + 短缓存，慢也不拖垮轮询。"""
    global _queue_snapshot
    now = time.monotonic()
    if _queue_snapshot is not None and now - _queue_snapshot[0] < _QUEUE_SNAPSHOT_TTL:
        return _queue_snapshot[1]

    if not _queue_snapshot_lock.acquire(timeout=0.5):
        return _queue_snapshot[1] if _queue_snapshot else {}
    try:
        now = time.monotonic()
        if _queue_snapshot is not None and now - _queue_snapshot[0] < _QUEUE_SNAPSHOT_TTL:
            return _queue_snapshot[1]
        data = fetch_json(f"{COMFYUI_API}/queue", timeout=_QUEUE_SNAPSHOT_TIMEOUT) or {}
        _queue_snapshot = (time.monotonic(), data)
        return data
    finally:
        _queue_snapshot_lock.release()


def get_history(max_items: int = 100) -> dict:
    """获取 ComfyUI 最近历史（限制条数以加速），超时随条数自动缩放"""
    timeout = max(5, min(30, max_items // 20))  # 100条=5s, 500条=25s, 上限30s
    result = fetch_json(f"{COMFYUI_API}/history?max_items={max_items}", timeout=timeout)
    return result or {}


def get_progress() -> dict | None:
    """获取当前任务的实时进度"""
    return fetch_json(f"{COMFYUI_API}/progress", timeout=3)


def interrupt():
    """中断当前任务"""
    post_comfyui("/interrupt", timeout=3)


def delete_queue_items(prompt_ids: list[str]) -> bool:
    """从 ComfyUI 队列里定向删除指定 prompt。

    取消单个任务时用它代替 clear_queue()：后者会把别的任务一起清掉。
    ComfyUI 的 /queue 接口接受 {"delete": [prompt_id, ...]}。
    """
    if not prompt_ids:
        return True
    resp = post_comfyui("/queue", data={"delete": prompt_ids}, timeout=5)
    return bool(resp and resp.status_code < 400)


def clear_queue():
    """清空队列"""
    post_comfyui("/queue", data={"clear": True}, timeout=3)


def get_history_for_prompt(prompt_id: str) -> dict | None:
    """获取特定 prompt_id 的历史。

    这是"按需补查"：只在队列/历史都没命中、且该 pid 既不在排队也不在运行
    （即可能刚好跑完）时才调。单条响应很小，3s 足够；给太久只会让写者线程
    在最坏情况下按任务数串行累加。
    """
    return fetch_json(f"{COMFYUI_API}/history/{prompt_id}", timeout=3)

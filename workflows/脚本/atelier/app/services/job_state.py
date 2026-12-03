"""任务状态机与唯一写入口。

背景（审计 05）：
- 旧实现里 `GET /api/jobs/{id}` 每次调用都会访问 ComfyUI、写数据库、插图片，
  前端 1 Hz 轮询 + 后台 5 s 监控 + 第二个 tab 一起读，就变成多个写者在做
  read-modify-write，日志里同一个 prompt_id 的 `[JOB] item done` 出现过 12 次。
- 这里把职责拆开：
    read_snapshot()  纯读（只查 DB，不访问 ComfyUI，不写库）
    refresh_job()    唯一的推进函数，只由 writer_loop 线程调用
    cancel_job()     请求线程只做一次带锁状态写入，不反推、不回写
- `unknown` 不再落库：无法判定时保留原状态，等下一轮。

这条约束是 SSE、多任务并行、以及后续一切"任务可见性"改动的前提。
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from peewee import fn

from app.config import settings
from app.models import Image, GenJob, db, inherit_prompt_taxonomy
from app.services import metrics
from app.services.image_store import normalize_subfolder, upsert_image
from app.services.quality_keys import normalize_quality
from app.services.comfyui_client import (
    delete_queue_items,
    get_history,
    get_history_for_prompt,
    get_progress,
    get_queue,
    interrupt,
)
from app.services.image_meta import (
    captured_at_for_image,
    compute_orientation,
    extract_model_name,
    extract_run_params,
    extract_run_times,
    get_image_metadata,
)
from app.services.paths import build_view_url, resolve_image_path
from app.services.thumbnail import prewarm_thumbnail

logger = logging.getLogger("atelier.jobs")

TERMINAL = {"done", "error", "cancelled", "stopped"}

# 提交宽限期：任务创建后，条目的 prompt_id 要等 push 完才写回 DB。
# 批量 160 张的提交循环可能持续几分钟，这期间不能让写者把"还没有 pid"当成失败。
_SUBMIT_GRACE_SECONDS = 300

#: ws 事件源可用时的对账周期（秒）。即时事件不依赖它，它只负责补漏：
#: 从 1s 放宽到 5s，ComfyUI 那边少挨 5 倍请求（本机 /queue 单次就要 1s）。
RECONCILE_INTERVAL = 5.0


def _job_age_seconds(job: dict) -> float:
    """任务创建至今的秒数。created_at 由 SQLite CURRENT_TIMESTAMP 写成 UTC，
    必须用 UTC 比较，否则会凭空多出 8 小时（东八区），宽限期直接失效。"""
    raw = job.get("created_at") or ""
    try:
        created = datetime.fromisoformat(str(raw).replace("Z", ""))
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        return max(0.0, (now_utc - created).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _utcnow() -> datetime:
    """与 SQLite CURRENT_TIMESTAMP 一致的 UTC 无时区时间。

    历史事故：created_at 由 CURRENT_TIMESTAMP 写 UTC，updated_at 却用
    datetime.now() 写本地时间，任务页于是恒定多出 8 小时。
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_utc_iso(value, anchor: datetime | None = None) -> str:
    """把库里的时间统一成带时区的 ISO 字符串，前端 `new Date()` 才不会按本地解析。

    旧数据里 updated_at 可能是本地时间（datetime.now()），而 created_at 始终由
    SQLite CURRENT_TIMESTAMP 写 UTC。仅凭 updated_at 无法区分（过了 8 小时后就
    不在"未来"了），所以用 created_at 当锚：差值与本地时区偏移相近时按旧格式纠正。
    """
    if not value:
        return ""
    if isinstance(value, str):
        text = value.strip().replace("Z", "")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return value
    elif isinstance(value, datetime):
        dt = value
    else:
        return str(value)

    if dt.tzinfo is None:
        offset = datetime.now().astimezone().utcoffset() or timedelta(0)
        shifted = dt - offset if offset else dt
        looks_legacy = False
        if anchor is not None:
            diff = dt - anchor
            # 真实耗时通常几分钟；差值落在「时区偏移 -10min ~ +6h」只可能是旧格式
            looks_legacy = (offset - timedelta(minutes=10)) <= diff <= (offset + timedelta(hours=6))
        if looks_legacy and shifted >= anchor:
            dt = shifted
        elif dt > _utcnow() + timedelta(minutes=5):
            # 兜底：比当前 UTC 还超前，只能是本地时间
            dt = shifted
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")

# 所有 gen_jobs / gen_history 的任务相关写入都在这把锁内完成
_lock = threading.RLock()

# SSE 订阅者：每个连接一个 Queue；满了就丢旧事件，绝不阻塞写者
_subscribers: list[queue.Queue] = []
_sub_lock = threading.Lock()
#: 事件序号 + 有界重放日志。**只给可重放的事件（job 快照）用**：进度事件是
#: 易失信息，不占序号也不进日志 —— 否则 10Hz 的进度会把 500 条日志冲干净，
#: 断线重连就再也补不到真正的任务状态了。
_event_seq = 0
_event_log: deque = deque(maxlen=500)


# ---------------------------------------------------------------------------
# pid → job 索引：ws 事件只给 prompt_id，落库/广播都要先换回 job id
# ---------------------------------------------------------------------------

_pid_index: dict[str, int] = {}
_pid_index_lock = threading.Lock()


def register_pid(pid: str, job_id: int) -> None:
    """登记 pid 归属（提交写回 pid 时、每轮推进时都会调，幂等）。"""
    key = str(pid or "")
    if not key or not job_id:
        return
    with _pid_index_lock:
        _pid_index[key] = int(job_id)
        # 长期运行不无限增长：超出就丢最早的（它们已是终态，不必再按 pid 找）
        if len(_pid_index) > 4000:
            for old in list(_pid_index)[:1000]:
                _pid_index.pop(old, None)


def job_for_pid(pid: str) -> int | None:
    with _pid_index_lock:
        return _pid_index.get(str(pid or ""))


# ---------------------------------------------------------------------------
# 即时推进请求：ws 线程只登记，真正的推进仍由 writer_loop 单线程执行
# ---------------------------------------------------------------------------

_urgent_lock = threading.Lock()
_urgent: dict[int, str] = {}
_wake = threading.Event()


def request_refresh(job_id: int, pid: str = "") -> None:
    """请求尽快推进某个任务（ws 说它跑完了 / 失败了）。

    **不在这里写库**：状态推进的唯一写者是 writer_loop，多一个写者就会重新
    出现「同一张图插两遍、进度互相覆盖」那类老问题。这里只登记 + 叫醒。
    """
    if not job_id:
        return
    with _urgent_lock:
        _urgent[int(job_id)] = str(pid or "")
    _wake.set()


def take_urgent(limit: int = 20) -> list[tuple[int, str]]:
    with _urgent_lock:
        picked = list(_urgent.items())[:limit]
        for job_id, _pid in picked:
            _urgent.pop(job_id, None)
        if not _urgent:
            _wake.clear()
    return picked


def urgent_wait(stop_event: threading.Event, timeout: float) -> None:
    """可被 request_refresh 叫醒、也能及时响应 stop 的等待。

    切成 0.25s 片：关机时不该为了等一个 5s 的对账周期把 join 拖到超时。
    """
    deadline = time.monotonic() + max(0.0, timeout)
    while not stop_event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        if _wake.wait(min(remaining, 0.25)):
            _wake.clear()
            return


# ---------------------------------------------------------------------------
# 基础转换
# ---------------------------------------------------------------------------

def row_to_dict(r) -> dict:
    created_iso = to_utc_iso(r.created_at)
    anchor = None
    if created_iso:
        try:
            anchor = datetime.fromisoformat(created_iso.replace("Z", ""))
        except ValueError:
            anchor = None
    return {
        "id": r.id,
        "job_type": r.job_type,
        "status": r.status,
        "title": r.title,
        "total": r.total,
        "done_count": r.done_count,
        "error_count": r.error_count,
        "items": r.items,
        "workflow_path": r.workflow_path,
        "orientation": r.orientation,
        "quality": r.quality,
        # extra 存的是 JSON 字符串，对外给对象 —— 前端要直接取字段（节点映射等）
        "extra": _parse_extra(r.extra),
        "created_at": created_iso,
        "updated_at": to_utc_iso(r.updated_at, anchor=anchor),
    }




def _parse_extra(raw):
    """extra 列存的是 JSON 字符串，对外还原成对象。

    之前直接返回字符串，前端拿到后只能自己再 parse 一次；加了响应模型之后
    更会直接校验失败（模型声明的是 dict）。
    """
    if isinstance(raw, str) and raw:
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None
    return raw
def _parse_items(raw) -> list[dict]:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw)
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def parse_items(raw) -> list[dict]:
    """公开只读解析：后台提交线程需要检查条目状态。"""
    return _parse_items(raw)


def normalize(job: dict) -> dict:
    """把 DB 行变成 API 形状：items 一定是数组，每条都有 status/progress。"""
    items = _parse_items(job.get("items"))
    for item in items:
        item.setdefault("status", "queued")
        item.setdefault("progress", None)
    job["items"] = items
    job["total"] = job.get("total") or len(items)
    job["done_count"] = job.get("done_count") or 0
    job["error_count"] = job.get("error_count") or 0
    job["extra"] = _parse_items(job.get("extra")) or job.get("extra")
    return job


# ---------------------------------------------------------------------------
# 事件发布（SSE）
# ---------------------------------------------------------------------------

def subscribe(since: int | None = None) -> queue.Queue:
    """订阅任务事件；`since` 非空时先补发序号大于它的历史事件。

    订阅与补发在同一把锁内完成，避免“补发旧事件”和“发布新事件”交错导致乱序。
    """
    q: queue.Queue = queue.Queue(maxsize=500)
    with _sub_lock:
        _subscribers.append(q)
        metrics.set_gauge("sse.subscribers", len(_subscribers))
        if since is not None:
            for event in _event_log:
                if int(event.get("seq") or 0) <= int(since):
                    continue
                try:
                    q.put_nowait(event)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(event)
                    except Exception:
                        pass
    return q


def unsubscribe(q: queue.Queue) -> None:
    with _sub_lock:
        if q in _subscribers:
            _subscribers.remove(q)
        metrics.set_gauge("sse.subscribers", len(_subscribers))


#: 最近一次 publish 的单调时刻。写者用它做「进度链路沉默」哨兵：
#: 有活跃任务却长时间没有任何事件，说明链路断了（而不是「没变化」）。
_last_publish_at = time.monotonic()


def last_publish_age() -> float:
    """距上次发布事件过了多少秒（无活跃任务时无意义）。"""
    return time.monotonic() - _last_publish_at


def publish(job: dict) -> None:
    global _event_seq, _last_publish_at
    with _sub_lock:
        _event_seq += 1
        event = {"type": "job", "seq": _event_seq, "job": job}
        _event_log.append(event)
        targets = list(_subscribers)
        _last_publish_at = time.monotonic()
    metrics.incr("sse.publish")
    for q in targets:
        try:
            q.put_nowait(event)
        except queue.Full:
            # 慢客户端：丢掉最旧的一条，保持流继续
            metrics.incr("sse.dropped")
            try:
                q.get_nowait()
                q.put_nowait(event)
            except Exception:
                pass


def subscriber_count() -> int:
    with _sub_lock:
        return len(_subscribers)


def publish_images_changed(reason: str = "") -> None:
    """广播「图库这一堆记录变了」的信号（缺图被标记 / 恢复、后台同步进了新图）。

    图不是任务：它没有 job 快照可发，也不需要重放。前端收到就重取列表即可 ——
    这是「派生状态有生命周期」的那一半：删除/恢复不该只在用户手动刷新时才可见。
    """
    with _sub_lock:
        targets = list(_subscribers)
    if not targets:
        return
    metrics.incr("sse.images")
    event = {"type": "images", "data": {"reason": reason}}
    for q in targets:
        try:
            q.put_nowait(event)
        except queue.Full:
            pass


def publish_progress(job_id: int, progress: dict) -> None:
    """推一帧采样进度（纯内存，不写库、不占事件序号）。

    为什么要单独一种事件：进度是 10Hz 级的易失信息，走 `publish()` 会让
    每条都要序列化整个 job、写进重放日志、并在前端触发一次全量 diff。
    这里只发 `{job_id, progress}`，前端就地补到对应格子上。

    队列满了直接丢：宁可少一帧进度，也不能挤掉还没送达的 job 快照。
    """
    global _last_publish_at
    payload = {"job_id": int(job_id), "progress": progress}
    with _sub_lock:
        targets = list(_subscribers)
        _last_publish_at = time.monotonic()
    if not targets:
        return
    metrics.incr("sse.progress")
    event = {"type": "progress", "data": payload}
    for q in targets:
        try:
            q.put_nowait(event)
        except queue.Full:
            pass


# ---------------------------------------------------------------------------
# 读
# ---------------------------------------------------------------------------

def read_snapshot(job_id: int) -> dict | None:
    row = GenJob.get_or_none(GenJob.id == job_id)
    if row is None:
        return None
    return normalize(row_to_dict(row))


def list_snapshots(active: bool = False, limit: int = 50) -> list[dict]:
    query = GenJob.select()
    if active:
        query = query.where(GenJob.status.in_(["pending", "running"]))
    return [normalize(row_to_dict(r)) for r in query.order_by(GenJob.id.desc()).limit(limit)]


# ---------------------------------------------------------------------------
# 写：创建 / 提交阶段更新
# ---------------------------------------------------------------------------

def create_job(
    job_type: str, title: str, items: list[dict],
    workflow_path: str, orientation: str,
    quality: str, extra: dict | None = None,
) -> int:
    extra = extra or {}
    with _lock:
        r = GenJob.create(
            job_type=job_type,
            status="pending",
            title=title,
            total=len(items),
            items=json.dumps(items, ensure_ascii=False),
            workflow_path=workflow_path,
            orientation=orientation,
            quality=normalize_quality(quality),
            extra=json.dumps(extra) if extra else None,
            idempotency_key=extra.get("idempotency_key") or None,
            idempotency_scope=extra.get("idempotency_scope") or None,
        )
    publish(read_snapshot(r.id))
    return r.id


def update_job_items(job_id: int, items: list[dict], status: str | None = None):
    """提交阶段（push 完一批 prompt 后）由请求线程调用。"""
    done = sum(1 for i in items if i.get("status") == "done")
    errors = sum(1 for i in items if i.get("status") in ("error", "cancelled"))
    for item in items:
        if item.get("comfyui_prompt_id"):
            register_pid(item["comfyui_prompt_id"], job_id)
    with _lock:
        GenJob.update(
            status=status or "running",
            done_count=done,
            error_count=errors,
            items=json.dumps(items, ensure_ascii=False),
            updated_at=_utcnow(),
        ).where(GenJob.id == job_id).execute()
    snap = read_snapshot(job_id)
    if snap:
        publish(snap)


def _overall_status(items: list[dict], fallback: str = "running") -> str:
    """按条目状态推进总状态；仍存在 pending/running 时保持 running。"""
    if not items:
        return fallback
    statuses = [str(i.get("status") or "queued") for i in items]
    if not all(s in TERMINAL for s in statuses):
        return "running" if any(s == "running" for s in statuses) else "pending"
    if all(s == "done" for s in statuses):
        return "done"
    if all(s in ("cancelled", "stopped") for s in statuses):
        return "stopped"
    return "error"


def update_job_item(
    job_id: int, index: int, fields: dict, status: str | None = None,
) -> dict | None:
    """只更新一条 item（后台提交线程用），避免整批读改写覆盖其它条目的并发变化。"""
    with _lock:
        row = GenJob.get_or_none(GenJob.id == job_id)
        if row is None:
            return None
        items = _parse_items(row.items)
        if index < 0 or index >= len(items):
            return None
        item = items[index]
        # 取消/终态优先：提交线程不能把用户刚取消的条目标回 pending
        if item.get("status") in TERMINAL:
            return normalize(row_to_dict(row))
        item.update(fields)
        if item.get("comfyui_prompt_id"):
            # 提交线程刚拿到 pid：立刻登记，ws 事件才找得到这个任务
            register_pid(item["comfyui_prompt_id"], job_id)
        done = sum(1 for i in items if i.get("status") == "done")
        errors = sum(1 for i in items if i.get("status") in ("error", "cancelled"))
        overall = status or _overall_status(items, row.status)
        GenJob.update(
            status=overall,
            done_count=done,
            error_count=errors,
            items=json.dumps(items, ensure_ascii=False),
            updated_at=_utcnow(),
        ).where(GenJob.id == job_id).execute()
    snap = read_snapshot(job_id)
    if snap:
        publish(snap)
    return snap


def finish_submission(job_id: int, reason: str = "提交队列中断，请重试") -> dict | None:
    """后台提交线程结束（或重启恢复）时，把仍未提交的 queued 条目标成错误。"""
    with _lock:
        row = GenJob.get_or_none(GenJob.id == job_id)
        if row is None:
            return None
        items = _parse_items(row.items)
        changed = False
        for item in items:
            legacy_queued = item.get("submit_state") == "queued"
            if (item.get("status") == "queued" or legacy_queued) and item.get("status") not in TERMINAL:
                item["status"] = "error"
                item["error"] = reason
                item.pop("submit_state", None)
                changed = True
        done = sum(1 for i in items if i.get("status") == "done")
        errors = sum(1 for i in items if i.get("status") in ("error", "cancelled"))
        overall = _overall_status(items, row.status)
        if changed or row.status in ("pending", "running"):
            GenJob.update(
                status=overall,
                done_count=done,
                error_count=errors,
                items=json.dumps(items, ensure_ascii=False),
                updated_at=_utcnow(),
            ).where(GenJob.id == job_id).execute()
    snap = read_snapshot(job_id)
    if snap:
        publish(snap)
    return snap


def recover_queued_submissions(reason: str = "服务重启，提交中断，请重试") -> int:
    """启动时清理上次进程遗留的 queued 条目（任务队列在内存里，重启即丢）。"""
    recovered = 0
    rows = (
        GenJob.select()
        .where(GenJob.status.in_(["pending", "running"]))
    )
    for row in rows:
        items = _parse_items(row.items)
        if any(
            i.get("status") == "queued" or i.get("submit_state") == "queued"
            for i in items
        ):
            finish_submission(row.id, reason)
            recovered += 1
    return recovered


def build_job_extra(
    workflow_path: str,
    workflow_content: str | None,
    output_subfolder: str = "",
    **extra,
) -> dict:
    """统一的 gen_jobs.extra：记录出图子目录 / 自定义工作流内容，供重试复用。"""
    data = {"output_subfolder": output_subfolder or ""}
    if str(workflow_path or "").startswith("custom://") and workflow_content:
        data["workflow_content"] = workflow_content
    # 身份是元数据：清单缺失/文件读不到都不能阻断提交。
    try:
        from app.services.workflow_manifest import identify

        identity = identify(workflow_path, workflow_content)
        if identity:
            data["workflow_id"] = identity.id
            data["workflow_sha256"] = identity.sha256
            if identity.rel_path:
                data["workflow_rel_path"] = identity.rel_path
    except Exception:
        logger.debug("工作流身份识别失败: %s", workflow_path, exc_info=True)
    data.update(extra)
    return data


def find_job_by_idempotency(key: str, scope: str) -> dict | None:
    """按「幂等键 + 入口范围」找已经创建过的任务；空键直接返回 None。"""
    clean = (key or "").strip()
    if not clean:
        return None
    try:
        row = (
            GenJob.select()
            .where(
                (GenJob.idempotency_key == clean)
                & (GenJob.idempotency_scope == scope)
            )
            .order_by(GenJob.id.desc())
            .first()
        )
        if row is None:
            # 兼容尚未迁移/测试里手工写的旧行。
            row = (
                GenJob.select()
                .where(
                    (fn.json_extract(GenJob.extra, "$.idempotency_key") == clean)
                    & (fn.json_extract(GenJob.extra, "$.idempotency_scope") == scope)
                )
                .order_by(GenJob.id.desc())
                .first()
            )
    except Exception:
        logger.exception("幂等键查询失败: %s", clean)
        return None
    return normalize(row_to_dict(row)) if row else None


# ---------------------------------------------------------------------------
# 写：状态推进（唯一写者）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ComfySnapshot:
    """一次 writer 周期内共享的 ComfyUI 视图。"""

    queue: dict
    history: dict
    running: set[str]
    pending: set[str]
    progress: dict | None
    current_pid: str | None


def fetch_comfy_snapshot() -> ComfySnapshot:
    """采集一次 ComfyUI 队列/历史/进度。

    旧实现每个活跃任务各拉一遍 queue/history/progress；20 个任务就是 40-60 req/s。
    writer 每轮只取一次，再分发给所有任务。

    history 只取最近 100 条：`get_history` 的超时按条数缩放（100 条 = 5s，
    500 条 = 25s），而 500 条的响应体是 MB 级 —— ComfyUI 在跑图时本来就会把
    HTTP 拖慢，多等的这 20s 全变成前端「进度不动」。活跃任务的最新 pid 一定在
    最近 100 条里，漏掉的老 pid 由 `_compute` 按 pid 精确补查。
    """
    with metrics.timed("comfy.queue", budget_ms=1500):
        qdata = get_queue() or {}
    running: set[str] = set()
    pending: set[str] = set()
    for entry in qdata.get("queue_running", []):
        if isinstance(entry, list) and len(entry) > 1:
            running.add(str(entry[1]))
    for entry in qdata.get("queue_pending", []):
        if isinstance(entry, list) and len(entry) > 1:
            pending.add(str(entry[1]))

    progress_data = None
    current_pid = None
    if qdata.get("queue_running"):
        first = qdata["queue_running"][0]
        if isinstance(first, list) and len(first) > 1:
            current_pid = str(first[1])
            with metrics.timed("comfy.progress", budget_ms=1000):
                prog = get_progress()
            if prog:
                progress_data = {
                    "progress": prog.get("progress", 0),
                    "max": prog.get("max", 0),
                    "current_node": prog.get("current_node", ""),
                }

    with metrics.timed("comfy.history", budget_ms=2000):
        history = get_history(max_items=100) or {}
    return ComfySnapshot(
        queue=qdata,
        history=history,
        running=running,
        pending=pending,
        progress=progress_data,
        current_pid=current_pid,
    )


def _history_error_text(entry: dict) -> str:
    """从 ComfyUI history 条目里取出执行失败的原因；正常完成返回空串。

    history 条目的形状是 `status.messages = [["execution_error", {...}], ...]`，
    失败时 `status_str == "error"`。只认这两种信号，避免把「跑完了但没输出图」
    （例如纯预览工作流）误判成失败。
    """
    status = entry.get("status")
    if not isinstance(status, dict):
        return ""
    messages = status.get("messages")
    if isinstance(messages, list):
        for pair in messages:
            if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
                continue
            kind, data = pair
            if kind != "execution_error":
                continue
            detail = data if isinstance(data, dict) else {}
            text = str(detail.get("exception_message") or detail.get("exception_type") or "").strip()
            return (text[:300] or "生成失败（ComfyUI 报告执行错误）")
    if status.get("status_str") == "error":
        return "生成失败（ComfyUI 报告执行错误）"
    return ""


def _compute(job: dict, snapshot: ComfySnapshot | None = None) -> tuple[dict, list[dict]]:
    """根据 ComfyUI 队列/历史计算一次状态。纯计算，不写库。"""
    items = job["items"]
    snap = snapshot or fetch_comfy_snapshot()
    running = snap.running
    pending = snap.pending
    # 每个任务可能补查自己的 miss pid，复制一份避免污染共享快照
    hist = dict(snap.history)

    all_pids = {item.get("comfyui_prompt_id") for item in items if item.get("comfyui_prompt_id")}
    # 每轮顺便补登记 pid → job：ws 事件只带 prompt_id，找不到归属就只能干等下一轮。
    for pid in all_pids:
        register_pid(str(pid), job["id"])
    # 只补查「既不在历史、也不在队列」的 pid。
    #
    # 排队 / 运行中的 pid 必然还没进历史，补查只是白跑一次 HTTP（ComfyUI 忙时
    # 单次 2-5s）。而 `_compute` 是**每个 job 各调一次**的：横评一次提交 8 个 job，
    # 就变成每轮 8 次串行外呼、单轮 20-40s —— 写者线程被拖住，SSE 上的进度自然
    # 卡成几十秒一跳。真正需要补查的只有两种：刚跑完但掉出 max_items 窗口、
    # 以及队列/历史口径短暂不一致。
    miss_pids = {
        pid for pid in all_pids
        if pid and pid not in hist and pid not in running and pid not in pending
    }
    if miss_pids and len(miss_pids) <= 10:
        # 未命中的（例如刚好在两次快照之间跑完）逐条精确补查；数量大时放弃
        for pid in miss_pids:
            with metrics.timed("comfy.history_one", budget_ms=1000):
                single = get_history_for_prompt(pid)
            if single and pid in single:
                hist[pid] = single[pid]

    progress_data = snap.progress
    current_pid = snap.current_pid

    newly_done: list[dict] = []
    # 完成瞬间把 ComfyUI history 里的实际参数与耗时留下来，
    # 之后画廊的「出图参数」不依赖 history 是否还留着这条
    run_meta_by_pid: dict[str, dict] = {}
    done_count = 0
    error_count = 0

    for item in items:
        pid = item.get("comfyui_prompt_id")
        prev_status = item.get("status", "queued")
        status = prev_status
        iprogress = None

        if pid and pid in hist:
            error_text = _history_error_text(hist[pid])
            if error_text:
                # ComfyUI 执行失败**也会**写 history 条目。不区分就会把失败记成
                # 「已完成但没图」—— 前端只能看到一个空格子，甚至被误判成
                # 「成图被删」。这里必须按 history 里的 status 分流。
                status = "error"
                item["images"] = []
                if not item.get("error"):
                    item["error"] = error_text
                error_count += 1
            else:
                status = "done"
                images = []
                for node_out in hist[pid].get("outputs", {}).values():
                    for img in node_out.get("images", []):
                        images.append(img)
                # 过滤掉磁盘上已不存在的图片（ComfyUI 会长期保留已删文件的 history 条目）
                valid = []
                for img in images:
                    path = resolve_image_path(
                        img.get("filename", ""),
                        img.get("subfolder", "") or "",
                        img.get("type", "output"),
                    )
                    if path is not None:
                        valid.append(img)
                    else:
                        logger.debug("跳过已删除的图片: %s", img.get("filename", ""))
                item["images"] = valid
                done_count += 1
                if prev_status != "done":
                    newly_done.append(item)
                    run_meta_by_pid[pid] = {
                        **extract_run_params(hist[pid].get("prompt")),
                        **extract_run_times(hist[pid]),
                    }
        elif pid and pid in running:
            status = "running"
            if pid == current_pid and progress_data:
                iprogress = progress_data
        elif pid and pid in pending:
            status = "submitted"
        elif prev_status in ("done", "error", "cancelled"):
            status = prev_status
            if prev_status == "done":
                done_count += 1
            else:
                error_count += 1
        elif not pid:
            if item.get("status") == "queued" or item.get("submit_state") == "queued":
                # 后台提交队列还没轮到这条：不要用宽限期判失败
                status = "queued"
            elif _job_age_seconds(job) < _SUBMIT_GRACE_SECONDS:
                # 还在提交窗口里：create_job 之后、update_job_items 之前，pid 还没写回
                status = "queued"
            else:
                # 超过宽限期仍没有 pid：提交阶段就失败了
                status = "error"
                item["error"] = item.get("error") or "任务提交到 ComfyUI 失败（无 prompt_id），请检查 ComfyUI 连接"
                error_count += 1
                logger.warning("任务 %s 有条目缺少 prompt_id: %s", job["id"], (item.get("prompt_preview") or "")[:60])
        else:
            # 有 pid 但队列和历史都没命中：ComfyUI 忙/慢，保留原状态，下一轮再查。
            # 这里绝不写 unknown —— 它一旦落库就再没有任何代码会重新选中它。
            status = prev_status
            if status == "done":
                done_count += 1
            elif status in ("error", "cancelled"):
                error_count += 1
            else:
                logger.debug("pid=%s 暂不可判定，保留状态 %s", pid, status)

        item["status"] = status
        item["progress"] = iprogress

    if done_count + error_count == len(items):
        overall = "done" if error_count == 0 else "error"
    elif any(i.get("status") == "running" for i in items):
        overall = "running"
    elif any(i.get("status") in ("queued", "submitted", "pending") for i in items):
        overall = "pending"
    else:
        # 兜底：保持可推进状态，不落 unknown
        overall = job["status"] if job["status"] in ("pending", "running") else "error"

    # 提交阶段已把 job 置成 running 时，不能被更早算出的 pending 覆盖回去。
    if overall == "pending" and job.get("status") == "running":
        overall = "running"
    job.update(
        status=overall,
        done_count=done_count,
        error_count=error_count,
        items=items,
    )
    # 内部传递用，不落库、不进 API 响应（row_to_dict 每次都是新 dict）
    job["_run_meta"] = run_meta_by_pid
    return job, newly_done


def _merge_items(computed: list[dict], fresh: list[dict]) -> list[dict]:
    """把 _compute 的结果与库里最新的 items 按位置合并。

    _compute 用的是锁外读到的 items，而提交阶段的请求线程（update_job_items）
    可能在此期间刚把 comfyui_prompt_id 和逐条提交错误写回。旧实现直接整体覆盖，
    于是那些 pid 被抹掉，宽限期一过整批被判成「提交失败」——图其实已经出来了。
    合并规则：库里已有的 pid / 错误 / 已落定的终态优先，计算出的进度信息其次。
    """
    if not fresh:
        return computed

    merged: list[dict] = []
    for idx, item in enumerate(computed):
        base = dict(item)
        old = fresh[idx] if idx < len(fresh) else None
        if isinstance(old, dict):
            if not base.get("comfyui_prompt_id") and old.get("comfyui_prompt_id"):
                base["comfyui_prompt_id"] = old["comfyui_prompt_id"]
            if not base.get("error") and old.get("error"):
                base["error"] = old["error"]
            if not base.get("images") and old.get("images"):
                base["images"] = old["images"]
            # 提交阶段写回的终态（done/error/cancelled）比基于陈旧队列的推断可信
            if (old.get("status") in ("done", "error", "cancelled")
                    and base.get("status") not in ("done", "error", "cancelled")):
                base["status"] = old["status"]
        merged.append(base)

    # 计算期间新增的条目（理论上不会发生）原样保留，避免丢数据
    merged.extend(fresh[len(computed):])
    return merged


def _counts_and_status(items: list[dict], fallback: str, db_status: str) -> tuple[int, int, str]:
    """按合并后的 items 重新统计 counts 与总状态。"""
    done = sum(1 for i in items if i.get("status") == "done")
    errors = sum(1 for i in items if i.get("status") in ("error", "cancelled"))

    if items and done + errors == len(items):
        overall = "done" if errors == 0 else "error"
    elif any(i.get("status") == "running" for i in items):
        overall = "running"
    elif any(i.get("status") in ("queued", "submitted", "pending") for i in items):
        overall = "pending"
    else:
        overall = fallback

    # 提交阶段刚把任务置成 running，不能被更早算出的 pending 覆盖回去
    if overall == "pending" and db_status == "running":
        overall = "running"
    return done, errors, overall


def _insert_history_for_item(
    job_id: int, prompt_id, comfy_pid: str, images: list[dict],
    preview: str = "", prompt_params=None, run_meta: dict | None = None,
):
    """把新完成的出图写入 gen_history（upsert 到部分唯一索引）。"""
    if isinstance(prompt_params, str):
        try:
            pp = json.loads(prompt_params) if prompt_params else {}
        except ValueError:
            pp = {}
    else:
        pp = dict(prompt_params or {})

    # history 里是工作流真正执行时的参数；提示词记录可能没填 steps/sampler，
    # 这里补上实际值，出图参数面板才能看到完整信息
    for key, value in (run_meta or {}).items():
        if value not in (None, ""):
            pp[key] = value

    if not pp.get("model") and images:
        first = images[0]
        model = extract_model_name(
            first["filename"], first.get("subfolder", ""), first.get("type", "output")
        )
        if model:
            pp["model"] = model

    if (not pp.get("width") or not pp.get("height") or not pp.get("orientation")) and images:
        first = images[0]
        meta = get_image_metadata(
            first["filename"], first.get("subfolder", ""), first.get("type", "output")
        )
        width, height = meta.get("width"), meta.get("height")
        if width and height:
            pp["width"] = width
            pp["height"] = height
            orientation = compute_orientation(width, height)
            if orientation:
                pp["orientation"] = orientation

    prompt_params_json = json.dumps(pp, ensure_ascii=False)
    for img in images:
        try:
            # ComfyUI /history 在 Windows 上给的是反斜杠子目录，入库前统一成 `/`：
            # 否则唯一索引会把 `a\b` 与磁盘扫描写入的 `a/b` 当成两张图。
            subfolder = normalize_subfolder(img.get("subfolder", ""))
            img_type = img.get("type", "output")
            captured = captured_at_for_image(img["filename"], subfolder, img_type)
            update_fields = {
                Image.comfyui_prompt_id: comfy_pid,
                Image.job_id: job_id,
                Image.prompt_id: prompt_id,
                Image.view_url: build_view_url(img["filename"], subfolder, img_type),
                Image.prompt_params: prompt_params_json,
                Image.source: "local",
                Image.is_deleted: False,
            }
            if captured is not None:
                update_fields[Image.captured_at] = captured

            with db.atomic():
                upsert_image(
                    {
                        "job_id": job_id,
                        "prompt_id": prompt_id,
                        "comfyui_prompt_id": comfy_pid,
                        "filename": img["filename"],
                        "subfolder": subfolder,
                        "img_type": img_type,
                        "view_url": build_view_url(img["filename"], subfolder, img_type),
                        "preview": preview,
                        "prompt_params": prompt_params_json,
                        "captured_at": captured,
                        "source": "local",
                    },
                    update_fields,
                )

                nh = Image.get_or_none(
                    (Image.comfyui_prompt_id == comfy_pid)
                    & (Image.filename == img["filename"])
                    & (Image.subfolder == subfolder)
                    & (Image.img_type == img_type)
                )
                if nh:
                    # 入库 + 继承分类同一事务：避免"图进了库、分类没继承"的半截状态
                    inherit_prompt_taxonomy(nh.id)
                # 出图完成即铺缩略图：用户切到画廊时直接命中缓存，不在首屏现解码
                prewarm_thumbnail(img["filename"], subfolder, img_type)
        except Exception:
            logger.exception("写入历史失败: %s", img.get("filename"))


def refresh_from_pid(job_id: int, pid: str, retries: int = 2) -> dict | None:
    """按已知 pid 精确推进一个任务 —— ws 说「跑完了」时的快路径。

    只取 `/history/{pid}` 这一条（KB 级、几十毫秒），而不是整份队列+历史的
    全量快照（实测 1–3 秒）。这就是「完成时刻」从轮询周期级降到百毫秒级的原因。

    多条目 job 不走快路径：其余 pid 既不在队列也不在历史，会被 `_compute`
    当成「状态未知」逐条补查（最多 10 次外呼），反而更慢 —— 那种任务退回全量快照。
    """
    if not pid:
        return refresh_job(job_id)
    row = GenJob.get_or_none(GenJob.id == job_id)
    if row is None:
        return None
    job = normalize(row_to_dict(row))
    if job["status"] in TERMINAL:
        return job
    if len(job["items"]) != 1:
        return refresh_job(job_id)

    entry = None
    for attempt in range(max(1, retries + 1)):
        with metrics.timed("comfy.history_one", budget_ms=1000):
            entry = get_history_for_prompt(pid)
        if entry and pid in entry:
            break
        # ComfyUI 先发 executing(node=null) 再写 history，这里补一次读取；
        # 仍没有就交给下一轮对账，别在这里死等。
        if attempt < retries:
            time.sleep(0.15)
    if not entry or pid not in entry:
        metrics.incr("ws.history_miss")
        return None

    snapshot = ComfySnapshot(
        queue={},
        history={pid: entry[pid]},
        running=set(),
        pending=set(),
        progress=None,
        current_pid=None,
    )
    with metrics.timed("job.refresh.direct", budget_ms=500):
        return refresh_job(job_id, snapshot)


def refresh_job(job_id: int, snapshot: ComfySnapshot | None = None) -> dict | None:
    """推进一个任务。只允许 writer_loop 调用（测试可直接调用）。

    `snapshot` 由 `refresh_active_jobs` 每轮采集一次后共享；单独调用时自行采集。
    """
    row = GenJob.get_or_none(GenJob.id == job_id)
    if row is None:
        return None
    job = normalize(row_to_dict(row))
    if job["status"] in TERMINAL:
        return job

    # 网络查询放在锁外，避免阻塞 cancel / 其它 job 的短写入。
    # 仅在共享快照存在时传第二参：保留旧的 `_compute(job)` 单参猴子补丁兼容性。
    if snapshot is None:
        computed, newly_done = _compute(job)
    else:
        computed, newly_done = _compute(job, snapshot)
    run_meta_by_pid = computed.pop("_run_meta", {}) or {}

    with _lock:
        current = GenJob.get_or_none(GenJob.id == job_id)
        if current is None:
            return None
        if current.status in TERMINAL:
            # 计算期间被取消/完成：尊重已落库的终态，绝不"复活"
            return normalize(row_to_dict(current))

        # 提交阶段写回的 pid / 错误不能丢：_compute 基于锁外读到的陈旧 items，
        # 整体覆盖会让"已出图"的任务永远看不到 prompt_id。
        merged = _merge_items(computed["items"], _parse_items(current.items))
        done, errors, overall = _counts_and_status(merged, computed["status"], current.status)

        for item in newly_done:
            logger.info("任务 %s 完成一张：pid=%s images=%d",
                        job_id, item.get("comfyui_prompt_id"), len(item.get("images") or []))
            _insert_history_for_item(
                job_id, item.get("prompt_id"), item.get("comfyui_prompt_id"),
                item.get("images") or [], item.get("prompt_preview", ""),
                item.get("prompt_params"),
                run_meta=run_meta_by_pid.get(item.get("comfyui_prompt_id")),
            )

        GenJob.update(
            status=overall,
            done_count=done,
            error_count=errors,
            items=json.dumps(merged, ensure_ascii=False),
            updated_at=_utcnow(),
        ).where(GenJob.id == job_id).execute()

        stored = normalize(row_to_dict(GenJob.get_by_id(job_id)))

    publish(stored)
    return stored


# ---------------------------------------------------------------------------
# 取消：只影响本任务
# ---------------------------------------------------------------------------

def cancel_job(job_id: int) -> bool:
    row = GenJob.get_or_none(GenJob.id == job_id)
    if row is None:
        return False

    job = normalize(row_to_dict(row))
    # 终态任务不能取消：旧实现会把 done 任务的 job 改成 stopped，并把已失败的
    # 条目改写成 cancelled，等于篡改历史。
    if job["status"] in TERMINAL:
        return True
    pids = {str(it.get("comfyui_prompt_id")) for it in job["items"] if it.get("comfyui_prompt_id")}

    # 先看队列里哪些 pid 属于这个任务；ComfyUI 的 interrupt 没有 job 概念，
    # 旧的 cancel 直接 interrupt + clear_queue，会把别的任务正在跑的那张也杀掉。
    qdata = get_queue() or {}
    running = {
        str(e[1]) for e in qdata.get("queue_running", [])
        if isinstance(e, list) and len(e) > 1
    }
    pending = {
        str(e[1]) for e in qdata.get("queue_pending", [])
        if isinstance(e, list) and len(e) > 1
    }
    running_mine = running & pids
    pending_mine = pending & pids

    items = job["items"]
    changed = False
    for item in items:
        if item.get("status") in ("queued", "submitted", "pending", "running"):
            item["status"] = "cancelled"
            item["error"] = item.get("error") or "已取消"
            changed = True
    if not changed:
        return True

    done = sum(1 for i in items if i.get("status") == "done")
    errors = sum(1 for i in items if i.get("status") in ("error", "cancelled"))
    with _lock:
        GenJob.update(
            status="stopped",
            done_count=done,
            error_count=errors,
            items=json.dumps(items, ensure_ascii=False),
            updated_at=_utcnow(),
        ).where(GenJob.id == job_id).execute()

    if running_mine:
        interrupt()
    if pending_mine:
        delete_queue_items(sorted(pending_mine))

    snapshot = read_snapshot(job_id)
    if snapshot:
        publish(snapshot)
    logger.info("任务 %s 已取消（running=%d pending=%d）", job_id, len(running_mine), len(pending_mine))
    return True


def stop_all() -> int:
    """兼容旧 /api/jobs/stop_all：取消所有进行中的任务。"""
    ids = [r.id for r in GenJob.select(GenJob.id).where(GenJob.status.in_(["pending", "running"]))]
    for job_id in ids:
        try:
            cancel_job(job_id)
        except Exception:
            logger.exception("取消任务 %s 失败", job_id)
    return len(ids)


# ---------------------------------------------------------------------------
# 写者线程
# ---------------------------------------------------------------------------

def refresh_active_jobs(limit: int = 20) -> int:
    # 按「最久未刷新」轮转，而不是永远只取最新 20 个：横评一次提交几十个 job 时，
    # 较早的 job 会掉出窗口后再也得不到推进，任务永远停在 submitted，
    # 出图只能被磁盘扫描捡进库（没有 prompt_params）。
    ids = [
        r.id for r in GenJob.select(GenJob.id)
        .where(GenJob.status.in_(["pending", "running"]))
        .order_by(GenJob.updated_at.asc(), GenJob.id.asc())
        .limit(limit)
    ]
    metrics.set_gauge("jobs.active", len(ids))
    if not ids:
        return 0

    # 这一轮整体的耗时（含快照采集 + 每个任务的落库与发布）。
    # 它是「进度为什么不动」的第一现场：预算 3s，超了就该去看下面分项。
    with metrics.timed("writer.round", budget_ms=3000):
        # 一轮只采集一次 ComfyUI 快照，所有活跃任务共用；无活跃任务时不外呼。
        snapshot = fetch_comfy_snapshot()
        for job_id in ids:
            try:
                refresh_job(job_id, snapshot)
            except Exception:
                logger.exception("刷新任务 %s 失败", job_id)
    return len(ids)


def maintenance_loop(stop_event: threading.Event, sync_interval: float = 30.0,
                     integrity_interval: float = 600.0) -> None:
    """低频维护：同步 ComfyUI 历史 + 文件完整性巡检。

    刻意与写者线程分开：`sync_all()` 要拉 history、扫 output、逐张写库，
    实测单次要 **8 秒**。旧实现把它挂在 1 Hz 的写者循环里，等于每 30 秒
    让进度停 8 秒 —— 前端看到的就是「试跑进度一阵一阵跳」。
    """
    last_sync = 0.0
    # -1e9 保证启动后立刻巡检一次，不用等满一个周期
    last_integrity = -1e9
    while not stop_event.is_set():
        now = time.monotonic()
        if now - last_sync >= sync_interval:
            last_sync = now
            try:
                from app.routers.images import sync_all

                # 预算 5s：实测单次 8s，超了说明 output 变大或 history 变重，
                # 该考虑给 sync 也做增量（而不是让它继续吃满 8 秒）。
                with metrics.timed("maint.sync", budget_ms=5000):
                    added = sync_all()
                if added:
                    # 后台扫到新图（例如直接在 ComfyUI 里出的图）也要让前端知道，
                    # 否则画格里要多等一次手动刷新。
                    publish_images_changed("sync")
            except Exception:
                logger.exception("同步 ComfyUI 历史失败")

        if now - last_integrity >= integrity_interval:
            last_integrity = now
            try:
                from app.services.integrity import scan_missing

                with metrics.timed("maint.integrity", budget_ms=30000):
                    result = scan_missing()
                if result["marked"] or result["cleared"]:
                    logger.info(
                        "文件完整性巡检：检查 %s 条，新标记缺失 %s 条，恢复 %s 条",
                        result["checked"], result["marked"], result["cleared"],
                    )
            except Exception:
                logger.exception("文件完整性巡检失败")

        # 维护任务的粒度本身很粗，1s 的唤醒足够，也不必和 sync 时长耦合
        stop_event.wait(1.0)


_maintenance_lock = threading.Lock()
_maintenance_started = False


def start_maintenance(stop_event: threading.Event, sync_interval: float = 30.0,
                      integrity_interval: float = 600.0) -> threading.Thread | None:
    """启动维护线程（幂等）；返回是否新建。"""
    global _maintenance_started
    with _maintenance_lock:
        if _maintenance_started:
            return None
        _maintenance_started = True
    thread = threading.Thread(
        target=maintenance_loop,
        args=(stop_event, sync_interval, integrity_interval),
        daemon=True,
        name="job-maintenance",
    )
    thread.start()
    return thread


def writer_loop(stop_event: threading.Event, interval: float = 1.0,
                sync_interval: float = 30.0, integrity_interval: float = 600.0) -> None:
    """后台唯一写者：只推进活跃任务（同步 / 巡检交给 maintenance_loop）。

    两种推进方式并存：
    - **即时**：ws 说某个 pid 跑完了 → `request_refresh` 登记 + 叫醒 → 这里用
      单条 history 精确落库（百毫秒级），不等轮询周期；
    - **对账**：ws 连着时每 5 秒一次全量快照；ws 不可用时回到 1 秒一次。
      「慢」只在兜底路径上，正常路径不依赖它。

    这是一个普通线程，不是 async task —— 旧的 job_monitor_loop 在事件循环里
    跑同步 HTTP/DB，ComfyUI 一慢就会阻塞所有请求。
    """
    logger.info(
        "任务写者线程已启动（interval=%.1fs, sync=%.0fs, integrity=%.0fs）",
        interval, sync_interval, integrity_interval,
    )
    start_maintenance(stop_event, sync_interval, integrity_interval)

    last_summary = time.monotonic()
    last_sentinel_warn = 0.0
    #: 这段窗口里有没有任务在跑。没有就不打汇总日志 —— 空闲时段 12 行/小时纯噪音。
    saw_activity = False
    while not stop_event.is_set():
        started = time.monotonic()
        active = 0

        # 1) 先把 ws 报上来的「这个跑完了」处理掉：一次只有一条 history 要取。
        urgent = take_urgent()
        for job_id, pid in urgent:
            try:
                refresh_from_pid(job_id, pid)
                active += 1
            except Exception:
                logger.exception("即时推进任务 %s 失败", job_id)

        # 2) 没有即时事件才跑对账轮：有事件时这一轮省掉，避免刚写完又去拉全量快照。
        if not urgent:
            try:
                active = refresh_active_jobs()
            except Exception:
                logger.exception("刷新活跃任务失败")

        now = time.monotonic()
        if active:
            saw_activity = True
            # 沉默哨兵：有活跃任务却长时间没有任何事件，说明链路断了（而不是「没变化」）。
            # 这是本轮五个问题里最难自己冒出来的那一类 —— 让它自己喊。
            age = last_publish_age()
            if age > 20 and now - last_sentinel_warn > 60:
                last_sentinel_warn = now
                logger.warning(
                    "进度链路疑似中断：%d 个活跃任务，已 %.0fs 无任务事件（查 ComfyUI 连接与写者线程）",
                    active, age,
                )
        if now - last_summary >= 300:
            last_summary = now
            if saw_activity:
                metrics.log_summary("度量汇总（5min）")
                saw_activity = False

        # 3) 等待：ws 活着时对账降到 5s（ComfyUI 少挨 5 倍请求），断了立刻回到 1s。
        #    被 request_refresh 叫醒时提前返回，即时事件不必等满一个周期。
        elapsed = time.monotonic() - started
        base = interval
        try:
            from app.services import comfy_events

            if comfy_events.is_alive():
                base = max(interval, RECONCILE_INTERVAL)
        except Exception:  # noqa: BLE001 —— 事件源出问题就退回快轮询
            base = interval
        urgent_wait(stop_event, max(0.2, base - elapsed))
    logger.info("任务写者线程已停止")

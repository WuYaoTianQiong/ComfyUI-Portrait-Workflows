"""ComfyUI 事件源：消息路由与「按 pid 精确推进」的快路径。

这一层的价值全在**不连真 ComfyUI 也能验证**：ws 消息 → 两类动作（推进度 /
登记即时推进）的映射、以及完成时只取一条 history 就能落定。真正连不上的
情况由写者的轮询兜底，不在这里测。
"""
import json

import pytest


def _drain(q, timeout=1.0):
    return q.get(timeout=timeout)


def test_ws_url_converts_http_to_ws_and_carries_client_id():
    from app.services import comfy_events

    url = comfy_events.ws_url()
    assert url.startswith("ws://")
    assert url.endswith("/ws?clientId=" + url.rsplit("clientId=", 1)[1])
    assert "clientId=atelier-" in url


def test_progress_message_publishes_lightweight_event(api):
    from app.services import comfy_events, job_state

    job_state.register_pid("pid-pro", 42)
    q = job_state.subscribe()
    try:
        comfy_events.handle_message({
            "type": "progress",
            "data": {"value": 7, "max": 20, "prompt_id": "pid-pro", "node": "12"},
        })
        event = _drain(q)
        assert event["type"] == "progress"
        assert event["data"]["job_id"] == 42
        assert event["data"]["progress"] == {"progress": 7, "max": 20, "current_node": "12"}
        # 进度帧不能占事件序号，否则会把可重放的 job 快照挤出日志
        assert "seq" not in event
    finally:
        job_state.unsubscribe(q)


def test_unknown_pid_is_ignored(api):
    from app.services import comfy_events, job_state

    q = job_state.subscribe()
    try:
        comfy_events.handle_message({"type": "progress", "data": {"value": 1, "max": 2, "prompt_id": "nope"}})
        comfy_events.handle_message({"type": "executing", "data": {"node": None, "prompt_id": "nope"}})
        assert job_state.take_urgent() == []
        assert q.qsize() == 0
    finally:
        job_state.unsubscribe(q)


def test_executing_a_node_is_not_completion(api):
    """`executing` 每个节点都会发一次；只有 node=null 才是「整张跑完了」。"""
    from app.services import comfy_events, job_state

    job_state.register_pid("pid-node", 7)
    comfy_events.handle_message({"type": "executing", "data": {"node": "3", "prompt_id": "pid-node"}})
    assert job_state.take_urgent() == []

    comfy_events.handle_message({"type": "executing", "data": {"node": None, "prompt_id": "pid-node"}})
    assert job_state.take_urgent() == [(7, "pid-node")]


def test_execution_error_also_requests_an_immediate_refresh(api):
    from app.services import comfy_events, job_state

    job_state.register_pid("pid-err", 9)
    comfy_events.handle_message({
        "type": "execution_error",
        "data": {"prompt_id": "pid-err", "exception_message": "CUDA out of memory"},
    })
    assert job_state.take_urgent() == [(9, "pid-err")]


def test_request_refresh_is_idempotent_per_job(api):
    """同一任务连发多次（节点事件 + 终态事件）只该推进一次。"""
    from app.services import job_state

    job_state.request_refresh(11, "pid-a")
    job_state.request_refresh(11, "pid-b")
    assert job_state.take_urgent() == [(11, "pid-b")]
    assert job_state.take_urgent() == []


def test_refresh_from_pid_uses_single_history_entry(api, monkeypatch):
    """快路径：只取 /history/{pid} 一条，就能把任务落到 done 并插入成图。"""
    from app.config import settings
    from app.models import Image
    from app.services import job_state

    image_path = settings.output_dir / "ws-fast-path.png"
    image_path.parent.mkdir(parents=True, exist_ok=True)
    image_path.write_bytes(b"x")
    job_id = job_state.create_job(
        "single", "快路径", [{"prompt_id": 0, "comfyui_prompt_id": "pid-fast", "status": "running"}],
        "", "portrait", "1.0x",
    )

    calls: list[str] = []

    def fake_history(pid):
        calls.append(pid)
        return {pid: {"outputs": {"9": {"images": [{"filename": "ws-fast-path.png",
                                                     "subfolder": "", "type": "output"}]}}}}

    monkeypatch.setattr(job_state, "get_history_for_prompt", fake_history)
    try:
        job_state.refresh_from_pid(job_id, "pid-fast")
        snap = job_state.read_snapshot(job_id)
        assert snap["status"] == "done"
        assert snap["items"][0]["images"][0]["filename"] == "ws-fast-path.png"
        assert calls == ["pid-fast"], "不该为了一个 pid 去拉全量队列/历史"
        assert Image.select().where(Image.filename == "ws-fast-path.png").count() == 1
    finally:
        image_path.unlink(missing_ok=True)


def test_refresh_from_pid_falls_back_when_history_not_written_yet(api, monkeypatch):
    """ComfyUI 先发 executing(node=null) 再写 history：取不到就交给对账，别死等。"""
    from app.services import job_state

    job_id = job_state.create_job(
        "single", "还没写历史", [{"prompt_id": 0, "comfyui_prompt_id": "pid-late", "status": "running"}],
        "", "portrait", "1.0x",
    )
    monkeypatch.setattr(job_state, "get_history_for_prompt", lambda pid: {})
    assert job_state.refresh_from_pid(job_id, "pid-late", retries=0) is None
    snap = job_state.read_snapshot(job_id)
    assert snap["status"] in ("pending", "running")
    assert snap["items"][0]["status"] == "running"


def test_history_error_is_marked_error_not_done(api):
    """ComfyUI 执行失败也会写 history 条目 —— 不能因为「在 history 里」就当成功。

    旧口径把这种情况记成「已完成但没图」，前端只能看到空格子，甚至被误判成
    「成图被删」。这条用例把分流钉住。
    """
    from app.services import job_state

    job_id = job_state.create_job(
        "single", "执行失败", [{"prompt_id": 0, "comfyui_prompt_id": "pid-boom", "status": "running"}],
        "", "portrait", "1.0x",
    )
    entry = {
        "status": {
            "status_str": "error",
            "messages": [["execution_error", {"exception_message": "CUDA out of memory"}]],
        },
        "outputs": {},
    }
    snapshot = job_state.ComfySnapshot(
        queue={}, history={"pid-boom": entry}, running=set(), pending=set(),
        progress=None, current_pid=None,
    )
    job_state.refresh_job(job_id, snapshot)

    snap = job_state.read_snapshot(job_id)
    assert snap["status"] == "error"
    assert "CUDA out of memory" in snap["items"][0]["error"]
    assert snap["items"][0]["images"] == []


def test_progress_state_message_picks_the_running_node(api):
    """本机这版 ComfyUI 发的是 `progress_state`（多节点一次性打包）。"""
    from app.services import comfy_events, job_state

    job_state.register_pid("pid-state", 66)
    q = job_state.subscribe()
    try:
        comfy_events.handle_message({
            "type": "progress_state",
            "data": {
                "prompt_id": "pid-state",
                "nodes": {
                    "3": {"value": 0, "max": 20, "state": "pending"},
                    "12": {"value": 9, "max": 20, "state": "running"},
                    "15": {"value": 4, "max": 4, "state": "finished"},
                },
            },
        })
        event = _drain(q)
        assert event["data"]["progress"] == {"progress": 9, "max": 20, "current_node": "12"}
    finally:
        job_state.unsubscribe(q)


def test_push_prompt_carries_the_same_client_id_as_the_event_stream(api, monkeypatch):
    """提交与订阅必须同一个 sid。

    ComfyUI 只在 prompt 的 extra_data.client_id 里认人；不带的话
    `server.client_id = None`，executing/progress_state 一条都不发。
    """
    from app.services import comfy_events
    from app.services import comfyui_client

    captured: dict = {}

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"prompt_id": "pid-1"}

    class FakeClient:
        def post(self, url, content=None, headers=None, timeout=None):
            captured["body"] = json.loads(content.decode("utf-8"))
            return FakeResp()

    monkeypatch.setattr(comfyui_client, "get_sync_client", lambda: FakeClient())
    comfyui_client.push_prompt({"1": {"class_type": "SaveImage", "inputs": {}}})

    assert captured["body"]["client_id"] == comfyui_client.CLIENT_ID
    assert comfyui_client.CLIENT_ID in comfy_events.ws_url()


def test_duplicate_progress_frames_are_collapsed(api):
    """`progress` 与 `progress_state` 会对同一步各发一次，不能推两遍。"""
    from app.services import comfy_events, job_state

    job_state.register_pid("pid-dup", 21)
    q = job_state.subscribe()
    try:
        for _ in range(2):
            comfy_events.handle_message({
                "type": "progress",
                "data": {"value": 5, "max": 20, "prompt_id": "pid-dup", "node": "3"},
            })
            comfy_events.handle_message({
                "type": "progress_state",
                "data": {"prompt_id": "pid-dup", "nodes": {"3": {"value": 5, "max": 20, "state": "running"}}},
            })
        first = _drain(q)
        assert first["data"]["progress"]["progress"] == 5
        assert q.qsize() == 0, "同一步的重复帧应该被合并"
        # 换一步（值变了）要照常推
        comfy_events.handle_message({
            "type": "progress",
            "data": {"value": 6, "max": 20, "prompt_id": "pid-dup", "node": "3"},
        })
        assert _drain(q)["data"]["progress"]["progress"] == 6
    finally:
        job_state.unsubscribe(q)


def test_progress_event_survives_a_full_subscriber_queue(api):
    """进度是易失信息：队列满了宁可丢这一帧，也不能挤掉还没送达的 job 快照。"""
    from app.services import job_state

    q = job_state.subscribe()
    try:
        job_state.publish({"id": 5, "status": "running"})
        # 塞满队列（上限 500），再多推一帧进度
        for _ in range(600):
            job_state.publish_progress(5, {"progress": 1, "max": 2, "current_node": ""})
        first = _drain(q)
        assert first["type"] == "job", "第一条 job 快照不该被进度帧挤掉"
    finally:
        job_state.unsubscribe(q)

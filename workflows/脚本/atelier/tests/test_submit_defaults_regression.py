"""出图提交必须补全必填默认值 —— `aspect_ratio=None` 被 ComfyUI 400 的回归守卫。

事故：把 `_fill_required_defaults` 改成"列表模式下只用缓存"后，提交时如果
object_info 缓存为空就不会补 `aspect_ratio`，ComfyUI 以
`value_not_in_list: aspect_ratio: None not in [...]` 拒收整个 prompt，
一批任务连续失败。这里锁死"补默认值绝不降级"。
"""

import app.services.comfyui_client as client
from app.services import workflow_parser as P

#: 模拟 ComfyUI /object_info 里 ResolutionSizer 的必填下拉
OBJECT_INFO = {
    "ResolutionSizer": {
        "input": {
            "required": {
                "aspect_ratio": [
                    "COMBO",
                    {
                        "options": ["1:1 (Square)", "2:3 (Portrait Photo)"],
                        "default": "2:3 (Portrait Photo)",
                    },
                ],
            }
        }
    },
}

NODE = {
    "4": {"class_type": "ResolutionSizer", "inputs": {}, "_meta": {"title": "分辨率"}},
}


def _patch_object_info(monkeypatch):
    monkeypatch.setattr(client, "_object_info", OBJECT_INFO)
    monkeypatch.setattr(client, "_object_info_fail_until", 0.0)
    import time

    monkeypatch.setattr(client, "_object_info_at", time.monotonic())


def test_fill_defaults_runs_outside_list_mode(api, monkeypatch):
    """正常提交路径：缺省值必须被补上。"""
    _patch_object_info(monkeypatch)
    api_wf = {"4": {"class_type": "ResolutionSizer", "inputs": {}, "_meta": {}}}
    P._fill_required_defaults(api_wf)
    assert api_wf["4"]["inputs"]["aspect_ratio"] == "2:3 (Portrait Photo)"


def test_fill_defaults_still_runs_inside_cached_object_info_mode(api, monkeypatch):
    """关键回归：即使在 cached_object_info_only 里，补默认值也**必须**联网取全量。

    这条曾被我改坏 —— 提交线程若恰好带着列表模式，aspect_ratio 补不上，
    ComfyUI 直接 400。
    """
    _patch_object_info(monkeypatch)
    api_wf = {"4": {"class_type": "ResolutionSizer", "inputs": {}, "_meta": {}}}
    with P.cached_object_info_only():
        P._fill_required_defaults(api_wf)
    assert api_wf["4"]["inputs"]["aspect_ratio"] == "2:3 (Portrait Photo)"


def test_ensure_api_format_skips_prefill_only_when_asked(api, monkeypatch):
    """列表模式跳过补默认值；提交模式照补。"""
    _patch_object_info(monkeypatch)
    workflow = {
        "nodes": [
            {
                "id": 4, "type": "ResolutionSizer", "mode": 0,
                "inputs": [], "widgets_values": [],
            }
        ],
        "links": [],
    }
    # 提交：带上默认值
    api_wf = P.ensure_api_format(workflow)
    assert api_wf["4"]["inputs"].get("aspect_ratio") == "2:3 (Portrait Photo)"

    # 列表：不补，也不联网（这里 object_info 有缓存，重点是不补）
    with P.skip_default_prefill():
        listed = P.ensure_api_format(workflow)
    assert "aspect_ratio" not in listed["4"]["inputs"]


def test_skip_prefill_is_thread_scoped():
    """skip_default_prefill 不能泄漏到其它线程（否则提交会丢默认值）。"""
    import threading

    seen = {}

    def worker():
        with P.skip_default_prefill():
            seen["inside"] = getattr(P._list_mode, "skip_prefill", False)

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    seen["outside"] = getattr(P._list_mode, "skip_prefill", False)
    assert seen["inside"] is True
    assert seen["outside"] is False

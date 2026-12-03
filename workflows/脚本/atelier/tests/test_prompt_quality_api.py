"""提示词质量治理接口：/prompts/duplicates 与 /prompts/ethnicity。"""

from app.services.fragment_syntax import render

FACE_BAIYE = ("一位二十出头的中国女孩，五官精致细腻，乌黑的眼瞳，柔和的眼妆，唇色自然；"
              "黑色长发凌乱，垂着刘海；她轻咬下唇，眼睛半睁，目光沉醉迷离。")
POSE = ("她躺在凌乱的床上，双腿分开，一条腿抬起，剃得干净的下体完全露出，肛门也隐约可见；"
        "她直视镜头，一只手抚着自己的唇，另一只手自然地搭在胸前。")


def _full(face=FACE_BAIYE, light="天花板附近亮着暖色LED灯，暖光洒下。", tech="早期手机低分辨率照片。"):
    return render([
        {"type": "人物面部", "content": face},
        {"type": "人物身材", "content": "腰肢纤细，小腹平坦光滑，腹部只有浅浅的线条。"},
        {"type": "人物服饰", "content": "她穿着一件oversized的黄色卫衣，下身赤裸。"},
        {"type": "姿态动作", "content": POSE},
        {"type": "拍摄视角", "content": "极端低角度仰拍的自拍视角，镜头贴近她的大腿。"},
        {"type": "场景环境", "content": "现代卧室，床单揉皱，枕头歪斜。"},
        {"type": "光影色调", "content": light},
        {"type": "画风技术", "content": tech},
    ])


def _scan(api, scope="all", force=True):
    """触发后台查重并等到完成，返回结果。"""
    started = api.post("/api/prompts/duplicates/scan",
                       json={"scope": scope, "force": force}).json()
    if started.get("reused"):
        return started["scan"]
    scan_id = started["id"]
    import time

    for _ in range(200):
        body = api.get(f"/api/prompts/duplicates/scan/{scan_id}").json()
        if body.get("status") in ("done", "failed"):
            return body
        time.sleep(0.05)
    raise AssertionError("查重任务超时")


def test_duplicates_endpoint_lists_groups(api, seed_prompt):
    seed_prompt(name="卧室床铺·黄卫衣·百叶窗光", prompt=_full(), tags="18+")
    seed_prompt(name="卧室床铺·黄卫衣·闪光仰拍",
                prompt=_full(light="暖色灯光从上方洒下。", tech="闪光灯摄影风格的影像。"),
                tags="18+")
    seed_prompt(name="无关条目", prompt=_full(
        face="一位三十岁的日本女性，短发，双眼皮。",
        light="完全不同的冷蓝月光。", tech="油画质感。"), tags="18+")

    body = api.get("/api/prompts/duplicates?scope=18%2B").json()
    assert body["group_count"] == 0, "没扫描前不该现算"
    assert body["stale"] is True

    scan = _scan(api, "18+")
    assert scan["analyzed"] == 3
    assert scan["group_count"] == 1
    assert len(scan["groups"][0]["dups"]) == 1


def test_duplicates_reads_cached_result_without_recomputing(api, seed_prompt):
    """扫描一次后，GET 不再计算；库没变时不会重新扫。"""
    seed_prompt(name="a", prompt=_full(), tags="18+")
    seed_prompt(name="b", prompt=_full(), tags="18+")
    _scan(api, "18+")

    body = api.get("/api/prompts/duplicates?scope=18%2B").json()
    assert body["stale"] is False
    assert body["group_count"] == 1

    # 库没变 + force=False → 直接复用，不建新任务
    again = api.post("/api/prompts/duplicates/scan",
                     json={"scope": "18+", "force": False}).json()
    assert again["reused"] is True


def test_scan_marks_stale_after_library_changes(api, seed_prompt):
    seed_prompt(name="a", prompt=_full(), tags="18+")
    seed_prompt(name="b", prompt=_full(), tags="18+")
    _scan(api, "18+")
    seed_prompt(name="c", prompt=_full(face="一位二十二岁的韩国女孩，短发。"), tags="18+")
    body = api.get("/api/prompts/duplicates?scope=18%2B").json()
    assert body["stale"] is True, "库变了应提示重新查重"


def test_duplicates_scope_filters_18plus(api, seed_prompt):
    seed_prompt(name="a", prompt=_full(), tags="女孩")
    seed_prompt(name="b", prompt=_full(), tags="女孩")
    assert _scan(api, "18+")["analyzed"] == 0
    assert _scan(api, "all")["group_count"] == 1


def test_scan_rejects_bad_scope(api):
    assert api.post("/api/prompts/duplicates/scan",
                    json={"scope": "bogus"}).status_code == 400


def test_scan_progress_endpoint_404(api):
    assert api.get("/api/prompts/duplicates/scan/999999").status_code == 404


def test_duplicates_delete_removes_only_listed_ids(api, seed_prompt):
    keep = seed_prompt(name="保留", prompt=_full(), tags="18+")
    dup = seed_prompt(name="删除", prompt=_full(), tags="18+")
    res = api.post("/api/prompts/duplicates/delete", json={"ids": [dup.id]})
    assert res.status_code == 200
    assert res.json()["deleted"] == 1
    remaining = api.get("/api/prompts/ids").json()
    ids = remaining.get("ids") or [r["id"] for r in remaining.get("items", [])]
    assert keep.id in ids
    assert dup.id not in ids


def test_duplicates_delete_clears_template_fragments(api, seed_prompt):
    """template_fragments.prompt_id 有外键，不清就会 500（真实踩过）。"""
    from app.models import Template, TemplateFragment

    dup = seed_prompt(name="x", prompt=_full(), tags="18+")
    tpl = Template.create(name="t")
    TemplateFragment.create(
        template_id=tpl.id, prompt_id=dup.id, fragment_type="人物面部",
        cached_content="x", sort_order=0)
    res = api.post("/api/prompts/duplicates/delete", json={"ids": [dup.id]})
    assert res.status_code == 200, res.text
    assert TemplateFragment.select().count() == 0


def test_duplicates_delete_keeps_images(api, seed_prompt, seed_history):
    """删提示词只解除出图关联，不能动画廊里的图。"""
    from app.models import Image

    dup = seed_prompt(name="x", prompt=_full(), tags="18+")
    seed_history(prompt_id=dup.id, filename="keep_me.png")
    api.post("/api/prompts/duplicates/delete", json={"ids": [dup.id]})
    assert Image.select().count() == 1
    assert Image.get().prompt_id is None


def test_duplicates_delete_dry_run(api, seed_prompt):
    dup = seed_prompt(name="x", prompt=_full(), tags="18+")
    res = api.post("/api/prompts/duplicates/delete",
                   json={"ids": [dup.id], "dry_run": True}).json()
    assert res["dry_run"] is True
    assert res["deleted"] == [dup.id]
    # dry_run 不删：条目还在，所以查重仍能分析到它
    assert _scan(api, "all")["analyzed"] == 1


def test_duplicates_delete_rejects_empty(api):
    assert api.post("/api/prompts/duplicates/delete", json={"ids": []}).status_code == 400


def test_duplicates_route_not_shadowed_by_prompt_id(api):
    """`/prompts/duplicates` 必须命中自定义路由，而不是被当成 prompt_id 返回 422。"""
    res = api.get("/api/prompts/duplicates")
    assert res.status_code == 200, res.text
    assert "groups" in res.json()


# ---------------------------------------------------------------------------
# 族裔
# ---------------------------------------------------------------------------

def test_ethnicity_lists_only_changed_items(api, seed_prompt):
    seed_prompt(name="需要改", prompt=_full(face="她五官精致，眼神平静。"), tags="18+")
    seed_prompt(name="不用改", prompt=_full(), tags="18+")
    body = api.get("/api/prompts/ethnicity?scope=18%2B").json()
    assert body["analyzed"] == 2
    assert body["changed"] == 1
    item = body["items"][0]
    assert item["name"] == "需要改"
    assert "东亚" in item["face_after"] or "亚洲" in item["face_after"]


def test_ethnicity_apply_updates_prompt_and_rerun_is_noop(api, seed_prompt):
    target = seed_prompt(name="需要改", prompt=_full(face="她五官精致，眼神平静。"), tags="18+")
    res = api.post("/api/prompts/ethnicity/apply", json={"items": [{"id": target.id}]})
    assert res.status_code == 200, res.text
    assert len(res.json()["applied"]) == 1

    detail = api.get(f"/api/prompts/{target.id}").json()
    assert "东亚" in detail["prompt"] or "亚洲" in detail["prompt"]
    assert detail["prompt"].count("【人物面部】") == 1

    # 幂等：再跑一次不应再有改动
    again = api.get("/api/prompts/ethnicity?scope=18%2B").json()
    assert again["changed"] == 0


def test_ethnicity_apply_keeps_other_fragments(api, seed_prompt):
    target = seed_prompt(name="x", prompt=_full(face="她五官精致，眼神平静。"), tags="18+")
    api.post("/api/prompts/ethnicity/apply", json={"items": [{"id": target.id}]})
    detail = api.get(f"/api/prompts/{target.id}").json()
    for ftype in ("姿态动作", "场景环境", "光影色调", "画风技术", "人物服饰", "拍摄视角"):
        assert f"【{ftype}】" in detail["prompt"]


def test_ethnicity_apply_skips_stale_revision(api, seed_prompt):
    target = seed_prompt(name="x", prompt=_full(face="她五官精致，眼神平静。"), tags="18+")
    res = api.post("/api/prompts/ethnicity/apply", json={
        "items": [{"id": target.id, "updated_at": "1999-01-01 00:00:00"}]}).json()
    assert res["applied"] == []
    assert res["skipped"][0]["reason"].startswith("已被修改")


def test_ethnicity_apply_dry_run(api, seed_prompt):
    target = seed_prompt(name="x", prompt=_full(face="她五官精致，眼神平静。"), tags="18+")
    before = api.get(f"/api/prompts/{target.id}").json()["prompt"]
    res = api.post("/api/prompts/ethnicity/apply",
                   json={"items": [{"id": target.id}], "dry_run": True}).json()
    assert res["dry_run"] is True
    assert len(res["applied"]) == 1
    assert api.get(f"/api/prompts/{target.id}").json()["prompt"] == before


def test_ethnicity_apply_rejects_empty(api):
    assert api.post("/api/prompts/ethnicity/apply", json={"items": []}).status_code == 400


def test_ethnicity_scope_validation(api):
    assert api.get("/api/prompts/ethnicity?scope=bogus").status_code == 400
    assert api.get("/api/prompts/duplicates?scope=bogus").status_code == 400

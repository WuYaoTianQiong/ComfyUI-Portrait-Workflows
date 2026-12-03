"""图片内容分级契约：不逐张人工标，继承来源提示词的三态口径。

口径见 `app/services/asset_meta.py`：
- 图片显式覆盖 > 来源提示词分级（nsfw / safe / pending）> 安全；
- 列表 / 全选 id / 分面必须同口径（否则"筛出来 3 张、全选选到 5 张"）；
- 未关联提示词的历史图按安全处理，仍可单张覆盖成 18+。
"""
from __future__ import annotations

import pytest

from app.services import asset_meta


@pytest.fixture()
def rated_images(api, seed_prompt, seed_history):
    """一组覆盖三种分级 + 一张未关联提示词的图片。"""
    pending_prompt = seed_prompt(name="泳装", prompt="【人物服饰】泳装", tags="泳装")
    nsfw_prompt = seed_prompt(name="显式18+", prompt="【人物服饰】成人向", tags="18+")
    asset_meta.set_override("prompt", str(nsfw_prompt.id), rating="nsfw")
    safe_prompt = seed_prompt(name="普通", prompt="【人物服饰】白衬衫", tags="日常")

    return {
        "pending": seed_history(filename="pending_00001_.png", prompt_id=pending_prompt.id),
        "nsfw": seed_history(filename="nsfw_00001_.png", prompt_id=nsfw_prompt.id),
        "safe": seed_history(filename="safe_00001_.png", prompt_id=safe_prompt.id),
        "orphan": seed_history(filename="orphan_00001_.png"),
    }


def test_image_inherits_prompt_rating(api, rated_images):
    """图片跟着来源提示词走：提示词标了 18+，它出的图也是 18+。"""
    expected = {
        "nsfw": {rated_images["nsfw"].id},
        "pending": {rated_images["pending"].id},
        "safe": {rated_images["safe"].id, rated_images["orphan"].id},
    }
    for rating, ids in expected.items():
        body = api.get("/api/images", params={"content_rating": rating}).json()
        assert {item["id"] for item in body["items"]} == ids
        assert all(item["content_rating"] == rating for item in body["items"])


def test_image_list_ids_and_stats_share_one_rule(api, rated_images):
    """列表 / 全选 id / 分面 / 统计必须同一口径。"""
    ids = api.get("/api/images/ids", params={"content_rating": "nsfw"}).json()["ids"]
    assert ids == [rated_images["nsfw"].id]

    listed = api.get("/api/images", params={"content_rating": "nsfw"}).json()["items"]
    assert [item["id"] for item in listed] == ids

    stats = api.get("/api/assets/stats").json()["image"]
    assert stats == {"total": 4, "nsfw": 1, "pending": 1, "safe": 2}


def test_image_override_beats_prompt_rating(api, rated_images):
    """单张覆盖优先：提示词是待确认，但人工看图确认安全就能放行。"""
    asset_meta.set_override("image", str(rated_images["pending"].id), rating="safe")

    safe_ids = {
        item["id"]
        for item in api.get("/api/images", params={"content_rating": "safe"}).json()["items"]
    }
    assert rated_images["pending"].id in safe_ids

    pending_ids = {
        item["id"]
        for item in api.get("/api/images", params={"content_rating": "pending"}).json()["items"]
    }
    assert rated_images["pending"].id not in pending_ids


def test_empty_result_is_not_a_sql_error(api, seed_prompt, seed_history):
    """没有任何 nsfw 图时筛选要返回空列表，不能因为 IN () 触发 500。"""
    seed_history(filename="only_safe_00001_.png", prompt_id=seed_prompt().id)
    resp = api.get("/api/images", params={"content_rating": "nsfw"})
    assert resp.status_code == 200
    assert resp.json()["items"] == []
    assert resp.json()["total"] == 0


def test_ratings_for_accepts_single_row(api, seed_history):
    """单条路径（详情页）与批量路径结果一致。"""
    image = seed_history(filename="single_00001_.png")
    assert asset_meta.image_ratings_for([image]) == {image.id: "safe"}


# ---------------------------------------------------------------------------
# 人工分级：右键 / 批量条 → POST /api/images/rating
# ---------------------------------------------------------------------------


def test_set_rating_syncs_source_prompt(api, seed_prompt, seed_history):
    """图片标 18+ 时同步写来源提示词；同一提示词的其它图跟着变。"""
    prompt = seed_prompt(name="共享", prompt="【人物服饰】白衬衫")
    first = seed_history(filename="sync_1.png", prompt_id=prompt.id)
    second = seed_history(filename="sync_2.png", prompt_id=prompt.id)

    resp = api.post("/api/images/rating", json={"ids": [first.id], "rating": "nsfw"})
    assert resp.status_code == 200
    assert resp.json() == {"success": True, "updated": 1, "prompts_updated": 1}

    # 提示词自己的分级变了
    prompt_row = api.get("/api/prompts", params={"content_rating": "nsfw"}).json()["prompts"]
    assert prompt.id in {row["id"] for row in prompt_row}
    # 同一提示词下没被选中的那张也继承成 18+
    nsfw_ids = set(asset_meta.image_ids_by_rating("nsfw"))
    assert {first.id, second.id} <= nsfw_ids


def test_batch_rating_writes_all_ids_in_one_request(api, seed_prompt, seed_history):
    """批量条：一次请求写多张（含跨提示词）。"""
    a = seed_prompt(name="A", prompt="【人物服饰】A")
    b = seed_prompt(name="B", prompt="【人物服饰】B")
    images = [
        seed_history(filename="batch_1.png", prompt_id=a.id),
        seed_history(filename="batch_2.png", prompt_id=a.id),
        seed_history(filename="batch_3.png", prompt_id=b.id),
    ]

    body = api.post(
        "/api/images/rating", json={"ids": [i.id for i in images], "rating": "nsfw"}
    ).json()
    assert body["updated"] == 3
    assert body["prompts_updated"] == 2
    assert set(asset_meta.image_ids_by_rating("nsfw")) == {i.id for i in images}


def test_sync_prompt_can_be_disabled(api, seed_prompt, seed_history):
    """关掉同步：只改图片覆盖，提示词保持原样（适合个别图敏感）。"""
    prompt = seed_prompt(name="干净提示词", prompt="【人物服饰】白衬衫")
    image = seed_history(filename="local_only.png", prompt_id=prompt.id)

    body = api.post(
        "/api/images/rating",
        json={"ids": [image.id], "rating": "nsfw", "sync_prompt": False},
    ).json()
    assert body == {"success": True, "updated": 1, "prompts_updated": 0}

    assert asset_meta.image_ratings_for([image]) == {image.id: "nsfw"}
    prompts = api.get("/api/prompts", params={"content_rating": "nsfw"}).json()["prompts"]
    assert prompt.id not in {row["id"] for row in prompts}


def test_manual_pending_is_persisted_not_derived(api, seed_prompt, seed_history):
    """手标「待确认」落库：提示词本身没有敏感词也能稳定停在 pending。"""
    prompt = seed_prompt(name="干净", prompt="【人物面部】普通面部")
    image = seed_history(filename="pending_manual.png", prompt_id=prompt.id)

    api.post("/api/images/rating", json={"ids": [image.id], "rating": "pending"})

    row = api.get("/api/assets/overrides", params={"asset_type": "prompt", "rating": "pending"})
    assert [r["asset_key"] for r in row.json()] == [str(prompt.id)]
    listed = api.get("/api/prompts", params={"content_rating": "pending"}).json()["prompts"]
    assert prompt.id in {r["id"] for r in listed}


def test_clear_rating_returns_to_derived_state(api, seed_prompt, seed_history):
    """清除覆盖：图片与提示词都回落派生口径（这里提示词无敏感词 → 安全）。"""
    prompt = seed_prompt(name="普通", prompt="【人物服饰】白衬衫")
    image = seed_history(filename="clear_me.png", prompt_id=prompt.id)
    api.post("/api/images/rating", json={"ids": [image.id], "rating": "nsfw"})
    assert image.id in set(asset_meta.image_ids_by_rating("nsfw"))

    body = api.post("/api/images/rating", json={"ids": [image.id], "rating": ""}).json()
    assert body["updated"] == 1
    assert image.id in set(asset_meta.image_ids_by_rating("safe"))
    # 覆盖行允许留壳（rating=None 表示继承），关键是没有任何显式分级残留
    rows = api.get("/api/assets/overrides", params={"asset_type": "prompt"}).json()
    assert [r["rating"] for r in rows] == [None] * len(rows)


def test_rating_endpoint_rejects_bad_input(api, seed_history):
    """非法分级 400；id 全不存在 404（不静默返回 0）。"""
    image = seed_history(filename="bad_input.png")
    assert api.post(
        "/api/images/rating", json={"ids": [image.id], "rating": "r18"}
    ).status_code == 400
    assert api.post(
        "/api/images/rating", json={"ids": [999999], "rating": "nsfw"}
    ).status_code == 404
    # 空 ids 是合法的 no-op（前端可能点了没选中的菜单）
    assert api.post("/api/images/rating", json={"ids": [], "rating": "nsfw"}).json()[
        "updated"
    ] == 0

"""安全删除提示词：连带清理所有引用它的行。

`template_fragments` 有两条外键指向 prompts / templates，**还残留一条指向 v6
已删除的 `fragments` 表**（`fragment_id`）。删提示词时模板碎片会先被删掉，
SQLite 检查那条悬空外键就报 `no such table: main.fragments`。

真踩过两次：
  1. `DELETE /prompts/{id}` 与 `batch_delete` 都漏删 template_fragments →
     `FOREIGN KEY constraint failed`；
  2. 补上删除后，又撞悬空的 fragments 外键 → `no such table: main.fragments`。

所以这里统一成一个入口，并且：
  - 删光碎片的模板（没人引用了）一并删掉，不留空模板；
  - 出图记录只解除关联（`prompt_id = NULL`），画廊里的图不动；
  - 标签关联清完后重算 usage_count。
"""

from __future__ import annotations

from app.models import EntityTag, Image, Prompt, PromptCategory, PromptTag, db


def delete_prompts(ids) -> dict:
    """删除给定的提示词。返回每张表各删了多少行。"""
    wanted = sorted({int(i) for i in ids if i is not None})
    if not wanted:
        return {"deleted": 0, "ids": []}

    existing = [row.id for row in Prompt.select(Prompt.id).where(Prompt.id.in_(wanted))]
    if not existing:
        return {"deleted": 0, "ids": []}

    placeholders = ",".join("?" * len(existing))
    stats: dict[str, int] = {"deleted": 0, "ids": existing}

    with db.atomic():
        # 1) 模板碎片（外键指向 prompts / templates / fragments，必须先清）
        stats["template_fragments"] = db.execute_sql(
            f"DELETE FROM template_fragments WHERE prompt_id IN ({placeholders})",
            tuple(existing),
        ).rowcount

        # 2) 变成空壳的模板：留着只会让模板页出现一堆空白条目
        empty_templates = [
            row[0]
            for row in db.execute_sql(
                "SELECT id FROM templates t WHERE NOT EXISTS ("
                "  SELECT 1 FROM template_fragments tf WHERE tf.template_id = t.id)"
            ).fetchall()
        ]
        if empty_templates:
            tpl_ph = ",".join("?" * len(empty_templates))
            db.execute_sql(
                f"DELETE FROM template_fragments WHERE template_id IN ({tpl_ph})",
                tuple(empty_templates),
            )
            db.execute_sql(
                f"DELETE FROM templates WHERE id IN ({tpl_ph})", tuple(empty_templates))
        stats["templates"] = len(empty_templates)

        # 3) 分类 / 标签关联
        stats["prompt_categories"] = PromptCategory.delete().where(
            PromptCategory.prompt.in_(existing)).execute()
        stats["prompt_tags"] = PromptTag.delete().where(
            PromptTag.prompt.in_(existing)).execute()
        stats["entity_tags"] = EntityTag.delete().where(
            (EntityTag.entity_type == "prompt") & (EntityTag.entity_id.in_(existing))
        ).execute()

        # 4) 出图记录只解除关联，图留在画廊
        stats["gen_history_detached"] = Image.update(prompt_id=None).where(
            Image.prompt_id.in_(existing)).execute()

        stats["deleted"] = Prompt.delete().where(Prompt.id.in_(existing)).execute()

    # 5) 标签计数按 entity_tags 重算（新标签才会从 0 变回真实值）
    db.execute_sql(
        "UPDATE tags SET usage_count = ("
        " SELECT COUNT(*) FROM entity_tags WHERE entity_tags.tag_id = tags.id)"
    )
    return stats

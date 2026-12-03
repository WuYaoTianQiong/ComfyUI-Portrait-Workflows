"""提示词质量治理：近重复检测 / 人物族裔规范化 / 导入前质检。

对应 `services/prompt_dedupe.py`。三条链路：

1. `GET  /prompts/duplicates`            列出近重复组（只读，默认 18+ 分组）
2. `POST /prompts/duplicates/delete`     按组删除重复条目（保留 keeper）
3. `GET  /prompts/ethnicity`             列出需要统一成亚洲人的条目（只读）
   `POST /prompts/ethnicity/apply`       批量写回（带 revision 乐观锁）

所有写操作都走 `Prompt.update` + `sync_prompt_tags`，不改 `is_deleted` 之类的
软删语义 —— 画廊依赖 `gen_history.prompt_id`，删提示词只解除关联（与
`DELETE /prompts/{id}` 一致）。

⚠️ 路由必须注册在 `/prompts/{prompt_id}` 之前，否则 "duplicates" 会被当成
prompt_id（FastAPI 按注册顺序匹配）。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.models import Prompt, db
from app.services import prompt_dup_scan, prompt_dedupe as dedupe
from app.services.prompt_delete import delete_prompts
from app.services.tagging import sync_prompt_tags
router = APIRouter(tags=["提示词"])


# ---------------------------------------------------------------------------
# 公共：取 18+ 口径
# ---------------------------------------------------------------------------

def _select_rows(scope: str = "18+") -> list[dict]:
    """取参与分析的提示词。

    scope:
      `18+`  —— 只取带 18+ 标签的（默认，用户关心的就是这一批）
      `all`  —— 全库
    """
    q = Prompt.select(
        Prompt.id, Prompt.name, Prompt.prompt, Prompt.tags, Prompt.note,
        Prompt.is_favorite, Prompt.is_pinned, Prompt.usage_count,
        Prompt.created_at, Prompt.updated_at,
    ).order_by(Prompt.id)
    rows = [r for r in q.dicts()]
    if scope == "all":
        return rows
    return [r for r in rows if "18+" in (r.get("tags") or "")]


# ---------------------------------------------------------------------------
# 近重复
# ---------------------------------------------------------------------------

@router.get("/prompts/duplicates")
def list_duplicate_groups(scope: str = "18+"):
    """读**上次查重结果**（不重新计算）。

    判重是 O(n²) 级的全库比较，绝不能挂在页面加载上。这里只读
    `prompt_dup_scans` 里最后一次成功的结果；库已变动或从未扫过时返回
    `stale=true`，前端提示「点查重」。
    """
    if scope not in ("18+", "all"):
        raise HTTPException(400, "scope 只能是 18+ 或 all")
    scan = prompt_dup_scan.latest_scan(scope)
    running = prompt_dup_scan.running_scan()
    if scan is None:
        return {
            "scope": scope, "analyzed": 0, "group_count": 0, "removable": 0,
            "groups": [], "stale": True, "running": running,
            "message": "还没有查重结果，点「开始查重」",
            "thresholds": {
                "weighted_min": dedupe.DUPLICATE_WEIGHTED_MIN,
                "core_min": dedupe.DUPLICATE_CORE_MIN,
            },
        }
    data = prompt_dup_scan._decode(scan)
    data["stale"] = scan["fingerprint"] != prompt_dup_scan.library_fingerprint(scope)
    data["running"] = running
    return data


class ScanRequest(BaseModel):
    scope: str = "18+"
    #: true = 库没变也强制重扫
    force: bool = False


@router.post("/prompts/duplicates/scan")
def start_duplicate_scan(data: ScanRequest):
    """手动触发查重：登记任务后立刻返回，计算在后台线程里跑。"""
    if data.scope not in ("18+", "all"):
        raise HTTPException(400, "scope 只能是 18+ 或 all")
    result = prompt_dup_scan.start_scan(data.scope, force=data.force)
    return {"success": True, **result}


@router.get("/prompts/duplicates/scan/{scan_id}")
def get_duplicate_scan(scan_id: int):
    """轮询某次查重的进度 / 结果。"""
    row = prompt_dup_scan.scan_row(scan_id)
    if row is None:
        raise HTTPException(404, "查重任务不存在")
    if row["status"] == "done":
        return {"id": scan_id, "status": "done", **prompt_dup_scan._decode(row)}
    return {
        "id": scan_id,
        "status": row["status"],
        "scope": row["scope"],
        "total": row["total"],
        "done": row["done"],
        "error": row["error"],
    }


class DeleteDuplicatesRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)
    dry_run: bool = False


@router.post("/prompts/duplicates/delete")
def delete_duplicate_prompts(data: DeleteDuplicatesRequest):
    """删除指定的重复条目（只解除出图关联，不删图、不删模板）。"""
    ids = sorted({int(i) for i in data.ids})
    if not ids:
        raise HTTPException(400, "ids 不能为空")
    existing = [p.id for p in Prompt.select(Prompt.id).where(Prompt.id.in_(ids))]
    missing = sorted(set(ids) - set(existing))
    if data.dry_run:
        return {"success": True, "dry_run": True, "deleted": existing, "missing": missing}

    stats = delete_prompts(existing)
    return {"success": True, "deleted": stats["deleted"],
            "ids": stats["ids"], "missing": missing, "details": stats}


# ---------------------------------------------------------------------------
# 人物族裔规范化
# ---------------------------------------------------------------------------

@router.get("/prompts/ethnicity")
def list_ethnicity_candidates(scope: str = "18+"):
    """列出需要统一成亚洲人的条目（只读）。

    `notes` 是即将做的修改说明；`face_before` / `face_after` 给出片段对比，
    前端可以直接做 diff 展示。
    """
    if scope not in ("18+", "all"):
        raise HTTPException(400, "scope 只能是 18+ 或 all")
    rows = _select_rows(scope)
    items = []
    for row in rows:
        new_text, notes = dedupe.normalize_prompt(row["prompt"] or "", row["id"])
        new_tags, tags_changed = dedupe.normalize_label_text(row["tags"])
        if not notes and not tags_changed:
            continue
        items.append({
            "id": row["id"],
            "name": row["name"] or "",
            "notes": notes,
            "tags_changed": tags_changed,
            "tags_before": row["tags"] or "",
            "tags_after": new_tags,
            "face_before": dedupe.ethnicity_report(row["prompt"])["face"],
            "face_after": dedupe.ethnicity_report(new_text)["face"],
            "prompt_after": new_text,
        })
    return {
        "scope": scope,
        "analyzed": len(rows),
        "changed": len(items),
        "items": items,
    }


class EthnicityApplyItem(BaseModel):
    id: int
    #: 乐观锁：前端拿到 (id, updated_at) 后再提交，正文被别处改过就跳过。
    updated_at: str | None = None


class EthnicityApplyRequest(BaseModel):
    items: list[EthnicityApplyItem] = Field(default_factory=list)
    dry_run: bool = False


@router.post("/prompts/ethnicity/apply")
def apply_ethnicity(data: EthnicityApplyRequest):
    """把选定条目的人物统一成亚洲人（只改【人物面部】与族裔标签）。"""
    if not data.items:
        raise HTTPException(400, "items 不能为空")
    wanted = {int(item.id): item.updated_at for item in data.items}
    rows = Prompt.select().where(Prompt.id.in_(list(wanted))).dicts()
    by_id = {r["id"]: r for r in rows}

    applied, skipped = [], []
    pending = []
    for pid, updated_at in wanted.items():
        row = by_id.get(pid)
        if row is None:
            skipped.append({"id": pid, "reason": "不存在"})
            continue
        if updated_at and str(row.get("updated_at") or "") != updated_at:
            skipped.append({"id": pid, "reason": "已被修改，跳过以免覆盖"})
            continue
        new_text, notes = dedupe.normalize_prompt(row["prompt"] or "", pid)
        new_tags, tags_changed = dedupe.normalize_label_text(row["tags"])
        if not notes and not tags_changed:
            skipped.append({"id": pid, "reason": "无需改动"})
            continue
        pending.append((pid, new_text, notes, new_tags if tags_changed else None))

    if data.dry_run:
        return {
            "success": True, "dry_run": True,
            "applied": [{"id": p[0], "notes": p[2]} for p in pending],
            "skipped": skipped,
        }

    now = datetime.now()
    with db.atomic():
        for pid, new_text, notes, new_tags in pending:
            Prompt.update(prompt=new_text, updated_at=now).where(
                Prompt.id == pid).execute()
            if new_tags is not None:
                sync_prompt_tags(pid, new_tags)
            applied.append({"id": pid, "notes": notes})
    return {"success": True, "applied": applied, "skipped": skipped}

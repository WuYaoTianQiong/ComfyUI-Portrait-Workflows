"""数据库维护任务：在线备份、墓碑回收、备份轮转。

为什么需要（背景）：`gen_history` 的唯一索引是
`(filename, subfolder, img_type) WHERE is_deleted=0` 的部分索引 —— 软删除行永远
不参与冲突，于是每删一次就多留一行墓碑。线上曾出现 538 行里 528 行是墓碑（98%），
既占空间，也让所有"全量扫描"类操作（同步、巡检、清理）越来越慢。

三条硬规矩：
1. **只删 is_deleted=1 且超过保留期的行**，活记录一行都不碰；
2. 回收前自动做一次在线备份（SQLite backup API，WAL 下也算数）；
3. 墓碑的 created_at 由 SQLite CURRENT_TIMESTAMP 写成 **UTC**，比较时必须用
   UTC 的 now，否则东八区会凭空多出 8 小时，保留期直接失效。
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from peewee import IntegrityError

from app.models import EntityTag, Image, ImageCategory, ImageTag, db
from app.config import settings
from app.services.migrations import pending_versions
from app.services.tagging import recalc_usage_counts
from app.services.thumbnail import clear_thumbnails_for

logger = logging.getLogger("atelier.maintenance")

BACKUP_KEEP = 10
TOMBSTONE_KEEP_DAYS = 7


def _is_production_db() -> bool:
    """当前连的是不是生产运行库（而非测试/冒烟用的临时库）。

    2026-11-06 起运行库归一在 `data_dir`（默认 `<app_root>/data`，可 ATELIER_DATA_DIR 覆盖）。
    测试/冒烟会通过 ATELIER_DB_PATH 把库显式指到临时目录，此时 db_path 与
    `data_dir/<库名>` 不一致，维护任务（备份/轮转/墓碑回收）自动跳过，避免把
    临时库的备份写进真实 backups/ 目录。
    """
    import os

    # 显式 ATELIER_DB_PATH（测试/冒烟/临时库，可能恰好与 data_dir 同目录）一律视为非生产库。
    # 注意不能用 settings.model_fields_set：pydantic-settings 在 validator 之后会把派生
    # 赋值（db_path/thumbnail_dir）也记进去，运行期已无法区分「env 显式指定」与「默认派生」。
    if os.environ.get("ATELIER_DB_PATH"):
        return False
    db = Path(settings.db_path)
    expected = Path(settings.data_dir) / "prompts.db"
    try:
        return os.path.normcase(os.path.abspath(db)) == os.path.normcase(os.path.abspath(expected))
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------

def backup_dir() -> Path:
    d = Path(settings.data_dir) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_backups() -> list[Path]:
    return sorted(backup_dir().glob("*.db*"), key=lambda p: p.stat().st_mtime, reverse=True)


def list_auto_backups() -> list[Path]:
    """只列**自动启动备份**（`*.db.startup_*`），轮转只作用于这一组。

    人工/工具显式打出的恢复点（`*.db.pre_cleanup_*`、`*.db.pre_tombstone_*` 等）
    永不自动删除；`list_backups()` 仍返回全量供 API 展示。
    """
    return sorted(backup_dir().glob("*.db.startup_*"), key=lambda p: p.stat().st_mtime, reverse=True)


def backup_database(tag: str = "bak", stamp: str | None = None) -> Path:
    """在线备份当前库，返回备份文件路径。

    必须走 sqlite3 的 backup()：WAL 模式下直接复制主库文件会漏掉 -wal 里
    尚未 checkpoint 的数据。
    """
    src = Path(settings.db_path)
    if not src.exists():
        raise FileNotFoundError(f"数据库不存在: {src}")
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = backup_dir() / f"{src.stem}.db.{tag}_{stamp}"
    with sqlite3.connect(f"{src.as_uri()}?mode=ro", uri=True, timeout=15) as s:
        with sqlite3.connect(str(dst)) as d:
            s.backup(d)
    return dst


def backup_before_migrations(migrations) -> Path | None:
    """在 init_db 之前为待应用的迁移打恢复点。

    与普通启动备份不同，这里**失败必须中止启动**：破坏性迁移（DROP/重建索引）
    一旦在没有恢复点的情况下执行，失败后只能靠人工翻旧备份。只在生产库、
    库已存在且确有 pending 时执行；返回 None 表示没有需要额外备份的迁移。
    """
    if not _is_production_db():
        return None
    src = Path(settings.db_path)
    if not src.exists():
        return None
    pending = pending_versions(src, migrations)
    if not pending:
        return None
    tag = f"pre_v{max(pending)}"
    try:
        path = backup_database(tag)
    except Exception as exc:
        logger.exception("迁移前备份失败，拒绝继续启动（待应用 v%s）", pending)
        raise RuntimeError(f"迁移前备份失败: {exc}") from exc
    logger.info("迁移前备份完成: %s（待应用 v%s）", path.name, pending)
    return path


def rotate_backups(keep: int = BACKUP_KEEP) -> dict:
    """把散落的 .db.bak* 归档进 backups/legacy/，再按数量轮转 backups/。

    扫描两个位置：新运行数据根 `data_dir`（2026-11-06 起）与旧位置
    `<库根>/文档/`（迁移期间的旧备份仍然散落在这里）。两处按绝对路径去重；
    迁移完成后旧目录自然为空，多扫一遍无副作用。

    历史遗留的备份进 legacy/ 且不参与轮转 —— 那是过去手工打的快照，可能对应某次
    事故的恢复点，不值得为了省几十 MB 删掉；轮转只作用于自动启动备份
    （`*.db.startup_*`，见 `list_auto_backups()`），人工恢复点 `*.db.pre_*` 永不删除。
    """
    import os

    target_dir = backup_dir() / "legacy"
    target_dir.mkdir(parents=True, exist_ok=True)

    scan_dirs = (Path(settings.data_dir), Path(settings.library_root) / "文档")
    moved = 0
    seen: set[str] = set()
    for scan_dir in scan_dirs:
        if not scan_dir.is_dir():
            continue
        for p in scan_dir.glob("*.db.bak*"):
            if not p.is_file():
                continue
            key = os.path.normcase(os.path.abspath(p))
            if key in seen:
                continue
            seen.add(key)
            dst = target_dir / p.name
            if dst.exists():
                continue
            try:
                shutil.move(str(p), str(dst))
                moved += 1
            except OSError as exc:
                logger.warning("归档备份失败 %s: %s", p.name, exc)

    backups = list_auto_backups()
    removed = 0
    for p in backups[keep:]:
        try:
            p.unlink()
            removed += 1
        except OSError as exc:
            logger.warning("删除旧备份失败 %s: %s", p.name, exc)
    return {"moved": moved, "removed": removed, "kept": min(len(backups), keep)}


# ---------------------------------------------------------------------------
# 墓碑回收
# ---------------------------------------------------------------------------

def purge_tombstones(keep_days: int = TOMBSTONE_KEEP_DAYS, dry_run: bool = True) -> dict:
    """回收超过保留期的软删除记录及其标签/分类关联。不动磁盘文件。"""
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    deadline = now_utc - timedelta(days=keep_days)

    tombstones = Image.select().where(Image.is_deleted == True).count()
    rows = list(
        Image.select(Image.id, Image.filename, Image.subfolder, Image.img_type).where(
            (Image.is_deleted == True)
            & ((Image.created_at.is_null(True)) | (Image.created_at < deadline))
        )
    )
    ids = [r.id for r in rows]
    result = {
        "tombstones": tombstones, "eligible": len(ids), "deleted": 0,
        "relations": 0, "thumbnails": 0,
    }
    if dry_run or not ids:
        return result

    with db.atomic():
        result["relations"] = (
            ImageTag.delete().where(ImageTag.image.in_(ids)).execute()
            + ImageCategory.delete().where(ImageCategory.image.in_(ids)).execute()
            + EntityTag.delete().where(
                (EntityTag.entity_type == "image") & (EntityTag.entity_id.in_(ids))
            ).execute()
        )
        result["deleted"] = Image.delete().where(Image.id.in_(ids)).execute()

    for row in rows:
        result["thumbnails"] += clear_thumbnails_for(
            row.filename or "", row.subfolder or "", row.img_type or "output"
        )
    try:
        recalc_usage_counts()
    except Exception:
        logger.exception("墓碑回收后重算标签计数失败")
    return result


# ---------------------------------------------------------------------------
# 子目录分隔符重复合并
# ---------------------------------------------------------------------------

def _path_identity(filename, subfolder, img_type) -> tuple[str, str, str]:
    from app.services.image_store import normalize_subfolder

    return (filename or "", normalize_subfolder(subfolder), img_type or "output")


def _richness(row) -> tuple:
    """挑「信息更全」的一行作为保留行：带任务关联 > 带提示词 > 带 comfyui id。

    同分时取 id 大的（最新那次写入通常带着完整参数）——用 id 兜底保证结果确定，
    不会因为每次集合顺序不同而漂移。
    """
    return (
        row.job_id is not None,
        row.prompt_id is not None,
        bool(row.comfyui_prompt_id),
        row.id or 0,
    )


def _merge_params(keeper_raw: str | None, donor_raw: str | None) -> str | None:
    """合并两行的 prompt_params：同名键保留 keeper 的非空值，其余从 donor 补齐。"""
    if not donor_raw:
        return keeper_raw
    try:
        keeper = json.loads(keeper_raw) if keeper_raw else {}
    except ValueError:
        return keeper_raw or donor_raw
    try:
        donor = json.loads(donor_raw)
    except ValueError:
        return keeper_raw
    if not isinstance(keeper, dict) or not isinstance(donor, dict):
        return keeper_raw or donor_raw
    merged = {}
    for key in set(keeper) | set(donor):
        kv = keeper.get(key)
        merged[key] = kv if kv not in (None, "") else donor.get(key)
    text = json.dumps(merged, ensure_ascii=False)
    return text if text != keeper_raw else keeper_raw


def _relation_rows(model, owner_id: int):
    """取某张图的关联行：image_tags/image_categories 用 image 外键，entity_tags 用多态 id。"""
    if model is EntityTag:
        return model.select().where(model.entity_id == owner_id)
    return model.select().where(model.image == owner_id)


def _merge_child_relations(keeper_id: int, donor_id: int) -> int:
    """把 donor 的标签/分类关联并到 keeper 上，重复的直接删掉。返回迁移条数。"""
    moved = 0
    for model, fk_name in (
        (ImageTag, "tag_id"),
        (ImageCategory, "category_id"),
        (EntityTag, "tag_id"),
    ):
        keep_ids = {getattr(r, fk_name) for r in _relation_rows(model, keeper_id)}
        for row in list(_relation_rows(model, donor_id)):
            val = getattr(row, fk_name)
            if val in keep_ids:
                row.delete_instance()
                continue
            if model is EntityTag:
                EntityTag.update(entity_id=keeper_id).where(EntityTag.id == row.id).execute()
            else:
                model.update({model.image: keeper_id}).where(model.id == row.id).execute()
            keep_ids.add(val)
            moved += 1
    return moved


def merge_subfolder_duplicates(dry_run: bool = True, attempts: int = 3) -> dict:
    """把 `a\\b` 与 `a/b` 这种「同一文件两种分隔符」的存活行合并成一行。

    背景：ComfyUI `/history` 在 Windows 上返回反斜杠子目录，磁盘扫描用正斜杠；
    唯一索引建在原始字符串上，于是同一张图被存成两行（一行 local 带任务/提示词，
    一行 disk_scan 只有文件信息），画廊里一张图出现两遍。

    处理策略（**不删磁盘文件**）：
    - 同键有多行 → 合并标签/分类/收藏/提示词参数到信息最全的那行，其余**软删除**；
    - 同键只有一行但带 `\\` → 就地改写成 `/`（这行本身就是唯一记录，不能删）。

    真正执行时整批放在一个事务里：中途撞唯一索引（后台扫描恰好此时插了同键行）
    就整体回滚重试，绝不留下"合并了一半"的状态——这个函数本身也是幂等的。
    """
    if dry_run:
        return _merge_subfolder_duplicates_pass(True)

    for attempt in range(1, attempts + 1):
        try:
            with db.atomic():
                # 每轮都重新读存活行：上一轮若回滚，库已回到原状
                return _merge_subfolder_duplicates_pass(False)
        except IntegrityError as exc:
            logger.warning(
                "合并子目录重复：第 %s/%s 次撞唯一索引（并发写入），整批回滚重试: %s",
                attempt, attempts, exc,
            )
            time.sleep(0.4 * attempt)
    raise RuntimeError(f"合并子目录重复连续 {attempts} 次失败，已回滚未改动数据")


def _merge_subfolder_duplicates_pass(dry_run: bool) -> dict:
    from app.services.image_store import normalize_subfolder
    from app.services.paths import build_view_url

    rows = list(Image.select().where(Image.is_deleted == False))  # noqa: E712
    groups: dict[tuple[str, str, str], list] = {}
    for r in rows:
        groups.setdefault(_path_identity(r.filename, r.subfolder, r.img_type), []).append(r)

    result = {
        "live": len(rows), "duplicate_groups": 0, "merged": 0,
        "normalized": 0, "relations": 0, "favorites": 0, "samples": [],
    }
    for key, group in groups.items():
        bad = [r for r in group if "\\" in (r.subfolder or "")]
        if not bad:
            continue
        if len(group) == 1:
            row = bad[0]
            norm = normalize_subfolder(row.subfolder)
            result["normalized"] += 1
            if len(result["samples"]) < 10:
                result["samples"].append((row.id, None, key[0], f"{row.subfolder} -> {norm}"))
            if not dry_run:
                Image.update(subfolder=norm).where(Image.id == row.id).execute()
            continue

        keeper = max(group, key=_richness)
        result["duplicate_groups"] += 1
        for donor in group:
            if donor.id == keeper.id:
                continue
            updates: dict = {}
            for field in ("job_id", "prompt_id", "comfyui_prompt_id", "captured_at", "preview"):
                if getattr(keeper, field) in (None, "") and getattr(donor, field) not in (None, ""):
                    updates[field] = getattr(donor, field)
            if donor.is_favorite and not keeper.is_favorite:
                updates["is_favorite"] = True
            merged_pp = _merge_params(keeper.prompt_params, donor.prompt_params)
            if merged_pp != keeper.prompt_params:
                updates["prompt_params"] = merged_pp
            if updates and not dry_run:
                Image.update(**updates).where(Image.id == keeper.id).execute()
            for name, value in updates.items():
                setattr(keeper, name, value)

            result["merged"] += 1
            if len(result["samples"]) < 10:
                result["samples"].append(
                    (donor.id, keeper.id, key[0], f"{donor.subfolder} -> 保留 #{keeper.id}")
                )
            if not dry_run:
                result["relations"] += _merge_child_relations(keeper.id, donor.id)
                Image.update(is_deleted=True).where(Image.id == donor.id).execute()
        if keeper.is_favorite:
            result["favorites"] += 1

        # 保留行的 subfolder 归一必须放在最后：重复行此刻都已软删除，否则
        # 部分唯一索引会因"两条 is_deleted=0 且同键"直接撞 UNIQUE。
        norm = normalize_subfolder(keeper.subfolder)
        if (keeper.subfolder or "") != norm:
            if not dry_run:
                Image.update(
                    subfolder=norm,
                    view_url=build_view_url(
                        keeper.filename or "", norm, keeper.img_type or "output"
                    ),
                ).where(Image.id == keeper.id).execute()
            keeper.subfolder = norm
    return result


# ---------------------------------------------------------------------------
# 启动入口
# ---------------------------------------------------------------------------

def run_startup_maintenance(
    keep_days: int = TOMBSTONE_KEEP_DAYS,
    backup_keep: int = BACKUP_KEEP,
    backup_tag: str = "startup",
    backup: bool = True,
) -> None:
    """启动时跑一次：在线备份 → 归档/轮转 → 回收墓碑。

    任何一步失败都只记日志，绝不阻断启动（维护任务是辅助，不是必需品）。
    只在生产库上执行：冒烟测试用临时库启动服务时若也跑维护，会把临时库的备份
    写进真实 backups/ 目录，还可能把真实备份挤出轮转窗口。

    `backup=False` 用于“迁移前已经打过恢复点”的场景，避免同一次启动打两份备份；
    轮转与墓碑回收仍然执行。
    """
    if not _is_production_db():
        logger.info("当前不是生产库（%s），跳过启动维护", settings.db_path)
        return
    if backup:
        try:
            path = backup_database(backup_tag)
            logger.info("启动备份完成: %s", path.name)
        except Exception:
            logger.exception("启动备份失败，本次跳过墓碑回收")
    else:
        logger.info("迁移前已备份，跳过启动备份")

    try:
        rot = rotate_backups(backup_keep)
        if rot["moved"] or rot["removed"]:
            logger.info("备份轮转：归档 %s 个，清理 %s 个，保留 %s 个",
                        rot["moved"], rot["removed"], rot["kept"])
    except Exception:
        logger.exception("备份轮转失败")

    try:
        res = purge_tombstones(keep_days=keep_days, dry_run=False)
        if res["deleted"]:
            logger.info(
                "墓碑回收：共 %s 条墓碑，回收 %s 条（保留最近 %s 天），清理关联 %s 条",
                res["tombstones"], res["deleted"], keep_days, res["relations"],
            )
        else:
            logger.info("墓碑回收：共 %s 条墓碑，均未超过 %s 天保留期", res["tombstones"], keep_days)
    except Exception:
        logger.exception("墓碑回收失败")

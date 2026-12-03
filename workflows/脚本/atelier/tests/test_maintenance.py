"""墓碑回收：关联表、缩略图、标签计数都要一起清干净。"""
import sqlite3
from datetime import datetime


def test_purge_tombstones_cleans_entity_tags_thumbnails_and_counts(api, seed_history):
    from app.models import EntityTag, Image, Tag
    from app.services import maintenance
    from app.services.thumbnail import THUMBNAIL_DIR, _thumb_prefix

    old = seed_history(filename="old.png")
    live = seed_history(filename="live.png")
    Image.update(is_deleted=True, created_at=datetime(2020, 1, 1)).where(
        Image.id == old.id
    ).execute()

    tag = Tag.create(name="墓碑标签")
    EntityTag.create(entity_type="image", entity_id=old.id, tag=tag.id)
    EntityTag.create(entity_type="image", entity_id=live.id, tag=tag.id)
    Tag.update(usage_count=99).where(Tag.id == tag.id).execute()

    THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
    thumb = THUMBNAIL_DIR / f"{_thumb_prefix('old.png', '', 'output')}_300_999_1_v2.webp"
    thumb.write_bytes(b"x")
    try:
        result = maintenance.purge_tombstones(keep_days=7, dry_run=False)
        assert result["deleted"] == 1
        assert Image.get_or_none(Image.id == old.id) is None
        assert EntityTag.select().where(EntityTag.entity_id == old.id).count() == 0
        assert not thumb.exists()
        assert Tag.get_by_id(tag.id).usage_count == 1
    finally:
        thumb.unlink(missing_ok=True)

def test_backup_before_migrations_creates_pre_version_backup(tmp_path, monkeypatch):
    """有 pending 迁移时先打 pre_vN 恢复点；已是最新版则不重复备份。"""
    from app.config import settings
    from app.services import maintenance

    db_path = tmp_path / "prompts.db"
    with sqlite3.connect(db_path):
        pass
    monkeypatch.setattr(settings, "db_path", db_path)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(maintenance, "_is_production_db", lambda: True)

    migrations = [(1, "base", lambda _db: None), (8, "pending", lambda _db: None)]
    path = maintenance.backup_before_migrations(migrations)

    assert path is not None
    assert path.name.startswith("prompts.db.pre_v8_")
    assert path.exists()

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE schema_version ("
            " version INTEGER PRIMARY KEY, applied_at DATETIME, note TEXT)"
        )
        conn.execute("INSERT INTO schema_version(version) VALUES (8)")

    assert maintenance.backup_before_migrations(migrations) is None


def test_rotate_backups_never_deletes_manual_restore_points(tmp_path, monkeypatch):
    """轮转只作用于 *.db.startup_*；人工恢复点 *.db.pre_* 永不自动删除。"""
    from app.config import settings
    from app.services import maintenance

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    d = tmp_path / "backups"
    d.mkdir()

    manual = [d / f"prompts.db.pre_cleanup_20260101_00000{i}" for i in range(2)]
    auto = [d / f"prompts.db.startup_20260101_0000{i:02d}" for i in range(3)]
    for p in manual + auto:
        p.write_bytes(b"x")

    result = maintenance.rotate_backups(keep=2)

    assert all(p.exists() for p in manual), "人工恢复点不得被轮转删除"
    assert sum(1 for p in auto if p.exists()) == 2, "自动备份应按 keep 保留 2 个"
    assert result["removed"] == 1
    assert len(maintenance.list_auto_backups()) == 2


def test_merge_subfolder_duplicates_keeps_rich_row_and_moves_relations(api, seed_history):
    """`a\\b` 与 `a/b` 是同一条记录身份：合并到信息更全的一行，其余软删除。"""
    from app.models import Category, EntityTag, Image, ImageTag, Tag
    from app.services import maintenance

    rich = seed_history(
        filename="dup.png", subfolder="自拍71_20261202\\p1751", job_id=9, prompt_id=3,
        comfyui_prompt_id="pid-rich", is_favorite=False,
    )
    scan = seed_history(
        filename="dup.png", subfolder="自拍71_20261202/p1751", source="disk_scan",
        is_favorite=True,
    )
    tag_a, tag_b = Tag.create(name="标签A"), Tag.create(name="标签B")
    cat = Category.create(name="分类A", color="#111111")
    EntityTag.create(entity_type="image", entity_id=scan.id, tag=tag_a.id)
    EntityTag.create(entity_type="image", entity_id=rich.id, tag=tag_b.id)
    ImageTag.create(image=scan.id, tag=tag_a.id)
    from app.models import ImageCategory

    ImageCategory.create(image=scan.id, category=cat.id)

    preview = maintenance.merge_subfolder_duplicates(dry_run=True)
    assert preview["duplicate_groups"] == 1
    assert Image.select().where(Image.is_deleted == False).count() == 2, "预演不得改库"

    result = maintenance.merge_subfolder_duplicates(dry_run=False)
    assert result["merged"] == 1

    live = list(Image.select().where(Image.is_deleted == False))
    assert len(live) == 1
    kept = live[0]
    assert kept.id == rich.id, "带任务/提示词的行才是保留行"
    assert kept.subfolder == "自拍71_20261202/p1751", "保留行也要归一成 `/`"
    assert kept.is_favorite is True, "收藏要跟着合并，不能随被删行消失"

    keeper_tags = {r.tag_id for r in EntityTag.select().where(EntityTag.entity_id == kept.id)}
    assert keeper_tags == {tag_a.id, tag_b.id}
    assert ImageTag.select().where(ImageTag.image == kept.id).count() == 1
    assert ImageCategory.select().where(ImageCategory.image == kept.id).count() == 1


def test_merge_subfolder_duplicates_normalizes_single_row_in_place(api, seed_history):
    """只有一行但带反斜杠时不能删——就地改写成 `/`。"""
    from app.models import Image
    from app.services import maintenance

    only = seed_history(filename="solo.png", subfolder="旧组\\p1", job_id=5)

    result = maintenance.merge_subfolder_duplicates(dry_run=False)

    assert result["merged"] == 0
    assert result["normalized"] == 1
    row = Image.get(Image.id == only.id)
    assert row.is_deleted is False
    assert row.subfolder == "旧组/p1"

"""迁移框架测试：版本记录、幂等、失败回滚。

这些用例保护的是重构期的地基：任何一次 schema 改动都靠它保证
"版本号推进了 = 结构真的改了"，而不是被 `_migrate_column` 的吞异常悄悄糊过去。
"""

import json
import sqlite3

import pytest

from app.models import MIGRATIONS, db
from app.services.migrations import applied_versions, apply_migrations, pending_versions


def test_schema_version_recorded():
    """conftest 里已经 init_db 过，MIGRATIONS 里的版本必须都已登记。"""
    assert applied_versions(db) == [version for version, _, _ in MIGRATIONS]


def test_apply_migrations_is_idempotent():
    """再跑一次不应重复应用任何迁移。"""
    assert apply_migrations(db, MIGRATIONS) == []


def test_v1_creates_partial_unique_index():
    """部分唯一索引是 ON CONFLICT 写入的前提，缺了所有出图入库都会静默失败。"""
    row = db.execute_sql(
        "SELECT sql FROM sqlite_master WHERE type='index' "
        "AND name='gen_history_filename_subfolder_img_type'"
    ).fetchone()
    assert row is not None, "部分唯一索引缺失"
    assert "WHERE is_deleted = 0" in row[0].replace("\n", " ")


def test_failed_migration_rolls_back_and_is_not_recorded():
    """迁移中途抛错：整体回滚、不写版本号，下次启动才会重试。"""

    def boom(_db):
        _db.execute_sql("CREATE TABLE _mig_probe (id INTEGER)")
        raise RuntimeError("故意失败")

    with pytest.raises(RuntimeError):
        apply_migrations(db, [(99, "失败用例", boom)])

    assert 99 not in applied_versions(db)
    probe = db.execute_sql(
        "SELECT name FROM sqlite_master WHERE name='_mig_probe'"
    ).fetchone()
    assert probe is None, "迁移失败后 DDL 没有回滚"


def test_pending_versions_is_read_only(tmp_path):
    """启动备份发生在 init_db 之前：只能读版本号，不能建表或写库。"""
    path = tmp_path / "before_migrate.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE schema_version ("
            " version INTEGER PRIMARY KEY, applied_at DATETIME, note TEXT)"
        )
        conn.execute("INSERT INTO schema_version(version) VALUES (3)")

    expected = [version for version, _, _ in MIGRATIONS if version > 3]
    assert pending_versions(path, MIGRATIONS) == expected

    # 库还不存在：全部迁移都算待应用
    assert pending_versions(tmp_path / "missing.db", MIGRATIONS) == [
        version for version, _, _ in MIGRATIONS
    ]


def test_v8_backfills_idempotency_and_dedupes():
    """历史键回填到列；重复键保留最新一条，其余清空列值但保留任务。"""
    from app.models import GenJob, _migrate_v8_job_idempotency

    extra = json.dumps({"idempotency_key": "dup-key", "idempotency_scope": "runs_batch"})
    old = GenJob.create(
        job_type="batch", status="done", title="旧", total=0,
        items="[]", extra=extra,
    )
    new = GenJob.create(
        job_type="batch", status="done", title="新", total=0,
        items="[]", extra=extra,
    )

    _migrate_v8_job_idempotency(db)

    old_row = GenJob.get_by_id(old.id)
    new_row = GenJob.get_by_id(new.id)
    assert old_row.idempotency_key is None
    assert new_row.idempotency_key == "dup-key"
    assert new_row.idempotency_scope == "runs_batch"

    index = db.execute_sql(
        "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_gen_jobs_idempotency'"
    ).fetchone()
    assert index is not None


def test_v5_normalizes_legacy_quality_keys():
    """历史库里的 2K..12K/high 必须落成倍率键，且重复执行不改坏。"""
    from app.models import GenJob, _migrate_v5_quality_keys

    job = GenJob.create(
        job_type="single", status="done", title="画质键", total=1,
        done_count=1, error_count=0, items="[]", quality="8K",
    )
    _migrate_v5_quality_keys(db)
    assert GenJob.get_by_id(job.id).quality == "1.5x"

    _migrate_v5_quality_keys(db)
    assert GenJob.get_by_id(job.id).quality == "1.5x"

def test_v11_removes_dangling_fragments_fk():
    """指向已删 fragments 表的外键会让任何删除报 `no such table: main.fragments`。

    新库是 create_tables 建的，本来就没有这条外键，所以要手工造一个"历史库"
    形态：带 fragment_id 外键的 template_fragments，再加一条悬空 prompt_id。
    """
    from app.models import (
        Prompt, Template, _migrate_v11_tf_dangling_fk, db,
    )

    db.execute_sql("ALTER TABLE template_fragments RENAME TO _tf_real")
    db.execute_sql(
        "CREATE TABLE template_fragments ("
        " id INTEGER NOT NULL PRIMARY KEY,"
        " template_id INTEGER NOT NULL,"
        " prompt_id INTEGER,"
        " fragment_type TEXT NOT NULL,"
        " cached_content TEXT NOT NULL,"
        " sort_order INTEGER NOT NULL,"
        " fragment_id INTEGER,"
        " FOREIGN KEY (template_id) REFERENCES templates (id),"
        " FOREIGN KEY (prompt_id) REFERENCES prompts (id),"
        " FOREIGN KEY (fragment_id) REFERENCES fragments (id))"
    )
    tpl = Template.create(name="老模板")
    prompt = Prompt.create(name="存在的提示词", prompt="【人物面部】x")
    # 建这种"历史库形态"必须先关外键，否则插入那一刻就撞上悬空外键
    db.execute_sql("PRAGMA foreign_keys = OFF")
    try:
        db.execute_sql(
            "INSERT INTO template_fragments "
            "(template_id, prompt_id, fragment_type, cached_content, sort_order, fragment_id) "
            "VALUES (?,?,?,?,?,?)", (tpl.id, prompt.id, "人物面部", "快照A", 0, None))
        db.execute_sql(
            "INSERT INTO template_fragments "
            "(template_id, prompt_id, fragment_type, cached_content, sort_order, fragment_id) "
            "VALUES (?,?,?,?,?,?)", (tpl.id, 999999, "姿态动作", "快照B", 1, None))
    finally:
        db.execute_sql("PRAGMA foreign_keys = ON")

    fks = [row[2] for row in db.execute_sql("PRAGMA foreign_key_list(template_fragments)")]
    assert "fragments" in fks, "前置条件：历史库里应有悬空外键"

    try:
        _migrate_v11_tf_dangling_fk(db)

        fks = [row[2] for row in db.execute_sql("PRAGMA foreign_key_list(template_fragments)")]
        assert "fragments" not in fks
        assert set(fks) == {"prompts", "templates"}

        rows = db.execute_sql(
            "SELECT cached_content, prompt_id FROM template_fragments ORDER BY sort_order"
        ).fetchall()
        assert [r[0] for r in rows] == ["快照A", "快照B"], "数据行必须原样保留"
        assert rows[0][1] == prompt.id
        assert rows[1][1] is None, "悬空 prompt_id 应被置空，否则搬数据时撞外键"

        # 幂等
        _migrate_v11_tf_dangling_fk(db)

        # 关键行为：现在删提示词不再报错
        db.execute_sql("DELETE FROM template_fragments WHERE prompt_id = ?", (prompt.id,))
        db.execute_sql("DELETE FROM prompts WHERE id = ?", (prompt.id,))
    finally:
        db.execute_sql("DROP TABLE template_fragments")
        db.execute_sql("ALTER TABLE _tf_real RENAME TO template_fragments")

"""Peewee ORM 模型 —— 映射 v3 已有的 SQLite 表结构"""
import json

from peewee import (
    SqliteDatabase, Model, AutoField, TextField, IntegerField,
    FloatField, DateTimeField, BooleanField, SQL, ForeignKeyField,
    DeferredForeignKey
)
from app.config import settings

db = SqliteDatabase(
    str(settings.db_path),
    pragmas={
        # WAL：允许读与写并行，避免"轮询写整行 items"把读请求卡成 database is locked
        "journal_mode": "wal",
        "synchronous": "normal",
        "busy_timeout": 5000,
        "foreign_keys": 1,
    },
)
print(f"[models] Using database: {settings.db_path} (exists: {settings.db_path.exists()})")


class BaseModel(Model):
    class Meta:
        database = db


# ======== Phase 2: 分类和标签系统 ========
class Category(BaseModel):
    """分类表（支持多级分类）"""
    id = AutoField()
    name = TextField()  # 分类名称（可改名）
    #: 系统分类的稳定身份（如 auto:composite）；用户分类为 NULL。
    #: 自动分类按它匹配，改名不会失联，也不会再生出默认分类。
    #: 唯一性由 v7 的部分唯一索引保证（仅约束非空值，且不能在建表前创建）。
    system_key = TextField(null=True)
    parent_id = IntegerField(null=True)  # 父分类 ID（NULL 表示顶级分类）
    sort_order = IntegerField(default=0)  # 排序顺序
    color = TextField(default="#6366f1")  # 分类颜色标识
    created_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])

    class Meta:
        table_name = "categories"


class Tag(BaseModel):
    """标签表（独立管理）"""
    id = AutoField()
    name = TextField(unique=True)  # 标签名称（唯一）
    color = TextField(default="#5b8fb9")  # 标签颜色（统一钢蓝）
    usage_count = IntegerField(default=0)  # 使用次数
    created_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])

    class Meta:
        table_name = "tags"



# =============================================


class Prompt(BaseModel):
    id = AutoField()
    name = TextField(default="")
    prompt = TextField(default="")
    negative_prompt = TextField(default="")
    steps = IntegerField(null=True)
    cfg_scale = FloatField(null=True)
    sampler = TextField(default="")
    seed = IntegerField(null=True)
    model = TextField(default="")
    width = IntegerField(null=True)
    height = IntegerField(null=True)
    tags = TextField(default="")
    note = TextField(default="")
    # ======== Phase 1 新增字段 ========
    is_favorite = BooleanField(default=False)      # 收藏
    is_pinned = BooleanField(default=False)        # 置顶
    usage_count = IntegerField(default=0)          # 使用次数
    last_used_at = DateTimeField(null=True)         # 最后使用时间
    rating = IntegerField(null=True)               # 评级 1-5
    # ========================================
    created_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])
    updated_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])

    class Meta:
        table_name = "prompts"


class GenJob(BaseModel):
    id = AutoField()
    job_type = TextField()
    status = TextField()
    title = TextField(null=True)
    total = IntegerField(default=0)
    done_count = IntegerField(default=0)
    error_count = IntegerField(default=0)
    items = TextField(null=True)  # JSON string
    workflow_path = TextField(null=True)
    orientation = TextField(null=True)
    quality = TextField(null=True)
    extra = TextField(null=True)
    # 幂等键独立成列 + 唯一索引：旧实现存在 extra JSON 里，查后再建无法防并发双击。
    idempotency_key = TextField(null=True)
    idempotency_scope = TextField(null=True)
    created_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])
    updated_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])

    class Meta:
        table_name = "gen_jobs"


class Image(BaseModel):
    id = AutoField()
    job_id = IntegerField(null=True)
    prompt_id = IntegerField(null=True)
    comfyui_prompt_id = TextField(null=True)
    filename = TextField(null=True)
    subfolder = TextField(null=True)
    img_type = TextField(null=True)
    view_url = TextField(null=True)
    preview = TextField(null=True)
    prompt_params = TextField(null=True)  # JSON: 出图参数（steps, cfg, sampler, seed, model, width, height 等）
    # 列名仍是 favorite（§7.1：表名/列名物理迁移的风险远大于命名收益），
    # 代码侧统一 is_favorite，与提示词侧对齐（§7.2）。
    is_favorite = BooleanField(column_name="favorite", default=False)
    created_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])
    # 真实出图时间（文件 mtime）。created_at 是"入库时间"，同步/扫描进来的图
    # 会全部落在导入那一天，导致画廊"最新"排序不可信。
    captured_at = DateTimeField(null=True)
    source = TextField(default="local")
    is_deleted = BooleanField(default=False)  # 软删除标记
    # 文件缺失的派生状态：巡检发现磁盘上找不到文件时写入，文件回来后清空。
    # 与 is_deleted 严格区分——缺失只是"取不到图"，记录、标签、收藏全部保留且可自愈。
    missing_since = DateTimeField(null=True)

    class Meta:
        table_name = "gen_history"
        # 唯一索引不由 peewee Meta.indexes 管理，而是由
        # _migrate_genhistory_unique_constraint 在 init_db 中创建
        # 部分唯一索引 (filename, subfolder, img_type) WHERE is_deleted=0，
        # 避免 peewee 创建非部分索引时被 is_deleted=1 的重复行触发 IntegrityError。
        indexes = ()



class FileTombstone(BaseModel):
    """已删除文件的墓碑。

    软删除保留磁盘文件，磁盘扫描会把「DB 里没有」当成新图重新入库；墓碑记录
    在 gen_history 行被回收后仍然存在，保证删除是持久的。显式恢复时清掉墓碑。
    """
    asset_key = TextField(primary_key=True)
    deleted_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])
    reason = TextField(default="")

    class Meta:
        table_name = "file_tombstones"


class PromptCategory(BaseModel):
    """提示词-分类 多对多关系表"""
    prompt = ForeignKeyField(Prompt, backref="prompt_categories")
    category = ForeignKeyField(Category, backref="prompts")

    class Meta:
        table_name = "prompt_categories"
        indexes = (
            (("prompt", "category"), True),  # 联合唯一索引
        )


class PromptTag(BaseModel):
    """提示词-标签 多对多关系表"""
    prompt = ForeignKeyField(Prompt, backref="prompt_tags")
    tag = ForeignKeyField(Tag, backref="prompts")

    class Meta:
        table_name = "prompt_tags"
        indexes = (
            (("prompt", "tag"), True),  # 联合唯一索引
        )

# ======== Phase 5: 图片分类 / 标签（复用提示词同一套分类法）========
class ImageCategory(BaseModel):
    """图片-分类 多对多关系表（快照拷贝，独立于提示词）"""
    image = ForeignKeyField(Image, backref="image_categories")
    category = ForeignKeyField(Category, backref="images")

    class Meta:
        table_name = "image_categories"
        indexes = (
            (("image", "category"), True),  # 联合唯一索引
        )


class ImageTag(BaseModel):
    """图片-标签 多对多关系表（快照拷贝，独立于提示词）"""
    image = ForeignKeyField(Image, backref="image_tags")
    tag = ForeignKeyField(Tag, backref="images")

    class Meta:
        table_name = "image_tags"
        indexes = (
            (("image", "tag"), True),  # 联合唯一索引
        )


class EntityTag(BaseModel):
    """多态标签关联：`entity_type ∈ {prompt, image}`，`entity_id` 指向对应表主键。

    取代 prompt_tags / image_tags 两张结构完全相同的平行表 —— 它们让每个
    "按标签取实体"的查询都要写两遍 UNION，也让计数、去重、迁移各维护一套。
    旧表暂时保留（只读兼容），数据以 entity_tags 为准。
    """
    id = AutoField()
    entity_type = TextField()
    entity_id = IntegerField()
    tag = ForeignKeyField(Tag, backref="entity_tags")

    class Meta:
        table_name = "entity_tags"
        indexes = (
            (("entity_type", "entity_id", "tag"), True),
        )


class AssetOverride(BaseModel):
    """资产元数据覆盖层：18+ 分级 / 姿势可用性 / 双人人数风险。

    上游素材（JSON 与图片）只读，人工判定全部落在这张表：
    - `asset_type`：参考库名（pose/costume/portrait/hair/costume-anime）
      以及 `prompt` / `image` / `workflow`；
    - `asset_key`：参考库条目 id、提示词/图片主键、工作流库内路径；
    - `rating`：`nsfw` / `safe` / NULL（NULL = 继承素材自身默认）。
    """
    id = AutoField()
    asset_type = TextField()
    asset_key = TextField()
    rating = TextField(null=True)
    usable = BooleanField(null=True)
    usable_note = TextField(default="")
    risk = TextField(default="")
    updated_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])

    class Meta:
        table_name = "asset_overrides"
        indexes = (
            (("asset_type", "asset_key"), True),
        )


def inherit_prompt_taxonomy(history_id: int, force: bool = False) -> int:
    """将来源提示词【当前】的分类/标签【快照拷贝】到图片。
    仅新增、绝不删除（尊重用户后续手动调整）。
    force=False 时若图片已有任意分类/标签则跳过（避免每次轮询重复写）。"""
    gh = Image.get_or_none(Image.id == history_id)
    if gh is None or not gh.prompt_id:
        return 0
    if not force:
        existing = (
            ImageCategory.select().where(ImageCategory.image == history_id).count()
            + EntityTag.select()
            .where((EntityTag.entity_type == "image") & (EntityTag.entity_id == history_id))
            .count()
        )
        if existing > 0:
            return 0
    added = 0
    for pc in PromptCategory.select().where(PromptCategory.prompt == gh.prompt_id):
        _, created = ImageCategory.get_or_create(image=history_id, category=pc.category)
        if created:
            added += 1
    for et in EntityTag.select().where(
        (EntityTag.entity_type == "prompt") & (EntityTag.entity_id == gh.prompt_id)
    ):
        _, created = EntityTag.get_or_create(
            entity_type="image", entity_id=history_id, tag=et.tag
        )
        if created:
            added += 1
    return added


def backfill_image_taxonomy() -> int:
    """为所有带 prompt_id 且尚未分类的图片补齐来源提示词的分类/标签。"""
    done = 0
    for gh in Image.select().where(Image.prompt_id.is_null(False), Image.is_deleted == False):
        if inherit_prompt_taxonomy(gh.id):
            done += 1
    return done


# ======== Phase 3: 模板系统 ========
class Template(BaseModel):
    """组合模板表"""
    id = AutoField()
    name = TextField()
    category = ForeignKeyField(Category, backref="templates", null=True)
    created_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])
    updated_at = DateTimeField(constraints=[SQL("DEFAULT CURRENT_TIMESTAMP")])

    class Meta:
        table_name = "templates"


class TemplateFragment(BaseModel):
    """模板碎片（引用式）"""
    id = AutoField()
    template = ForeignKeyField(Template, backref="fragments")
    prompt = ForeignKeyField(Prompt, backref="template_fragments", null=True)
    fragment_type = TextField()  # 人物外貌/姿态动作/...
    cached_content = TextField(default="")  # 快照，来源删除时兜底
    sort_order = IntegerField(default=0)

    class Meta:
        table_name = "template_fragments"


def _migrate_column(db, table, col, col_def) -> bool:
    """如果列不存在则 ALTER TABLE 添加（兼容旧库）。返回是否新增了列。"""
    try:
        cursor = db.execute_sql(f"SELECT {col} FROM {table} LIMIT 0")
        cursor.close()
        return False
    except Exception:
        try:
            db.execute_sql(f"ALTER TABLE {table} ADD COLUMN {col_def}")
            return True
        except Exception:
            return False


def _backfill_captured_at() -> int:
    """为老数据补 captured_at：用文件 mtime 作为真实出图时间。

    只在 captured_at 列刚创建时跑一次；文件已不在磁盘上的行保持 NULL，
    排序时回退到 created_at（COALESCE）。
    """
    from datetime import datetime

    from app.services.thumbnail import _get_image_path

    rows = list(
        Image.select(Image.id, Image.filename, Image.subfolder, Image.img_type)
        .where(Image.captured_at.is_null(True))
    )
    updated = 0
    for row in rows:
        path = _get_image_path(row.filename, row.subfolder or "", row.img_type or "output")
        if path is None:
            continue
        try:
            captured = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            continue
        Image.update(captured_at=captured).where(Image.id == row.id).execute()
        updated += 1
    return updated


# ======== 自动分类工具函数 ========
AUTO_CATEGORIES = {
    "composite": {"name": "组合提示词", "color": "#6366f1", "system_key": "auto:composite"},
    "single":    {"name": "单项提示词", "color": "#f59e0b", "system_key": "auto:single"},
    "scattered": {"name": "零散提示词", "color": "#6b7280", "system_key": "auto:scattered"},
}

#: 「组合创作」是用户显式勾选/标签触发的分类，不属于自动类型三分类。
COMPOSE_CATEGORY = {
    "name": "组合创作", "color": "#6366f1", "system_key": "system:compose",
}

# 自动类型分类的系统键；旧库按名字回填后也只认这里
_AUTO_TYPE_KEYS = {info["system_key"] for info in AUTO_CATEGORIES.values()}


def get_or_create_system_category(info: dict) -> Category:
    """按 system_key 取系统分类；旧库没有键时按名字补键，避免重复创建。"""
    key = info["system_key"]
    cat = Category.get_or_none(Category.system_key == key)
    if cat is not None:
        return cat
    cat = Category.get_or_none(
        (Category.name == info["name"]) & (Category.system_key.is_null())
    )
    if cat is not None:
        Category.update(system_key=key).where(Category.id == cat.id).execute()
        return Category.get_by_id(cat.id)
    return Category.create(
        name=info["name"], color=info["color"], parent_id=None, system_key=key,
    )


def _clear_auto_type_categories(prompt_id: int):
    """清除该提示词上所有「自动类型」旧标签（含旧体系的片段提示词），
    避免重分类时新旧标签叠加成互相矛盾的标签。不影响用户的自定义主题分类。"""
    old_cats = list(Category.select().where(
        (Category.system_key.in_(list(_AUTO_TYPE_KEYS)))
        | (Category.name == "片段提示词")
    ))
    if not old_cats:
        return
    old_ids = [c.id for c in old_cats]
    PromptCategory.delete().where(
        (PromptCategory.prompt == prompt_id) & (PromptCategory.category.in_(old_ids))
    ).execute()


def classify_prompt_text(prompt_text: str) -> str | None:
    """根据提示词文本检测类型（解析逻辑见 services.fragment_syntax.classify）：
    'composite'  ≥4种碎片
    'single'     1-3种碎片
    'scattered'  无【】标记
    """
    from app.services.fragment_syntax import classify

    return classify(prompt_text)


def auto_classify_prompt(prompt_id: int):
    """为单条提示词自动分配类型分类（幂等：先清旧自动类型标签，再赋正确值）。
    只管理自动类型分类，不删除用户自定义的主题分类。"""
    p = Prompt.get_or_none(Prompt.id == prompt_id)
    if p is None:
        return
    ptype = classify_prompt_text(p.prompt)
    if ptype is None:
        return
    # 先清掉该提示词上所有旧自动类型标签（含旧体系的片段提示词），避免叠加
    _clear_auto_type_categories(prompt_id)
    cat = get_or_create_system_category(AUTO_CATEGORIES[ptype])
    PromptCategory.create(prompt=prompt_id, category=cat.id)


def ensure_auto_categories():
    """确保三个自动分类存在，并持有稳定的 system_key。"""
    for info in AUTO_CATEGORIES.values():
        get_or_create_system_category(info)
# ================================


def _migrate_genhistory_unique_constraint(database):
    """将 gen_history 唯一约束回退到 (filename, subfolder, img_type) 三字段（部分索引）。

    历史：
      - v4.0 及之前: (filename, subfolder, img_type) —— 不同运行的同名文件被静默合并
      - v4.1: 升级为 (comfyui_prompt_id, filename, subfolder, img_type) —— 解决"合并覆盖"问题，
        却引入了新问题：不同运行的同名文件各存一条，但物理文件已被后者覆盖，
        导致多条记录指向同一份文件内容，画廊出现重复图。
      - v4.2 (本迁移): 降回 (filename, subfolder, img_type)，但改用 `WHERE is_deleted=0`
        部分唯一索引。不同运行的同名文件通过 ON CONFLICT DO UPDATE 覆写旧记录
        （id 不变，标签/分类/收藏不丢失），而非新插入。
    """
    # 删除含 comfyui_prompt_id 的旧唯一索引
    old = database.execute_sql(
        "SELECT name FROM sqlite_master "
        "WHERE type='index' AND tbl_name='gen_history' "
        "AND sql LIKE '%comfyui_prompt_id%'"
    ).fetchall()
    for (idx_name,) in old:
        try:
            database.execute_sql(f'DROP INDEX "{idx_name}"')
            print(f"[migrate] 已删除旧唯一索引: {idx_name}")
        except Exception as e:
            print(f"[migrate] 删除 {idx_name} 失败: {e}")

    # 创建部分唯一索引 (已存在则跳过)
    try:
        database.execute_sql("""
            CREATE UNIQUE INDEX IF NOT EXISTS gen_history_filename_subfolder_img_type
            ON gen_history(filename, subfolder, img_type)
            WHERE is_deleted = 0
        """)
        print("[migrate] 已创建部分唯一索引 (filename, subfolder, img_type) WHERE is_deleted=0")
    except Exception as e:
        print(f"[migrate] 创建部分唯一索引（可能已存在）: {e}")


def _ensure_tables():
    """建表（幂等，每次启动都执行）。

    建表不进迁移：新增模型表不需要写一条新迁移，`safe=True` 会静默跳过已存在的表。
    顺序按外键依赖：Prompt/Category 必须先于各自的关联表。
    """
    db.create_tables([Prompt, GenJob, Image], safe=True)
    db.create_tables([Category, Tag, PromptCategory, PromptTag], safe=True)
    db.create_tables([ImageCategory, ImageTag, EntityTag], safe=True)
    db.create_tables([Template, TemplateFragment, FileTombstone], safe=True)
    db.create_tables([AssetOverride], safe=True)


# v1 迁移完成后必须存在的列：迁移里所有 `_migrate_column` 都靠"ALTER 报错就算已存在"
# 来判断，失败和已存在无法区分。这里做一次显式校验，缺列就让迁移整体回滚、不记录
# 版本号，下次启动重试，而不是留下一个"版本号是新的、结构是旧的"的库。
_V1_REQUIRED_COLUMNS = {
    "gen_history": {"prompt_params", "favorite", "captured_at", "is_deleted", "missing_since"},
    "prompts": {"is_favorite", "is_pinned", "usage_count", "last_used_at", "rating"},
}


def _assert_columns(database) -> None:
    missing = {}
    for table, expected in _V1_REQUIRED_COLUMNS.items():
        actual = {row[1] for row in database.execute_sql(f"PRAGMA table_info({table})")}
        lack = expected - actual
        if lack:
            missing[table] = sorted(lack)
    if missing:
        raise RuntimeError(f"迁移后仍缺少列，已回滚：{missing}")


def _migrate_v1_baseline(database):
    """v1：把 v4.x 时期散落在 init_db 里的列/索引迁移固化成一个版本。

    内容与重构前逐行等价，只是从"每次启动都跑"改成"只跑一次"。
    """
    # 唯一约束迁移放在建表之后：全新库上先建索引会因表不存在而失败，
    # 之后 create_tables(safe=True) 又会静默跳过，导致新库永久缺少这个部分唯一索引，
    # 所有 ON CONFLICT 写入（任务出图 / ComfyUI 同步）都会抛
    # "ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE constraint" 并被 except 吞掉。
    # Image.Meta.indexes 为空，peewee 不会创建任何旧索引，因此挪到建表之后是安全的。
    _migrate_genhistory_unique_constraint(database)

    # 迁移 Image 新列
    _migrate_column(database, "gen_history", "prompt_params", "prompt_params TEXT")
    _migrate_column(database, "gen_history", "favorite",
                    "favorite BOOLEAN NOT NULL DEFAULT 0")
    captured_added = _migrate_column(database, "gen_history", "captured_at",
                                     "captured_at DATETIME")
    if captured_added:
        # 只在列刚创建时回填一次；文件缺失的行保持 NULL，排序时回退 created_at
        try:
            filled = _backfill_captured_at()
            print(f"[migrate] 已为 {filled} 张图片补写 captured_at（文件 mtime）")
        except Exception as exc:
            print(f"[migrate] 回填 captured_at 失败: {exc}")

    # Phase 1 字段
    _migrate_column(database, "prompts", "is_favorite",
                    "is_favorite BOOLEAN NOT NULL DEFAULT 0")
    _migrate_column(database, "prompts", "is_pinned",
                    "is_pinned BOOLEAN NOT NULL DEFAULT 0")
    _migrate_column(database, "prompts", "usage_count",
                    "usage_count INTEGER NOT NULL DEFAULT 0")
    _migrate_column(database, "prompts", "last_used_at", "last_used_at DATETIME")
    _migrate_column(database, "prompts", "rating", "rating INTEGER")

    # 软删除与缺失派生列
    _migrate_column(database, "gen_history", "is_deleted",
                    "is_deleted BOOLEAN NOT NULL DEFAULT 0")
    _migrate_column(database, "gen_history", "missing_since", "missing_since DATETIME")

    # 碎片库新列（兼容旧表）
    _migrate_column(database, "fragments", "name", "name TEXT NOT NULL DEFAULT ''")
    _migrate_column(database, "fragments", "tags", "tags TEXT NOT NULL DEFAULT ''")
    _migrate_column(database, "fragments", "updated_at", "updated_at DATETIME")

    _assert_columns(database)


def _migrate_v2_entity_tags(database):
    """v2：标签体系收敛到 entity_tags。

    1) 把 prompt_tags / image_tags 的存量导入（线上当前为 0，老库可能有）；
    2) 把 `prompts.tags` 的逗号文本解析成标签并写入关联 —— 线上 315 条提示词
       有标签文本、关联表却是 0 条，这一步才是让标签筛选/计数恢复可用的关键；
    3) 按 entity_tags 重算 usage_count。

    只写 entity_tags，不动旧表与 prompts.tags 文本，随时可以整体回退。
    """
    from app.services.tagging import recalc_usage_counts, sync_prompt_tags

    database.execute_sql(
        "INSERT OR IGNORE INTO entity_tags (entity_type, entity_id, tag_id) "
        "SELECT 'prompt', pt.prompt_id, pt.tag_id FROM prompt_tags pt "
        "WHERE EXISTS (SELECT 1 FROM prompts p WHERE p.id = pt.prompt_id)"
    )
    database.execute_sql(
        "INSERT OR IGNORE INTO entity_tags (entity_type, entity_id, tag_id) "
        "SELECT 'image', it.image_id, it.tag_id FROM image_tags it "
        "WHERE EXISTS (SELECT 1 FROM gen_history g WHERE g.id = it.image_id)"
    )

    rows = list(
        Prompt.select(Prompt.id, Prompt.tags).where(
            (Prompt.tags.is_null(False)) & (Prompt.tags != "")
        )
    )
    for row in rows:
        sync_prompt_tags(row.id, row.tags)

    recalc_usage_counts()
    print(f"[migrate] v2 已从 {len(rows)} 条提示词的标签文本重建 entity_tags")


def _migrate_v3_indexes(database):
    """v3：补齐每次翻页都会走到的筛选/排序索引。

    放在 v3 而不是 v1 里，是因为前两个版本已经在生产库落地；索引本身用
    `IF NOT EXISTS`，重复执行也安全。`entity_tags` 的 (entity_type, entity_id, tag)
    唯一索引已覆盖"按实体取标签"，缺的是"按标签取实体"这一侧。
    """
    for sql in (
        "CREATE INDEX IF NOT EXISTS idx_gen_history_prompt ON gen_history(prompt_id)",
        "CREATE INDEX IF NOT EXISTS idx_gen_history_missing ON gen_history(missing_since)",
        "CREATE INDEX IF NOT EXISTS idx_gen_history_source ON gen_history(source)",
        "CREATE INDEX IF NOT EXISTS idx_gen_history_captured ON gen_history(captured_at)",
        "CREATE INDEX IF NOT EXISTS idx_entity_tags_tag ON entity_tags(tag_id, entity_type)",
        "CREATE INDEX IF NOT EXISTS idx_prompts_updated ON prompts(updated_at)",
    ):
        database.execute_sql(sql)


def _migrate_v4_fragments_to_prompts(database):
    """把 fragments 表的独立碎片转成单块 prompt（α：碎片也变成 prompt）。

    幂等：按 prompt 正文精确匹配去重，已转过的不重复插入。
    转完后 fragments 表保留但不再被读写（前端统一走 prompts）。
    """
    try:
        rows = database.execute_sql(
            "SELECT name, fragment_type, content, tags, created_at, updated_at FROM fragments"
        ).fetchall()
    except Exception:
        return 0  # fragments 表不存在（新库）

    migrated = 0
    for name, frag_type, content, tags, created_at, updated_at in rows:
        prompt_text = f"【{frag_type}】\n{content}"
        # 幂等：已有相同正文的 prompt 就跳过
        existing = database.execute_sql(
            "SELECT id FROM prompts WHERE prompt = ?", (prompt_text,)
        ).fetchone()
        if existing:
            continue
        database.execute_sql(
            "INSERT INTO prompts (name, prompt, negative_prompt, tags, note, created_at, updated_at) "
            "VALUES (?, ?, '', ?, '', ?, ?)",
            (name or "", prompt_text, tags or "", created_at, updated_at),
        )
        migrated += 1
    return migrated


def _migrate_v5_quality_keys(database):
    """画质内部键归一：2K/4K/6K/8K/12K/high → 0.75x…2.0x。"""
    from app.services.quality_keys import ALIASES

    for old, new in ALIASES.items():
        database.execute_sql(
            "UPDATE gen_jobs SET quality = ? WHERE quality = ?", (new, old)
        )


def _migrate_v6_drop_fragments(database):
    """v6：碎片已统一到 prompts 解析，删除不再读写的 fragments 表。

    执行前应先导出旧表（data/backups/fragments_export_*.json）；
    `IF EXISTS` 保证新库与重复执行都安全。
    """
    database.execute_sql("DROP TABLE IF EXISTS fragments")


def _migrate_v11_tf_dangling_fk(database):
    """v11：去掉 template_fragments 上指向已删除 `fragments` 表的外键。

    v6 直接 `DROP TABLE fragments`，但 SQLite 11.0 之前在 DROP 表时**不会**清理
    其它表里指向它的外键；而 peewee 连接时 `PRAGMA foreign_keys = 1`。于是任何
    删除 template_fragments 行的语句都会报
    `no such table: main.fragments` —— 提示词删除、去重清理全部 500。

    修复方式：按现有列建新表、搬数据、换名。SQLite 不能 ALTER 掉外键，只能重建。
    注意必须 `PRAGMA foreign_keys = OFF` 期间重建（否则同一条悬空外键会拦住
    INSERT ... SELECT），并且**不能在事务内改这个 pragma**，所以在函数里单独处理。

    幂等：重建后外键列表里不再有 fragments，重复执行直接返回。
    """
    dangling = [
        row
        for row in database.execute_sql("PRAGMA foreign_key_list(template_fragments)")
        if row[2] in ("fragments", "main.fragments")
    ]
    alive = database.execute_sql(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fragments'"
    ).fetchone()
    if not dangling or alive:
        return  # 没有悬空外键，或者旧表还在（新库走 create_tables，不会到这一步）

    logger = __import__("logging").getLogger("atelier.migrations")
    logger.info("重建 template_fragments：移除指向已删除 fragments 表的外键")

    has_fragment_id = any(
        row[1] == "fragment_id"
        for row in database.execute_sql("PRAGMA table_info(template_fragments)")
    )
    keep_cols = ["id", "template_id", "prompt_id", "fragment_type",
                 "cached_content", "sort_order"]
    col_list = ", ".join(keep_cols)

    database.execute_sql("PRAGMA foreign_keys = OFF")
    try:
        with database.atomic():
            database.execute_sql(
                "CREATE TABLE template_fragments_v11 ("
                " id INTEGER NOT NULL PRIMARY KEY,"
                " template_id INTEGER NOT NULL,"
                " prompt_id INTEGER,"
                " fragment_type TEXT NOT NULL,"
                " cached_content TEXT NOT NULL,"
                " sort_order INTEGER NOT NULL,"
                " FOREIGN KEY (template_id) REFERENCES templates (id),"
                " FOREIGN KEY (prompt_id) REFERENCES prompts (id))"
            )
        # 旧库里有指向已删提示词的悬空 prompt_id（线上 133 条），不置空就搬不过去。
        # cached_content 本来就是快照，置空引用不影响模板页展示。
        database.execute_sql(
            f"UPDATE template_fragments SET prompt_id = NULL "
            f"WHERE prompt_id IS NOT NULL AND NOT EXISTS ("
            f"  SELECT 1 FROM prompts p WHERE p.id = template_fragments.prompt_id)"
        )
        database.execute_sql(
            f"INSERT INTO template_fragments_v11 ({col_list}) "
            f"SELECT {col_list} FROM template_fragments"
        )
        with database.atomic():
            database.execute_sql("DROP TABLE template_fragments")
            database.execute_sql(
                "ALTER TABLE template_fragments_v11 RENAME TO template_fragments")
            database.execute_sql(
                "CREATE INDEX IF NOT EXISTS templatefragment_template_id "
                "ON template_fragments (template_id)")
            database.execute_sql(
                "CREATE INDEX IF NOT EXISTS templatefragment_prompt_id "
                "ON template_fragments (prompt_id)")
    finally:
        database.execute_sql("PRAGMA foreign_keys = ON")

    leftovers = [
        row
        for row in database.execute_sql("PRAGMA foreign_key_list(template_fragments)")
        if row[2] in ("fragments", "main.fragments")
    ]
    if leftovers:
        raise RuntimeError("v11 后 template_fragments 仍有指向 fragments 的外键")
    logger.info("template_fragments 重建完成（原表含 fragment_id=%s）", has_fragment_id)


def _backfill_category_system_key(database, info: dict) -> None:
    """给已存在的同名分类补 system_key；不主动创建缺失分类。"""
    key = info["system_key"]
    if database.execute_sql(
        "SELECT 1 FROM categories WHERE system_key = ?", (key,)
    ).fetchone():
        return
    row = database.execute_sql(
        "SELECT id FROM categories WHERE name = ? AND system_key IS NULL",
        (info["name"],),
    ).fetchone()
    if row:
        database.execute_sql(
            "UPDATE categories SET system_key = ? WHERE id = ?", (key, row[0])
        )


def _migrate_v7_category_system_key(database):
    """v7：分类加 system_key，自动分类不再按名字匹配。

    - 只回填已有分类，不主动创建；
    - 用户仍可改分类名，system_key 保持稳定；
    - 唯一索引只约束非空值，用户分类可以继续为 NULL。
    """
    _migrate_column(database, "categories", "system_key", "system_key TEXT")
    database.execute_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_categories_system_key "
        "ON categories(system_key) WHERE system_key IS NOT NULL"
    )
    for info in AUTO_CATEGORIES.values():
        _backfill_category_system_key(database, info)
    _backfill_category_system_key(database, COMPOSE_CATEGORY)


def _migrate_v8_job_idempotency(database):
    """v8：幂等键从 extra JSON 升为独立列 + 唯一索引。

    旧实现是「先查后建」，两个并发请求会同时查到空并各建一个 job。这里把
    历史键回填到列上；重复键只保留最新一条（与旧查询 order_by(id.desc()) 一致），
    其余清空列值而非删除任务，避免丢失历史。
    """
    _migrate_column(database, "gen_jobs", "idempotency_key", "idempotency_key TEXT")
    _migrate_column(database, "gen_jobs", "idempotency_scope", "idempotency_scope TEXT")
    # 迁移必须可重复执行：重跑时先卸掉唯一索引，回填/去重后再建。
    database.execute_sql("DROP INDEX IF EXISTS idx_gen_jobs_idempotency")

    rows = database.execute_sql(
        "SELECT id, extra FROM gen_jobs WHERE extra IS NOT NULL AND extra != ''"
    ).fetchall()
    for job_id, raw in rows:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        key = data.get("idempotency_key")
        if not key:
            continue
        database.execute_sql(
            "UPDATE gen_jobs SET idempotency_key=?, idempotency_scope=? WHERE id=?",
            (str(key), str(data.get("idempotency_scope") or ""), job_id),
        )

    seen: set[tuple[str, str]] = set()
    for job_id, scope, key in database.execute_sql(
        "SELECT id, idempotency_scope, idempotency_key FROM gen_jobs "
        "WHERE idempotency_key IS NOT NULL AND idempotency_key != '' ORDER BY id DESC"
    ).fetchall():
        pair = (str(scope or ""), str(key))
        if pair in seen:
            database.execute_sql(
                "UPDATE gen_jobs SET idempotency_key=NULL, idempotency_scope=NULL WHERE id=?",
                (job_id,),
            )
        else:
            seen.add(pair)

    database.execute_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_gen_jobs_idempotency "
        "ON gen_jobs(idempotency_scope, idempotency_key) "
        "WHERE idempotency_key IS NOT NULL AND idempotency_key != ''"
    )


def _migrate_v9_asset_overrides(database):
    """v9：把提示词上显式的 `18+` 标签迁移成覆盖表分级。

    只迁移「18+」这一个显式标签；命中「内衣 / 比基尼 / 泳装」等关键词的条目不迁移，
    由 UI 以「待确认」态展示，避免把普通时装误判成 18+。标签文本保持原样。
    """
    try:
        rows = database.execute_sql(
            "SELECT DISTINCT et.entity_id FROM entity_tags et "
            "JOIN tags t ON t.id = et.tag_id "
            "WHERE et.entity_type = 'prompt' AND t.name = '18+'"
        ).fetchall()
    except Exception:
        return  # 老库没有 entity_tags / tags 时跳过，下次启动重试
    for (prompt_id,) in rows:
        database.execute_sql(
            "INSERT OR IGNORE INTO asset_overrides "
            "(asset_type, asset_key, rating, usable, usable_note, risk, updated_at) "
            "VALUES ('prompt', ?, 'nsfw', NULL, '', '', CURRENT_TIMESTAMP)",
            (str(prompt_id),),
        )


#: 迁移 v10 种子数据：姿势可用性（原 reference_library.POSE_USABILITY_NOTES）。
_POSE_USABILITY_SEEDS: dict[str, str] = {
    "psl-D046": "姿势不跟随：3/3 样本被模型改成并排站",
    "psl-D042": "姿势跟随不稳定：2/4 样本未复现单脚后踢",
}

#: 迁移 v10 种子数据：双人姿势人数风险（原 frontend slotView.PAIR_POSE_RISK，按精确 id）。
_PAIR_POSE_RISK_SEEDS: dict[str, str] = {
    "psl-D003": "multi",
    "pair60_P063_front": "multi",
    "psl-D005": "multi",
    "pair60_P020_front": "multi",
    "pair60_P030_front": "multi",
    "pair60_P044_front": "multi",
    "pair60_P005_front": "multi",
    "psl-D040": "multi",
    "pair60_P049_diag": "missing",
    "psl-D011": "missing",
    "psl-D028": "missing",
    "pair60_P032_front": "missing",
    "pair60_P042_front": "missing",
    "pair60_P049_front": "missing",
    "pair60_P004_front": "missing",
    "pair60_P006_front": "missing",
    "psl-D037": "unstable",
    "pair60_P002_diag": "unstable",
    "pair60_P042_diag": "unstable",
    "pair60_P055_diag": "unstable",
    "pair60_P057_diag": "unstable",
    "psl-D008": "unstable",
    "psl-D017": "unstable",
    "psl-D034": "unstable",
    "psl-D049": "unstable",
    "psl-D035": "unstable",
    "psl-D023": "unstable",
    "psl-D025": "unstable",
    "psl-D031": "unstable",
    "pair60_P062_front": "unstable",
    "psl-D006": "unstable",
    "pair60_P041_front": "unstable",
    "pair60_P053_front": "unstable",
    "pair60_P013_front": "unstable",
    "pair60_P015_front": "unstable",
    "pair60_P018_front": "unstable",
}


def _migrate_v10_pose_metrics(database):
    """v10：姿势可用性与双人人数风险从代码常量迁到覆盖表。

    合并语义（不是纯 INSERT OR IGNORE）：已存在的人工判定永远优先，只补它
    还没填的字段 —— 用户先标了 18+ 的条目不会因此丢掉人数风险；用户明确改过
    的 `usable` / `usable_note` / `risk` 也不会被种子覆盖回原值。
    """
    for key, note in _POSE_USABILITY_SEEDS.items():
        database.execute_sql(
            "INSERT INTO asset_overrides "
            "(asset_type, asset_key, rating, usable, usable_note, risk, updated_at) "
            "VALUES ('pose', ?, NULL, 0, ?, '', CURRENT_TIMESTAMP) "
            "ON CONFLICT(asset_type, asset_key) DO UPDATE SET "
            "usable = CASE WHEN asset_overrides.usable IS NULL "
            "THEN excluded.usable ELSE asset_overrides.usable END, "
            "usable_note = CASE WHEN asset_overrides.usable_note = '' "
            "THEN excluded.usable_note ELSE asset_overrides.usable_note END",
            (key, note),
        )
    for key, risk in _PAIR_POSE_RISK_SEEDS.items():
        database.execute_sql(
            "INSERT INTO asset_overrides "
            "(asset_type, asset_key, rating, usable, usable_note, risk, updated_at) "
            "VALUES ('pose', ?, NULL, NULL, '', ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(asset_type, asset_key) DO UPDATE SET "
            "risk = CASE WHEN asset_overrides.risk = '' "
            "THEN excluded.risk ELSE asset_overrides.risk END",
            (key, risk),
        )


# 有序迁移列表：(版本号, 说明, 函数)。已发布的条目不要再修改。
MIGRATIONS = [
    (1, "v4.x 基线：gen_history 部分唯一索引 + prompt_params/favorite/captured_at/"
        "is_deleted/missing_since 等列", _migrate_v1_baseline),
    (2, "标签收敛：把 prompt_tags/image_tags 与 prompts.tags 文本统一进 entity_tags",
        lambda database: _migrate_v2_entity_tags(database)),
    (3, "补齐高频筛选/排序索引", lambda database: _migrate_v3_indexes(database)),
    (4, "碎片也变成 prompt：fragments 表转单块 prompt，碎片库不再独立存在",
        lambda database: _migrate_v4_fragments_to_prompts(database)),
    (5, "画质内部键归一：2K/4K/6K/8K/12K/high → 0.75x/1.0x/1.25x/1.5x/2.0x",
        lambda database: _migrate_v5_quality_keys(database)),
    (6, "退役 fragments 表：碎片统一从 prompts 实时解析",
        lambda database: _migrate_v6_drop_fragments(database)),
    (7, "分类 system_key：自动分类不再按名字匹配",
        lambda database: _migrate_v7_category_system_key(database)),
    (8, "任务幂等键独立成列 + 唯一索引，防并发双击重复建 job",
        lambda database: _migrate_v8_job_idempotency(database)),
    (9, "资产元数据覆盖层：提示词显式 18+ 标签迁移为覆盖表分级",
        lambda database: _migrate_v9_asset_overrides(database)),
    (10, "姿势可用性与双人人数风险从代码常量迁到覆盖表",
        lambda database: _migrate_v10_pose_metrics(database)),
    (11, "重建 template_fragments：移除指向已删除 fragments 表的悬空外键"
         "（否则任何删除都会报 no such table: main.fragments）",
        lambda database: _migrate_v11_tf_dangling_fk(database)),
]


def init_db():
    """确保表存在，并按版本号执行未应用的迁移。"""
    from app.services.migrations import apply_migrations

    db.connect()
    _ensure_tables()
    apply_migrations(db, MIGRATIONS)
    db.close()

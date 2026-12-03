"""图片文件完整性巡检。

背景：`gen_history` 里"记录还在、文件没了"是常态（手动删图、ComfyUI 清 output、
换盘符没挂上）。过去的处理方式是列表读到元数据为空就硬删记录，结果一次路径
误判就能清掉整库（见 models.py 的墓碑注释）。这里改成可自愈的派生状态：

- 只写 `missing_since` 派生列，**绝不删记录、绝不改 is_deleted**
- 文件回来后自动清空 `missing_since`，标签/收藏/分类一个都不丢
- 分批扫描 + 每批一次批量 UPDATE，避免逐行写库长时间占着 WAL 写锁
- 只做路径存在性判断，不走 PIL 解码（那是缩略图和详情页的事）

调用方：`services.job_state.writer_loop`，启动后立即跑一次，之后低频重复。
"""

from __future__ import annotations

import logging
from datetime import datetime

from app.models import Image
from app.services.paths import image_base_dir
from app.services.thumbnail import _get_image_path

logger = logging.getLogger("atelier.integrity")

_DEFAULT_BATCH = 500
# 熔断口径与 /images/cleanup_missing 一致：一次巡检要把过半的记录标成缺失，
# 几乎只能说明 output 根解析错了（盘没挂、junction 指错），而不是图真的都没了。
_GUARD_RATIO = 0.5
_GUARD_MIN_TOTAL = 20


def scan_missing(batch: int = _DEFAULT_BATCH) -> dict:
    """巡检所有未删除记录的图片文件存在性。

    返回 {"checked": 检查数, "marked": 新标记为缺失, "cleared": 恢复数,
    "skipped": 是否因路径异常/疑似误判而跳过}。
    """
    # output 根不可用时整轮跳过：此时每一张图都会被判成缺失，
    # 一次误巡检就能把全库打上缺失标记（实测发生过 539/539）。
    try:
        if not image_base_dir("output").is_dir():
            logger.error("文件完整性巡检跳过：output 根目录不可用，避免全库误标缺失")
            return {"checked": 0, "marked": 0, "cleared": 0, "skipped": True}
    except OSError:
        logger.error("文件完整性巡检跳过：output 根目录不可访问，避免全库误标缺失")
        return {"checked": 0, "marked": 0, "cleared": 0, "skipped": True}

    checked = marked = cleared = 0
    now = datetime.now()
    mark_ids: list[int] = []
    clear_ids: list[int] = []
    last_id = 0

    while True:
        rows = list(
            Image.select(Image.id, Image.filename, Image.subfolder, Image.img_type, Image.missing_since)
            .where((Image.is_deleted == False) & (Image.id > last_id))
            .order_by(Image.id)
            .limit(batch)
        )
        if not rows:
            break

        for r in rows:
            last_id = r.id
            checked += 1
            exists = _get_image_path(
                r.filename or "", r.subfolder or "", r.img_type or "output"
            ) is not None
            if not exists and r.missing_since is None:
                mark_ids.append(r.id)
            elif exists and r.missing_since is not None:
                clear_ids.append(r.id)

        # 恢复是安全方向，按批立即落库；标记先攒着，等整轮扫完过熔断再写
        if clear_ids:
            Image.update(missing_since=None).where(Image.id.in_(clear_ids)).execute()
            cleared += len(clear_ids)
            clear_ids = []

    # 熔断：单轮要把过半记录标缺失时拒绝落库，等人工确认路径
    if mark_ids:
        total = Image.select().where(Image.is_deleted == False).count()
        if total >= _GUARD_MIN_TOTAL and len(mark_ids) / total > _GUARD_RATIO:
            logger.error(
                "文件完整性巡检熔断：本次待标记 %s/%s 条为缺失，疑似 output 路径解析异常，"
                "已跳过本次标记", len(mark_ids), total,
            )
            return {"checked": checked, "marked": 0, "cleared": cleared, "skipped": True}

        # 每批落库一次：整库一次事务会在几千行时把写锁占住好几百毫秒
        for start in range(0, len(mark_ids), batch):
            chunk = mark_ids[start:start + batch]
            Image.update(missing_since=now).where(Image.id.in_(chunk)).execute()
            marked += len(chunk)

    if marked or cleared:
        # 通知前端重取：图被删 / 被恢复这件事，不该等用户手动刷新才看得见。
        # 局部 import：job_state 也反过来用 integrity，模块级互引会成环。
        from app.services import job_state

        job_state.publish_images_changed("integrity")

    return {"checked": checked, "marked": marked, "cleared": cleared, "skipped": False}

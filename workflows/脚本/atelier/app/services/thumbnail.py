"""缩略图生成与缓存"""
import hashlib
import os
import queue
import threading
from pathlib import Path
from typing import Optional

from PIL import Image as PILImage

from app.config import settings
from app.services import image_formats  # noqa: F401  注册 HEIC/HEIF 解码
from app.services.paths import resolve_image_path

THUMBNAIL_DIR = settings.thumbnail_dir

#: 改缩略图算法/尺寸策略时递增，旧缓存自然失效。
THUMB_VERSION = 2

#: 「标准缩略图」尺寸 —— 全项目唯一的数字。
#:
#: 出图入库后由预热线程按这个尺寸铺缓存，前端网格也按这个尺寸取，
#: 两头必须一致才命中缓存。此前两处各写一个数（预热 600、横评格子 400），
#: 结果横评每一张都要拿 4K 原图现转，「图出来得很慢」就被当成了加载问题。
#: 需要更小的图（密集列表）请显式传 size，那是另一种用途，不共用这份缓存。
THUMB_SIZE = 600


def _get_image_path(filename: str, subfolder: str, img_type: str) -> Optional[Path]:
    """兼容入口：统一走 `paths.resolve_image_path`（含越界校验与 temp 口径）。"""
    return resolve_image_path(filename, subfolder, img_type)


def _thumb_prefix(filename: str, subfolder: str, img_type: str) -> str:
    """按完整路径身份生成哈希前缀。

    旧实现用下划线拼前缀，`a_b/c` 与 `a/b_c` 会得到同一个前缀而互相误删。
    """
    raw = "\x1f".join((filename or "", subfolder or "", img_type or "output"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def clear_thumbnails_for(filename: str, subfolder: str = "", img_type: str = "output") -> int:
    """删除某张图的缩略图缓存；返回删除数量。"""
    prefix = _thumb_prefix(filename, subfolder, img_type)
    deleted = 0
    try:
        for path in THUMBNAIL_DIR.glob(prefix + "_*"):
            path.unlink(missing_ok=True)
            deleted += 1
    except OSError:
        pass
    return deleted


def generate_thumbnail(
    filename: str,
    subfolder: str = "",
    img_type: str = "output",
    size: int = 300,
) -> Optional[Path]:
    """生成缩略图，返回缓存路径。原图不存在则返回 None。

    缓存键使用 st_mtime_ns（纳秒修改时间）标识文件版本，而非原方案
    的 st_size（字节数）。两张不同内容的图碰巧压缩到相同字节数就会
    命中同一个缓存键 → 返回旧缩略图（串图），反复跑相同提示词时极易
    触发。用纳秒级 mtime 可确保每次文件覆写产生不同缓存键。
    """
    img_path = _get_image_path(filename, subfolder, img_type)
    if img_path is None:
        return None

    file_stat = img_path.stat()
    # 路径身份用哈希，避免分隔符碰撞；文件版本与处理版本一起进 key。
    cache_key = (
        f"{_thumb_prefix(filename, subfolder, img_type)}"
        f"_{size}_{file_stat.st_size}_{file_stat.st_mtime_ns}_v{THUMB_VERSION}"
    )
    thumb_path = THUMBNAIL_DIR / f"{cache_key}.webp"

    if thumb_path.exists():
        return thumb_path

    tmp_path = thumb_path.with_name(f"{thumb_path.name}.{threading.get_ident()}.tmp")
    try:
        with PILImage.open(img_path) as img:
            img.thumbnail((size, size), PILImage.LANCZOS)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            # 先写临时文件再原子替换：出图瞬间「前端请求」和「预热线程」会同时
            # 生成同一张缩略图，直接 save 到缓存路径会让另一个读到自己写了一半的
            # webp（表现就是网格里偶发裂图 / 灰块），而缩略图又是 immutable 缓存。
            img.save(str(tmp_path), "WEBP", quality=80)
            os.replace(tmp_path, thumb_path)
        return thumb_path
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return None


# ---------------------------------------------------------------------------
# 缩略图预热：同步/出图入库后后台生成标准尺寸（THUMB_SIZE）缩略图。
#
# 画廊首屏按需生成时，一页 60 张冷缓存实测约 1.2s（6 并发），而且会跟列表请求
# 抢 PIL/磁盘。入库时提前铺好，用户切到画廊时直接命中文件缓存。
# 单守护线程 + 有界队列：不阻塞同步线程，文件再多也只按顺序慢慢铺。
# ---------------------------------------------------------------------------

_PREWARM_QUEUE: queue.Queue[tuple[str, str, str, int]] = queue.Queue(maxsize=500)
_PREWARM_LOCK = threading.Lock()
_PREWARM_WORKER: threading.Thread | None = None


def prewarm_thumbnail(
    filename: str,
    subfolder: str = "",
    img_type: str = "output",
    size: int = THUMB_SIZE,
) -> None:
    """把一张图排进缩略图预热队列；不等待、不抛异常。"""
    global _PREWARM_WORKER
    if not filename or not settings.thumbnail_prewarm:
        return
    with _PREWARM_LOCK:
        if _PREWARM_WORKER is None or not _PREWARM_WORKER.is_alive():
            _PREWARM_WORKER = threading.Thread(
                target=_prewarm_loop, daemon=True, name="thumb-prewarm"
            )
            _PREWARM_WORKER.start()
    try:
        _PREWARM_QUEUE.put_nowait((filename, subfolder or "", img_type or "output", size))
    except queue.Full:
        # 预热是优化项，队列满了就放弃这一张，等下次同步再补
        pass


def _prewarm_loop() -> None:
    while True:
        filename, subfolder, img_type, size = _PREWARM_QUEUE.get()
        try:
            generate_thumbnail(filename, subfolder, img_type, size)
        except Exception:
            pass
        finally:
            _PREWARM_QUEUE.task_done()

"""合并「子目录分隔符不一致」造成的同一文件双记录 —— CLI 包装。

实现在 services/maintenance.py::merge_subfolder_duplicates，本文件只负责预演、拦截与备份。

背景：ComfyUI `/history` 在 Windows 上返回反斜杠子目录（`自拍71_20261202\\p1751`），
磁盘兜底扫描用正斜杠（`自拍71_20261202/p1751`）。唯一索引建在原始字符串上，
两种写法互不冲突，于是同一张图入库两次：一行 local（带任务/提示词），一行 disk_scan。
写入侧已统一规范化为 `/`（image_store.upsert_image），这个脚本负责清理历史存量。

**只软删除数据库行，不动磁盘上的图片文件。**

用法（项目解释器，先关掉 Atelier 后端）：
    python tools/merge_subfolder_duplicates.py            # 预演，只打印将合并多少
    python tools/merge_subfolder_duplicates.py --yes      # 真正执行（先自动备份）
    python tools/merge_subfolder_duplicates.py --yes --force   # 忽略"有任务在跑"的拦截
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.models import GenJob  # noqa: E402
from app.services.maintenance import backup_database, merge_subfolder_duplicates  # noqa: E402


def _running_jobs() -> int:
    try:
        return GenJob.select().where(GenJob.status == "running").count()
    except Exception:
        return 0


def _vacuum() -> None:
    try:
        with sqlite3.connect(str(settings.db_path), timeout=10) as conn:
            conn.execute("VACUUM")
    except sqlite3.OperationalError as exc:
        print(f"VACUUM 跳过（可能有连接占用）: {exc}")


def _print_preview(result: dict) -> None:
    print(f"存活记录 {result['live']} 条")
    print(
        f"待合并重复组 {result['duplicate_groups']} 组 → 软删除 {result['merged']} 条；"
        f"仅需就地归一 {result['normalized']} 条"
    )
    if result["samples"]:
        print("示例：")
        for donor_id, keeper_id, filename, note in result["samples"]:
            print(f"  #{donor_id} → #{keeper_id or '-'}  {filename[:48]}  {note}")


def main() -> int:
    parser = argparse.ArgumentParser(description="合并子目录分隔符重复记录")
    parser.add_argument("--yes", action="store_true", help="真正执行（默认只预演）")
    parser.add_argument("--force", action="store_true", help="有任务在跑时也继续（不推荐）")
    args = parser.parse_args()

    if not Path(settings.db_path).exists():
        print(f"数据库不存在: {settings.db_path}")
        return 1

    print(f"库: {settings.db_path}")
    running = _running_jobs()
    if running:
        print(f"⚠ 检测到 {running} 个 running 任务：正在出图会把同一条路径重新写回库。")
        if args.yes and not args.force:
            print("已中止。等批量任务跑完、并停掉 Atelier 后端后再执行；确有需要可加 --force。")
            return 2

    preview = merge_subfolder_duplicates(dry_run=True)
    _print_preview(preview)

    if not args.yes:
        print("\n预演模式，未做任何修改。确认无误后加 --yes 执行。")
        return 0
    if not preview["duplicate_groups"] and not preview["normalized"]:
        print("没有需要处理的记录。")
        return 0

    backup = backup_database("pre_subfolder_merge")
    print(f"已备份到: {backup}")

    result = merge_subfolder_duplicates(dry_run=False)
    _vacuum()
    print(
        f"已合并 {result['duplicate_groups']} 组、软删除 {result['merged']} 条重复行、"
        f"就地归一 {result['normalized']} 条；迁移标签/分类关联 {result['relations']} 条。"
    )
    print(f"备份保留在 {backup}（回滚：把该文件复制回 {settings.db_path}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

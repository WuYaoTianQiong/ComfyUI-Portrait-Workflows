"""按标题规范体检并整改 prompts.name。

规范与重写表都在 `app/services/prompt_titles.py`。

用法（项目解释器）::

    python tools/fix_prompt_titles.py --report       # 只体检，列出不合规标题
    python tools/fix_prompt_titles.py --dry-run      # 预览改写结果
    python tools/fix_prompt_titles.py --apply        # 写回（先自动备份）
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.models import Prompt, db  # noqa: E402
from app.services.maintenance import backup_database  # noqa: E402
from app.services.prompt_titles import (  # noqa: E402
    WORK_TITLE_OVERRIDES,
    audit,
    title_issues,
)


def _rows():
    return list(Prompt.select(Prompt.id, Prompt.name, Prompt.prompt).dicts())


def main() -> int:
    parser = argparse.ArgumentParser(description="按规范整改提示词标题")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--report", action="store_true", help="只列出不合规标题")
    group.add_argument("--dry-run", action="store_true", help="预览改写结果")
    group.add_argument("--apply", action="store_true", help="写回数据库")
    args = parser.parse_args()

    db.connect()
    rows = _rows()
    bad = audit(rows)
    print(f"共 {len(rows)} 条，标题不合规 {len(bad)} 条")

    if args.report or not any((args.dry_run, args.apply)):
        for item in bad:
            print(f"  {item['id']:5d} [{item['kind']}] {item['name']!r} -> {item['issues']}")
        db.close()
        return 0

    by_id = {r["id"]: r for r in rows}
    plan = []
    unplanned = []
    for item in bad:
        pid = item["id"]
        new_name = WORK_TITLE_OVERRIDES.get(pid)
        if not new_name:
            unplanned.append(item)
            continue
        plan.append((pid, item["name"], new_name))

    if unplanned:
        print(f"⚠️ {len(unplanned)} 条不合规但未提供新标题（不会被改动）：")
        for item in unplanned:
            print(f"  {item['id']:5d} {item['name']!r} -> {item['issues']}")

    # 新标题本身必须过规范，否则拒绝写库
    invalid = [(pid, new) for pid, _old, new in plan if title_issues(new)]
    if invalid:
        for pid, new in invalid:
            print(f"❌ 新标题仍不合规 {pid}: {new!r} -> {title_issues(new)}")
        db.close()
        return 2

    print(f"将改写 {len(plan)} 条：")
    for pid, old, new in plan:
        print(f"  {pid:5d} {old!r}\n        -> {new!r}")

    if args.dry_run:
        db.close()
        return 0

    dst = backup_database(f"pre_titles_{datetime.now():%Y%m%d_%H%M%S}")
    print(f"已备份 -> {dst}")
    now = datetime.now()
    with db.atomic():
        for pid, _old, new in plan:
            Prompt.update(name=new, updated_at=now).where(Prompt.id == pid).execute()

    remaining = audit(_rows())
    print(f"写回完成；剩余不合规 {len(remaining)} 条")
    for item in remaining:
        print(f"  {item['id']:5d} {item['name']!r} -> {item['issues']}")
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

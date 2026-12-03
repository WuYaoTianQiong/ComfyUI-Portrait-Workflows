"""后台跑的「全库查重」任务：手动触发、可轮询进度、结果落库复用。

## 为什么要这样

判重是 O(n²) 级的全库比较（即使已经倒排剪枝，874 条也要 ~2s，全量库更大）。
把它挂在页面加载或每次刷新上，必然出现"点哪都卡"。

所以拆成三条链路：

1. `POST /prompts/duplicates/scan`  只**登记任务并立刻返回**，真正计算在
   后台线程里跑，HTTP 不阻塞；
2. `GET  /prompts/duplicates/scan/{id}`  轮询进度（已处理 / 总数）；
3. `GET  /prompts/duplicates`  读**上次的结果**，库没变就不再重算。

结果落 `prompt_dup_scans` 表，带「库指纹」（条数 + 最大 updated_at）；
指纹没变就直接复用，库变了才需要重新扫。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime

from app.models import Prompt, db
from app.services import prompt_dedupe as dedupe

_lock = threading.Lock()
_running: dict[int, threading.Thread] = {}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS prompt_dup_scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL DEFAULT 'running',
    scope TEXT NOT NULL DEFAULT 'all',
    fingerprint TEXT NOT NULL DEFAULT '',
    total INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    group_count INTEGER NOT NULL DEFAULT 0,
    removable INTEGER NOT NULL DEFAULT 0,
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME
)
"""


def ensure_table() -> None:
    db.execute_sql(_SCHEMA)


def library_fingerprint(scope: str = "all") -> str:
    """库指纹：条数 + 最大 updated_at。变了就说明需要重扫。"""
    if scope == "18+":
        sql = ("SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM prompts "
               "WHERE tags LIKE '%18+%'")
        row = db.execute_sql(sql).fetchone()
    else:
        sql = "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM prompts"
        row = db.execute_sql(sql).fetchone()
    return f"{scope}:{row[0]}:{row[1]}"


def _select_rows(scope: str) -> list[dict]:
    q = Prompt.select(
        Prompt.id, Prompt.name, Prompt.prompt, Prompt.tags,
        Prompt.is_favorite, Prompt.is_pinned, Prompt.usage_count,
        Prompt.created_at,
    ).order_by(Prompt.id).dicts()
    rows = list(q)
    if scope == "18+":
        return [r for r in rows if "18+" in (r.get("tags") or "")]
    return rows


def latest_scan(scope: str = "all") -> dict | None:
    ensure_table()
    row = db.execute_sql(
        "SELECT * FROM prompt_dup_scans WHERE status = 'done' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    cols = [c[0] for c in db.execute_sql("SELECT * FROM prompt_dup_scans LIMIT 0").description]
    return dict(zip(cols, row))


def running_scan() -> dict | None:
    ensure_table()
    row = db.execute_sql(
        "SELECT id, status, total, done, created_at FROM prompt_dup_scans "
        "WHERE status = 'running' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    return {"id": row[0], "status": row[1], "total": row[2], "done": row[3],
            "created_at": str(row[4])}


def scan_row(scan_id: int) -> dict | None:
    ensure_table()
    cur = db.execute_sql("SELECT * FROM prompt_dup_scans WHERE id = ?", (scan_id,))
    row = cur.fetchone()
    if not row:
        return None
    cols = [c[0] for c in cur.description]
    return dict(zip(cols, row))


def start_scan(scope: str = "all", force: bool = False) -> dict:
    """登记并启动一次后台查重。已有未完成的任务时直接返回那个。

    `force=False` 且库指纹没变时，不启动新任务，直接标记为复用上次结果。
    """
    ensure_table()
    scope = "18+" if scope == "18+" else "all"

    with _lock:
        busy = running_scan()
        if busy:
            return {"reused": False, "running": True, **busy}

        fingerprint = library_fingerprint(scope)
        prev = latest_scan(scope)
        if not force and prev and prev["fingerprint"] == fingerprint:
            return {"reused": True, "running": False, "scan": _decode(prev)}

        now = datetime.now()
        cur = db.execute_sql(
            "INSERT INTO prompt_dup_scans (status, scope, fingerprint, created_at) "
            "VALUES ('running', ?, ?, ?)", (scope, fingerprint, now))
        scan_id = cur.lastrowid

    thread = threading.Thread(
        target=_run_scan, args=(scan_id, scope), name=f"dup-scan-{scan_id}",
        daemon=True)
    with _lock:
        _running[scan_id] = thread
    thread.start()
    return {"reused": False, "running": True, "id": scan_id, "status": "running",
            "scope": scope, "total": 0, "done": 0}


def _run_scan(scan_id: int, scope: str) -> None:
    try:
        rows = _select_rows(scope)
        total = sum(1 for r in rows if dedupe.is_standard_structured(r.get("prompt")))
        db.execute_sql(
            "UPDATE prompt_dup_scans SET total = ? WHERE id = ?", (total, scan_id))

        groups = dedupe.find_duplicate_groups(rows)
        removable = sum(len(g["dups"]) for g in groups)
        # find_duplicate_groups 内部是一次性算完的，这里把 done 直接置满，
        # 进度只在"计算中"这一档有意义（界面显示"分析 N 条中"）。
        db.execute_sql(
            "UPDATE prompt_dup_scans SET status='done', done=?, group_count=?, "
            "removable=?, result=?, finished_at=? WHERE id=?",
            (total, len(groups), removable,
             json.dumps(groups, ensure_ascii=False), datetime.now(), scan_id))
    except Exception as exc:  # noqa: BLE001 — 后台任务，错误要落库给前端看
        db.execute_sql(
            "UPDATE prompt_dup_scans SET status='failed', error=?, finished_at=? "
            "WHERE id=?", (f"{type(exc).__name__}: {exc}", datetime.now(), scan_id))
    finally:
        with _lock:
            _running.pop(scan_id, None)


def _decode(scan: dict) -> dict:
    groups = json.loads(scan.get("result") or "[]")
    return {
        "id": scan["id"],
        "scope": scan["scope"],
        "status": scan["status"],
        "analyzed": scan["total"],
        "group_count": scan["group_count"],
        "removable": scan["removable"],
        "created_at": str(scan["created_at"]),
        "finished_at": str(scan["finished_at"] or ""),
        "groups": groups,
        "thresholds": {
            "weighted_min": dedupe.DUPLICATE_WEIGHTED_MIN,
            "core_min": dedupe.DUPLICATE_CORE_MIN,
        },
    }

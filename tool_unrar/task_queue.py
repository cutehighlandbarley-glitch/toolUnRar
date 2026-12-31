"""持久化待处理任务、文件级检查点和暂停门，支持显式中断续跑。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from .local_tools import file_snapshot, now_text
from .models import ExtractionResult, ResultStatus
from .path_selection import PathExclusions


class PauseGate:
    """仅在文件边界暂停，不中断正在解压的压缩包。"""

    def __init__(self) -> None:
        self.requested = threading.Event()

    def wait(self, is_cancelled: Callable[[], bool], on_paused: Callable[[], None]) -> bool:
        while self.requested.is_set() and not is_cancelled():
            on_paused()
            time.sleep(0.1)
        return not is_cancelled()


_CHECKPOINT_FORMAT = 2
_PENDING = "pending"


def _counts(value: Mapping[str, object]) -> dict[str, int]:
    """旧版检查点保存完整数组，按需读取，在用户继续任务时再转为逐行保存。"""

    if value.get("format") == _CHECKPOINT_FORMAT:
        return {name: int(value[name]) for name in ("remaining", "completed_count", "succeeded", "failed")}
    completed = value.get("completed", [])
    return {
        "remaining": len(value.get("pending", [])),
        "completed_count": len(completed),
        "succeeded": sum(item["status"] == "success" for item in completed),
        "failed": sum(item["status"] == "failed" for item in completed),
    }


def _output(result: ExtractionResult) -> str:
    return str(result.output_directory or "") if result.output_is_new else ""


class TaskQueueRepository:
    """运行中每次文件完成都写入检查点；重启后不会自动执行文件修改。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with closing(self._connect()) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS task_queue (id TEXT PRIMARY KEY, state TEXT NOT NULL, settings TEXT NOT NULL, checkpoint TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error TEXT NOT NULL DEFAULT '')")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS task_archives (
                       task_id TEXT NOT NULL, position INTEGER NOT NULL, path TEXT NOT NULL,
                       depth INTEGER NOT NULL, status TEXT NOT NULL, fingerprint TEXT NOT NULL DEFAULT '{}',
                       output TEXT NOT NULL DEFAULT '', PRIMARY KEY (task_id, position)
                   ) WITHOUT ROWID"""
            )
            connection.execute("CREATE TABLE IF NOT EXISTS workflow_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL)")
            connection.execute("UPDATE task_queue SET state='interrupted', error='上次运行中断，可继续未完成项目', updated_at=? WHERE state IN ('running', 'preparing', 'paused', 'pausing')", (now_text(),))

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def managed_paths(self) -> Tuple[Path, ...]:
        return tuple(Path(str(self.path) + suffix) for suffix in ("", "-wal", "-shm", "-journal"))

    def add(self, task_id: str, settings: Mapping[str, object]) -> None:
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM task_queue WHERE state IN ('queued','preparing','running','paused','interrupted','pausing')"
            ).fetchone()[0]
            if count >= 100:
                raise ValueError("未结束的队列任务最多 100 个，请先处理已有任务")
            connection.execute("INSERT INTO task_queue VALUES (?, 'queued', ?, '{}', ?, ?, '')", (task_id, json.dumps(dict(settings), ensure_ascii=False), now_text(), now_text()))

    def writer(self, task_id: str) -> "QueueCheckpoint":
        return QueueCheckpoint(self, task_id)

    def get(self, task_id: str, *, include_items: bool = True) -> Dict[str, object]:
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM task_queue WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError("队列任务不存在")
            value = json.loads(row["checkpoint"])
            if include_items and value.get("format") == _CHECKPOINT_FORMAT:
                pending, completed = [], []
                for item in connection.execute(
                    "SELECT * FROM task_archives WHERE task_id=? ORDER BY position", (task_id,),
                ):
                    if item["status"] == _PENDING:
                        pending.append({"path": item["path"], "depth": item["depth"]})
                    else:
                        completed.append({
                            "path": item["path"], "status": item["status"],
                            "fingerprint": json.loads(item["fingerprint"]), "output": item["output"],
                        })
                if len(pending) != value["remaining"] or len(completed) != value["completed_count"]:
                    raise ValueError("任务检查点不完整，请重新扫描目录")
                value = {"initialized": True, "pending": pending, "completed": completed,
                         "generated_count": value["generated_count"]}
            return {**dict(row), "settings": json.loads(row["settings"]), "checkpoint": value}

    def state(self, task_id: str, state: str, error: str = "") -> None:
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("UPDATE task_queue SET state=?, error=?, updated_at=? WHERE id=?", (state, error, now_text(), task_id))

    def record_workflow(self, task_id: str, event: Mapping[str, object]) -> None:
        """保存自动处理步骤的真实结果，刷新和重启后仍可查看。"""

        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("INSERT INTO workflow_events (task_id, kind, message, created_at) VALUES (?, ?, ?, ?)",
                               (task_id, event["kind"], event["message"], now_text()))

    def checkpoint(
        self, task_id: str, pending: Sequence[Tuple[Path, int]], result: Optional[ExtractionResult],
        fingerprint: Optional[Mapping[str, object]], generated_count: int,
    ) -> None:
        """兼容外部调用方传入的完整快照。内置工作台使用逐个文件提交的写入器。"""

        self.writer(task_id).begin(pending, generated_count, result=result, fingerprint=fingerprint)

    def resume_plan(
        self, task_id: str, *, cancelled: Optional[Callable[[], bool]] = None,
        progress: Optional[Callable[[Path, int, int], None]] = None,
    ) -> Optional[Tuple[Tuple[Path, int], ...]]:
        """恢复文件级队列；成功源包内容变化时重新入队，而非只按路径跳过。"""

        record = self.get(task_id)
        checkpoint, settings = record["checkpoint"], record["settings"]
        excluded = PathExclusions(Path(value) for value in settings.get("disabled_target_paths", []))
        if not checkpoint.get("initialized"):
            return None
        pending = [(Path(item["path"]), int(item["depth"])) for item in checkpoint.get("pending", []) if not excluded.contains(Path(item["path"]))]
        keys = {str(path) for path, _ in pending}
        latest = {item["path"]: item for item in checkpoint.get("completed", [])}
        for index, item in enumerate(latest.values(), 1):
            if cancelled and cancelled():
                raise InterruptedError("已停止恢复检查")
            path = Path(item["path"])
            if progress:
                progress(path, index, len(latest))
            if item["status"] != "success" or excluded.contains(path) or not path.is_file() or str(path) in keys:
                continue
            # 删源成功后不做多余的全盘读取。同名文件再次出现时始终视作新的输入。
            if not item["fingerprint"] or file_snapshot(path, cancelled=cancelled) != item["fingerprint"]:
                pending.append((path, 0))
                keys.add(str(path))
        return tuple(pending)

    def overview(self) -> Dict[str, object]:
        with self._lock, closing(self._connect()) as connection:
            rows = connection.execute("SELECT * FROM task_queue ORDER BY created_at DESC, rowid DESC LIMIT 100").fetchall()
            events = connection.execute("SELECT task_id, kind, message, created_at FROM workflow_events ORDER BY id DESC LIMIT 1000").fetchall()
        by_task = {}
        for event in reversed(events):
            by_task.setdefault(event["task_id"], []).append(dict(event))
        items = []
        for row in rows:
            settings, checkpoint = json.loads(row["settings"]), json.loads(row["checkpoint"])
            counts = _counts(checkpoint)
            items.append({
                "id": row["id"], "state": row["state"], "target_paths": settings.get("target_paths", []),
                "created_at": row["created_at"], "updated_at": row["updated_at"], "error": row["error"],
                "remaining": counts["remaining"], "completed": counts["completed_count"],
                "succeeded": counts["succeeded"], "failed": counts["failed"],
            })
            items[-1].update(initialized=bool(checkpoint.get("initialized")), workflow_events=by_task.get(row["id"], [])[-20:])
            excluded = PathExclusions(Path(value) for value in settings.get("disabled_target_paths", []))
            items[-1].update(disabled_target_paths=settings.get("disabled_target_paths", []),
                             active_target_paths=[value for value in settings.get("target_paths", []) if not excluded.contains(Path(value))])
        return {"tasks": items}

    def failed_paths(self, task_id: str) -> Tuple[Path, ...]:
        completed = self.get(task_id)["checkpoint"].get("completed", [])
        return tuple(dict.fromkeys(Path(item["path"]) for item in completed if item["status"] == "failed" and Path(item["path"]).is_file()))


class QueueCheckpoint:
    """逐包提交。入队、出队和计数在同一事务内完成，中途断电不丢失新发现的子包。"""

    def __init__(self, store: TaskQueueRepository, task_id: str) -> None:
        self.store = store
        self.task_id = task_id

    def _header(self, db: sqlite3.Connection) -> dict:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT checkpoint FROM task_queue WHERE id=?", (self.task_id,)).fetchone()
        if row is None:
            raise KeyError("队列任务不存在")
        return json.loads(row[0])

    def _save(self, db: sqlite3.Connection, header: dict) -> None:
        db.execute("UPDATE task_queue SET checkpoint=?, updated_at=? WHERE id=?",
                   (json.dumps(header, ensure_ascii=False), now_text(), self.task_id))

    def _append(self, db: sqlite3.Connection, start: int, items: Iterable[tuple[Path, int]]) -> int:
        rows = db.executemany(
            "INSERT INTO task_archives(task_id, position, path, depth, status) VALUES (?, ?, ?, ?, ?)",
            ((self.task_id, index, str(path), depth, _PENDING) for index, (path, depth) in enumerate(items, start)),
        )
        return rows.rowcount

    def begin(
        self, pending: Iterable[tuple[Path, int]], generated_count: int, *,
        result: Optional[ExtractionResult] = None, fingerprint: Optional[Mapping[str, object]] = None,
    ) -> None:
        """首次保存或显式恢复时写入一次队列，保留旧版已完成记录和深度。"""

        with self.store._lock, closing(self.store._connect()) as db, db:
            old = self._header(db)
            counts = _counts(old)
            done = counts["completed_count"]
            if old.get("format") == _CHECKPOINT_FORMAT:
                db.execute("DELETE FROM task_archives WHERE task_id=? AND position>=?", (self.task_id, done))
            else:
                db.executemany(
                    """INSERT INTO task_archives(task_id, position, path, depth, status, fingerprint, output)
                       VALUES (?, ?, ?, 0, ?, ?, ?)""",
                    ((self.task_id, i, v["path"], v["status"], json.dumps(v.get("fingerprint", {})), v.get("output", ""))
                     for i, v in enumerate(old.get("completed", []))),
                )
            if result is not None and result.status is not ResultStatus.CANCELLED:
                db.execute("INSERT INTO task_archives VALUES (?, ?, ?, 0, ?, ?, ?)",
                           (self.task_id, done, str(result.archive), result.status.value,
                            json.dumps(dict(fingerprint or {})), _output(result)))
                counts["succeeded" if result.status is ResultStatus.SUCCESS else "failed"] += 1
                counts["completed_count"] += 1
            counts["remaining"] = self._append(db, counts["completed_count"], pending)
            self._save(db, {"format": _CHECKPOINT_FORMAT, "initialized": True,
                            "generated_count": generated_count, **counts})

    def advance(
        self, result: ExtractionResult, fingerprint: Optional[Mapping[str, object]],
        discovered: Sequence[tuple[Path, int]], generated_count: int,
    ) -> None:
        if result.status is ResultStatus.CANCELLED:
            return
        with self.store._lock, closing(self.store._connect()) as db, db:
            header = self._header(db)
            if header.get("format") != _CHECKPOINT_FORMAT or header["remaining"] <= 0:
                raise ValueError("任务没有待处理的检查点")
            pos = header["completed_count"]
            changed = db.execute(
                """UPDATE task_archives SET status=?, fingerprint=?, output=?
                   WHERE task_id=? AND position=? AND path=? AND status=?""",
                (result.status.value, json.dumps(dict(fingerprint or {})), _output(result), self.task_id,
                 pos, str(result.archive), _PENDING),
            )
            if changed.rowcount != 1:
                raise ValueError("任务队列顺序发生变化，已停止写入，请核对运行记录")
            if discovered:
                self._append(db, pos + header["remaining"], discovered)
            header["completed_count"] += 1
            header["remaining"] += len(discovered) - 1
            header["succeeded" if result.status is ResultStatus.SUCCESS else "failed"] += 1
            header["generated_count"] = generated_count
            self._save(db, header)

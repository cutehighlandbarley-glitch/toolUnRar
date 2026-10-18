"""持久化待处理任务、文件级检查点和暂停门，支持显式中断续跑。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence, Tuple

from .local_tools import file_snapshot, now_text
from .models import CancellationToken, ExtractionResult, ResultStatus
from .path_selection import PathExclusions


class PauseGate:
    """仅在文件边界暂停，不中断正在解压的压缩包。"""

    def __init__(self) -> None:
        self.requested = threading.Event()

    def wait(self, token: CancellationToken, on_paused) -> bool:
        announced = False
        while self.requested.is_set() and not token.is_cancelled:
            if not announced:
                on_paused()
                announced = True
            time.sleep(0.1)
        return not token.is_cancelled


class TaskQueueRepository:
    """运行中每次文件完成都写入检查点；重启后不会自动执行文件修改。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with closing(self._connect()) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS task_queue (id TEXT PRIMARY KEY, state TEXT NOT NULL, settings TEXT NOT NULL, checkpoint TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error TEXT NOT NULL DEFAULT '')")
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
            count = connection.execute("SELECT COUNT(*) FROM task_queue WHERE state IN ('queued','running','paused','interrupted','pausing')").fetchone()[0]
            if count >= 100:
                raise ValueError("未结束的队列任务最多 100 个，请先处理已有任务")
            connection.execute("INSERT INTO task_queue VALUES (?, 'queued', ?, '{}', ?, ?, '')", (task_id, json.dumps(dict(settings), ensure_ascii=False), now_text(), now_text()))

    def get(self, task_id: str) -> Dict[str, object]:
        with self._lock, closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM task_queue WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError("队列任务不存在")
        return {**dict(row), "settings": json.loads(row["settings"]), "checkpoint": json.loads(row["checkpoint"])}

    def state(self, task_id: str, state: str, error: str = "") -> None:
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("UPDATE task_queue SET state=?, error=?, updated_at=? WHERE id=?", (state, error, now_text(), task_id))

    def record_workflow(self, task_id: str, event: Mapping[str, object]) -> None:
        """保存自动处理步骤的真实结果，刷新和重启后仍可查看。"""

        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("INSERT INTO workflow_events (task_id, kind, message, created_at) VALUES (?, ?, ?, ?)",
                               (task_id, event["kind"], event["message"], now_text()))

    def checkpoint(self, task_id: str, pending: Sequence[Tuple[Path, int]], result: Optional[ExtractionResult], fingerprint: Optional[Mapping[str, object]], generated_count: int) -> None:
        with self._lock, closing(self._connect()) as connection, connection:
            row = connection.execute("SELECT checkpoint FROM task_queue WHERE id=?", (task_id,)).fetchone()
            value = json.loads(row[0])
            completed = value.get("completed", [])
            if result is not None and result.status is not ResultStatus.CANCELLED:
                completed.append({"path": str(result.archive), "status": result.status.value, "fingerprint": dict(fingerprint or {}), "output": str(result.output_directory or "")})
            value = {"initialized": True, "pending": [{"path": str(path), "depth": depth} for path, depth in pending], "completed": completed, "generated_count": generated_count}
            connection.execute("UPDATE task_queue SET checkpoint=?, updated_at=? WHERE id=?", (json.dumps(value, ensure_ascii=False), now_text(), task_id))

    def resume_plan(self, task_id: str) -> Optional[Tuple[Tuple[Path, int], ...]]:
        """恢复文件级队列；成功源包内容变化时重新入队，而非只按路径跳过。"""

        record = self.get(task_id)
        checkpoint, settings = record["checkpoint"], record["settings"]
        excluded = PathExclusions(Path(value) for value in settings.get("disabled_target_paths", []))
        if not checkpoint.get("initialized"):
            return None
        pending = [(Path(item["path"]), int(item["depth"])) for item in checkpoint.get("pending", []) if not excluded.contains(Path(item["path"]))]
        keys = {str(path) for path, _ in pending}
        latest = {item["path"]: item for item in checkpoint.get("completed", [])}
        for item in latest.values():
            path = Path(item["path"])
            if item["status"] != "success" or excluded.contains(path) or not path.is_file() or str(path) in keys:
                continue
            if file_snapshot(path) != item["fingerprint"]:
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
            completed = checkpoint.get("completed", [])
            items.append({"id": row["id"], "state": row["state"], "target_paths": settings.get("target_paths", []), "created_at": row["created_at"], "updated_at": row["updated_at"], "error": row["error"], "remaining": len(checkpoint.get("pending", [])), "completed": len(completed), "succeeded": sum(item["status"] == "success" for item in completed), "failed": sum(item["status"] == "failed" for item in completed)})
            items[-1].update(initialized=bool(checkpoint.get("initialized")), workflow_events=by_task.get(row["id"], [])[-20:])
            excluded = PathExclusions(Path(value) for value in settings.get("disabled_target_paths", []))
            items[-1].update(disabled_target_paths=settings.get("disabled_target_paths", []),
                             active_target_paths=[value for value in settings.get("target_paths", []) if not excluded.contains(Path(value))])
        return {"tasks": items}

    def failed_paths(self, task_id: str) -> Tuple[Path, ...]:
        completed = self.get(task_id)["checkpoint"].get("completed", [])
        return tuple(dict.fromkeys(Path(item["path"]) for item in completed if item["status"] == "failed" and Path(item["path"]).is_file()))

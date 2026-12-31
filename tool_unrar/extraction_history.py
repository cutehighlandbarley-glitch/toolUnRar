"""持久化解压任务与压缩包处理结果。"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, Mapping, Optional, Sequence, Tuple

from .models import BatchSummary, ExtractionResult
from .failure_reasons import classify_failure


MAX_RETURNED_RUNS = 30
MAX_RESULTS_PER_RUN = 500


class ExtractionHistoryError(RuntimeError):
    """解压历史数据库不可用时抛出的异常。"""


@dataclass(frozen=True)
class ExtractionHistoryEntry:
    """一个压缩包在某次任务中的最终处理记录。"""

    record_id: int
    position: int
    archive_path: str
    status: str
    attempts: int
    output_directory: str
    message: str
    deleted_count: int
    completed_at: str

    def to_mapping(self) -> Dict[str, object]:
        return {
            "id": self.record_id,
            "position": self.position,
            "archive_path": self.archive_path,
            "status": self.status,
            "attempts": self.attempts,
            "output_directory": self.output_directory,
            "message": self.message,
            "deleted_count": self.deleted_count,
            "completed_at": self.completed_at,
            "failure_reason": classify_failure(self.message) if self.status == "failed" else None,
        }


@dataclass(frozen=True)
class ExtractionRunRecord:
    """一次批量解压任务及其最近可展示的文件明细。"""

    run_id: str
    status: str
    target_paths: Tuple[str, ...]
    started_at: str
    finished_at: str
    total: int
    succeeded: int
    failed: int
    cancelled: int
    interrupted: bool
    error: str
    scan_warnings: Tuple[str, ...]
    result_count: int
    results_truncated: bool
    results: Tuple[ExtractionHistoryEntry, ...]
    execution_host: str = ""

    def to_mapping(self) -> Dict[str, object]:
        return {
            "run_id": self.run_id,
            "execution_host": self.execution_host,
            "status": self.status,
            "target_paths": list(self.target_paths),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "total": self.total,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "cancelled": self.cancelled,
            "interrupted": self.interrupted,
            "error": self.error,
            "scan_warnings": list(self.scan_warnings),
            "result_count": self.result_count,
            "results_truncated": self.results_truncated,
            "results": [{**item.to_mapping(), "execution_host": self.execution_host} for item in self.results],
        }


def _utc_now() -> str:
    """生成可排序且带时区的 UTC 时间。"""

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _text_list(value: object) -> Tuple[str, ...]:
    """安全读取数据库中的 JSON 文本列表。"""

    try:
        decoded = json.loads(str(value or "[]"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return ()
    if not isinstance(decoded, list):
        return ()
    return tuple(str(item) for item in decoded if isinstance(item, str))


class ExtractionHistory:
    """封装解压历史表结构、任务生命周期和最近记录查询。"""

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path).expanduser().resolve()
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(str(self.database_path), timeout=10)
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法打开解压历史数据库") from error
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def managed_paths(self) -> Tuple[Path, ...]:
        """返回垃圾扫描必须排除的数据库及其辅助文件。"""

        return (
            self.database_path,
            Path(str(self.database_path) + "-wal"),
            Path(str(self.database_path) + "-shm"),
        )

    def failed_archives(self, run_id: str) -> Tuple[Path, ...]:
        """读取完整失败明细，不受网页每次最多显示 500 条的限制。"""

        with self._lock, self._session() as connection:
            run = connection.execute("SELECT execution_host FROM extraction_runs WHERE run_id=?", (run_id,)).fetchone()
            if run is not None and run[0]:
                raise ExtractionHistoryError("远端任务请从远端界面重试，不能作为本机文件执行")
            rows = connection.execute("SELECT archive_path FROM extraction_results WHERE run_id=? AND status='failed' ORDER BY position", (run_id,)).fetchall()
        return tuple(dict.fromkeys(Path(row[0]) for row in rows if Path(row[0]).is_file()))

    def remote_failed_archives(self, run_id: str) -> Tuple[str, Tuple[str, ...]]:
        """返回完整远端失败列表，保持 POSIX 路径，不检查本机文件是否存在。"""

        with self._lock, self._session() as connection:
            run = connection.execute("SELECT execution_host FROM extraction_runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None or not run[0]:
                raise ExtractionHistoryError("没有对应的远端任务记录")
            rows = connection.execute("SELECT archive_path FROM extraction_results WHERE run_id=? AND status='failed' ORDER BY position", (run_id,)).fetchall()
        return str(run[0]), tuple(dict.fromkeys(str(row[0]) for row in rows))

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        """用短连接完成事务，避免 Windows 长时间占用数据库文件。"""

        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        """创建幂等表结构，并标记服务重启前未结束的任务。"""

        try:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self._session() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS extraction_runs (
                        run_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        target_paths_json TEXT NOT NULL DEFAULT '[]',
                        started_at TEXT NOT NULL,
                        finished_at TEXT,
                        total INTEGER NOT NULL DEFAULT 0,
                        succeeded INTEGER NOT NULL DEFAULT 0,
                        failed INTEGER NOT NULL DEFAULT 0,
                        cancelled INTEGER NOT NULL DEFAULT 0,
                        interrupted INTEGER NOT NULL DEFAULT 0,
                        error TEXT NOT NULL DEFAULT '',
                        scan_warnings_json TEXT NOT NULL DEFAULT '[]'
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_extraction_runs_started_at
                    ON extraction_runs (started_at DESC)
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS extraction_results (
                        id INTEGER PRIMARY KEY,
                        run_id TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        archive_path TEXT NOT NULL,
                        status TEXT NOT NULL,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        output_directory TEXT NOT NULL DEFAULT '',
                        message TEXT NOT NULL DEFAULT '',
                        deleted_count INTEGER NOT NULL DEFAULT 0,
                        completed_at TEXT NOT NULL,
                        FOREIGN KEY (run_id)
                            REFERENCES extraction_runs (run_id) ON DELETE CASCADE,
                        UNIQUE (run_id, position)
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_extraction_results_run_position
                    ON extraction_results (run_id, position)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_extraction_results_status
                    ON extraction_results (status, completed_at DESC)
                    """
                )
                columns = {row[1] for row in connection.execute("PRAGMA table_info(extraction_runs)")}
                if "execution_host" not in columns:
                    connection.execute("ALTER TABLE extraction_runs ADD COLUMN execution_host TEXT NOT NULL DEFAULT ''")
                now = _utc_now()
                connection.execute(
                    """
                    UPDATE extraction_runs
                    SET status = 'interrupted',
                        finished_at = COALESCE(finished_at, ?),
                        interrupted = 1,
                        error = CASE
                            WHEN error = '' THEN '服务重启前任务未正常结束'
                            ELSE error
                        END
                    WHERE status IN ('preparing', 'running')
                    """,
                    (now,),
                )
                connection.execute("PRAGMA user_version = 1")
                connection.execute("PRAGMA optimize")
        except (OSError, sqlite3.Error) as error:
            raise ExtractionHistoryError("无法初始化解压历史数据库") from error

    def start_run(self, run_id: str, target_paths: Sequence[Path], execution_host: str = "") -> None:
        """登记一次即将开始的批量解压任务。"""

        targets_json = json.dumps(
            [str(path) if execution_host else str(Path(path)) for path in target_paths],
            ensure_ascii=False,
        )
        try:
            with self._lock, self._session() as connection:
                connection.execute(
                    """
                    INSERT INTO extraction_runs (
                        run_id, status, target_paths_json, started_at, execution_host
                    ) VALUES (?, 'running', ?, ?, ?)
                    """,
                    (run_id, targets_json, _utc_now(), execution_host),
                )
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法创建解压任务记录") from error

    def record_result(
        self,
        run_id: str,
        position: int,
        result: ExtractionResult,
    ) -> None:
        """持久化一个压缩包的最终状态，并更新任务实时统计。"""

        try:
            with self._lock, self._session() as connection:
                # 重写同一位置时只调整前后两种状态，避免每包完成都重新统计整个任务三次。
                position = max(1, int(position))
                connection.execute("BEGIN IMMEDIATE")
                previous = connection.execute(
                    "SELECT status FROM extraction_results WHERE run_id=? AND position=?", (run_id, position),
                ).fetchone()
                old_status = previous["status"] if previous else ""
                changes = tuple(int(result.status.value == name) - int(old_status == name)
                                for name in ("success", "failed", "cancelled"))
                connection.execute(
                    """
                    INSERT INTO extraction_results (
                        run_id, position, archive_path, status, attempts,
                        output_directory, message, deleted_count, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (run_id, position) DO UPDATE SET
                        archive_path = excluded.archive_path,
                        status = excluded.status,
                        attempts = excluded.attempts,
                        output_directory = excluded.output_directory,
                        message = excluded.message,
                        deleted_count = excluded.deleted_count,
                        completed_at = excluded.completed_at
                    """,
                    (
                        run_id,
                        max(1, int(position)),
                        str(result.archive),
                        result.status.value,
                        max(0, int(result.attempts)),
                        str(result.output_directory or ""),
                        result.message,
                        len(result.deleted_sources),
                        _utc_now(),
                    ),
                )
                connection.execute(
                    """
                    UPDATE extraction_runs
                    SET total = MAX(total, ?), succeeded = succeeded + ?, failed = failed + ?, cancelled = cancelled + ?
                    WHERE run_id = ?
                    """,
                    (position, *changes, run_id),
                )
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法保存压缩包处理记录") from error

    def complete_run(self, run_id: str, summary: BatchSummary) -> None:
        """保存任务汇总并结束任务记录。"""

        status = "cancelled" if summary.interrupted else "completed"
        warnings_json = json.dumps(
            list(summary.scan_warnings),
            ensure_ascii=False,
        )
        try:
            with self._lock, self._session() as connection:
                connection.execute(
                    """
                    UPDATE extraction_runs
                    SET status = ?, finished_at = ?, total = ?, succeeded = ?,
                        failed = ?, cancelled = ?, interrupted = ?,
                        scan_warnings_json = ?
                    WHERE run_id = ?
                    """,
                    (
                        status,
                        _utc_now(),
                        summary.total,
                        summary.succeeded,
                        summary.failed,
                        summary.cancelled,
                        int(summary.interrupted),
                        warnings_json,
                        run_id,
                    ),
                )
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法完成解压任务记录") from error

    def fail_run(self, run_id: str, message: str) -> None:
        """把未生成正常汇总的任务标记为失败。"""

        try:
            with self._lock, self._session() as connection:
                connection.execute(
                    """
                    UPDATE extraction_runs
                    SET status = 'error', finished_at = ?, error = ?
                    WHERE run_id = ?
                    """,
                    (_utc_now(), str(message), run_id),
                )
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法保存任务失败记录") from error

    @staticmethod
    def _entry_from_row(row: Mapping[str, object]) -> ExtractionHistoryEntry:
        return ExtractionHistoryEntry(
            record_id=int(row["id"]),
            position=int(row["position"]),
            archive_path=str(row["archive_path"]),
            status=str(row["status"]),
            attempts=int(row["attempts"]),
            output_directory=str(row["output_directory"]),
            message=str(row["message"]),
            deleted_count=int(row["deleted_count"]),
            completed_at=str(row["completed_at"]),
        )

    def run_headers(self, limit: int) -> list[dict]:
        """运行记录列表只读取任务摘要，压缩包明细仍按原方式加载。"""

        try:
            with self._lock, self._session() as connection:
                rows = connection.execute("SELECT * FROM extraction_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (limit,)).fetchall()
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法读取解压任务摘要") from error
        return [{
            "id": row["run_id"], "category": "extract", "label": "远端解压" if row["execution_host"] else "批量解压",
            "state": "failed" if row["status"] == "error" else
                     "warning" if row["status"] == "completed" and row["failed"] else row["status"],
            "started_at": row["started_at"], "finished_at": row["finished_at"],
            "targets": list(_text_list(row["target_paths_json"])),
            "counts": {"总计": row["total"], "成功": row["succeeded"], "失败": row["failed"]},
            "message": row["error"], "execution_host": row["execution_host"],
        } for row in rows]

    def page(
        self, view: str, *, limit: int, offset: int = 0, query: str = "", status: str = "all",
        since: str = "", run_id: str = "",
    ) -> Dict[str, object]:
        """按条件在全部历史中查找，任务摘要和单次明细独立分页。"""

        if view not in ("runs", "files") or not 0 <= offset <= 2**31 - 1 or limit < 1:
            raise ValueError("无效的历史分页参数")
        if len(query) > 256 or "\0" in query:
            raise ValueError("历史搜索词不能超过 256 个字符或包含空字符")
        params = {"query": query.strip().lower(), "status": status, "offset": offset, "run": run_id}
        where = ["1=1"]
        item_search = """(instr(lower(f.archive_path), :query) > 0
                           OR instr(lower(f.output_directory), :query) > 0
                           OR instr(lower(f.message), :query) > 0)"""
        if view == "runs":
            params["limit"] = min(limit, MAX_RETURNED_RUNS)
            table = "extraction_runs r"
            fields = """r.*, (SELECT count(*) FROM extraction_results f WHERE f.run_id=r.run_id) AS result_count"""
            order = "r.started_at DESC, r.rowid DESC"
            filters = {
                "all": "1=1",
                "running": "r.status IN ('preparing','running')",
                "success": "r.status='completed' AND r.failed=0",
                "failed": "(r.failed>0 OR r.status IN ('error','interrupted'))",
                "cancelled": "r.status IN ('cancelled','interrupted')",
            }
            if status not in filters:
                raise ValueError("无效的历史任务状态")
            where.append(filters[status])
            if since:
                try:
                    start = datetime.fromisoformat(since.replace("Z", "+00:00"))
                    if start.tzinfo is None:
                        raise ValueError
                    params["since"] = start.astimezone(timezone.utc).isoformat(timespec="milliseconds")
                except (OverflowError, ValueError) as error:
                    raise ValueError("无效的历史开始时间") from error
                where.append("r.started_at >= :since")
            if params["query"]:
                # 目录列表按 JSON 存放，Windows 路径中的反斜线也要按相同方式匹配。
                params["escaped"] = json.dumps(params["query"], ensure_ascii=False)[1:-1]
                where.append(f"""(instr(lower(r.target_paths_json), :escaped)>0
                                OR instr(lower(r.scan_warnings_json), :escaped)>0
                                OR instr(lower(r.error), :query)>0
                                OR instr(lower(r.execution_host), :query)>0
                                OR EXISTS(SELECT 1 FROM extraction_results f
                                          WHERE f.run_id=r.run_id AND {item_search}))""")
        else:
            if not run_id or len(run_id) > 256:
                raise ValueError("请指定历史任务")
            if status not in ("all", "success", "failed", "cancelled"):
                raise ValueError("无效的文件状态")
            params["limit"] = min(limit, 100)
            table = "extraction_results f JOIN extraction_runs r ON r.run_id=f.run_id"
            fields = "f.*, r.execution_host"
            order = "f.position, f.id"
            where.append("f.run_id = :run")
            if status != "all":
                where.append("f.status = :status")
            if params["query"]:
                where.append(item_search)

        # 查询结构只从上述固定分支选择，搜索文本、状态、编号和页码均通过参数绑定。
        selection = f"FROM {table} WHERE " + " AND ".join(where)
        try:
            with self._lock, self._session() as db:
                db.execute("BEGIN")
                count = db.execute(f"SELECT count(*) {selection}", params).fetchone()[0]
                total = db.execute("SELECT count(*) FROM extraction_runs").fetchone()[0] if view == "runs" else count
                rows = db.execute(
                    f"SELECT {fields} {selection} ORDER BY {order} LIMIT :limit OFFSET :offset", params,
                ).fetchall()
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法读取解压历史记录") from error

        page = {"view": view, "matched": count, "limit": params["limit"], "offset": offset}
        if view == "files":
            return {**page, "run_id": run_id, "results": [
                {**self._entry_from_row(row).to_mapping(), "execution_host": row["execution_host"]} for row in rows
            ]}
        return {**page, "run_count": total, "runs": [
            {
                "run_id": row["run_id"], "status": row["status"], "execution_host": row["execution_host"],
                "started_at": row["started_at"], "finished_at": row["finished_at"] or "",
                "target_paths": list(_text_list(row["target_paths_json"])), "error": row["error"],
                "scan_warnings": list(_text_list(row["scan_warnings_json"])), "total": row["total"],
                "succeeded": row["succeeded"], "failed": row["failed"], "cancelled": row["cancelled"],
                "result_count": row["result_count"], "interrupted": bool(row["interrupted"]),
            } for row in rows
        ]}

    def recent_runs(self, limit: int = 12) -> Tuple[ExtractionRunRecord, ...]:
        """读取最近任务及其文件结果，数据库中的完整记录不会被删除。"""

        safe_limit = max(1, min(int(limit), MAX_RETURNED_RUNS))
        try:
            with self._lock, self._session() as connection:
                run_rows = connection.execute(
                    """
                    SELECT runs.*,
                           (
                               SELECT COUNT(*) FROM extraction_results results
                               WHERE results.run_id = runs.run_id
                           ) AS result_count
                    FROM extraction_runs runs
                    ORDER BY runs.started_at DESC, runs.rowid DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
                records = []
                for row in run_rows:
                    result_rows = connection.execute(
                        """
                        SELECT id, position, archive_path, status, attempts,
                               output_directory, message, deleted_count,
                               completed_at
                        FROM extraction_results
                        WHERE run_id = ?
                        ORDER BY position ASC, id ASC
                        LIMIT ?
                        """,
                        (str(row["run_id"]), MAX_RESULTS_PER_RUN),
                    ).fetchall()
                    result_count = int(row["result_count"])
                    records.append(
                        ExtractionRunRecord(
                            run_id=str(row["run_id"]),
                            execution_host=str(row["execution_host"]),
                            status=str(row["status"]),
                            target_paths=_text_list(row["target_paths_json"]),
                            started_at=str(row["started_at"]),
                            finished_at=str(row["finished_at"] or ""),
                            total=int(row["total"]),
                            succeeded=int(row["succeeded"]),
                            failed=int(row["failed"]),
                            cancelled=int(row["cancelled"]),
                            interrupted=bool(row["interrupted"]),
                            error=str(row["error"]),
                            scan_warnings=_text_list(row["scan_warnings_json"]),
                            result_count=result_count,
                            results_truncated=result_count > len(result_rows),
                            results=tuple(
                                self._entry_from_row(item) for item in result_rows
                            ),
                        )
                    )
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法读取解压历史记录") from error
        return tuple(records)

    def run_count(self) -> int:
        """返回数据库中永久保留的任务总数。"""

        try:
            with self._lock, self._session() as connection:
                row = connection.execute(
                    "SELECT COUNT(*) AS count FROM extraction_runs"
                ).fetchone()
        except sqlite3.Error as error:
            raise ExtractionHistoryError("无法统计解压历史记录") from error
        return int(row["count"]) if row is not None else 0

    def to_mapping(self, limit: int = 12) -> Dict[str, object]:
        """生成网页历史面板使用的安全数据快照。"""

        runs = self.recent_runs(limit)
        return {
            "database_file": self.database_path.name,
            "run_count": self.run_count(),
            "displayed_run_count": len(runs),
            "runs": [run.to_mapping() for run in runs],
            "max_results_per_run": MAX_RESULTS_PER_RUN,
        }

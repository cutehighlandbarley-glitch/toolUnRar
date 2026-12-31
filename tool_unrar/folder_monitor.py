"""提供持久化文件夹监控、稳定性判断和可选自动解压编排。"""

from __future__ import annotations

import os
import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

from .settings_file import SettingsFile, SettingsSection
from .models import AppSettings, CancellationToken
from .scanner import ArchiveScanner, ArchiveScanProgress
from .path_selection import PathExclusions, plain_path
from .managed_paths import scan_exclusions
from .download_readiness import DownloadReadiness, inspect_download
from .progress import report_progress
from .run_records import RunRecords


MIN_MONITOR_INTERVAL_SECONDS = 5
MAX_MONITOR_INTERVAL_SECONDS = 3600
DEFAULT_MONITOR_INTERVAL_SECONDS = 30
MONITOR_STABLE_SECONDS = 10
MAX_MONITOR_CANDIDATES = 5000
MAX_MONITOR_BATCH = 50
MAX_MONITOR_RETURNED_ITEMS = 100
MAX_MONITOR_RETURNED_EVENTS = 80


class FolderMonitorError(RuntimeError):
    """监控设置、数据库或文件状态不满足要求时抛出的异常。"""


@dataclass(frozen=True)
class FolderMonitorSettings:
    """保存文件夹监控的持久化开关和轮询间隔。"""

    enabled: bool = False
    auto_extract: bool = False
    interval_seconds: int = DEFAULT_MONITOR_INTERVAL_SECONDS

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, Any],
        defaults: Optional["FolderMonitorSettings"] = None,
    ) -> "FolderMonitorSettings":
        """解析网页设置，并拒绝容易误填的宽松类型。"""

        base = defaults or cls()
        enabled = data.get("enabled", base.enabled)
        auto_extract = data.get("auto_extract", base.auto_extract)
        interval = data.get("interval_seconds", base.interval_seconds)
        if not isinstance(enabled, bool) or not isinstance(auto_extract, bool):
            raise FolderMonitorError("监控开关必须是布尔值")
        if isinstance(interval, bool):
            raise FolderMonitorError("监控间隔必须是整数")
        try:
            interval_seconds = int(interval)
        except (TypeError, ValueError) as error:
            raise FolderMonitorError("监控间隔必须是整数") from error
        if not MIN_MONITOR_INTERVAL_SECONDS <= interval_seconds <= MAX_MONITOR_INTERVAL_SECONDS:
            raise FolderMonitorError(
                "监控间隔必须在 {0} 到 {1} 秒之间".format(
                    MIN_MONITOR_INTERVAL_SECONDS,
                    MAX_MONITOR_INTERVAL_SECONDS,
                )
            )
        return cls(enabled, auto_extract, interval_seconds)

    def to_mapping(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "auto_extract": self.auto_extract,
            "interval_seconds": self.interval_seconds,
            "stable_seconds": MONITOR_STABLE_SECONDS,
        }


def _utc_now(timestamp: Optional[float] = None) -> str:
    """把时间戳转换成便于 SQLite 排序和网页显示的 UTC 文本。"""

    moment = time.time() if timestamp is None else timestamp
    return datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec="seconds")


def _path_key(path: Path) -> str:
    """生成适合当前平台比较的绝对路径键。"""

    return os.path.normcase(str(Path(path).resolve(strict=False)))


class FolderMonitorRepository:
    """封装监控设置、候选文件和事件日志的 SQLite 持久化。"""

    def __init__(self, database_path: Path, settings: Optional[SettingsSection] = None) -> None:
        self.database_path = Path(database_path).expanduser().resolve()
        self._settings = settings or SettingsFile(self.database_path.parent / "config.json").section("monitor")
        self._initialize()

    def use_settings(self, settings: SettingsSection) -> None:
        if settings.read_optional() is None:
            settings.initialize(self.load_settings().to_mapping())
        self._settings = settings

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(str(self.database_path), timeout=10)
        except sqlite3.Error as error:
            raise FolderMonitorError("无法打开文件夹监控数据库") from error
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        """使用短事务，避免 Windows 长时间占用数据库文件。"""

        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        """创建监控表结构和实际查询使用的索引。"""

        try:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            with self._session() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS monitor_settings (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        enabled INTEGER NOT NULL DEFAULT 0,
                        auto_extract INTEGER NOT NULL DEFAULT 0,
                        interval_seconds INTEGER NOT NULL DEFAULT 30,
                        last_scan_at TEXT NOT NULL DEFAULT '',
                        last_error TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO monitor_settings (
                        id, enabled, auto_extract, interval_seconds, updated_at
                    ) VALUES (1, 0, 0, 30, ?)
                    """,
                    (_utc_now(),),
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS monitor_roots (
                        path_key TEXT PRIMARY KEY,
                        root_path TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS monitor_candidates (
                        id INTEGER PRIMARY KEY,
                        path_key TEXT NOT NULL UNIQUE,
                        archive_path TEXT NOT NULL,
                        root_key TEXT NOT NULL,
                        root_path TEXT NOT NULL,
                        file_size INTEGER NOT NULL,
                        mtime_ns INTEGER NOT NULL,
                        state TEXT NOT NULL,
                        first_seen_ts REAL NOT NULL,
                        last_seen_ts REAL NOT NULL,
                        detected_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        task_id TEXT NOT NULL DEFAULT '',
                        message TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_monitor_candidates_state
                    ON monitor_candidates (state, updated_at DESC)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_monitor_candidates_root
                    ON monitor_candidates (root_key, state)
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS monitor_events (
                        id INTEGER PRIMARY KEY,
                        event_type TEXT NOT NULL,
                        archive_path TEXT NOT NULL DEFAULT '',
                        message TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_monitor_events_created_at
                    ON monitor_events (created_at DESC, id DESC)
                    """
                )
                connection.execute("PRAGMA user_version = 1")
                columns = {row[1] for row in connection.execute("PRAGMA table_info(monitor_candidates)")}
                if "group_fingerprint" not in columns:
                    connection.execute("ALTER TABLE monitor_candidates ADD COLUMN group_fingerprint TEXT NOT NULL DEFAULT ''")
                connection.execute("CREATE TABLE IF NOT EXISTS download_notifications (notification_key TEXT PRIMARY KEY, source TEXT NOT NULL, download_id TEXT NOT NULL, archive_path TEXT NOT NULL, created_at TEXT NOT NULL)")
                connection.execute("PRAGMA optimize")
        except sqlite3.Error as error:
            raise FolderMonitorError("无法初始化文件夹监控数据库") from error

    def load_settings(self) -> FolderMonitorSettings:
        """读取集中设置，兼容旧数据库的监控开关。"""

        try:
            data = self._settings.read()
            if data:
                return FolderMonitorSettings.from_mapping(data)
            with self._session() as connection:
                row = connection.execute(
                    """
                    SELECT enabled, auto_extract, interval_seconds
                    FROM monitor_settings WHERE id = 1
                    """
                ).fetchone()
        except (OSError, ValueError, sqlite3.Error) as error:
            raise FolderMonitorError("无法读取文件夹监控设置") from error
        if row is None:
            return FolderMonitorSettings()
        return FolderMonitorSettings(
            enabled=bool(row["enabled"]),
            auto_extract=bool(row["auto_extract"]),
            interval_seconds=int(row["interval_seconds"]),
        )

    def managed_paths(self) -> Tuple[Path, ...]:
        """返回垃圾扫描和监控自身必须排除的数据库文件。"""

        return (
            self.database_path,
            Path(str(self.database_path) + "-wal"),
            Path(str(self.database_path) + "-shm"),
        )

    def save_settings(self, settings: FolderMonitorSettings) -> None:
        """保存监控设置，不重置已建立的文件基线。"""

        try:
            self._settings.write(settings.to_mapping())
        except (OSError, ValueError) as error:
            raise FolderMonitorError("无法保存文件夹监控设置") from error

    def apply_scan(
        self,
        roots: Sequence[Path],
        files: Sequence[Tuple[Path, Path, int, int]],
        warnings: Sequence[str],
        now: float,
        readiness: Optional[Mapping[str, DownloadReadiness]] = None,
    ) -> Dict[str, int]:
        """在单个事务中合并扫描结果，并把稳定文件转为待处理。"""

        now_text = _utc_now(now)
        root_values = [(_path_key(root), str(root)) for root in roots]
        seen_keys = {_path_key(path) for path, _, _, _ in files}
        baseline_count = 0
        pending_count = 0
        changed_count = 0
        try:
            with self._session() as connection:
                known_root_keys = {
                    str(row["path_key"])
                    for row in connection.execute(
                        "SELECT path_key FROM monitor_roots"
                    ).fetchall()
                }
                new_root_keys = {
                    root_key
                    for root_key, _ in root_values
                    if root_key not in known_root_keys
                }
                for root_key, root_path in root_values:
                    connection.execute(
                        """
                        INSERT INTO monitor_roots (
                            path_key, root_path, created_at, last_seen_at
                        ) VALUES (?, ?, ?, ?)
                        ON CONFLICT(path_key) DO UPDATE SET
                            root_path = excluded.root_path,
                            last_seen_at = excluded.last_seen_at
                        """,
                        (root_key, root_path, now_text, now_text),
                    )

                for archive_path, root_path, file_size, mtime_ns in files:
                    path_key = _path_key(archive_path)
                    root_key = _path_key(root_path)
                    group = (readiness or {}).get(path_key, DownloadReadiness(""))
                    row = connection.execute(
                        """
                        SELECT id, file_size, mtime_ns, state, first_seen_ts, group_fingerprint
                        FROM monitor_candidates WHERE path_key = ?
                        """,
                        (path_key,),
                    ).fetchone()
                    if row is None:
                        state = "baseline" if root_key in new_root_keys else "observing"
                        message = (
                            "首次监控时已存在，已加入基线"
                            if state == "baseline"
                            else "发现新压缩包，正在确认文件稳定"
                        )
                        connection.execute(
                            """
                            INSERT INTO monitor_candidates (
                                path_key, archive_path, root_key, root_path,
                                file_size, mtime_ns, state, first_seen_ts,
                                last_seen_ts, detected_at, updated_at, message
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                path_key,
                                str(archive_path),
                                root_key,
                                str(root_path),
                                int(file_size),
                                int(mtime_ns),
                                state,
                                now,
                                now,
                                now_text,
                                now_text,
                                message,
                            ),
                        )
                        if state == "baseline":
                            baseline_count += 1
                        else:
                            changed_count += 1
                            self._insert_event(
                                connection,
                                "detected",
                                archive_path,
                                message,
                                now_text,
                            )
                        connection.execute("UPDATE monitor_candidates SET group_fingerprint=? WHERE path_key=?", (group.fingerprint, path_key))
                        continue

                    same_fingerprint = (
                        int(row["file_size"]) == int(file_size)
                        and int(row["mtime_ns"]) == int(mtime_ns)
                        and str(row["group_fingerprint"]) == group.fingerprint
                    )
                    state = str(row["state"])
                    if not same_fingerprint or state in ("missing", "inactive"):
                        message = group.blocked or "压缩包或分卷发生变化，正在重新确认整组稳定"
                        connection.execute(
                            """
                            UPDATE monitor_candidates
                            SET archive_path = ?, root_key = ?, root_path = ?,
                                file_size = ?, mtime_ns = ?, state = 'observing',
                                first_seen_ts = ?, last_seen_ts = ?,
                                detected_at = ?, updated_at = ?, task_id = '',
                                message = ?
                            WHERE id = ?
                            """,
                            (
                                str(archive_path),
                                root_key,
                                str(root_path),
                                int(file_size),
                                int(mtime_ns),
                                now,
                                now,
                                now_text,
                                now_text,
                                message,
                                int(row["id"]),
                            ),
                        )
                        changed_count += 1
                        connection.execute("UPDATE monitor_candidates SET group_fingerprint=? WHERE id=?", (group.fingerprint, int(row["id"])))
                        self._insert_event(
                            connection,
                            "changed",
                            archive_path,
                            message,
                            now_text,
                        )
                    elif state == "observing" and (
                        now - float(row["first_seen_ts"])
                    ) >= MONITOR_STABLE_SECONDS and not group.blocked:
                        message = "文件已稳定，可以处理"
                        connection.execute(
                            """
                            UPDATE monitor_candidates
                            SET archive_path = ?, root_key = ?, root_path = ?,
                                state = 'pending', last_seen_ts = ?,
                                updated_at = ?, message = ?
                            WHERE id = ?
                            """,
                            (
                                str(archive_path),
                                root_key,
                                str(root_path),
                                now,
                                now_text,
                                message,
                                int(row["id"]),
                            ),
                        )
                        pending_count += 1
                        self._insert_event(
                            connection,
                            "ready",
                            archive_path,
                            message,
                            now_text,
                        )
                    else:
                        if group.blocked and state in ("observing", "pending"):
                            connection.execute("UPDATE monitor_candidates SET state='observing', first_seen_ts=?, message=? WHERE id=?", (now, group.blocked, int(row["id"])))
                        connection.execute(
                            """
                            UPDATE monitor_candidates
                            SET archive_path = ?, root_key = ?, root_path = ?,
                                last_seen_ts = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                str(archive_path),
                                root_key,
                                str(root_path),
                                now,
                                now_text,
                                int(row["id"]),
                            ),
                        )

                active_root_keys = [root_key for root_key, _ in root_values]
                if active_root_keys:
                    placeholders = ",".join("?" for _ in active_root_keys)
                    rows = connection.execute(
                        """
                        SELECT id, path_key, archive_path, state
                        FROM monitor_candidates
                        WHERE root_key IN ({0})
                          AND state IN ('baseline', 'observing', 'pending', 'ignored')
                        """.format(placeholders),
                        tuple(active_root_keys),
                    ).fetchall()
                    for row in rows:
                        if str(row["path_key"]) in seen_keys:
                            continue
                        connection.execute(
                            """
                            UPDATE monitor_candidates
                            SET state = 'missing', updated_at = ?,
                                message = '文件已不在监控目录中'
                            WHERE id = ?
                            """,
                            (now_text, int(row["id"])),
                        )
                    inactive_placeholders = ",".join("?" for _ in active_root_keys)
                    connection.execute(
                        """
                        UPDATE monitor_candidates
                        SET state = 'inactive', updated_at = ?,
                            message = '所属文件夹已从监控列表移除'
                        WHERE root_key NOT IN ({0})
                          AND state IN ('observing', 'pending')
                        """.format(inactive_placeholders),
                        (now_text, *active_root_keys),
                    )
                else:
                    connection.execute(
                        """
                        UPDATE monitor_candidates
                        SET state = 'inactive', updated_at = ?,
                            message = '当前没有有效的监控文件夹'
                        WHERE state IN ('observing', 'pending')
                        """,
                        (now_text,),
                    )

                last_error = "；".join(str(item) for item in warnings[:5])
                connection.execute(
                    """
                    UPDATE monitor_settings
                    SET last_scan_at = ?, last_error = ? WHERE id = 1
                    """,
                    (now_text, last_error),
                )
                self._prune(connection)
        except sqlite3.Error as error:
            raise FolderMonitorError("无法保存文件夹监控结果") from error
        return {
            "baseline_count": baseline_count,
            "pending_count": pending_count,
            "changed_count": changed_count,
        }

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        event_type: str,
        archive_path: Optional[Path],
        message: str,
        created_at: Optional[str] = None,
    ) -> None:
        """在当前事务中写入监控事件。"""

        connection.execute(
            """
            INSERT INTO monitor_events (
                event_type, archive_path, message, created_at
            ) VALUES (?, ?, ?, ?)
            """,
            (
                event_type,
                str(archive_path) if archive_path is not None else "",
                str(message),
                created_at or _utc_now(),
            ),
        )

    @staticmethod
    def _prune(connection: sqlite3.Connection) -> None:
        """限制长期运行时的事件和失效候选数量。"""

        connection.execute(
            """
            DELETE FROM monitor_events
            WHERE id NOT IN (
                SELECT id FROM monitor_events ORDER BY id DESC LIMIT 2000
            )
            """
        )
        connection.execute(
            """
            DELETE FROM monitor_candidates
            WHERE state = 'missing' AND id NOT IN (
                SELECT id FROM monitor_candidates
                WHERE state = 'missing' ORDER BY id DESC LIMIT 1000
            )
            """
        )

    def set_scan_error(self, message: str) -> None:
        """记录后台扫描异常，便于网页发现监控未正常运行。"""

        try:
            with self._session() as connection:
                connection.execute(
                    "UPDATE monitor_settings SET last_error = ? WHERE id = 1",
                    (str(message),),
                )
                self._insert_event(connection, "error", None, str(message))
        except sqlite3.Error as error:
            raise FolderMonitorError("无法记录监控异常") from error

    def pending_items(self, limit: int = MAX_MONITOR_BATCH) -> Tuple[Dict[str, Any], ...]:
        """读取等待自动或手动解压的稳定候选。"""

        safe_limit = max(1, min(int(limit), MAX_MONITOR_BATCH))
        return self._items_for_query(
            "WHERE state = 'pending' ORDER BY id ASC LIMIT ?",
            (safe_limit,),
        )

    def group_fingerprint(self, item_id: int) -> str:
        with self._session() as connection:
            row = connection.execute("SELECT group_fingerprint FROM monitor_candidates WHERE id=?", (item_id,)).fetchone()
        return str(row[0]) if row else ""

    def already_notified(self, source: str, download_id: str, archive: Path) -> bool:
        """源包成功删除后，重复回调仍可得到幂等的确认。"""

        with self._session() as connection:
            return connection.execute("SELECT 1 FROM download_notifications WHERE source=? AND download_id=? AND archive_path=? LIMIT 1", (source, download_id, str(archive))).fetchone() is not None

    def register_completion(self, files, source: str, download_id: str, now: float) -> int:
        """回调只登记待观察版本；不覆盖用户忽略状态，也不直接执行解压。"""

        accepted = 0
        with self._session() as connection:
            for archive, root, size, mtime_ns, group in files:
                key = _path_key(archive)
                notification = hashlib.sha256(json.dumps([source, download_id, key, group], ensure_ascii=False).encode()).hexdigest()
                inserted = connection.execute("INSERT OR IGNORE INTO download_notifications VALUES (?,?,?,?,?)",
                    (notification, source, download_id, str(archive), _utc_now(now)))
                if not inserted.rowcount:
                    continue
                row = connection.execute("SELECT id,group_fingerprint,state FROM monitor_candidates WHERE path_key=?", (key,)).fetchone()
                if row and row["group_fingerprint"] == group and row["state"] in ("observing", "pending", "queued", "ignored"):
                    continue
                values = (str(archive), _path_key(root), str(root), size, mtime_ns, now, now, _utc_now(now), _utc_now(now),
                          "已收到下载完成回调，等待整组文件稳定", group)
                if row:
                    connection.execute("UPDATE monitor_candidates SET archive_path=?,root_key=?,root_path=?,file_size=?,mtime_ns=?,first_seen_ts=?,last_seen_ts=?,detected_at=?,updated_at=?,message=?,group_fingerprint=?,state='observing',task_id='' WHERE id=?", (*values, row["id"]))
                else:
                    connection.execute("INSERT INTO monitor_candidates (archive_path,root_key,root_path,file_size,mtime_ns,first_seen_ts,last_seen_ts,detected_at,updated_at,message,group_fingerprint,path_key,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'observing')", (*values, key))
                accepted += 1
                self._insert_event(connection, "download_completed", archive, "收到 {0} 下载完成回调，等待稳定后入队".format(source), _utc_now(now))
            connection.execute("DELETE FROM download_notifications WHERE notification_key NOT IN (SELECT notification_key FROM download_notifications ORDER BY rowid DESC LIMIT 10000)")
        return accepted

    def selected_items(self, item_ids: Sequence[int]) -> Tuple[Dict[str, Any], ...]:
        """只按数据库项目编号读取候选，不接受客户端文件路径。"""

        normalized = list(dict.fromkeys(int(item_id) for item_id in item_ids))
        if not normalized or len(normalized) > MAX_MONITOR_BATCH:
            raise FolderMonitorError(
                "每次需要选择 1 到 {0} 个监控项目".format(MAX_MONITOR_BATCH)
            )
        placeholders = ",".join("?" for _ in normalized)
        items = self._items_for_query(
            "WHERE id IN ({0}) ORDER BY id ASC".format(placeholders),
            tuple(normalized),
        )
        if len(items) != len(normalized):
            raise FolderMonitorError("部分监控项目已失效，请刷新后重试")
        return items

    def _items_for_query(
        self,
        suffix: str,
        parameters: Sequence[Any],
    ) -> Tuple[Dict[str, Any], ...]:
        """执行固定字段候选查询并生成内部字典。"""

        try:
            with self._session() as connection:
                rows = connection.execute(
                    """
                    SELECT id, archive_path, root_path, file_size, mtime_ns,
                           state, detected_at, updated_at, task_id, message
                    FROM monitor_candidates {0}
                    """.format(suffix),
                    tuple(parameters),
                ).fetchall()
        except sqlite3.Error as error:
            raise FolderMonitorError("无法读取文件夹监控候选") from error
        return tuple(self._row_to_item(row) for row in rows)

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> Dict[str, Any]:
        """把候选数据库记录转换为可复核的内部字典。"""

        return {
            "id": int(row["id"]),
            "archive_path": str(row["archive_path"]),
            "root_path": str(row["root_path"]),
            "file_size": int(row["file_size"]),
            "mtime_ns": int(row["mtime_ns"]),
            "state": str(row["state"]),
            "detected_at": str(row["detected_at"]),
            "updated_at": str(row["updated_at"]),
            "task_id": str(row["task_id"]),
            "message": str(row["message"]),
        }

    def mark_queued(self, item_ids: Sequence[int], task_id: str) -> None:
        """把已交给解压控制器的项目关联到任务编号。"""

        ids = tuple(int(item_id) for item_id in item_ids)
        now = _utc_now()
        try:
            with self._session() as connection:
                for item_id in ids:
                    row = connection.execute(
                        "SELECT archive_path FROM monitor_candidates WHERE id = ?",
                        (item_id,),
                    ).fetchone()
                    if row is None:
                        continue
                    connection.execute(
                        """
                        UPDATE monitor_candidates
                        SET state = 'queued', task_id = ?, updated_at = ?,
                            message = '已交给解压任务处理'
                        WHERE id = ?
                        """,
                        (str(task_id), now, item_id),
                    )
                    self._insert_event(
                        connection,
                        "queued",
                        Path(str(row["archive_path"])),
                        "已交给解压任务 {0}".format(task_id[:8]),
                        now,
                    )
        except sqlite3.Error as error:
            raise FolderMonitorError("无法更新监控项目状态") from error

    def mark_ignored(self, item_ids: Sequence[int]) -> None:
        """忽略当前文件指纹，文件内容变化后仍会重新进入观察。"""

        ids = tuple(int(item_id) for item_id in item_ids)
        now = _utc_now()
        try:
            with self._session() as connection:
                for item_id in ids:
                    row = connection.execute(
                        "SELECT archive_path FROM monitor_candidates WHERE id = ?",
                        (item_id,),
                    ).fetchone()
                    if row is None:
                        continue
                    connection.execute(
                        """
                        UPDATE monitor_candidates
                        SET state = 'ignored', task_id = '', updated_at = ?,
                            message = '已忽略当前版本；内容变化后会再次提醒'
                        WHERE id = ?
                        """,
                        (now, item_id),
                    )
                    self._insert_event(
                        connection,
                        "ignored",
                        Path(str(row["archive_path"])),
                        "已忽略当前文件版本",
                        now,
                    )
        except sqlite3.Error as error:
            raise FolderMonitorError("无法忽略监控项目") from error

    def record_deferred(self, message: str) -> None:
        """记录因为已有任务或运行条件不足而暂缓处理。"""

        try:
            with self._session() as connection:
                self._insert_event(connection, "deferred", None, str(message))
        except sqlite3.Error as error:
            raise FolderMonitorError("无法记录监控暂缓事件") from error

    def status_mapping(self, target_paths: Sequence[Path]) -> Dict[str, Any]:
        """生成网页所需的设置、统计、候选和最近事件。"""

        settings = self.load_settings()
        try:
            with self._session() as connection:
                meta = connection.execute(
                    """
                    SELECT last_scan_at, last_error
                    FROM monitor_settings WHERE id = 1
                    """
                ).fetchone()
                counts = {
                    str(row["state"]): int(row["amount"])
                    for row in connection.execute(
                        """
                        SELECT state, COUNT(*) AS amount
                        FROM monitor_candidates GROUP BY state
                        """
                    ).fetchall()
                }
                rows = connection.execute(
                    """
                    SELECT id, archive_path, root_path, file_size, mtime_ns,
                           state, detected_at, updated_at, task_id, message
                    FROM monitor_candidates
                    WHERE state != 'baseline'
                    ORDER BY id DESC LIMIT ?
                    """,
                    (MAX_MONITOR_RETURNED_ITEMS,),
                ).fetchall()
                event_rows = connection.execute(
                    """
                    SELECT id, event_type, archive_path, message, created_at
                    FROM monitor_events ORDER BY id DESC LIMIT ?
                    """,
                    (MAX_MONITOR_RETURNED_EVENTS,),
                ).fetchall()
        except sqlite3.Error as error:
            raise FolderMonitorError("无法读取文件夹监控状态") from error
        candidates = []
        for row in rows:
            item = self._row_to_item(row)
            item["modified_at"] = datetime.fromtimestamp(
                item["mtime_ns"] / 1_000_000_000,
                timezone.utc,
            ).isoformat(timespec="seconds")
            item["actionable"] = item["state"] in ("pending", "ignored", "queued")
            candidates.append(item)
        events = [
            {
                "id": int(row["id"]),
                "event_type": str(row["event_type"]),
                "archive_path": str(row["archive_path"]),
                "message": str(row["message"]),
                "created_at": str(row["created_at"]),
            }
            for row in event_rows
        ]
        payload = settings.to_mapping()
        payload.update(
            {
                "database_file": self.database_path.name,
                "target_paths": [str(path) for path in target_paths],
                "target_count": len(target_paths),
                "last_scan_at": str(meta["last_scan_at"] if meta else ""),
                "last_error": str(meta["last_error"] if meta else ""),
                "pending_count": counts.get("pending", 0),
                "observing_count": counts.get("observing", 0),
                "queued_count": counts.get("queued", 0),
                "ignored_count": counts.get("ignored", 0),
                "baseline_count": counts.get("baseline", 0),
                "candidates": candidates,
                "events": events,
            }
        )
        return payload


StartArchives = Callable[[Sequence[Path]], str]
SettingsProvider = Callable[[], AppSettings]
Clock = Callable[[], float]


class FolderMonitorService:
    """定时扫描配置目录，并在文件稳定后提醒或提交解压。"""

    def __init__(
        self,
        repository: FolderMonitorRepository,
        settings_provider: SettingsProvider,
        start_archives: StartArchives,
        scanner: Optional[ArchiveScanner] = None,
        clock: Clock = time.time,
        start_worker: bool = True,
        managed_paths: Sequence[Path] = (),
        run_records: Optional[RunRecords] = None,
        managed_provider: Callable[[], Sequence[Path]] = tuple,
    ) -> None:
        self._repository = repository
        self._settings_provider = settings_provider
        self._start_archives = start_archives
        self._scanner = scanner or ArchiveScanner()
        self._clock = clock
        self._run_records = run_records
        self._managed_paths = (*repository.managed_paths(), *managed_paths)
        self._managed_provider = managed_provider
        self._cancellation = CancellationToken()
        self._scan_lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if start_worker:
            self.start()

    def start(self) -> None:
        """应用装配完成后再启动监控，保证首个任务也能执行后处理流程。"""

        if self._thread is None:
            self._thread = threading.Thread(
                target=self._worker,
                name="tool-unrar-folder-monitor",
                daemon=True,
            )
            self._thread.start()

    def _worker(self) -> None:
        """后台线程只在启用时扫描，关闭服务时可立即唤醒退出。"""

        while not self._closed.is_set():
            try:
                settings = self._repository.load_settings()
                if settings.enabled:
                    self.scan_now(allow_auto_extract=True)
                timeout = settings.interval_seconds if settings.enabled else 3600
            except Exception as error:
                timeout = DEFAULT_MONITOR_INTERVAL_SECONDS
                try:
                    self._repository.set_scan_error(str(error))
                except FolderMonitorError:
                    pass
            self._wake.wait(timeout)
            self._wake.clear()

    def get_status(self) -> Dict[str, Any]:
        """读取状态，不触发磁盘扫描。"""

        settings = self._settings_provider()
        roots = tuple(path for path in settings.scan_targets if path.is_dir())
        return self._repository.status_mapping(roots)

    def save_settings(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """保存设置并唤醒后台线程立即应用。"""

        current = self._repository.load_settings()
        settings = FolderMonitorSettings.from_mapping(data, current)
        self._repository.save_settings(settings)
        self._wake.set()
        payload = self.get_status()
        payload["message"] = "文件夹监控设置已保存"
        return payload

    def _excluded(self, settings: AppSettings) -> PathExclusions:
        managed = (*self._managed_paths, *self._managed_provider(), settings.password_file)
        return PathExclusions(scan_exclusions(
            settings.scan_targets, settings.disabled_target_paths, managed, settings.follow_symlinks,
        ))

    def scan_now(self, allow_auto_extract: bool = False) -> Dict[str, Any]:
        """立即扫描一次；同一时刻只允许一个扫描过程。"""

        if not self._scan_lock.acquire(blocking=False):
            raise FolderMonitorError("文件夹监控正在扫描，请稍后重试")
        try:
            settings = self._settings_provider()
            excluded = self._excluded(settings)
            roots: List[Path] = []
            files_by_key: Dict[str, Tuple[Path, Path, int, int]] = {}
            readiness = {}
            directory_cache = {}
            warnings: List[str] = []

            def show_scan(update):
                report_progress(update.stage, update.files, path=update.path,
                                detail="已发现 {0} 个压缩包".format(update.archives), unit="个文件")

            for target in settings.scan_targets:
                path = Path(target)
                progress = ArchiveScanProgress(show_scan, "扫描监控目录")
                progress.visit(path)
                if path.is_file():
                    warnings.append("监控只使用文件夹，已忽略单个文件：{0}".format(path))
                    continue
                if not path.is_dir():
                    warnings.append("监控文件夹不存在：{0}".format(path))
                    continue
                try:
                    root = path.resolve() if settings.follow_symlinks else plain_path(path).resolve()
                except (OSError, ValueError, RuntimeError) as error:
                    warnings.append(f"监控已跳过 {path}（{error}）")
                    continue
                if excluded.contains(root):
                    continue
                roots.append(root)
                result = self._scanner.scan(
                    root,
                    settings.extensions,
                    recursive=settings.recursive,
                    follow_symlinks=settings.follow_symlinks,
                    excluded_extensions=settings.excluded_extensions,
                    include_extensionless_files=settings.include_extensionless_files,
                    cancellation=self._cancellation,
                    excluded_paths=excluded.paths,
                    progress=progress,
                )
                if result.cancelled:
                    raise FolderMonitorError("文件夹监控已经停止")
                warnings.extend(result.warnings)
                for index, archive in enumerate(result.archives):
                    report_progress("核对下载状态", index, len(result.archives), archive, unit="个压缩包")
                    if excluded.contains_plain(archive):
                        continue
                    if len(files_by_key) >= MAX_MONITOR_CANDIDATES:
                        warnings.append(
                            "监控候选超过 {0} 个，本次只记录前面的文件".format(
                                MAX_MONITOR_CANDIDATES
                            )
                        )
                        break
                    try:
                        file_stat = archive.stat()
                        if archive.parent not in directory_cache:
                            directory_cache[archive.parent] = tuple(archive.parent.iterdir())
                        readiness[_path_key(archive)] = inspect_download(archive, directory_cache[archive.parent])
                    except OSError as error:
                        warnings.append("无法读取监控文件 {0}：{1}".format(archive, error))
                        continue
                    files_by_key[_path_key(archive)] = (
                        archive,
                        root,
                        max(0, int(file_stat.st_size)),
                        int(file_stat.st_mtime_ns),
                    )
            if not roots:
                warnings.append("当前配置中没有可监控的有效文件夹")
            report_progress("汇总监控结果", len(files_by_key), unit="个压缩包")
            result = self._repository.apply_scan(
                roots,
                tuple(files_by_key.values()),
                warnings,
                self._clock(),
                readiness=readiness,
            )
            monitor_settings = self._repository.load_settings()
            auto_result: Optional[Dict[str, Any]] = None
            if allow_auto_extract and monitor_settings.enabled and monitor_settings.auto_extract:
                auto_result = self._process_items(
                    self._repository.pending_items(),
                    automatic=True,
                )
            payload = self._repository.status_mapping(roots)
            payload["scan_result"] = result
            payload["auto_result"] = auto_result
            if allow_auto_extract and self._run_records and (result.get("changed_count") or (auto_result and auto_result.get("started"))):
                # 空闲轮询无需重复占用记录列表；新发现和自动提交保留摘要。
                run_id = self._run_records.start("monitor:auto", targets=[str(root) for root in roots])
                self._run_records.finish(run_id, "monitor:auto", 200, payload)
            return payload
        finally:
            self._scan_lock.release()

    def process(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """手动把选中的稳定候选交给现有解压任务。"""

        item_ids = self._parse_item_ids(data)
        items = self._repository.selected_items(item_ids)
        result = self._process_items(items, automatic=False)
        payload = self.get_status()
        payload["process_result"] = result
        return payload

    def notify_download_complete(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """仅接受当前启用目录内的下载内容，复用监控观察和持久化队列。"""

        raw = data.get("path")
        if not isinstance(raw, str) or not raw or any(ord(char) < 32 for char in raw):
            raise FolderMonitorError("下载完成回调需要有效的文件或目录路径")
        settings = self._settings_provider()
        try:
            path = plain_path(Path(raw).expanduser()).resolve()
        except (OSError, ValueError, RuntimeError) as error:
            raise FolderMonitorError(f"下载完成路径无效（{error}）") from error
        roots = tuple(root.resolve() for root in settings.scan_targets if root.is_dir())
        excluded = self._excluded(settings)
        root = next((root for root in roots if path == root or root in path.parents), None)
        if root is None or excluded.contains(path):
            raise FolderMonitorError("回调路径不在已启用的监控目录内")
        source = str(data.get("source", "下载器"))[:80]
        download_id = str(data.get("download_id", ""))[:256]
        if not path.exists() and self._repository.already_notified(source, download_id, path):
            return {"accepted": 0, "found": 0, "already_received": True, "message": "该下载内容已登记处理，未重复入队"}
        result = self._scanner.scan(path, settings.extensions, recursive=settings.recursive,
            follow_symlinks=settings.follow_symlinks, excluded_extensions=settings.excluded_extensions,
            include_extensionless_files=settings.include_extensionless_files, excluded_paths=excluded.paths)
        if result.warnings:
            raise FolderMonitorError("回调目录扫描未完整完成：" + "；".join(result.warnings[:3]))
        if len(result.archives) > MAX_MONITOR_CANDIDATES:
            raise FolderMonitorError("回调压缩包过多，请拆分下载内容")
        files = []
        directory_cache = {}
        for archive in result.archives:
            if excluded.contains(archive) or not (archive == root or root in archive.parents):
                continue
            file_stat = archive.stat()
            if archive.parent not in directory_cache:
                directory_cache[archive.parent] = tuple(archive.parent.iterdir())
            files.append((archive, root, file_stat.st_size, file_stat.st_mtime_ns, inspect_download(archive, directory_cache[archive.parent]).fingerprint))
        count = self._repository.register_completion(files, source, download_id, self._clock())
        self._wake.set()
        return {"accepted": count, "found": len(files), "message": "已登记 {0} 个新版本，监控开启后会在整组稳定时入队".format(count)}

    def ignore(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """忽略选中文件的当前版本。"""

        item_ids = self._parse_item_ids(data)
        self._repository.selected_items(item_ids)
        self._repository.mark_ignored(item_ids)
        payload = self.get_status()
        payload["message"] = "已忽略 {0} 个监控项目".format(len(item_ids))
        return payload

    @staticmethod
    def _parse_item_ids(data: Mapping[str, Any]) -> Tuple[int, ...]:
        """解析监控候选编号，并限制单次处理数量。"""

        raw_ids = data.get("item_ids")
        if isinstance(raw_ids, (str, bytes)) or not isinstance(raw_ids, Sequence):
            raise FolderMonitorError("监控项目编号格式不正确")
        try:
            item_ids = tuple(dict.fromkeys(int(value) for value in raw_ids))
        except (TypeError, ValueError) as error:
            raise FolderMonitorError("监控项目编号格式不正确") from error
        if not item_ids or len(item_ids) > MAX_MONITOR_BATCH:
            raise FolderMonitorError(
                "每次需要选择 1 到 {0} 个监控项目".format(MAX_MONITOR_BATCH)
            )
        return item_ids

    def _process_items(
        self,
        items: Sequence[Mapping[str, Any]],
        automatic: bool,
    ) -> Dict[str, Any]:
        """复核文件指纹后批量启动解压；失败时保留待处理状态。"""

        if not items:
            return {"started": False, "task_id": "", "count": 0, "message": "没有待处理项目"}
        verified: List[Path] = []
        item_ids: List[int] = []
        rejected: List[str] = []
        settings = self._settings_provider()
        excluded = self._excluded(settings)
        active_root_keys = {
            _path_key(path)
            for path in settings.scan_targets
            if Path(path).is_dir()
        }
        for item in items:
            state = str(item["state"])
            if state == "observing" or state == "baseline" or state == "missing":
                rejected.append("{0} 尚未稳定或已经不存在".format(item["archive_path"]))
                continue
            if _path_key(Path(str(item["root_path"]))) not in active_root_keys:
                rejected.append("{0} 所属文件夹已停止监控".format(item["archive_path"]))
                continue
            archive = Path(str(item["archive_path"]))
            if excluded.contains(archive):
                rejected.append("{0} 所属路径已关闭".format(archive))
                continue
            try:
                file_stat = archive.stat()
            except OSError:
                rejected.append("{0} 已经不存在".format(archive))
                continue
            if (
                int(file_stat.st_size) != int(item["file_size"])
                or int(file_stat.st_mtime_ns) != int(item["mtime_ns"])
            ):
                rejected.append("{0} 已发生变化，请重新检查".format(archive))
                continue
            try:
                readiness = inspect_download(archive)
                if readiness.blocked:
                    rejected.append("{0}：{1}".format(archive, readiness.blocked))
                    continue
                stored = self._repository.group_fingerprint(int(item["id"]))
                if stored and stored != readiness.fingerprint:
                    rejected.append("{0} 的分卷已变化，请重新检查".format(archive))
                    continue
            except OSError:
                rejected.append("{0} 的分卷无法读取，请重新检查".format(archive))
                continue
            verified.append(archive)
            item_ids.append(int(item["id"]))
        if not verified:
            message = "；".join(rejected[:3]) or "没有可处理的稳定项目"
            return {"started": False, "task_id": "", "count": 0, "message": message}
        try:
            task_id = self._start_archives(tuple(verified))
        except Exception as error:
            message = "自动解压暂缓：{0}".format(error) if automatic else str(error)
            try:
                self._repository.record_deferred(message)
            except FolderMonitorError:
                pass
            return {
                "started": False,
                "task_id": "",
                "count": 0,
                "message": message,
                "rejected": rejected,
            }
        self._repository.mark_queued(item_ids, task_id)
        return {
            "started": True,
            "task_id": task_id,
            "count": len(item_ids),
            "message": "已启动解压任务",
            "rejected": rejected,
        }

    def close(self) -> None:
        """停止后台监控线程，不影响已经启动的解压任务。"""

        if self._closed.is_set():
            return
        self._closed.set()
        self._cancellation.cancel()
        self._wake.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=3)

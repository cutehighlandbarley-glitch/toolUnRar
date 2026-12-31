"""提供本地 SQLite 垃圾样本库、精确特征匹配和持久化操作日志。"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Dict, Iterator, Mapping, Optional, Sequence, Tuple

from .settings_file import SettingsFile, SettingsSection
from .cleanup import CleanupError, LearnedFileMatch, validate_quarantine_directory
from .guarded_transfer import fingerprint, transfer_exclusive
from .path_selection import disabled_paths_from_data, plain_path
from .progress import report_bytes


MAX_JUNK_SAMPLE_BYTES = 128 * 1024 * 1024
MAX_LIBRARY_ITEMS = 5000
MAX_RETURNED_SIGNATURES = 500
MAX_RETURNED_LOGS = 200
MAX_CLEANUP_TARGETS = 50
MAX_JUNK_SAMPLE_FILES = 50
HASH_CHUNK_BYTES = 1024 * 1024


class JunkLibraryError(CleanupError):
    """垃圾样本库无法读取、写入或校验时抛出的异常。"""


class _ReviewJournal:
    """复用已持久化的待处理编号，文件操作期间不持有数据库写锁。"""

    def __init__(self, planned):
        self.pending = dict(planned)
        self.started = set()
        self.results = {}

    def begin_move_log(self, source_path, destination_path, file_size, matched_rule, signature_id):
        key = source_path, destination_path, file_size, matched_rule, signature_id
        if key not in self.pending:
            raise JunkLibraryError("待处理项目与复核计划不一致")
        log_id = self.pending.pop(key)
        self.started.add(log_id)
        return log_id

    def finish_move_log(self, log_id, status, message, action, destination_path, signature_id):
        if log_id not in self.started or log_id in self.results:
            raise JunkLibraryError("清理日志编号无效或已完成")
        self.results[log_id] = (status, message, action, destination_path, signature_id)


def _utc_now() -> str:
    """生成便于 SQLite 排序和网页显示的 UTC 时间。"""

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_sample_name(value: str) -> str:
    """只保留上传文件的基础名称，拒绝路径和控制字符。"""

    if not isinstance(value, str):
        raise JunkLibraryError("样本文件名必须是文本")
    name = value.replace("\\", "/").rsplit("/", 1)[-1]
    if not name or name in (".", ".."):
        raise JunkLibraryError("样本文件名不能为空")
    if "\x00" in name or any(ord(character) < 32 for character in name):
        raise JunkLibraryError("样本文件名包含不支持的控制字符")
    if len(name) > 255:
        raise JunkLibraryError("样本文件名不能超过 255 个字符")
    return name


def _hash_stream(stream: BinaryIO, expected_size: int) -> str:
    """按请求长度流式计算哈希，不把上传内容写入磁盘。"""

    if expected_size <= 0:
        raise JunkLibraryError("不能把空文件加入垃圾样本库")
    if expected_size > MAX_JUNK_SAMPLE_BYTES:
        raise JunkLibraryError("单个垃圾样本不能超过 128 MB")
    digest = hashlib.sha256()
    remaining = expected_size
    while remaining:
        chunk = stream.read(min(HASH_CHUNK_BYTES, remaining))
        if not chunk:
            raise JunkLibraryError("样本内容读取不完整，请重新选择文件")
        digest.update(chunk)
        remaining -= len(chunk)
    return digest.hexdigest()


def _copy_and_hash_stream(
    stream: BinaryIO,
    destination: Path,
    expected_size: int,
) -> str:
    """把上传流复制到临时文件，同时计算完整内容哈希。"""

    if expected_size <= 0:
        raise JunkLibraryError("不能把空文件加入垃圾样本库")
    if expected_size > MAX_JUNK_SAMPLE_BYTES:
        raise JunkLibraryError("单个垃圾样本不能超过 128 MB")
    digest = hashlib.sha256()
    remaining = expected_size
    created = None
    try:
        with destination.open("xb") as target:
            metadata = os.fstat(target.fileno())
            created = (metadata.st_dev, metadata.st_ino)
            while remaining:
                chunk = stream.read(min(HASH_CHUNK_BYTES, remaining))
                if not chunk:
                    raise JunkLibraryError("样本内容读取不完整，请重新选择文件")
                target.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
            target.flush()
            os.fsync(target.fileno())
        if fingerprint(destination)[:2] != created:
            raise JunkLibraryError("样本临时文件已被替换，请重试")
    except Exception as error:
        if created is not None:
            try:
                if fingerprint(plain_path(destination))[:2] == created:
                    destination.unlink()
            except (OSError, ValueError):
                pass
        if isinstance(error, OSError):
            raise JunkLibraryError("无法把垃圾样本复制到垃圾文件夹") from error
        raise
    return digest.hexdigest()


def _hash_file(path: Path) -> str:
    """流式计算本地文件哈希，避免把大文件一次性读入内存。"""

    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        checked = 0
        report_bytes(0, size, path)
        while True:
            chunk = source.read(HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            checked += len(chunk)
            report_bytes(checked, size, path)
    return digest.hexdigest()


@dataclass(frozen=True)
class JunkSignature:
    """表示一个持久化的精确垃圾文件特征。"""

    signature_id: int
    sha256: str
    file_size: int
    sample_name: str
    extension: str
    mime_type: str
    created_at: str
    updated_at: str
    last_matched_at: Optional[str]
    match_count: int
    upload_count: int

    def to_mapping(self) -> Dict[str, object]:
        return {
            "id": self.signature_id,
            "sha256": self.sha256,
            "file_size": self.file_size,
            "sample_name": self.sample_name,
            "extension": self.extension,
            "mime_type": self.mime_type,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_matched_at": self.last_matched_at or "",
            "match_count": self.match_count,
            "upload_count": self.upload_count,
        }


class JunkSignatureCatalog:
    """把数据库快照组织为按文件大小索引的内存匹配器。"""

    def __init__(self, signatures: Sequence[JunkSignature]) -> None:
        by_size: Dict[int, Dict[str, JunkSignature]] = {}
        for signature in signatures:
            by_size.setdefault(signature.file_size, {})[
                signature.sha256
            ] = signature
        self._by_size = by_size

    @property
    def count(self) -> int:
        return sum(len(items) for items in self._by_size.values())

    def match_file(self, path: Path, file_size: int) -> Optional[LearnedFileMatch]:
        """先按大小筛选，再用完整 SHA-256 确认是否为已学习样本。"""

        possible = self._by_size.get(file_size)
        if not possible:
            return None
        signature = possible.get(_hash_file(path))
        if signature is None:
            return None
        return LearnedFileMatch(
            signature_id=signature.signature_id,
            sample_name=signature.sample_name,
        )


class JunkLibrary:
    """封装 SQLite 表结构、样本注册、隔离目录设置和清理日志。"""

    def __init__(self, database_path: Path, default_quarantine: Path, settings: Optional[SettingsSection] = None) -> None:
        self.database_path = Path(database_path).expanduser().resolve()
        self._settings = settings or SettingsFile(self.database_path.parent / "config.json").section("junk")
        self.default_quarantine = validate_quarantine_directory(
            default_quarantine
        )
        self._sample_storage_lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(str(self.database_path), timeout=10)
        except sqlite3.Error as error:
            raise JunkLibraryError("无法打开垃圾样本数据库") from error
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        """在事务结束后立即关闭连接，避免 Windows 长时间锁定数据库。"""

        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        """创建幂等表结构和与实际查询对应的索引。"""

        try:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            with self._session() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS junk_signatures (
                        id INTEGER PRIMARY KEY,
                        sha256 TEXT NOT NULL,
                        file_size INTEGER NOT NULL CHECK (file_size > 0),
                        sample_name TEXT NOT NULL,
                        extension TEXT NOT NULL,
                        mime_type TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        last_matched_at TEXT,
                        match_count INTEGER NOT NULL DEFAULT 0,
                        upload_count INTEGER NOT NULL DEFAULT 1
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_junk_signatures_sha256
                    ON junk_signatures (sha256)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_junk_signatures_file_size
                    ON junk_signatures (file_size)
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS junk_settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS junk_move_logs (
                        id INTEGER PRIMARY KEY,
                        source_path TEXT NOT NULL,
                        destination_path TEXT NOT NULL,
                        file_size INTEGER NOT NULL,
                        matched_rule TEXT NOT NULL,
                        signature_id INTEGER,
                        status TEXT NOT NULL,
                        message TEXT NOT NULL DEFAULT '',
                        action TEXT NOT NULL DEFAULT 'moved',
                        overwritten INTEGER NOT NULL DEFAULT 0,
                        item_state TEXT NOT NULL DEFAULT 'none',
                        managed_at TEXT,
                        management_message TEXT NOT NULL DEFAULT '',
                        restored_path TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        completed_at TEXT,
                        FOREIGN KEY (signature_id)
                            REFERENCES junk_signatures (id) ON DELETE SET NULL
                    )
                    """
                )
                move_log_columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(junk_move_logs)"
                    )
                }
                if "action" not in move_log_columns:
                    connection.execute(
                        """
                        ALTER TABLE junk_move_logs
                        ADD COLUMN action TEXT NOT NULL DEFAULT 'moved'
                        """
                    )
                    connection.execute(
                        """
                        UPDATE junk_move_logs
                        SET action = CASE
                            WHEN overwritten = 1 THEN 'legacy_overwritten'
                            WHEN status = 'failed' THEN 'failed'
                            WHEN status = 'pending' THEN 'pending'
                            ELSE 'moved'
                        END
                        """
                    )
                item_state_added = "item_state" not in move_log_columns
                for column_name, column_definition in (
                    ("item_state", "TEXT NOT NULL DEFAULT 'none'"),
                    ("managed_at", "TEXT"),
                    ("management_message", "TEXT NOT NULL DEFAULT ''"),
                    ("restored_path", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if column_name not in move_log_columns:
                        connection.execute(
                            "ALTER TABLE junk_move_logs ADD COLUMN {0} {1}".format(
                                column_name,
                                column_definition,
                            )
                        )
                if item_state_added:
                    connection.execute(
                        """
                        UPDATE junk_move_logs
                        SET item_state = CASE
                            WHEN status = 'success'
                                 AND action IN (
                                     'moved', 'renamed', 'legacy_overwritten'
                                 ) THEN 'active'
                            ELSE 'none'
                        END
                        """
                    )
                    connection.execute(
                        """
                        UPDATE junk_move_logs
                        SET item_state = 'superseded'
                        WHERE item_state = 'active'
                          AND id NOT IN (
                              SELECT MAX(id)
                              FROM junk_move_logs
                              WHERE item_state = 'active'
                              GROUP BY destination_path
                          )
                        """
                    )
                connection.execute(
                    """
                    UPDATE junk_move_logs AS candidate
                    SET item_state = 'active'
                    WHERE candidate.item_state = 'none'
                      AND candidate.status = 'success'
                      AND candidate.action = 'legacy_overwritten'
                      AND candidate.id = (
                          SELECT MAX(latest.id)
                          FROM junk_move_logs AS latest
                          WHERE latest.destination_path = candidate.destination_path
                            AND latest.status = 'success'
                            AND latest.action = 'legacy_overwritten'
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM junk_move_logs AS managed
                          WHERE managed.destination_path = candidate.destination_path
                            AND managed.id != candidate.id
                            AND managed.item_state IN (
                                'active', 'restored', 'deleted', 'expired_deleted'
                            )
                      )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS junk_management_logs (
                        id INTEGER PRIMARY KEY,
                        move_log_id INTEGER,
                        item_path TEXT NOT NULL,
                        original_path TEXT NOT NULL DEFAULT '',
                        action TEXT NOT NULL,
                        status TEXT NOT NULL,
                        message TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (move_log_id)
                            REFERENCES junk_move_logs (id) ON DELETE SET NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_junk_management_logs_created_at
                    ON junk_management_logs (created_at)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_junk_move_logs_created_at
                    ON junk_move_logs (created_at)
                    """
                )
                connection.execute("PRAGMA user_version = 3")
                connection.execute("PRAGMA optimize")
        except (OSError, sqlite3.Error) as error:
            raise JunkLibraryError("无法初始化垃圾样本数据库") from error

    @staticmethod
    def _signature_from_row(row: Mapping[str, object]) -> JunkSignature:
        return JunkSignature(
            signature_id=int(row["id"]),
            sha256=str(row["sha256"]),
            file_size=int(row["file_size"]),
            sample_name=str(row["sample_name"]),
            extension=str(row["extension"]),
            mime_type=str(row["mime_type"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            last_matched_at=(
                str(row["last_matched_at"])
                if row["last_matched_at"] is not None
                else None
            ),
            match_count=int(row["match_count"]),
            upload_count=int(row["upload_count"]),
        )

    def register_sample(
        self,
        file_name: str,
        mime_type: str,
        stream: BinaryIO,
        file_size: int,
    ) -> Tuple[JunkSignature, bool]:
        """计算上传样本特征并新增或合并重复记录。"""

        name = _normalize_sample_name(file_name)
        sha256 = _hash_stream(stream, file_size)
        return self._store_signature(
            name,
            mime_type,
            file_size,
            sha256,
        )

    @staticmethod
    def _available_sample_path(directory: Path, name: str) -> Path:
        """为同名但内容不同的上传样本生成不覆盖旧文件的新名称。"""

        original = Path(name)
        suffix = "".join(original.suffixes)
        stem = name[: -len(suffix)] if suffix and len(suffix) < len(name) else name
        for index in range(2, 10002):
            candidate = directory / "{0} ({1}){2}".format(stem, index, suffix)
            if not candidate.exists() and not candidate.is_symlink():
                return candidate
        raise JunkLibraryError("垃圾文件夹中的同名样本过多，无法保存")

    def store_uploaded_sample(
        self,
        file_name: str,
        mime_type: str,
        stream: BinaryIO,
        file_size: int,
    ) -> Tuple[JunkSignature, bool, Path, str]:
        """复制浏览器上传样本到垃圾文件夹，并持久化精确特征。"""

        name = _normalize_sample_name(file_name)
        if os.name == "nt" and (
            any(character in '<>:"/\\|?*' for character in name)
            or name.endswith((".", " "))
        ):
            raise JunkLibraryError("样本文件名不适合保存到 Windows 文件夹")
        directory = self.get_quarantine_directory()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise JunkLibraryError("无法创建垃圾文件夹") from error

        temporary = directory / ".toolunrar-sample-{0}.tmp".format(
            uuid.uuid4().hex
        )
        stored_path: Optional[Path] = None
        temporary_identity = stored_identity = None
        action = "copied"
        try:
            sha256 = _copy_and_hash_stream(
                stream,
                temporary,
                file_size,
            )
            temporary_identity = fingerprint(temporary)
            with self._sample_storage_lock:
                destination = directory / name
                if destination.exists() or destination.is_symlink():
                    identical = False
                    try:
                        identical = (
                            not destination.is_symlink()
                            and destination.is_file()
                            and destination.stat().st_size == file_size
                            and _hash_file(destination) == sha256
                        )
                    except OSError:
                        identical = False
                    if identical:
                        stored_path = destination
                        action = "existing_identical"
                    else:
                        stored_path = self._available_sample_path(directory, name)
                        action = "copied_renamed"
                else:
                    stored_path = destination
                if action != "existing_identical":
                    transfer_exclusive(temporary, stored_path, expected=temporary_identity)
                    stored_identity = fingerprint(stored_path)

            try:
                signature, created = self._store_signature(
                    name,
                    mime_type,
                    file_size,
                    sha256,
                )
            except JunkLibraryError:
                if action in ("copied", "copied_renamed") and stored_path:
                    try:
                        if fingerprint(plain_path(stored_path)) == stored_identity:
                            stored_path.unlink()
                    except (OSError, ValueError):
                        pass
                raise
            return signature, created, stored_path, action
        except JunkLibraryError:
            raise
        except (OSError, ValueError) as error:
            raise JunkLibraryError("无法保存浏览器上传的垃圾样本") from error
        finally:
            try:
                if temporary_identity and fingerprint(plain_path(temporary)) == temporary_identity:
                    temporary.unlink()
            except (OSError, ValueError):
                pass

    def register_local_file(
        self,
        file_path: Path,
    ) -> Tuple[JunkSignature, bool]:
        """直接读取用户在系统对话框中选择的本地文件并学习特征。"""

        source_path = Path(file_path).expanduser()
        name = _normalize_sample_name(source_path.name)
        try:
            resolved = source_path.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise JunkLibraryError(
                "无法读取所选垃圾样本：{0}".format(name)
            ) from error
        if not resolved.is_file():
            raise JunkLibraryError(
                "所选垃圾样本不是普通文件：{0}".format(name)
            )

        try:
            with resolved.open("rb") as source:
                before = os.fstat(source.fileno())
                file_size = int(before.st_size)
                sha256 = _hash_stream(source, file_size)
                has_extra_content = bool(source.read(1))
                after = os.fstat(source.fileno())
        except JunkLibraryError:
            raise
        except OSError as error:
            raise JunkLibraryError(
                "无法读取所选垃圾样本：{0}".format(name)
            ) from error

        fingerprint_before = (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        )
        fingerprint_after = (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        )
        if has_extra_content or fingerprint_before != fingerprint_after:
            raise JunkLibraryError(
                "文件在特征计算期间发生变化，请重新选择：{0}".format(name)
            )
        mime_type = mimetypes.guess_type(name, strict=False)[0] or ""
        return self._store_signature(name, mime_type, file_size, sha256)

    def _store_signature(
        self,
        file_name: str,
        mime_type: str,
        file_size: int,
        sha256: str,
    ) -> Tuple[JunkSignature, bool]:
        """把已经计算完成的样本特征新增到数据库或合并重复内容。"""

        name = _normalize_sample_name(file_name)
        normalized_mime = str(mime_type or "")[:255]
        extension = Path(name).suffix.casefold()[:80]
        now = _utc_now()
        try:
            with self._session() as connection:
                total = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM junk_signatures"
                    ).fetchone()[0]
                )
                existing = connection.execute(
                    "SELECT id FROM junk_signatures WHERE sha256 = ?",
                    (sha256,),
                ).fetchone()
                if existing is None and total >= MAX_LIBRARY_ITEMS:
                    raise JunkLibraryError(
                        "垃圾样本库最多保存 {0} 条特征".format(
                            MAX_LIBRARY_ITEMS
                        )
                    )
                if existing is None:
                    cursor = connection.execute(
                        """
                        INSERT INTO junk_signatures (
                            sha256, file_size, sample_name, extension,
                            mime_type, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sha256,
                            file_size,
                            name,
                            extension,
                            normalized_mime,
                            now,
                            now,
                        ),
                    )
                    signature_id = int(cursor.lastrowid)
                    created = True
                else:
                    signature_id = int(existing["id"])
                    connection.execute(
                        """
                        UPDATE junk_signatures
                        SET sample_name = ?, extension = ?, mime_type = ?,
                            updated_at = ?, upload_count = upload_count + 1
                        WHERE id = ?
                        """,
                        (
                            name,
                            extension,
                            normalized_mime,
                            now,
                            signature_id,
                        ),
                    )
                    created = False
                row = connection.execute(
                    "SELECT * FROM junk_signatures WHERE id = ?",
                    (signature_id,),
                ).fetchone()
        except JunkLibraryError:
            raise
        except sqlite3.Error as error:
            raise JunkLibraryError("无法保存垃圾文件特征") from error
        if row is None:
            raise JunkLibraryError("垃圾文件特征保存后无法读取")
        return self._signature_from_row(row), created

    def list_signatures(
        self, limit: int = MAX_RETURNED_SIGNATURES
    ) -> Tuple[JunkSignature, ...]:
        """按最近更新时间列出样本特征。"""

        safe_limit = max(1, min(int(limit), MAX_LIBRARY_ITEMS))
        try:
            with self._session() as connection:
                rows = connection.execute(
                    """
                    SELECT * FROM junk_signatures
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error as error:
            raise JunkLibraryError("无法读取垃圾文件特征") from error
        return tuple(self._signature_from_row(row) for row in rows)

    def signature_revision(self) -> str:
        """替换样本即使总数相同也应刷新预览，单纯命中计数变化不影响规则。"""

        digest = hashlib.sha256()
        try:
            with self._session() as connection:
                for row in connection.execute("SELECT id, sha256, sample_name FROM junk_signatures ORDER BY id"):
                    digest.update(json.dumps(tuple(row)).encode("utf-8"))
        except sqlite3.Error as error:
            raise JunkLibraryError("无法读取垃圾样本版本") from error
        return digest.hexdigest()

    def signature_count(self) -> int:
        try:
            with self._session() as connection:
                return int(
                    connection.execute(
                        "SELECT COUNT(*) FROM junk_signatures"
                    ).fetchone()[0]
                )
        except sqlite3.Error as error:
            raise JunkLibraryError("无法统计垃圾文件特征") from error

    def build_catalog(self) -> JunkSignatureCatalog:
        """为一次扫描建立稳定的样本特征快照。"""

        return JunkSignatureCatalog(self.list_signatures(MAX_LIBRARY_ITEMS))

    def remove_signature(self, signature_id: int) -> None:
        """删除一个误添加的样本特征，不影响已有清理日志。"""

        try:
            with self._session() as connection:
                cursor = connection.execute(
                    "DELETE FROM junk_signatures WHERE id = ?",
                    (int(signature_id),),
                )
                if cursor.rowcount != 1:
                    raise JunkLibraryError("垃圾样本不存在或已被删除")
        except JunkLibraryError:
            raise
        except (TypeError, ValueError, sqlite3.Error) as error:
            raise JunkLibraryError("无法删除垃圾文件特征") from error

    def use_settings(self, settings: SettingsSection) -> None:
        previous = self._settings.read_optional()
        self._settings = settings
        if settings.read_optional() is None:
            settings.initialize(self._legacy_settings() if previous is None else previous)

    def _legacy_settings(self) -> Dict[str, object]:
        try:
            with self._session() as connection:
                rows = dict(connection.execute("SELECT key, value FROM junk_settings").fetchall())
            for key in ("cleanup_target_paths", "cleanup_disabled_target_paths"):
                if key in rows:
                    rows[key] = json.loads(rows[key])
        except (sqlite3.Error, ValueError) as error:
            raise JunkLibraryError("无法迁移原有垃圾清理设置") from error
        return rows

    def _configured(self) -> Dict[str, object]:
        try:
            data = self._settings.read_optional()
            return self._legacy_settings() if data is None else data
        except (OSError, ValueError) as error:
            raise JunkLibraryError("无法读取垃圾清理设置") from error

    def get_quarantine_directory(self) -> Path:
        value = self._configured().get("quarantine_directory") or self.default_quarantine
        return validate_quarantine_directory(self._settings.path.parent / Path(value).expanduser())

    def set_quarantine_directory(self, directory: Path) -> Path:
        resolved = validate_quarantine_directory(directory)
        with self._settings.edit() as data:
            if not data:
                data.update(self._legacy_settings())
            data["quarantine_directory"] = str(resolved)
        return resolved

    def get_cleanup_target_paths(self, default_target: Optional[Path] = None) -> Tuple[Path, ...]:
        values = self._configured().get("cleanup_target_paths")
        if values is None:
            return (Path(default_target).resolve(strict=False),) if default_target is not None else ()
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise JunkLibraryError("待清理目录列表格式损坏")
        return tuple((self._settings.path.parent / Path(value).expanduser()).resolve(strict=False)
                     for value in values if value)

    def get_cleanup_disabled_paths(self) -> Tuple[Path, ...]:
        try:
            return disabled_paths_from_data(self._configured().get("cleanup_disabled_target_paths", []),
                                            self._settings.path.parent)
        except (ValueError, TypeError) as error:
            raise JunkLibraryError("无法读取待清理目录开关") from error

    def set_cleanup_target_paths(
        self, paths: Sequence[Path], disabled_paths: Optional[Sequence[Path]] = None,
    ) -> Tuple[Path, ...]:
        """去重并持久化待清理目录列表。"""

        normalized = []
        seen = set()
        for path in paths:
            try:
                resolved = Path(path).expanduser().resolve(strict=False)
            except (OSError, RuntimeError) as error:
                raise JunkLibraryError("待清理目录路径无效") from error
            key = os.path.normcase(str(resolved))
            if key in seen:
                continue
            seen.add(key)
            normalized.append(resolved)
            if len(normalized) > MAX_CLEANUP_TARGETS:
                raise JunkLibraryError(
                    "待清理目录最多允许 {0} 个".format(MAX_CLEANUP_TARGETS)
                )
        try:
            disabled = None if disabled_paths is None else disabled_paths_from_data(disabled_paths)
            with self._settings.edit() as data:
                if not data:
                    data.update(self._legacy_settings())
                data["cleanup_target_paths"] = [str(path) for path in normalized]
                if disabled is not None:
                    data["cleanup_disabled_target_paths"] = [str(path) for path in disabled]
        except (OSError, ValueError) as error:
            raise JunkLibraryError("无法保存待清理目录列表") from error
        return tuple(normalized)

    def database_paths(self) -> Tuple[Path, ...]:
        """数据库及其辅助文件的位置固定，可在启动时读取。"""

        return (
            self.database_path,
            Path(str(self.database_path) + "-wal"),
            Path(str(self.database_path) + "-shm"),
        )

    def managed_paths(self) -> Tuple[Path, ...]:
        """按本轮配置读取隔离目录，路径更改无须重启。"""

        return (*self.database_paths(), self.get_quarantine_directory())

    @contextmanager
    def review_journal(self, entries):
        """先提交小批次计划，再集中提交结果。意外中断时已开始但状态不明的项目仍为待核对。"""
        if not 1 <= len(entries) <= 64 or len(set(entries)) != len(entries):
            raise JunkLibraryError("复核任务的批次大小或内容无效")
        with self._session() as connection:
            planned = {args: self.begin_move_log(*args, _connection=connection) for args in entries}
        journal = _ReviewJournal(planned)
        try:
            yield journal
        finally:
            with self._session() as connection:
                for log_id, result in journal.results.items():
                    self.finish_move_log(log_id, *result, _connection=connection)
                for args, log_id in journal.pending.items():
                    self.finish_move_log(log_id, "failed", "批次中止，文件未处理", "failed",
                                         args[1], args[4], _connection=connection)

    def begin_move_log(
        self,
        source_path: Path,
        destination_path: Path,
        file_size: int,
        matched_rule: str,
        signature_id: Optional[int],
        *, _connection: Optional[sqlite3.Connection] = None,
    ) -> int:
        """在文件操作前写入待处理日志，便于识别中断任务。"""

        try:
            with (self._session() if _connection is None else nullcontext(_connection)) as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO junk_move_logs (
                        source_path, destination_path, file_size,
                        matched_rule, signature_id, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        str(source_path),
                        str(destination_path),
                        int(file_size),
                        matched_rule,
                        signature_id,
                        _utc_now(),
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.Error as error:
            raise JunkLibraryError("无法创建垃圾清理日志") from error

    def finish_move_log(
        self,
        log_id: int,
        status: str,
        message: str,
        action: str,
        destination_path: Path,
        signature_id: Optional[int],
        *, _connection: Optional[sqlite3.Connection] = None,
    ) -> None:
        """完成清理日志，并为成功命中的学习特征累计次数。"""

        if status not in ("success", "failed"):
            raise JunkLibraryError("清理日志状态无效")
        if status == "failed":
            action = "failed"
        elif action not in ("moved", "duplicate_deleted", "renamed"):
            raise JunkLibraryError("垃圾清理动作无效")
        item_state = (
            "active"
            if status == "success" and action in ("moved", "renamed")
            else "none"
        )
        now = _utc_now()
        try:
            with (self._session() if _connection is None else nullcontext(_connection)) as connection:
                if item_state == "active":
                    connection.execute(
                        """
                        UPDATE junk_move_logs
                        SET item_state = 'superseded', managed_at = ?,
                            management_message = '同一目标已由更新记录接管'
                        WHERE destination_path = ? AND item_state = 'active'
                        """,
                        (now, str(destination_path)),
                    )
                cursor = connection.execute(
                    """
                    UPDATE junk_move_logs
                    SET status = ?, message = ?, action = ?,
                        destination_path = ?, overwritten = 0,
                        item_state = ?,
                        completed_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (
                        status,
                        message,
                        action,
                        str(destination_path),
                        item_state,
                        now,
                        int(log_id),
                    ),
                )
                if cursor.rowcount != 1:
                    raise JunkLibraryError("待处理清理日志不存在")
                if status == "success" and signature_id is not None:
                    connection.execute(
                        """
                        UPDATE junk_signatures
                        SET match_count = match_count + 1,
                            last_matched_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (now, now, int(signature_id)),
                    )
        except JunkLibraryError:
            raise
        except sqlite3.Error as error:
            raise JunkLibraryError("无法完成垃圾清理日志") from error

    def record_directory_removal(
        self, directory: Path, message: str = "清理后目录为空，已删除"
    ) -> None:
        """把清理产生的空目录删除写入清理日志，目标路径留空表示直接删除。"""

        now = _utc_now()
        try:
            with self._session() as connection:
                connection.execute(
                    """
                    INSERT INTO junk_move_logs (
                        source_path, destination_path, file_size, matched_rule,
                        signature_id, status, message, action, item_state,
                        created_at, completed_at
                    ) VALUES (
                        ?, '', 0, '空目录', NULL, 'success', ?,
                        'directory_removed', 'none', ?, ?
                    )
                    """,
                    (str(directory), message, now, now),
                )
        except sqlite3.Error as error:
            raise JunkLibraryError("无法记录空目录删除") from error

    def recent_logs(self, limit: int = 50) -> Tuple[Dict[str, object], ...]:
        """读取最近的持久化清理日志。"""

        safe_limit = max(1, min(int(limit), MAX_RETURNED_LOGS))
        try:
            with self._session() as connection:
                rows = connection.execute(
                    """
                    SELECT id, source_path, destination_path, file_size,
                           matched_rule, signature_id, status, message,
                           action, overwritten, item_state, managed_at,
                           management_message, restored_path,
                           created_at, completed_at
                    FROM junk_move_logs
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error as error:
            raise JunkLibraryError("无法读取垃圾清理日志") from error
        return tuple(
            {
                "id": int(row["id"]),
                "source_path": str(row["source_path"]),
                "destination_path": str(row["destination_path"]),
                "file_size": int(row["file_size"]),
                "matched_rule": str(row["matched_rule"]),
                "signature_id": (
                    int(row["signature_id"])
                    if row["signature_id"] is not None
                    else None
                ),
                "status": str(row["status"]),
                "message": str(row["message"]),
                "action": str(row["action"]),
                "overwritten": bool(row["overwritten"]),
                "item_state": str(row["item_state"]),
                "managed_at": str(row["managed_at"] or ""),
                "management_message": str(row["management_message"] or ""),
                "restored_path": str(row["restored_path"] or ""),
                "created_at": str(row["created_at"]),
                "completed_at": str(row["completed_at"] or ""),
            }
            for row in rows
        )

    def active_quarantine_moves(self) -> Tuple[Dict[str, object], ...]:
        """读取仍可在垃圾文件夹中定位的活动移动记录。"""

        try:
            with self._session() as connection:
                rows = connection.execute(
                    """
                    SELECT id, source_path, destination_path, file_size,
                           action, created_at
                    FROM junk_move_logs
                    WHERE status = 'success' AND item_state = 'active'
                      AND action IN ('moved', 'renamed', 'legacy_overwritten')
                    ORDER BY id DESC
                    LIMIT 10000
                    """
                ).fetchall()
        except sqlite3.Error as error:
            raise JunkLibraryError("无法读取垃圾文件夹活动记录") from error
        return tuple(
            {
                "id": int(row["id"]),
                "source_path": str(row["source_path"]),
                "destination_path": str(row["destination_path"]),
                "file_size": int(row["file_size"]),
                "action": str(row["action"]),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        )

    def mark_quarantine_item_state(
        self,
        move_log_id: int,
        state: str,
        message: str,
        restored_path: str = "",
    ) -> None:
        """把活动垃圾项目标记为已恢复、已删除或已过期清理。"""

        if state not in ("restored", "deleted", "expired_deleted"):
            raise JunkLibraryError("垃圾文件夹项目状态无效")
        try:
            with self._session() as connection:
                cursor = connection.execute(
                    """
                    UPDATE junk_move_logs
                    SET item_state = ?, managed_at = ?,
                        management_message = ?, restored_path = ?
                    WHERE id = ? AND item_state = 'active'
                    """,
                    (
                        state,
                        _utc_now(),
                        str(message),
                        str(restored_path),
                        int(move_log_id),
                    ),
                )
                if cursor.rowcount != 1:
                    raise JunkLibraryError("垃圾文件夹项目记录已失效")
        except JunkLibraryError:
            raise
        except (TypeError, ValueError, sqlite3.Error) as error:
            raise JunkLibraryError("无法更新垃圾文件夹项目状态") from error

    def record_quarantine_management(
        self,
        item_path: Path,
        original_path: Optional[Path],
        action: str,
        status: str,
        message: str,
        move_log_id: Optional[int] = None,
    ) -> None:
        """持久化恢复、永久删除和过期清理操作。"""

        if action not in ("restore", "delete", "expired_delete"):
            raise JunkLibraryError("垃圾文件夹管理动作无效")
        if status not in ("success", "failed"):
            raise JunkLibraryError("垃圾文件夹管理状态无效")
        try:
            with self._session() as connection:
                connection.execute(
                    """
                    INSERT INTO junk_management_logs (
                        move_log_id, item_path, original_path,
                        action, status, message, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(move_log_id) if move_log_id is not None else None,
                        str(item_path),
                        str(original_path) if original_path is not None else "",
                        action,
                        status,
                        str(message),
                        _utc_now(),
                    ),
                )
        except (TypeError, ValueError, sqlite3.Error) as error:
            raise JunkLibraryError("无法记录垃圾文件夹管理日志") from error

    def recent_quarantine_management(
        self,
        limit: int = 30,
    ) -> Tuple[Dict[str, object], ...]:
        """读取最近的垃圾文件夹恢复和删除日志。"""

        safe_limit = max(1, min(int(limit), MAX_RETURNED_LOGS))
        try:
            with self._session() as connection:
                rows = connection.execute(
                    """
                    SELECT id, move_log_id, item_path, original_path,
                           action, status, message, created_at
                    FROM junk_management_logs
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error as error:
            raise JunkLibraryError("无法读取垃圾文件夹管理日志") from error
        return tuple(
            {
                "id": int(row["id"]),
                "move_log_id": (
                    int(row["move_log_id"])
                    if row["move_log_id"] is not None
                    else None
                ),
                "item_path": str(row["item_path"]),
                "original_path": str(row["original_path"]),
                "action": str(row["action"]),
                "status": str(row["status"]),
                "message": str(row["message"]),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        )

    def get_quarantine_retention_days(self) -> int:
        """读取垃圾文件夹保留天数，默认保留三十天。"""

        try:
            return max(1, min(int(self._configured().get("quarantine_retention_days", 30)), 3650))
        except (TypeError, ValueError) as error:
            raise JunkLibraryError("无法读取垃圾文件夹保留天数") from error

    def set_quarantine_retention_days(self, days: int) -> int:
        """校验并保存垃圾文件夹保留天数。"""

        try:
            normalized = int(days)
        except (TypeError, ValueError) as error:
            raise JunkLibraryError("保留天数必须是整数") from error
        if normalized < 1 or normalized > 3650:
            raise JunkLibraryError("保留天数必须在 1 到 3650 之间")
        try:
            with self._settings.edit() as data:
                if not data:
                    data.update(self._legacy_settings())
                data["quarantine_retention_days"] = normalized
        except (OSError, ValueError) as error:
            raise JunkLibraryError("无法保存垃圾文件夹保留天数") from error
        return normalized

    def to_mapping(self) -> Dict[str, object]:
        """生成网页所需的样本、隔离目录与最近日志快照。"""

        signatures = self.list_signatures(MAX_RETURNED_SIGNATURES)
        return {
            "quarantine_directory": str(self.get_quarantine_directory()),
            "signature_count": self.signature_count(),
            "signatures": [item.to_mapping() for item in signatures],
            "logs": list(self.recent_logs()),
            "max_sample_bytes": MAX_JUNK_SAMPLE_BYTES,
            "max_sample_files": MAX_JUNK_SAMPLE_FILES,
        }

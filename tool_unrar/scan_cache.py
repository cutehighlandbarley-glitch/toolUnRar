"""持久化目录扫描缓存与扫描历史：目录树无变更时直接复用上次扫描结果。"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sqlite3
import stat
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence, Tuple

from .archive_index import ArchiveDirectoryIndex, DirectoryListing, MAX_DIRECTORY_CACHE_ROWS, directory_key
from .path_selection import PathExclusions, STAGE_PREFIX, absolute_path, plain_path
from .progress import report_progress


class PreviewService(Protocol):
    """预览服务负责维护快照，缓存只复用仍能执行的结果。"""

    def scan(self, data: Mapping[str, Any]) -> dict: ...
    def can_reuse_scan(self, scan_id: str) -> bool: ...


FingerprintProgress = Callable[[Path, int], None]


MAX_MEMORY_SCANS = 12
MAX_CACHED_JSON_BYTES = 4 * 1024 * 1024
MAX_FINGERPRINT_ENTRIES = 120_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _normalize_target_key(path: Path | str) -> str:
    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(path)))
    return os.path.normcase(str(resolved))


def _options_digest(options: Mapping[str, Any]) -> str:
    encoded = json.dumps(options, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _cache_key(kind: str, targets: Sequence[Path | str], options_hash: str) -> str:
    canonical = list(dict.fromkeys(_normalize_target_key(item) for item in targets if str(item).strip()))
    raw = json.dumps({"kind": kind, "targets": canonical, "options": options_hash}, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_tree_fingerprint(
    targets: Sequence[Path | str],
    *,
    disabled_paths: Sequence[Path | str] = (),
    recursive: bool = True,
    follow_symlinks: bool = False,
    max_entries: int = MAX_FINGERPRINT_ENTRIES,
    inventory: Optional[dict[Path, DirectoryListing]] = None,
    progress: FingerprintProgress | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Tuple[str, int, bool]:
    """仅读取目录项元数据生成目录树指纹，不读取文件内容。"""

    hasher = hashlib.sha256()
    excluded = PathExclusions(tuple(Path(item) for item in disabled_paths))
    count = 0
    last_report = -1.0

    def interrupted(path: Path, checked: int) -> bool:
        nonlocal last_report
        if cancelled and cancelled():
            return True
        if progress is not None:
            now = time.monotonic()
            if now - last_report >= 0.3:
                progress(path, checked)
                last_report = now
                return bool(cancelled and cancelled())
        return False

    seen_targets: set[str] = set()
    normalized_targets = []
    for raw in targets:
        text = str(raw).strip()
        if not text:
            continue
        # 一次确认入口及祖先。普通扫描后续只走已核实的非链接目录。
        if not follow_symlinks:
            try:
                plain_path(Path(text).expanduser())
            except (ValueError, OSError):
                return "", count, False
        key = _normalize_target_key(text)
        if key in seen_targets:
            continue
        seen_targets.add(key)
        normalized_targets.append((key, absolute_path(Path(raw))))
    normalized_targets.sort(key=lambda item: item[0])

    if not normalized_targets:
        return "", 0, False

    for target_key, target in normalized_targets:
        if interrupted(target, count):
            return "", count, False
        if excluded.contains(target):
            continue
        try:
            root_stat = os.stat(target) if follow_symlinks else os.lstat(target)
        except OSError:
            return "", count, False
        hasher.update(f"ROOT|{target_key}|{root_stat.st_dev}|{root_stat.st_ino}|{root_stat.st_mode}|{root_stat.st_size}|{root_stat.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
        count += 1
        if count > max_entries:
            return "", count, False
        if not stat.S_ISDIR(root_stat.st_mode):
            continue

        visited_dirs: set[str] = set()
        stack: list[Tuple[Path, str]] = [(target, "")]
        while stack:
            current_dir, rel_prefix = stack.pop()
            if interrupted(current_dir, count):
                return "", count, False
            try:
                dir_key = _normalize_target_key(current_dir) if follow_symlinks else directory_key(current_dir)
            except OSError:
                dir_key = os.path.normcase(str(current_dir))
            if dir_key in visited_dirs:
                continue
            visited_dirs.add(dir_key)
            try:
                with os.scandir(current_dir) as entries:
                    items = []
                    for entry in entries:
                        if interrupted(current_dir, count) or len(items) >= max_entries - count:
                            return "", count, False
                        items.append(entry)
                    items.sort(key=lambda entry: entry.name)
            except OSError:
                return "", count, False
            sub_dirs: list[Tuple[Path, str]] = []
            plain_files: list[str] = []
            digest = hashlib.sha256() if inventory is not None else None
            for entry in items:
                entry_path = Path(entry.path)
                if interrupted(entry_path, count):
                    return "", count, False
                if (excluded.contains(entry_path) if follow_symlinks else excluded.contains_plain(entry_path)):
                    continue
                try:
                    st = entry.stat(follow_symlinks=follow_symlinks)
                    is_link = stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in (0xA0000003, 0xA000000C)
                    is_dir = stat.S_ISDIR(st.st_mode) and (follow_symlinks or not is_link)
                    # Windows 目录枚举返回的时间可能滞后，保留一次目录元数据校验。
                    if os.name == "nt" and is_dir:
                        st = os.stat(entry.path, follow_symlinks=follow_symlinks)
                except OSError:
                    return "", count, False
                rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                kind_flag = "L" if is_link else "D" if is_dir else "F"
                record = (
                    f"{kind_flag}|{rel}|{st.st_dev}|{st.st_ino}|{st.st_mode}|"
                    f"{st.st_ctime_ns}|{st.st_mtime_ns}|{st.st_size}\0"
                ).encode("utf-8", "surrogateescape")
                hasher.update(record)
                if digest is not None:
                    digest.update(record)
                    if not is_link and stat.S_ISREG(st.st_mode):
                        plain_files.append(entry.name)
                count += 1
                if count > max_entries:
                    return "", count, False
                if is_dir and recursive and not (inventory is not None and entry.name.startswith(STAGE_PREFIX)):
                    sub_dirs.append((entry_path, rel))
            if inventory is not None and digest is not None:
                inventory[current_dir] = DirectoryListing(
                    digest.hexdigest(), tuple(child.name for child, _ in sub_dirs), tuple(plain_files),
                )
            for sub in reversed(sub_dirs):
                stack.append(sub)

    if progress is not None:
        progress(target, count)
    return hasher.hexdigest(), count, True


@dataclass(frozen=True)
class CachedScanHit:
    payload: Any
    scanned_at: str
    hit_count: int
    from_memory: bool
    tree_fingerprint: str


class ScanCache:
    """SQLite + 内存双层扫描缓存与扫描历史记录。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = Lock()
        self._ready = False
        self._memory: dict[str, tuple[str, str, str, Any, str]] = {}

    def managed_paths(self) -> tuple[Path, ...]:
        return tuple(Path(str(self.path) + suffix) for suffix in ("", "-wal", "-shm", "-journal"))

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=2)
        connection.row_factory = sqlite3.Row
        if self._ready:
            return connection
        try:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS scan_cache (
                    cache_key TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    targets TEXT NOT NULL,
                    options_hash TEXT NOT NULL,
                    tree_fingerprint TEXT NOT NULL,
                    entry_count INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL,
                    scanned_at TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at TEXT NOT NULL DEFAULT ''
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS scan_history (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    targets TEXT NOT NULL,
                    tree_fingerprint TEXT NOT NULL,
                    cached INTEGER NOT NULL DEFAULT 0,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    scanned_at TEXT NOT NULL,
                    message TEXT NOT NULL DEFAULT ''
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS archive_directory_cache (
                    dir_key TEXT NOT NULL,
                    options_hash TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    archives TEXT NOT NULL,
                    scanned_at TEXT NOT NULL,
                    PRIMARY KEY (options_hash, dir_key)
                )"""
            )
            connection.execute("CREATE INDEX IF NOT EXISTS ix_scan_history_time ON scan_history(scanned_at DESC)")
            connection.execute("CREATE INDEX IF NOT EXISTS ix_archive_directory_time ON archive_directory_cache(scanned_at)")
            self._ready = True
            return connection
        except sqlite3.Error:
            connection.close()
            raise

    def preview(
        self, kind: str, data: Mapping[str, Any], service: PreviewService,
        *, context: Mapping[str, Any] | None = None,
    ) -> dict:
        """统一目录预览的缓存策略。过期、已消费或属于旧进程的编号都需要重新扫描。"""

        targets = data.get("target_paths", [data.get("target_path", "")])
        disabled = data.get("disabled_target_paths") or []
        if (not isinstance(targets, list) or not 1 <= len(targets) <= 50
                or not isinstance(disabled, list)
                or any(not isinstance(p, str) or not p.strip() or "\x00" in p for p in targets + disabled)):
            return service.scan(data)
        paths = [Path(item.strip()) for item in targets]
        if any(not path.is_absolute() or path.parent == path or path.is_symlink() for path in paths):
            return service.scan(data)
        options = {key: value for key, value in data.items()
                   if key not in ("_progress_id", "force_rescan", "target_paths", "target_path")}
        if context:
            options["_extra"] = context

        def valid(payload: Any) -> bool:
            if not isinstance(payload, dict):
                return False
            if payload.get("total_count") == 0 and not payload.get("candidates") and not payload.get("groups"):
                return True
            return service.can_reuse_scan(payload.get("scan_id", ""))

        hit, fingerprint, count, complete = self.lookup(
            kind, paths, options, disabled_paths=disabled,
            recursive=kind != "cleanup" or data.get("recursive") is not False,
            accept=valid, force=data.get("force_rescan") is True,
            progress=lambda path, checked: report_progress("正在检查目录变化", checked, path=path, unit="项"),
        )
        if hit is not None:
            return {**hit.payload, "cached": True, "cached_at": hit.scanned_at,
                    "message": "目录无变化，已复用上次扫描结果"}
        result = service.scan(data)
        if complete and not result.get("truncated") and not result.get("warnings"):
            self.store(kind, paths, options, fingerprint, count, result,
                       persist_payload=result.get("total_count") == 0)
        return result

    def lookup(
        self,
        kind: str,
        targets: Sequence[Path | str],
        options: Mapping[str, Any],
        *,
        disabled_paths: Sequence[Path | str] = (),
        recursive: bool = True,
        follow_symlinks: bool = False,
        inventory: Optional[dict[Path, DirectoryListing]] = None,
        allow_persisted: bool = True,
        force: bool = False,
        accept: Callable[[Any], bool] | None = None,
        progress: FingerprintProgress | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> Tuple[Optional[CachedScanHit], str, int, bool]:
        """检查目录是否有变更；无变更时返回缓存命中与指纹信息。"""

        fingerprint, entry_count, complete = compute_tree_fingerprint(
            targets,
            disabled_paths=disabled_paths,
            recursive=recursive,
            follow_symlinks=follow_symlinks,
            inventory=inventory,
            progress=progress,
            cancelled=cancelled,
        )
        if not complete or not fingerprint or (cancelled and cancelled()):
            return None, fingerprint, entry_count, False

        options_hash = _options_digest(options)
        key = _cache_key(kind, targets, options_hash)
        now = _now()

        with self._lock:
            if force:
                self._memory.pop(key, None)
                return None, fingerprint, entry_count, True
            mem = self._memory.get(key)
            if mem is not None and mem[0] == fingerprint and mem[1] == options_hash:
                if accept and not accept(mem[3]):
                    self._memory.pop(key, None)
                    return None, fingerprint, entry_count, True
                scanned_at = mem[2]
                payload = copy.deepcopy(mem[3])
                hit_count = self._record_hit_locked(key, kind, targets, fingerprint, scanned_at, now, _payload_item_count(payload))
                return CachedScanHit(payload, scanned_at, hit_count, True, fingerprint), fingerprint, entry_count, True

            if not allow_persisted:
                return None, fingerprint, entry_count, True

            try:
                with closing(self._connect()) as connection, connection:
                    row = connection.execute(
                        "SELECT tree_fingerprint, options_hash, payload, scanned_at, hit_count FROM scan_cache WHERE cache_key = ?",
                        (key,),
                    ).fetchone()
                    if row is None or row["tree_fingerprint"] != fingerprint or row["options_hash"] != options_hash:
                        return None, fingerprint, entry_count, True
                    payload = json.loads(row["payload"])
                    if accept and not accept(payload):
                        return None, fingerprint, entry_count, True
                    hit_count = int(row["hit_count"]) + 1
                    connection.execute(
                        "UPDATE scan_cache SET hit_count = ?, last_hit_at = ? WHERE cache_key = ?",
                        (hit_count, now, key),
                    )
                    connection.execute(
                        "INSERT INTO scan_history (id, kind, targets, tree_fingerprint, cached, item_count, scanned_at, message) VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                        (
                            uuid.uuid4().hex,
                            kind,
                            json.dumps([str(t) for t in targets[:20]], ensure_ascii=False),
                            fingerprint,
                            _payload_item_count(payload),
                            now,
                            "目录无变更，跳过重复扫描",
                        ),
                    )
                    return CachedScanHit(payload, row["scanned_at"], hit_count, False, fingerprint), fingerprint, entry_count, True
            except (sqlite3.Error, ValueError):
                return None, fingerprint, entry_count, True

    def _record_hit_locked(
        self,
        key: str,
        kind: str,
        targets: Sequence[Path | str],
        fingerprint: str,
        scanned_at: str,
        now: str,
        count: int,
    ) -> int:
        hit_count = 1
        try:
            with closing(self._connect()) as connection, connection:
                row = connection.execute("SELECT hit_count FROM scan_cache WHERE cache_key = ?", (key,)).fetchone()
                if row is not None:
                    hit_count = int(row["hit_count"]) + 1
                    connection.execute(
                        "UPDATE scan_cache SET hit_count = ?, last_hit_at = ? WHERE cache_key = ?",
                        (hit_count, now, key),
                    )
                connection.execute(
                    "INSERT INTO scan_history (id, kind, targets, tree_fingerprint, cached, item_count, scanned_at, message) VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                    (
                        uuid.uuid4().hex,
                        kind,
                        json.dumps([str(t) for t in targets[:20]], ensure_ascii=False),
                        fingerprint,
                        count,
                        now,
                        f"目录无变更，复用 {scanned_at[:19].replace('T', ' ')} 的扫描结果",
                    ),
                )
        except sqlite3.Error:
            pass
        return hit_count

    def store(
        self,
        kind: str,
        targets: Sequence[Path | str],
        options: Mapping[str, Any],
        tree_fingerprint: str,
        entry_count: int,
        payload: Any,
        *,
        persist_payload: bool = True,
        item_count: Optional[int] = None,
        message: str = "",
    ) -> None:
        if not tree_fingerprint:
            return
        options_hash = _options_digest(options)
        key = _cache_key(kind, targets, options_hash)
        now = _now()
        target_list = [str(t) for t in targets[:20]]
        count_value = _payload_item_count(payload) if item_count is None else int(item_count)

        with self._lock:
            self._memory.pop(key, None)
            while len(self._memory) >= MAX_MEMORY_SCANS:
                self._memory.pop(next(iter(self._memory)))
            self._memory[key] = (tree_fingerprint, options_hash, now, copy.deepcopy(payload), kind)
            try:
                encoded = json.dumps(payload, ensure_ascii=False) if persist_payload else ""
                if len(encoded.encode("utf-8")) > MAX_CACHED_JSON_BYTES:
                    encoded = ""
                with closing(self._connect()) as connection, connection:
                    if not encoded:
                        connection.execute("DELETE FROM scan_cache WHERE cache_key = ?", (key,))
                    else:
                        connection.execute(
                            """INSERT INTO scan_cache
                               (cache_key, kind, targets, options_hash, tree_fingerprint, entry_count, payload, scanned_at, hit_count, last_hit_at)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, '')
                               ON CONFLICT(cache_key) DO UPDATE SET
                                   targets=excluded.targets,
                                   options_hash=excluded.options_hash,
                                   tree_fingerprint=excluded.tree_fingerprint,
                                   entry_count=excluded.entry_count,
                                   payload=excluded.payload,
                                   scanned_at=excluded.scanned_at,
                                   hit_count=0,
                                   last_hit_at=''""",
                            (
                                key,
                                kind,
                                json.dumps(target_list, ensure_ascii=False),
                                options_hash,
                                tree_fingerprint,
                                entry_count,
                                encoded,
                                now,
                            ),
                        )
                    connection.execute(
                        "INSERT INTO scan_history (id, kind, targets, tree_fingerprint, cached, item_count, scanned_at, message) VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
                        (
                            uuid.uuid4().hex,
                            kind,
                            json.dumps(target_list, ensure_ascii=False),
                            tree_fingerprint,
                            count_value,
                            now,
                            message or "完成目录扫描并记录基线",
                        ),
                    )
            except sqlite3.Error:
                pass

    def invalidate(self, kind: Optional[str] = None) -> None:
        with self._lock:
            if kind is None:
                self._memory.clear()
            else:
                for key in [k for k, v in self._memory.items() if v[4] == kind]:
                    self._memory.pop(key, None)

    def open_directory_index(
        self, options: Mapping[str, Any], inventory: dict[Path, DirectoryListing],
    ) -> ArchiveDirectoryIndex:
        """按本次目录取缓存，避免扫描一个文件夹就加载所有历史路径。"""

        digest = _options_digest(options)
        entries: dict[str, tuple[str, str]] = {}
        keys = [directory_key(path) for path in inventory][:MAX_DIRECTORY_CACHE_ROWS]
        with self._lock:
            try:
                with closing(self._connect()) as connection:
                    for offset in range(0, len(keys), 400):
                        batch = keys[offset:offset + 400]
                        placeholders = ",".join("?" for _ in batch)
                        rows = connection.execute(
                            "SELECT dir_key, fingerprint, archives FROM archive_directory_cache "
                            f"WHERE options_hash = ? AND dir_key IN ({placeholders})",
                            (digest, *batch),
                        )
                        for row in rows:
                            entries[row["dir_key"]] = row["fingerprint"], row["archives"]
            except (sqlite3.Error, OSError, UnicodeError):
                pass
        return ArchiveDirectoryIndex(inventory, entries, lambda rows: self._save_directories(digest, rows))

    def _save_directories(self, digest: str, rows: list[tuple[str, str, str]]) -> int:
        now = _now()
        with self._lock:
            try:
                with closing(self._connect()) as connection, connection:
                    connection.executemany(
                        """INSERT OR REPLACE INTO archive_directory_cache
                           (options_hash, dir_key, fingerprint, archives, scanned_at) VALUES (?, ?, ?, ?, ?)""",
                        ((digest, *row, now) for row in rows),
                    )
                    connection.execute(
                        """DELETE FROM archive_directory_cache WHERE rowid IN (
                               SELECT rowid FROM archive_directory_cache
                               ORDER BY scanned_at DESC, rowid DESC LIMIT -1 OFFSET ?)""",
                        (MAX_DIRECTORY_CACHE_ROWS,),
                    )
                return len(rows)
            except (sqlite3.Error, OSError, UnicodeError):
                return 0

    def recent_history(self, limit: int = 30, kind: str = "") -> list[dict[str, Any]]:
        with self._lock:
            try:
                with closing(self._connect()) as connection:
                    if kind:
                        rows = connection.execute(
                            "SELECT * FROM scan_history WHERE kind = ? ORDER BY scanned_at DESC LIMIT ?",
                            (kind, limit),
                        ).fetchall()
                    else:
                        rows = connection.execute(
                            "SELECT * FROM scan_history ORDER BY scanned_at DESC LIMIT ?",
                            (limit,),
                        ).fetchall()
                    return [
                        {
                            "id": row["id"],
                            "kind": row["kind"],
                            "targets": json.loads(row["targets"]),
                            "cached": bool(row["cached"]),
                            "item_count": int(row["item_count"]),
                            "scanned_at": row["scanned_at"],
                            "message": row["message"],
                        }
                        for row in rows
                    ]
            except sqlite3.Error:
                return []


def _payload_item_count(payload: Any) -> int:
    if isinstance(payload, Mapping):
        for key in ("total_count", "total", "file_count"):
            if isinstance(payload.get(key), int):
                return payload[key]
        for key in ("archives", "candidates", "groups"):
            if isinstance(payload.get(key), (list, tuple)):
                return len(payload[key])
    elif isinstance(payload, (list, tuple)):
        return len(payload)
    return 0

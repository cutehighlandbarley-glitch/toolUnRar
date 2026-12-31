"""提供内容去重、批量命名、分类、空目录清理和可追溯撤销。"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import threading
import time
import uuid
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Sequence, Tuple

from .path_selection import PathExclusions, disabled_paths_from_data, is_link_or_unreadable, plain_path
from .file_moves import rename_no_replace
from .progress import report_progress, report_bytes


MAX_FILES = 20000
MAX_ACTIONS = 5000
MAX_DIRECTORY_ENTRIES = 20000


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def file_snapshot(
    path: Path, *, cancelled: Optional[Callable[[], bool]] = None,
    on_read: Optional[Callable[[int, int], None]] = None,
) -> Dict[str, object]:
    """计算稳定的文件身份和内容摘要，读取期间发生变化则拒绝执行。"""

    path = plain_path(path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("不是普通文件：{0}".format(path))
    digest = hashlib.sha256()
    read_bytes = 0
    report_bytes(0, before.st_size, path)
    with path.open("rb") as stream:
        while True:
            if cancelled and cancelled():
                raise InterruptedError("已停止文件校验")
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            read_bytes += len(chunk)
            if on_read:
                on_read(read_bytes, before.st_size)
            report_bytes(read_bytes, before.st_size, path)
    after = path.stat()
    identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
    if identity(before) != identity(after):
        raise ValueError("文件在读取期间发生变化：{0}".format(path))
    return {"size": after.st_size, "mtime_ns": after.st_mtime_ns,
            "device": after.st_dev, "inode": after.st_ino, "sha256": digest.hexdigest()}


def directory_snapshot(path: Path, *, with_content: bool = True) -> Dict[str, object]:
    """记录完整目录树；预览只读身份信息，执行和撤销另外校验文件内容。"""

    path = plain_path(path)

    def manifest(content):
        entries = []
        pending = [path]
        while pending:
            current = plain_path(pending.pop())
            metadata = current.stat()
            entry = {"path": current.relative_to(path).as_posix(), "device": metadata.st_dev,
                     "inode": metadata.st_ino, "mtime_ns": metadata.st_mtime_ns}
            if stat.S_ISDIR(metadata.st_mode):
                entry["kind"] = "directory"
                pending.extend(sorted(current.iterdir(), reverse=True))
            elif stat.S_ISREG(metadata.st_mode):
                entry.update(kind="file", size=metadata.st_size)
                if content:
                    snapshot = file_snapshot(current)
                    if any(snapshot[key] != entry[key] for key in ("device", "inode", "mtime_ns", "size")):
                        raise ValueError("文件夹内容在读取期间发生变化，请重新扫描")
                    entry["sha256"] = snapshot["sha256"]
            else:
                raise ValueError("文件夹含有非普通文件，不进行整体移动")
            entries.append(entry)
            if len(entries) + len(pending) > MAX_DIRECTORY_ENTRIES:
                raise ValueError("文件夹项目过多，请分批整理")
        if entries[0]["kind"] != "directory":
            raise ValueError("源文件夹已变化或不存在")
        return entries

    entries = manifest(with_content)
    metadata_entries = [{key: value for key, value in entry.items() if key != "sha256"} for entry in entries]
    if metadata_entries != manifest(False):
        raise ValueError("文件夹内容在读取期间发生变化，请重新扫描")
    return {"type": "directory", "entries": entries,
            "size": sum(entry.get("size", 0) for entry in entries)}


def directory_metadata(snapshot: Mapping[str, object]) -> Dict[str, object]:
    """从完整目录快照提取元数据视图，不重新读取文件内容。"""

    return {**snapshot, "entries": [{key: value for key, value in entry.items() if key != "sha256"}
                                     for entry in snapshot["entries"]]}


def file_identity_expected(identity: Tuple[int, int, int, int]) -> Dict[str, object]:
    """把只读预览的身份转为执行条件；移动时仍建立完整内容摘要用于撤销。"""

    return dict(zip(("device", "inode", "size", "mtime_ns"), identity), type="file_identity")


def _file_metadata(path: Path) -> Dict[str, object]:
    """检查普通文件身份，用于已完成内容校验后的同盘迁移复核。"""

    metadata = plain_path(path).stat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError("不是普通文件：{0}".format(path))
    return {"size": metadata.st_size, "mtime_ns": metadata.st_mtime_ns,
            "device": metadata.st_dev, "inode": metadata.st_ino}


def _matches_file_metadata(actual: Mapping[str, object], expected: Mapping[str, object]) -> bool:
    return all(actual.get(key) == expected.get(key) for key in ("size", "mtime_ns", "device", "inode"))


def group_snapshot(path: Path) -> Dict[str, object]:
    """保留操作日志的原始格式，兼容旧版撤销记录。"""

    summary, _ = tree_identity(path, organizing=True)
    return summary


def tree_identity(path: Path, *, organizing: bool = False) -> Tuple[Dict[str, object], int]:
    """遍历一次，核对目录结构、子项身份和最新修改时间，不跟随联接或跨设备。"""
    path = plain_path(path)
    initial = path.lstat()
    device, newest = initial.st_dev, initial.st_mtime_ns
    digest = hashlib.sha256()
    pending = [path]
    files = folders = size = 0
    while pending:
        current = pending.pop()
        info = current.lstat()
        newest = max(newest, info.st_mtime_ns)
        if (info.st_dev != device or stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & 0x400):
            raise ValueError("目录内有链接、联接点或跨设备路径")
        if stat.S_ISDIR(info.st_mode):
            if organizing and current.name.casefold() in {".git", ".sync", "@eadir", "@recycle", "#recycle", "$recycle.bin"}:
                raise ValueError("目录含系统或同步管理路径")
            folders += 1
            pending.extend(sorted(current.iterdir(), reverse=True))
        elif stat.S_ISREG(info.st_mode):
            if organizing and current.name.casefold().endswith((".xltd", ".bc!", ".!qb", ".!ut", ".aria2", ".part",
                                                  ".crdownload", ".download", ".downloading", ".partial")):
                raise ValueError("存在未完成下载")
            files += 1
            size += info.st_size
        else:
            raise ValueError("不处理特殊文件")
        # 顶层对象重命名会更新自身的状态变更时间，子项不应发生任何变化。
        row = (current.relative_to(path).as_posix(), info.st_dev, info.st_ino, info.st_mode,
               info.st_size, info.st_mtime_ns, info.st_ctime_ns if current != path else None)
        digest.update(json.dumps(row, ensure_ascii=False).encode("utf-8") + b"\n")
    return {"type": "group", "files": files, "folders": folders, "size": size, "manifest": digest.hexdigest()}, newest


def move_group(source: Path, destination: Path, expected: Mapping[str, object]) -> Dict[str, object]:
    """整组移动只允许同盘无覆盖改名。撤销时使用相同约束。"""
    source, destination = plain_path(source), plain_path(destination)
    collapse = source.parent == destination
    restore = destination.parent == source
    if (source.name != destination.name or source == destination
            or (not collapse and os.path.lexists(destination))
            or (not restore and source in destination.parents)
            or (not collapse and destination in source.parents)):
        raise ValueError("原名发生变化、路径嵌套或目标已存在")
    if not expected.get("files") or group_snapshot(source) != expected:
        raise ValueError("原项目为空或自预览以来发生变化")
    if collapse or restore:
        if not source.is_dir():
            raise ValueError("仅目录可以收缩同名外层")
        if collapse:
            check_wrapper(source)
        _move_nested_entry(source, destination)
        if group_snapshot(destination) != expected:
            raise ValueError("同名目录归位后结构变化，请核对")
        return dict(expected)
    destination.parent.mkdir(parents=True, exist_ok=True)
    plain_path(destination.parent)
    if source.lstat().st_dev != destination.parent.stat().st_dev:
        raise ValueError("整组归位不支持跨盘移动")
    try:
        rename_no_replace(source, destination)
    except NotImplementedError as exc:
        raise ValueError("系统不支持无覆盖改名，已跳过") from exc
    if os.path.lexists(source) or group_snapshot(destination) != expected:
        raise ValueError("移动后目录或文件身份发生变化，请核对两个位置")
    return dict(expected)


def move_directory_exclusive(source: Path, destination: Path, expected: Mapping[str, object]) -> Dict[str, object]:
    """同盘整体重命名目录；嵌套外壳的收缩与撤销通过中转完成，不合并目录。"""

    source, destination = plain_path(source), plain_path(destination)
    verified = directory_snapshot(source)
    # 提取预览只含元数据；历史撤销则要求完整摘要吻合，两者均在移动前完整读取一次。
    has_content = all(entry["kind"] != "file" or "sha256" in entry for entry in expected["entries"])
    if (verified if has_content else directory_metadata(verified)) != dict(expected):
        raise ValueError("源文件夹已变化，请重新预览")
    if source == destination:
        raise ValueError("不能移动到自身")
    if destination in source.parents or source in destination.parents:
        _move_nested_entry(source, destination)
    else:
        if os.path.lexists(destination):
            raise ValueError("目标已有同名项目，未覆盖")
        destination.parent.mkdir(parents=True, exist_ok=True)
        plain_path(destination.parent)
        _rename_exclusively(source, destination)
    if directory_snapshot(destination, with_content=False) != directory_metadata(verified):
        raise ValueError("文件夹在移动期间变化，目标已保留，请核对文件")
    return verified


def check_wrapper(source: Path) -> None:
    """只收缩与内层完全同名、权限一致且没有其他内容的外层。"""
    outer = plain_path(source.parent)
    source = plain_path(source)
    if source.name != outer.name or not source.is_dir() or list(outer.iterdir()) != [source]:
        raise ValueError("同名外层不再只有一个子目录")
    # Python 3.10、3.11 的 WindowsPath 尚未实现 is_mount。
    if os.path.ismount(source) or os.path.ismount(outer):
        raise ValueError("不收缩挂载点")
    attrs = ("st_mode", "st_dev", "st_uid", "st_gid")
    inner_stat, outer_stat = source.stat(), outer.stat()
    if any(getattr(inner_stat, k) != getattr(outer_stat, k) for k in attrs):
        raise ValueError("同名内外层的所有者、设备或权限不同")


def _rename_exclusively(source: Path, destination: Path) -> None:
    """移动及回滚都禁止覆盖其他进程新建的同名目录。"""

    try:
        rename_no_replace(source, destination)
    except NotImplementedError as exc:
        raise ValueError("当前文件系统不支持无覆盖改名，已停止移动") from exc


def _move_nested_entry(source: Path, destination: Path) -> None:
    """安全收缩或还原多层外壳；仅删除已校验身份的空目录，中断时尽量原路恢复。"""

    collapse = destination in source.parents
    wrappers = []
    current = source.parent if collapse else destination.parent
    boundary = destination if collapse else source
    child = source
    while True:
        plain_path(current)
        if collapse:
            if list(current.iterdir()) != [child]:
                raise ValueError("外层文件夹内容已变化，请重新扫描")
            metadata = current.stat()
            identity = (metadata.st_dev, metadata.st_ino)
        else:
            identity = None
        wrappers.append((current, identity))
        if current == boundary:
            break
        child, current = current, current.parent
    staging = boundary.parent / (".toolUnRar-moving-" + uuid.uuid4().hex)
    removed, created = [], []

    _rename_exclusively(source, staging)
    try:
        if collapse:
            for wrapper, identity in wrappers:
                plain_path(wrapper)
                metadata = wrapper.stat()
                if (metadata.st_dev, metadata.st_ino) != identity:
                    raise ValueError("外层目录身份已变化，中止移动")
                wrapper.rmdir()
                removed.append(wrapper)
        else:
            for wrapper, _ in reversed(wrappers):
                plain_path(wrapper)
                wrapper.mkdir()
                created.append(wrapper)
        if os.path.lexists(destination):
            raise ValueError("目标已有同名项目，未覆盖")
        _rename_exclusively(staging, destination)
    except (OSError, ValueError) as error:
        try:
            for wrapper in reversed(created):
                plain_path(wrapper)
                wrapper.rmdir()
            for wrapper in reversed(removed):
                plain_path(wrapper)
                wrapper.mkdir()
            if not os.path.lexists(source):
                plain_path(source)
                _rename_exclusively(staging, source)
        except (OSError, ValueError):
            pass
        if staging.exists():
            raise ValueError("移动未完成，文件夹已保留在中转位置：{0}；原因：{1}".format(staging, error)) from error
        raise


def available_path(path: Path) -> Path:
    """保留已有文件，为冲突项目生成新的目标名称。"""

    if not path.exists():
        return path
    for number in range(1, 10001):
        candidate = path.with_name("{0} ({1}){2}".format(path.stem, number, path.suffix))
        if not candidate.exists():
            return candidate
    raise ValueError("无法生成不冲突的文件名")


def move_exclusive(source: Path, destination: Path, expected: Mapping[str, object]) -> Dict[str, object]:
    """完整校验一次后优先同盘无覆盖迁移；不支持时回退到校验复制。"""

    source, destination = plain_path(source), plain_path(destination)
    verified = file_snapshot(source)
    identity_only = expected.get("type") == "file_identity"
    matches = _matches_file_metadata(verified, expected) if identity_only else verified == dict(expected)
    if not matches:
        raise ValueError("源文件已变化，请重新预览")
    if source == destination:
        raise ValueError("不能移动到自身")
    if destination in source.parents or source in destination.parents:
        _move_nested_entry(source, destination)
        if not _matches_file_metadata(_file_metadata(destination), verified):
            raise ValueError("文件在移动期间变化，目标已保留，请核对文件")
        return verified
    destination.parent.mkdir(parents=True, exist_ok=True)
    plain_path(destination.parent)
    if os.path.lexists(destination):
        raise ValueError("目标已有同名项目，未覆盖")
    if not _matches_file_metadata(_file_metadata(source), verified):
        raise ValueError("源文件在移动前变化，源文件已保留")
    try:
        rename_no_replace(source, destination)
    except NotImplementedError:
        pass
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", None) != 17:
            raise
    else:
        if not _matches_file_metadata(_file_metadata(destination), verified):
            raise ValueError("文件在移动期间变化，目标已保留，请核对文件")
        return verified
    created = False
    created_identity = None
    try:
        with destination.open("xb") as output:
            created = True
            metadata = os.fstat(output.fileno())
            created_identity = (metadata.st_dev, metadata.st_ino)
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, output, 1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        shutil.copystat(source, destination)
        copied = file_snapshot(destination)
        if copied["sha256"] != verified["sha256"] or copied["size"] != verified["size"]:
            raise ValueError("复制内容校验失败，源文件已保留")
        if file_snapshot(source) != verified:
            raise ValueError("源文件在移动期间变化，源文件已保留")
        source.unlink()
        return copied
    except Exception:
        if created and source.exists():
            try:
                metadata = destination.lstat()
                if (metadata.st_dev, metadata.st_ino) == created_identity:
                    destination.unlink()
            except OSError:
                pass
        raise


class OperationJournal:
    """把移动意图和实际结果持久化；撤销仅接受本机记录且不覆盖文件。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with closing(self._connect()) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL, destination TEXT NOT NULL, snapshot TEXT NOT NULL, state TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def managed_paths(self) -> Tuple[Path, ...]:
        return tuple(Path(str(self.path) + suffix) for suffix in ("", "-wal", "-shm", "-journal"))

    def move(self, source: Path, destination: Path, snapshot: Mapping[str, object], kind: str, batch_id: str) -> str:
        """先登记意图；发生异常时保留失败记录，不伪报成功。"""

        operation_id = uuid.uuid4().hex
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("INSERT INTO operations VALUES (?, ?, ?, ?, ?, ?, 'pending', '', ?, ?)",
                               (operation_id, batch_id, kind, str(source), str(destination), json.dumps(dict(snapshot)), now_text(), now_text()))
            connection.commit()
            try:
                if kind == "organize":
                    actual = move_group(source, destination, snapshot)
                elif snapshot.get("type") == "directory":
                    actual = move_directory_exclusive(source, destination, snapshot)
                else:
                    actual = move_exclusive(source, destination, snapshot)
                connection.execute("UPDATE operations SET state='done', snapshot=?, updated_at=? WHERE id=?", (json.dumps(actual), now_text(), operation_id))
            except Exception as error:
                connection.execute("UPDATE operations SET state='failed', message=?, updated_at=? WHERE id=?", (str(error), now_text(), operation_id))
                # 异常在提交日志后重新抛出，避免事务回滚丢失失败记录。
                failure = error
            else:
                failure = None
        if failure is not None:
            raise failure
        return operation_id

    def remove_directory(self, path: Path, snapshot: Mapping[str, object], batch_id: str) -> str:
        """先持久化删除意图，再删除仍保持同一身份的空目录。"""

        path = plain_path(path)
        operation_id = uuid.uuid4().hex
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute("INSERT INTO operations VALUES (?, ?, 'empty', ?, '', ?, 'pending', '', ?, ?)",
                               (operation_id, batch_id, str(path), json.dumps(dict(snapshot)), now_text(), now_text()))
            connection.commit()
            try:
                metadata = path.stat()
                if {"inode": metadata.st_ino, "device": metadata.st_dev} != dict(snapshot):
                    raise ValueError("目录身份已变化")
                path.rmdir()
                connection.execute("UPDATE operations SET state='done', updated_at=? WHERE id=?", (now_text(), operation_id))
                failure = None
            except (OSError, ValueError) as error:
                connection.execute("UPDATE operations SET state='failed', message=?, updated_at=? WHERE id=?", (str(error), now_text(), operation_id))
                failure = error
        if failure is not None:
            raise failure
        return operation_id

    def recent(self) -> Dict[str, object]:
        with self._lock, closing(self._connect()) as connection:
            rows = connection.execute("SELECT id, batch_id, kind, source, destination, state, message, created_at, updated_at FROM operations ORDER BY created_at DESC, rowid DESC LIMIT 100").fetchall()
        return {"operations": [dict(row) for row in rows]}

    def undo(self, ids: Sequence[str]) -> Dict[str, object]:
        if not isinstance(ids, list) or not ids or len(ids) > MAX_ACTIONS or any(not isinstance(item, str) for item in ids):
            raise ValueError("请提供需要撤销的操作列表")
        results = []
        with self._lock, closing(self._connect()) as connection, connection:
            for operation_id in dict.fromkeys(ids):
                row = connection.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
                try:
                    if row is None or row["state"] != "done":
                        raise ValueError("操作不存在或已经撤销")
                    source = plain_path(Path(row["source"]))
                    destination = plain_path(Path(row["destination"])) if row["kind"] != "empty" else None
                    # 同名外壳收缩后，原路径可能落在当前内容内部；整体中转会先腾出该位置。
                    if source.exists() and (destination is None or destination not in source.parents):
                        raise ValueError("原位置已有同名项目，未覆盖")
                    if row["kind"] == "empty":
                        if not source.parent.is_dir():
                            raise ValueError("原父目录已不存在，不能恢复空目录")
                        source.mkdir()
                    else:
                        expected = json.loads(row["snapshot"])
                        if row["kind"] == "organize":
                            move_group(destination, source, expected)
                        elif expected.get("type") == "directory":
                            move_directory_exclusive(destination, source, expected)
                        else:
                            move_exclusive(destination, source, expected)
                    connection.execute("UPDATE operations SET state='undone', updated_at=? WHERE id=?", (now_text(), operation_id))
                    results.append({"id": operation_id, "status": "undone", "message": "已撤销"})
                except (OSError, ValueError) as error:
                    results.append({"id": operation_id, "status": "failed", "message": str(error)})
        return {"results": results, "succeeded": sum(item["status"] == "undone" for item in results), "failed": sum(item["status"] == "failed" for item in results)}


class LocalFileTools:
    """扫描快照与执行命令分离，普通文件不自动删除、不按同名去重。"""

    def __init__(self, journal: OperationJournal, quarantine_provider, excluded: Sequence[Path] = ()) -> None:
        self.journal = journal
        self._quarantine_provider = quarantine_provider
        self._excluded = tuple(Path(path).resolve() for path in excluded)
        self._scans: Dict[str, Dict[str, object]] = {}
        self._lock = threading.RLock()

    _SCAN_TTL = 1800

    def can_reuse_scan(self, scan_id: str) -> bool:
        with self._lock:
            scan = self._scans.get(scan_id)
            return scan is not None and time.monotonic() - scan["created"] < self._SCAN_TTL

    @staticmethod
    def _protected(path: Path, managed: PathExclusions) -> bool:
        return managed.contains_plain(path) or any(
            os.path.normcase(name) in (".git", ".hg", ".svn") for name in path.parts
        )

    @property
    def protected_paths(self) -> Tuple[Path, ...]:
        return self._excluded

    def _targets(self, data: Mapping[str, object], managed: PathExclusions) -> Tuple[Path, ...]:
        values = data.get("target_paths")
        if not isinstance(values, list) or not 1 <= len(values) <= 50 or any(not isinstance(item, str) for item in values):
            raise ValueError("请提供 1～50 个待处理文件夹")
        excluded = PathExclusions(disabled_paths_from_data(data.get("disabled_target_paths", [])))
        targets = tuple(dict.fromkeys(plain_path(Path(value.strip())) for value in values if value.strip() and not excluded.contains(Path(value.strip()))))
        if not targets:
            raise ValueError("请至少添加并启用一个待处理文件夹")
        if not targets or any(not item.is_dir() or item.parent == item or self._protected(item, managed) for item in targets):
            raise ValueError("目标必须是普通文件夹，不能是磁盘根目录或程序管理目录")
        return tuple(path for path in targets if not any(parent != path and parent in path.parents for parent in targets))

    def scan(self, data: Mapping[str, object]) -> Dict[str, object]:
        mode = str(data.get("mode", "duplicates"))
        if mode not in ("duplicates", "rename", "classify", "empty"):
            raise ValueError("文件工具类型无效")
        # 每轮只读取一次配置，执行前再读取并复核，避免大目录逐文件打开设置文件。
        quarantine = self._quarantine_provider().resolve()
        managed = PathExclusions((*self._excluded, quarantine))
        targets = self._targets(data, managed)
        disabled = disabled_paths_from_data(data.get("disabled_target_paths", []))
        excluded = PathExclusions(disabled)
        files, directories, warnings = [], [], []
        truncated = False
        report_progress("盘点文件与目录", unit="个文件")
        for target in targets:
            for root, names, filenames in os.walk(target, followlinks=False, onerror=lambda error: warnings.append(str(error))):
                directory = Path(root)
                report_progress("盘点文件与目录", len(files), path=directory, detail="已发现 {0} 个目录".format(len(directories)), unit="个文件")
                names[:] = sorted(
                    name for name in names if not is_link_or_unreadable(directory / name)
                    and not excluded.contains_plain(directory / name) and not self._protected(directory / name, managed)
                )
                directories.append(directory)
                if len(directories) >= MAX_FILES:
                    truncated = True
                    break
                for name in sorted(filenames):
                    path = directory / name
                    if is_link_or_unreadable(path) or excluded.contains_plain(path) or self._protected(path, managed):
                        continue
                    files.append(path)
                    if len(files) >= MAX_FILES:
                        truncated = True
                        break
                if truncated:
                    break
            if truncated:
                break
        candidates, groups = [], []
        def candidate(path: Path, destination: Path, extra=None):
            item = {"id": uuid.uuid4().hex, "source": str(path), "destination": str(destination), "snapshot": file_snapshot(path)}
            item.update(extra or {})
            return item
        if mode == "duplicates":
            by_size = defaultdict(list)
            for index, path in enumerate(files):
                report_progress("按大小筛选重复文件", index, len(files), path, unit="个文件")
                try:
                    by_size[path.stat().st_size].append(path)
                except OSError as error:
                    warnings.append(str(error))
            for paths in by_size.values():
                if len(paths) < 2:
                    continue
                by_digest = defaultdict(list)
                for index, path in enumerate(paths):
                    report_progress("完整校验重复内容", index, len(paths), path, "正在核对同大小文件的 SHA-256", "个同大小文件")
                    try:
                        item = candidate(path, quarantine / path.name)
                        by_digest[item["snapshot"]["sha256"]].append(item)
                    except (OSError, ValueError) as error:
                        warnings.append(str(error))
                for same in by_digest.values():
                    # 硬链接是同一文件身份，不视作可释放空间的独立副本。
                    unique = {(item["snapshot"]["device"], item["snapshot"]["inode"]): item for item in same}
                    same = list(unique.values())
                    if len(same) > 1:
                        group_id = uuid.uuid4().hex
                        for item in same:
                            item["group_id"] = group_id
                        groups.append({"id": group_id, "files": same, "keeper_id": same[0]["id"], "size": same[0]["snapshot"]["size"]})
                        candidates.extend(same)
        elif mode == "empty":
            for index, directory in enumerate(sorted(directories, key=lambda path: len(path.parts), reverse=True)):
                report_progress("检查空目录", index, len(directories), directory, unit="个目录")
                if directory in targets or excluded.protects_descendant(directory) or self._protected(directory, managed):
                    continue
                try:
                    if any(directory.iterdir()):
                        continue
                    metadata = directory.stat()
                except OSError as error:
                    warnings.append(str(error))
                    continue
                candidates.append({"id": uuid.uuid4().hex, "source": str(directory), "destination": "",
                                   "snapshot": {"inode": metadata.st_ino, "device": metadata.st_dev}})
        else:
            find, replacement, prefix = (data.get(key, "") for key in ("find", "replacement", "prefix"))
            if any(not isinstance(value, str) for value in (find, replacement, prefix)):
                raise ValueError("命名参数必须是文本")
            numbering = data.get("numbering", False)
            if not isinstance(numbering, bool):
                raise ValueError("编号选项必须是布尔值")
            for index, path in enumerate(files, 1):
                report_progress("生成命名或分类预览", index - 1, len(files), path, unit="个文件")
                if mode == "rename":
                    stem = path.stem.replace(find, replacement) if find else path.stem
                    name = prefix + ("{0:04d}_".format(index) if numbering else "") + stem + path.suffix
                    if not name or any(character in name for character in '/\\\x00<>:"|?*') or name in (".", "..") or name.endswith((".", " ")):
                        raise ValueError("生成的文件名包含无效字符")
                    destination = path.with_name(name)
                else:
                    category = path.suffix.lower().lstrip(".") or "无后缀"
                    target = next(root for root in targets if root in path.parents)
                    destination = target / category / path.name
                if destination != path and not excluded.contains(destination):
                    try:
                        candidates.append(candidate(path, destination))
                    except (OSError, ValueError) as error:
                        warnings.append(str(error))
        if len(candidates) > MAX_ACTIONS:
            raise ValueError("候选项目超过 5000 项，请缩小扫描范围")
        scan_id = uuid.uuid4().hex
        snapshot = {"scan_id": scan_id, "mode": mode, "candidates": candidates, "groups": groups, "warnings": warnings[:50], "truncated": truncated, "created": time.monotonic(), "disabled_target_paths": [str(path) for path in disabled]}
        with self._lock:
            self._scans = {key: value for key, value in self._scans.items() if time.monotonic() - value["created"] < self._SCAN_TTL}
            self._scans[scan_id] = snapshot
            while len(self._scans) > 10:
                self._scans.pop(next(iter(self._scans)))
        return {**snapshot, "total_count": len(groups) if mode == "duplicates" else len(candidates)}

    def apply(self, data: Mapping[str, object]) -> Dict[str, object]:
        with self._lock:
            scan = self._scans.pop(str(data.get("scan_id", "")), None)
            if scan is None or time.monotonic() - scan["created"] >= self._SCAN_TTL:
                raise ValueError("预览已失效，请重新扫描")
            ids = data.get("selected_ids", [])
            if not isinstance(ids, list) or not ids or len(ids) > MAX_ACTIONS:
                raise ValueError("请至少选择一项")
            by_id = {item["id"]: item for item in scan["candidates"]}
            if any(not isinstance(item, str) or item not in by_id for item in ids):
                raise ValueError("选中项目不属于当前预览")
            keepers = data.get("keepers", {})
            if not isinstance(keepers, dict):
                raise ValueError("保留文件配置无效")
            keeper_items = {}
            for group in scan["groups"]:
                keeper_id = keepers.get(group["id"], group["keeper_id"])
                if keeper_id not in {item["id"] for item in group["files"]}:
                    raise ValueError("保留文件必须属于对应重复组")
                keeper_items[group["id"]] = by_id[keeper_id]
            results, batch_id = [], uuid.uuid4().hex
            quarantine = self._quarantine_provider().resolve()
            managed = PathExclusions((*self._excluded, quarantine))
            excluded = PathExclusions(Path(path) for path in scan.get("disabled_target_paths", []))
            selected = tuple(dict.fromkeys(ids))
            for index, item_id in enumerate(selected):
                item = by_id[item_id]
                source = Path(item["source"])
                report_progress("执行选中文件操作", index, len(selected), source)
                try:
                    plain_path(source)
                    if excluded.contains(source) or (scan["mode"] == "empty" and excluded.protects_descendant(source)):
                        raise ValueError("路径已关闭，不处理其中的文件")
                    if self._protected(source, managed):
                        raise ValueError("不能处理程序管理文件")
                    if scan["mode"] == "empty":
                        operation_id = self.journal.remove_directory(source, item["snapshot"], batch_id)
                        destination = ""
                    else:
                        if scan["mode"] == "duplicates":
                            keeper = keeper_items[item["group_id"]]
                            if item_id == keeper["id"]:
                                results.append({"id": item_id, "status": "kept", "source": str(source), "message": "已保留"})
                                continue
                            if file_snapshot(Path(keeper["source"])) != keeper["snapshot"]:
                                raise ValueError("保留文件已变化或不存在，未移动重复项")
                            destination = quarantine / source.name
                            if Path(item["destination"]) != destination:
                                raise ValueError("隔离目录已更改，请重新预览")
                        else:
                            destination = Path(item["destination"])
                        if self._protected(destination, managed) and scan["mode"] != "duplicates":
                            raise ValueError("不能移动到程序管理目录")
                        destination = available_path(plain_path(destination))
                        if scan["mode"] != "duplicates" and self._protected(destination, managed):
                            raise ValueError("新文件名与程序管理文件冲突")
                        if excluded.contains(destination):
                            raise ValueError("不能移动到已关闭的路径")
                        operation_id = self.journal.move(source, destination, item["snapshot"], scan["mode"], batch_id)
                    results.append({"id": item_id, "operation_id": operation_id, "status": "done", "source": str(source), "destination": str(destination)})
                except (OSError, ValueError) as error:
                    results.append({"id": item_id, "status": "failed", "source": str(source), "message": str(error)})
            report_progress("执行选中文件操作", len(selected), len(selected), detail="正在汇总执行结果与操作记录")
            return {"batch_id": batch_id, "results": results, "succeeded": sum(item["status"] == "done" for item in results), "failed": sum(item["status"] == "failed" for item in results)}

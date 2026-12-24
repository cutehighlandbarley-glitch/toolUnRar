"""提供统一垃圾文件夹统计、安全快照、恢复和永久删除能力。"""

from __future__ import annotations

import os
import shutil
import stat
import threading
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .cleanup import CleanupError, CleanupSafetyError, validate_quarantine_directory
from .download_junk import identity, stable_sha256
from .junk_library import JunkLibrary, JunkLibraryError


MAX_QUARANTINE_ITEMS = 2000
QUARANTINE_SNAPSHOT_TTL_SECONDS = 30 * 60
QuarantineFingerprint = Tuple[int, ...]


class QuarantineError(CleanupError):
    """垃圾文件夹无法安全读取或操作时抛出的异常。"""


@dataclass(frozen=True)
class QuarantineItem:
    """表示一次垃圾文件夹快照中的顶层项目。"""

    item_id: str
    path: Path
    name: str
    kind: str
    size: int
    child_count: int
    modified_ns: int
    fingerprint: QuarantineFingerprint
    move_log_id: Optional[int] = None
    original_path: Optional[Path] = None

    @property
    def restorable(self) -> bool:
        return self.move_log_id is not None and self.original_path is not None

    def to_mapping(self) -> Dict[str, Any]:
        return {
            "id": self.item_id,
            "name": self.name,
            "kind": self.kind,
            "size": self.size,
            "child_count": self.child_count,
            "modified_at": datetime.fromtimestamp(
                self.modified_ns / 1_000_000_000,
                tz=timezone.utc,
            ).isoformat(timespec="seconds"),
            "destination_path": str(self.path),
            "original_path": str(self.original_path) if self.original_path else "",
            "restorable": self.restorable,
            "tracked": self.move_log_id is not None,
        }


@dataclass(frozen=True)
class QuarantineSnapshot:
    """保存垃圾文件夹列表及其不可伪造的服务端项目编号。"""

    snapshot_id: str
    directory: Path
    items: Tuple[QuarantineItem, ...]
    warnings: Tuple[str, ...]
    truncated: bool
    created_at: float

    def to_mapping(
        self,
        retention_days: int,
        management_logs: Sequence[Dict[str, object]],
    ) -> Dict[str, Any]:
        oldest_ns = min((item.modified_ns for item in self.items), default=0)
        return {
            "snapshot_id": self.snapshot_id,
            "directory": str(self.directory),
            "items": [item.to_mapping() for item in self.items],
            "total_count": len(self.items),
            "total_size": sum(item.size for item in self.items),
            "restorable_count": sum(item.restorable for item in self.items),
            "untracked_count": sum(not item.restorable for item in self.items),
            "oldest_at": (
                datetime.fromtimestamp(
                    oldest_ns / 1_000_000_000,
                    tz=timezone.utc,
                ).isoformat(timespec="seconds")
                if oldest_ns
                else ""
            ),
            "retention_days": retention_days,
            "warnings": list(self.warnings),
            "truncated": self.truncated,
            "management_logs": list(management_logs),
        }


def _path_key(path: Path) -> str:
    """生成适合当前平台比较的绝对路径键。"""

    return os.path.normcase(str(Path(path).resolve(strict=False)))


def _delete_path(path: Path) -> None:
    """永久删除快照复核后的文件、符号链接或目录。"""

    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(str(path))
    else:
        path.unlink()


def _available_restore_path(path: Path, is_directory: bool) -> Path:
    """在原位置被占用时生成不会覆盖现有项目的恢复名称。"""

    if not path.exists() and not path.is_symlink():
        return path
    suffix = ""
    stem = path.name
    if not is_directory:
        suffix = "".join(path.suffixes)
        if suffix and len(suffix) < len(path.name):
            stem = path.name[: -len(suffix)]
    for index in range(2, 10002):
        candidate = path.with_name(
            "{0} (恢复 {1}){2}".format(stem, index, suffix)
        )
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise QuarantineError("原目录中的同名项目过多，无法生成恢复名称")


def _inspect_item(path: Path, warnings: List[str]) -> QuarantineItem:
    """计算顶层项目的递归大小和用于操作前复核的指纹。"""

    before = path.lstat()
    mode = stat.S_IFMT(before.st_mode)
    total_size = 0
    child_count = 1
    newest_ns = int(before.st_mtime_ns)
    if path.is_symlink():
        kind = "symlink"
    elif path.is_dir():
        kind = "directory"
        pending = [path]
        child_count = 0
        while pending:
            current = pending.pop()
            try:
                with os.scandir(str(current)) as entries:
                    for entry in entries:
                        child_count += 1
                        try:
                            entry_stat = entry.stat(follow_symlinks=False)
                            newest_ns = max(newest_ns, int(entry_stat.st_mtime_ns))
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                pending.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                total_size += max(0, int(entry_stat.st_size))
                        except OSError as error:
                            warnings.append(
                                "无法统计：{0}（{1}）".format(entry.path, error)
                            )
            except OSError as error:
                warnings.append("无法读取：{0}（{1}）".format(current, error))
    else:
        kind = "file"
        total_size = max(0, int(before.st_size))
    after = path.lstat()
    fingerprint = (
        int(after.st_dev),
        int(after.st_ino),
        mode,
        int(after.st_size),
        int(after.st_mtime_ns),
        total_size,
        child_count,
        newest_ns,
    )
    return QuarantineItem(
        item_id=uuid.uuid4().hex,
        path=path,
        name=path.name,
        kind=kind,
        size=total_size,
        child_count=child_count,
        modified_ns=newest_ns,
        fingerprint=fingerprint,
    )


class QuarantineManager:
    """编排垃圾文件夹列表、恢复、永久删除和过期清理。"""

    def __init__(self, library: JunkLibrary) -> None:
        self._library = library
        self._latest_snapshot: Optional[QuarantineSnapshot] = None
        self._lock = threading.Lock()

    def scan(self) -> Dict[str, Any]:
        """扫描垃圾文件夹顶层项目并建立新的服务端快照。"""

        directory = validate_quarantine_directory(
            self._library.get_quarantine_directory()
        )
        warnings: List[str] = []
        active_moves = {}
        for record in self._library.active_quarantine_moves():
            key = _path_key(Path(str(record["destination_path"])))
            active_moves.setdefault(key, record)

        items: List[QuarantineItem] = []
        truncated = False
        if directory.exists():
            try:
                paths = sorted(
                    (Path(entry.path) for entry in os.scandir(str(directory))),
                    key=lambda item: item.name.casefold(),
                )
            except OSError as error:
                raise QuarantineError("无法读取垃圾文件夹") from error
            for path in paths:
                if len(items) >= MAX_QUARANTINE_ITEMS:
                    truncated = True
                    break
                try:
                    item = _inspect_item(path, warnings)
                except OSError as error:
                    warnings.append("无法读取：{0}（{1}）".format(path, error))
                    continue
                record = active_moves.get(_path_key(path))
                if record is not None and item.size == int(record["file_size"]):
                    item = QuarantineItem(
                        item_id=item.item_id,
                        path=item.path,
                        name=item.name,
                        kind=item.kind,
                        size=item.size,
                        child_count=item.child_count,
                        modified_ns=item.modified_ns,
                        fingerprint=item.fingerprint,
                        move_log_id=int(record["id"]),
                        original_path=Path(str(record["source_path"])),
                    )
                items.append(item)
        items.sort(key=lambda item: (-item.modified_ns, item.name.casefold()))
        snapshot = QuarantineSnapshot(
            snapshot_id=uuid.uuid4().hex,
            directory=directory,
            items=tuple(items),
            warnings=tuple(warnings),
            truncated=truncated,
            created_at=time.monotonic(),
        )
        with self._lock:
            self._latest_snapshot = snapshot
        return snapshot.to_mapping(
            self._library.get_quarantine_retention_days(),
            self._library.recent_quarantine_management(),
        )

    def save_retention_days(self, days: int) -> Dict[str, Any]:
        """保存保留天数，并返回规范化设置。"""

        normalized = self._library.set_quarantine_retention_days(days)
        return {"retention_days": normalized, "message": "保留天数已保存"}

    def restore(self, snapshot_id: str, item_ids: Sequence[str]) -> Dict[str, Any]:
        """把有可靠来源记录的选中项目恢复到原目录。"""

        snapshot, selected = self._selection(snapshot_id, item_ids)
        succeeded = 0
        restored_paths: List[str] = []
        errors: List[str] = []
        for item in selected:
            original_path = item.original_path
            if not item.restorable or original_path is None:
                errors.append("{0}：缺少可靠的原始位置记录".format(item.name))
                continue
            try:
                self._verify_item(snapshot, item)
                try:
                    original_path.resolve(strict=False).relative_to(snapshot.directory)
                except ValueError:
                    pass
                else:
                    raise CleanupSafetyError("不能把项目恢复到垃圾文件夹内部")
                if original_path.parent == original_path or not original_path.name:
                    raise CleanupSafetyError("原始位置不满足安全要求")
                original_path.parent.mkdir(parents=True, exist_ok=True)
                restore_path = _available_restore_path(
                    original_path,
                    item.kind == "directory",
                )
                shutil.move(str(item.path), str(restore_path))
                message = "已恢复到 {0}".format(restore_path)
                try:
                    self._library.mark_quarantine_item_state(
                        int(item.move_log_id),
                        "restored",
                        message,
                        restored_path=str(restore_path),
                    )
                except JunkLibraryError as error:
                    try:
                        shutil.move(str(restore_path), str(item.path))
                    except (OSError, shutil.Error) as rollback_error:
                        raise QuarantineError(
                            "恢复状态写入失败，且文件自动回滚失败：{0}".format(
                                rollback_error
                            )
                        ) from error
                    raise
                self._library.record_quarantine_management(
                    item.path,
                    restore_path,
                    "restore",
                    "success",
                    message,
                    item.move_log_id,
                )
                succeeded += 1
                restored_paths.append(str(restore_path))
            except (CleanupError, OSError, shutil.Error) as error:
                errors.append("{0}：{1}".format(item.name, error))
                self._record_failure(item, "restore", error)
        return self._result(
            len(selected),
            succeeded,
            errors,
            restored_paths=restored_paths,
        )

    def delete(
        self,
        snapshot_id: str,
        item_ids: Sequence[str],
        expired: bool = False,
    ) -> Dict[str, Any]:
        """永久删除选中项目；过期清理会使用独立动作和状态。"""

        snapshot, selected = self._selection(snapshot_id, item_ids)
        if expired:
            if snapshot.truncated:
                raise QuarantineError("项目列表已截断，不能执行批量过期清理")
            cutoff_ns = int(
                (time.time() - self._library.get_quarantine_retention_days() * 86400)
                * 1_000_000_000
            )
            selected = [item for item in selected if item.modified_ns <= cutoff_ns]
        return self._delete_items(snapshot, selected, expired)

    def delete_reviewed(
        self,
        expected: Mapping[Path, Tuple[int, str]],
        record: Callable[[Path, str], None],
    ) -> Dict[str, Any]:
        """仅按已核对的清理清单删除隔离区顶层普通文件，不受网页分页上限影响。"""
        directory = validate_quarantine_directory(self._library.get_quarantine_directory())
        if not expected or any(p.parent != directory or p.name in (".", "..") for p in expected):
            raise QuarantineError("清单为空或包含隔离区以外的项目")
        active = {}
        for row in self._library.active_quarantine_moves():
            active.setdefault(Path(str(row["destination_path"])), row)
        items = []
        for path, (size, _) in expected.items():
            if identity(path)[3] != size or path.resolve(strict=True) != path:
                raise QuarantineError("清单文件位置或大小已变化")
            item = _inspect_item(path, [])
            if item.kind != "file":
                raise QuarantineError("清单只允许普通文件")
            move = active.get(path)
            if move and int(move["file_size"]) == size:
                item = replace(item, move_log_id=int(move["id"]), original_path=Path(str(move["source_path"])))
            items.append(item)
        snapshot = QuarantineSnapshot(uuid.uuid4().hex, directory, tuple(items), (), False, time.monotonic())
        return self._delete_items(snapshot, items, False, expected, record)

    def _delete_items(self, snapshot, selected, expired, expected=None, record=None):
        succeeded = 0
        deleted_size = 0
        errors: List[str] = []
        action = "expired_delete" if expired else "delete"
        state = "expired_deleted" if expired else "deleted"
        for item in selected:
            try:
                self._verify_item(snapshot, item)
                if expected is None:
                    _delete_path(item.path)
                else:
                    if stable_sha256(item.path, item.fingerprint[:5]) != expected[item.path][1]:
                        raise CleanupSafetyError("文件内容与清单不一致，已保留")
                    self._verify_item(snapshot, item)
                    item.path.unlink()
                message = "已按保留天数清理" if expired else "已永久删除"
                if item.move_log_id is not None:
                    self._library.mark_quarantine_item_state(
                        item.move_log_id,
                        state,
                        message,
                    )
                self._library.record_quarantine_management(
                    item.path,
                    item.original_path,
                    action,
                    "success",
                    message,
                    item.move_log_id,
                )
                succeeded += 1
                deleted_size += item.size
            except (CleanupError, OSError, shutil.Error, ValueError) as error:
                errors.append("{0}：{1}".format(item.name, error))
                self._record_failure(item, action, error)
                message = str(error)
            if record:
                record(item.path, message)
        if expected is not None:
            return {"requested": len(selected), "succeeded": succeeded, "failed": len(errors),
                    "deleted_size": deleted_size}
        return self._result(
            len(selected),
            succeeded,
            errors,
            deleted_size=deleted_size,
        )

    def _selection(
        self,
        snapshot_id: str,
        item_ids: Sequence[str],
    ) -> Tuple[QuarantineSnapshot, List[QuarantineItem]]:
        """只解析最近快照中的项目编号，并使快照在操作后立即失效。"""

        if isinstance(item_ids, (str, bytes)):
            raise QuarantineError("垃圾文件夹项目编号格式不正确")
        unique_ids = list(dict.fromkeys(str(item_id) for item_id in item_ids))
        if not unique_ids:
            raise QuarantineError("请至少选择一个垃圾文件夹项目")
        with self._lock:
            snapshot = self._latest_snapshot
            if snapshot is None or snapshot.snapshot_id != str(snapshot_id):
                raise QuarantineError("垃圾文件夹列表已失效，请刷新后重试")
            if time.monotonic() - snapshot.created_at > QUARANTINE_SNAPSHOT_TTL_SECONDS:
                self._latest_snapshot = None
                raise QuarantineError("垃圾文件夹列表已过期，请刷新后重试")
            items_by_id = {item.item_id: item for item in snapshot.items}
            if any(item_id not in items_by_id for item_id in unique_ids):
                raise QuarantineError("选中项目不属于当前垃圾文件夹列表")
            selected = [items_by_id[item_id] for item_id in unique_ids]
            self._latest_snapshot = None
        return snapshot, selected

    @staticmethod
    def _verify_item(snapshot: QuarantineSnapshot, item: QuarantineItem) -> None:
        """在恢复或删除前复核项目位置和递归指纹。"""

        if item.path.parent.resolve(strict=False) != snapshot.directory:
            raise CleanupSafetyError("项目不在垃圾文件夹顶层")
        if not item.path.exists() and not item.path.is_symlink():
            raise CleanupSafetyError("项目已经不存在")
        current = _inspect_item(item.path, [])
        if current.fingerprint != item.fingerprint:
            raise CleanupSafetyError("项目在刷新后发生变化，请重新加载列表")

    def _record_failure(
        self,
        item: QuarantineItem,
        action: str,
        error: BaseException,
    ) -> None:
        """尽力记录管理失败，数据库异常不覆盖原始文件错误。"""

        try:
            self._library.record_quarantine_management(
                item.path,
                item.original_path,
                action,
                "failed",
                str(error),
                item.move_log_id,
            )
        except JunkLibraryError:
            pass

    def _result(
        self,
        requested: int,
        succeeded: int,
        errors: Sequence[str],
        restored_paths: Sequence[str] = (),
        deleted_size: int = 0,
    ) -> Dict[str, Any]:
        """生成管理结果并附带操作后的新快照。"""

        return {
            "requested": requested,
            "succeeded": succeeded,
            "failed": len(errors),
            "errors": list(errors),
            "restored_paths": list(restored_paths),
            "deleted_size": deleted_size,
            "overview": self.scan(),
        }

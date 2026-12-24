"""提供带扫描快照校验的常用文件夹整理工具。"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Mapping, Sequence, Tuple
from .progress import report_progress
from .local_tools import (
    directory_snapshot,
    file_identity_expected,
    move_directory_exclusive,
    move_exclusive,
    plain_path,
)
from .path_selection import PathExclusions, disabled_paths_from_data, absolute_path


MAX_TOOL_TARGETS = 50
MAX_TOOL_CANDIDATES = 5000
TOOL_SCAN_TTL_SECONDS = 30 * 60
VALID_NAMING_MODES = {"file", "folder", "folder_file"}
VALID_CONFLICT_MODES = {"skip", "rename", "overwrite"}


class FolderToolError(ValueError):
    """文件工具参数或扫描快照无效时抛出的异常。"""


@dataclass(frozen=True)
class FolderContentCandidate:
    """表示由最深层唯一子项及连续外壳组成的一条提取计划。"""

    item_id: str
    directory: Path
    source: Path
    destination: Path
    size: int
    identity: Tuple[int, int, int, int]
    item_type: str = "file"
    tree_snapshot: Mapping[str, object] | None = None
    directories: Tuple[Path, ...] = ()
    directory_identities: Tuple[Tuple[int, int, int, int], ...] = ()

    def to_mapping(self) -> Dict[str, object]:
        return {
            "id": self.item_id,
            "directory": str(self.directory),
            "source": str(self.source),
            "destination": str(self.destination),
            "size": self.size,
            "type": self.item_type,
            "levels": len(self.directories) or 1,
            "directories": [str(path) for path in self.directories],
        }


@dataclass(frozen=True)
class FolderToolScan:
    """保存一次文件夹扫描快照，执行时只接受快照中的项目。"""

    scan_id: str
    created_at: float
    naming_mode: str
    conflict_mode: str
    candidates: Tuple[FolderContentCandidate, ...]
    disabled_target_paths: Tuple[Path, ...] = ()


def _normalized_targets(values: object, excluded: PathExclusions) -> Tuple[Path, ...]:
    """规范化并去重用户提交的目标文件夹。"""

    if not isinstance(values, list) or len(values) > MAX_TOOL_TARGETS or any(not isinstance(value, str) for value in values):
        raise FolderToolError("待整理文件夹必须是列表")
    targets: List[Path] = []
    seen = set()
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        path = absolute_path(Path(text))
        if excluded.contains(path):
            continue
        path = plain_path(path)
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        if not path.is_dir():
            raise FolderToolError("待整理文件夹不存在：{0}".format(path))
        seen.add(key)
        targets.append(path)
    if not targets:
        raise FolderToolError("请至少添加并启用一个待整理文件夹")
    if len(targets) > MAX_TOOL_TARGETS:
        raise FolderToolError("待整理文件夹最多允许 {0} 个".format(MAX_TOOL_TARGETS))
    return tuple(targets)


def _destination_name(directory: Path, source: Path, naming_mode: str, *, is_directory: bool = False) -> str:
    """按照所选方式生成名称，子文件夹名称中的点号不视为文件后缀。"""

    if naming_mode == "file":
        return source.name
    suffix = "" if is_directory else "".join(source.suffixes)
    if naming_mode == "folder":
        return directory.name + suffix
    return directory.name + "_" + source.name


def _candidate_id(directory: Path, source: Path) -> str:
    """为扫描快照中的项目生成稳定且不暴露路径的标识。"""

    value = "{0}\0{1}".format(directory, source).encode("utf-8", "surrogatepass")
    return hashlib.sha256(value).hexdigest()[:24]


class FolderToolService:
    """扫描并执行单文件夹提取，使用短期快照限制移动范围。"""

    def __init__(self, journal=None, excluded_paths=()) -> None:
        self._lock = threading.RLock()
        self._scans: Dict[str, FolderToolScan] = {}
        self.journal = journal
        self.excluded_paths = tuple(Path(path).resolve() for path in excluded_paths)

    def scan(self, data: Mapping[str, object]) -> Dict[str, object]:
        """由深到浅合并连续的唯一子项外壳，预览一次执行后的最终位置。"""

        disabled = disabled_paths_from_data(data.get("disabled_target_paths", []))
        excluded = PathExclusions(disabled)
        targets = _normalized_targets(data.get("target_paths", []), excluded)
        recursive = data.get("recursive") is not False
        naming_mode = str(data.get("naming_mode", "file"))
        conflict_mode = str(data.get("conflict_mode", "skip"))
        if naming_mode not in VALID_NAMING_MODES:
            raise FolderToolError("文件命名方式无效")
        if conflict_mode not in VALID_CONFLICT_MODES:
            raise FolderToolError("同名文件处理方式无效")

        candidates: List[FolderContentCandidate] = []
        managed = PathExclusions(self.excluded_paths)
        warnings = []
        all_directories = set()
        report_progress("盘点待整理目录", unit="个目录")
        directory_children: Dict[Path, Tuple[Path, ...]] = {}

        # 缓存只在本轮只读扫描中有效；执行阶段重新建立边界并核验真实路径。
        @lru_cache(maxsize=16384)
        def protected(path):
            return excluded.contains(path) or managed.contains(path)

        @lru_cache(maxsize=16384)
        def protected_descendant(path):
            return excluded.protects_descendant(path) or managed.protects_descendant(path)

        def children_for(path):
            if path not in directory_children:
                directory_children[path] = tuple(path.iterdir())
            return directory_children[path]

        for target in targets:
            if protected(target):
                raise FolderToolError("不能整理程序管理目录")
            if recursive and target in directory_children:
                if data.get("include_roots") is True:
                    all_directories.add(target)
                continue
            if recursive:
                directories_to_check = []
                for root, names, files in os.walk(target, topdown=True, followlinks=False):
                    directory = Path(root)
                    report_progress("盘点待整理目录", len(directory_children), path=directory, unit="个目录")
                    if directory in directory_children:
                        names[:] = []
                        continue
                    # 使用遍历已经取得的完整子项，不能把关闭目录或链接过滤掉后再判断唯一子项。
                    directory_children[directory] = tuple(directory / name for name in (*names, *files))
                    names[:] = [name for name in names if not protected(directory / name)
                                and not (directory / name).is_symlink()
                                and not (hasattr(directory / name, "is_junction") and (directory / name).is_junction())]
                    if directory != target:
                        directories_to_check.append(directory)
            else:
                directories_to_check = [
                    child for child in children_for(target)
                    if not protected(child) and child.is_dir() and not child.is_symlink()
                    and not (hasattr(child, "is_junction") and child.is_junction())
                ]
            if data.get("include_roots") is True:
                directories_to_check.append(target)
            all_directories.update(directories_to_check)

        if data.get("include_roots") is not True:
            all_directories.difference_update(targets)
        covered_ancestors = set()
        for index, directory in enumerate(sorted(all_directories, key=lambda path: (-len(path.parts), str(path)))):
            report_progress("由深到浅检查唯一子项", index, len(all_directories), directory,
                            "已发现 {0} 项可提取内容".format(len(candidates)), "个目录")
            if (directory in covered_ancestors or directory.parent == directory or protected(directory)
                    or protected_descendant(directory)):
                continue
            try:
                plain_path(directory)
                children = children_for(directory)
                if len(children) != 1:
                    continue
                source = plain_path(children[0])
                if protected(source) or not (source.is_file() or source.is_dir()):
                    continue
                if data.get("include_roots") is not True and source in targets:
                    continue
                is_directory = source.is_dir()
                directories = [directory]
                current = directory
                # 只跨越扫描时已确认只有这个子项的外壳，不越过根目录、关闭路径或分支。
                while recursive and current.parent in all_directories:
                    parent = current.parent
                    if parent.parent == parent or protected(parent) or protected_descendant(parent):
                        break
                    if children_for(parent) != (current,):
                        break
                    directories.append(parent)
                    current = parent
                destination = source
                for wrapper in directories:
                    # 文件后缀始终来自原文件，不把中间文件夹名称中的点号当作新后缀。
                    named_source = source if naming_mode == "folder" else destination
                    destination = wrapper.parent / _destination_name(
                        wrapper, named_source, naming_mode, is_directory=is_directory
                    )
                if excluded.contains(destination) or (is_directory and excluded.protects_descendant(destination)):
                    continue
                tree = directory_snapshot(source, with_content=False) if is_directory else None
                candidates.append(
                    FolderContentCandidate(
                        item_id=_candidate_id(directory, source),
                        directory=directory,
                        source=source,
                        destination=destination,
                        size=tree["size"] if tree is not None else max(0, source.stat().st_size),
                        identity=self._path_identity(source),
                        item_type="directory" if is_directory else "file",
                        tree_snapshot=tree,
                        directories=tuple(directories),
                        directory_identities=tuple(self._path_identity(path) for path in directories),
                    )
                )
                covered_ancestors.update((directory, *directory.parents))
            except (OSError, ValueError) as error:
                if len(warnings) < 50:
                    warnings.append("已跳过 {0}：{1}".format(directory, error))
            if len(candidates) >= MAX_TOOL_CANDIDATES:
                break

        scan = FolderToolScan(
            scan_id=uuid.uuid4().hex,
            created_at=time.time(),
            naming_mode=naming_mode,
            conflict_mode=conflict_mode,
            candidates=tuple(candidates),
            disabled_target_paths=disabled,
        )
        with self._lock:
            self._prune_scans()
            self._scans[scan.scan_id] = scan
        return {
            "scan_id": scan.scan_id,
            "target_paths": [str(path) for path in targets],
            "candidates": [item.to_mapping() for item in candidates],
            "total_count": len(candidates),
            "total_size": sum(item.size for item in candidates),
            "truncated": len(candidates) >= MAX_TOOL_CANDIDATES,
            "warnings": warnings,
        }

    def apply(self, data: Mapping[str, object]) -> Dict[str, object]:
        """移动快照中选中的文件或子文件夹，并删除变空的外层目录。"""

        scan_id = str(data.get("scan_id", "")).strip()
        selected = data.get("selected_ids", [])
        if not isinstance(selected, list):
            raise FolderToolError("选中项目必须是列表")
        selected_ids = tuple(dict.fromkeys(str(value) for value in selected if value))
        if not selected_ids:
            raise FolderToolError("请至少选择一个文件夹")
        with self._lock:
            self._prune_scans()
            scan = self._scans.get(scan_id)
        if scan is None:
            raise FolderToolError("扫描结果已失效，请重新扫描")
        by_id = {item.item_id: item for item in scan.candidates}
        if any(item_id not in by_id for item_id in selected_ids):
            raise FolderToolError("选中项目不属于当前扫描结果")

        results = []
        moved = skipped = failed = renamed = overwritten = 0
        excluded = PathExclusions(scan.disabled_target_paths)
        managed = PathExclusions(self.excluded_paths)
        # 忽略客户端勾选顺序，始终使用扫描时的由深到浅顺序。
        selected_set = set(selected_ids)
        for index, item in enumerate(candidate for candidate in scan.candidates if candidate.item_id in selected_set):
            report_progress("提取选中内容", index, len(selected_ids), item.source,
                            "已移动 {0} 项，跳过 {1} 项，失败 {2} 项".format(moved, skipped, failed))
            item_id = item.item_id
            try:
                directories = item.directories or (item.directory,)
                if (excluded.contains(item.source) or excluded.contains(item.destination)
                        or any(excluded.protects_descendant(path) for path in directories)):
                    raise FolderToolError("路径已关闭，不移动其中的文件")
                if (managed.contains(item.source) or managed.contains(item.destination)
                        or managed.protects_descendant(item.source)
                        or any(managed.protects_descendant(path) for path in directories)):
                    raise FolderToolError("不能移动或覆盖程序管理文件")
                destination, action = self._move_candidate(item, scan.conflict_mode, self.journal, scan_id)
                if action == "skipped":
                    skipped += 1
                else:
                    moved += 1
                    renamed += int(action == "renamed")
                    overwritten += int(action == "overwritten")
                results.append(
                    {
                        "id": item_id,
                        "status": action,
                        "source": str(item.source),
                        "destination": str(destination),
                        "type": item.item_type,
                        "levels": len(directories),
                    }
                )
            except (OSError, ValueError) as error:
                failed += 1
                results.append(
                    {
                        "id": item_id,
                        "status": "failed",
                        "source": str(item.source),
                        "destination": str(item.destination),
                        "message": str(error),
                    }
                )
        with self._lock:
            self._scans.pop(scan_id, None)
        report_progress("提取选中内容", len(selected_ids), len(selected_ids), detail="提取操作已完成，正在汇总记录")
        return {
            "total": len(selected_ids),
            "moved": moved,
            "skipped": skipped,
            "failed": failed,
            "renamed": renamed,
            "overwritten": overwritten,
            "results": results,
        }

    @staticmethod
    def _path_identity(path: Path) -> Tuple[int, int, int, int]:
        """记录文件或目录身份，避免执行预览后被替换的项目。"""

        metadata = path.stat()
        return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns

    @staticmethod
    def _move_candidate(
        item: FolderContentCandidate,
        conflict_mode: str,
        journal=None,
        batch_id: str = "",
    ) -> Tuple[Path, str]:
        """重新校验目录状态并移动一个快照项目。"""

        directories = item.directories or (item.directory,)
        plain_path(item.source)
        is_directory = item.item_type == "directory"
        if not (item.source.is_dir() if is_directory else item.source.is_file()):
            raise FolderToolError("源项目已变化或不存在")
        if FolderToolService._path_identity(item.source) != item.identity:
            raise FolderToolError("源项目在预览后变化，请重新扫描")
        if is_directory and directory_snapshot(item.source, with_content=False) != item.tree_snapshot:
            raise FolderToolError("子文件夹内容在预览后变化，请重新扫描")
        FolderToolService._validate_directories(item)
        destination = item.destination
        plain_path(destination)
        action = "moved"
        # 与外层同名时收缩连续外壳，不把自身外壳误判成另一个同名目标。
        collapse = destination in directories
        if os.path.lexists(destination) and not collapse:
            if conflict_mode == "skip":
                return destination, "skipped"
            if conflict_mode == "overwrite" and not is_directory:
                if not destination.is_file() or destination.is_symlink():
                    raise FolderToolError("同名目标不是可覆盖的普通文件")
                destination.unlink()
                action = "overwritten"
            else:
                destination = FolderToolService._renamed_destination(destination, is_directory=is_directory)
                action = "renamed"
        if is_directory:
            if journal is not None:
                journal.move(item.source, destination, item.tree_snapshot, "flatten_directory", batch_id)
            else:
                move_directory_exclusive(item.source, destination, item.tree_snapshot)
        elif journal is not None and action != "overwritten":
            journal.move(item.source, destination, file_identity_expected(item.identity), "flatten", batch_id)
        else:
            # 覆盖操作会丢失旧目标内容，不列为可撤销操作。
            move_exclusive(item.source, destination, file_identity_expected(item.identity))
        if not collapse:
            # 只删除预览内的外壳，从内到外清理；绝不删除扫描根目录或新增内容。
            for index, wrapper in enumerate(directories):
                plain_path(wrapper)
                metadata = wrapper.stat()
                if item.directory_identities and (metadata.st_dev, metadata.st_ino) != item.directory_identities[index][:2]:
                    raise FolderToolError("外层目录身份已变化，已停止清理")
                wrapper.rmdir()
        return destination, action

    @staticmethod
    def _validate_directories(item: FolderContentCandidate) -> None:
        """逐层校验原外壳的身份与唯一子项，拒绝预览后新增或替换的内容。"""

        child = item.source
        for index, directory in enumerate(item.directories or (item.directory,)):
            plain_path(directory)
            if item.directory_identities and FolderToolService._path_identity(directory) != item.directory_identities[index]:
                raise FolderToolError("外层文件夹在预览后变化，请重新扫描")
            if list(directory.iterdir()) != [child]:
                raise FolderToolError("文件夹内容已变化，请重新扫描")
            child = directory

    @staticmethod
    def _renamed_destination(destination: Path, *, is_directory: bool = False) -> Path:
        """寻找一个不会覆盖现有内容的新文件名。"""

        suffix = "" if is_directory else "".join(destination.suffixes)
        base = destination.name[:-len(suffix)] if suffix else destination.name
        for index in range(1, 10001):
            candidate = destination.with_name("{0} ({1}){2}".format(base, index, suffix))
            if not os.path.lexists(candidate):
                return candidate
        raise FolderToolError("无法生成可用的自动重命名文件名")

    def can_reuse_scan(self, scan_id: str) -> bool:
        with self._lock:
            self._prune_scans()
            return scan_id in self._scans

    def _prune_scans(self) -> None:
        """清除超过有效时间的扫描快照。"""

        threshold = time.time() - TOOL_SCAN_TTL_SECONDS
        expired = [
            scan_id for scan_id, scan in self._scans.items()
            if scan.created_at < threshold
        ]
        for scan_id in expired:
            self._scans.pop(scan_id, None)

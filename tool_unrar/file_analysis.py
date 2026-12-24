"""只读分析目录大小和校验文件内容，不执行清理、移动或自动学习。"""

from __future__ import annotations

import heapq
import os
import re
import shutil
import stat
import threading
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .download_junk import FileIdentity, identity, stable_sha256
from .local_tools import plain_path
from .path_selection import PathExclusions, absolute_path, disabled_paths_from_data
from .progress import report_progress

MAX_ANALYSIS_FILES = 50000
MAX_ANALYSIS_ENTRIES = 100000
MAX_LARGEST_FILES = 100
MAX_HASH_FILES = 20
ANALYSIS_TTL = 1800


@dataclass(frozen=True)
class AnalysisFile:
    """文件编号仅在本次分析内有效，校验接口不接受客户端文件路径。"""

    item_id: str
    root: Path
    path: Path
    fingerprint: FileIdentity

    def to_mapping(self) -> dict:
        try:
            modified = datetime.fromtimestamp(self.fingerprint[4] / 1e9, timezone.utc).isoformat(timespec="seconds")
        except (OSError, ValueError, OverflowError):
            modified = ""
        return {"id": self.item_id, "path": str(self.path), "root_path": str(self.root),
                "size": self.fingerprint[3], "modified_at": modified}


class FileAnalysisService:
    """目录盘点只读元数据；仅为用户选中的文件读取完整内容。"""

    def __init__(self, protected_paths: Callable[[], Sequence[Path]] = lambda: (), *,
                 max_files: int = MAX_ANALYSIS_FILES, max_entries: int = MAX_ANALYSIS_ENTRIES) -> None:
        if min(max_files, max_entries) <= 0:
            raise ValueError("分析数量上限必须大于零")
        self.protected_paths = protected_paths
        self.max_files = max_files
        self.max_entries = max_entries
        self._operation = threading.Lock()
        self._snapshot_lock = threading.Lock()
        self._snapshot: dict | None = None

    @staticmethod
    def _targets(data: Mapping, excluded: PathExclusions) -> tuple[Path, ...]:
        values = data.get("target_paths")
        if not isinstance(values, list) or not 1 <= len(values) <= 50 or any(not isinstance(item, str) for item in values):
            raise ValueError("请提供 1～50 个待分析文件夹")
        targets = []
        for value in values:
            if not value.strip() or len(value) > 32768 or any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValueError("分析路径为空、过长或含控制字符")
            path = absolute_path(Path(value.strip()))
            if excluded.contains(path):
                continue
            # 先拒绝链接，再展开 Windows 短路径等合法别名，保证后续身份比较一致。
            try:
                path = plain_path(path).resolve(strict=True)
            except OSError as error:
                raise ValueError("无法访问分析目录：{0}（{1}）".format(path, error)) from error
            if not path.is_dir() or path.parent == path:
                raise ValueError("分析目标必须是普通文件夹，不能是磁盘根目录")
            if path not in targets:
                targets.append(path)
        if not targets:
            raise ValueError("请至少添加并启用一个可分析的文件夹")
        return tuple(path for path in targets if not any(parent != path and parent in path.parents for parent in targets))

    def _current_snapshot(self, scan_id: str) -> dict | None:
        with self._snapshot_lock:
            snapshot = self._snapshot
            if snapshot is None or snapshot["id"] != scan_id or time.monotonic() - snapshot["created"] > ANALYSIS_TTL:
                return None
            return snapshot

    def can_reuse_scan(self, scan_id: str) -> bool:
        return not self._operation.locked() and self._current_snapshot(scan_id) is not None

    def scan(self, data: Mapping) -> dict:
        if not self._operation.acquire(blocking=False):
            raise ValueError("已有空间分析或文件校验正在进行")
        try:
            with self._snapshot_lock:
                self._snapshot = None
            return self._scan(data)
        finally:
            self._operation.release()

    def _scan(self, data: Mapping) -> dict:
        disabled = disabled_paths_from_data(data.get("disabled_target_paths", []))
        excluded = PathExclusions((*disabled, *self.protected_paths()))
        roots = self._targets(data, excluded)
        extensions, folders = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
        largest, warnings, volumes = [], [], []
        file_count = directory_count = total_size = observed = skipped = 0
        truncated = False

        def warn(message: str) -> None:
            nonlocal skipped
            skipped += 1
            if len(warnings) < 50:
                warnings.append(message)

        for root in roots:
            try:
                usage = shutil.disk_usage(root)
                volumes.append({"path": str(root), "total": usage.total, "free": usage.free})
            except OSError:
                warn("无法读取磁盘剩余空间：{0}".format(root))
            pending = [root]
            while pending and not truncated:
                current = pending.pop()
                report_progress("分析目录空间", file_count, path=current,
                                detail="累计 {0} 个文件，{1} 字节；只读取目录信息".format(file_count, total_size), unit="个文件")
                try:
                    if excluded.contains(current):
                        continue
                    plain_path(current)
                    directory_count += 1
                    with os.scandir(current) as entries:
                        for entry in entries:
                            observed += 1
                            if observed > self.max_entries:
                                truncated = True
                                break
                            path = Path(entry.path)
                            try:
                                info = entry.stat(follow_symlinks=False)
                                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                                    warn("跳过链接或重解析点：{0}".format(path))
                                    continue
                                if excluded.contains(path):
                                    continue
                                if stat.S_ISDIR(info.st_mode):
                                    if path.name not in (".git", ".hg", ".svn"):
                                        pending.append(path)
                                    continue
                                if not stat.S_ISREG(info.st_mode):
                                    warn("跳过非普通文件：{0}".format(path))
                                    continue
                                if file_count >= self.max_files:
                                    truncated = True
                                    break
                                file_count += 1
                                total_size += info.st_size
                                suffix = path.suffix.casefold() or "（无后缀）"
                                extensions[suffix][0] += 1
                                extensions[suffix][1] += info.st_size
                                relative = path.relative_to(root)
                                group = str(root / relative.parts[0]) if len(relative.parts) > 1 else str(root) + "（直属文件）"
                                folders[group][0] += 1
                                folders[group][1] += info.st_size
                                fingerprint = (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns)
                                item = AnalysisFile(uuid.uuid4().hex, root, path, fingerprint)
                                heapq.heappush(largest, (info.st_size, str(path), item))
                                if len(largest) > MAX_LARGEST_FILES:
                                    heapq.heappop(largest)
                                if file_count % 100 == 0:
                                    report_progress("分析目录空间", file_count, path=path, detail="累计 {0} 字节".format(total_size), unit="个文件")
                            except (OSError, ValueError) as error:
                                warn("跳过无法盘点的项目：{0}（{1}）".format(path, error))
                except (OSError, ValueError) as error:
                    warn("无法访问目录：{0}（{1}）".format(current, error))
            if truncated:
                break
        items = []
        for _, _, item in sorted(largest, key=lambda value: (-value[0], value[1])):
            try:
                # Windows 的目录项缓存可能不提供真实文件编号，只对最终前百项补读身份。
                plain_path(item.path)
                verified = identity(item.path)
                if verified[3:] != item.fingerprint[3:]:
                    raise ValueError("文件在盘点期间发生变化")
                items.append(replace(item, fingerprint=verified))
            except (OSError, ValueError) as error:
                warn("大文件列表跳过变化项目：{0}（{1}）".format(item.path, error))

        def groups(values: dict) -> list:
            return [{"name": name, "count": counts[0], "size": counts[1]} for name, counts in
                    sorted(values.items(), key=lambda value: (-value[1][1], value[0]))[:50]]

        result = {"scan_id": uuid.uuid4().hex, "target_paths": [str(root) for root in roots],
                  "file_count": file_count, "directory_count": directory_count, "total_size": total_size,
                  "largest_files": [item.to_mapping() for item in items], "largest_limit": MAX_LARGEST_FILES,
                  "extensions": groups(extensions), "folders": groups(folders), "group_limit": 50,
                  "extension_groups": len(extensions), "folder_groups": len(folders), "volumes": volumes,
                  "warnings": warnings, "skipped_count": skipped, "truncated": truncated,
                  "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with self._snapshot_lock:
            self._snapshot = {"id": result["scan_id"], "created": time.monotonic(), "files": {item.item_id: item for item in items}, "disabled": disabled}
        report_progress("目录空间分析完成", file_count, file_count, detail="仅统计逻辑大小，未读取完整文件内容", unit="个文件")
        return result

    def hash_files(self, data: Mapping) -> dict:
        if not self._operation.acquire(blocking=False):
            raise ValueError("已有空间分析或文件校验正在进行")
        try:
            return self._hash_files(data)
        finally:
            self._operation.release()

    def _hash_files(self, data: Mapping) -> dict:
        snapshot = self._current_snapshot(data.get("scan_id"))
        if snapshot is None:
            raise ValueError("空间分析结果已失效，请重新分析目录")
        ids = data.get("selected_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_HASH_FILES or any(not isinstance(item, str) or item not in snapshot["files"] for item in ids):
            raise ValueError("请选择本次分析中的 1～20 个文件进行校验")
        ids = list(dict.fromkeys(ids))
        expected = data.get("expected_sha256", "")
        if not isinstance(expected, str) or (expected and (len(ids) != 1 or not re.fullmatch(r"[a-fA-F0-9]{64}", expected))):
            raise ValueError("预期 SHA-256 必须是 64 位十六进制文本，且只能选择一个文件进行对照")
        excluded = PathExclusions((*snapshot["disabled"], *self.protected_paths(),
                                   *disabled_paths_from_data(data.get("disabled_target_paths", []))))
        results = []
        for index, item_id in enumerate(ids):
            item = snapshot["files"][item_id]
            report_progress("计算文件 SHA-256", index, len(ids), item.path, "读取文件内容，不移动或修改原文件", "个文件")
            result = item.to_mapping()
            try:
                if excluded.contains(item.path):
                    raise ValueError("文件已位于关闭路径或程序管理目录中")
                plain_path(item.path)
                digest = stable_sha256(item.path, item.fingerprint)
                result.update(sha256=digest, matched=digest == expected.lower() if expected else None, error="")
            except (OSError, ValueError) as error:
                result.update(sha256="", matched=None, error=str(error))
            results.append(result)
        failed = sum(bool(item["error"]) for item in results)
        mismatched = sum(item["matched"] is False for item in results)
        report_progress("文件校验完成", len(ids), len(ids), detail="计算成功 {0} 项，无法读取 {1} 项，校验不一致 {2} 项".format(len(ids) - failed, failed, mismatched))
        return {"scan_id": snapshot["id"], "results": results, "failed": failed, "mismatched": mismatched,
                "expected_sha256": expected.lower(), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

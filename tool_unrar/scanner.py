"""以稳定顺序递归查找压缩包。"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Callable, List, Optional, Sequence, Tuple

from .extraction_output import STAGE_PREFIX
from .models import ArchiveScanUpdate, CancellationToken
from .path_selection import PathExclusions


@dataclass(frozen=True)
class ScanResult:
    archives: Tuple[Path, ...]
    warnings: Tuple[str, ...] = ()
    cancelled: bool = False
    cached: bool = False
    skipped_dirs: Tuple[Path, ...] = ()
    cached_dir_count: int = 0
    cached_at: str = ""


class ArchiveScanProgress:
    """在原来的遍历中累计计数，按时间合并更新。"""

    def __init__(
        self, publish: Callable[[ArchiveScanUpdate], None], stage: str,
        *, initial: bool = False, archive_key: Callable[[PurePath], str] = str,
    ) -> None:
        self.publish = publish
        self.stage = stage
        self.initial = initial
        self.archive_key = archive_key
        self.files = 0
        self._archives: set[str] = set()
        self._path = ""
        self._started = time.monotonic()
        self._last_update = self._started - 1

    def visit(self, path: Path | str, *, force: bool = False) -> None:
        self._path = path
        now = time.monotonic()
        if force or now - self._last_update >= 0.35:
            self._last_update = now
            self.publish(ArchiveScanUpdate(
                self.stage, str(path), self.files, len(self._archives),
                round(now - self._started, 1), self.initial,
            ))

    def checked(self, path: Path | str, archive: PurePath | None = None, *, count: int = 1) -> None:
        self.files += count
        if archive is not None:
            self._archives.add(self.archive_key(archive))
        self.visit(path)

    def checking_tree(self, path: Path, count: int) -> None:
        """目录检查单独显示，避免把预检数量重复计入实际扫描。"""

        self.publish(ArchiveScanUpdate(
            "正在检查目录变化", str(path), count, 0, round(time.monotonic() - self._started, 1), self.initial,
        ))

    def finish(self) -> None:
        self.visit(self._path, force=True)


class ArchiveScanner:
    """查找后缀匹配的压缩包，并过滤非首个分卷。"""

    _PART_RAR = re.compile(r"(?i)\.part(\d+)\.rar$")
    _NUMBERED_VOLUME = re.compile(r"(?i)\.(\d{3})$")
    _ZIP_VOLUME = re.compile(r"(?i)\.z\d{2,}$")
    _OLD_RAR_VOLUME = re.compile(r"(?i)\.r\d{2,}$")
    _ARCHIVE_PREFIXES = (
        b"7z\xbc\xaf'\x1c",
        b"Rar!\x1a\x07\x00",
        b"Rar!\x1a\x07\x01\x00",
        b"PK\x03\x04",
        b"PK\x05\x06",
        b"PK\x07\x08",
        b"\x1f\x8b",
        b"BZh",
        b"\xfd7zXZ\x00",
        b"(\xb5/\xfd",
        b"LZIP",
        b"MSCF",
        b"!<arch>\n",
        b"ITSF",
        b"MSWIM\x00\x00\x00",
    )
    _SIGNATURE_READ_BYTES = 33 * 1024

    def scan(
        self,
        target: Path,
        extensions: Sequence[str],
        recursive: bool = True,
        follow_symlinks: bool = False,
        cancellation: Optional[CancellationToken] = None,
        excluded_extensions: Sequence[str] = (),
        include_extensionless_files: bool = False,
        excluded_paths: Sequence[Path] = (),
        progress: Optional[ArchiveScanProgress] = None,
        subtree_cache: Optional[object] = None,
    ) -> ScanResult:
        target = Path(target)
        warnings: List[str] = []
        archives: List[Path] = []
        skipped_dirs: List[Path] = []
        excluded = PathExclusions(excluded_paths)
        if excluded.contains(target):
            return ScanResult(())
        if progress is not None:
            progress.visit(target, force=True)

        if target.is_file():
            if (
                self._matches_candidate(
                    target,
                    extensions,
                    include_extensionless_files,
                    warnings,
                )
                and not self.matches(target, excluded_extensions)
                and self.is_primary_volume(target)
            ):
                archives.append(target.resolve())
            if progress is not None:
                progress.checked(target, archives[0] if archives else None)
            return ScanResult(tuple(archives), tuple(warnings))

        visited_directories = set()
        cancelled = False

        def walk_dir(directory_path: Path) -> Tuple[bool, dict, List[Path]]:
            nonlocal cancelled
            if excluded.contains(directory_path):
                return True, {}, []
            if cancellation is not None and cancellation.is_cancelled:
                cancelled = True
                return False, {}, []
            try:
                directory_key = str(directory_path.resolve()).casefold()
            except OSError:
                directory_key = os.path.abspath(str(directory_path)).casefold()
            if directory_key in visited_directories:
                return True, {}, []
            visited_directories.add(directory_key)

            # 无变更目录树直接跳过（仅需校验目录 mtime，不遍历内部文件）
            if subtree_cache is not None and not follow_symlinks:
                cached = subtree_cache.check(directory_path, (lambda: cancellation.is_cancelled) if cancellation else None)
                if cached is not None:
                    mtimes, cached_archives = cached
                    skipped_dirs.append(directory_path)
                    archives.extend(cached_archives)
                    if progress is not None:
                        for item in cached_archives:
                            progress.checked(item, item, count=0)
                        progress.visit(directory_path)
                    return True, mtimes, list(cached_archives)

            if progress is not None:
                progress.visit(directory_path)

            try:
                dir_mtime_ns = os.lstat(directory_path).st_mtime_ns
                with os.scandir(directory_path) as it:
                    entries = []
                    for entry in it:
                        if cancellation is not None and cancellation.is_cancelled:
                            cancelled = True
                            return False, {}, []
                        entries.append(entry)
            except OSError as error:
                warnings.append("无法扫描 {0}：{1}".format(error.filename or directory_path, error.strerror))
                return False, {}, []

            sub_dirs: List[Path] = []
            file_entries: List[Path] = []
            for entry in entries:
                if cancellation is not None and cancellation.is_cancelled:
                    cancelled = True
                    return False, {}, []
                if entry.name.startswith(STAGE_PREFIX):
                    continue
                entry_path = Path(entry.path)
                try:
                    is_dir = entry.is_dir(follow_symlinks=follow_symlinks)
                except OSError as error:
                    warnings.append("无法扫描 {0}：{1}".format(entry_path, error.strerror))
                    continue
                if is_dir:
                    if not excluded.contains(entry_path):
                        sub_dirs.append(entry_path)
                else:
                    file_entries.append(entry_path)

            sub_dirs.sort(key=lambda item: item.name.casefold())
            file_entries.sort(key=lambda item: item.name.casefold())

            dir_archives: List[Path] = []
            had_error = False
            for path in file_entries:
                if cancellation is not None and cancellation.is_cancelled:
                    cancelled = True
                    return False, {}, dir_archives
                if excluded.contains(path):
                    continue
                archive = None
                before_warn = len(warnings)
                if (
                    self._matches_candidate(
                        path,
                        extensions,
                        include_extensionless_files,
                        warnings,
                    )
                    and not self.matches(path, excluded_extensions)
                    and self.is_primary_volume(path)
                ):
                    # 保留文件符号链接本身，避免删除源文件选项误删链接目标。
                    archive = Path(os.path.abspath(str(path)))
                    archives.append(archive)
                    dir_archives.append(archive)
                if len(warnings) > before_warn:
                    had_error = True
                if progress is not None:
                    progress.checked(path, archive)

            descendant_mtimes: dict = {}
            all_children_ok = not had_error
            if recursive:
                for sub_dir in sub_dirs:
                    if cancellation is not None and cancellation.is_cancelled:
                        cancelled = True
                        return False, {}, dir_archives
                    child_ok, child_mtimes, child_archives = walk_dir(sub_dir)
                    dir_archives.extend(child_archives)
                    if child_ok:
                        descendant_mtimes.update(child_mtimes)
                    else:
                        all_children_ok = False
                    if cancelled:
                        return False, {}, dir_archives

            if all_children_ok and not cancelled and subtree_cache is not None and not follow_symlinks:
                subtree_cache.record_completed(directory_path, dir_mtime_ns, descendant_mtimes, dir_archives)
            all_mtimes = {str(directory_path): dir_mtime_ns, **descendant_mtimes}
            return all_children_ok, all_mtimes, dir_archives

        saved_dirs = 0
        try:
            walk_dir(target)
        finally:
            # 即使中途点击“停止”，也立即把已扫描完成的干净子树落盘缓存。
            if subtree_cache is not None:
                saved_dirs = subtree_cache.flush()

        archives.sort(key=lambda item: str(item).casefold())
        return ScanResult(
            tuple(archives),
            tuple(warnings),
            cancelled=cancelled,
            skipped_dirs=tuple(skipped_dirs),
            cached_dir_count=saved_dirs,
        )

    @staticmethod
    def matching_extension(path: Path, extensions: Sequence[str]) -> Optional[str]:
        lowered_name = path.name.casefold()
        for extension in extensions:
            if lowered_name.endswith(extension.casefold()):
                return extension
        return None

    @classmethod
    def matches(cls, path: Path, extensions: Sequence[str]) -> bool:
        return cls.matching_extension(path, extensions) is not None

    @staticmethod
    def is_extensionless(path: Path) -> bool:
        """判断文件名是否没有可识别后缀。"""

        return Path(path).suffix == ""

    @classmethod
    def _matches_candidate(
        cls,
        path: Path,
        extensions: Sequence[str],
        include_extensionless_files: bool,
        warnings: List[str],
    ) -> bool:
        """按后缀匹配，或安全识别无后缀压缩文件。"""

        if cls.matches(path, extensions):
            return True
        if not include_extensionless_files or not cls.is_extensionless(path):
            return False
        try:
            return cls.has_archive_signature(path)
        except OSError as error:
            warnings.append("无法识别无后缀文件 {0}：{1}".format(path, error))
            return False

    @classmethod
    def has_archive_signature(cls, path: Path) -> bool:
        """识别常见压缩容器的文件头，不依赖文件名后缀。"""

        with Path(path).open("rb") as source:
            header = source.read(cls._SIGNATURE_READ_BYTES)
        return cls.has_archive_header(header)

    @classmethod
    def has_archive_header(cls, header: bytes) -> bool:
        """本地与远端共用文件头识别规则。"""

        if any(header.startswith(prefix) for prefix in cls._ARCHIVE_PREFIXES):
            return True
        if len(header) >= 262 and header[257:262] == b"ustar":
            return True
        return len(header) >= 32774 and header[32769:32774] == b"CD001"

    @classmethod
    def is_primary_volume(cls, path: Path) -> bool:
        name = path.name
        part_match = cls._PART_RAR.search(name)
        if part_match:
            return int(part_match.group(1)) == 1
        numbered_match = cls._NUMBERED_VOLUME.search(name)
        if numbered_match:
            return int(numbered_match.group(1)) == 1
        if cls._ZIP_VOLUME.search(name) or cls._OLD_RAR_VOLUME.search(name):
            return False
        return True


def archive_base_name(path: Path, extensions: Sequence[str]) -> str:
    """压缩包去掉后缀后也只能是一个普通目录名。"""

    result = _archive_stem(path, extensions)
    return result if result.rstrip(" .") else "extracted"


def _archive_stem(path: Path, extensions: Sequence[str]) -> str:
    """为普通压缩包和分卷压缩包生成稳定的解压文件夹名称。"""

    name = path.name
    part_match = ArchiveScanner._PART_RAR.search(name)
    if part_match:
        result = name[: part_match.start()]
        return result or "extracted"

    lowered = name.casefold()
    for compound in (".7z.001", ".zip.001", ".rar.001"):
        if lowered.endswith(compound):
            result = name[: -len(compound)]
            return result or "extracted"

    extension = ArchiveScanner.matching_extension(path, extensions)
    if extension is not None:
        result = name[: -len(extension)]
        return result or "extracted"
    return path.stem or "extracted"

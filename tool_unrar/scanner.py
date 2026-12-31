"""以稳定顺序递归查找压缩包。"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Callable, List, Optional, Sequence, Tuple

from .archive_index import ArchiveDirectoryIndex
from .models import ArchiveScanUpdate, CancellationToken
from .path_selection import PathExclusions, STAGE_PREFIX, absolute_path, plain_path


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

    def __init__(self, check_path: Optional[Callable[[Path], None]] = None) -> None:
        self._check_path = check_path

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
        directory_index: Optional[ArchiveDirectoryIndex] = None,
    ) -> ScanResult:
        target = absolute_path(target)
        warnings: List[str] = []
        archives: List[Path] = []
        skipped_dirs: List[Path] = []
        excluded = PathExclusions(excluded_paths)
        if excluded.contains(target):
            return ScanResult(())
        if progress is not None:
            progress.visit(target, force=True)

        def cancelled() -> bool:
            return cancellation is not None and cancellation.is_cancelled

        def candidate(path: Path) -> bool:
            return (
                not self.matches(path, excluded_extensions)
                and self._matches_candidate(path, extensions, include_extensionless_files, warnings)
                and self.is_primary_volume(path)
            )

        try:
            # 跟随开关只作用于目录。单个文件链接不得被解析成可删除的目标文件。
            if follow_symlinks:
                target = target.resolve(strict=True) if target.is_dir() else target.parent.resolve(strict=True) / target.name
            plain_path(target)
            if self._check_path:
                self._check_path(target)
        except (OSError, RuntimeError, ValueError) as error:
            return ScanResult((), (f"已跳过 {target}，{error}",))
        if cancelled():
            return ScanResult((), cancelled=True)
        if target.is_file():
            if candidate(target):
                archives.append(target)
            if progress is not None:
                progress.checked(target, archives[0] if archives else None)
            return ScanResult(tuple(archives), tuple(warnings))

        # 迭代遍历避免深层目录触发 Python 的递归上限。每层只记自己的命中项。
        visited: set[Path] = set()
        pending = [target]
        saved_dirs = 0
        try:
            while pending and not cancelled():
                directory = pending.pop()
                if directory in visited or excluded.contains_plain(directory):
                    continue
                visited.add(directory)
                if progress is not None:
                    progress.visit(directory)
                if cancelled():
                    break

                listing = directory_index.listings.get(directory) if directory_index is not None else None
                if listing is not None:
                    sub_dirs = [directory / name for name in listing.directories]
                    file_names = listing.files
                else:
                    try:
                        sub_dirs, file_names = self._read_directory(
                            directory, recursive, follow_symlinks, excluded, cancelled, warnings,
                        )
                    except OSError as error:
                        warnings.append(f"无法扫描 {error.filename or directory}：{error.strerror}")
                        continue
                if recursive:
                    pending.extend(sorted(sub_dirs, key=lambda item: (item.name.casefold(), item.name), reverse=True))

                if listing is not None and directory_index is not None:
                    hits = directory_index.check(directory, listing)
                    if hits is not None:
                        skipped_dirs.append(directory)
                        archives.extend(hits)
                        if progress is not None:
                            progress.checked(directory, count=len(file_names))
                            for archive in hits:
                                progress.checked(archive, archive, count=0)
                        continue

                previous = len(archives)
                before_warnings = len(warnings)
                for name in sorted(file_names, key=lambda value: (value.casefold(), value)):
                    if cancelled():
                        break
                    path = directory / name
                    archive = path if candidate(path) else None
                    if archive is not None:
                        archives.append(archive)
                    if progress is not None:
                        progress.checked(path, archive)
                if (listing is not None and directory_index is not None and not cancelled()
                        and before_warnings == len(warnings)):
                    directory_index.record_completed(directory, listing, archives[previous:])
        finally:
            if directory_index is not None:
                saved_dirs = directory_index.flush()

        archives.sort(key=lambda item: (str(item).casefold(), str(item)))
        return ScanResult(tuple(archives), tuple(warnings), cancelled=cancelled(),
                          skipped_dirs=tuple(skipped_dirs), cached_dir_count=saved_dirs)

    def _read_directory(
        self, directory: Path, recursive: bool, follow_symlinks: bool, excluded: PathExclusions,
        cancelled: Callable[[], bool], warnings: List[str],
    ) -> Tuple[List[Path], Sequence[str]]:
        """命令行和超出预检上限的目录直接读取，只对普通文件进行文件头识别。"""

        children: List[Path] = []
        files: List[str] = []
        with os.scandir(directory) as entries:
            for entry in entries:
                if cancelled():
                    break
                try:
                    linked = entry.is_symlink()
                    if os.name == "nt" and not linked:
                        linked = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) in (
                            0xA0000003, 0xA000000C,
                        )
                    if linked:
                        if recursive and follow_symlinks and entry.is_dir() and not excluded.contains(Path(entry.path)):
                            resolved = Path(entry.path).resolve(strict=True)
                            if self._check_path:
                                self._check_path(resolved)
                            children.append(resolved)
                        continue
                    if excluded.paths and excluded.contains_plain(Path(entry.path)):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if recursive and not entry.name.startswith(STAGE_PREFIX):
                            children.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        files.append(entry.name)
                except (OSError, RuntimeError, ValueError) as error:
                    warnings.append(f"无法扫描 {entry.path}：{error}")
        return children, files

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

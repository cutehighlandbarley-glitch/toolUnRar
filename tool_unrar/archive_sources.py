"""记录本次解压开始时的源文件身份，删源不能使用事后重新枚举的清单。"""

from __future__ import annotations

import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, Tuple

from .archive_checks import ArchiveTotals, volume_names, volume_pattern, volumes_confirmed
from .local_tools import plain_path
from .path_selection import PathExclusions


FileIdentity = Tuple[int, int, int, int, int]


def source_volumes(archive: Path, entries: Optional[Sequence[Path]] = None,
                   *, contiguous_only: bool = False) -> Tuple[Path, ...]:
    if not volume_pattern(archive.name):
        return (archive,)
    # 单个 ZIP/RAR 很常见。没有第一份副卷时不反复枚举同一大目录。
    # 就绪检查拿到完整目录清单时仍需检查中间缺卷。
    if contiguous_only and entries is None and archive.suffix.lower() in (".zip", ".rar"):
        first = ".z01" if archive.suffix.lower() == ".zip" else ".r00"
        if not archive.name.lower().endswith(".rar") or ".part" not in archive.stem.lower():
            if not any(archive.with_suffix(ext).exists() for ext in (first, first.upper())):
                return (archive,)
    children = archive.parent.iterdir() if entries is None else entries
    names = volume_names(archive.name, (path.name for path in children))
    return (archive, *(archive.with_name(name) for name in names[1:] if archive.with_name(name).is_file()))


def _identity(path: Path) -> FileIdentity:
    info = plain_path(path).lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("源压缩包不是普通文件")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True)
class ArchiveSources:
    """逐卷保留设备、文件编号、长度和时间，拒绝误删刚替换的同名文件。"""

    paths: Tuple[Path, ...]
    versions: Tuple[FileIdentity, ...]

    @classmethod
    def capture(cls, archive: Path, excluded: PathExclusions) -> "ArchiveSources":
        paths = source_volumes(archive, contiguous_only=True)
        if any(excluded.contains(path) for path in paths):
            raise ValueError("源包包含已关闭的分卷")
        return cls(paths, tuple(_identity(path) for path in paths))

    def check(self) -> None:
        if any(_identity(p) != version for p, version in zip(self.paths, self.versions)):
            raise ValueError("源压缩包或分卷在解压期间发生变化")

    def delete(self, totals: Optional[ArchiveTotals]) -> Tuple[Tuple[Path, ...], str]:
        """全部源文件复核通过才开始移除，任一操作失败均停止后续删除。"""

        if not volumes_confirmed(tuple(p.name for p in self.paths), totals):
            return (), "无法确认完整的分卷范围，已保留全部源文件"
        deleted = []
        try:
            self.check()
            for path, version in zip(self.paths, self.versions):
                if _identity(path) != version:
                    raise ValueError("源文件在删除前发生变化")
                path.unlink()
                deleted.append(path)
        except (OSError, ValueError) as error:
            return tuple(deleted), f"已停止删除源包，已删除 {len(deleted)} 个，剩余 {len(self.paths) - len(deleted)} 个。{error}"
        return tuple(deleted), ""

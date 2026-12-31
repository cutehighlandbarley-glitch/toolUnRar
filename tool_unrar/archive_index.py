"""一次目录盘点同时用于变更检查和压缩包识别，缓存仅保存各层自己的命中项。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence


# 限制单个目录和整次盘点的驻留内存，超过限制仍可走普通扫描。
MAX_DIRECTORY_JSON_BYTES = 512 * 1024
MAX_DIRECTORY_CACHE_ROWS = 20000


@dataclass(frozen=True)
class DirectoryListing:
    """文件名均来自本轮枚举，既不包含关闭项，也不包含链接和特殊文件。"""

    fingerprint: str
    directories: tuple[str, ...]
    files: tuple[str, ...]


def directory_key(path: Path) -> str:
    return os.path.normcase(str(path))


class ArchiveDirectoryIndex:
    """从本轮元数据清单读取普通文件，缓存不允许引入本轮目录以外的新路径。"""

    def __init__(
        self, listings: dict[Path, DirectoryListing],
        cached: dict[str, tuple[str, str]],
        save: Callable[[list[tuple[str, str, str]]], int],
    ) -> None:
        self.listings = listings
        self._cached = cached
        self._save = save
        self._pending: list[tuple[str, str, str]] = []

    def check(self, directory: Path, listing: DirectoryListing) -> Optional[tuple[Path, ...]]:
        cached = self._cached.get(directory_key(directory))
        if not cached or cached[0] != listing.fingerprint:
            return None
        try:
            names = json.loads(cached[1])
            if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                return None
            if not set(names).issubset(listing.files):
                return None
        except (ValueError, TypeError, RecursionError):
            return None
        return tuple(directory / name for name in names)

    def record_completed(self, directory: Path, listing: DirectoryListing, archives: Sequence[Path]) -> None:
        if len(self._pending) >= MAX_DIRECTORY_CACHE_ROWS:
            return
        names = json.dumps([item.name for item in archives], ensure_ascii=False)
        if len(names.encode("utf-8", "surrogatepass")) <= MAX_DIRECTORY_JSON_BYTES:
            self._pending.append((directory_key(directory), listing.fingerprint, names))

    def flush(self) -> int:
        if not self._pending:
            return 0
        batch, self._pending = self._pending, []
        return self._save(batch)

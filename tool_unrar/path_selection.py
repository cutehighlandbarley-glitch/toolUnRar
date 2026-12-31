"""统一目录开关的路径解析与递归排除规则。"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Iterable, Optional, Tuple


STAGE_PREFIX = ".toolunrar-stage-"


def absolute_path(path: Path) -> Path:
    """只规范化路径文本，不要求离线或已关闭的目录存在。"""

    return Path(os.path.abspath(str(Path(path).expanduser())))


def is_link_info(metadata: os.stat_result) -> bool:
    """兼容没有 Path.is_junction 的 Python，同时识别符号链接和 Windows 联接点。"""

    return stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_reparse_tag", 0) in (
        0xA0000003, 0xA000000C,
    )


def is_link_or_unreadable(path: Path) -> bool:
    """用于递归剪枝，无法确认目录身份时也不进入。"""

    try:
        return is_link_info(path.lstat())
    except OSError:
        return True


def plain_path(path: Path) -> Path:
    """拒绝链接和联接点，避免实际操作越出用户选定目录。"""

    value = Path(os.path.abspath(str(path)))
    for parent in (value, *value.parents):
        try:
            metadata = parent.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if is_link_info(metadata):
            raise ValueError("不处理符号链接或目录联接：{0}".format(parent))
    return value


def input_path(path: Path) -> Path:
    """兼容 Windows 的短文件名，只在确认没有链接的情况下展开系统别名。"""

    value = absolute_path(path)
    if os.name == "nt" and "~" in str(value):
        try:
            return plain_path(value).resolve(strict=False)
        except (OSError, ValueError, RuntimeError):
            pass
    return value


def disabled_paths_from_data(value: object, base_directory: Optional[Path] = None) -> Tuple[Path, ...]:
    """解析关闭列表，缺省空列表表示兼容旧版的全部启用。"""

    if not isinstance(value, (list, tuple)) or len(value) > 50:
        raise ValueError("关闭的路径必须是列表，最多 50 项")
    paths = []
    for item in value:
        if not isinstance(item, (str, os.PathLike)):
            raise ValueError("关闭路径列表中的每一项必须是路径文本")
        text = str(item).strip()
        if not text or len(text) > 32768 or any(ord(character) < 32 or ord(character) == 127 for character in text):
            raise ValueError("关闭路径为空、包含控制字符或长度过长")
        path = Path(text).expanduser()
        if base_directory is not None and not path.is_absolute():
            path = base_directory / path
        path = absolute_path(path)
        if path not in paths:
            paths.append(path)
    return tuple(paths)


class PathExclusions:
    """关闭优先于开启，同时保护关闭子树及指向该子树的链接。"""

    def __init__(self, paths: Iterable[Path] = ()) -> None:
        self.paths = tuple(dict.fromkeys(absolute_path(path) for path in paths))
        resolved = []
        for path in self.paths:
            try:
                resolved.append(path.resolve(strict=False))
            except (OSError, RuntimeError):
                resolved.append(path)
        self._boundaries = tuple(dict.fromkeys((*self.paths, *resolved)))
        # 边界和祖先关系只构建一次，查询时不再逐个展开所有管理路径的父目录。
        self._boundary_keys = frozenset(self._key(path) for path in self._boundaries)
        self._ancestor_keys = frozenset(key[:index] for key in self._boundary_keys
                                        for index in range(1, len(key) + 1))

    @staticmethod
    def _key(path: Path) -> Tuple[str, ...]:
        """按当前系统规范化路径组件，保留完整目录边界。"""

        return tuple(os.path.normcase(part) for part in path.parts)

    def _variants(self, path: Path) -> Tuple[Path, ...]:
        lexical = absolute_path(path)
        try:
            resolved = lexical.resolve(strict=False)
            return (lexical,) if resolved == lexical else (lexical, resolved)
        except (OSError, RuntimeError):
            return (lexical,)

    def contains_plain(self, path: Path) -> bool:
        """只用于已逐级确认无链接的绝对路径，避免对每个普通文件重新访问磁盘。"""

        if not self.paths:
            return False
        key = self._key(path)
        return any(key[:index] in self._boundary_keys for index in range(1, len(key) + 1))

    def contains(self, path: Path) -> bool:
        if not self.paths:
            return False
        return any(self.contains_plain(candidate) for candidate in self._variants(path))

    def protects_descendant(self, path: Path) -> bool:
        """父目录不能整体移动，否则会间接处理其中已关闭的目录。"""

        if not self.paths:
            return False
        return any(self._key(candidate) in self._ancestor_keys for candidate in self._variants(path))

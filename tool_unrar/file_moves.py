"""封装同盘且不覆盖目标的原生重命名，不支持时交由调用方校验复制。"""

from __future__ import annotations

import ctypes
import errno
import os
import sys
from functools import lru_cache
from pathlib import Path


_PLATFORM = sys.platform
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


@lru_cache(maxsize=1)
def _linux_rename_function():
    """按需查找本机接口，只缓存函数，不缓存任何文件路径或校验结果。"""

    try:
        function = ctypes.CDLL(None, use_errno=True).renameat2
    except (AttributeError, OSError):
        return None
    function.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    function.restype = ctypes.c_int
    return function


def rename_no_replace(source: Path, destination: Path) -> None:
    """由操作系统保证目标不存在；不能以普通的先检查再覆盖替代该保证。"""

    if _PLATFORM == "win32":
        # Windows 原生重命名在目标已存在时直接失败。
        os.rename(source, destination)
        return
    if _PLATFORM.startswith("linux"):
        function = _linux_rename_function()
        if function is None:
            raise NotImplementedError("当前系统未提供不覆盖重命名接口")
        result = function(_AT_FDCWD, os.fsencode(source), _AT_FDCWD, os.fsencode(destination), _RENAME_NOREPLACE)
        if result == 0:
            return
        error = ctypes.get_errno()
        if error in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            raise NotImplementedError("当前文件系统不支持不覆盖重命名")
        raise OSError(error, os.strerror(error), str(destination))
    raise NotImplementedError("当前系统改用完整校验复制")

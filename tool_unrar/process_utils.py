"""统一后台命令的启动选项，避免 Windows 桌面运行时闪现终端。"""

from __future__ import annotations

import subprocess
import sys
from typing import Any, Dict


def background_process_options() -> Dict[str, Any]:
    """只隐藏后台命令；用户主动打开的交互式登录终端不使用此选项。"""

    if sys.platform != "win32":
        return {}
    startup_info = subprocess.STARTUPINFO()
    startup_info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup_info.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": subprocess.CREATE_NO_WINDOW,
        "startupinfo": startup_info,
    }

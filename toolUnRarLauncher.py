#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 双击启动本机服务并自动打开浏览器的入口。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from tool_unrar.cli import main
from tool_unrar.config import application_directory


INITIAL_FILE_NAMES = (
    "config.json",
    "passwords.txt",
    "cleanup_rules.json",
)


def launcher_arguments(arguments: Sequence[str]) -> List[str]:
    """无参数双击时使用固定端口，传参时保留用户选择。"""

    values = list(arguments)
    return values or ["--web", "--port", "8765"]


def bundled_defaults_directory() -> Path:
    """返回源码目录或单文件 EXE 的内置初始配置目录。"""

    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / "launcher_defaults"
    return Path(__file__).resolve().parent


def ensure_initial_files(destination_directory: Optional[Path] = None) -> None:
    """首次启动时释放配置文件，已有用户文件绝不覆盖。"""

    source_directory = bundled_defaults_directory()
    destination_directory = destination_directory or application_directory()
    destination_directory.mkdir(parents=True, exist_ok=True)
    for file_name in INITIAL_FILE_NAMES:
        source = source_directory / file_name
        destination = destination_directory / file_name
        if destination.exists() or not source.is_file():
            continue
        try:
            shutil.copy2(source, destination)
        except OSError as error:
            print("无法创建初始文件 {0}：{1}".format(destination, error))


if __name__ == "__main__":
    ensure_initial_files()
    arguments = sys.argv[1:]
    raise SystemExit(main(launcher_arguments(arguments), fallback_if_port_in_use=not arguments))

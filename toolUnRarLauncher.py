#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 双击启动本机服务并自动打开浏览器的入口。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional, Sequence

from tool_unrar.cli import main
from tool_unrar.config import application_directory
from tool_unrar.passwords import ensure_empty_book
from tool_unrar.settings_file import LEGACY_SECTIONS, SettingsFile, read_json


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
    """根据公开示例初始化配置，并按需创建空密码本。"""

    source_directory = bundled_defaults_directory()
    destination_directory = destination_directory or application_directory()
    destination_directory.mkdir(parents=True, exist_ok=True)
    config = SettingsFile(destination_directory / "config.json")
    if not config.path.is_file():
        template = read_json(source_directory / "config.example.json")
        template.setdefault("password_file", "passwords.txt")
        for name, filename in LEGACY_SECTIONS.items():
            if (destination_directory / filename).is_file():
                template.pop(name, None)
        with config.edit() as current:
            if not config.path.is_file():
                current.update(template)
    ensure_empty_book(destination_directory / "passwords.txt")


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if not arguments:
        ensure_initial_files()
    raise SystemExit(main(launcher_arguments(arguments), fallback_if_port_in_use=not arguments))

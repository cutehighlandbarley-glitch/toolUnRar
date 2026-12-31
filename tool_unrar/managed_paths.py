"""程序自用路径只用于本次操作的读写边界，不写回用户的目录开关。"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Iterable

from .config import ConfigError, application_directory
from .path_selection import input_path
from .settings_file import SettingsFile
from .workspace_instance import INSTANCE_NAME
from .update_download import DOWNLOAD_DIRECTORY


_DATABASES = (
    "password_stats", "junk_library", "extraction_history", "task_queue", "file_operations",
    "netdisk_history", "folder_monitor", "run_records", "scan_history",
)
_DATA_PATHS = (
    "backups", "pending_restore.json", "desktop_profile", "desktop.instance", "desktop.log",
    INSTANCE_NAME, DOWNLOAD_DIRECTORY, ".session_token", "nas_download_key.txt", "passwords.txt", "junk_files",
)
_PROGRAM_PATHS = (
    "toolUnRar-Desktop.exe", "toolUnRar-Launcher.exe", "7z.exe", "7z.dll", "7zzs", "7zz",
    "tool_unrar", "_desktop_runtime", DOWNLOAD_DIRECTORY, "build", "tests", "scripts", "dist",
)


def application_paths(config_path: Path) -> tuple[Path, ...]:
    """覆盖数据、备份、程序和 SQLite 辅助文件，兼容独立数据目录。"""

    config = SettingsFile(config_path)
    data = config.path.parent
    program = application_directory()
    executable = (Path(sys.executable),) if getattr(sys, "frozen", False) else ()
    return (*config.managed_paths(), *executable, *(data / name for name in _DATA_PATHS),
            *(program / name for name in _PROGRAM_PATHS),
            *(data / (name + ".sqlite3" + suffix) for name in _DATABASES for suffix in ("", "-wal", "-shm")))


def cli_paths(config_path: Path, password_file: Path) -> tuple[Path, ...]:
    """只读取当前隔离目录设置，命令行预览无需初始化样本库或启动服务。"""

    storage = SettingsFile(config_path)
    try:
        value = storage.section("junk").read().get("quarantine_directory")
        if value is not None and not isinstance(value, str):
            raise ValueError("垃圾文件夹需要使用路径文本")
        quarantine = storage.path.parent / Path(value or "junk_files").expanduser()
    except (OSError, ValueError) as error:
        raise ConfigError(f"无法读取垃圾隔离位置，请检查配置文件（{error}）") from error
    stats = password_file.parent / "password_stats.sqlite3"
    return tuple(dict.fromkeys((*application_paths(config_path), password_file, quarantine, stats,
                               Path(str(stats) + "-wal"), Path(str(stats) + "-shm"))))


def scan_exclusions(roots: Iterable[Path], disabled: Iterable[Path], managed: Iterable[Path],
                    follow_links: bool) -> tuple[Path, ...]:
    """只把与本次扫描范围相交的管理路径交给遍历器，避免逐文件展开无关目录。"""

    paths = tuple(dict.fromkeys(managed))
    if not paths:
        return tuple(disabled)
    if follow_links:
        return tuple(dict.fromkeys((*disabled, *paths)))
    inputs = {input_path(path) for path in roots}
    ancestors = {parent for root in inputs for parent in (root, *root.parents)}
    related = (item for item in map(input_path, paths)
               if item in ancestors or any(parent in inputs for parent in item.parents))
    return tuple(dict.fromkeys((*disabled, *related)))

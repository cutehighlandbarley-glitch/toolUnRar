"""集中保存应用设置，兼容旧版分散的 JSON 文件。"""

from __future__ import annotations

import errno
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping


LEGACY_SECTIONS = {
    "cleanup": "cleanup_rules.json",
    "ssh": "remote_hosts.json",
    "netdisk": "netdisk_settings.json",
    "website_accounts": "website_accounts.json",
    "website_credentials": "website_credentials.json",
    "desktop": "desktop_state.json",
    "backup": "backup_settings.json",
}
SETTINGS_SECTIONS = frozenset((*LEGACY_SECTIONS, "monitor", "junk", "folder_tools", "interface", "password_weights"))
PRIVATE_SECTIONS = frozenset(("ssh", "website_accounts", "website_credentials"))


def read_json(path: Path) -> dict[str, Any]:
    # Windows 在其他进程原子替换配置时可能短暂拒绝读取。权限持续不足时保留原始错误。
    for attempt in range(5):
        try:
            text = path.read_text(encoding="utf-8-sig")
            break
        except FileNotFoundError:
            return {}
        except PermissionError:
            if os.name != "nt" or attempt == 4:
                raise
            time.sleep(0.025)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("配置文件最外层必须是 JSON 对象")
    return data


def atomic_json(path: Path, value: Mapping[str, Any], *, staging: Path | None = None) -> None:
    atomic_text(path, json.dumps(dict(value), ensure_ascii=False, indent=2) + "\n", staging=staging)


def atomic_text(path: Path, text: str, *, staging: Path | None = None) -> None:
    """独占创建临时文件，落盘后替换，保留原文件直至写入成功。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=staging or path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        deadline = time.monotonic() + 1
        while True:
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if os.name != "nt" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.025)
    finally:
        temporary.unlink(missing_ok=True)


class SettingsFile:
    """所有页面通过锁定、读取、修改和原子替换更新同一个文档。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.staging = self.path.with_name(f".{self.path.name}-state")
        self.lock_path = self.staging / "write.lock"

    def read(self) -> dict[str, Any]:
        return read_json(self.path)

    @contextmanager
    def locked(self) -> Iterator[None]:
        self.staging.mkdir(parents=True, exist_ok=True)
        # 桌面、网页和命令行可能同时保存。独立锁文件在替换 JSON 后仍有效。
        with self.lock_path.open("a+b") as stream:
            if os.name == "nt":
                import msvcrt

                deadline = time.monotonic() + 10
                while True:
                    try:
                        stream.seek(0)
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as error:
                        if error.errno != errno.EACCES or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.025)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            yield

    @contextmanager
    def edit(self) -> Iterator[dict[str, Any]]:
        with self.locked():
            current = self.read()
            before = json.dumps(current, ensure_ascii=False)
            yield current
            if json.dumps(current, ensure_ascii=False) != before:
                atomic_json(self.path, current, staging=self.staging)

    def write(self, data: Mapping[str, Any]) -> None:
        with self.edit() as current:
            current.clear()
            current.update(data)

    def section(self, key: str) -> SettingsSection:
        return SettingsSection(self, key)

    def migrate_legacy(self) -> None:
        existing = self.read()
        for key, filename in LEGACY_SECTIONS.items():
            legacy = self.path.parent / filename
            if key in existing or not legacy.is_file():
                continue
            try:
                self.section(key).initialize(read_json(legacy))
            except (UnicodeError, ValueError):
                # 单个旧文件损坏时仍可使用其他功能，原文件供人工恢复。
                continue

    def managed_paths(self) -> tuple[Path, ...]:
        return (self.path, self.staging, *(self.path.parent / name for name in LEGACY_SECTIONS.values()))


class SettingsSection:
    def __init__(self, file: SettingsFile, key: str) -> None:
        self.file = file
        self.key = key
        self.path = file.path

    def _read(self, document: Mapping[str, Any]) -> dict[str, Any]:
        value = document.get(self.key, {})
        if not isinstance(value, dict):
            raise ValueError(f"配置区段 {self.key} 必须是 JSON 对象")
        return value

    def read_optional(self) -> dict[str, Any] | None:
        document = self.file.read()
        return self._read(document) if self.key in document else None

    def read(self) -> dict[str, Any]:
        return self.read_optional() or {}

    def initialize(self, data: Mapping[str, Any]) -> None:
        with self.file.edit() as current:
            current.setdefault(self.key, dict(data))

    @contextmanager
    def edit(self) -> Iterator[dict[str, Any]]:
        with self.file.edit() as current:
            value = self._read(current)
            yield value
            current[self.key] = value

    def write(self, data: Mapping[str, Any]) -> None:
        with self.edit() as current:
            current.clear()
            current.update(data)


def settings_store(source: Path | SettingsSection) -> SettingsFile | SettingsSection:
    return source if isinstance(source, SettingsSection) else SettingsFile(source)

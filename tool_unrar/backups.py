"""生成可校验的本地备份，并在服务下次启动前恢复选定快照。"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
import uuid
import zipfile
import re
from contextlib import closing
from pathlib import Path
from typing import BinaryIO, Dict, Mapping

from .local_tools import now_text, plain_path
from .settings_file import PRIVATE_SECTIONS, SettingsFile, atomic_json


BACKUP_FILES = ("config.json", "passwords.txt", "cleanup_rules.json", "password_stats.sqlite3",
                "junk_library.sqlite3", "extraction_history.sqlite3", "netdisk_settings.json", "file_operations.sqlite3",
                "run_records.sqlite3")
MAX_BACKUP_BYTES = 256 * 1024 * 1024
_OMIT_FROM_BACKUP = PRIVATE_SECTIONS | {"backup", "desktop"}
_BACKUP_LEGACY_SECTIONS = {"cleanup_rules.json": "cleanup", "netdisk_settings.json": "netdisk"}


class LocalBackups:
    """只读备份白名单文件，不复制网站凭据、浏览器资料或 OAuth 令牌。"""

    def __init__(self, directory: Path, password_file: Path, config: SettingsFile | None = None) -> None:
        self.directory = Path(directory).resolve()
        self.password_file = Path(password_file).resolve()
        self.backup_directory = self.directory / "backups"
        self.config = config or SettingsFile(self.directory / "config.json")
        self._policy = self.config.section("backup")
        self.pending_path = self.directory / "pending_restore.json"
        self._lock = threading.RLock()

    def policy(self) -> Dict[str, object]:
        try:
            value = self._policy.read()
            return {"enabled": value.get("enabled") is True, "keep": max(1, min(100, int(value.get("keep", 5)))), "last_backup_at": str(value.get("last_backup_at", ""))}
        except (OSError, ValueError, TypeError, AttributeError):
            return {"enabled": False, "keep": 5, "last_backup_at": ""}

    def save_policy(self, data: Mapping[str, object]) -> Dict[str, object]:
        if not isinstance(data.get("enabled"), bool) or type(data.get("keep")) is not int or not 1 <= data["keep"] <= 100:
            raise ValueError("自动备份开关或保留数量无效，保留数量应为 1～100")
        with self._lock:
            with self._policy.edit() as value:
                value.update(enabled=data["enabled"], keep=data["keep"])
            if data["enabled"]:
                self.maybe_backup()
        return self.overview()

    def _path(self, name: str) -> Path:
        if name == "config.json":
            return self.config.path
        if name == "passwords.txt":
            return self.password_file
        if name == "password_stats.sqlite3":
            return self.password_file.parent / name
        return self.directory / name

    def create(self, *, reason: str = "manual") -> Dict[str, object]:
        with self._lock:
            plain_path(self.backup_directory).mkdir(parents=True, exist_ok=True)
            backup_id = "{0}-{1}.zip".format(time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:10])
            destination = self.backup_directory / backup_id
            temporary = destination.with_suffix(".tmp")
            manifest = {"format": 1, "created_at": now_text(), "reason": reason, "files": {}}
            configuration = self.config.read()
            try:
                with tempfile.TemporaryDirectory(prefix="toolUnRar-backup-") as staging, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                    for name in BACKUP_FILES:
                        source = self._path(name)
                        if name in _BACKUP_LEGACY_SECTIONS and _BACKUP_LEGACY_SECTIONS[name] in configuration:
                            continue
                        if not source.is_file():
                            continue
                        plain_path(source)
                        if name.endswith(".sqlite3"):
                            staged = Path(staging) / name
                            # SQLite 自带备份接口读取一致快照，不能直接复制活动数据库。
                            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original, closing(sqlite3.connect(str(staged))) as copy:
                                original.backup(copy)
                            content = staged.read_bytes()
                        elif name == "config.json":
                            content = json.dumps({key: value for key, value in configuration.items()
                                                  if key not in _OMIT_FROM_BACKUP}, ensure_ascii=False, indent=2).encode("utf-8")
                        else:
                            content = source.read_bytes()
                        if len(content) > MAX_BACKUP_BYTES:
                            raise ValueError("单个备份文件超过 256 MB，请先整理历史记录")
                        manifest["files"][name] = {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
                        archive.writestr(name, content)
                    archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
            policy = self.policy()
            with self._policy.edit() as value:
                value["last_backup_at"] = manifest["created_at"]
            self._prune(int(policy["keep"]))
            return {"id": backup_id, "path": str(destination), "created_at": manifest["created_at"], "file_count": len(manifest["files"]), "message": "本地备份已完成"}

    def maybe_backup(self) -> None:
        """自动备份在启用后每天至多一次，任务结束时检查。"""

        with self._lock:
            policy = self.policy()
            if not policy["enabled"]:
                return
            from datetime import datetime, timezone
            try:
                previous = datetime.fromisoformat(str(policy["last_backup_at"]))
                due = (datetime.now(timezone.utc) - previous).total_seconds() >= 86400
            except (ValueError, TypeError):
                due = True
            if due:
                self.create(reason="automatic")

    def _prune(self, keep: int) -> None:
        """仅删除本工具生成并带有效清单的旧备份，保留待恢复快照。"""

        pending = ""
        try:
            pending = json.loads(self.pending_path.read_text(encoding="utf-8")).get("id", "")
        except (OSError, ValueError, AttributeError):
            pass
        for item in self._list()[keep:]:
            if item["id"] != pending:
                plain_path(self.backup_directory / item["id"]).unlink()

    def _list(self):
        items = []
        if not self.backup_directory.is_dir():
            return items
        for path in self.backup_directory.glob("*.zip"):
            if path.is_symlink() or not re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{10}\.zip", path.name):
                continue
            try:
                with zipfile.ZipFile(path) as archive:
                    manifest = json.loads(archive.read("manifest.json"))
                    if manifest.get("format") != 1 or not isinstance(manifest.get("files"), dict):
                        continue
                items.append({"id": path.name, "created_at": manifest["created_at"], "reason": manifest.get("reason", "manual"), "size": path.stat().st_size, "file_count": len(manifest["files"]), "file_time": path.stat().st_mtime_ns})
            except (OSError, ValueError, KeyError, zipfile.BadZipFile):
                continue
        return sorted(items, key=lambda item: (item["created_at"], item["file_time"]), reverse=True)

    def overview(self) -> Dict[str, object]:
        with self._lock:
            return {"settings": self.policy(), "directory": str(self.backup_directory), "backups": self._list(), "restore_pending": self.pending_path.exists()}

    def open_download(self, backup_id: str) -> BinaryIO:
        """只打开备份列表内的快照，并在释放保留策略的锁前拿到文件句柄。"""

        with self._lock:
            if backup_id not in {item["id"] for item in self._list()}:
                raise ValueError("请选择备份列表中的快照")
            return plain_path(self.backup_directory / backup_id).open("rb")

    def _validated_contents(self, backup_id: str) -> Dict[str, bytes]:
        if not isinstance(backup_id, str) or backup_id not in {item["id"] for item in self._list()}:
            raise ValueError("只能恢复本地备份列表中的快照")
        with zipfile.ZipFile(plain_path(self.backup_directory / backup_id)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            names = set(manifest["files"])
            if not names.issubset(BACKUP_FILES) or len(archive.infolist()) != len(names) + 1:
                raise ValueError("备份清单包含未知或重复文件")
            contents = {}
            for name, record in manifest["files"].items():
                metadata = archive.getinfo(name)
                if metadata.file_size > MAX_BACKUP_BYTES:
                    raise ValueError("备份文件超过大小上限")
                content = archive.read(name)
                if len(content) != record["size"] or hashlib.sha256(content).hexdigest() != record["sha256"]:
                    raise ValueError("备份内容校验失败，未恢复任何文件")
                if name.endswith(".json"):
                    if not isinstance(json.loads(content.decode("utf-8-sig")), dict):
                        raise ValueError("备份配置必须是 JSON 对象")
                elif name.endswith(".sqlite3"):
                    with tempfile.TemporaryDirectory(prefix="toolUnRar-backup-validate-") as directory:
                        staged = Path(directory) / name
                        staged.write_bytes(content)
                        with closing(sqlite3.connect(staged.as_uri() + "?mode=ro", uri=True)) as database:
                            if database.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                                raise ValueError("备份数据库完整性检查失败")
                contents[name] = content
            return contents

    def schedule_restore(self, backup_id: str) -> Dict[str, object]:
        with self._lock:
            self._validated_contents(backup_id)
            atomic_json(self.pending_path, {"id": backup_id})
        return {"message": "已安排恢复，下次重新启动应用时执行；恢复前会自动备份当前数据", "restore_pending": True}

    def cancel_restore(self) -> Dict[str, object]:
        with self._lock:
            self.pending_path.unlink(missing_ok=True)
        return {"message": "已取消待恢复快照，现有数据保持不变"}

    def apply_pending_restore(self) -> bool:
        """仅在数据库和工作线程尚未打开前恢复，失败时回滚已替换的文件。"""

        with self._lock:
            if not self.pending_path.exists():
                return False
            backup_id = json.loads(self.pending_path.read_text(encoding="utf-8"))["id"]
            contents = self._validated_contents(backup_id)
            self.create(reason="before_restore")
            legacy_settings = {section: json.loads(contents.pop(name))
                               for name, section in _BACKUP_LEGACY_SECTIONS.items() if name in contents}
            if "config.json" in contents or legacy_settings:
                # 换电脑恢复时仍使用当前选定的本地密码本位置。
                configuration = self.config.read()
                restored = json.loads(contents["config.json"]) if "config.json" in contents else {}
                configuration.update({**legacy_settings, **{key: value for key, value in restored.items()
                                                              if key not in _OMIT_FROM_BACKUP}})
                configuration["password_file"] = str(self.password_file)
                contents["config.json"] = json.dumps(configuration, ensure_ascii=False, indent=2).encode("utf-8")
            originals = {}
            replaced = []
            try:
                for name, content in contents.items():
                    destination = plain_path(self._path(name))
                    originals[name] = destination.read_bytes() if destination.is_file() else None
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    temporary = destination.with_name(destination.name + ".restore-" + uuid.uuid4().hex)
                    try:
                        temporary.write_bytes(content)
                        os.replace(temporary, destination)
                    finally:
                        temporary.unlink(missing_ok=True)
                    replaced.append(name)
                    # 正常停机后的辅助文件不能覆盖已恢复的数据库快照。
                    if name.endswith(".sqlite3"):
                        for suffix in ("-wal", "-shm", "-journal"):
                            plain_path(Path(str(destination) + suffix)).unlink(missing_ok=True)
            except Exception:
                for name in reversed(replaced):
                    destination = self._path(name)
                    if originals[name] is None:
                        destination.unlink(missing_ok=True)
                    else:
                        destination.write_bytes(originals[name])
                raise
            self.pending_path.unlink()
            return True

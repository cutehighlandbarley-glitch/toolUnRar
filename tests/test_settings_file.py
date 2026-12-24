"""验证旧设置迁移、并发写入与可共享文件的内容边界。"""

import json
import sqlite3
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tool_unrar.backups import LocalBackups
from tool_unrar.config import load_settings, save_settings, settings_from_mapping
from tool_unrar.folder_monitor import FolderMonitorRepository
from tool_unrar.junk_library import JunkLibrary
from tool_unrar.password_stats import PasswordStatistics
from tool_unrar.remote import RemoteHostStore
from tool_unrar.settings_file import PRIVATE_SECTIONS, SettingsFile, atomic_json
from tool_unrar.web_app import workspace_settings


class SettingsFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = SettingsFile(self.root / "config.json")
        self.password_file = self.root / "passwords.txt"
        self.password_file.write_text("测试密码本\n", encoding="utf-8")
        extraction = settings_from_mapping({"password_file": "passwords.txt"}, self.root)
        save_settings(extraction, self.config.path)

    def test_settings_read_retries_only_short_windows_sharing_conflicts(self):
        with patch("tool_unrar.settings_file.os.name", "nt"), patch("tool_unrar.settings_file.time.sleep"):
            with patch.object(Path, "read_text", side_effect=[PermissionError(), '{"interface": {"compact": true}}']):
                self.assertTrue(self.config.read()["interface"]["compact"])
            with patch.object(Path, "read_text", side_effect=PermissionError()) as read:
                with self.assertRaises(PermissionError):
                    self.config.read()
                self.assertEqual(read.call_count, 5)
            with patch.object(Path, "read_text", return_value="{") as read:
                with self.assertRaises(json.JSONDecodeError):
                    self.config.read()
                read.assert_called_once()

    def test_legacy_connection_and_database_settings_migrate_in_place(self):
        hosts = {"hosts": [{"id": "test-nas", "name": "测试主机", "address": "nas.example.invalid",
                            "port": 22, "username": "tester", "password": "测试连接密码"}],
                 "startup_workspace": {"host_id": "test-nas", "port": 8765}}
        legacy = self.root / "remote_hosts.json"
        atomic_json(legacy, hosts)
        legacy_bytes = legacy.read_bytes()
        atomic_json(self.root / "netdisk_settings.json", {"destination": "待整理"})
        self.config.migrate_legacy()
        store = RemoteHostStore(self.config.section("ssh"))
        self.assertEqual(store.get("test-nas").password, "测试连接密码")
        self.assertEqual(store.startup_workspace()["port"], 8765)
        store.save_startup_workspace("test-nas", 9000, False)
        self.config.migrate_legacy()
        self.assertEqual(store.startup_workspace(), {})
        self.assertEqual(store.last_workspace()["port"], 9000)
        self.assertEqual(legacy.read_bytes(), legacy_bytes)

        monitor = FolderMonitorRepository(self.root / "folder_monitor.sqlite3")
        with closing(sqlite3.connect(monitor.database_path)) as conn, conn:
            conn.execute("UPDATE monitor_settings SET enabled = 1, interval_seconds = 60")
        monitor.use_settings(self.config.section("monitor"))
        library = JunkLibrary(self.root / "junk_library.sqlite3", self.root / "junk_files")
        with closing(sqlite3.connect(library.database_path)) as conn, conn:
            conn.execute("INSERT INTO junk_settings (key, value, updated_at) VALUES (?, ?, '')",
                         ("quarantine_retention_days", "62"))
        library.use_settings(self.config.section("junk"))
        stats = PasswordStatistics(self.root / "password_stats.sqlite3", self.config.path)
        with closing(sqlite3.connect(stats.database_path)) as conn, conn:
            conn.execute("UPDATE password_ranking_state SET weight_recent = 40")
        stats.use_configured_weights()
        self.assertEqual(self.config.read()["monitor"]["interval_seconds"], 60)
        self.assertEqual(library.get_quarantine_retention_days(), 62)
        self.assertEqual(stats.snapshot().weights.recent, 40)
        self.assertEqual(self.config.read()["netdisk"]["destination"], "待整理")

    def test_independent_updates_share_one_document(self):
        def save(index):
            with self.config.section("ssh").edit() as settings:
                settings[str(index)] = index
            workspace_settings(self.config.path, {"interface": {"compact": bool(index % 2)}})

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(save, range(24)))
        save_settings(load_settings(self.config.path), self.config.path)
        self.assertEqual(len(self.config.read()["ssh"]), 24)
        self.assertEqual(self.config.read()["password_file"], "passwords.txt")
        workspace_settings(self.config.path, {"folder_tools": {"target_paths": ["测试目录"], "recursive": False}})
        self.assertEqual(workspace_settings(self.config.path)["folder_tools"]["target_paths"], ["测试目录"])
        with self.assertRaises(ValueError):
            workspace_settings(self.config.path, {"ssh": {"hosts": []}})

    def test_backup_omits_and_restore_preserves_connection_credentials(self):
        for key in PRIVATE_SECTIONS:
            self.config.section(key).write({"example": "私有设置"})
        self.config.section("cleanup").write({"file_patterns": ["*.tmp"]})
        backups = LocalBackups(self.root, self.password_file, self.config)
        saved = backups.create()
        with zipfile.ZipFile(saved["path"]) as archive:
            document = json.loads(archive.read("config.json"))
        self.assertFalse(PRIVATE_SECTIONS & document.keys())
        self.config.section("ssh").write({"example": "当前连接配置"})
        self.config.section("cleanup").write({"file_patterns": ["*.old"]})
        backups.schedule_restore(saved["id"])
        self.assertTrue(backups.apply_pending_restore())
        self.assertEqual(self.config.read()["ssh"], {"example": "当前连接配置"})
        self.assertEqual(self.config.read()["cleanup"], {"file_patterns": ["*.tmp"]})

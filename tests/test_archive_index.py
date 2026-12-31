"""验证扫描预检复用、缓存边界与不同文件系统上的目录语义。"""

import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tool_unrar.config import load_settings, save_settings
from tool_unrar.models import AppSettings
from tool_unrar.path_selection import STAGE_PREFIX
from tool_unrar.scan_cache import ScanCache
from tool_unrar.scanner import ArchiveScanner
from tool_unrar.service import scan_configured_targets


class ArchiveIndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = self.root / "待扫描"
        self.data.mkdir()
        self.settings = AppSettings(self.data, (".zip", ".7z"), self.root / "passwords.txt")
        self.cache = ScanCache(self.root / "cache.db")

    def scan(self, **changes):
        return scan_configured_targets(replace(self.settings, **changes), scan_cache=self.cache)

    def test_one_enumeration_per_directory_even_with_disabled_paths(self):
        child = self.data / "子目录"
        child.mkdir()
        expected = child / "1.zip"
        expected.touch()
        disabled = self.data / "关闭"
        disabled.mkdir()
        (disabled / "忽略.zip").touch()
        for cached in (False, True):
            with patch("os.scandir", wraps=os.scandir) as enumerate_dirs:
                result = self.scan(disabled_target_paths=(disabled,))
            self.assertEqual(result.archives, (expected,))
            self.assertEqual(result.cached, cached)
            self.assertEqual(enumerate_dirs.call_count, 2)

    def test_new_archive_detected_when_directory_timestamp_preserved(self):
        old = self.data.stat()
        self.assertEqual(self.scan().archives, ())
        added = self.data / "新增.7z"
        added.touch()
        os.utime(self.data, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(self.scan().archives, (added,))

    def test_changed_extensionless_file_invalidates_per_directory_record(self):
        sample = self.data / "无后缀"
        sample.write_bytes(b"text")
        self.assertEqual(self.scan(include_extensionless_files=True).archives, ())
        sample.write_bytes(b"PK\x03\x04demo")
        self.assertEqual(self.scan(include_extensionless_files=True).archives, (sample,))

    def test_cache_cannot_add_files_outside_selected_folder(self):
        outside = self.root / "外部.zip"
        outside.touch()
        selected = self.data / "真实.zip"
        selected.touch()
        self.assertEqual(self.scan().archives, (selected,))
        with closing(sqlite3.connect(self.cache.path)) as db, db:
            db.execute("UPDATE scan_cache SET payload=?", (json.dumps({"archives": [str(outside)]}),))
            db.execute("UPDATE archive_directory_cache SET archives=?", (json.dumps(["../外部.zip"]),))
        self.cache = ScanCache(self.cache.path)
        result = self.scan()
        self.assertFalse(result.cached)
        self.assertEqual(result.archives, (selected,))

    def test_stage_folder_skipped_but_similarly_named_archive_scanned(self):
        stage = self.data / (STAGE_PREFIX + "test")
        stage.mkdir()
        (stage / "partial.zip").touch()
        normal = self.data / (STAGE_PREFIX + "customer.zip")
        normal.touch()
        self.assertEqual(self.scan().archives, (normal,))
        self.assertEqual(ArchiveScanner().scan(self.data, (".zip",)).archives, (normal,))

    @unittest.skipIf(os.name == "nt", "大小写敏感的文件系统")
    def test_case_sensitive_subdirectories_are_distinct(self):
        for name in ("Photos", "photos"):
            folder = self.data / name
            if folder.exists():
                self.skipTest("当前文件系统不区分大小写")
            folder.mkdir()
            (folder / "sample.7z").touch()
        self.assertEqual(len(self.scan().archives), 2)
        self.assertEqual(len(ArchiveScanner().scan(self.data, (".7z",)).archives), 2)

    @unittest.skipIf(os.name == "nt", "需要支持命名管道")
    def test_named_pipes_are_never_opened_to_read_headers(self):
        os.mkfifo(self.data / "管道")
        os.mkfifo(self.data / "pipe.zip")
        with patch.object(ArchiveScanner, "has_archive_signature", side_effect=AssertionError("读取了非普通文件")):
            self.assertEqual(self.scan(include_extensionless_files=True).archives, ())
            self.assertEqual(ArchiveScanner().scan(self.data, (".zip",), include_extensionless_files=True).archives, ())

    def test_file_link_is_not_normalized_into_its_target(self):
        linked = self.data / "链接.zip"
        actual = self.root / "外部.zip"
        actual.touch()
        try:
            linked.symlink_to(actual)
        except OSError:
            self.skipTest("当前环境不允许建立文件链接")
        config = self.root / "config.json"
        save_settings(replace(self.settings, target_path=linked), config)
        restored = load_settings(config)
        self.assertEqual(restored.scan_targets, (linked,))
        self.assertFalse(scan_configured_targets(restored, scan_cache=self.cache).archives)
        self.assertFalse(self.scan().archives)
        self.assertFalse(self.scan(follow_symlinks=True).archives)

    def test_follow_directory_switch_and_loop(self):
        link = self.data / "目录链接"
        real = self.root / "外部"
        real.mkdir()
        sample = real / "资料.zip"
        sample.touch()
        if os.name == "nt":
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)],
                                    capture_output=True, creationflags=0x08000000)
            if result.returncode:
                self.skipTest("当前环境不允许建立目录联接")
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(real, target_is_directory=True)
            (real / "回到起点").symlink_to(self.data, target_is_directory=True)
        self.assertFalse(self.scan().archives)
        self.assertFalse(ArchiveScanner().scan(self.data, (".zip",)).archives)
        self.assertEqual(self.scan(follow_symlinks=True).archives, (sample,))
        self.assertFalse(self.scan(follow_symlinks=True, disabled_target_paths=(real,)).archives)

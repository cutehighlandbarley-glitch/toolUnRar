"""在临时目录验证只读盘点、关闭目录、内容校验及快照边界。"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tool_unrar.file_analysis import FileAnalysisService


class FileAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.target = self.root / "分析目录"
        self.target.mkdir()
        self.service = FileAnalysisService()

    def tearDown(self):
        self.temporary.cleanup()

    def scan(self, **options):
        return self.service.scan({"target_paths": [str(self.target)], **options})

    def test_counts_groups_overlap_and_no_file_content_is_read(self):
        child = self.target / "子目录"
        child.mkdir()
        (self.target / "中文.TXT").write_bytes(b"abc")
        (child / "图片.jpg").write_bytes(b"picture")
        (child / "无后缀").touch()
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.target.rglob("*") if path.is_file()}
        with patch.object(Path, "open", side_effect=AssertionError("盘点不得读取文件内容")):
            scan = self.service.scan({"target_paths": [str(child), str(self.target), str(child)]})
        self.assertEqual((scan["file_count"], scan["directory_count"], scan["total_size"]), (3, 2, 10))
        self.assertEqual(scan["target_paths"], [str(self.target)])
        self.assertEqual([item["size"] for item in scan["largest_files"]], [7, 3, 0])
        self.assertEqual({item["name"] for item in scan["extensions"]}, {".txt", ".jpg", "（无后缀）"})
        self.assertEqual(before, {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before})

    def test_disabled_subtree_and_managed_paths_are_not_counted(self):
        disabled = self.target / "关闭子目录"
        disabled.mkdir()
        (disabled / "不读取.bin").write_bytes(b"hidden")
        managed = self.target / "config.json"
        managed.write_bytes(b"managed")
        (self.target / "正常.txt").write_bytes(b"ok")
        self.service = FileAnalysisService(lambda: (managed,))
        scan = self.scan(disabled_target_paths=[str(disabled)])
        self.assertEqual(scan["file_count"], 1)
        self.assertEqual(scan["total_size"], 2)
        with self.assertRaises(ValueError):
            self.scan(disabled_target_paths=[str(self.target)])

    def test_empty_files_and_hash_comparison(self):
        source = self.target / "文件.txt"
        source.write_bytes(b"example")
        empty = self.target / "空文件"
        empty.touch()
        before = source.stat().st_mtime_ns
        scan = self.scan()
        candidate = next(item for item in scan["largest_files"] if item["path"] == str(source))
        payload = {"scan_id": scan["scan_id"], "selected_ids": [candidate["id"]], "expected_sha256": hashlib.sha256(b"example").hexdigest().upper()}
        result = self.service.hash_files(payload)
        self.assertTrue(result["results"][0]["matched"], result)
        self.assertEqual(result["failed"], 0)
        result = self.service.hash_files({**payload, "expected_sha256": "0" * 64})
        self.assertEqual(result["mismatched"], 1)
        empty_id = next(item["id"] for item in scan["largest_files"] if item["path"] == str(empty))
        result = self.service.hash_files({"scan_id": scan["scan_id"], "selected_ids": [empty_id]})
        self.assertEqual(result["results"][0]["sha256"], hashlib.sha256(b"").hexdigest())
        self.assertEqual(source.stat().st_mtime_ns, before)

    def test_changed_or_deleted_file_does_not_return_old_checksum(self):
        path = self.target / "文件"
        path.write_bytes(b"before")
        scan = self.scan()
        payload = {"scan_id": scan["scan_id"], "selected_ids": [scan["largest_files"][0]["id"]]}
        path.write_bytes(b"after")
        result = self.service.hash_files(payload)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["results"][0]["sha256"], "")
        path.unlink()
        self.assertEqual(self.service.hash_files(payload)["failed"], 1)

    def test_newly_managed_or_disabled_file_cannot_be_hashed(self):
        path = self.target / "文件"
        path.write_bytes(b"data")
        protected = []
        self.service = FileAnalysisService(lambda: protected)
        scan = self.scan()
        payload = {"scan_id": scan["scan_id"], "selected_ids": [scan["largest_files"][0]["id"]]}
        protected.append(path)
        self.assertEqual(self.service.hash_files(payload)["failed"], 1)
        protected.clear()
        result = self.service.hash_files({**payload, "disabled_target_paths": [str(self.target)]})
        self.assertEqual(result["failed"], 1)

    def test_invalid_selection_expected_value_and_expired_snapshot(self):
        (self.target / "a").write_bytes(b"a")
        (self.target / "b").write_bytes(b"b")
        scan = self.scan()
        ids = [item["id"] for item in scan["largest_files"]]
        for changes in ({"selected_ids": [str(self.target / "a")]}, {"selected_ids": [[]]}, {"selected_ids": []},
                        {"selected_ids": ids, "expected_sha256": "0" * 64}, {"expected_sha256": "无效"},
                        {"selected_ids": [ids[0]] * 21}, {"expected_sha256": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.service.hash_files({"scan_id": scan["scan_id"], "selected_ids": [ids[0]], **changes})
        with patch("tool_unrar.file_analysis.time.monotonic", return_value=10**20), self.assertRaises(ValueError):
            self.service.hash_files({"scan_id": scan["scan_id"], "selected_ids": ids})
        self.scan()
        with self.assertRaises(ValueError):
            self.service.hash_files({"scan_id": scan["scan_id"], "selected_ids": ids})

    def test_limits_top_hundred_files_and_zero_total(self):
        for index in range(105):
            (self.target / str(index)).write_bytes(b"x" * index)
        scan = self.scan()
        self.assertEqual(len(scan["largest_files"]), 100)
        self.assertEqual(scan["largest_files"][-1]["size"], 5)
        self.assertEqual(scan["total_size"], sum(range(105)))
        self.service = FileAnalysisService(max_files=2)
        scan = self.scan()
        self.assertEqual(scan["file_count"], 2)
        self.assertTrue(scan["truncated"])
        self.service = FileAnalysisService(max_entries=2)
        self.assertTrue(self.scan()["truncated"])

    def test_invalid_roots_and_busy_operation(self):
        for value in ([], [None], [str(self.target)] * 51, [""], ["bad\npath"], [str(self.root / "不存在")], [str(Path(self.target.anchor))]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.service.scan({"target_paths": value})
        self.service._operation.acquire()
        try:
            with self.assertRaises(ValueError):
                self.scan()
            with self.assertRaises(ValueError):
                self.service.hash_files({})
        finally:
            self.service._operation.release()

    def test_links_are_skipped_and_link_targets_are_rejected(self):
        outside = self.root / "外部文件"
        outside.write_bytes(b"outside")
        link = self.target / "链接"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("当前环境不允许创建符号链接")
        scan = self.scan()
        self.assertEqual(scan["file_count"], 0)
        self.assertTrue(scan["warnings"])
        folder_link = self.root / "目录链接"
        folder_link.symlink_to(self.target, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.service.scan({"target_paths": [str(folder_link)]})

    def test_windows_junction_is_not_followed(self):
        if os.name != "nt":
            self.skipTest("仅 Windows 需要验证目录联接")
        import subprocess
        outside = self.root / "外部目录"
        outside.mkdir()
        (outside / "不读取.txt").write_bytes(b"external")
        junction = self.target / "联接"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True, creationflags=0x08000000)
        if result.returncode:
            self.skipTest("当前环境不允许创建目录联接")
        try:
            scan = self.scan()
            self.assertEqual(scan["file_count"], 0)
            self.assertTrue(scan["warnings"])
        finally:
            junction.rmdir()

    def test_disk_usage_failure_is_a_warning_not_fake_free_space(self):
        with patch("tool_unrar.file_analysis.shutil.disk_usage", side_effect=OSError("离线")):
            scan = self.scan()
        self.assertEqual(scan["volumes"], [])
        self.assertEqual(scan["file_count"], 0)
        self.assertTrue(scan["warnings"])

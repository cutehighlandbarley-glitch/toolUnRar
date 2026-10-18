"""验证扫描复用、同盘快速迁移和校验复用，不使用易波动的耗时阈值。"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import stat
import tempfile
import unittest
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tool_unrar.local_tools as local_tools
from tool_unrar.folder_tools import FolderToolService
from tool_unrar.local_tools import OperationJournal, file_snapshot, move_exclusive, plain_path
from tool_unrar.path_selection import PathExclusions


class PerformancePathTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.target = self.root / "待整理"
        self.target.mkdir()
        self.journal = OperationJournal(self.root / "整理记录.sqlite3")
        self.service = FolderToolService(self.journal)

    def tearDown(self):
        self.temporary.cleanup()

    def _source(self, directory=False):
        source = self.target / "外层" / "中层" / "内层" / ("内容" if directory else "内容.bin")
        source.parent.mkdir(parents=True)
        if directory:
            source.mkdir()
            (source / "一.bin").write_bytes(b"one")
            (source / "二.bin").write_bytes(b"two")
        else:
            source.write_bytes(b"original file content")
        return source

    def _scan(self):
        return self.service.scan({"target_paths": [str(self.target)]})

    def _apply(self, scan):
        return self.service.apply({"scan_id": scan["scan_id"],
                                   "selected_ids": [item["id"] for item in scan["candidates"]]})

    def test_same_volume_file_lifting_reads_content_once_and_does_not_copy(self):
        source = self._source()
        original_inode = source.stat().st_ino
        scan = self._scan()
        with patch.object(local_tools, "file_snapshot", wraps=file_snapshot) as hashes, \
                patch.object(local_tools.shutil, "copyfileobj", side_effect=AssertionError("同盘文件不应复制内容")):
            result = self._apply(scan)
        self.assertEqual((result["moved"], result["failed"]), (1, 0), result)
        self.assertEqual(hashes.call_count, 1)
        destination = self.target / source.name
        self.assertEqual(destination.stat().st_ino, original_inode)
        self.assertEqual(destination.read_bytes(), b"original file content")
        with closing(sqlite3.connect(self.journal.path)) as connection:
            snapshot = json.loads(connection.execute("SELECT snapshot FROM operations WHERE state='done'").fetchone()[0])
        self.assertEqual(snapshot["sha256"], hashlib.sha256(destination.read_bytes()).hexdigest())
        self.assertNotEqual(snapshot.get("type"), "file_identity", "历史必须保存完整内容摘要，而不是预览身份")

    def test_directory_lifting_hashes_each_file_once(self):
        source = self._source(directory=True)
        scan = self._scan()
        with patch.object(local_tools, "file_snapshot", wraps=file_snapshot) as hashes:
            result = self._apply(scan)
        self.assertEqual((result["moved"], result["failed"]), (1, 0), result)
        self.assertEqual(hashes.call_count, 2)
        operation = self.journal.recent()["operations"][0]
        with patch.object(local_tools, "file_snapshot", wraps=file_snapshot) as undo_hashes:
            undone = self.journal.undo([operation["id"]])
        self.assertEqual(undone["succeeded"], 1)
        self.assertEqual(undo_hashes.call_count, 2, "撤销仍须重新检查完整内容")
        self.assertEqual((source / "一.bin").read_bytes(), b"one")

    def test_cross_volume_move_falls_back_to_verified_copy_and_undo(self):
        source = self._source()
        scan = self._scan()
        with patch.object(local_tools, "rename_no_replace", side_effect=OSError(errno.EXDEV, "模拟跨盘")):
            result = self._apply(scan)
        self.assertEqual((result["moved"], result["failed"]), (1, 0), result)
        self.assertEqual((self.target / source.name).read_bytes(), b"original file content")
        operation = self.journal.recent()["operations"][0]
        self.assertEqual(self.journal.undo([operation["id"]])["succeeded"], 1)
        self.assertEqual(source.read_bytes(), b"original file content")

    def test_existing_destination_is_not_overwritten_by_fast_move(self):
        source = self._source()
        destination = self.target / "已有.bin"
        destination.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "同名"):
            move_exclusive(source, destination, file_snapshot(source))
        self.assertEqual(source.read_bytes(), b"original file content")
        self.assertEqual(destination.read_bytes(), b"keep")

    def test_bad_fallback_copy_keeps_source_and_removes_only_its_own_copy(self):
        source = self._source()
        destination = self.target / "目标.bin"
        expected = file_snapshot(source)
        def bad_copy(stream, output, *arguments):
            output.write(b"corrupted copy")
        with patch.object(local_tools, "rename_no_replace", side_effect=OSError(errno.EXDEV, "模拟跨盘")), \
                patch.object(local_tools.shutil, "copyfileobj", bad_copy), self.assertRaisesRegex(ValueError, "校验失败"):
            move_exclusive(source, destination, expected)
        self.assertEqual(source.read_bytes(), b"original file content")
        self.assertFalse(destination.exists())

    def test_fallback_source_open_failure_does_not_leave_an_empty_target(self):
        source = self._source()
        destination = self.target / "目标.bin"
        expected = file_snapshot(source)
        original = Path.open
        reads = 0
        def opened(path, *arguments, **options):
            nonlocal reads
            if path == source and arguments and arguments[0] == "rb":
                reads += 1
                if reads == 2:
                    raise PermissionError("模拟复制前源文件突然被占用")
            return original(path, *arguments, **options)
        with patch.object(local_tools, "rename_no_replace", side_effect=OSError(errno.EXDEV, "模拟跨盘")), \
                patch.object(Path, "open", opened), self.assertRaises(PermissionError):
            move_exclusive(source, destination, expected)
        self.assertTrue(source.exists())
        self.assertFalse(destination.exists())

    def test_fallback_rechecks_source_content_before_removing_it(self):
        source = self._source()
        destination = self.target / "目标.bin"
        expected = file_snapshot(source)
        metadata = source.stat()
        original = local_tools.shutil.copyfileobj
        def changed_copy(stream, output, *arguments):
            original(stream, output, *arguments)
            source.write_bytes(b"x" * metadata.st_size)
            os.utime(source, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
        with patch.object(local_tools, "rename_no_replace", side_effect=OSError(errno.EXDEV, "模拟跨盘")), \
                patch.object(local_tools.shutil, "copyfileobj", changed_copy), self.assertRaisesRegex(ValueError, "变化"):
            move_exclusive(source, destination, expected)
        self.assertEqual(source.read_bytes(), b"x" * metadata.st_size)
        self.assertFalse(destination.exists())

    def test_replaced_fallback_destination_is_preserved_on_validation_failure(self):
        source = self._source()
        destination = self.target / "目标.bin"
        foreign = self.target / "其他文件.bin"
        foreign.write_bytes(b"keep foreign file")
        expected = file_snapshot(source)
        original = local_tools.shutil.copystat
        def replace_copy(*arguments, **options):
            original(*arguments, **options)
            foreign.replace(destination)
        with patch.object(local_tools, "rename_no_replace", side_effect=OSError(errno.EXDEV, "模拟跨盘")), \
                patch.object(local_tools.shutil, "copystat", replace_copy), self.assertRaisesRegex(ValueError, "校验失败"):
            move_exclusive(source, destination, expected)
        self.assertTrue(source.exists())
        self.assertEqual(destination.read_bytes(), b"keep foreign file")

    def test_native_rename_race_does_not_overwrite_new_destination(self):
        source = self._source()
        destination = self.target / "目标.bin"
        expected = file_snapshot(source)
        def race(*arguments, **options):
            destination.write_bytes(b"new file")
            raise FileExistsError(errno.EEXIST, "模拟目标刚刚被创建")
        with patch.object(local_tools, "rename_no_replace", side_effect=race), self.assertRaises(OSError):
            move_exclusive(source, destination, expected)
        self.assertEqual(source.read_bytes(), b"original file content")
        self.assertEqual(destination.read_bytes(), b"new file")

    def test_changed_source_is_still_rejected_even_if_size_and_time_are_restored(self):
        source = self._source()
        expected = file_snapshot(source)
        metadata = source.stat()
        source.write_bytes(b"x" * metadata.st_size)
        os.utime(source, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "变化"):
            move_exclusive(source, self.target / "目标.bin", expected)
        self.assertTrue(source.exists())

    def test_failed_fallback_source_unlink_removes_only_its_own_copy(self):
        source = self._source()
        destination = self.target / "目标.bin"
        expected = file_snapshot(source)
        original = Path.unlink
        def unlink(path, *arguments, **options):
            if path == source:
                raise PermissionError("模拟源文件占用")
            return original(path, *arguments, **options)
        with patch.object(local_tools, "rename_no_replace", side_effect=OSError(errno.EXDEV, "模拟跨盘")), \
                patch.object(Path, "unlink", unlink), self.assertRaises(PermissionError):
            move_exclusive(source, destination, expected)
        self.assertTrue(source.exists())
        self.assertFalse(destination.exists())

    def test_native_move_does_not_unlink_source_as_a_separate_step(self):
        source = self._source()
        destination = self.target / "目标.bin"
        expected = file_snapshot(source)
        with patch.object(Path, "unlink", side_effect=AssertionError("同盘快速移动不应分步删除源名称")):
            move_exclusive(source, destination, expected)
        self.assertFalse(source.exists())
        self.assertEqual(destination.read_bytes(), b"original file content")

    def test_scan_indexes_each_directory_once_and_reuses_overlapping_roots(self):
        for number in range(8):
            file = self.target / str(number) / "中层" / "内层" / "文件.txt"
            file.parent.mkdir(parents=True)
            file.touch()
        entered = Counter()
        original = os.scandir
        def scandir(path):
            if not isinstance(path, int):
                entered[Path(path)] += 1
            return original(path)
        with patch.object(os, "scandir", side_effect=scandir):
            result = self.service.scan({"target_paths": [str(self.target), str(self.target / "0")]})
        self.assertEqual(result["total_count"], 8)
        self.assertTrue(all(count == 1 for count in entered.values()), entered)

    def test_exclusion_relationships_keep_component_boundaries(self):
        closed = self.target / "关闭"
        closed.mkdir()
        exclusions = PathExclusions((closed,))
        self.assertTrue(exclusions.contains(closed / "子目录" / "文件.txt"))
        self.assertTrue(exclusions.protects_descendant(self.target))
        self.assertFalse(exclusions.contains(self.target / "关闭-其他"))
        self.assertFalse(exclusions.protects_descendant(self.target / "关闭-其他"))

    def test_explicit_nested_root_with_multiple_files_is_not_moved_as_payload(self):
        nested = self.target / "外层" / "明确指定的根"
        nested.mkdir(parents=True)
        (nested / "一.txt").write_bytes(b"one")
        (nested / "二.txt").write_bytes(b"two")
        result = self.service.scan({"target_paths": [str(self.target), str(nested)]})
        self.assertEqual(result["candidates"], [])
        self.assertTrue(nested.exists())

    def test_exclusion_queries_do_not_cache_changed_link_resolution(self):
        closed = self.target / "关闭"
        opened = self.target / "开启"
        alias = self.target / "别名"
        closed.mkdir()
        opened.mkdir()
        exclusions = PathExclusions((closed,))
        original = Path.resolve
        resolved = closed
        def resolve(path, *arguments, **options):
            return resolved if path == alias else original(path, *arguments, **options)
        with patch.object(Path, "resolve", resolve):
            self.assertTrue(exclusions.contains(alias))
            resolved = opened
            self.assertFalse(exclusions.contains(alias))

    def test_single_metadata_lookup_still_rejects_windows_junctions(self):
        blocked = self.target / "模拟联接"
        original = Path.lstat
        def metadata(path, *arguments, **options):
            if path == blocked:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0xA0000003)
            return original(path, *arguments, **options)
        with patch.object(Path, "lstat", metadata), self.assertRaisesRegex(ValueError, "联接"):
            plain_path(blocked / "内容.txt")


if __name__ == "__main__":
    unittest.main()

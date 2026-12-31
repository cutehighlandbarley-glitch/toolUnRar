"""常用文件夹整理工具测试。"""

from __future__ import annotations

import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import patch

from tool_unrar.folder_tools import FolderToolError, FolderToolService
from tool_unrar.local_tools import OperationJournal


class FolderToolServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.service = FolderToolService()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _scan(self, naming: str = "file", conflict: str = "skip") -> dict:
        return self.service.scan(
            {
                "target_paths": [str(self.root)],
                "recursive": True,
                "naming_mode": naming,
                "conflict_mode": conflict,
            }
        )

    def test_moves_only_file_to_parent_and_removes_empty_folder(self) -> None:
        folder = self.root / "相册"
        folder.mkdir()
        source = folder / "照片.jpg"
        source.write_bytes(b"image")

        scan = self._scan()
        result = self.service.apply(
            {
                "scan_id": scan["scan_id"],
                "selected_ids": [scan["candidates"][0]["id"]],
            }
        )

        self.assertEqual(result["moved"], 1)
        self.assertEqual((self.root / "照片.jpg").read_bytes(), b"image")
        self.assertFalse(folder.exists())

    def test_uses_folder_name_and_preserves_full_suffix(self) -> None:
        folder = self.root / "备份"
        folder.mkdir()
        (folder / "archive.tar.gz").write_bytes(b"data")

        scan = self._scan(naming="folder")
        self.service.apply(
            {
                "scan_id": scan["scan_id"],
                "selected_ids": [scan["candidates"][0]["id"]],
            }
        )

        self.assertTrue((self.root / "备份.tar.gz").is_file())

    def test_rename_conflict_does_not_overwrite_existing_file(self) -> None:
        folder = self.root / "单文件"
        folder.mkdir()
        (folder / "demo.txt").write_text("new", encoding="utf-8")
        (self.root / "demo.txt").write_text("old", encoding="utf-8")

        scan = self._scan(conflict="rename")
        result = self.service.apply(
            {
                "scan_id": scan["scan_id"],
                "selected_ids": [scan["candidates"][0]["id"]],
            }
        )

        self.assertEqual(result["renamed"], 1)
        self.assertEqual((self.root / "demo.txt").read_text(encoding="utf-8"), "old")
        self.assertEqual((self.root / "demo (1).txt").read_text(encoding="utf-8"), "new")

    def test_rejects_item_when_folder_changed_after_scan(self) -> None:
        folder = self.root / "变化"
        folder.mkdir()
        (folder / "one.txt").write_text("one", encoding="utf-8")
        scan = self._scan()
        (folder / "two.txt").write_text("two", encoding="utf-8")

        result = self.service.apply(
            {
                "scan_id": scan["scan_id"],
                "selected_ids": [scan["candidates"][0]["id"]],
            }
        )

        self.assertEqual(result["failed"], 1)
        self.assertTrue(folder.exists())

    def test_rejects_unknown_snapshot_item(self) -> None:
        folder = self.root / "安全"
        folder.mkdir()
        (folder / "one.txt").write_text("one", encoding="utf-8")
        scan = self._scan()

        with self.assertRaisesRegex(FolderToolError, "不属于"):
            self.service.apply(
                {"scan_id": scan["scan_id"], "selected_ids": ["unknown"]}
            )

    def _nested_folder(self, outer="外层", inner="内容"):
        source = self.root / outer / inner
        source.mkdir(parents=True)
        (source / "一.txt").write_bytes(b"one")
        (source / "二.txt").write_bytes(b"two")
        return source

    def _apply_all(self, scan):
        return self.service.apply({"scan_id": scan["scan_id"],
                                   "selected_ids": [item["id"] for item in scan["candidates"]]})

    def test_moves_only_subfolder_as_a_whole(self):
        source = self._nested_folder()
        (source / "空目录").mkdir()
        scan = self._scan()
        self.assertEqual(scan["total_count"], 1)
        self.assertEqual(scan["candidates"][0]["type"], "directory")
        self.assertEqual(scan["total_size"], 6)
        self.assertTrue(source.is_dir(), "预览不能移动文件")
        result = self._apply_all(scan)
        self.assertEqual((result["moved"], result["failed"]), (1, 0))
        self.assertFalse(source.parent.exists())
        self.assertEqual((self.root / "内容" / "一.txt").read_bytes(), b"one")
        self.assertTrue((self.root / "内容" / "空目录").is_dir())

    def test_subfolder_naming_modes_preserve_dots_and_contents(self):
        for mode, expected in (("file", "内容.v1"), ("folder", "外层"), ("folder_file", "外层_内容.v1")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                self.root = Path(temporary)
                self._nested_folder(inner="内容.v1")
                result = self._apply_all(self._scan(naming=mode))
                self.assertEqual((result["moved"], result["failed"]), (1, 0))
                self.assertEqual((self.root / expected / "二.txt").read_bytes(), b"two")

    def test_same_named_wrapper_collapses_without_conflict(self):
        source = self._nested_folder(outer="相同名称", inner="相同名称")
        result = self._apply_all(self._scan())
        self.assertEqual((result["moved"], result["skipped"], result["failed"]), (1, 0, 0))
        self.assertEqual((source.parent / "一.txt").read_bytes(), b"one")
        self.assertFalse(source.exists())

    def test_directory_conflicts_never_merge_or_overwrite(self):
        for mode, moved, renamed in (("skip", 0, 0), ("rename", 1, 1), ("overwrite", 1, 1)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                self.root = Path(temporary)
                source = self._nested_folder(inner="内容.v1")
                existing = self.root / "内容.v1"
                existing.mkdir()
                (existing / "旧一.txt").write_bytes(b"keep-one")
                (existing / "旧二.txt").write_bytes(b"keep-two")
                result = self._apply_all(self._scan(conflict=mode))
                self.assertEqual((result["moved"], result["renamed"], result["overwritten"], result["failed"]),
                                 (moved, renamed, 0, 0))
                self.assertEqual((existing / "旧一.txt").read_bytes(), b"keep-one")
                self.assertFalse((existing / "一.txt").exists())
                if moved:
                    self.assertEqual((self.root / "内容.v1 (1)" / "一.txt").read_bytes(), b"one")
                else:
                    self.assertTrue(source.is_dir())

    def test_directory_does_not_overwrite_same_named_regular_file(self):
        self._nested_folder()
        existing = self.root / "内容"
        existing.write_bytes(b"keep")
        result = self._apply_all(self._scan(conflict="overwrite"))
        self.assertEqual((result["renamed"], result["failed"]), (1, 0))
        self.assertEqual(existing.read_bytes(), b"keep")

    def test_nested_candidates_do_not_overlap_and_targets_are_deduplicated(self):
        inner = self.root / "第一层" / "第二层"
        inner.mkdir(parents=True)
        (inner / "文件.txt").write_bytes(b"keep")
        scan = self.service.scan({"target_paths": [str(self.root), str(inner.parent)]})
        self.assertEqual([item["source"] for item in scan["candidates"]], [str(inner / "文件.txt")])
        result = self._apply_all(scan)
        self.assertEqual((result["moved"], result["failed"]), (1, 0))
        self.assertEqual((inner.parent / "文件.txt").read_bytes(), b"keep")

    def test_rejects_directory_with_changes_after_preview(self):
        for change in ("added", "removed", "modified"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                self.root = Path(temporary)
                source = self._nested_folder()
                scan = self._scan()
                if change == "added":
                    (source / "新文件.txt").touch()
                elif change == "removed":
                    (source / "一.txt").unlink()
                else:
                    (source / "一.txt").write_bytes(b"changed")
                result = self._apply_all(scan)
                self.assertEqual(result["failed"], 1)
                self.assertTrue(source.is_dir())
                self.assertFalse((self.root / "内容").exists())

    def test_wrapper_with_another_entry_is_not_flattened(self):
        source = self._nested_folder()
        (source.parent / "说明.txt").write_bytes(b"keep")
        self.assertEqual(self._scan()["candidates"], [])

    def test_disabled_and_managed_descendants_prevent_whole_directory_move(self):
        source = self._nested_folder()
        disabled = source / "一.txt"
        scan = self.service.scan({"target_paths": [str(self.root)], "disabled_target_paths": [str(disabled)]})
        self.assertEqual(scan["candidates"], [])
        self.service.excluded_paths = (disabled,)
        self.assertEqual(self._scan()["candidates"], [])
        self.assertTrue(disabled.is_file())

    def test_nonrecursive_scan_can_move_an_entire_child_directory(self):
        source = self._nested_folder()
        scan = self.service.scan({"target_paths": [str(self.root)], "recursive": False})
        self.assertEqual([item["source"] for item in scan["candidates"]], [str(source)])
        self.assertEqual(self._apply_all(scan)["moved"], 1)

    def test_empty_only_subfolder_can_be_moved(self):
        source = self.root / "外层" / "空子文件夹"
        source.mkdir(parents=True)
        scan = self._scan()
        self.assertEqual(scan["total_size"], 0)
        self.assertEqual(self._apply_all(scan)["moved"], 1)
        self.assertTrue((self.root / "空子文件夹").is_dir())
        self.assertFalse(source.parent.exists())

    def test_explicit_output_root_can_be_flattened(self):
        source = self._nested_folder()
        scan = self.service.scan({"target_paths": [str(source.parent)], "include_roots": True})
        self.assertEqual(scan["total_count"], 1)
        self.assertEqual(self._apply_all(scan)["moved"], 1)
        self.assertTrue((self.root / source.name / "一.txt").is_file())

    def test_new_wrapper_entry_prevents_directory_move(self):
        source = self._nested_folder()
        scan = self._scan()
        (source.parent / "新文件.txt").touch()
        self.assertEqual(self._apply_all(scan)["failed"], 1)
        self.assertTrue(source.is_dir())

    def test_directory_entry_limit_is_reported_without_partial_move(self):
        source = self._nested_folder()
        with patch("tool_unrar.local_tools.MAX_DIRECTORY_ENTRIES", 2):
            scan = self._scan()
        self.assertEqual(scan["candidates"], [])
        self.assertTrue(scan["warnings"])
        self.assertTrue(source.is_dir())

    def test_undo_never_overwrites_recreated_original_position(self):
        source = self._nested_folder()
        journal = OperationJournal(self.root / "整理记录.sqlite3")
        self.service.journal = journal
        self._apply_all(self._scan())
        source.mkdir(parents=True)
        (source / "新文件.txt").write_bytes(b"keep")
        result = journal.undo([journal.recent()["operations"][0]["id"]])
        self.assertEqual(result["failed"], 1)
        self.assertEqual((source / "新文件.txt").read_bytes(), b"keep")
        self.assertTrue((self.root / "内容" / "一.txt").is_file())

    def test_directory_move_and_undo_are_recorded(self):
        source = self._nested_folder()
        journal = OperationJournal(self.root / "整理记录.sqlite3")
        self.service.journal = journal
        self.assertEqual(self._apply_all(self._scan())["moved"], 1)
        operation = journal.recent()["operations"][0]
        self.assertEqual((operation["kind"], operation["state"]), ("flatten_directory", "done"))
        self.assertEqual(journal.undo([operation["id"]])["succeeded"], 1)
        self.assertEqual((source / "一.txt").read_bytes(), b"one")
        self.assertFalse((self.root / "内容").exists())

    def test_same_named_wrapper_move_can_be_undone(self):
        source = self._nested_folder(outer="相同", inner="相同")
        journal = OperationJournal(self.root / "整理记录.sqlite3")
        self.service.journal = journal
        self.assertEqual(self._apply_all(self._scan())["moved"], 1)
        result = journal.undo([journal.recent()["operations"][0]["id"]])
        self.assertEqual((result["succeeded"], result["failed"]), (1, 0))
        self.assertEqual((source / "二.txt").read_bytes(), b"two")

    def test_undo_checks_contents_even_if_file_metadata_is_restored(self):
        self._nested_folder()
        journal = OperationJournal(self.root / "整理记录.sqlite3")
        self.service.journal = journal
        self._apply_all(self._scan())
        file = self.root / "内容" / "一.txt"
        metadata = file.stat()
        file.write_bytes(b"new")
        os.utime(file, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
        result = journal.undo([journal.recent()["operations"][0]["id"]])
        self.assertEqual(result["failed"], 1)
        self.assertEqual(file.read_bytes(), b"new")

    def test_interrupted_same_name_collapse_restores_source(self):
        source = self._nested_folder(outer="相同", inner="相同")
        scan = self._scan()
        from tool_unrar.file_moves import rename_no_replace
        interrupted = False
        def rename(path, target):
            nonlocal interrupted
            if path.name.startswith(".toolUnRar-moving-") and not interrupted:
                interrupted = True
                raise OSError("模拟移动中断")
            return rename_no_replace(path, target)
        with patch("tool_unrar.local_tools.rename_no_replace", rename):
            result = self._apply_all(scan)
        self.assertEqual(result["failed"], 1)
        self.assertEqual((source / "一.txt").read_bytes(), b"one")
        self.assertEqual(list(self.root.glob(".toolUnRar-moving-*")), [])

    def test_nested_link_is_never_moved_with_its_parent(self):
        source = self._nested_folder()
        external = self.root / "保留.txt"
        external.write_bytes(b"keep")
        try:
            (source / "链接.txt").symlink_to(external)
        except OSError as error:
            self.skipTest("当前环境不允许创建符号链接：{0}".format(error))
        scan = self._scan()
        self.assertEqual(scan["candidates"], [])
        self.assertTrue(scan["warnings"])
        self.assertTrue(source.is_dir())


if __name__ == "__main__":
    unittest.main()

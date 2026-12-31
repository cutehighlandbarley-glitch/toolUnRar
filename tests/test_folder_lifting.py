"""在临时目录验证由深到浅的多层提取、边界保护与整条路径撤销。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tool_unrar.folder_tools import FolderToolService
from tool_unrar.local_tools import OperationJournal


class FolderLiftingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.target = self.root / "待整理"
        self.target.mkdir()
        self.journal = OperationJournal(self.root / "整理记录.sqlite3")
        self.service = FolderToolService(journal=self.journal)

    def tearDown(self):
        self.temporary.cleanup()

    def _payload(self, directory=True, name=None):
        path = self.target / "外层" / "中层.v1" / "内层" / (name or ("内容.v2" if directory else "文件.tar.gz"))
        if directory:
            path.mkdir(parents=True)
            (path / "一.txt").write_bytes(b"one")
            (path / "二.txt").write_bytes(b"two")
        else:
            path.parent.mkdir(parents=True)
            path.write_bytes(b"file")
        return path

    def _scan(self, **settings):
        return self.service.scan({"target_paths": [str(self.target)], **settings})

    def _apply(self, scan, ids=None):
        return self.service.apply({"scan_id": scan["scan_id"], "selected_ids":
                                   ids if ids is not None else [item["id"] for item in scan["candidates"]]})

    def _undo(self):
        operations = self.journal.recent()["operations"]
        self.assertEqual(len(operations), 1, "整条连续路径只生成一条可撤销记录")
        result = self.journal.undo([operations[0]["id"]])
        self.assertEqual((result["succeeded"], result["failed"]), (1, 0), result)

    def test_directory_chain_is_previewed_once_and_fully_lifted(self):
        source = self._payload()
        scan = self._scan()
        self.assertEqual(scan["total_count"], 1)
        item = scan["candidates"][0]
        self.assertEqual((item["source"], item["destination"], item["levels"]),
                         (str(source), str(self.target / source.name), 3))
        self.assertEqual(item["directories"], [str(source.parents[index]) for index in range(3)])
        self.assertTrue(source.is_dir(), "预览不能移动文件")
        result = self._apply(scan)
        self.assertEqual((result["moved"], result["failed"]), (1, 0))
        self.assertEqual(result["results"][0]["levels"], 3)
        self.assertEqual((self.target / source.name / "一.txt").read_bytes(), b"one")
        self.assertFalse((self.target / "外层").exists())
        self.assertTrue(self.target.is_dir(), "不能删除用户选定的扫描根目录")
        self.assertEqual(self._scan()["candidates"], [])

    def test_deepest_single_file_is_lifted_directly_not_its_outer_folder(self):
        source = self._payload(directory=False)
        scan = self._scan()
        self.assertEqual([(item["source"], item["type"], item["levels"]) for item in scan["candidates"]],
                         [(str(source), "file", 3)])
        self.assertEqual(self._apply(scan)["moved"], 1)
        self.assertEqual((self.target / source.name).read_bytes(), b"file")
        self.assertFalse((self.target / "外层").exists())

    def test_whole_chain_undo_restores_nested_directories_and_content(self):
        source = self._payload()
        self._apply(self._scan())
        self._undo()
        self.assertEqual((source / "一.txt").read_bytes(), b"one")
        self.assertFalse((self.target / source.name).exists())

    def test_whole_file_chain_undo_restores_all_parents(self):
        source = self._payload(directory=False)
        self._apply(self._scan())
        self._undo()
        self.assertEqual(source.read_bytes(), b"file")
        self.assertFalse((self.target / source.name).exists())

    def test_folder_name_uses_outermost_name_and_original_file_suffix(self):
        self._payload(directory=False)
        scan = self._scan(naming_mode="folder")
        self.assertEqual(scan["candidates"][0]["destination"], str(self.target / "外层.tar.gz"))
        self.assertEqual(self._apply(scan)["moved"], 1)
        self.assertEqual((self.target / "外层.tar.gz").read_bytes(), b"file")

    def test_combined_name_accumulates_from_deepest_to_outermost(self):
        self._payload()
        scan = self._scan(naming_mode="folder_file")
        final = self.target / "外层_中层.v1_内层_内容.v2"
        self.assertEqual(scan["candidates"][0]["destination"], str(final))
        self.assertEqual(self._apply(scan)["moved"], 1)
        self.assertEqual((final / "二.txt").read_bytes(), b"two")

    def test_directory_can_replace_its_own_multilevel_wrapper_and_undo(self):
        source = self._payload()
        self.assertEqual(self._apply(self._scan(naming_mode="folder"))["moved"], 1)
        self.assertEqual((self.target / "外层" / "一.txt").read_bytes(), b"one")
        self._undo()
        self.assertEqual((source / "二.txt").read_bytes(), b"two")

    def test_extensionless_file_can_replace_its_own_wrapper_and_undo(self):
        source = self._payload(directory=False, name="外层")
        self.assertEqual(self._apply(self._scan())["moved"], 1)
        self.assertEqual((self.target / "外层").read_bytes(), b"file")
        self._undo()
        self.assertEqual(source.read_bytes(), b"file")

    def test_undo_wrapper_collapse_when_payload_contains_the_original_relative_name(self):
        source = self.target / "外层" / "内容"
        nested = source / "内容"
        nested.mkdir(parents=True)
        (source / "保留.txt").write_bytes(b"keep")
        (nested / "内部.txt").write_bytes(b"inside")
        result = self._apply(self._scan(recursive=False, naming_mode="folder"))
        self.assertEqual(result["moved"], 1)
        self.assertTrue(source.exists(), "此时原路径属于已移动内容内部，不是外部冲突")
        self._undo()
        self.assertEqual((source / "保留.txt").read_bytes(), b"keep")
        self.assertEqual((nested / "内部.txt").read_bytes(), b"inside")

    def test_file_named_after_outer_wrapper_can_be_lifted_and_undone(self):
        source = self._payload(directory=False, name="没有后缀")
        self.assertEqual(self._apply(self._scan(naming_mode="folder"))["moved"], 1)
        self.assertEqual((self.target / "外层").read_bytes(), b"file")
        self._undo()
        self.assertEqual(source.read_bytes(), b"file")

    def test_multiple_children_stop_the_chain_at_that_directory(self):
        source = self._payload()
        sibling = self.target / "外层" / "保留.txt"
        sibling.write_bytes(b"keep")
        scan = self._scan()
        self.assertEqual(scan["candidates"][0]["levels"], 2)
        self.assertEqual(self._apply(scan)["moved"], 1)
        self.assertEqual((self.target / "外层" / source.name / "一.txt").read_bytes(), b"one")
        self.assertEqual(sibling.read_bytes(), b"keep")

    def test_nonrecursive_mode_remains_one_level(self):
        source = self._payload()
        scan = self._scan(recursive=False)
        item = scan["candidates"][0]
        self.assertEqual((item["levels"], item["source"]), (1, str(self.target / "外层" / "中层.v1")))
        self.assertEqual(self._apply(scan)["moved"], 1)
        self.assertTrue((self.target / "中层.v1" / "内层" / source.name / "一.txt").is_file())

    def test_closed_intermediate_directory_prevents_the_chain(self):
        source = self._payload()
        scan = self._scan(disabled_target_paths=[str(source.parents[1])])
        self.assertEqual(scan["candidates"], [])
        self.assertTrue((source / "一.txt").is_file())

    def test_outer_wrapper_changed_after_preview_prevents_any_move(self):
        source = self._payload()
        scan = self._scan()
        (self.target / "外层" / "新文件.txt").touch()
        result = self._apply(scan)
        self.assertEqual((result["moved"], result["failed"]), (0, 1))
        self.assertTrue((source / "一.txt").is_file())
        self.assertEqual(self.journal.recent()["operations"], [])

    def test_skip_conflict_preserves_all_wrappers(self):
        source = self._payload()
        existing = self.target / source.name
        existing.mkdir()
        (existing / "一.txt").write_bytes(b"old-one")
        (existing / "二.txt").write_bytes(b"old-two")
        result = self._apply(self._scan(conflict_mode="skip"))
        self.assertEqual((result["moved"], result["skipped"], result["failed"]), (0, 1, 0))
        self.assertTrue(source.is_dir())
        self.assertEqual((existing / "一.txt").read_bytes(), b"old-one")

    def test_directory_overwrite_policy_renames_final_conflict_without_merging(self):
        source = self._payload()
        existing = self.target / source.name
        existing.write_bytes(b"keep")
        result = self._apply(self._scan(conflict_mode="overwrite"))
        self.assertEqual((result["moved"], result["renamed"], result["overwritten"]), (1, 1, 0))
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertEqual((self.target / "内容.v2 (1)" / "一.txt").read_bytes(), b"one")

    def test_partial_selection_does_not_lift_an_unselected_chain(self):
        first = self._payload()
        second = self.target / "另一外层" / "内层" / "保留.txt"
        second.parent.mkdir(parents=True)
        second.write_bytes(b"keep")
        scan = self._scan()
        chosen = next(item["id"] for item in scan["candidates"] if item["source"] == str(first))
        result = self._apply(scan, [chosen])
        self.assertEqual((result["total"], result["moved"], result["failed"]), (1, 1, 0))
        self.assertEqual(second.read_bytes(), b"keep")

    def test_deepest_plan_is_applied_first_even_if_client_reverses_ids(self):
        source = self._payload()
        other = self.target / "单层" / "文件.txt"
        other.parent.mkdir()
        other.write_bytes(b"other")
        scan = self._scan()
        result = self._apply(scan, [item["id"] for item in reversed(scan["candidates"])])
        self.assertEqual(result["results"][0]["source"], str(source))
        self.assertEqual((result["moved"], result["failed"]), (2, 0))

    def test_interrupted_multilevel_collapse_restores_every_wrapper(self):
        source = self._payload()
        scan = self._scan(naming_mode="folder")
        from tool_unrar.file_moves import rename_no_replace
        interrupted = False
        def rename(path, target):
            nonlocal interrupted
            if path.name.startswith(".toolUnRar-moving-") and not interrupted:
                interrupted = True
                raise OSError("模拟中转后移动中断")
            return rename_no_replace(path, target)
        with patch("tool_unrar.local_tools.rename_no_replace", rename):
            result = self._apply(scan)
        self.assertEqual(result["failed"], 1)
        self.assertEqual((source / "一.txt").read_bytes(), b"one")
        self.assertEqual(list(self.target.glob(".toolUnRar-moving-*")), [])


if __name__ == "__main__":
    unittest.main()

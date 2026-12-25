"""整组归位只使用临时目录进行测试。"""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tool_unrar.cli import main
from tool_unrar.junk_library import JunkLibrary
from tool_unrar.local_tools import OperationJournal
from tool_unrar.organize import RESULT, ROUTES, organize
from tool_unrar.review_reports import read_rows, report_writer
from tool_unrar.settings_file import SettingsFile


class OrganizeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "资料"
        self.group = self.root / "待处理" / "一辑"
        self.target = self.root / "归档" / "系列" / "一辑"
        (self.group / "字幕").mkdir(parents=True)
        (self.group / "字幕" / "测试.srt").write_bytes(b"test")
        (self.group / "测试.mp4").write_bytes(b"sample")
        self.data = self.base / "数据"
        self.data.mkdir()
        self.library = JunkLibrary(self.data / "junk_library.sqlite3", self.data / "junk_files")
        self.config = SettingsFile(self.data / "config.json")
        self.request = self.base / "归类.csv"
        self.plan = self.base / "预览.csv"
        self.out = self.base / "结果.csv"
        self.journal = OperationJournal(self.data / "file_operations.sqlite3")

    def preview(self, *rows):
        with report_writer(self.request, ROUTES) as write:
            for row in rows or [("待处理/一辑", "归档/系列", "同系列")]:
                write(*row)
        return organize(self.library, self.config, self.root, self.request, self.plan, notify=lambda _: None)

    def execute(self):
        return organize(self.library, self.config, self.root, self.plan, self.out, True, lambda _: None)

    def test_cli_preserves_collection_and_undo(self):
        self.assertEqual(self.preview()["文件数"], 2)
        self.assertFalse(self.target.parent.exists())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--cleanup-review", "--data-dir", str(self.data), "organize",
                                   "--root", str(self.root), "--report", str(self.plan),
                                   "--execute", "--output", str(self.out)]), 0)
        self.assertFalse(self.group.exists())
        self.assertEqual((self.target / "字幕" / "测试.srt").read_bytes(), b"test")
        row = next(read_rows(self.out, RESULT))
        self.assertEqual(self.journal.undo([row["操作编号"]])["succeeded"], 1)
        self.assertEqual((self.group / "测试.mp4").read_bytes(), b"sample")

    def test_changed_tree_refused(self):
        self.preview()
        (self.group / "字幕" / "新内容").touch()
        with self.assertRaises(ValueError):
            self.execute()
        self.assertTrue(self.group.exists())

    def test_changed_target_refuses_undo(self):
        self.preview()
        self.execute()
        (self.target / "字幕" / "新内容").touch()
        row = next(read_rows(self.out, RESULT))
        self.assertEqual(self.journal.undo([row["操作编号"]])["failed"], 1)
        self.assertTrue(self.target.is_dir())

    def test_collision_after_preview(self):
        self.preview()
        self.target.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertTrue(self.group.exists())

    def test_partial_download(self):
        (self.group / "一集.XLTD").touch()
        with self.assertRaises(ValueError):
            self.preview()

    def test_disabled_child_after_preview(self):
        self.preview()
        with self.config.edit() as data:
            data["disabled_target_paths"] = [str(self.group / "字幕")]
        with self.assertRaises(ValueError):
            self.execute()

    def test_outside_and_overlap(self):
        for dest in ("../其他", "待处理/一辑/新目录", str(self.base), "."):
            with self.subTest(dest=dest), self.assertRaises(ValueError):
                self.preview(("待处理/一辑", dest, "测试"))
            self.request.unlink()
        with self.assertRaises(ValueError):
            self.preview(("待处理/一辑", "归档", "测试"), ("待处理/一辑/字幕", "其他", "测试"))

    def test_single_file_and_unsupported_rename(self):
        self.assertEqual(self.preview(("待处理/一辑/测试.mp4", "归档", "测试"))["文件数"], 1)
        with patch("tool_unrar.local_tools.rename_no_replace", side_effect=NotImplementedError):
            with self.assertRaises(ValueError):
                self.execute()
        self.assertTrue((self.group / "测试.mp4").is_file())

    def make_wrapper(self):
        outer = self.root / "归档" / "一辑"
        outer.mkdir(parents=True)
        self.group.rename(outer / "一辑")
        with report_writer(self.request, ROUTES) as write:
            write("归档/一辑/一辑", "归档", "同名套层")
        return outer

    def test_collapse_is_opt_in_and_reversible(self):
        outer = self.make_wrapper()
        args = self.library, self.config, self.root
        with self.assertRaises(ValueError):
            organize(*args, self.request, self.plan)
        organize(*args, self.request, self.plan, collapse_same=True, notify=lambda _: None)
        with self.assertRaises(ValueError):
            self.execute()
        organize(*args, self.plan, self.out, True, lambda _: None, collapse_same=True)
        self.assertTrue((outer / "字幕" / "测试.srt").is_file())
        row = next(read_rows(self.out, RESULT))
        self.assertEqual(self.journal.undo([row["操作编号"]])["succeeded"], 1)
        self.assertTrue((outer / "一辑" / "字幕" / "测试.srt").is_file())

    def test_collapse_new_sibling_protected(self):
        outer = self.make_wrapper()
        args = self.library, self.config, self.root
        organize(*args, self.request, self.plan, collapse_same=True, notify=lambda _: None)
        (outer / ".隐藏说明").touch()
        with self.assertRaises(ValueError):
            organize(*args, self.plan, self.out, True, lambda _: None, collapse_same=True)
        self.assertTrue((outer / "一辑" / "测试.mp4").is_file())

    @unittest.skipUnless(os.name == "posix", "仅在支持普通用户创建符号链接的系统验证")
    def test_symlink_child(self):
        (self.group / "链接").symlink_to(self.data)
        with self.assertRaises(ValueError):
            self.preview()

"""用临时目录验证跨批次清理及清单边界。"""

import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tool_unrar.cleanup_index import index_files
from tool_unrar.cleanup_review import parse_ids
from tool_unrar.cli import main
from tool_unrar.download_junk import DownloadFile, DownloadJunkOptions, identity
from tool_unrar.junk_library import JunkLibrary
from tool_unrar.review_analysis import analyze_index
from tool_unrar.review_groups import group_candidates
from tool_unrar.review_reports import (
    CANDIDATE, RECEIPT, candidate_row, isolate, purge, read_rows, report_writer, verify_receipts,
)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.source = self.base / "资料"
        self.source.mkdir()
        self.junk = self.base / "隔离"
        self.junk.mkdir()
        self.library = JunkLibrary(self.base / "junk_library.sqlite3", self.junk)
        self.candidates = self.base / "复核.csv"
        self.receipt = self.base / "回执.csv"
        self.log = self.base / "删除.csv"
        self.one = self.source / "一" / "样,本.jpg"
        self.two = self.source / "二" / self.one.name
        with report_writer(self.candidates, CANDIDATE) as write:
            for i, p in enumerate((self.one, self.two), 1):
                p.parent.mkdir()
                p.write_bytes(b"sample")
                write(*candidate_row(i, DownloadFile(self.source, p, identity(p)), "test", "测试"))

    def move(self):
        return isolate(self.library, [self.source], self.candidates, {1, 2}, self.receipt)

    def test_remove_only_reviewed_and_deduplicate(self):
        other = self.junk / "不涉及.jpg"
        other.write_bytes(b"sample")
        self.assertEqual(self.move()["已隔离"], 2)
        self.assertTrue(self.one.parent.is_dir())
        self.assertEqual(len(list(read_rows(self.receipt, RECEIPT))), 2)
        self.assertEqual(purge(self.library, [self.receipt])["待校验副本"], 1)
        self.assertTrue((self.junk / self.one.name).exists())
        result = purge(self.library, [self.receipt, self.receipt], self.log)
        self.assertEqual(result, {"已删除": 1, "失败": 0, "字节数": 6})
        self.assertEqual(list(self.junk.iterdir()), [other])
        self.assertFalse(self.library.active_quarantine_moves())

    def test_same_size_replaced(self):
        self.move()
        p = self.junk / self.one.name
        p.write_bytes(b"change")
        self.assertEqual(purge(self.library, [self.receipt], self.log)["失败"], 1)
        self.assertEqual(p.read_bytes(), b"change")

    def test_wrong_root_missing_id_and_changed_file(self):
        for roots, ids in (([self.junk], {1}), ([self.source], {1, 3})):
            with self.assertRaises(ValueError):
                isolate(self.library, roots, self.candidates, ids, self.receipt)
        self.two.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.move()
        self.assertTrue(self.one.exists())

    def test_reject_outside_and_conflict(self):
        self.move()
        row = next(read_rows(self.receipt, RECEIPT))
        for column, value in (("隔离位置", str(self.base / "target")), ("SHA-256", "f" * 64)):
            amended = self.base / f"{column}.csv"
            with report_writer(amended, RECEIPT) as write:
                write(*dict(row, **{column: value}).values())
            with self.assertRaises(ValueError):
                purge(self.library, [self.receipt, amended], self.log)
        self.assertTrue((self.junk / self.one.name).exists())

    def test_index_exclusions(self):
        (self.source / ".hidden").mkdir()
        (self.source / ".hidden" / "广告.url").touch()
        index = self.base / "index.db"
        result = index_files(self.source, index, [self.two.parent])
        self.assertEqual(result["总数"], 1)
        with self.assertRaises(FileExistsError):
            index_files(self.source, index)

    def test_resume_preserves_committed_rows_and_checks_scope(self):
        index = self.base / "中断.db"
        (self.source / "首项.url").touch()
        (self.one.parent / "后项.txt").touch()
        index_files(self.source, index)
        with sqlite3.connect(index) as db:
            original = db.execute("SELECT path FROM inventory ORDER BY rowid").fetchall()
            db.execute("DELETE FROM inventory WHERE rowid>2")
            db.execute("DELETE FROM metadata")
        db.close()
        with self.assertRaises(ValueError):
            index_files(self.source, index, [self.two.parent], resume=True)
        self.assertEqual(index_files(self.source, index, resume=True)["总数"], len(original))
        with sqlite3.connect(index) as db:
            self.assertEqual(db.execute("SELECT path FROM inventory ORDER BY rowid").fetchall(), original)
        db.close()
        with self.assertRaises(ValueError):
            index_files(self.source, index, resume=True)

    @unittest.skipUnless(os.name == "posix", "仅类 Unix 系统支持原始字节文件名")
    def test_invalid_filename_preserved(self):
        name = os.fsencode(self.source) + b"/\xff.jpg"
        with open(name, "xb") as stream:
            stream.write(b"sample")
        stats = index_files(self.source, self.base / "含异常.db")
        self.assertEqual((stats["总数"], stats["访问异常"]), (2, 1))
        self.assertTrue(os.path.isfile(name))

    def test_cli_and_cross_device_match(self):
        self.move()
        (self.source / "同内容不同名.mp4").write_bytes(b"sample")
        (self.source / "大小相同.mp4").write_bytes(b"normal")
        (self.source / "网址.url").write_bytes(b"[InternetShortcut]\nURL=https://example.org")
        db = self.base / "目录.db"
        dest = self.base / "复查.csv"
        table = self.base / "特征.csv"

        def invoke(*args):
            with redirect_stdout(io.StringIO()):
                code = main(["--cleanup-review", "--data-dir", str(self.base), *map(str, args)])
            self.assertEqual(code, 0)

        invoke("signatures", "--report", self.receipt, "--output", table)
        self.assertNotIn(str(self.source), table.read_text(encoding="utf-8-sig"))
        invoke("index", "--root", self.source, "--index", db)
        invoke("scan", "--root", self.source, "--index", db, "--signatures", table, "--output", dest)
        rows = list(read_rows(dest, CANDIDATE))
        self.assertCountEqual([r["规则"] for r in rows], ["known", "website_shortcut"])
        number = next(r["编号"] for r in rows if r["规则"] == "known")
        args = ("isolate", "--report", dest, "--root", self.source, "--ids", number)
        invoke(*args)
        self.assertTrue((self.source / "同内容不同名.mp4").exists())
        receipt = self.base / "第二批.csv"
        invoke(*args, "--execute", "--output", receipt)
        invoke("purge", "--report", receipt, "--execute", "--output", self.log)
        self.assertTrue((self.source / "大小相同.mp4").exists())
        self.assertFalse((self.source / "同内容不同名.mp4").exists())

    def test_number_validation(self):
        self.assertEqual(parse_ids("1,3-5，3"), {1, 3, 4, 5})
        for text in ("0", "5-3", "", "1-", "1-200000"):
            with self.assertRaises(ValueError):
                parse_ids(text)

    def test_media_pages_and_errors(self):
        db = self.base / "目录.db"
        index_files(self.source, db)
        with patch("tool_unrar.review_analysis.open_reader", return_value=object()), \
             patch("tool_unrar.review_analysis.inspect_poster", side_effect=ValueError):
            paths = []
            for offset in (0, 1):
                report = self.base / f"第{offset}轮.csv"
                stats = analyze_index(self.library, db, self.source, report, DownloadJunkOptions(),
                                      offset=offset, limit=1, media_only=True)
                self.assertEqual(stats["unreadable"], 1)
                paths.extend(Path(r["文件路径"]) for r in read_rows(report, CANDIDATE))
            self.assertCountEqual(paths, [self.one, self.two])

    def test_disabled_after_preview(self):
        self.library.set_cleanup_target_paths([self.source, self.two.parent], [self.two.parent])
        with self.assertRaises(ValueError):
            self.move()
        self.assertTrue(self.one.exists() and self.two.exists())

    def test_group_protects_useful_text_and_reindexes(self):
        source = self.base / "附带.csv"
        grouped = self.base / "分组.csv"
        with report_writer(source, CANDIDATE) as write:
            for number in range(1, 8):
                path = self.source / str(number) / "导航.txt"
                path.parent.mkdir()
                path.write_text("推广 https://example.org" + (" 提取码" if number <= 3 else ""), encoding="utf8")
                write(*candidate_row(number, DownloadFile(self.source, path, identity(path)), "promotional_link", "测试"))
        with redirect_stdout(io.StringIO()):
            code = main(["--cleanup-review", "--data-dir", str(self.base), "group", "--root", str(self.source),
                         "--report", str(source), "--output", str(grouped), "--offset", "1", "--limit", "5"])
        self.assertEqual(code, 0)
        rows = list(read_rows(grouped, CANDIDATE))
        self.assertEqual([r["编号"] for r in rows], ["1", "2", "3", "4", "5"])
        self.assertTrue(all("跨目录重复推广" in r["判定依据"] for r in rows[:3]))
        self.assertTrue(all("可能含有用信息" in r["判定依据"] for r in rows[3:]))
        self.assertEqual(isolate(self.library, [self.source], grouped, {1, 2, 3})["待隔离"], 3)
        self.assertTrue(all(Path(row["文件路径"]).exists() for row in rows))

    def test_group_exclusions_and_changes(self):
        self.library.set_cleanup_target_paths([self.source, self.two.parent], [self.two.parent])
        self.one.write_bytes(b"new")
        stats = group_candidates(self.library, self.source, self.candidates, self.log)
        self.assertEqual(stats["已跳过"], 1)
        self.assertIn("无法核实", stats)
        with self.assertRaises(ValueError):
            group_candidates(self.library, self.junk, self.candidates, self.receipt)

    def test_verify_merge_receipts_and_reject_restored_source(self):
        self.library.set_quarantine_directory(self.junk)
        self.move()
        stats = group_candidates(self.library, self.source, self.candidates, self.base / "剩余.csv", [self.receipt])
        self.assertEqual(stats["已跳过"], 2)
        with redirect_stdout(io.StringIO()):
            code = main(["--cleanup-review", "--data-dir", str(self.base), "verify", "--root", str(self.source),
                         "--report", str(self.receipt), "--report", str(self.receipt), "--output", str(self.log)])
        self.assertEqual(code, 0)
        self.assertEqual(list(read_rows(self.log, RECEIPT)), list(read_rows(self.receipt, RECEIPT)))
        self.one.write_bytes(b"again")
        with self.assertRaises(ValueError):
            verify_receipts(self.library, [self.source], [self.log])

    def test_verify_detects_changed_destination(self):
        self.move()
        (self.junk / self.one.name).write_bytes(b"change")
        with self.assertRaises(ValueError):
            verify_receipts(self.library, [self.source], [self.receipt], self.log)
        self.assertFalse(self.log.exists())

    def test_interrupted_review_keeps_result_and_marks_unstarted(self):
        with patch("tool_unrar.review_reports.stable_sha256", side_effect=ValueError("测试中断")):
            with self.assertRaises(ValueError):
                self.move()
        self.assertTrue(self.one.exists() and self.two.exists())
        self.assertEqual([item["status"] for item in self.library.recent_logs()], ["failed", "failed"])

    def test_bulk_receipt_and_pending_rows(self):
        report = self.base / "批量.csv"
        with report_writer(report, CANDIDATE) as write:
            for i in range(66):
                path = self.source / f"测试件{i}.url"
                path.write_text(str(i))
                write(*candidate_row(i + 1, DownloadFile(self.source, path, identity(path)), "known", "测试"))
        result = isolate(self.library, [self.source], report, set(range(1, 67)), self.receipt)
        self.assertEqual(result["已隔离"], 66)
        self.assertEqual(len(self.library.active_quarantine_moves()), 66)
        self.assertEqual(len(list(read_rows(self.receipt, RECEIPT))), 66)
        self.assertTrue(all(row["status"] == "success" for row in self.library.recent_logs(100)))

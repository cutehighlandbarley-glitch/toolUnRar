"""在临时目录验证冲突、磁盘不足、中断和分卷。所有压缩包均由测试生成。"""

import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tool_unrar.archive_checks import ArchiveTotals, seven_zip_totals, volumes_confirmed
from tool_unrar.backend import BackendNotFoundError, SevenZipBackend
from tool_unrar.extraction_output import STAGE_PREFIX
from tool_unrar.models import AppSettings, CancellationToken, CommandResult, OverwriteMode, PasswordCheckStatus
from tool_unrar.passwords import PasswordBook
from tool_unrar.process_utils import background_process_options
from tool_unrar.scanner import archive_base_name
from tool_unrar.service import BatchExtractionService
from tests.test_core import FakeBackend


class OutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.archive = self.root / "案例.zip"
        self.settings = AppSettings(self.archive, (".zip", ".7z", ".001"), self.root / "passwords.txt")
        self.out = self.root / "案例"
        self.book = PasswordBook.from_text("")
        with zipfile.ZipFile(self.archive, "w") as package:
            package.writestr("资料/原文.txt", b"new")
            package.writestr("其他.txt", b"new file")

    def extract(self, backend=None, **options):
        if backend is None:
            try:
                backend = SevenZipBackend.discover()
            except BackendNotFoundError as error:
                self.skipTest(str(error))
        result = BatchExtractionService(backend).run(replace(self.settings, **options), self.book)
        self.assertEqual(list(self.root.rglob(f"{STAGE_PREFIX}*")), [])
        return result

    def conflict(self):
        existing = self.out / "资料" / "原文.txt"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"old")
        return existing

    def test_skip_conflict_keeps_source_and_only_publishes_non_conflicting_files(self):
        existing = self.conflict()
        summary = self.extract()
        self.assertEqual(summary.failed, 1)
        self.assertIn("跳过", summary.results[0].message)
        self.assertEqual(existing.read_bytes(), b"old")
        self.assertEqual((self.out / "其他.txt").read_bytes(), b"new file")
        self.assertTrue(self.archive.exists())

    def test_rename_keeps_both_files_and_does_not_reuse_occupied_suffix(self):
        existing = self.conflict()
        existing.with_name("原文_1.txt").write_bytes(b"prior")
        summary = self.extract(overwrite_mode=OverwriteMode.RENAME, workflow_empty=True)
        self.assertEqual(summary.succeeded, 1, summary)
        self.assertFalse(summary.results[0].output_is_new)
        self.assertEqual(existing.read_bytes(), b"old")
        self.assertEqual(existing.with_name("原文_1.txt").read_bytes(), b"prior")
        self.assertEqual(existing.with_name("原文_2.txt").read_bytes(), b"new")
        self.assertFalse(self.archive.exists())

    def test_no_native_rename_still_owns_exclusively_created_directory(self):
        with patch("tool_unrar.extraction_output.rename_no_replace", side_effect=NotImplementedError):
            summary = self.extract(workflow_cleanup=True)
        self.assertEqual(summary.succeeded, 1, summary)
        self.assertTrue(summary.results[0].output_is_new)
        self.assertEqual((self.out / "其他.txt").read_bytes(), b"new file")
        self.assertEqual((self.out / "其他.txt").stat().st_nlink, 1)

    def test_racing_directory_is_not_auto_organized(self):
        def race(source, target):
            if target == self.out:
                self.out.mkdir()
                (self.out / "外部文件").write_bytes(b"external")
                raise FileExistsError()
            raise NotImplementedError()

        with patch("tool_unrar.extraction_output.rename_no_replace", side_effect=race):
            summary = self.extract(workflow_cleanup=True)
        self.assertEqual(summary.succeeded, 1, summary)
        self.assertFalse(summary.results[0].output_is_new)
        self.assertEqual((self.out / "外部文件").read_bytes(), b"external")

    def test_mounted_copy_failure_does_not_leave_a_partial_file(self):
        with patch("tool_unrar.extraction_output.rename_no_replace", side_effect=NotImplementedError), \
             patch("tool_unrar.extraction_output.os.link", side_effect=OSError("不支持硬链接")), \
             patch("tool_unrar.extraction_output.os.fsync", side_effect=OSError("空间不足")):
            summary = self.extract()
        self.assertEqual(summary.failed, 1, summary)
        self.assertTrue(self.archive.exists())
        self.assertFalse(any(path.is_file() for path in self.out.rglob("*")))

    def test_overwrite_is_explicit(self):
        existing = self.conflict()
        summary = self.extract(overwrite_mode=OverwriteMode.OVERWRITE)
        self.assertEqual(summary.succeeded, 1, summary)
        self.assertEqual(existing.read_bytes(), b"new")
        self.assertFalse(self.archive.exists())

    def test_overwrite_may_not_replace_its_own_archive(self):
        with zipfile.ZipFile(self.archive, "w") as package:
            package.writestr(self.archive.name, b"should not replace source")
        before = self.archive.read_bytes()
        summary = self.extract(extract_to_subdirectory=False, overwrite_mode=OverwriteMode.OVERWRITE)
        self.assertEqual(summary.failed, 1)
        self.assertEqual(self.archive.read_bytes(), before)

    def test_overwrite_protects_next_queued_archive(self):
        second = self.root / "next.zip"
        with zipfile.ZipFile(second, "w") as package:
            package.writestr("second.txt", b"valid")
        with zipfile.ZipFile(self.archive, "w") as package:
            package.writestr(second.name, b"should not replace")
        original = second.read_bytes()
        summary = self.extract(target_paths=(self.archive, second), delete_after_success=False,
                               extract_to_subdirectory=False, overwrite_mode=OverwriteMode.OVERWRITE)
        self.assertEqual((summary.failed, summary.succeeded), (1, 1), summary)
        self.assertEqual(second.read_bytes(), original)
        self.assertEqual((self.root / "second.txt").read_bytes(), b"valid")

    def test_managed_folder_must_not_be_created_from_an_archive(self):
        with zipfile.ZipFile(self.archive, "w") as package:
            package.writestr("backups/file.txt", b"unexpected")
        backend = SevenZipBackend.discover()
        summary = BatchExtractionService(backend, protected_output_paths=(self.out / "backups",)).run(
            self.settings, self.book,
        )
        self.assertEqual(summary.failed, 1)
        self.assertTrue(self.archive.exists())
        self.assertFalse((self.out / "backups").exists())

    def test_empty_volume_neighbour_is_not_deleted(self):
        other = self.archive.with_suffix(".z01")
        other.write_bytes(b"other")
        backend = FakeBackend({self.archive.name: ""})
        original = backend.test_password
        backend.test_password = lambda *args: replace(original(*args), totals=ArchiveTotals(0, 0))
        backend.extract = self._empty_output
        result = self.extract(backend)
        self.assertEqual(result.succeeded, 1, result)
        self.assertTrue(self.archive.exists())
        self.assertIn("保留", result.results[0].message)
        self.assertEqual(other.read_bytes(), b"other")

    @staticmethod
    def _empty_output(**kwargs):
        kwargs["destination"].mkdir()
        return CommandResult(0, totals=ArchiveTotals(0, 0))

    def test_changed_source_is_not_removed(self):
        backend = FakeBackend({self.archive.name: ""})

        def changed(**kwargs):
            kwargs["archive"].write_bytes(b"replacement")
            return self._empty_output(**kwargs)

        backend.extract = changed
        result = self.extract(backend)
        self.assertEqual(result.failed, 1)
        self.assertIn("变化", result.results[0].message)
        self.assertEqual(self.archive.read_bytes(), b"replacement")
        self.assertFalse(self.out.exists())

    def test_disk_full_before_publication_preserves_source(self):
        with patch("tool_unrar.extraction_output.shutil.disk_usage", return_value=shutil._ntuple_diskusage(8, 8, 0)):
            summary = self.extract()
        self.assertIn("空间不足", summary.results[0].message)
        self.assertTrue(self.archive.exists())
        self.assertFalse(self.out.exists())

    def test_cancel_does_not_publish_a_partial_output(self):
        backend = FakeBackend({self.archive.name: ""})

        def cancel(**kwargs):
            kwargs["destination"].mkdir()
            (kwargs["destination"] / "partial").write_bytes(b"incomplete")
            kwargs["cancellation"].cancel()
            return CommandResult(0)

        backend.extract = cancel
        summary = self.extract(backend)
        self.assertEqual(summary.cancelled, 1)
        self.assertTrue(self.archive.exists())
        self.assertFalse(self.out.exists())

    def test_real_split_archive(self):
        try:
            backend = SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))
        raw = self.root / "raw.bin"
        raw.write_bytes(os.urandom(15000))
        subprocess.run([str(backend.executable), "a", "-v4k", "multi.7z", raw.name], cwd=self.root,
                       check=True, stdout=subprocess.PIPE, **background_process_options())
        first = self.root / "multi.7z.001"
        result = self.extract(backend, target_path=first)
        self.assertEqual(result.succeeded, 1, result)
        self.assertGreater(len(result.results[0].deleted_sources), 1)
        self.assertFalse(list(self.root.glob("multi.7z.*")))
        self.assertEqual((self.root / "multi" / raw.name).read_bytes(), raw.read_bytes())

    def test_closed_subtree_is_protected_even_when_it_did_not_exist(self):
        summary = self.extract(disabled_target_paths=(self.out / "资料",))
        self.assertEqual(summary.failed, 1)
        self.assertFalse(self.out.exists())
        self.assertTrue(self.archive.exists())

    def test_duplicate_members_do_not_cause_lost_source(self):
        with self.assertWarns(UserWarning):
            with zipfile.ZipFile(self.archive, "w") as package:
                package.writestr("same.txt", b"first")
                package.writestr("same.txt", b"second")
        self.assertEqual(self.extract().failed, 1)
        self.assertTrue(self.archive.exists())
        self.assertFalse(self.out.exists())

    def test_directory_link_cannot_be_used_as_destination(self):
        external = self.root / "external"
        external.mkdir()
        try:
            self.out.symlink_to(external, target_is_directory=True)
        except OSError:
            self.skipTest("当前环境不允许建立链接")
        summary = self.extract()
        self.assertEqual(summary.failed, 1)
        self.assertEqual(list(external.iterdir()), [])
        self.assertTrue(self.archive.exists())

    def test_backend_warning_during_check_does_not_trigger_extraction(self):
        backend = SevenZipBackend(Path("unused"))
        with patch.object(backend, "_run", return_value=CommandResult(1, "WARNING")):
            check = backend.test_password(self.archive, next(iter(self.book)), CancellationToken())
        self.assertEqual(check.status, PasswordCheckStatus.FATAL)


class ArchiveCheckTests(unittest.TestCase):
    def test_footer_must_be_present_and_complete(self):
        self.assertIsNone(seven_zip_totals("Files: 3\nSize: 5\nCompressed: 6\n"))
        self.assertIsNone(seven_zip_totals("7-Zip\nEverything is Ok\nSize: 42"))
        footer = "7-Zip\nVolumes = 3\nEverything is Ok\n\nSize: 0\nCompressed: 18\n"
        self.assertEqual(seven_zip_totals(footer), ArchiveTotals(1, 0, 3))
        self.assertEqual(seven_zip_totals(footer.replace("Size:", "Files: 0\nSize:")), ArchiveTotals(0, 0, 3))

    def test_volume_count_and_continuity(self):
        self.assertFalse(volumes_confirmed(("a.zip", "a.z99"), ArchiveTotals(1, 1, 2)))
        self.assertFalse(volumes_confirmed(("a.zip", "a.z01"), ArchiveTotals(1, 1)))
        self.assertTrue(volumes_confirmed(("a.rar", "a.r00", "a.r01"), ArchiveTotals(1, 1, 3)))
        self.assertFalse(volumes_confirmed(("a.part01.rar", "a.part03.rar"), ArchiveTotals(1, 1, 2)))

    def test_archive_stem_cannot_move_output_to_parent(self):
        self.assertEqual(archive_base_name(Path("...zip"), (".zip",)), "extracted")

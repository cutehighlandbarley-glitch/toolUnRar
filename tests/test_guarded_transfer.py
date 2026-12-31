"""复现移动冲突、隔离去重和扫描后目录内容变化，所有操作均在临时目录内。"""

import errno
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tool_unrar import cleanup, guarded_transfer, local_tools
from tool_unrar.cleanup import CleanupRules, CleanupSafetyError, CleanupService, LocalQuarantineMover, QuarantineMoveError
from tool_unrar.folder_tools import FolderToolService
from tool_unrar.guarded_transfer import transfer_exclusive
from tool_unrar.junk_library import JunkLibrary, JunkLibraryError
from tool_unrar.local_tools import LocalFileTools, OperationJournal
from tool_unrar.quarantine import QuarantineManager


class GuardedTransferTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "来源"
        self.source.mkdir()
        self.quarantine = self.root / "隔离"
        self.quarantine.mkdir()
        self.file = self.source / "重复.tmp"
        self.target = self.quarantine / self.file.name
        self.service = CleanupService()
        self.rules = CleanupRules(("*.tmp",), ("缓存",), True)

    def _setup_directory(self, parent):
        folder = parent / "缓存"
        (folder / "内层").mkdir(parents=True)
        (folder / "内层" / "记录.txt").write_bytes(b"old")
        (folder / "空目录").mkdir()
        return folder

    def _library(self):
        return JunkLibrary(self.root / "样本库.sqlite3", self.quarantine)

    def test_duplicate_replaced_by_real_directory_is_never_removed(self):
        self.file.write_bytes(b"same")
        self.target.write_bytes(b"same")
        original = cleanup._regular_files_are_identical

        def replace_source(source, target):
            result = original(source, target)
            source.rename(self.root / "原文件")
            source.mkdir()
            (source / "重要文件").write_bytes(b"keep")
            return result

        with patch.object(cleanup, "_regular_files_are_identical", replace_source):
            with self.assertRaises(QuarantineMoveError):
                LocalQuarantineMover().move(self.file, self.quarantine)
        self.assertEqual((self.file / "重要文件").read_bytes(), b"keep")
        self.assertEqual(self.target.read_bytes(), b"same")

    def test_duplicate_copy_disappeared_after_comparison(self):
        self.file.write_bytes(b"same")
        self.target.write_bytes(b"same")

        def remove_target(source, target):
            target.unlink()
            return True

        with patch.object(cleanup, "_regular_files_are_identical", remove_target):
            with self.assertRaises(QuarantineMoveError):
                LocalQuarantineMover().move(self.file, self.quarantine)
        self.assertEqual(self.file.read_bytes(), b"same")

    @staticmethod
    def _occupy_target(source, destination):
        destination.write_bytes(b"foreign")
        local_tools.rename_no_replace(source, destination)

    def test_quarantine_rename_loses_race_but_preserves_both_files(self):
        self.file.write_bytes(b"source")
        with patch.object(guarded_transfer, "rename_no_replace", self._occupy_target):
            with self.assertRaises(QuarantineMoveError):
                LocalQuarantineMover().move(self.file, self.quarantine)
        self.assertEqual(self.file.read_bytes(), b"source")
        self.assertEqual(self.target.read_bytes(), b"foreign")

    def test_upload_and_restore_do_not_overwrite_a_racing_target(self):
        library = self._library()
        with patch.object(guarded_transfer, "rename_no_replace", self._occupy_target):
            with self.assertRaises(JunkLibraryError):
                library.store_uploaded_sample(self.file.name, "text/plain", io.BytesIO(b"new"), 3)
        self.assertEqual(list(self.quarantine.iterdir()), [self.target])
        self.assertEqual(self.target.read_bytes(), b"foreign")
        self.target.rename(self.root / "保留")
        self.file.write_bytes(b"source")
        scan = self.service.scan(self.source, self.rules)
        self.service.clean(scan, [scan.candidates[0].candidate_id], self.quarantine, library)
        manager = QuarantineManager(library)
        before = manager.scan()
        with patch.object(guarded_transfer, "rename_no_replace", self._occupy_target):
            result = manager.restore(before["snapshot_id"], [before["items"][0]["id"]])
        self.assertEqual(result["failed"], 1)
        self.assertEqual(self.file.read_bytes(), b"foreign")
        self.assertEqual(self.target.read_bytes(), b"source")

    def test_cross_volume_file_and_folder(self):
        self.file.write_bytes(b"copy")
        folder = self._setup_directory(self.source)
        # 两个模块均模拟源盘与目标盘无法直接改名。
        error = OSError(errno.EXDEV, "跨卷")
        with patch.object(guarded_transfer, "rename_no_replace", side_effect=error), \
             patch.object(local_tools, "rename_no_replace", side_effect=error):
            transfer_exclusive(self.file, self.target)
            transfer_exclusive(folder, self.quarantine / folder.name)
        self.assertFalse(self.file.exists())
        self.assertFalse(folder.exists())
        self.assertEqual(self.target.read_bytes(), b"copy")
        self.assertEqual((self.quarantine / "缓存/内层/记录.txt").read_bytes(), b"old")
        self.assertTrue((self.quarantine / "缓存/空目录").is_dir())

    def test_failed_cross_volume_directory_verification_preserves_source(self):
        folder = self._setup_directory(self.source)
        with patch.object(guarded_transfer, "rename_no_replace", side_effect=NotImplementedError), \
             patch.object(guarded_transfer.shutil, "copyfileobj", return_value=None):
            with self.assertRaisesRegex(ValueError, "校验失败"):
                transfer_exclusive(folder, self.quarantine / folder.name)
        self.assertEqual((folder / "内层/记录.txt").read_bytes(), b"old")
        self.assertTrue((folder / "空目录").is_dir())

    def test_changed_descendant_blocks_quarantine(self):
        folder = self._setup_directory(self.source)
        scan = self.service.scan(self.source, self.rules)
        child = folder / "内层/记录.txt"
        child.write_bytes(b"new content")
        result = self.service.clean(scan, [scan.candidates[0].candidate_id], self.quarantine)
        self.assertEqual(result.failed, 1)
        self.assertEqual(child.read_bytes(), b"new content")

    def test_replaced_child_with_identical_size_and_timestamp_blocks_deletion(self):
        folder = self._setup_directory(self.quarantine)
        manager = QuarantineManager(self._library())
        old = manager.scan()
        child = folder / "内层/记录.txt"
        st = child.stat()
        child.rename(self.root / "原文件")
        child.write_bytes(b"new")
        os.utime(child, ns=(st.st_atime_ns, st.st_mtime_ns))
        result = manager.delete(old["snapshot_id"], [old["items"][0]["id"]])
        self.assertEqual(result["failed"], 1)
        self.assertEqual(child.read_bytes(), b"new")

    def test_directory_clearing_never_deletes_unlisted_new_entries(self):
        folder = self._setup_directory(self.quarantine)
        manifest = local_tools.directory_snapshot(folder, with_content=False)
        new_file = folder / "新增"
        new_file.write_bytes(b"keep")
        with self.assertRaises(OSError):
            guarded_transfer.remove_manifest(folder, manifest)
        self.assertEqual(new_file.read_bytes(), b"keep")

    def test_preview_reuses_configuration_and_rechecks_before_apply(self):
        calls = []
        active = self.quarantine

        def current_directory():
            calls.append(active)
            return active

        for number in range(60):
            (self.source / f"副本{number}.bin").write_bytes(b"same")
        service = LocalFileTools(OperationJournal(self.root / "记录.db"), current_directory)
        scan = service.scan({"target_paths": [str(self.source)], "mode": "duplicates"})
        self.assertEqual(calls, [self.quarantine])
        self.assertEqual(len(scan["candidates"]), 60)
        active = self.root / "新隔离"
        selected = scan["groups"][0]["files"][1]
        result = service.apply({"scan_id": scan["scan_id"], "selected_ids": [selected["id"]]})
        self.assertEqual(calls, [self.quarantine, active])
        self.assertEqual(result["failed"], 1)
        self.assertIn("隔离目录已更改", result["results"][0]["message"])
        self.assertEqual(len(list(self.source.iterdir())), 60)
        self.assertFalse(active.exists())

    def test_move_directory_does_not_claim_a_new_empty_target(self):
        folder = self._setup_directory(self.source)
        target = self.quarantine / folder.name
        original = local_tools.rename_no_replace

        def compete(source, destination):
            destination.mkdir()
            original(source, destination)

        manifest = local_tools.directory_snapshot(folder, with_content=False)
        with patch.object(local_tools, "rename_no_replace", compete), self.assertRaises(OSError):
            local_tools.move_directory_exclusive(folder, target, manifest)
        self.assertTrue(folder.is_dir())
        self.assertEqual(list(target.iterdir()), [])

    def test_links_and_windows_junctions_are_not_traversed(self):
        other = self.root / "外部目录"
        folder = self._setup_directory(other)
        (folder / "副本.tmp").write_bytes(b"old")
        link = self.source / "联接"
        if os.name == "nt":
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(other)],
                                    capture_output=True, creationflags=0x08000000)
            if result.returncode:
                self.skipTest("当前卷不支持联接点")
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(other, target_is_directory=True)
        scan = self.service.scan(self.source, self.rules)
        self.assertEqual(scan.candidates, ())
        with self.assertRaises(CleanupSafetyError):
            self.service.scan(link, self.rules)
        with self.assertRaises(CleanupSafetyError):
            cleanup.validate_quarantine_directory(link / "隔离")
        data = {"target_paths": [str(self.source)]}
        self.assertFalse(FolderToolService().scan(data)["candidates"])
        service = LocalFileTools(OperationJournal(self.root / "记录.db"), lambda: self.quarantine)
        self.assertFalse(service.scan(data)["candidates"])
        self.assertTrue((folder / "副本.tmp").exists())


if __name__ == "__main__":
    unittest.main()

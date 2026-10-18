"""目录开关的配置兼容、递归排除和实际文件操作回归测试。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tool_unrar.cleanup import CleanupRules, CleanupScanner
from tool_unrar.config import ConfigError, load_settings, save_settings, settings_from_mapping, validate_for_run
from tool_unrar.folder_tools import FolderToolService
from tool_unrar.junk_library import JunkLibrary
from tool_unrar.local_tools import LocalFileTools, OperationJournal
from tool_unrar.models import AppSettings, BatchSummary, CancellationToken, ExtractionResult, ResultStatus
from tool_unrar.passwords import PasswordBook
from tool_unrar.path_selection import PathExclusions, disabled_paths_from_data
from tool_unrar.service import BatchExtractionService, scan_configured_targets
from tool_unrar.task_queue import TaskQueueRepository
from tool_unrar.web_app import CleanupWebController, settings_to_web_mapping
from tool_unrar.workflows import OutputWorkflow
from tests.test_core import FakeBackend, GeneratedArchiveBackend


class PathSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.target = self.root / "待处理"
        self.enabled = self.target / "启用"
        self.disabled = self.target / "关闭"
        self.enabled.mkdir(parents=True)
        self.disabled.mkdir()
        self.password_file = self.root / "passwords.txt"
        self.password_file.write_text("secret\n", encoding="utf-8")
        self.settings = AppSettings(target_path=self.target, target_paths=(self.target, self.disabled),
                                    disabled_target_paths=(self.disabled,), extensions=(".7z", ".zip", ".rar"),
                                    password_file=self.password_file, delete_after_success=False)
        self.journal = OperationJournal(self.root / "operations.sqlite3")
        self.library = JunkLibrary(self.root / "junk.sqlite3", self.root / "junk_files")
        self.cleanup = CleanupWebController(self.root / "cleanup.json", self.library)
        self.local = LocalFileTools(self.journal, lambda: self.root / "junk_files")
        self.folders = FolderToolService(self.journal)

    def tearDown(self):
        self.temporary.cleanup()

    def payload(self, **options):
        return {"target_paths": [str(self.target), str(self.disabled)], "disabled_target_paths": [str(self.disabled)], **options}

    def observe_walk(self, operation):
        """记录真正进入的目录，不能只在遍历结束后过滤输出。"""

        entered = []
        original = os.scandir
        def track(path):
            if not isinstance(path, int):
                entered.append(Path(path))
            return original(path)
        with patch("os.scandir", side_effect=track):
            result = operation()
        self.assertNotIn(self.disabled, entered)
        return result

    def test_configuration_round_trip_preserves_all_rows_and_switches(self):
        config = self.root / "config.json"
        save_settings(self.settings, config)
        restored = load_settings(config)
        self.assertEqual(restored.configured_targets, (self.target, self.disabled))
        self.assertEqual(restored.scan_targets, (self.target,))
        self.assertEqual(restored.disabled_target_paths, (self.disabled,))
        self.assertEqual(settings_to_web_mapping(restored)["target_paths"], [str(self.target), str(self.disabled)])
        updated = settings_from_mapping({"recursive": False}, self.root, restored)
        self.assertEqual(updated.configured_targets, restored.configured_targets)
        self.assertEqual(updated.disabled_target_paths, restored.disabled_target_paths)

    def test_old_configuration_is_enabled_and_all_off_never_falls_back(self):
        old = settings_from_mapping({"target_path": str(self.target)}, self.root)
        self.assertEqual(old.scan_targets, (self.target,))
        off = replace(self.settings, disabled_target_paths=(self.target,))
        self.assertEqual(off.scan_targets, ())
        with self.assertRaisesRegex(ConfigError, "启用"):
            validate_for_run(off)
        with self.assertRaisesRegex(ValueError, "启用"):
            scan_configured_targets(off)

    def test_closed_missing_directory_does_not_require_existence(self):
        missing = self.root / "未连接磁盘"
        settings = replace(self.settings, target_paths=(self.target, missing), disabled_target_paths=(missing,))
        validate_for_run(settings)
        self.folders.scan({"target_paths": [str(self.target), str(missing)], "disabled_target_paths": [str(missing)]})
        self.local.scan({"target_paths": [str(self.target), str(missing)], "disabled_target_paths": [str(missing)]})

    def test_disabled_parameters_are_strict_and_paths_have_boundaries(self):
        for value in (None, "folder", [False], ["bad\npath"], ["x"] * 51):
            with self.subTest(value=value), self.assertRaises(ValueError):
                disabled_paths_from_data(value)
        excluded = PathExclusions((self.disabled,))
        self.assertTrue(excluded.contains(self.disabled / "a"))
        self.assertTrue(excluded.protects_descendant(self.target))
        self.assertFalse(excluded.contains(self.target / "关闭-其他"))

    def test_archive_scan_prunes_disabled_descendant_and_restored_queue(self):
        good = self.enabled / "yes.7z"
        bad = self.disabled / "no.7z"
        good.touch()
        bad.touch()
        scan = self.observe_walk(lambda: scan_configured_targets(self.settings))
        self.assertEqual(scan.archives, (good,))
        backend = FakeBackend({"yes.7z": "secret"})
        summary = BatchExtractionService(backend).run(self.settings, PasswordBook.from_text("secret", False), initial_queue=((bad, 0), (good, 0)))
        self.assertEqual([item.archive for item in summary.results], [good])
        self.assertEqual(backend.test_calls, [("yes.7z", "secret")])

    def test_generated_archives_respect_disabled_paths(self):
        outer = self.enabled / "outer.rar"
        outer.touch()
        inner = self.enabled / "outer" / "inner.ZIP"
        settings = replace(self.settings, disabled_target_paths=(self.disabled, inner))
        backend = GeneratedArchiveBackend()
        BatchExtractionService(backend).run(settings, PasswordBook.from_text("secret", False))
        self.assertEqual(backend.extracted_names, ["outer.rar"])
        self.assertTrue(inner.is_file())

    def test_queue_snapshot_displays_switches_and_resume_does_not_hash_closed_files(self):
        archive = self.disabled / "no.7z"
        archive.touch()
        repository = TaskQueueRepository(self.root / "queue.sqlite3")
        repository.add("switch-test", settings_to_web_mapping(self.settings))
        repository.checkpoint("switch-test", ((archive, 0),), ExtractionResult(archive, ResultStatus.SUCCESS, 1), {}, 0)
        with patch("tool_unrar.task_queue.file_snapshot", side_effect=AssertionError("不能读取已关闭文件")):
            self.assertEqual(repository.resume_plan("switch-test"), ())
        task = repository.overview()["tasks"][0]
        self.assertEqual(task["active_target_paths"], [str(self.target)])
        self.assertEqual(task["disabled_target_paths"], [str(self.disabled)])

    def test_disabled_output_is_not_written(self):
        archive = self.enabled / "yes.7z"
        archive.touch()
        backend = FakeBackend({"yes.7z": "secret"})
        settings = replace(self.settings, output_directory=self.disabled)
        summary = BatchExtractionService(backend).run(settings, PasswordBook.from_text("secret", False))
        self.assertEqual(summary.failed, 1)
        self.assertEqual(backend.test_calls, [])
        self.assertEqual(list(self.disabled.iterdir()), [])

    def test_cleanup_rules_and_download_detection_skip_closed_subtree(self):
        good, bad = self.enabled / "yes.tmp", self.disabled / "no.tmp"
        good.write_bytes(b"junk")
        bad.write_bytes(b"junk")
        (self.disabled / "推广网站.url").write_text("[InternetShortcut]\nURL=https://example.invalid/", encoding="utf-8")
        scan = self.observe_walk(lambda: self.cleanup.scan(self.payload(file_patterns=["*.tmp"], directory_patterns=[], download={"enabled": True})))
        self.assertEqual([item["relative_path"] for item in scan["candidates"]], [str(good.relative_to(self.target))])
        persisted = self.cleanup.get_rules()
        self.assertEqual(persisted["target_paths"], [str(self.target), str(self.disabled)])
        self.assertEqual(persisted["disabled_target_paths"], [str(self.disabled)])
        result = self.cleanup.clean({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["moved"], 1)
        self.assertTrue(bad.is_file())

    def test_matching_parent_directory_cannot_move_closed_descendant(self):
        (self.disabled / "keep.txt").write_text("保留", encoding="utf-8")
        scan = CleanupScanner().scan(self.root, CleanupRules((), ("待处理",), True), excluded_paths=(self.disabled,))
        self.assertEqual(scan.candidates, ())
        self.assertTrue(scan.warnings)

    def test_cleanup_changes_invalidate_old_preview_and_persist_off(self):
        (self.enabled / "yes.tmp").touch()
        scan = self.cleanup.scan(self.payload(file_patterns=["*.tmp"], directory_patterns=[]))
        self.cleanup.save_rules(self.payload(disabled_target_paths=[str(self.target)]))
        with self.assertRaises(KeyError):
            self.cleanup.clean({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        reopened = JunkLibrary(self.library.database_path, self.root / "junk_files")
        self.assertEqual(reopened.get_cleanup_disabled_paths(), (self.target,))
        with self.assertRaisesRegex(ValueError, "启用"):
            self.cleanup.scan(self.payload(disabled_target_paths=[str(self.target)]))

    def test_folder_flatten_prunes_disabled_descendant_and_moves_only_enabled(self):
        (self.enabled / "yes.txt").touch()
        bad = self.disabled / "no.txt"
        bad.touch()
        scan = self.observe_walk(lambda: self.folders.scan(self.payload()))
        self.assertEqual([item["source"] for item in scan["candidates"]], [str(self.enabled / "yes.txt")])
        result = self.folders.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["moved"], 1)
        self.assertTrue(bad.is_file())

    def test_every_local_tool_prunes_disabled_subtree(self):
        for name in ("one.txt", "two.txt"):
            (self.enabled / name).write_bytes(b"same")
        (self.disabled / "hidden.txt").write_bytes(b"same")
        (self.disabled / "空目录").mkdir()
        for mode in ("duplicates", "rename", "classify", "empty"):
            with self.subTest(mode=mode):
                scan = self.observe_walk(lambda: self.local.scan(self.payload(mode=mode, prefix="前缀")))
                self.assertFalse(any(PathExclusions((self.disabled,)).contains(Path(item["source"])) for item in scan["candidates"]))
        with self.assertRaisesRegex(ValueError, "启用"):
            self.local.scan(self.payload(disabled_target_paths=[str(self.target)]))
        with self.assertRaisesRegex(ValueError, "启用"):
            self.folders.scan(self.payload(disabled_target_paths=[str(self.target)]))

    def test_classification_cannot_move_files_into_disabled_destination(self):
        destination = self.target / "txt"
        (self.target / "one.txt").touch()
        scan = self.local.scan(self.payload(mode="classify", disabled_target_paths=[str(destination), str(self.enabled), str(self.disabled)]))
        self.assertEqual(scan["candidates"], [])

    def test_automatic_workflow_keeps_closed_outputs_and_contents(self):
        bad = self.disabled / "垃圾.tmp"
        bad.write_bytes(b"junk")
        (self.disabled / "空目录").mkdir()
        (self.enabled / "yes.txt").write_bytes(b"keep")
        self.library.register_local_file(bad)
        task = SimpleNamespace(cancellation=CancellationToken(), append_event=lambda event: None)
        settings = replace(self.settings, workflow_cleanup=True, workflow_flatten=True, workflow_empty=True)
        summary = BatchSummary((ExtractionResult(self.target / "outer.7z", ResultStatus.SUCCESS, 1, self.target),))
        self.observe_walk(lambda: OutputWorkflow(self.cleanup, self.folders, self.local).run(task, settings, summary))
        self.assertTrue(bad.is_file())
        self.assertTrue((self.disabled / "空目录").is_dir())
        self.assertTrue((self.target / "yes.txt").is_file())


if __name__ == "__main__":
    unittest.main()

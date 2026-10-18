"""在临时目录验证新工作流、精确重试、队列、文件工具与备份。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
import os
import subprocess
import io
from contextlib import closing, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from tool_unrar.backups import LocalBackups
from tool_unrar.config import load_settings, save_settings, settings_from_mapping
from tool_unrar.local_tools import LocalFileTools, OperationJournal, file_snapshot
from tool_unrar.models import AppSettings, BatchSummary, CancellationToken, CommandResult, ExtractionResult, ResultStatus
from tool_unrar.folder_tools import FolderToolService
from tool_unrar.workflows import OutputWorkflow
from tool_unrar.cli import _run_cli, build_parser
from tool_unrar.backend import BackendNotFoundError, SevenZipBackend
from tool_unrar.password_stats import PasswordStatistics
from tool_unrar.passwords import PasswordBook
from tool_unrar.service import BatchExtractionService
from tool_unrar.task_queue import TaskQueueRepository
from tool_unrar.web_app import WebTaskController, create_web_server, settings_to_web_mapping
from tests.test_core import FakeBackend, GeneratedArchiveBackend


class LocalToolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.target = self.root / "待整理"
        self.target.mkdir()
        self.junk = self.root / "junk_files"
        self.journal = OperationJournal(self.root / "operations.sqlite3")
        self.tools = LocalFileTools(self.journal, lambda: self.junk, (self.journal.path,))

    def tearDown(self):
        self.temporary.cleanup()

    def scan(self, mode, **options):
        return self.tools.scan({"mode": mode, "target_paths": [str(self.target)], **options})

    def test_different_names_same_content_are_isolated_and_undoable(self):
        a, b = self.target / "原文件.txt", self.target / "不同名称.bin"
        a.write_bytes(b"same")
        b.write_bytes(b"same")
        scan = self.scan("duplicates")
        self.assertEqual(len(scan["groups"]), 1)
        group = scan["groups"][0]
        keeper = next(item for item in group["files"] if item["source"] == str(a))
        duplicate = next(item for item in group["files"] if item["source"] == str(b))
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [duplicate["id"]], "keepers": {group["id"]: keeper["id"]}})
        self.assertEqual(result["succeeded"], 1)
        self.assertTrue(a.is_file())
        self.assertFalse(b.exists())
        self.assertEqual((self.junk / b.name).read_bytes(), b"same")
        restored = self.journal.undo([result["results"][0]["operation_id"]])
        self.assertEqual(restored["succeeded"], 1)
        self.assertEqual(b.read_bytes(), b"same")
        reopened = OperationJournal(self.journal.path).recent()["operations"]
        self.assertEqual(reopened[0]["state"], "undone")

    def test_same_name_or_size_does_not_imply_duplicate(self):
        (self.target / "a.txt").write_bytes(b"one")
        (self.target / "b.txt").write_bytes(b"two")
        self.assertEqual(self.scan("duplicates")["groups"], [])

    def test_changed_keeper_prevents_isolation(self):
        for name in ("a", "b"):
            (self.target / name).write_bytes(b"same")
        scan = self.scan("duplicates")
        group = scan["groups"][0]
        Path(group["files"][0]["source"]).write_bytes(b"changed")
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [group["files"][1]["id"]]})
        self.assertEqual(result["failed"], 1)
        self.assertTrue((self.target / "b").exists())

    def test_rename_preview_and_undo_never_overwrite(self):
        source = self.target / "广告_内容.txt"
        source.write_text("内容", encoding="utf-8")
        existing = self.target / "内容.txt"
        existing.write_text("原有", encoding="utf-8")
        scan = self.scan("rename", find="广告_", replacement="")
        item = next(item for item in scan["candidates"] if item["source"] == str(source))
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [item["id"]]})
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual(existing.read_text(encoding="utf-8"), "原有")
        destination = Path(result["results"][0]["destination"])
        destination.write_text("已修改", encoding="utf-8")
        undo = self.journal.undo([result["results"][0]["operation_id"]])
        self.assertEqual(undo["failed"], 1)
        self.assertFalse(source.exists())

    def test_changed_source_is_rejected_and_preview_is_single_use(self):
        source = self.target / "a.txt"
        source.write_bytes(b"original")
        scan = self.scan("rename", prefix="new_")
        source.write_bytes(b"updated")
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["failed"], 1)
        with self.assertRaises(ValueError):
            self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})

    def test_classification_and_numbering(self):
        source = self.target / "photo.JPG"
        source.write_bytes(b"photo")
        scan = self.scan("rename", prefix="照片_", numbering=True)
        self.assertEqual(Path(scan["candidates"][0]["destination"]).name, "照片_0001_photo.JPG")
        scan = self.scan("classify")
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual((self.target / "jpg" / source.name).read_bytes(), b"photo")
        self.assertEqual(self.scan("classify")["candidates"], [])

    def test_empty_directory_root_is_preserved_and_recreated(self):
        child = self.target / "空目录"
        child.mkdir()
        scan = self.scan("empty")
        self.assertEqual(len(scan["candidates"]), 1)
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertTrue(self.target.is_dir())
        self.assertFalse(child.exists())
        self.assertEqual(self.journal.undo([result["results"][0]["operation_id"]])["succeeded"], 1)
        self.assertTrue(child.is_dir())

    def test_new_content_prevents_empty_directory_removal(self):
        child = self.target / "empty"
        child.mkdir()
        scan = self.scan("empty")
        (child / "new.txt").write_bytes(b"new")
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["failed"], 1)
        self.assertTrue(child.exists())

    def test_invalid_selection_or_name_cannot_escape_targets(self):
        (self.target / "a.txt").write_bytes(b"a")
        with self.assertRaises(ValueError):
            self.scan("rename", prefix="../")
        scan = self.scan("rename", prefix="new_")
        with self.assertRaises(ValueError):
            self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [str(self.root)]})
        with self.assertRaises(ValueError):
            self.tools.scan({"mode": "empty", "target_paths": [str(self.root.anchor)]})

    def test_managed_files_are_not_candidates(self):
        self.tools = LocalFileTools(self.journal, lambda: self.junk, (self.target / "managed.txt",))
        (self.target / "managed.txt").write_bytes(b"test")
        (self.target / "normal.txt").write_bytes(b"test")
        self.assertEqual(self.scan("duplicates")["groups"], [])
        scan = self.scan("rename", prefix="new_")
        self.assertEqual(len(scan["candidates"]), 1)

    def test_empty_directory_failure_is_recorded(self):
        child = self.target / "空目录"
        child.mkdir()
        scan = self.scan("empty")
        (child / "new.txt").write_bytes(b"new")
        result = self.tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["failed"], 1)
        self.assertEqual(self.journal.recent()["operations"][0]["state"], "failed")
        self.assertTrue((child / "new.txt").exists())

    def test_folder_tool_cannot_overwrite_managed_configuration(self):
        managed = self.target / "config.json"
        managed.write_text("配置", encoding="utf-8")
        child = self.target / "config"
        child.mkdir()
        (child / "file.json").write_bytes(b"new")
        tools = FolderToolService(journal=self.journal, excluded_paths=(managed,))
        scan = tools.scan({"target_paths": [str(self.target)], "naming_mode": "folder", "conflict_mode": "overwrite"})
        result = tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["failed"], 1)
        self.assertEqual(managed.read_text(encoding="utf-8"), "配置")
        self.assertTrue((child / "file.json").is_file())

    def test_folder_tool_rejects_files_changed_after_preview(self):
        child = self.target / "one"
        child.mkdir()
        source = child / "a.txt"
        source.write_bytes(b"first")
        tools = FolderToolService(journal=self.journal)
        scan = tools.scan({"target_paths": [str(self.target)]})
        source.write_bytes(b"new content")
        result = tools.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]})
        self.assertEqual(result["failed"], 1)
        self.assertTrue(source.exists())


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.password_file = self.root / "passwords.txt"
        self.password_file.write_text("密码一\n", encoding="utf-8")
        self.settings = AppSettings(None, (".7z",), self.password_file)
        save_settings(self.settings, self.root / "config.json")
        self.backups = LocalBackups(self.root, self.password_file)

    def tearDown(self):
        self.temporary.cleanup()

    def test_sqlite_snapshot_and_credentials_exclusion(self):
        statistics = PasswordStatistics.for_password_file(self.password_file)
        statistics.record_success("密码一")
        (self.root / "website_credentials.json").write_text("秘密", encoding="utf-8")
        backup = self.backups.create()
        with zipfile.ZipFile(backup["path"]) as archive:
            self.assertNotIn("website_credentials.json", archive.namelist())
            path = self.root / "check.sqlite3"
            path.write_bytes(archive.read("password_stats.sqlite3"))
        self.assertEqual(PasswordStatistics(path).snapshot().total_successes, 1)

    def test_restore_is_deferred_and_preserves_recovery_backup(self):
        backup = self.backups.create()
        self.password_file.write_text("修改后\n", encoding="utf-8")
        self.backups.schedule_restore(backup["id"])
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), "修改后\n")
        self.assertTrue(LocalBackups(self.root, self.password_file).apply_pending_restore())
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), "密码一\n")
        self.assertFalse(self.backups.pending_path.exists())
        self.assertTrue(any(item["reason"] == "before_restore" for item in self.backups.overview()["backups"]))
        self.assertEqual(load_settings(self.root / "config.json").password_file, self.password_file.resolve())

    def test_corrupt_backup_is_rejected_without_changing_files(self):
        backup = self.backups.create()
        with zipfile.ZipFile(backup["path"]) as archive:
            records = {name: archive.read(name) for name in archive.namelist()}
        records["passwords.txt"] = b"tampered"
        with zipfile.ZipFile(backup["path"], "w") as archive:
            for name, content in records.items():
                archive.writestr(name, content)
        with self.assertRaises(ValueError):
            self.backups.schedule_restore(backup["id"])
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), "密码一\n")

    def test_retention_only_prunes_owned_backups(self):
        self.backups.save_policy({"enabled": False, "keep": 2})
        self.backups.backup_directory.mkdir()
        unrelated = self.backups.backup_directory / "用户自己的.zip"
        unrelated.write_bytes(b"unrelated")
        for _ in range(4):
            self.backups.create()
        self.assertEqual(len(self.backups.overview()["backups"]), 2)
        self.assertTrue(unrelated.exists())
        with self.assertRaises(ValueError):
            self.backups.schedule_restore("../passwords.txt")

    def test_automatic_backup_is_daily_and_opt_in(self):
        self.backups.maybe_backup()
        self.assertEqual(self.backups.overview()["backups"], [])
        self.backups.save_policy({"enabled": True, "keep": 5})
        self.backups.maybe_backup()
        self.assertEqual(len(self.backups.overview()["backups"]), 1)

    def test_custom_password_location_statistics_are_backed_up(self):
        self.password_file = self.root / "custom" / "book.txt"
        self.password_file.parent.mkdir()
        self.password_file.write_text("密码二\n", encoding="utf-8")
        PasswordStatistics.for_password_file(self.password_file).record_success("密码二")
        self.backups = LocalBackups(self.root, self.password_file)
        backup = self.backups.create()
        with zipfile.ZipFile(backup["path"]) as archive:
            self.assertEqual(archive.read("passwords.txt").decode("utf-8").splitlines(), ["密码二"])
            self.assertIn("password_stats.sqlite3", archive.namelist())

    def test_pending_restore_can_be_cancelled_without_replacing_data(self):
        backup = self.backups.create()
        self.password_file.write_text("当前密码\n", encoding="utf-8")
        self.backups.schedule_restore(backup["id"])
        self.backups.cancel_restore()
        self.assertFalse(self.backups.apply_pending_restore())
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), "当前密码\n")


class QueueAndWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.target = self.root / "archives"
        self.target.mkdir()
        self.password_file = self.root / "passwords.txt"
        self.password_file.write_text("wrong\nright\n", encoding="utf-8")
        self.settings = AppSettings(self.target, (".7z", ".rar", ".zip"), self.password_file, delete_after_success=False)
        self.config = self.root / "config.json"
        save_settings(self.settings, self.config)
        self.controllers = []

    def tearDown(self):
        for controller in self.controllers:
            controller.cancel_current()
            # 完成状态可能先于后台日志收尾；删除临时数据库前等所有工作线程退出。
            for task in tuple(controller._tasks.values()):
                if task.thread is not None:
                    task.thread.join(timeout=3)
                    self.assertFalse(task.thread.is_alive(), "后台任务应在测试目录释放前退出")
        self.temporary.cleanup()

    def controller(self, backend):
        value = WebTaskController(self.settings, self.config, backend_factory=lambda _: backend)
        self.controllers.append(value)
        return value

    def wait(self, condition):
        deadline = time.monotonic() + 6
        while not condition():
            if time.monotonic() > deadline:
                self.fail("任务状态等待超时")
            time.sleep(0.02)

    def test_pause_at_boundary_then_continue_and_dispatch_queued_task(self):
        for name in ("a.7z", "b.7z"):
            (self.target / name).touch()
        other = self.root / "extra"
        other.mkdir()
        (other / "c.7z").touch()
        backend = FakeBackend({"a.7z": "right", "b.7z": "right", "c.7z": "right"})
        entered, release = threading.Event(), threading.Event()
        original = backend.extract
        def delayed(**kwargs):
            entered.set()
            release.wait(3)
            return original(**kwargs)
        with patch.object(backend, "extract", side_effect=delayed):
            controller = self.controller(backend)
            first = controller.start(settings_to_web_mapping(self.settings))
            self.assertTrue(entered.wait(3))
            second = controller.enqueue({"target_paths": [str(other)]})
            self.assertEqual(second.status, "queued")
            controller.pause(first.task_id)
            release.set()
            self.wait(lambda: first.status == "paused")
            self.assertFalse(any(name == "b.7z" for name, _ in backend.test_calls))
            self.assertEqual(second.status, "queued")
            controller.resume_queue(first.queue_id)
            self.wait(lambda: second.status == "completed")
        self.assertEqual(first.status, "completed")
        self.assertEqual(controller.get_task(first.task_id)["summary"]["succeeded"], 2)

    def test_restart_plan_skips_success_but_detects_changed_content(self):
        source = self.target / "a.7z"
        source.write_bytes(b"archive")
        repository = TaskQueueRepository(self.root / "queue.sqlite3")
        repository.add("task", settings_to_web_mapping(self.settings))
        repository.state("task", "running")
        repository.checkpoint("task", ((self.target / "b.7z", 2),), ExtractionResult(source, ResultStatus.SUCCESS, 1), file_snapshot(source), 1)
        reopened = TaskQueueRepository(repository.path)
        self.assertEqual(reopened.get("task")["state"], "interrupted")
        self.assertEqual(reopened.resume_plan("task"), ((self.target / "b.7z", 2),))
        source.write_bytes(b"changed")
        self.assertEqual(reopened.resume_plan("task")[-1], (source, 0))

    def test_cancelled_task_resumes_only_pending_archives(self):
        for name in ("a.7z", "b.7z"):
            (self.target / name).touch()
        backend = FakeBackend({"a.7z": "right", "b.7z": "right"})
        controller = self.controller(backend)
        original_record = controller._record_event
        def cancel_after_first(task, event):
            original_record(task, event)
            if event.kind.value == "archive_completed":
                task.cancellation.cancel()
        with patch.object(controller, "_record_event", side_effect=cancel_after_first):
            first = controller.start(settings_to_web_mapping(self.settings))
            self.wait(lambda: first.status == "cancelled")
        resumed = controller.resume_queue(first.queue_id)
        self.wait(lambda: controller.get_task(resumed["task_id"])["status"] == "completed")
        self.assertEqual(sum(name == "a.7z" and password == "right" for name, password in backend.test_calls), 1)
        self.assertEqual(controller.queue.get(first.queue_id)["state"], "completed")

    def test_precise_retry_does_not_rescan_successful_siblings(self):
        for name in ("a.7z", "b.7z"):
            (self.target / name).touch()
        backend = FakeBackend({"a.7z": "new", "b.7z": "right"})
        controller = self.controller(backend)
        task = controller.start(settings_to_web_mapping(self.settings))
        self.wait(lambda: task.status == "completed")
        controller.append_passwords(("new",))
        backend.test_calls.clear()
        result = controller.retry_failed(task.task_id)
        self.assertEqual(result["total"], 1)
        self.wait(lambda: controller.get_task(result["task_ids"][0])["status"] == "completed")
        self.assertTrue(backend.test_calls)
        self.assertTrue(all(name == "a.7z" for name, _ in backend.test_calls))

    def test_nested_generated_archive_checkpoints_keep_depth(self):
        (self.target / "outer.rar").touch()
        repository = TaskQueueRepository(self.root / "queue.sqlite3")
        repository.add("nested", {})
        result = BatchExtractionService(GeneratedArchiveBackend()).run(self.settings, PasswordBook.from_text("right"), checkpoint=lambda *args: repository.checkpoint("nested", *args))
        self.assertEqual(result.succeeded, 2)
        self.assertEqual(repository.get("nested")["checkpoint"]["pending"], [])
        self.assertEqual(repository.get("nested")["checkpoint"]["generated_count"], 1)

    def test_context_passwords_fall_back_to_all_candidates(self):
        statistics = PasswordStatistics.for_password_file(self.password_file)
        statistics.record_success("wrong", str(self.target))
        statistics.remember_website("https://example.com/page", ["right"])
        candidates = tuple(PasswordBook.from_text("unknown\nright\nwrong", include_no_password=False))
        ranked = statistics.context_order(self.target, "https://example.com/page#download", candidates)
        self.assertEqual([item.value for item in ranked], ["wrong", "right", "unknown"])
        (self.target / "a.7z").touch()
        summary = BatchExtractionService(FakeBackend({"a.7z": "unknown"})).run(replace(self.settings, password_origin_url="https://example.com/page"), PasswordBook.from_text("unknown\nright\nwrong", include_no_password=False))
        self.assertEqual(summary.succeeded, 1)
        self.assertEqual(summary.results[0].attempts, 3)

    def test_directory_recency_uses_sequence_not_timestamp(self):
        statistics = PasswordStatistics.for_password_file(self.password_file)
        statistics.record_success("wrong", str(self.target))
        statistics.record_success("right", str(self.target))
        with closing(sqlite3.connect(statistics.database_path)) as database, database:
            database.execute("UPDATE password_contexts SET updated_at='2026-01-01T00:00:00+00:00'")
        candidates = tuple(PasswordBook.from_text("wrong\nright", include_no_password=False))
        self.assertEqual(statistics.context_order(self.target, "", candidates)[0].value, "right")

    def test_removing_queued_task_does_not_touch_its_files(self):
        (self.target / "a.7z").touch()
        other = self.root / "extra"
        other.mkdir()
        source = other / "c.7z"
        source.touch()
        backend = FakeBackend({"a.7z": "right", "c.7z": "right"})
        entered, release = threading.Event(), threading.Event()
        original = backend.extract
        def delayed(**kwargs):
            entered.set()
            release.wait(3)
            return original(**kwargs)
        with patch.object(backend, "extract", side_effect=delayed):
            controller = self.controller(backend)
            first = controller.start(settings_to_web_mapping(self.settings))
            self.assertTrue(entered.wait(3))
            second = controller.enqueue({"target_paths": [str(other)]})
            controller.remove_queued(second.queue_id)
            release.set()
            self.wait(lambda: first.status == "completed")
        self.assertEqual(controller.queue.get(second.queue_id)["state"], "removed")
        self.assertTrue(source.exists())
        self.assertFalse(any(name == "c.7z" for name, _ in backend.test_calls))

    def test_automatic_flatten_preserves_failed_archive_path(self):
        output = self.target / "outer"
        child = output / "inner"
        child.mkdir(parents=True)
        failed = child / "failed.7z"
        failed.write_bytes(b"bad archive")
        journal = OperationJournal(self.root / "operations.sqlite3")
        tools = LocalFileTools(journal, lambda: self.root / "junk_files")
        workflow = OutputWorkflow(None, FolderToolService(journal=journal), tools)
        summary = BatchSummary((ExtractionResult(self.target / "outer.7z", ResultStatus.SUCCESS, 1, output),
                                ExtractionResult(failed, ResultStatus.FAILED, 2)))
        events = []
        task = SimpleNamespace(cancellation=CancellationToken(), append_event=events.append)
        workflow.run(task, replace(self.settings, workflow_flatten=True, workflow_empty=True), summary)
        self.assertTrue(failed.is_file())
        self.assertFalse((self.target / "failed.7z").exists())

    def test_automatic_directory_flatten_preserves_failed_archives_inside(self):
        output = self.target / "outer"
        child = output / "inner"
        child.mkdir(parents=True)
        failed = child / "failed.7z"
        failed.write_bytes(b"bad archive")
        (child / "保留说明.txt").write_bytes(b"keep")
        journal = OperationJournal(self.root / "operations.sqlite3")
        tools = LocalFileTools(journal, lambda: self.root / "junk_files")
        workflow = OutputWorkflow(None, FolderToolService(journal=journal), tools)
        summary = BatchSummary((ExtractionResult(self.target / "outer.7z", ResultStatus.SUCCESS, 1, output),
                                ExtractionResult(failed, ResultStatus.FAILED, 2)))
        task = SimpleNamespace(cancellation=CancellationToken(), append_event=lambda event: None)
        workflow.run(task, replace(self.settings, workflow_flatten=True), summary)
        self.assertTrue(failed.is_file())
        self.assertFalse((self.target / "inner").exists())
        self.assertEqual(journal.recent()["operations"], [])

    def test_cli_real_encrypted_archive_can_run_output_workflow(self):
        try:
            backend = SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))
        source = self.root / "payload.txt"
        source.write_text("命令行自动整理测试", encoding="utf-8")
        archive = self.target / "protected.7z"
        result = subprocess.run([str(backend.executable), "a", "-t7z", "-pright", "-mhe=on", str(archive), str(source)],
                                capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.assertEqual(result.returncode, 0)
        with redirect_stdout(io.StringIO()):
            code = _run_cli(replace(self.settings, workflow_flatten=True, workflow_empty=True), False, False, self.config)
        self.assertEqual(code, 0)
        self.assertEqual((self.target / "payload.txt").read_text(encoding="utf-8"), "命令行自动整理测试")
        self.assertTrue(archive.exists())
        self.assertEqual(build_parser().parse_args(["--workflow-flatten"]).workflow_flatten, True)

    def test_workflow_only_processes_successful_outputs_and_exact_samples(self):
        from tests.test_web import WebFakeBackend
        backend = WebFakeBackend("right")
        original = backend.extract
        def with_sample(**kwargs):
            result = original(**kwargs)
            destination = kwargs["destination"]
            (destination / "广告.txt").write_bytes(b"junk")
            (destination / "empty").mkdir()
            return result
        settings = replace(self.settings, workflow_cleanup=True, workflow_flatten=True, workflow_empty=True)
        (self.target / "a.7z").touch()
        server = create_web_server(settings, self.config, backend_factory=lambda _: backend, folder_monitor_start_worker=False)
        try:
            sample = self.root / "sample"
            sample.write_bytes(b"junk")
            server.cleanup_controller._junk_library.register_local_file(sample)
            with patch.object(backend, "extract", side_effect=with_sample):
                task = server.controller.start(settings_to_web_mapping(settings))
                self.wait(lambda: task.status == "completed")
            self.assertEqual(task.snapshot()["summary"]["succeeded"], 1)
            self.assertFalse((self.target / "a" / "广告.txt").exists())
            self.assertFalse((self.target / "a" / "empty").exists())
            self.assertTrue((self.target / "extracted.txt").is_file())
            self.assertFalse((self.target / "a").exists())
            self.assertTrue(any(event["kind"] == "workflow_step" for event in task.snapshot()["events"]))
            recorded = server.controller.queue.overview()["tasks"][0]["workflow_events"]
            self.assertTrue(recorded)
            self.assertTrue(all(item["kind"] == "workflow_step" for item in recorded))
        finally:
            server.server_close()


if __name__ == "__main__":
    unittest.main()

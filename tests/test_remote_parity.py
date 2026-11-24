"""本地与远端解压的能力及边界一致性回归。"""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.test_remote import FakeConnection, make_host
from tests.test_core import FakeBackend
from tool_unrar.models import AppSettings, CommandResult as LocalCommandResult, ResultStatus
from tool_unrar.remote import CommandResult, RemoteCancelled, RemoteError, RemoteExtractOptions, RemoteExtractionService, RemoteHostStore
from tool_unrar.extraction_history import ExtractionHistory, ExtractionHistoryError
from tool_unrar.passwords import PasswordBook
from tool_unrar.password_stats import PasswordStatistics
from tool_unrar.service import BatchExtractionService
from tool_unrar.web_app import RemoteWebController, RemoteTask


class RemoteParityTests(unittest.TestCase):
    def test_explicitly_empty_password_book_does_not_try_empty_password(self):
        connection = FakeConnection()
        result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/a.7z"],
            RemoteExtractOptions(passwords=(), try_empty_password=False))
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["results"][0]["attempts"], 0)
        self.assertFalse(any(command.startswith("/usr/bin/7z ") for command in connection.commands))

    def test_password_checks_do_not_write_incorrect_password_outputs(self):
        connection = FakeConnection(password_results={"wrong": (2, "Data Error"), "correct": (0, "")})
        result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/a.7z"],
            RemoteExtractOptions(passwords=("wrong", "correct")))
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual(result["results"][0]["attempts"], 2)
        writes = [command for command in connection.commands if " x " in command]
        self.assertEqual(len(writes), 1)
        self.assertIn("-pcorrect", writes[0])

    def test_explicit_selection_cannot_override_excluded_suffix_or_output(self):
        for options in (RemoteExtractOptions(excluded_extensions=(".7z",)),
                        RemoteExtractOptions(disabled_folders=("/data/a",))):
            connection = FakeConnection()
            result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/a.7z"], options)
            self.assertEqual(result["failed"], 1)
            self.assertFalse(any(command.startswith("/usr/bin/7z ") for command in connection.commands))

    def test_truncated_scanning_is_not_silently_accepted(self):
        class Truncated(FakeConnection):
            def run(self, command, timeout=60, cancel=None):
                if command.startswith("find "):
                    return CommandResult(0, "/data/a.7z", "", truncated=True)
                return super().run(command, timeout, cancel)
        with self.assertRaisesRegex(RemoteError, "不完整"):
            RemoteExtractionService(lambda host: Truncated(folders={"/data"})).scan_folders(make_host(), ["/data"])

    def test_symbolic_link_alias_cannot_bypass_closed_directory(self):
        class Alias(FakeConnection):
            def realpath(self, path):
                return path.replace("/data/alias", "/protected", 1) if path.startswith("/data/alias/") else path
        connection = Alias()
        result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/alias/a.7z"],
            RemoteExtractOptions(disabled_folders=("/protected",)))
        self.assertEqual(result["failed"], 1)
        self.assertFalse(any(command.startswith("/usr/bin/7z ") for command in connection.commands))

    def test_scan_cancel_is_observed_before_listing(self):
        cancel = threading.Event()
        connection = FakeConnection()
        def emit(event):
            cancel.set()
        class Cancellable(FakeConnection):
            def run(self, command, timeout=60, cancel=None):
                if cancel is not None and cancel.is_set():
                    raise RemoteCancelled("已取消远端扫描")
                return super().run(command, timeout, cancel)
        with self.assertRaises(RemoteCancelled):
            RemoteExtractionService(lambda host: Cancellable()).scan_folders(make_host(), ["~"], cancel=cancel, emit=emit)

    def test_source_replaced_during_extraction_is_preserved(self):
        class Replaced(FakeConnection):
            def __init__(self):
                super().__init__()
                self.version = (1, 1.0)
            def file_version(self, path):
                return self.version
            def run(self, command, timeout=60, cancel=None):
                if " x " in command:
                    self.version = (2, 2.0)
                return super().run(command, timeout, cancel)
        connection = Replaced()
        result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/a.7z"], RemoteExtractOptions(delete_after_success=True))
        self.assertFalse(result["results"][0]["source_deleted"])
        self.assertIn("发生变化", result["results"][0]["message"])
        self.assertFalse(any(command.startswith("rm -f") for command in connection.commands))

    def test_local_warning_keeps_archive_and_does_not_learn_password(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "a.7z"
            archive.write_bytes(b"fixture")
            password_file = root / "passwords.txt"
            password_file.write_text("correct", encoding="utf-8")
            class WarningBackend(FakeBackend):
                def extract(self, *args, **kwargs):
                    return LocalCommandResult(1, "WARNING: Cannot open one file")
            settings = AppSettings(archive, (".7z",), password_file, extract_generated_archives=False, delete_after_success=True)
            result = BatchExtractionService(WarningBackend({"a.7z": "correct"})).run(settings, PasswordBook.from_file(password_file, False))
            self.assertEqual(result.failed, 1)
            self.assertTrue(archive.exists())
            self.assertEqual(PasswordStatistics.for_password_file(password_file).snapshot().total_successes, 0)

    def test_remote_history_retry_and_password_learning_remain_isolated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            password_file = root / "passwords.txt"
            password_file.write_text("correct", encoding="utf-8")
            settings = AppSettings(None, (".7z",), password_file, try_empty_password=False,
                                   extract_generated_archives=False, delete_after_success=False)
            store = RemoteHostStore(root / "hosts.json")
            host = store.upsert({"address": "192.0.2.10", "username": "tester", "password": "test"})
            history = ExtractionHistory(root / "history.sqlite3")
            connection = FakeConnection(extract_exit=2, extract_stderr="Wrong password")
            controller = RemoteWebController(store, RemoteExtractionService(lambda host: connection), settings_provider=lambda: settings, history=history)
            started = controller.start_extract({"host_id": host.host_id, "paths": ["/data/a.7z"]})
            controller._task(started["task_id"]).thread.join(5)
            first = history.recent_runs()[0].to_mapping()
            self.assertEqual(first["failed"], 1)
            self.assertEqual(first["results"][0]["archive_path"], "/data/a.7z")
            self.assertTrue(first["results"][0]["execution_host"])
            self.assertEqual(PasswordStatistics.for_password_file(password_file).snapshot().total_successes, 0)
            with self.assertRaises(ExtractionHistoryError):
                history.failed_archives(started["task_id"])
            connection.extract_exit = 0
            connection.extract_stderr = ""
            retry = controller.retry_failed({"host_id": host.host_id, "run_id": started["task_id"]})
            controller._task(retry["task_id"]).thread.join(5)
            self.assertEqual(history.recent_runs()[0].succeeded, 1)
            self.assertEqual(PasswordStatistics.for_password_file(password_file).snapshot().total_successes, 1)
            other = store.upsert({"address": "192.0.2.11", "username": "tester", "password": "test"})
            with self.assertRaisesRegex(RemoteError, "不一致"):
                controller.retry_failed({"host_id": other.host_id, "run_id": started["task_id"]})

    def test_snapshot_totals_survive_event_buffer_trimming(self):
        task = RemoteTask()
        for _ in range(4100):
            task.emit({"type": "remote_result", "status": "success"})
        self.assertEqual(task.snapshot()["summary"]["succeeded"], 4100)
        self.assertLess(len(task.snapshot()["events"]), 4100)

    def test_remote_pause_keeps_the_same_task_and_waits_at_archive_boundary(self):
        first_started = threading.Event()
        release_first = threading.Event()

        class PausableConnection(FakeConnection):
            def run(self, command, timeout=60, cancel=None):
                if " x " in command and "/data/a.7z" in command:
                    first_started.set()
                    if not release_first.wait(5):
                        raise RemoteError("测试未释放第一个压缩包")
                return super().run(command, timeout, cancel)

        with tempfile.TemporaryDirectory() as directory:
            connection = PausableConnection()
            store = RemoteHostStore(Path(directory) / "hosts.json")
            host = make_host()
            store.save([host])
            controller = RemoteWebController(store, RemoteExtractionService(lambda _: connection))
            self.addCleanup(controller.close)
            payload = {"host_id": host.host_id, "paths": ["/data/a.7z", "/data/b.7z"]}
            task_id = controller.start_extract(payload)["task_id"]
            try:
                self.assertTrue(first_started.wait(3))
                self.assertEqual(controller.set_task_paused(task_id, True)["status"], "pausing")
            finally:
                release_first.set()
            deadline = time.monotonic() + 3
            while controller.task_snapshot(task_id)["status"] == "pausing" and time.monotonic() < deadline:
                time.sleep(0.02)
            active, = controller.active_tasks()["tasks"]
            self.assertEqual((active["task_id"], active["host_id"], active["status"]), (task_id, host.host_id, "paused"))
            self.assertEqual(active["summary"]["succeeded"], 1)
            self.assertFalse(any(" x " in command and "/data/b.7z" in command for command in connection.commands))
            with self.assertRaisesRegex(RemoteError, "已有远端解压任务"):
                controller.start_extract(payload)
            self.assertEqual(controller.set_task_paused(task_id, False)["status"], "running")
            controller._task(task_id).thread.join(3)
            self.assertEqual(controller.task_snapshot(task_id)["summary"]["succeeded"], 2)
            self.assertEqual(controller.active_tasks(), {"tasks": []})


if __name__ == "__main__":
    unittest.main()

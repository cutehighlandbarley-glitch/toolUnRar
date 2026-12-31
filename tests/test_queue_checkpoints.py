"""覆盖旧版检查点升级、增量提交、中断续跑和大批量实时记录。"""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tool_unrar.local_tools import file_snapshot
from tool_unrar.models import AppSettings, CancellationToken, ExtractionResult, ResultStatus
from tool_unrar.passwords import PasswordBook
from tool_unrar.service import BatchExtractionService
from tool_unrar.task_queue import TaskQueueRepository
from tool_unrar.web_app import TaskState
from tests.test_core import FakeBackend, GeneratedArchiveBackend


class QueueCheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.archive = self.root / "a.7z"
        self.archive.write_bytes(b"demo")
        self.other = self.root / "b.7z"
        self.other.touch()
        self.config = AppSettings(self.archive, (".7z", ".rar", ".zip"), self.root / "passwords.txt")
        self.repo = TaskQueueRepository(self.root / "queue.db")
        self.repo.add("job", {"target_paths": [str(self.root)]})
        self.writer = self.repo.writer("job")
        self.repo.state("job", "running")
        self.first = ExtractionResult(self.archive, ResultStatus.SUCCESS, 1, self.root / "a")

    def test_old_json_can_resume_and_migrate_without_losing_completed_entries(self):
        saved = {
            "initialized": True, "generated_count": 4,
            "completed": [{"path": str(self.archive), "status": "success",
                           "output": str(self.root / "a"), "fingerprint": file_snapshot(self.archive)}],
            "pending": [{"path": str(self.other), "depth": 3}],
        }
        with closing(sqlite3.connect(self.repo.path)) as db, db:
            db.execute("UPDATE task_queue SET checkpoint=? WHERE id='job'", (json.dumps(saved),))
        reopened = TaskQueueRepository(self.repo.path)
        plan = reopened.resume_plan("job")
        self.assertEqual(plan, ((self.other, 3),))
        writer = reopened.writer("job")
        writer.begin(plan, 4)
        self.assertEqual(reopened.get("job")["checkpoint"], saved)
        writer.advance(ExtractionResult(self.other, ResultStatus.FAILED, 1), {}, (), 4)
        overview = reopened.overview()["tasks"][0]
        self.assertEqual((overview["remaining"], overview["completed"], overview["succeeded"], overview["failed"]),
                         (0, 2, 1, 1))
        self.assertEqual(reopened.failed_paths("job"), (self.other,))

    def test_incomplete_transaction_preserves_queue_and_generated_count(self):
        plan = ((self.archive, 0), (self.other, 2))
        self.writer.begin(plan, 2)
        next_item = (self.root / "new.7z", 1)
        with patch.object(self.writer, "_save", side_effect=sqlite3.OperationalError("模拟写入失败")):
            with self.assertRaises(sqlite3.OperationalError):
                self.writer.advance(self.first, file_snapshot(self.archive), (next_item,), 3)
        self.assertEqual(self.repo.resume_plan("job"), plan)
        self.assertEqual(self.repo.get("job")["checkpoint"]["generated_count"], 2)
        self.writer.advance(self.first, file_snapshot(self.archive), (next_item,), 3)
        reopened = TaskQueueRepository(self.repo.path)
        self.assertEqual(reopened.resume_plan("job"), (plan[1], next_item))
        self.assertEqual(reopened.get("job")["checkpoint"]["generated_count"], 3)

    def test_cancel_keeps_current_file_pending_and_order_is_checked(self):
        plan = ((self.archive, 1), (self.other, 0))
        self.writer.begin(plan, 1)
        self.writer.advance(replace(self.first, status=ResultStatus.CANCELLED), {}, (), 1)
        self.assertEqual(self.repo.resume_plan("job"), plan)
        with self.assertRaises(ValueError):
            self.writer.advance(replace(self.first, archive=self.other), {}, (), 1)
        self.assertEqual(self.repo.resume_plan("job"), plan)

    def test_deleted_source_is_not_read_again_and_reappearing_file_is_processed(self):
        with patch("tool_unrar.service.file_snapshot", side_effect=AssertionError("不应读取即将删除的整个文件")):
            result = BatchExtractionService(FakeBackend({"a.7z": ""})).run(
                self.config, PasswordBook.from_text(""), checkpoint_writer=self.writer,
            )
        self.assertEqual(result.succeeded, 1)
        self.assertFalse(self.archive.exists())
        self.assertEqual(self.repo.resume_plan("job"), ())
        self.archive.write_bytes(b"demo")
        self.assertEqual(self.repo.resume_plan("job"), ((self.archive, 0),))

    def test_preserved_source_still_detects_same_size_change_with_restored_time(self):
        self.writer.begin(((self.archive, 0),), 0)
        original = self.archive.stat()
        self.writer.advance(self.first, file_snapshot(self.archive), (), 0)
        self.assertEqual(self.repo.resume_plan("job"), ())
        self.archive.write_bytes(b"edit")
        os.utime(self.archive, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertEqual(self.repo.resume_plan("job"), ((self.archive, 0),))

    def test_cancel_during_fingerprint_preserves_pending_work(self):
        settings = replace(self.config, delete_after_success=False)
        token = CancellationToken()
        backend = FakeBackend({"a.7z": ""})

        def stop(path, **kwargs):
            token.cancel()
            return file_snapshot(path, **kwargs)

        with patch("tool_unrar.service.file_snapshot", side_effect=stop):
            result = BatchExtractionService(backend).run(
                settings, PasswordBook.from_text(""), checkpoint_writer=self.writer, cancellation=token,
            )
        self.assertTrue(result.interrupted)
        self.assertFalse(backend.test_calls)
        self.assertEqual(self.repo.resume_plan("job"), ((self.archive, 0),))

    def test_incremental_nested_queue_and_shared_output_flag(self):
        archive = self.root / "outer.rar"
        archive.touch()
        result = BatchExtractionService(GeneratedArchiveBackend()).run(
            replace(self.config, target_path=archive), PasswordBook.from_text("right"), checkpoint_writer=self.writer,
        )
        self.assertEqual(result.succeeded, 2, result)
        saved = self.repo.get("job")["checkpoint"]
        self.assertEqual((saved["generated_count"], len(saved["completed"]), saved["pending"]), (1, 2, []))
        self.assertEqual(self.repo.resume_plan("job"), ())

    def test_large_directory_keeps_only_totals_in_queue_overview(self):
        self.writer.begin(((self.root / f"{number:04}.7z", 0) for number in range(5000)), 0)
        self.writer.advance(replace(self.first, archive=self.root / "0000.7z"), None, (), 0)
        with closing(sqlite3.connect(self.repo.path)) as db:
            size = db.execute("SELECT length(checkpoint) FROM task_queue WHERE id='job'").fetchone()[0]
        self.assertLess(size, 512)
        self.assertEqual(self.repo.overview()["tasks"][0]["remaining"], 4999)

    def test_event_window_retains_totals_and_poll_cursor(self):
        task = TaskState()
        for index in range(task.MAX_EVENTS + 10):
            task.append_event({"kind": "archive_completed", "total": task.MAX_EVENTS + 10,
                               "result": {"status": "failed" if index == 1 else "success"}})
        first = task.snapshot()
        self.assertTrue(first["events_truncated"])
        self.assertEqual(len(first["events"]), task.MAX_EVENTS)
        self.assertEqual(first["counts"]["succeeded"], task.MAX_EVENTS + 9)
        self.assertEqual(first["counts"]["failed"], 1)
        task.append_event({"kind": "scan_progress", "files": 1})
        task.append_event({"kind": "scan_progress", "files": 2})
        latest = task.snapshot(first["last_sequence"])
        self.assertFalse(latest["events_truncated"])
        self.assertEqual([event["files"] for event in latest["events"]], [2])
        self.assertFalse(task.snapshot(latest["last_sequence"])["events"])

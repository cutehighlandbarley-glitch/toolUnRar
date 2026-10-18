"""文件夹监控基线、稳定判断、持久化和任务提交测试。"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import List, Sequence

from tool_unrar.folder_monitor import (
    FolderMonitorError,
    FolderMonitorRepository,
    FolderMonitorService,
)
from tool_unrar.models import AppSettings


class MutableClock:
    """提供可以由测试推进的时间。"""

    def __init__(self, value: float = 1000.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FolderMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.password_file = self.root / "passwords.txt"
        self.password_file.write_text("secret\n", encoding="utf-8")
        self.settings = AppSettings(
            target_path=self.root,
            target_paths=(self.root,),
            extensions=(".7z",),
            password_file=self.password_file,
        )
        self.clock = MutableClock()
        self.started: List[Sequence[Path]] = []
        self.repository = FolderMonitorRepository(self.root / "monitor.sqlite3")
        self.service = FolderMonitorService(
            self.repository,
            settings_provider=lambda: self.settings,
            start_archives=self._start_archives,
            clock=self.clock,
            start_worker=False,
        )

    def tearDown(self) -> None:
        self.service.close()
        self.temporary_directory.cleanup()

    def _start_archives(self, paths: Sequence[Path]) -> str:
        self.started.append(tuple(paths))
        return "task-for-monitor"

    def test_existing_archives_form_baseline_and_new_file_waits_until_stable(self) -> None:
        existing = self.root / "existing.7z"
        existing.write_bytes(b"existing")
        first = self.service.scan_now()
        self.assertEqual(first["baseline_count"], 1)
        self.assertEqual(first["pending_count"], 0)

        new_archive = self.root / "new.7z"
        new_archive.write_bytes(b"new")
        observed = self.service.scan_now()
        self.assertEqual(observed["observing_count"], 1)
        self.assertEqual(observed["pending_count"], 0)

        self.clock.advance(9)
        still_observing = self.service.scan_now()
        self.assertEqual(still_observing["observing_count"], 1)
        self.clock.advance(2)
        stable = self.service.scan_now()
        self.assertEqual(stable["pending_count"], 1)
        self.assertEqual(stable["candidates"][0]["state"], "pending")

    def test_manual_process_uses_ids_and_preserves_persistent_settings(self) -> None:
        self.service.scan_now()
        archive = self.root / "ready.7z"
        archive.write_bytes(b"ready")
        self.service.scan_now()
        self.clock.advance(11)
        status = self.service.scan_now()
        candidate_id = status["candidates"][0]["id"]

        processed = self.service.process({"item_ids": [candidate_id]})

        self.assertTrue(processed["process_result"]["started"])
        self.assertEqual(processed["process_result"]["task_id"], "task-for-monitor")
        self.assertEqual(self.started, [(archive.resolve(),)])
        self.assertEqual(processed["queued_count"], 1)
        self.assertEqual(self.settings.scan_targets, (self.root,))

    def test_ignored_file_is_detected_again_after_content_changes(self) -> None:
        self.service.scan_now()
        archive = self.root / "ignored.7z"
        archive.write_bytes(b"first")
        self.service.scan_now()
        self.clock.advance(11)
        status = self.service.scan_now()
        candidate_id = status["candidates"][0]["id"]
        ignored = self.service.ignore({"item_ids": [candidate_id]})
        self.assertEqual(ignored["ignored_count"], 1)

        archive.write_bytes(b"changed content")
        changed = self.service.scan_now()

        self.assertEqual(changed["ignored_count"], 0)
        self.assertEqual(changed["observing_count"], 1)
        self.assertEqual(changed["candidates"][0]["state"], "observing")

    def test_settings_are_persistent_and_interval_is_validated(self) -> None:
        saved = self.service.save_settings(
            {"enabled": True, "auto_extract": True, "interval_seconds": 45}
        )
        self.assertTrue(saved["enabled"])
        self.assertTrue(saved["auto_extract"])
        self.assertEqual(saved["interval_seconds"], 45)

        reopened = FolderMonitorRepository(self.root / "monitor.sqlite3")
        self.assertEqual(reopened.load_settings().interval_seconds, 45)
        self.assertTrue(reopened.load_settings().enabled)
        with self.assertRaises(FolderMonitorError):
            self.service.save_settings({"interval_seconds": 1})

    def test_removing_target_prevents_pending_item_from_auto_starting(self) -> None:
        self.service.scan_now()
        archive = self.root / "removed-target.7z"
        archive.write_bytes(b"ready")
        self.service.scan_now()
        self.clock.advance(11)
        ready = self.service.scan_now()
        self.assertEqual(ready["pending_count"], 1)

        self.settings = AppSettings(
            target_path=None,
            target_paths=(),
            extensions=(".7z",),
            password_file=self.password_file,
        )
        self.service.save_settings(
            {"enabled": True, "auto_extract": True, "interval_seconds": 30}
        )
        inactive = self.service.scan_now(allow_auto_extract=True)

        self.assertEqual(inactive["pending_count"], 0)
        self.assertEqual(inactive["candidates"][0]["state"], "inactive")
        self.assertEqual(self.started, [])

    def test_switching_off_subdirectory_rejects_existing_pending_candidates(self) -> None:
        child = self.root / "关闭目录"
        child.mkdir()
        self.service.scan_now()
        archive = child / "ready.7z"
        archive.write_bytes(b"ready")
        self.service.scan_now()
        self.clock.advance(11)
        ready = self.service.scan_now()
        item_id = ready["candidates"][0]["id"]
        self.settings = replace(self.settings, disabled_target_paths=(child,))
        result = self.service.process({"item_ids": [item_id]})
        self.assertFalse(result["process_result"]["started"])
        self.assertIn("关闭", result["process_result"]["message"])
        self.assertEqual(self.started, [])

    def test_all_directories_off_never_form_monitor_baseline(self) -> None:
        (self.root / "not-scanned.7z").touch()
        self.settings = replace(self.settings, disabled_target_paths=(self.root,))
        status = self.service.scan_now()
        self.assertEqual(status["baseline_count"], 0)
        self.assertEqual(status["candidates"], [])


if __name__ == "__main__":
    unittest.main()

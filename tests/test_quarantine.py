"""垃圾文件夹统计、恢复、永久删除和过期清理测试。"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from tool_unrar.cleanup import CleanupRules, CleanupService
from tool_unrar.junk_library import JunkLibrary
from tool_unrar.quarantine import QuarantineError, QuarantineManager


class QuarantineManagerTests(unittest.TestCase):
    def _move_junk(
        self,
        root: Path,
        library: JunkLibrary,
        name: str = "cache.tmp",
        content: bytes = b"junk",
    ) -> Path:
        target = root / "target"
        target.mkdir(exist_ok=True)
        source = target / name
        source.write_bytes(content)
        service = CleanupService()
        scan = service.scan(target, CleanupRules(("*.tmp",), (), True))
        summary = service.clean(
            scan,
            [scan.candidates[0].candidate_id],
            quarantine_directory=library.get_quarantine_directory(),
            journal=library,
        )
        self.assertEqual(summary.failed, 0)
        return source

    def test_tracked_item_can_be_restored_without_overwriting_original(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            quarantine = root / "quarantine"
            library = JunkLibrary(root / "junk.sqlite3", quarantine)
            original = self._move_junk(root, library)
            original.write_bytes(b"new file at original location")
            manager = QuarantineManager(library)
            overview = manager.scan()

            self.assertEqual(overview["total_count"], 1)
            self.assertEqual(overview["restorable_count"], 1)
            item = overview["items"][0]
            result = manager.restore(
                overview["snapshot_id"],
                [item["id"]],
            )

            restored = original.with_name("cache (恢复 2).tmp")
            self.assertEqual(result["succeeded"], 1)
            self.assertEqual(original.read_bytes(), b"new file at original location")
            self.assertEqual(restored.read_bytes(), b"junk")
            self.assertEqual(result["overview"]["total_count"], 0)
            move_log = library.recent_logs()[0]
            self.assertEqual(move_log["item_state"], "restored")
            self.assertEqual(
                os.path.normcase(str(Path(move_log["restored_path"]).resolve())),
                os.path.normcase(str(restored.resolve())),
            )
            management_log = library.recent_quarantine_management()[0]
            self.assertEqual(management_log["action"], "restore")
            self.assertEqual(management_log["status"], "success")

    def test_untracked_item_can_be_permanently_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            quarantine = root / "quarantine"
            quarantine.mkdir()
            untracked = quarantine / "orphan.bin"
            untracked.write_bytes(b"orphan")
            library = JunkLibrary(root / "junk.sqlite3", quarantine)
            manager = QuarantineManager(library)
            overview = manager.scan()

            self.assertEqual(overview["untracked_count"], 1)
            result = manager.delete(
                overview["snapshot_id"],
                [overview["items"][0]["id"]],
            )

            self.assertEqual(result["succeeded"], 1)
            self.assertEqual(result["deleted_size"], len(b"orphan"))
            self.assertFalse(untracked.exists())
            self.assertEqual(
                library.recent_quarantine_management()[0]["action"],
                "delete",
            )

    def test_expired_cleanup_only_deletes_items_past_retention(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            quarantine = root / "quarantine"
            quarantine.mkdir()
            old_item = quarantine / "old.tmp"
            new_item = quarantine / "new.tmp"
            old_item.write_bytes(b"old")
            new_item.write_bytes(b"new")
            old_time = time.time() - 3 * 86400
            os.utime(old_item, (old_time, old_time))
            library = JunkLibrary(root / "junk.sqlite3", quarantine)
            library.set_quarantine_retention_days(1)
            manager = QuarantineManager(library)
            overview = manager.scan()

            result = manager.delete(
                overview["snapshot_id"],
                [item["id"] for item in overview["items"]],
                expired=True,
            )

            self.assertEqual(result["succeeded"], 1)
            self.assertFalse(old_item.exists())
            self.assertTrue(new_item.exists())
            self.assertEqual(
                library.recent_quarantine_management()[0]["action"],
                "expired_delete",
            )

    def test_snapshot_rejects_unknown_item_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            quarantine = root / "quarantine"
            quarantine.mkdir()
            (quarantine / "item.tmp").write_bytes(b"item")
            library = JunkLibrary(root / "junk.sqlite3", quarantine)
            manager = QuarantineManager(library)
            overview = manager.scan()

            with self.assertRaises(QuarantineError):
                manager.delete(overview["snapshot_id"], ["unknown"])


if __name__ == "__main__":
    unittest.main()

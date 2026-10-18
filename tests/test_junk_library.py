"""SQLite 垃圾样本库、精确匹配、安全去重和持久化日志测试。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path

from tool_unrar.cleanup import CleanupRules, CleanupService
from tool_unrar.junk_library import JunkLibrary, JunkLibraryError


class JunkLibraryTests(unittest.TestCase):
    def test_sample_metadata_is_deduplicated_and_persistent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database_path = root / "junk_library.sqlite3"
            quarantine = root / "quarantine"
            payload = "固定垃圾样本内容".encode("utf-8")
            library = JunkLibrary(database_path, quarantine)

            first, first_created = library.register_sample(
                "sample.tmp",
                "application/octet-stream",
                BytesIO(payload),
                len(payload),
            )
            second, second_created = library.register_sample(
                "renamed.cache",
                "application/octet-stream",
                BytesIO(payload),
                len(payload),
            )

            self.assertTrue(first_created)
            self.assertFalse(second_created)
            self.assertEqual(first.signature_id, second.signature_id)
            self.assertEqual(second.upload_count, 2)
            self.assertEqual(second.sample_name, "renamed.cache")
            self.assertEqual(library.signature_count(), 1)

            configured = library.set_quarantine_directory(root / "stored-junk")
            configured_targets = library.set_cleanup_target_paths(
                (
                    root / "downloads",
                    root / "temporary",
                    root / "downloads",
                )
            )
            reopened = JunkLibrary(database_path, root / "unused-default")
            self.assertEqual(reopened.signature_count(), 1)
            self.assertEqual(reopened.get_quarantine_directory(), configured)
            self.assertEqual(
                reopened.get_cleanup_target_paths(),
                configured_targets,
            )

            matching_file = root / "different-name.bin"
            matching_file.write_bytes(payload)
            different_file = root / "different-content.bin"
            different_file.write_bytes(b"x" * len(payload))
            catalog = reopened.build_catalog()
            match = catalog.match_file(matching_file, matching_file.stat().st_size)
            self.assertIsNotNone(match)
            self.assertEqual(match.signature_id, first.signature_id)
            self.assertIsNone(
                catalog.match_file(different_file, different_file.stat().st_size)
            )

    def test_local_file_is_learned_without_moving_the_original(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            sample = root / "selected-junk.tmp"
            payload = b"locally-selected-junk-content"
            sample.write_bytes(payload)
            library = JunkLibrary(
                root / "junk_library.sqlite3",
                root / "quarantine",
            )

            signature, created = library.register_local_file(sample)

            self.assertTrue(created)
            self.assertTrue(sample.is_file())
            self.assertEqual(sample.read_bytes(), payload)
            self.assertEqual(signature.sample_name, sample.name)
            self.assertEqual(signature.file_size, len(payload))
            renamed = root / "renamed.bin"
            renamed.write_bytes(payload)
            matched = library.build_catalog().match_file(
                renamed,
                renamed.stat().st_size,
            )
            self.assertIsNotNone(matched)
            self.assertEqual(matched.signature_id, signature.signature_id)

            empty = root / "empty.tmp"
            empty.touch()
            with self.assertRaises(JunkLibraryError):
                library.register_local_file(empty)

    def test_uploaded_sample_is_copied_and_learned_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            quarantine = root / "junk_files"
            library = JunkLibrary(root / "junk_library.sqlite3", quarantine)
            first_payload = b"first-browser-junk"
            second_payload = b"different-browser-junk"

            first, created, stored, action = library.store_uploaded_sample(
                "browser.tmp",
                "application/octet-stream",
                BytesIO(first_payload),
                len(first_payload),
            )
            duplicate, duplicate_created, duplicate_path, duplicate_action = (
                library.store_uploaded_sample(
                    "browser.tmp",
                    "application/octet-stream",
                    BytesIO(first_payload),
                    len(first_payload),
                )
            )
            second, second_created, renamed, renamed_action = (
                library.store_uploaded_sample(
                    "browser.tmp",
                    "application/octet-stream",
                    BytesIO(second_payload),
                    len(second_payload),
                )
            )

            self.assertTrue(created)
            self.assertEqual(action, "copied")
            self.assertEqual(stored.name, "browser.tmp")
            self.assertTrue(stored.parent.samefile(quarantine))
            self.assertEqual(stored.read_bytes(), first_payload)
            self.assertFalse(duplicate_created)
            self.assertEqual(duplicate.signature_id, first.signature_id)
            self.assertEqual(duplicate_path, stored)
            self.assertEqual(duplicate_action, "existing_identical")
            self.assertTrue(second_created)
            self.assertNotEqual(second.signature_id, first.signature_id)
            self.assertEqual(renamed.name, "browser (2).tmp")
            self.assertTrue(renamed.parent.samefile(quarantine))
            self.assertEqual(renamed.read_bytes(), second_payload)
            self.assertEqual(renamed_action, "copied_renamed")

    def test_identical_quarantined_file_deletes_source_and_is_logged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            target = root / "target"
            nested = target / "nested"
            quarantine = root / "quarantine"
            nested.mkdir(parents=True)
            quarantine.mkdir()
            payload = b"known-junk-payload"
            source = nested / "learned.tmp"
            source.write_bytes(payload)
            destination = quarantine / source.name
            destination.write_bytes(payload)

            library = JunkLibrary(root / "junk_library.sqlite3", quarantine)
            signature, _ = library.register_sample(
                "original-name.tmp",
                "application/octet-stream",
                BytesIO(payload),
                len(payload),
            )
            service = CleanupService()
            scan = service.scan(
                target,
                CleanupRules((), (), True),
                signature_matcher=library.build_catalog(),
                excluded_paths=library.managed_paths(),
            )

            self.assertEqual(len(scan.candidates), 1)
            candidate = scan.candidates[0]
            self.assertEqual(candidate.match_source, "sample")
            self.assertEqual(candidate.signature_id, signature.signature_id)

            summary = service.clean(
                scan,
                [candidate.candidate_id],
                quarantine_directory=quarantine,
                journal=library,
            )

            self.assertEqual(summary.moved, 1)
            self.assertEqual(summary.failed, 0)
            self.assertEqual(summary.overwritten, 0)
            self.assertEqual(summary.duplicates_deleted, 1)
            self.assertEqual(summary.renamed, 0)
            self.assertFalse(source.exists())
            self.assertEqual(destination.read_bytes(), payload)
            logs = library.recent_logs()
            move_log = next(
                item for item in logs if item["action"] == "duplicate_deleted"
            )
            self.assertEqual(move_log["status"], "success")
            self.assertFalse(move_log["overwritten"])
            self.assertEqual(
                library.list_signatures()[0].match_count,
                1,
            )

    def test_same_name_with_different_content_is_renamed_without_overwrite(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            target = root / "target"
            quarantine = root / "quarantine"
            target.mkdir()
            quarantine.mkdir()
            source = target / "learned.tmp"
            source.write_bytes(b"new junk content")
            destination = quarantine / source.name
            destination.write_bytes(b"existing different content")
            renamed_destination = quarantine / "learned (2).tmp"
            library = JunkLibrary(root / "junk_library.sqlite3", quarantine)
            service = CleanupService()
            scan = service.scan(
                target,
                CleanupRules(("*.tmp",), (), True),
                excluded_paths=library.managed_paths(),
            )

            summary = service.clean(
                scan,
                [scan.candidates[0].candidate_id],
                quarantine_directory=quarantine,
                journal=library,
            )

            self.assertEqual(summary.moved, 1)
            self.assertEqual(summary.failed, 0)
            self.assertEqual(summary.overwritten, 0)
            self.assertEqual(summary.duplicates_deleted, 0)
            self.assertEqual(summary.renamed, 1)
            self.assertFalse(source.exists())
            self.assertEqual(
                destination.read_bytes(),
                b"existing different content",
            )
            self.assertEqual(renamed_destination.read_bytes(), b"new junk content")
            log = library.recent_logs()[0]
            self.assertEqual(log["action"], "renamed")
            self.assertEqual(
                Path(str(log["destination_path"])).resolve(),
                renamed_destination.resolve(),
            )

    def test_changed_candidate_is_kept_and_failure_is_logged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            target = root / "target"
            target.mkdir()
            source = target / "cache.tmp"
            source.write_bytes(b"before")
            quarantine = root / "quarantine"
            library = JunkLibrary(root / "junk_library.sqlite3", quarantine)
            service = CleanupService()
            scan = service.scan(target, CleanupRules(("*.tmp",), (), True))
            source.write_bytes(b"after-change")

            summary = service.clean(
                scan,
                [scan.candidates[0].candidate_id],
                quarantine_directory=quarantine,
                journal=library,
            )

            self.assertEqual(summary.moved, 0)
            self.assertEqual(summary.failed, 1)
            self.assertTrue(source.exists())
            self.assertEqual(library.recent_logs()[0]["status"], "failed")

    def test_empty_directory_removal_is_recorded_in_logs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            library = JunkLibrary(
                root / "junk_library.sqlite3", root / "quarantine"
            )
            directory = root / "nested" / "deep"

            library.record_directory_removal(directory)

            log = library.recent_logs()[0]
            self.assertEqual(log["status"], "success")
            self.assertEqual(log["action"], "directory_removed")
            self.assertEqual(log["source_path"], str(directory))
            self.assertEqual(log["destination_path"], "")
            self.assertEqual(log["matched_rule"], "空目录")
            self.assertIn("目录为空", log["message"])

    def test_existing_database_is_migrated_without_losing_legacy_logs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database_path = root / "junk_library.sqlite3"
            with closing(sqlite3.connect(str(database_path))) as connection:
                connection.executescript(
                    """
                    CREATE TABLE junk_move_logs (
                        id INTEGER PRIMARY KEY,
                        source_path TEXT NOT NULL,
                        destination_path TEXT NOT NULL,
                        file_size INTEGER NOT NULL,
                        matched_rule TEXT NOT NULL,
                        signature_id INTEGER,
                        status TEXT NOT NULL,
                        message TEXT NOT NULL DEFAULT '',
                        overwritten INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        completed_at TEXT
                    );
                    INSERT INTO junk_move_logs (
                        source_path, destination_path, file_size,
                        matched_rule, status, message, overwritten,
                        created_at, completed_at
                    ) VALUES (
                        'old.tmp', 'junk/old.tmp', 8,
                        '*.tmp', 'success', '旧版覆盖记录', 1,
                        '2026-01-01T00:00:00+00:00',
                        '2026-01-01T00:00:01+00:00'
                    );
                    PRAGMA user_version = 1;
                    """
                )

            library = JunkLibrary(database_path, root / "quarantine")
            legacy_log = library.recent_logs()[0]
            with closing(sqlite3.connect(str(database_path))) as connection:
                columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(junk_move_logs)"
                    )
                }
                version = connection.execute(
                    "PRAGMA user_version"
                ).fetchone()[0]

            self.assertIn("action", columns)
            self.assertEqual(version, 3)
            self.assertEqual(legacy_log["action"], "legacy_overwritten")
            self.assertTrue(legacy_log["overwritten"])
            self.assertEqual(legacy_log["item_state"], "active")

    def test_database_indexes_support_signature_queries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database_path = root / "junk_library.sqlite3"
            JunkLibrary(database_path, root / "quarantine")
            with closing(sqlite3.connect(str(database_path))) as connection:
                index_names = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_schema WHERE type = 'index'"
                    )
                }
                query_plan = " ".join(
                    str(column)
                    for row in connection.execute(
                        """
                        EXPLAIN QUERY PLAN
                        SELECT * FROM junk_signatures WHERE file_size = ?
                        """,
                        (123,),
                    )
                    for column in row
                )
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]

            self.assertIn("idx_junk_signatures_sha256", index_names)
            self.assertIn("idx_junk_signatures_file_size", index_names)
            self.assertIn("idx_junk_signatures_file_size", query_plan)
            self.assertEqual(integrity, "ok")


if __name__ == "__main__":
    unittest.main()

"""解压历史 SQLite 仓储测试。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tool_unrar.extraction_history import ExtractionHistory
from tool_unrar.models import BatchSummary, ExtractionResult, ResultStatus


class ExtractionHistoryTests(unittest.TestCase):
    def test_success_and_failure_results_are_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database_path = root / "extraction_history.sqlite3"
            history = ExtractionHistory(database_path)
            success = ExtractionResult(
                archive=root / "success.7z",
                status=ResultStatus.SUCCESS,
                attempts=2,
                output_directory=root / "output" / "success",
                message="解压成功（密码本第 1 行）",
                deleted_sources=(root / "success.7z",),
            )
            failure = ExtractionResult(
                archive=root / "failure.rar",
                status=ResultStatus.FAILED,
                attempts=4,
                message="所有密码均不匹配",
            )

            history.start_run("run-one", (root,))
            history.record_result("run-one", 1, success)
            history.record_result("run-one", 2, failure)
            history.complete_run(
                "run-one",
                BatchSummary(
                    results=(success, failure),
                    scan_warnings=("一个扫描警告",),
                ),
            )

            reopened = ExtractionHistory(database_path)
            runs = reopened.recent_runs()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].status, "completed")
            self.assertEqual(runs[0].succeeded, 1)
            self.assertEqual(runs[0].failed, 1)
            self.assertEqual(runs[0].scan_warnings, ("一个扫描警告",))
            self.assertEqual(
                [item.status for item in runs[0].results],
                ["success", "failed"],
            )
            self.assertEqual(runs[0].results[0].deleted_count, 1)
            self.assertEqual(runs[0].results[1].attempts, 4)
            self.assertEqual(
                runs[0].results[0].output_directory,
                str(root / "output" / "success"),
            )

            with closing(sqlite3.connect(str(database_path))) as connection:
                indexes = {
                    row[0]
                    for row in connection.execute(
                        """
                        SELECT name FROM sqlite_master
                        WHERE type = 'index' AND name LIKE 'idx_extraction_%'
                        """
                    )
                }
            self.assertIn("idx_extraction_runs_started_at", indexes)
            self.assertIn("idx_extraction_results_run_position", indexes)
            self.assertIn("idx_extraction_results_status", indexes)

    def test_unfinished_run_is_marked_after_repository_reopens(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database_path = root / "extraction_history.sqlite3"
            ExtractionHistory(database_path).start_run("unfinished", (root,))

            reopened = ExtractionHistory(database_path)
            run = reopened.recent_runs()[0]

            self.assertEqual(run.status, "interrupted")
            self.assertTrue(run.interrupted)
            self.assertIn("服务重启前", run.error)
            self.assertTrue(run.finished_at)


if __name__ == "__main__":
    unittest.main()

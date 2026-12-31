"""用超过旧版显示上限的历史验证分页、搜索和统计。"""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tool_unrar.extraction_history import ExtractionHistory
from tool_unrar.models import ExtractionResult, ResultStatus


def populate_history(history):
    """在独立的测试库中生成 14 个任务，较早的远端任务在第 517 项失败。"""

    for index in range(14):
        history.start_run(f"r{index}", [Path(f"任务{index}")], execution_host="测试主机" if index == 0 else "")
    with closing(sqlite3.connect(history.database_path)) as db, db:
        db.execute("UPDATE extraction_runs SET status='completed', total=0, started_at='2026-12-31T06:00:00.000+00:00'")
        db.execute("""UPDATE extraction_runs SET total=517, succeeded=516, failed=1,
                      started_at='2026-10-10T12:30:00.000+00:00' WHERE run_id='r0'""")
        db.executemany(
            """INSERT INTO extraction_results(run_id,position,archive_path,status,message,completed_at)
               VALUES ('r0',?,?,?,?, '2026-10-10T12:30:11.000+00:00')""",
            ((i, f"/data/样本-{i:04d}.zip", "success" if i < 517 else "failed",
              "解压成功" if i < 517 else "测试磁盘 100%_FULL") for i in range(1, 518)),
        )


class HistoryPagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.history = ExtractionHistory(Path(temp.name) / "history.sqlite3")
        populate_history(self.history)

    def test_run_search_sees_older_runs_and_matches_only_literal_characters(self):
        data = self.history.page("runs", limit=12)
        self.assertEqual((data["run_count"], data["matched"], len(data["runs"])), (14, 14, 12))
        self.assertTrue(all("results" not in run for run in data["runs"]))
        self.assertEqual(self.history.page("runs", offset=12, limit=12)["runs"][-1]["run_id"], "r0")
        for query in ("样本-0517.zip", "测试主机", "100%_full"):
            hits = self.history.page("runs", limit=12, query=query)
            self.assertEqual([run["run_id"] for run in hits["runs"]], ["r0"])
        self.assertEqual(self.history.page("runs", limit=12, query="1%_full")["matched"], 0)
        self.assertEqual(self.history.page("runs", limit=12, status="failed")["matched"], 1)
        self.assertEqual(self.history.page("runs", limit=12, since="2026-12-01T00:00:00Z")["matched"], 13)

    def test_file_pages_preserve_host_and_find_failure_after_position_500(self):
        response = self.history.page("files", run_id="r0", offset=500, limit=1000)
        self.assertEqual((response["limit"], len(response["results"])), (100, 17))
        failed = self.history.page("files", run_id="r0", status="failed", limit=40)
        self.assertEqual(failed["matched"], 1)
        self.assertEqual(failed["results"][0]["position"], 517)
        self.assertEqual(failed["results"][0]["execution_host"], "测试主机")
        self.assertEqual(self.history.page("files", run_id="r0", query="样本-0516", limit=40)["matched"], 1)
        self.assertEqual(self.history.page("files", run_id="r1", status="failed", limit=40)["matched"], 0)

    def test_bad_parameters_do_not_fall_back_to_unbounded_query(self):
        for changes in ({"status": "xxx"}, {"offset": -1}, {"query": "a" * 257}, {"since": "2026"}, {"view": "files"}):
            with self.assertRaises(ValueError):
                self.history.page(**{"view": "runs", "limit": 12, **changes})

    def test_status_replacement_keeps_running_counts_correct(self):
        self.history.start_run("live", [Path("in")])
        for number, state in ((1, ResultStatus.SUCCESS), (2, ResultStatus.FAILED), (2, ResultStatus.SUCCESS),
                              (2, ResultStatus.SUCCESS), (1, ResultStatus.CANCELLED)):
            self.history.record_result("live", number, ExtractionResult(Path("test.7z"), state, 1))
        row = self.history.page("runs", limit=10, status="running")["runs"][0]
        self.assertEqual([row[name] for name in ("total", "succeeded", "failed", "cancelled")], [2, 1, 0, 1])

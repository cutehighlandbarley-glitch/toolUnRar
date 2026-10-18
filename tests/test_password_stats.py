"""验证密码统计、加权排序、跨任务持久化和失败降级。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from tool_unrar.models import AppSettings, CancellationToken, CommandResult, PasswordCandidate
from tool_unrar.passwords import PasswordBook
from tool_unrar.password_stats import (
    RECENT_SUCCESS_WINDOW,
    PasswordRanking,
    PasswordStatistics,
    PasswordStatisticsError,
    PasswordWeights,
)
from tool_unrar.service import BatchExtractionService
from tests.test_core import FakeBackend, GeneratedArchiveBackend


class PasswordStatisticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.path = self.root / "password_stats.sqlite3"
        self.statistics = PasswordStatistics(self.path)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_success_count_and_gap_survive_reopening(self) -> None:
        self.statistics.record_success("甲")
        self.statistics.record_success("甲")
        self.statistics.record_success("乙")
        ranking = PasswordStatistics(self.path).snapshot()
        self.assertEqual(ranking.total_successes, 3)
        entries = ranking.entries((PasswordCandidate("甲", 1), PasswordCandidate("乙", 2)))
        by_value = {item["password"]: item for item in entries}
        self.assertEqual(by_value["甲"]["success_count"], 2)
        self.assertEqual(by_value["甲"]["success_gap"], 1)
        self.assertEqual(by_value["乙"]["success_gap"], 0)
        self.assertTrue(by_value["甲"]["last_success_at"])

    def test_recent_window_is_bounded_without_losing_total_counts(self) -> None:
        self.statistics.record_success("旧密码")
        for _ in range(RECENT_SUCCESS_WINDOW + 1):
            self.statistics.record_success("新密码")
        ranking = self.statistics.snapshot()
        self.assertEqual(len(ranking.recent_passwords), RECENT_SUCCESS_WINDOW)
        self.assertNotIn("旧密码", ranking.recent_passwords)
        self.assertEqual(ranking.records["旧密码"].success_count, 1)
        self.assertEqual(ranking.records["新密码"].success_count, 51)

    def test_latest_success_time_and_total_count_are_persisted_per_password(self) -> None:
        """累计次数和时间按密码独立保存，其他密码成功不覆盖已有时间。"""

        timestamps = (
            datetime(2026, 10, 10, 1, 2, 3, tzinfo=timezone.utc),
            datetime(2026, 10, 11, 4, 5, 6, tzinfo=timezone.utc),
            datetime(2026, 10, 11, 7, 8, 9, tzinfo=timezone.utc),
        )
        with patch("tool_unrar.password_stats.datetime") as clock:
            clock.now.side_effect = timestamps
            self.statistics.record_success("甲")
            self.statistics.record_success("甲")
            self.statistics.record_success("乙")
        candidates = (PasswordCandidate("甲", 1), PasswordCandidate("乙", 2), PasswordCandidate("未成功", 3))
        entries = {item["password"]: item for item in PasswordStatistics(self.path).snapshot().entries(candidates)}
        self.assertEqual(entries["甲"]["success_count"], 2)
        self.assertEqual(entries["甲"]["last_success_at"], timestamps[1].isoformat(timespec="milliseconds"))
        self.assertEqual(entries["乙"]["success_count"], 1)
        self.assertEqual(entries["乙"]["last_success_at"], timestamps[2].isoformat(timespec="milliseconds"))
        self.assertEqual(entries["未成功"]["success_count"], 0)
        self.assertEqual(entries["未成功"]["last_success_at"], "")

    def test_recent_password_can_outrank_old_frequent_password(self) -> None:
        ranking = PasswordRanking()
        for _ in range(100):
            ranking = ranking.learned("旧密码")
        for _ in range(49):
            ranking = ranking.learned("其他密码")
        ranking = ranking.learned("新密码")
        candidates = (PasswordCandidate("旧密码", 1), PasswordCandidate("新密码", 2))
        self.assertEqual(ranking.ordered(candidates)[0].value, "新密码")

    def test_each_weight_changes_order_and_is_persisted(self) -> None:
        for _ in range(5):
            self.statistics.record_success("累计最多")
        for _ in range(3):
            self.statistics.record_success("近期最多")
        self.statistics.record_success("最近成功")
        candidates = tuple(PasswordCandidate(value, index) for index, value in enumerate(
            ("最近成功", "近期最多", "累计最多"), start=1,
        ))
        for weights, expected in (
            (PasswordWeights(100, 0, 0), "累计最多"),
            (PasswordWeights(0, 100, 0), "最近成功"),
            (PasswordWeights(0, 0, 100), "累计最多"),
        ):
            with self.subTest(weights=weights):
                self.statistics.save_weights(weights)
                ranking = PasswordStatistics(self.path).snapshot()
                self.assertEqual(ranking.weights, weights)
                self.assertEqual(ranking.ordered(candidates)[0].value, expected)

    def test_recent_weight_excludes_successes_outside_window(self) -> None:
        ranking = PasswordRanking(weights=PasswordWeights(0, 0, 100))
        for _ in range(80):
            ranking = ranking.learned("旧密码")
        for _ in range(50):
            ranking = ranking.learned("新密码")
        candidates = (PasswordCandidate("旧密码", 1), PasswordCandidate("新密码", 2))
        self.assertEqual(ranking.ordered(candidates)[0].value, "新密码")

    def test_unknown_passwords_keep_original_order_and_zero_score(self) -> None:
        candidates = tuple(PasswordBook.from_text(" 甲 \n甲\n甲\n乙\n"))
        ranking = self.statistics.snapshot()
        self.assertEqual(ranking.ordered(candidates), candidates)
        self.assertTrue(all(item["score"] == 0 for item in ranking.entries(candidates)))
        self.assertTrue(all(item["success_gap"] is None for item in ranking.entries(candidates)))

    def test_same_score_keeps_original_order(self) -> None:
        ranking = PasswordRanking(weights=PasswordWeights(100, 0, 0))
        ranking = ranking.learned("甲").learned("乙")
        candidates = (PasswordCandidate("乙", 9), PasswordCandidate("甲", 2))
        self.assertEqual(ranking.ordered(candidates), candidates)

    def test_whitespace_case_and_line_edits_do_not_merge_passwords(self) -> None:
        self.statistics.record_success(" a ")
        self.statistics.record_success("A")
        candidates = tuple(PasswordBook.from_text("a\nA\n a \n a \n", include_no_password=False))
        by_value = {item["password"]: item for item in self.statistics.snapshot().entries(candidates)}
        self.assertEqual(by_value["a"]["success_count"], 0)
        self.assertEqual(by_value["A"]["success_count"], 1)
        self.assertEqual(by_value[" a "]["success_count"], 1)
        self.assertEqual(by_value[" a "]["source_line"], 3)

    def test_empty_password_is_counted_and_remains_optional(self) -> None:
        self.statistics.record_success("")
        ranking = self.statistics.record_success("甲")
        with_empty = ranking.entries(tuple(PasswordBook.from_text("甲")))
        without_empty = ranking.entries(tuple(PasswordBook.from_text("甲", include_no_password=False)))
        self.assertEqual(len(with_empty), 2)
        self.assertEqual(len(without_empty), 1)
        self.assertEqual(ranking.total_successes, 2)
        self.assertEqual(next(item for item in with_empty if item["is_empty"])["success_gap"], 1)

    def test_invalid_weights_are_rejected(self) -> None:
        for value in (True, "35", None, -1, 101, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                PasswordWeights(total=value)
        with self.assertRaises(ValueError):
            PasswordWeights(0, 0, 0)
        for data in (None, {}, {"total": 1}, {"total": 1, "recent": 2, "recency": 3, "other": 4}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                PasswordWeights.from_mapping(data)

    def test_two_repositories_record_concurrently_without_losing_successes(self) -> None:
        other = PasswordStatistics(self.path)
        def record(index: int) -> None:
            repository = self.statistics if index % 2 else other
            repository.record_success("相同密码")
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(record, range(40)))
        ranking = self.statistics.snapshot()
        self.assertEqual(ranking.total_successes, 40)
        self.assertEqual(ranking.records["相同密码"].success_count, 40)
        self.assertEqual(ranking.records["相同密码"].last_success_sequence, 40)
        self.assertEqual(len(ranking.recent_passwords), 40)

    def test_database_errors_are_reported_without_overwriting_file(self) -> None:
        invalid = self.root / "invalid.sqlite3"
        invalid.write_bytes("不是数据库".encode("utf-8"))
        with self.assertRaises(PasswordStatisticsError):
            PasswordStatistics(invalid)
        self.assertEqual(invalid.read_bytes(), "不是数据库".encode("utf-8"))

    def test_corrupted_weights_and_counts_report_database_error(self) -> None:
        with closing(sqlite3.connect(str(self.path))) as connection, connection:
            connection.execute("UPDATE password_ranking_state SET weight_total = 0, weight_recency = 0, weight_recent = 0")
        with self.assertRaises(PasswordStatisticsError):
            self.statistics.snapshot()
        self.statistics.save_weights(PasswordWeights())
        self.statistics.record_success("甲")
        with closing(sqlite3.connect(str(self.path))) as connection, connection:
            connection.execute("UPDATE password_records SET success_count = -1")
        with self.assertRaises(PasswordStatisticsError):
            self.statistics.snapshot()

    def test_managed_paths_include_all_database_sidecars(self) -> None:
        self.assertEqual(set(self.statistics.managed_paths()), {
            self.path, Path(str(self.path) + "-wal"),
            Path(str(self.path) + "-shm"), Path(str(self.path) + "-journal"),
        })


class PasswordStatisticsServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.password_file = self.root / "passwords.txt"
        self.password_file.write_text("wrong\nright\n", encoding="utf-8")
        self.settings = AppSettings(
            target_path=self.root, extensions=(".7z",),
            password_file=self.password_file, delete_after_success=False,
            extract_generated_archives=False,
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_task(self, backend: FakeBackend, settings: AppSettings = None):
        active = settings or self.settings
        return BatchExtractionService(backend).run(active, PasswordBook.from_file(
            self.password_file, include_no_password=active.try_empty_password,
        ))

    def test_restart_prioritizes_successful_password_and_stops_on_match(self) -> None:
        (self.root / "a.7z").touch()
        first = FakeBackend({"a.7z": "right"})
        self.assertEqual(self.run_task(first).results[0].attempts, 3)
        second = FakeBackend({"a.7z": "right"})
        self.assertEqual(self.run_task(second).results[0].attempts, 1)
        self.assertEqual(second.test_calls, [("a.7z", "right")])
        self.assertEqual(PasswordStatistics.for_password_file(self.password_file).snapshot().records["right"].success_count, 2)
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), "wrong\nright\n")

    def test_low_ranked_password_is_still_tried_without_duplicates(self) -> None:
        PasswordStatistics.for_password_file(self.password_file).record_success("wrong")
        (self.root / "a.7z").touch()
        backend = FakeBackend({"a.7z": "right"})
        summary = self.run_task(backend)
        self.assertEqual(summary.succeeded, 1)
        self.assertEqual([item[1] for item in backend.test_calls], ["wrong", "", "right"])

    def test_new_password_is_not_omitted_after_history_has_been_saved(self) -> None:
        PasswordStatistics.for_password_file(self.password_file).record_success("right")
        self.password_file.write_text("wrong\nright\nnew\n", encoding="utf-8")
        (self.root / "a.7z").touch()
        backend = FakeBackend({"a.7z": "new"})
        self.assertEqual(self.run_task(backend).succeeded, 1)
        self.assertEqual(backend.test_calls[-1], ("a.7z", "new"))

    def test_password_test_match_but_extraction_failure_is_not_counted(self) -> None:
        (self.root / "a.7z").touch()
        backend = FakeBackend({"a.7z": "right"})
        with patch.object(backend, "extract", return_value=CommandResult(2, "磁盘写入失败")):
            self.assertEqual(self.run_task(backend).failed, 1)
        self.assertEqual(PasswordStatistics.for_password_file(self.password_file).snapshot().total_successes, 0)

    def test_cancelled_extraction_is_not_counted(self) -> None:
        (self.root / "a.7z").touch()
        backend = FakeBackend({"a.7z": "right"})
        with patch.object(backend, "extract", return_value=CommandResult(255, cancelled=True)):
            self.assertEqual(self.run_task(backend).cancelled, 1)
        self.assertEqual(PasswordStatistics.for_password_file(self.password_file).snapshot().total_successes, 0)

    def test_failed_archive_does_not_advance_success_gap(self) -> None:
        statistics = PasswordStatistics.for_password_file(self.password_file)
        statistics.record_success("right")
        (self.root / "a.7z").touch()
        self.assertEqual(self.run_task(FakeBackend({"a.7z": "unknown"})).failed, 1)
        ranking = statistics.snapshot()
        self.assertEqual(ranking.total_successes, 1)
        self.assertEqual(ranking.entries((PasswordCandidate("right", 2),))[0]["success_gap"], 0)

    def test_nested_archives_are_learned_exactly_once_each(self) -> None:
        (self.root / "outer.rar").touch()
        settings = replace(self.settings, extensions=(".rar", ".zip"), extract_generated_archives=True)
        summary = BatchExtractionService(GeneratedArchiveBackend()).run(settings, PasswordBook.from_text("right"))
        self.assertEqual(summary.succeeded, 2)
        ranking = PasswordStatistics.for_password_file(self.password_file).snapshot()
        self.assertEqual(ranking.records[""].success_count, 2)

    def test_database_failure_keeps_extraction_and_in_memory_learning_working(self) -> None:
        for name in ("a.7z", "b.7z"):
            (self.root / name).touch()
        backend = FakeBackend({"a.7z": "right", "b.7z": "right"})
        with patch("tool_unrar.service.PasswordStatistics.for_password_file", side_effect=PasswordStatisticsError("测试故障")):
            summary = self.run_task(backend)
        self.assertEqual(summary.succeeded, 2)
        self.assertEqual([item.attempts for item in summary.results], [3, 1])
        self.assertEqual(len(summary.scan_warnings), 1)

    def test_failed_statistics_write_does_not_turn_success_into_failure(self) -> None:
        (self.root / "a.7z").touch()
        statistics = PasswordStatistics.for_password_file(self.password_file)
        with patch.object(statistics, "record_success", side_effect=PasswordStatisticsError("测试写入故障")):
            summary = BatchExtractionService(
                FakeBackend({"a.7z": "right"}), password_statistics=statistics,
            ).run(self.settings, PasswordBook.from_text("wrong\nright"))
        self.assertEqual(summary.succeeded, 1)
        self.assertEqual(len(summary.scan_warnings), 1)

    def test_weight_changes_are_applied_only_on_next_task(self) -> None:
        for name in ("a.7z", "b.7z"):
            (self.root / name).touch()
        statistics = PasswordStatistics.for_password_file(self.password_file)
        for _ in range(10):
            statistics.record_success("wrong")
        statistics.record_success("right")
        statistics.save_weights(PasswordWeights(0, 100, 0))
        backend = FakeBackend({"a.7z": "right", "b.7z": "right"})
        original_extract = backend.extract
        def change_weights(**kwargs):
            statistics.save_weights(PasswordWeights(100, 0, 0))
            return original_extract(**kwargs)
        with patch.object(backend, "extract", side_effect=change_weights):
            summary = self.run_task(backend)
        self.assertEqual([item.attempts for item in summary.results], [1, 1])
        next_summary = self.run_task(FakeBackend({"a.7z": "right", "b.7z": "right"}))
        self.assertEqual(next_summary.results[0].attempts, 1)
        # 同目录最近成功优先；没有目录记录的任务仍使用下次生效的新权重。
        other = self.root / "其他目录"
        other.mkdir()
        (other / "a.7z").touch()
        next_settings = replace(self.settings, target_path=other, target_paths=(other,))
        fresh_summary = BatchExtractionService(FakeBackend({"a.7z": "right"})).run(next_settings, PasswordBook.from_text("wrong\nright"))
        self.assertEqual(fresh_summary.results[0].attempts, 2)

    def test_cancel_before_scan_does_not_create_statistics_database(self) -> None:
        token = CancellationToken()
        token.cancel()
        summary = BatchExtractionService(FakeBackend({})).run(
            self.settings, PasswordBook.from_text("right"), cancellation=token,
        )
        self.assertTrue(summary.interrupted)
        self.assertFalse((self.root / "password_stats.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()

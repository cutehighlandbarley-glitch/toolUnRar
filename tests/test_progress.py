"""验证进度隔离、结果缓存及只读报告，不依赖真实用户目录。"""

from __future__ import annotations

import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tool_unrar.progress import (OperationProgress, ProgressConflict, report_progress, report_bytes,
                                report_candidate_update, observe_candidates, report_candidate)
from tool_unrar.cleanup import CleanupService, CleanupRules
from tool_unrar.download_junk import DownloadJunkOptions


class ProgressTests(unittest.TestCase):
    def test_candidate_updates_are_coalesced_paged_and_retryable(self):
        progress = OperationProgress()
        token = progress.begin("1" * 32, "扫描")
        try:
            for index in range(600):
                report_candidate_update({"id": str(index), "size": index})
            report_candidate_update({"id": "0", "size": 1000, "matched_rule": "补充依据"})
            first = progress.snapshot("1" * 32)
            self.assertEqual(len(first["candidate_updates"]), 256)
            self.assertTrue(first["candidate_has_more"])
            self.assertEqual(first["candidate_count"], 600)
            self.assertEqual(first["candidate_total_size"], sum(range(600)) + 1000)
            self.assertEqual(progress.snapshot("1" * 32)["candidate_updates"], first["candidate_updates"])
            second = progress.snapshot("1" * 32, first["candidate_cursor"])
            third = progress.snapshot("1" * 32, second["candidate_cursor"])
            changes = first["candidate_updates"] + second["candidate_updates"] + third["candidate_updates"]
            self.assertEqual(len({item["id"] for item in changes}), 600)
            self.assertEqual(changes[-1]["matched_rule"], "补充依据")
            self.assertFalse(third["candidate_has_more"])
            self.assertEqual(progress.snapshot("1" * 32, third["candidate_cursor"])["candidate_updates"], [])
            for cursor in (-1, "错误", 602):
                with self.assertRaises(ValueError):
                    progress.snapshot("1" * 32, cursor)
        finally:
            progress.reset(token)

    def test_candidate_storage_is_bounded_and_terminal_updates_are_ignored(self):
        progress = OperationProgress()
        token = progress.begin("2" * 32, "扫描")
        try:
            for index in range(20001):
                report_candidate_update({"id": str(index), "size": 1})
            self.assertEqual(progress.snapshot("2" * 32)["candidate_count"], 20000)
            progress.finish("2" * 32, 200, {})
            report_candidate_update({"id": "0", "size": 9})
            self.assertEqual(progress.snapshot("2" * 32)["candidate_total_size"], 20000)
        finally:
            progress.reset(token)

    def test_candidate_observers_are_nested_and_thread_local(self):
        first, second = [], []
        def publish():
            report_candidate(Path("目录"), Path("目录/文件"), (0, 0, 0, 1, 0), "file", 1, "规则", "rule")
        with observe_candidates(lambda **item: first.append(item)):
            publish()
            with observe_candidates(lambda **item: second.append(item)):
                publish()
            thread = threading.Thread(target=publish)
            thread.start()
            thread.join()
            publish()
        publish()
        self.assertEqual((len(first), len(second)), (2, 1))

    def test_unknown_total_known_stage_and_file_bytes(self):
        progress = OperationProgress()
        token = progress.begin("a" * 32, "扫描")
        try:
            report_progress("盘点", 3, path="目录/中文文件")
            self.assertIsNone(progress.snapshot("a" * 32)["total"])
            report_progress("校验", 2, 5, path="文件")
            report_bytes(1024, 2048, "文件")
            state = progress.snapshot("a" * 32)
            self.assertEqual((state["current"], state["total"], state["bytes_current"]), (2, 5, 1024))
            report_progress("下一阶段", 0, 8)
            self.assertIsNone(progress.snapshot("a" * 32)["bytes_total"])
        finally:
            progress.reset(token)

    def test_reports_do_not_leak_to_other_threads_or_after_reset(self):
        progress = OperationProgress()
        token = progress.begin("b" * 32, "扫描")
        thread = threading.Thread(target=lambda: report_progress("不应串入", 50))
        thread.start()
        thread.join()
        self.assertEqual(progress.snapshot("b" * 32)["current"], 0)
        progress.reset(token)
        report_progress("已退出作用域", 99)
        self.assertEqual(progress.snapshot("b" * 32)["current"], 0)

    def test_duplicate_and_concurrent_operations_are_rejected(self):
        progress = OperationProgress()
        token = progress.begin("c" * 32, "清理")
        try:
            with self.assertRaises(ProgressConflict):
                progress.begin("c" * 32, "清理")
            with self.assertRaises(ProgressConflict):
                progress.begin("d" * 32, "扫描")
            progress.finish("c" * 32, 200, {"moved": 1})
            with self.assertRaises(ProgressConflict):
                progress.begin("c" * 32, "清理")
        finally:
            progress.reset(token)

    def test_terminal_result_cannot_be_replaced_by_disconnect_error(self):
        progress = OperationProgress()
        token = progress.begin("d" * 32, "清理")
        progress.finish("d" * 32, 200, {"moved": 3})
        progress.finish("d" * 32, 500, {"error": "连接断开"})
        progress.reset(token)
        state = progress.snapshot("d" * 32)
        self.assertEqual(state["state"], "completed")
        self.assertEqual(state["result"], {"moved": 3})

    def test_failed_result_and_invalid_identifiers(self):
        progress = OperationProgress()
        for value in (None, "短标识", "../" * 10, "x" * 32):
            with self.assertRaises(ValueError):
                progress.begin(value, "扫描")
        token = progress.begin("e" * 32, "扫描")
        progress.finish("e" * 32, 400, {"error": "目录无效"})
        progress.reset(token)
        self.assertEqual(progress.snapshot("e" * 32)["state"], "failed")

    def test_memory_limit_and_expiry(self):
        progress = OperationProgress(max_records=2, ttl=10)
        for number in range(3):
            operation_id = format(number, "032x")
            token = progress.begin(operation_id, "扫描")
            progress.finish(operation_id, 200, {})
            progress.reset(token)
        with self.assertRaises(KeyError):
            progress.snapshot("0" * 32)
        with patch("tool_unrar.progress.time.monotonic", return_value=10**20):
            with self.assertRaises(KeyError):
                progress.snapshot(format(2, "032x"))

    def test_real_scan_emits_inventory_and_name_matching_without_modifying_files(self):
        progress = OperationProgress()
        token = progress.begin("f" * 32, "扫描")
        stages = []
        original = progress.update
        def record(operation_id, **values):
            if "stage" in values:
                stages.append(values["stage"])
            original(operation_id, **values)
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(progress, "update", side_effect=record):
                root = Path(directory).resolve()
                path = root / "网站.url"
                path.write_text("[InternetShortcut]\nURL=https://example.invalid/", encoding="utf-8")
                scan = CleanupService().scan(root, CleanupRules((), (), True, DownloadJunkOptions()))
                self.assertEqual([item.path.name for item in scan.candidates], ["网站.url"])
                self.assertTrue(path.exists())
            self.assertIn("盘点下载目录", stages)
            self.assertIn("匹配名称规则与样本", stages)
        finally:
            progress.reset(token)

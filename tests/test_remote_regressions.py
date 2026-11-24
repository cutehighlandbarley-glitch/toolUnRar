"""远端新增功能的边界回归；只使用临时配置与 SSH 替身。"""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from tests.test_remote import FakeConnection, make_host
from tool_unrar.remote import CommandResult, RemoteError, RemoteExtractOptions, RemoteExtractionService, RemoteHostStore
from tool_unrar.web_app import RemoteWebController


class RemoteRegressionTests(unittest.TestCase):
    def test_dependency_list_has_consistent_utf8_encoding(self) -> None:
        content = (Path(__file__).resolve().parents[1] / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("paramiko>=3,<4", content)
        self.assertIn("远端 SSH/SFTP", content)

    def test_closed_subdirectories_and_suffixes_are_respected(self) -> None:
        connection = FakeConnection(folders={"/data"}, find_files=[
            "/data/a.7z", "/data/closed/b.7z", "/data/closed-too/c.7z", "/data/d.zip",
        ])
        result = RemoteExtractionService(lambda host: connection).scan_folders(
            make_host(), ["/data"], disabled_folders=["/data/closed"],
            extensions=(".7z", ".zip"), excluded_extensions=(".zip",),
        )
        self.assertEqual([item["path"] for item in result["archives"]], ["/data/a.7z", "/data/closed-too/c.7z"])
        self.assertTrue(any("-prune" in command for command in connection.commands))

    def test_home_relative_path_is_resolved_before_scanning(self) -> None:
        connection = FakeConnection(folders={"/home/tester/data"}, find_files=["/home/tester/data/a.7z"])
        result = RemoteExtractionService(lambda host: connection).scan_folders(make_host(), ["~/data"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["folders"], ["/home/tester/data"])

    def test_closed_directory_pattern_characters_are_literal(self) -> None:
        connection = FakeConnection(folders={"/data"}, find_files=["/data/a[1]/b.7z", "/data/a1/c.7z"])
        result = RemoteExtractionService(lambda host: connection).scan_folders(make_host(), ["/data"], disabled_folders=["/data/a[1]"])
        self.assertEqual([item["path"] for item in result["archives"]], ["/data/a1/c.7z"])
        self.assertTrue(any("a\\[1\\]" in command for command in connection.commands))

    def test_partial_scan_is_not_presented_as_complete(self) -> None:
        connection = FakeConnection(folders={"/data"}, find_files=["/data/a.7z"], find_exit=1)
        with self.assertRaises(RemoteError):
            RemoteExtractionService(lambda host: connection).scan_folders(make_host(), ["/data"])

    def test_explicit_selection_cannot_override_closed_directory(self) -> None:
        connection = FakeConnection()
        result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/closed/../closed/a.7z"],
            RemoteExtractOptions(disabled_folders=("/data/closed",), delete_after_success=True))
        self.assertEqual(result["failed"], 1)
        self.assertFalse(any(" x " in command or command.startswith("rm -f") for command in connection.commands))

    def test_password_after_fiftieth_entry_is_not_silently_ignored(self) -> None:
        passwords = tuple(f"password-{index}-end" for index in range(61))
        connection = FakeConnection(extract_exit=2, extract_stderr="Wrong password", password_results={passwords[-1]: (0, "")})
        result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/a.7z"], RemoteExtractOptions(passwords=passwords))
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual(result["results"][0]["attempts"], 61)

    def test_warning_exit_does_not_delete_source_or_claim_success(self) -> None:
        connection = FakeConnection(extract_exit=1, extract_stderr="WARNING: cannot open one file")
        result = RemoteExtractionService(lambda host: connection).extract(make_host(), ["/data/a.7z"], RemoteExtractOptions(delete_after_success=True))
        self.assertEqual(result["failed"], 1)
        self.assertFalse(result["results"][0]["source_deleted"])
        self.assertFalse(any(command.startswith("rm -f") for command in connection.commands))

    def test_delete_failure_is_reported_without_false_deleted_flag(self) -> None:
        class DeleteDenied(FakeConnection):
            def run(self, command, timeout=60.0, cancel=None):
                if command.startswith("rm -f"):
                    return CommandResult(1, "", "Permission denied")
                return super().run(command, timeout, cancel)

        result = RemoteExtractionService(lambda host: DeleteDenied()).extract(make_host(), ["/data/a.7z"], RemoteExtractOptions(delete_after_success=True))
        self.assertEqual(result["succeeded"], 1)
        self.assertFalse(result["results"][0]["source_deleted"])
        self.assertIn("删除源压缩包失败", result["results"][0]["message"])

    def test_explicit_trust_reads_fingerprint_without_installing_tools(self) -> None:
        connection = FakeConnection()
        observed = []
        def connect(host):
            observed.append(host.fingerprint)
            return connection

        service = RemoteExtractionService(connect)
        self.assertEqual(service.probe_fingerprint(make_host(fingerprint="old")), "SHA256:fake")
        self.assertEqual(observed, [""])
        self.assertEqual(connection.commands, [])
        self.assertTrue(connection.closed)

    def test_first_probe_persists_fingerprint_and_trust_replaces_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RemoteHostStore(Path(directory) / "hosts.json")
            host = store.upsert({"address": "192.0.2.10", "username": "test", "password": "test"})
            controller = RemoteWebController(store, RemoteExtractionService(lambda host: FakeConnection()))
            controller.probe({"host_id": host.host_id})
            self.assertEqual(store.get(host.host_id).fingerprint, "SHA256:fake")
            store.set_fingerprint(host.host_id, "old")
            controller.trust_host({"host_id": host.host_id})
            self.assertEqual(store.get(host.host_id).fingerprint, "SHA256:fake")

    def test_submission_id_reuses_original_running_task(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = RemoteHostStore(Path(directory) / "hosts.json")
            host = store.upsert({"address": "192.0.2.10", "username": "test", "password": "test"})
            release = threading.Event()
            calls = []
            class Service:
                def extract(self, host, paths, options, emit=None, cancel=None, *, before_archive=None):
                    calls.append(tuple(paths))
                    release.wait(3)
                    emit({"type": "remote_done", "succeeded": 1, "failed": 0, "total": 1})

            controller = RemoteWebController(store, Service())
            payload = {"host_id": host.host_id, "paths": ["/data/a.7z"], "submission_id": "a" * 32}
            try:
                first = controller.start_extract(payload)
                second = controller.start_extract(payload)
                self.assertEqual(first["task_id"], second["task_id"])
                with self.assertRaises(RemoteError):
                    controller.start_extract({**payload, "submission_id": "b" * 32})
                self.assertEqual(len(controller._tasks), 1)
            finally:
                release.set()
                controller._task(first["task_id"]).thread.join(3)
            self.assertEqual(calls, [("/data/a.7z",)])


if __name__ == "__main__":
    unittest.main()

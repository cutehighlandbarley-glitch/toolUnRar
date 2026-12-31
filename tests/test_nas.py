"""NAS 首次初始化、目录边界、回调去重与分卷稳定性测试。"""

from __future__ import annotations

import json
from dataclasses import replace
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import sqlite3
from contextlib import closing
from pathlib import Path

from tests.test_folder_monitor import MutableClock
from tool_unrar.folder_monitor import FolderMonitorRepository, FolderMonitorService, FolderMonitorError
from tool_unrar.nas import prepare_nas, service_host
from tool_unrar.web_app import create_web_server, WebAppError, WebTaskController
from tool_unrar.nas_seed import export_seed
from tool_unrar.password_stats import PasswordStatistics
from tool_unrar.scanner import ArchiveScanner


class NasTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.environment = {key: str(self.root / folder) for key, folder in (
            ("TOOL_UNRAR_DATA_DIR", "data"), ("TOOL_UNRAR_DOWNLOAD_DIR", "downloads"),
            ("TOOL_UNRAR_OUTPUT_DIR", "output"), ("TOOL_UNRAR_JUNK_DIR", "junk"))}
        self.environment["TOOL_UNRAR_DOWNLOAD_SOURCE_PREFIX"] = "/nas/downloads"
        self.environment["TOOL_UNRAR_DOWNLOAD_SMB_PREFIX"] = r"\\cutefn\Main\Baidu"
        self.runtime, self.settings, self.config = prepare_nas(self.environment)
        self.repository = FolderMonitorRepository(self.runtime.data_directory / "folder_monitor.sqlite3")
        self.clock = MutableClock()
        self.started = []
        self.monitor = FolderMonitorService(self.repository, lambda: self.settings,
            lambda paths: self.started.append(tuple(paths)) or "test-task", clock=self.clock, start_worker=False)

    def tearDown(self):
        self.monitor.close()
        self.temporary.cleanup()

    def test_network_binding_is_local_except_inside_docker(self):
        self.assertEqual(service_host(self.runtime, {}), "127.0.0.1")
        docker = {"TOOL_UNRAR_CONTAINER": "1"}
        self.assertEqual(service_host(self.runtime, docker), "0.0.0.0")
        self.assertEqual(service_host(replace(self.runtime, native_identity="本机"), docker), "127.0.0.1")

    def test_initialization_is_persistent_and_does_not_rewrite_existing_data(self):
        self.assertTrue(self.settings.workflow_cleanup)
        self.assertEqual(self.settings.overwrite_mode.value, "rename")
        self.assertTrue(self.repository.load_settings().auto_extract)
        self.settings.password_file.write_text("明文密码\n", encoding="utf-8")
        previous = self.config.read_bytes()
        runtime, _, _ = prepare_nas(self.environment)
        self.assertEqual(runtime.download_key, self.runtime.download_key)
        self.assertEqual(self.settings.password_file.read_text(encoding="utf-8"), "明文密码\n")
        self.assertEqual(self.config.read_bytes(), previous)

    def test_seed_export_keeps_statistics_without_copying_old_jobs(self):
        self.settings.password_file.write_text("password-one\npassword-two\n", encoding="utf-8")
        statistics = PasswordStatistics.for_password_file(self.settings.password_file)
        statistics.record_success("password-two", str(self.runtime.download_directory))
        exported = self.root / "exported"
        manifest = export_seed(self.runtime.data_directory, exported)
        self.assertEqual(manifest["password_count"], 2)
        self.assertFalse((exported / "config.json").exists())
        self.assertFalse((exported / "folder_monitor.sqlite3").exists())
        self.assertEqual(PasswordStatistics.for_password_file(exported / "passwords.txt").snapshot().total_successes, 1)
        with closing(sqlite3.connect(exported / "junk_library.sqlite3")) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM junk_move_logs").fetchone()[0], 0)
        with self.assertRaises(ValueError):
            export_seed(self.runtime.data_directory, exported)

    def test_overlapping_mount_directories_are_rejected(self):
        environment = {**self.environment, "TOOL_UNRAR_JUNK_DIR": str(self.runtime.download_directory / "junk")}
        with self.assertRaisesRegex(ValueError, "独立目录"):
            prepare_nas(environment)

    def test_browse_and_callback_mapping_cannot_escape_mounts(self):
        target = self.runtime.download_directory / "目录"
        target.mkdir()
        self.assertEqual(self.runtime.map_download_path("/nas/downloads/目录"), str(target))
        self.assertEqual(self.runtime.browse(str(self.runtime.download_directory))["entries"][0]["name"], "目录")
        with self.assertRaises(ValueError):
            self.runtime.browse(str(self.root))
        with self.assertRaises(ValueError):
            self.runtime.map_download_path("/nas/downloads/../../outside")
        with self.assertRaises(ValueError):
            self.runtime.map_download_path("/nas/downloads-other/目录")

    def test_source_prefix_is_shared_by_browser_tasks_and_switches(self):
        root = self.runtime.download_directory
        (root / "测试 目录").mkdir()
        host = "/nas/downloads/测试 目录"
        destination = str(root / "测试 目录")
        self.assertEqual(self.runtime.browse(host)["path"], destination)
        windows = r"\\cutefn\Main\Baidu\测试 目录"
        for value, expected in (([host, windows], [destination, destination]), (host, destination)):
            data = {"target_paths": value, "disabled_target_paths": [host + "/关闭"],
                    "output_directory": host + "/结果", "quarantine_directory": host + "/隔离"}
            self.runtime.map_target_paths(data)
            self.assertEqual(data["target_paths"], expected)
            self.assertEqual(data["disabled_target_paths"], [str(root / "测试 目录" / "关闭")])
            self.assertEqual(data["output_directory"], str(root / "测试 目录" / "结果"))
            self.assertEqual(data["quarantine_directory"], str(root / "测试 目录" / "隔离"))
        one = {"target_path": host}
        self.runtime.map_target_paths(one)
        self.assertEqual(one["target_path"], destination)

    def test_disabled_stale_entry_can_be_kept_but_not_enabled(self):
        old = str(self.root / "此前挂载")
        data = {"target_paths": [str(self.runtime.download_directory), old], "disabled_target_paths": [old]}
        self.runtime.map_target_paths(data)
        self.assertEqual(data["target_paths"][1], old)
        self.assertEqual(data["disabled_target_paths"], [old])
        for key in ("target_path", "target_paths", "output_directory", "quarantine_directory"):
            for invalid in (old, "/nas/downloads-other", "/nas/downloads/../其他", "无效相对路径"):
                with self.subTest(field=key, path=invalid), self.assertRaises(ValueError):
                    self.runtime.map_target_paths({key: invalid})
        moved = replace(self.settings, target_paths=(Path(old),))
        with self.assertRaisesRegex(ValueError, "浏览添加"):
            self.runtime.validate_extraction(moved)
        self.runtime.validate_extraction(replace(moved, disabled_target_paths=(Path(old),)))
        # SSH 原生服务的工作范围仍由远端账号和目录选择决定。
        replace(self.runtime, native_identity="原生").validate_extraction(moved)

    def test_followed_directory_links_must_stay_in_an_available_mount(self):
        root = self.runtime.download_directory
        outside = self.root / "其他位置"
        outside.mkdir()
        (outside / "不能处理.zip").touch()
        (self.runtime.output_directory / "允许处理.zip").touch()
        try:
            (root / "外部目录").symlink_to(outside, target_is_directory=True)
            (root / "结果目录").symlink_to(self.runtime.output_directory, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("当前环境无法创建目录符号链接")
        scan = ArchiveScanner(self.runtime.check_scan_path).scan(root, (".zip",), follow_symlinks=True)
        self.assertEqual([p.name for p in scan.archives], ["允许处理.zip"])
        self.assertTrue(any("已挂载" in warning for warning in scan.warnings))
        self.assertTrue((outside / "不能处理.zip").exists())

    def test_cannot_resume_a_queue_saved_for_previous_container_mounts(self):
        controller = WebTaskController(self.settings, self.config, nas_runtime=self.runtime)
        stale = self.root / "原下载目录"
        stale.mkdir()
        archived = stale / "不允许启动.zip"
        archived.touch()
        controller.queue.add("old", {"target_paths": [str(stale)]})
        with self.assertRaisesRegex(ValueError, "已挂载"):
            controller.resume_queue("old")
        self.assertEqual(controller.queue.get("old")["state"], "queued")
        self.assertTrue(archived.exists())

    def test_host_mapping_keeps_the_link_identity_of_single_files(self):
        archive = self.runtime.download_directory / "原件.zip"
        archive.touch()
        link = self.runtime.download_directory / "链接.zip"
        try:
            link.symlink_to(archive)
        except (NotImplementedError, OSError):
            self.skipTest("当前环境无法创建文件链接")
        for method in (self.runtime.map_user_path, self.runtime.map_download_path):
            path = method("/nas/downloads/链接.zip")
            self.assertEqual(Path(path), link)
            self.assertEqual(ArchiveScanner().scan(Path(path), (".zip",), follow_symlinks=True).archives, ())

    def test_shared_path_mapping_preserves_the_mount_boundary(self):
        target = self.runtime.download_directory / "目录"
        target.mkdir()
        self.assertEqual(self.runtime.allowed_path(r"\\CUTEFN\MAIN\baidu\目录"), target)
        self.assertEqual(self.runtime.map_shared_path("//cutefn/Main/Baidu/目录"), str(target))
        self.assertEqual(self.runtime.map_shared_path(str(target)), str(target))
        for invalid in (r"\\cutefn\Main\Baidu-other\目录", r"\\other\Main\Baidu\目录",
                        r"\\cutefn\Main\Baidu\..\其他目录", r"\\cutefn\Main\Baidu\C:\目录"):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                self.runtime.map_shared_path(invalid)

    def test_shared_path_mapping_rejects_link_outside_download_directory(self):
        link = self.runtime.download_directory / "链接"
        try:
            link.symlink_to(self.runtime.output_directory, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("当前环境无法创建目录符号链接")
        with self.assertRaisesRegex(ValueError, "超出 NAS 下载目录"):
            self.runtime.map_shared_path(r"\\cutefn\Main\Baidu\链接")

    def test_download_sidecar_blocks_automatic_queue_until_removed(self):
        self.monitor.scan_now()
        archive = self.runtime.download_directory / "a.7z"
        archive.write_bytes(b"archive")
        marker = Path(str(archive) + ".aria2")
        marker.write_bytes(b"download state")
        self.monitor.scan_now()
        self.clock.advance(20)
        status = self.monitor.scan_now(allow_auto_extract=True)
        self.assertEqual(status["pending_count"], 0)
        self.assertFalse(self.started)
        self.assertIn("下载标记", status["candidates"][0]["message"])
        marker.unlink()
        self.monitor.scan_now()
        self.clock.advance(11)
        self.monitor.scan_now(allow_auto_extract=True)
        self.assertEqual(self.started, [(archive,)])

    def test_entire_volume_group_must_stabilize_and_have_no_middle_gap(self):
        self.monitor.scan_now()
        first = self.runtime.download_directory / "a.7z.001"
        last = self.runtime.download_directory / "a.7z.003"
        first.write_bytes(b"first")
        last.write_bytes(b"last")
        self.monitor.scan_now()
        self.clock.advance(11)
        self.monitor.scan_now(allow_auto_extract=True)
        self.assertFalse(self.started)
        (self.runtime.download_directory / "a.7z.002").write_bytes(b"middle")
        self.monitor.scan_now()
        self.clock.advance(9)
        last.write_bytes(b"last growing")
        self.monitor.scan_now(allow_auto_extract=True)
        self.assertFalse(self.started)
        self.clock.advance(11)
        self.monitor.scan_now(allow_auto_extract=True)
        self.assertEqual(self.started, [(first,)])

    def test_callback_can_register_baseline_file_and_deduplicates_after_deletion(self):
        archive = self.runtime.download_directory / "a.7z"
        archive.write_bytes(b"existing")
        self.monitor.scan_now()
        payload = {"path": str(archive), "source": "测试下载器", "download_id": "one"}
        self.assertEqual(self.monitor.notify_download_complete(payload)["accepted"], 1)
        self.assertEqual(self.monitor.notify_download_complete(payload)["accepted"], 0)
        self.clock.advance(11)
        self.monitor.scan_now(allow_auto_extract=True)
        self.assertEqual(len(self.started), 1)
        archive.unlink()
        self.assertTrue(self.monitor.notify_download_complete(payload)["already_received"])

    def test_callback_does_not_override_ignore_or_accept_outside_directory(self):
        self.monitor.scan_now()
        archive = self.runtime.download_directory / "a.7z"
        archive.write_bytes(b"test")
        self.monitor.scan_now()
        self.clock.advance(11)
        status = self.monitor.scan_now()
        self.monitor.ignore({"item_ids": [status["candidates"][0]["id"]]})
        self.assertEqual(self.monitor.notify_download_complete({"path": str(archive)})["accepted"], 0)
        with self.assertRaises(FolderMonitorError):
            self.monitor.notify_download_complete({"path": str(self.root)})

    def test_manual_processing_rechecks_changed_volumes(self):
        self.monitor.scan_now()
        first = self.runtime.download_directory / "a.7z.001"
        second = self.runtime.download_directory / "a.7z.002"
        first.write_bytes(b"first")
        second.write_bytes(b"second")
        self.monitor.scan_now()
        self.clock.advance(11)
        status = self.monitor.scan_now()
        second.write_bytes(b"new version")
        result = self.monitor.process({"item_ids": [status["candidates"][0]["id"]]})
        self.assertFalse(result["process_result"]["started"])

    def test_http_hook_is_scoped_and_does_not_open_native_picker(self):
        server = create_web_server(self.settings, self.config, folder_monitor_start_worker=False, nas_runtime=self.runtime)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_address[1])
        archive = self.runtime.download_directory / "a.7z"
        archive.write_bytes(b"test")
        def request(path, payload=None, key="", origin=""):
            headers = {"Content-Type": "application/json", "X-Tool-Download-Key": key}
            if origin:
                headers["Origin"] = origin
            body = json.dumps(payload).encode() if payload is not None else None
            try:
                response = urllib.request.urlopen(urllib.request.Request(base + path, data=body, headers=headers), timeout=5)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return response.status, json.load(response)
        try:
            self.assertEqual(request("/api/health")[0], 200)
            self.assertEqual(request("/api/nas")[0], 403)
            payload = {"path": "/nas/downloads/a.7z", "source": "测试", "download_id": "one"}
            self.assertEqual(request("/api/downloads/completed", payload, "wrong")[0], 403)
            # 提前拒绝时也必须返回完整的 JSON 错误，尤其是 Windows 请求体尚未读完的情况。
            for origin in ("http://other.invalid", "http://[invalid"):
                code, reply = request("/api/downloads/completed", payload, self.runtime.download_key, origin)
                self.assertEqual(code, 403)
                self.assertIn("来源", reply["error"])
            self.assertEqual(request("/api/downloads/completed", payload, self.runtime.download_key)[1]["accepted"], 1)
            self.assertEqual(request("/api/config", key=self.runtime.download_key)[0], 403)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == "__main__":
    unittest.main()

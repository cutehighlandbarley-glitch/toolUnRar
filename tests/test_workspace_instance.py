"""并发启动工作台时保护运行中的任务、操作历史和服务所有权。"""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tool_unrar.config import load_settings, save_settings, settings_from_mapping
from tool_unrar.desktop import DesktopInstance, DesktopService, LOCAL_OPENER
from tool_unrar.process_utils import background_process_options
from tool_unrar.web_app import WorkspaceInUse, create_web_server, launch_web_ui
from tool_unrar.workspace_instance import WorkspaceInstance


ROOT = Path(__file__).resolve().parents[1]


class WorkspaceInstanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.config = self.root / "config.json"
        self.settings = settings_from_mapping({"target_paths": []}, self.root)
        self.settings.password_file.touch()
        save_settings(self.settings, self.config)

    def start(self):
        service = DesktopService(self.config)
        self.addCleanup(service.close)
        return service, service.start()

    def test_launcher_in_another_process_reuses_server_and_leaves_task_running(self):
        service, url = self.start()
        controller = service.server.controller
        controller.queue.add("in-progress", {"target_paths": []})
        controller.queue.state("in-progress", "running")
        controller._history.start_run("in-progress", (self.root,))
        process = subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "toolUnRarLauncher.py"),
             "--web", "--no-browser", "--config", str(self.config)], cwd=self.root,
            capture_output=True, timeout=20, encoding="utf-8", **background_process_options(),
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn(url, process.stdout)
        self.assertEqual(controller.queue.get("in-progress")["state"], "running")
        self.assertEqual(controller._history.page("runs", limit=1)["runs"][0]["status"], "running")
        with self.assertRaises(WorkspaceInUse):
            create_web_server(self.settings, self.config, port=0, folder_monitor_start_worker=False)
        self.assertEqual(controller.queue.get("in-progress")["state"], "running")

    def test_reopening_attached_desktop_activates_the_window_owner(self):
        owner = DesktopInstance(self.root / "desktop.instance")
        self.addCleanup(owner.close)
        self.assertTrue(owner.acquire())
        owner.publish("http://127.0.0.1:43210/", attached=True)
        second = DesktopInstance(owner.path)
        self.assertFalse(second.acquire())
        with patch.object(second, "_activate_attached", return_value=True) as focus:
            self.assertTrue(second.activate_existing())
        focus.assert_called_once_with(os.getpid())

    def test_shutdown_failure_still_closes_other_services_and_releases_directory(self):
        service, _ = self.start()
        server = service.server
        close_monitor = server.folder_monitor.close

        def fail_after_closing():
            close_monitor()
            raise OSError("监控停止失败")

        with patch.object(server.folder_monitor, "close", side_effect=fail_after_closing), \
                patch.object(server.netdisk_controller, "cancel_current") as stop_transfer:
            with self.assertRaisesRegex(OSError, "监控停止失败"):
                service.close()
            stop_transfer.assert_called_once()
        self.assertEqual(server.socket.fileno(), -1)
        replacement, _ = self.start()
        self.assertIsNotNone(replacement.server)

    def test_attached_window_can_close_without_stopping_original_service(self):
        primary, url = self.start()
        attached, second_url = self.start()
        self.assertEqual(url, second_url)
        self.assertIsNone(attached.server)
        attached.close()
        with LOCAL_OPENER.open(url + "api/health", timeout=3) as health:
            self.assertEqual(json.load(health)["instance"], primary.server.instance.identity)
        primary.close()
        new, _ = self.start()
        self.assertIsNotNone(new.server)

    def test_browser_opens_only_a_verified_instance_for_the_same_config(self):
        primary, url = self.start()
        other_name = self.root / "其他配置.json"
        with patch("tool_unrar.web_app.webbrowser.open") as browser, redirect_stdout(io.StringIO()):
            launch_web_ui(self.settings, self.config)
            browser.assert_called_once_with(url, new=2)
            with self.assertRaises(WorkspaceInUse):
                launch_web_ui(self.settings, other_name)
            self.assertFalse(other_name.exists())
            metadata = primary.server.instance.read()
            metadata["instance"] = "0" * 32
            self.assertEqual(primary.server.instance._probe(metadata, 1.0), "")
            primary.server.instance.publish(primary.server.server_port, local=False)
            with self.assertRaises(WorkspaceInUse):
                launch_web_ui(self.settings, self.config)
            self.assertEqual(browser.call_count, 1)

    def test_different_directories_remain_independent(self):
        first, url = self.start()
        other = self.root / "其他数据/config.json"
        other.parent.mkdir()
        save_settings(settings_from_mapping({}, other.parent), other)
        second = DesktopService(other)
        self.addCleanup(second.close)
        self.assertNotEqual(second.start(), url)
        self.assertNotEqual(first.server.session_token, second.server.session_token)

    def test_early_initialization_failure_releases_the_directory(self):
        with patch("tool_unrar.web_app.ExtractionHistory", side_effect=RuntimeError("模拟初始化失败")):
            with self.assertRaisesRegex(RuntimeError, "模拟初始化失败"):
                create_web_server(load_settings(self.config), self.config)
        with create_web_server(self.settings, self.config, folder_monitor_start_worker=False) as server:
            self.assertGreater(server.server_port, 0)

    def test_stale_metadata_does_not_prevent_restarting(self):
        instance = WorkspaceInstance(self.config)
        instance.path.write_bytes(b' {"port":1,"local":true}')
        self.assertTrue(instance.acquire())
        self.addCleanup(instance.close)
        instance.publish(1234, local=True)
        self.assertNotIn("token", instance.read())
        self.assertNotIn("password", instance.read())
        self.assertEqual(instance.read()["port"], 1234)

    def test_state_file_cannot_overwrite_an_unrelated_hard_link(self):
        instance = WorkspaceInstance(self.config)
        try:
            os.link(self.config, instance.path)
        except OSError:
            self.skipTest("本机临时目录不支持硬链接")
        original = self.config.read_bytes()
        with self.assertRaises(OSError):
            instance.acquire()
        self.assertEqual(self.config.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()

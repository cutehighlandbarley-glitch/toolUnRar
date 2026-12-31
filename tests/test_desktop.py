"""验证桌面单实例、服务释放、端口冲突和本地窗口状态。"""

from __future__ import annotations

import json
import os
import socket
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.request import Request

from tool_unrar.config import load_settings, save_settings
from tool_unrar.desktop import (
    LOCAL_OPENER,
    DesktopInstance,
    DesktopPathPicker,
    DesktopService,
    DesktopState,
    DESKTOP_ICON,
)
from tool_unrar.models import AppSettings
from tool_unrar.web_app import WebAppError, create_web_server


class DesktopTests(unittest.TestCase):
    """在临时目录验证桌面宿主，不触碰真实配置或业务数据。"""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.config = self.root / "config.json"
        password_file = self.root / "passwords.txt"
        password_file.write_text("桌面测试密码\n", encoding="utf-8")
        save_settings(
            AppSettings(target_path=None, extensions=(".7z",), password_file=password_file),
            self.config,
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_instance_lock_can_be_released_and_reacquired(self) -> None:
        first = DesktopInstance(self.root / "desktop.instance")
        second = DesktopInstance(first.path)
        try:
            self.assertTrue(first.acquire())
            first.publish("http://127.0.0.1:12345/")
            self.assertFalse(second.acquire())
            first.close()
            self.assertTrue(second.acquire())
        finally:
            first.close()
            second.close()

    def test_application_icon_contains_all_windows_scale_sizes(self) -> None:
        """验证九种清晰图标尺寸和文件格式，不依赖系统图标缓存。"""

        content = DESKTOP_ICON.read_bytes()
        reserved, image_type, count = struct.unpack_from("<HHH", content)
        self.assertEqual((reserved, image_type, count), (0, 1, 9))
        sizes = []
        for index in range(count):
            width, height, _, _, planes, bits, length, offset = struct.unpack_from(
                "<BBBBHHII", content, 6 + index * 16,
            )
            self.assertEqual(width, height)
            self.assertEqual((planes, bits), (1, 32))
            self.assertLessEqual(offset + length, len(content))
            self.assertEqual(content[offset:offset + 8], b"\x89PNG\r\n\x1a\n")
            sizes.append(width or 256)
        self.assertEqual(sizes, [16, 20, 24, 32, 40, 48, 64, 128, 256])

    def test_icon_assets_are_served_with_correct_image_types(self) -> None:
        """网页标志、浏览器标签和桌面图标都从本机静态资源读取。"""

        service = DesktopService(self.config)
        try:
            url = service.start()
            for suffix, content_type in (
                ("svg", "image/svg+xml"), ("ico", "image/vnd.microsoft.icon"), ("png", "image/png"),
            ):
                with self.subTest(suffix=suffix):
                    with LOCAL_OPENER.open(url + "app-icon." + suffix, timeout=5) as response:
                        self.assertEqual(response.headers.get_content_type(), content_type)
                        self.assertGreater(len(response.read()), 100)
        finally:
            service.close()

    def test_saved_window_state_survives_restart_and_corruption(self) -> None:
        path = self.root / "desktop_state.json"
        state = DesktopState(path)
        state.save(width=1120, height=760, maximized=True, port=18000)
        reloaded = DesktopState(path)
        self.assertEqual(reloaded.window_options(), {"width": 1120, "height": 760, "maximized": True})
        self.assertEqual(reloaded.port, 18000)
        path.write_text('{"width": "无效", "height": -10, "port": true}', encoding="utf-8")
        invalid = DesktopState(path)
        self.assertEqual(invalid.port, 0)
        self.assertEqual(invalid.window_options()["height"], 600)
        path.write_text("{", encoding="utf-8")
        self.assertEqual(DesktopState(path).window_options()["width"], 1280)

    def test_service_authorizes_page_session_and_closes_listening_socket(self) -> None:
        service = DesktopService(self.config)
        try:
            url = service.start()
            port = service.server.server_address[1]
            with LOCAL_OPENER.open(url + "?desktop=1", timeout=5) as response:
                self.assertIn("文件处理工作台", response.read().decode("utf-8"))
                cookie = response.headers["Set-Cookie"].split(";")[0]
            request = Request(url + "api/password-book", headers={"Cookie": cookie})
            with LOCAL_OPENER.open(request, timeout=5) as response:
                self.assertEqual(json.load(response)["content"], "桌面测试密码\n")
        finally:
            service.close()
        self.assertFalse(service.thread.is_alive())
        with socket.socket() as probe:
            # 与实际服务采用相同的端口复用策略，避免把 Linux 上已关闭连接的等待期误判成仍在监听。
            if os.name != "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
            probe.listen()
        service.close()

    def test_busy_saved_port_falls_back_without_reusing_other_service(self) -> None:
        with socket.socket() as occupied:
            # 模拟旧版网页服务已启用地址复用，同时覆盖自动端口和指定端口。
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            port = occupied.getsockname()[1]
            with self.assertRaisesRegex(WebAppError, f"端口 {port} 无法独占监听"):
                create_web_server(load_settings(self.config), self.config, port=port, folder_monitor_start_worker=False)
            service = DesktopService(self.config, port)
            try:
                service.start()
                self.assertNotEqual(service.server.server_address[1], port)
            finally:
                service.close()

    def test_second_instance_activates_existing_desktop(self) -> None:
        service = DesktopService(self.config)
        owner = DesktopInstance(self.root / "desktop.instance")
        try:
            url = service.start()
            callback = Mock()
            service.server.desktop_activate = callback
            self.assertTrue(owner.acquire())
            owner.publish(url)
            second = DesktopInstance(owner.path)
            self.assertFalse(second.acquire())
            self.assertTrue(second.activate_existing())
            callback.assert_called_once()
        finally:
            owner.close()
            service.close()

    def test_native_dialog_cancellation_and_multiple_selection(self) -> None:
        window = Mock()
        webview = SimpleNamespace(FileDialog=SimpleNamespace(OPEN="文件", FOLDER="文件夹"))
        picker = DesktopPathPicker(window, webview, self.root)
        window.create_file_dialog.return_value = None
        self.assertEqual(picker.choose("target"), "")
        window.create_file_dialog.return_value = (str(self.root / "甲.txt"), str(self.root / "乙.txt"))
        self.assertEqual(len(picker.choose_files()), 2)
        self.assertTrue(window.create_file_dialog.call_args.kwargs["allow_multiple"])


if __name__ == "__main__":
    unittest.main()

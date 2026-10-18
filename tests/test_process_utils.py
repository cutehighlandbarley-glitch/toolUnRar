"""验证后台子进程隐藏窗口，以及普通输出和 OAuth 标准输入保持正常。"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tool_unrar.netdisk import _default_input_runner, _default_runner
from tool_unrar.process_utils import background_process_options


class BackgroundProcessTests(unittest.TestCase):
    def test_windows_uses_no_console_and_hidden_startup_window(self) -> None:
        simulated_process = SimpleNamespace(
            STARTUPINFO=lambda: SimpleNamespace(dwFlags=4, wShowWindow=1),
            STARTF_USESHOWWINDOW=1,
            SW_HIDE=0,
            CREATE_NO_WINDOW=0x08000000,
        )
        with patch("tool_unrar.process_utils.sys", SimpleNamespace(platform="win32")), patch(
            "tool_unrar.process_utils.subprocess", simulated_process,
        ):
            options = background_process_options()
        self.assertEqual(options["creationflags"], 0x08000000)
        self.assertEqual(options["startupinfo"].dwFlags, 5)
        self.assertEqual(options["startupinfo"].wShowWindow, 0)

    def test_non_windows_does_not_receive_windows_only_options(self) -> None:
        with patch("tool_unrar.process_utils.sys", SimpleNamespace(platform="linux")):
            self.assertEqual(background_process_options(), {})

    def test_connector_commands_and_oauth_input_use_hidden_options(self) -> None:
        hidden_options = {"creationflags": 0x08000000}
        result = subprocess.CompletedProcess(["测试连接器"], 0, "中文输出".encode("utf-8"), b"")
        with patch("tool_unrar.netdisk.background_process_options", return_value=hidden_options), patch(
            "tool_unrar.netdisk.subprocess.run", return_value=result,
        ) as runner:
            plain = _default_runner(["测试连接器", "whoami"], 15)
            authorized = _default_input_runner(["测试连接器", "login"], "测试授权码\n", 60)
        self.assertEqual(plain.stdout, "中文输出")
        self.assertEqual(authorized.stdout, "中文输出")
        for call in runner.call_args_list:
            self.assertEqual(call.kwargs["creationflags"], hidden_options["creationflags"])
            self.assertFalse(call.kwargs["check"])
        self.assertEqual(runner.call_args_list[0].kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(runner.call_args_list[1].kwargs["input"], "测试授权码\n".encode("utf-8"))

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 存在控制台窗口")
    def test_real_windows_child_has_no_console_window(self) -> None:
        result = subprocess.run(
            [sys.executable, "-c", "import ctypes, json; print(json.dumps({'console': ctypes.windll.kernel32.GetConsoleWindow()}))"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
            **background_process_options(),
        )
        self.assertEqual(json.loads(result.stdout)["console"], 0)


if __name__ == "__main__":
    unittest.main()

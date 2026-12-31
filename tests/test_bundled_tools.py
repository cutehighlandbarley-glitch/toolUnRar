"""验证随附工具的来源摘要、平台选择以及发往 SSH 工作台的授权文件。"""

import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tool_unrar.backend import BackendNotFoundError, SevenZipBackend
from tool_unrar.ssh_native import workspace_bundle


ROOT = Path(__file__).resolve().parents[1]


class BundledToolsTests(unittest.TestCase):
    def test_original_binaries_and_licenses(self):
        names = set()
        for entry in (ROOT / "tool_unrar/licenses/7-Zip.sha256").read_text(encoding="ascii").splitlines():
            expected, name = entry.split("  ")
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), expected, name)
            names.add(name)
        self.assertTrue({"7z.exe", "7z.dll", "7zz", "7zzs"}.issubset(names))

    def test_ssh_includes_notice_with_executable(self):
        with zipfile.ZipFile(io.BytesIO(workspace_bundle(True))) as bundle:
            for name in ("7zzs", "tool_unrar/licenses/7-Zip-linux.txt", "tool_unrar/licenses/LGPL-2.1.txt"):
                self.assertEqual(bundle.read(name), (ROOT / name).read_bytes())
            self.assertNotIn("7z.exe", bundle.namelist())

    @patch("tool_unrar.backend.platform.machine", return_value="aarch64")
    @patch("tool_unrar.backend.platform.system", return_value="Linux")
    @patch("tool_unrar.backend.os.access", return_value=True)
    def test_linux_arm_uses_system_wrapper(self, *_):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "7z"
            script.write_bytes(b"#!/bin/sh\nexit 0\n")
            with patch("tool_unrar.backend.shutil.which", return_value=str(script)):
                self.assertEqual(SevenZipBackend.discover(application_directory=ROOT).executable, script.resolve())
            with patch("tool_unrar.backend.shutil.which", return_value=None):
                with self.assertRaisesRegex(BackendNotFoundError, "架构不匹配"):
                    SevenZipBackend.discover(application_directory=ROOT)

    @patch("tool_unrar.backend.platform.machine", return_value="x86_64")
    def test_linux_elf_not_executed_on_macos(self, _):
        self.assertFalse(SevenZipBackend._compatible_executable(ROOT / "7zz", "Darwin"))
        self.assertTrue(SevenZipBackend._compatible_executable(ROOT / "7zzs", "Linux"))

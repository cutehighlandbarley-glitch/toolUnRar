"""Windows 启动器参数和首次配置释放测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from toolUnRarLauncher import ensure_initial_files, launcher_arguments


class LauncherTests(unittest.TestCase):
    """验证启动器默认行为和用户文件保护。"""

    def test_default_arguments_start_web_service(self) -> None:
        self.assertEqual(
            launcher_arguments(()),
            ["--web", "--port", "8765"],
        )
        self.assertEqual(launcher_arguments(("--version",)), ["--version"])

    def test_initial_files_are_created_without_overwriting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            destination = root / "destination"
            source.mkdir()
            destination.mkdir()
            (source / "config.json").write_text("new", encoding="utf-8")
            (source / "passwords.txt").write_text("secret", encoding="utf-8")
            (source / "cleanup_rules.json").write_text("rules", encoding="utf-8")
            (destination / "config.json").write_text("saved", encoding="utf-8")

            with patch(
                "toolUnRarLauncher.bundled_defaults_directory",
                return_value=source,
            ), patch(
                "toolUnRarLauncher.application_directory",
                return_value=destination,
            ):
                ensure_initial_files()

            self.assertEqual(
                (destination / "config.json").read_text(encoding="utf-8"),
                "saved",
            )
            self.assertEqual(
                (destination / "passwords.txt").read_text(encoding="utf-8"),
                "secret",
            )
            self.assertEqual(
                (destination / "cleanup_rules.json").read_text(encoding="utf-8"),
                "rules",
            )


if __name__ == "__main__":
    unittest.main()

"""解压各入口不得把工作台数据当成压缩包或清理对象。"""

from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from tool_unrar.archive_preview import preview_archives
from tool_unrar.backend import SevenZipBackend
from tool_unrar.cli import _run_cli
from tool_unrar.config import ConfigError
from tool_unrar.folder_monitor import FolderMonitorRepository, FolderMonitorService
from tool_unrar.managed_paths import cli_paths, scan_exclusions
from tool_unrar.models import AppSettings, CancellationToken
from tool_unrar.passwords import PasswordBook
from tool_unrar.scan_cache import ScanCache
from tool_unrar.service import BatchExtractionService
from tool_unrar.settings_file import SettingsFile


class ManagedPathsTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name).resolve()
        self.config = self.root / "config.json"
        self.passwords = self.root / "passwords.txt"
        self.passwords.touch()
        self.settings = AppSettings(target_path=self.root, password_file=self.passwords, extensions=(".zip",),
                                    output_directory=self.root / "解压结果", delete_after_success=True)
        self.ordinary = self.archive("backups-用户/普通.zip")
        self.protected = [self.archive("backups/配置备份.zip"), self.archive("junk_files/已隔离.zip")]
        self.book = PasswordBook.from_text("", include_no_password=True)

    def archive(self, name):
        result = self.root / name
        result.parent.mkdir(exist_ok=True)
        with ZipFile(result, "w") as package:
            package.writestr("示例.txt", "内容")
        return result

    def test_cache_preview_and_final_extraction_agree_on_quarantine(self):
        custom = self.archive("其他目录/后改的隔离位置.zip")
        cache = ScanCache(self.root / "缓存.sqlite3")
        backend = SevenZipBackend.discover()
        initial = BatchExtractionService(backend, config_path=self.config, scan_cache=cache)
        self.assertEqual(set(initial.scan(self.settings).archives), {custom, self.ordinary})
        SettingsFile(self.config).section("junk").write({"quarantine_directory": "其他目录"})
        protected = cli_paths(self.config, self.passwords)
        preview = preview_archives(self.settings, CancellationToken(), protected)
        self.assertEqual([row["path"] for row in preview["items"]], [str(self.ordinary)])
        service = BatchExtractionService(backend, config_path=self.config, scan_cache=cache,
                                         protected_output_paths=protected)
        for _ in range(2):
            self.assertEqual(service.scan(self.settings).archives, (self.ordinary,))
        report = service.run(self.settings, self.book)
        self.assertEqual((report.total, report.succeeded), (1, 1))
        self.assertFalse(self.ordinary.exists())
        self.assertTrue(all(item.exists() for item in (*self.protected, custom)))
        self.assertEqual(self.settings.disabled_target_paths, ())

    def test_resume_cannot_bypass_current_exclusions(self):
        service = BatchExtractionService(SevenZipBackend.discover(), config_path=self.config)
        pending = [*self.protected, self.ordinary]
        report = service.run(self.settings, self.book, initial_queue=[(item, 0) for item in pending])
        self.assertEqual((report.total, report.succeeded), (1, 1))
        self.assertTrue(all(item.exists() for item in self.protected))
        self.assertFalse(self.ordinary.exists())

    def test_command_line_protects_its_backups_and_selected_quarantine(self):
        custom = self.archive("自定义/隔离样本.zip")
        SettingsFile(self.config).section("junk").write({"quarantine_directory": str(custom.parent)})
        before = self.config.read_bytes()
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(_run_cli(self.settings, False, True, self.config), 0)
        self.assertIn("找到 1 个压缩包", output.getvalue())
        self.assertIn(self.ordinary.name, output.getvalue())
        self.assertEqual(before, self.config.read_bytes())
        self.assertFalse(self.settings.output_directory.exists())
        with redirect_stdout(StringIO()):
            self.assertEqual(_run_cli(self.settings, False, False, self.config), 0)
        self.assertFalse(self.ordinary.exists())
        self.assertTrue(all(item.exists() for item in (*self.protected, custom)))

    def test_monitor_respects_latest_protection_without_restarting(self):
        managed = [item.parent for item in self.protected]
        monitor = FolderMonitorService(
            FolderMonitorRepository(self.root / "监控.sqlite3"), settings_provider=lambda: self.settings,
            start_archives=lambda items: self.fail("基线不应执行解压"), start_worker=False,
            managed_provider=lambda: tuple(managed),
        )
        self.addCleanup(monitor.close)
        self.assertEqual(monitor.scan_now()["baseline_count"], 1)
        custom = self.archive("新隔离位置/不应被监控.zip")
        managed.append(custom.parent)
        self.assertEqual(monitor.scan_now()["observing_count"], 0)
        self.archive("新文件/正常.zip")
        self.assertEqual(monitor.scan_now()["observing_count"], 1)

    def test_individual_path_inside_managed_folder_is_also_excluded(self):
        service = BatchExtractionService(SevenZipBackend.discover(), config_path=self.config)
        for archive in self.protected:
            self.assertFalse(service.scan(replace(self.settings, target_path=archive)).archives)
        # 同名开头的普通文件夹不受影响，无关目录也不会进入路径比较。
        self.assertFalse(scan_exclusions([self.ordinary], [], [self.protected[0].parent], False))

    def test_invalid_quarantine_configuration_cannot_silently_enable_scanning(self):
        SettingsFile(self.config).section("junk").write({"quarantine_directory": ["无效"]})
        with self.assertRaises(ConfigError):
            cli_paths(self.config, self.passwords)


if __name__ == "__main__":
    unittest.main()

"""只读解压预览的路径一致性、取消和大目录边界。"""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from tool_unrar.archive_preview import PREVIEW_LIMIT, preview_archives
from tool_unrar.config import ConfigError
from tool_unrar.models import AppSettings, CancellationToken
from tool_unrar.progress import OperationProgress
from tool_unrar.service import scan_configured_targets


class ArchivePreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.target = self.root / "待处理"
        self.target.mkdir()
        self.settings = AppSettings(target_path=self.target, extensions=(".7z", ".zip", ".rar"),
                                    password_file=self.root / "不需要读取密码本.txt",
                                    output_directory=self.root / "新目录")
        self.cancel = CancellationToken()

    def test_scan_and_preview_agree_without_archive_tool_or_password_file(self):
        folder = self.target / "部分"
        folder.mkdir()
        disabled = self.target / "关闭"
        disabled.mkdir()
        (disabled / "不应显示.zip").touch()
        (folder / "不参与.7z").touch()
        (folder / "片段.part01.rar").touch()
        (folder / "片段.part02.rar").touch()
        (folder / "无后缀").write_bytes(b"PK\x03\x04" + b"\x00" * 40)
        settings = replace(self.settings, include_extensionless_files=True, excluded_extensions=(".7z",),
                           target_paths=(self.target, folder), disabled_target_paths=(disabled,))
        result = preview_archives(settings, self.cancel)
        expected = scan_configured_targets(settings)
        self.assertEqual([row["path"] for row in result["items"]], [str(p) for p in expected.archives])
        self.assertEqual(result["total_count"], 2)
        self.assertEqual({Path(row["output_directory"]).name for row in result["items"]}, {"片段", "无后缀_extracted"})
        self.assertTrue(all(row["status"] == "new" for row in result["items"]))
        self.assertEqual(list(self.root.iterdir()), [self.target])
        self.assertEqual(len(list(folder.iterdir())), 4)

    def test_preview_reports_existing_and_blocked_outputs_without_changes(self):
        for name in ["一", "二", "三"]:
            (self.target / (name + ".zip")).touch()
        (self.settings.output_directory / "一").mkdir(parents=True)
        (self.settings.output_directory / "二").write_bytes(b"keep")
        result = preview_archives(self.settings, self.cancel)
        by_name = {Path(row["path"]).stem: row["status"] for row in result["items"]}
        self.assertEqual(by_name, {"一": "existing", "二": "blocked", "三": "new"})
        self.assertEqual((self.settings.output_directory / "二").read_bytes(), b"keep")
        self.assertFalse((self.settings.output_directory / "三").exists())

    def test_preview_caps_only_details_not_total(self):
        for index in range(PREVIEW_LIMIT + 5):
            (self.target / f"{index:04}.zip").touch()
        result = preview_archives(self.settings, self.cancel)
        self.assertEqual(result["total_count"], PREVIEW_LIMIT + 5)
        self.assertEqual(len(result["items"]), PREVIEW_LIMIT)
        self.assertTrue(result["limited"])
        self.assertTrue(result["delete_after_success"])

    def test_invalid_or_disabled_inputs_do_not_scan(self):
        with self.assertRaises(ConfigError):
            preview_archives(replace(self.settings, disabled_target_paths=(self.target,)), self.cancel)
        with self.assertRaises(ConfigError):
            preview_archives(replace(self.settings, target_path=self.root / "不存在"), self.cancel)

    def test_cancel_is_scoped_and_progress_snapshot_does_not_contain_callback(self):
        store = OperationProgress()
        action, identity = "/api/extract/preview", "a" * 32
        context = store.begin(identity, action, cancel=self.cancel.cancel)
        self.addCleanup(store.reset, context)
        self.assertNotIn("_cancel", store.snapshot(identity))
        self.assertFalse(store.request_stop(identity, "/api/local-tools/apply"))
        self.assertFalse(store.request_stop("b" * 32, action))
        self.assertFalse(self.cancel.is_cancelled)
        self.assertTrue(store.request_stop(identity, action))
        result = preview_archives(self.settings, self.cancel)
        self.assertTrue(result["cancelled"])
        store.finish(identity, 200, result)
        self.assertFalse(store.request_stop(identity, action))
        self.assertTrue(store.snapshot(identity)["result"]["cancelled"])


if __name__ == "__main__":
    unittest.main()

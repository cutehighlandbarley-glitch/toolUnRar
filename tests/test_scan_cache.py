"""验证目录扫描缓存与扫描历史：无变更跳过、变更后自动重扫、重启后持久复用。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tool_unrar.models import AppSettings, CancellationToken
from tool_unrar.scan_cache import ScanCache, compute_tree_fingerprint
from tool_unrar.scanner import ArchiveScanProgress, ArchiveScanner
from tool_unrar.service import scan_configured_targets


class CountingScanner(ArchiveScanner):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def scan(self, *args, **kwargs):
        self.calls += 1
        return super().scan(*args, **kwargs)


class ScanCacheTests(unittest.TestCase):
    def test_unchanged_directory_skips_rescan_and_records_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "downloads"
            nested = target / "sub"
            nested.mkdir(parents=True)
            archive = nested / "demo.zip"
            archive.write_bytes(b"PK\x03\x04dummy")

            cache = ScanCache(root / "scan_history.sqlite3")
            scanner = CountingScanner()
            settings = AppSettings(
                target_path=target,
                target_paths=(target,),
                extensions=(".zip", ".rar", ".7z"),
                password_file=root / "passwords.txt",
            )

            first = scan_configured_targets(settings, scanner=scanner, scan_cache=cache)
            self.assertFalse(first.cached)
            self.assertEqual(scanner.calls, 1)
            self.assertEqual(len(first.archives), 1)

            # 无变更再次扫描：直接复用，不再调用底层扫描器
            second = scan_configured_targets(settings, scanner=scanner, scan_cache=cache)
            self.assertTrue(second.cached)
            self.assertEqual(scanner.calls, 1)
            self.assertEqual(second.archives, first.archives)

            # 模拟服务重启：新 ScanCache 实例读取同一 SQLite 仍命中缓存
            reloaded = ScanCache(root / "scan_history.sqlite3")
            third = scan_configured_targets(settings, scanner=scanner, scan_cache=reloaded)
            self.assertTrue(third.cached)
            self.assertEqual(scanner.calls, 1)

            history = reloaded.recent_history(limit=10, kind="extract")
            self.assertEqual(len(history), 3)
            self.assertEqual(sum(1 for item in history if item["cached"]), 2)

            # 目录内新增文件后：指纹变化，自动触发重新扫描
            (nested / "added.rar").write_bytes(b"Rar!\x1a\x07\x00dummy")
            fourth = scan_configured_targets(settings, scanner=scanner, scan_cache=reloaded)
            self.assertFalse(fourth.cached)
            self.assertEqual(scanner.calls, 2)
            self.assertEqual(len(fourth.archives), 2)

    def test_stop_during_metadata_check_does_not_scan_or_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "测试"
            target.mkdir()
            token = CancellationToken()
            cache = ScanCache(root / "history.db")
            scanner = CountingScanner()
            settings = AppSettings(target_path=target, extensions=(".zip",), password_file=root / "passwords.txt")
            events = []

            def stop(update):
                events.append(update)
                token.cancel()

            result = scan_configured_targets(
                settings, scanner, token, ArchiveScanProgress(stop, "扫描压缩包"), cache,
            )
            self.assertTrue(result.cancelled)
            self.assertEqual(scanner.calls, 0)
            self.assertEqual(events[0].stage, "正在检查目录变化")
            self.assertEqual(cache.recent_history(), [])

    def test_nested_folder_stays_tracked_after_sibling_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "测试"
            nested = target / "甲" / "内层"
            nested.mkdir(parents=True)
            cache = ScanCache(root / "history.db")
            settings = AppSettings(target_path=target, extensions=(".zip",), password_file=root / "passwords.txt")
            scan_configured_targets(settings, scan_cache=cache)
            (target / "乙").mkdir()
            second = scan_configured_targets(settings, scan_cache=cache)
            self.assertIn(target / "甲", second.skipped_dirs)
            new = nested / "新增.zip"
            new.touch()
            self.assertEqual(scan_configured_targets(settings, scan_cache=cache).archives, (new,))

    def test_options_change_and_disabled_paths_invalidate_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "data"
            ignored = target / "ignored"
            ignored.mkdir(parents=True)
            (target / "a.txt").write_text("hello", encoding="utf-8")
            (ignored / "b.txt").write_text("world", encoding="utf-8")

            fp_all, _, ok1 = compute_tree_fingerprint([target])
            fp_excluded, _, ok2 = compute_tree_fingerprint([target], disabled_paths=[ignored])
            self.assertTrue(ok1 and ok2)
            self.assertNotEqual(fp_all, fp_excluded)

            # 修改被排除目录中的文件不应影响排除后的指纹
            (ignored / "c.txt").write_text("new", encoding="utf-8")
            fp_excluded_after, _, ok3 = compute_tree_fingerprint([target], disabled_paths=[ignored])
            self.assertTrue(ok3)
            self.assertEqual(fp_excluded, fp_excluded_after)

            # 选项变化时缓存不会误命中
            fp_current, _, ok4 = compute_tree_fingerprint([target])
            self.assertTrue(ok4)
            cache = ScanCache(root / "scan_history.sqlite3")
            cache.store("cleanup", [target], {"mode": "a"}, fp_current, 4, {"total_count": 0})
            hit_same, _, _, _ = cache.lookup("cleanup", [target], {"mode": "a"})
            hit_diff, _, _, _ = cache.lookup("cleanup", [target], {"mode": "b"})
            self.assertIsNotNone(hit_same)
            self.assertIsNone(hit_diff)

    def test_cancelled_scan_caches_completed_subtrees_and_skips_unchanged_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "library"
            clean_a = target / "01_clean_photos"
            clean_b = target / "02_more_photos"
            dir_c = target / "03_pending"
            (clean_a / "nested").mkdir(parents=True)
            clean_b.mkdir(parents=True)
            dir_c.mkdir(parents=True)
            (clean_a / "nested" / "img.jpg").write_bytes(b"jpg")
            (clean_b / "video.mp4").write_bytes(b"mp4")
            (dir_c / "pack.zip").write_bytes(b"PK\x03\x04dummy")

            cache = ScanCache(root / "scan_history.sqlite3")
            settings = AppSettings(
                target_path=target,
                target_paths=(target,),
                extensions=(".zip", ".rar", ".7z"),
                password_file=root / "passwords.txt",
            )

            # 模拟扫描到 03_pending 时用户点击“停止”
            token = CancellationToken()

            class CancelAtPendingProgress(ArchiveScanProgress):
                def visit(self, path, *, force=False):
                    if Path(path).name == "03_pending":
                        token.cancel()
                    super().visit(path, force=force)

            progress = CancelAtPendingProgress(lambda _u: None, "正在扫描压缩包", initial=True)
            stopped = scan_configured_targets(settings, cancellation=token, progress=progress, scan_cache=cache)
            self.assertTrue(stopped.cancelled)
            self.assertGreaterEqual(stopped.cached_dir_count, 2)

            # 再次完整扫描：01_clean_photos 与 02_more_photos 无变更应直接跳过
            resumed = scan_configured_targets(settings, scan_cache=cache)
            self.assertFalse(resumed.cancelled)
            self.assertEqual(len(resumed.archives), 1)
            skipped_names = {p.name for p in resumed.skipped_dirs}
            self.assertIn("01_clean_photos", skipped_names)
            self.assertIn("02_more_photos", skipped_names)

            # 仅在 03_pending 新增压缩包：01_clean_photos 与 02_more_photos 依然跳过，只重扫变更分支
            (dir_c / "pack2.rar").write_bytes(b"Rar!\x1a\x07\x00dummy")
            after_add = scan_configured_targets(settings, scan_cache=cache)
            self.assertFalse(after_add.cancelled)
            self.assertEqual(len(after_add.archives), 2)
            skipped_after = {p.name for p in after_add.skipped_dirs}
            self.assertIn("01_clean_photos", skipped_after)
            self.assertIn("02_more_photos", skipped_after)


if __name__ == "__main__":
    unittest.main()

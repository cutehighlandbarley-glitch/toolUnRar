"""垃圾特征、递归扫描、安全快照和规则保存测试。"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from tool_unrar.cleanup import (
    CleanupRuleError,
    CleanupRuleStore,
    CleanupRules,
    CleanupSafetyError,
    CleanupService,
    RecycleBin,
    normalize_patterns,
    validate_cleanup_target,
)


class TemporaryRecycleBin(RecycleBin):
    """只删除测试临时目录内容的可预测回收站替身。"""

    def __init__(self, allowed_root: Path) -> None:
        self.allowed_root = allowed_root.resolve()
        self.moved = []

    def move(self, path: Path) -> None:
        path.relative_to(self.allowed_root)
        self.moved.append(path)
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(str(path))
        else:
            path.unlink()


class RecordingJournal:
    """记录空目录删除日志的替身。"""

    def __init__(self) -> None:
        self.directories = []

    def record_directory_removal(self, directory: Path, message: str) -> None:
        self.directories.append((directory, message))


class CleanupRuleTests(unittest.TestCase):
    def test_pattern_normalization_and_deduplication(self) -> None:
        self.assertEqual(
            normalize_patterns("*.TMP\nThumbs.db;*.tmp", "文件特征"),
            ("*.TMP", "Thumbs.db"),
        )
        with self.assertRaises(CleanupRuleError):
            normalize_patterns("*", "文件特征")
        with self.assertRaises(CleanupRuleError):
            normalize_patterns("cache/*.tmp", "文件特征")

    def test_rule_store_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "cleanup_rules.json"
            store = CleanupRuleStore(path)
            rules = CleanupRules(("*.cache",), ("cache-dir",), False)
            store.save(rules)
            self.assertEqual(store.load(), rules)


class CleanupScannerTests(unittest.TestCase):
    def test_recursive_scan_matches_files_and_prunes_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            nested = root / "nested"
            cache_directory = nested / "__pycache__"
            cache_directory.mkdir(parents=True)
            (root / "download.TMP").write_bytes(b"1234")
            (nested / "Thumbs.DB").write_bytes(b"12")
            (nested / "keep.txt").write_bytes(b"keep")
            (cache_directory / "inside.tmp").write_bytes(b"123")
            rules = CleanupRules(
                file_patterns=("*.tmp", "Thumbs.db"),
                directory_patterns=("__pycache__",),
                recursive=True,
            )

            scan = CleanupService().scan(root, rules)

            self.assertEqual(
                {candidate.relative_path for candidate in scan.candidates},
                {
                    "download.TMP",
                    str(Path("nested") / "Thumbs.DB"),
                    str(Path("nested") / "__pycache__"),
                },
            )
            self.assertEqual(len(scan.candidates), 3)
            self.assertGreaterEqual(scan.total_size, 9)

    def test_non_recursive_scan_only_checks_first_level(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            nested = root / "nested"
            nested.mkdir()
            (root / "root.tmp").touch()
            (nested / "inside.tmp").touch()
            rules = CleanupRules(("*.tmp",), (), False)

            scan = CleanupService().scan(root, rules)

            self.assertEqual(
                [candidate.relative_path for candidate in scan.candidates],
                ["root.tmp"],
            )

    def test_dangerous_roots_are_rejected(self) -> None:
        with self.assertRaises(CleanupSafetyError):
            validate_cleanup_target(Path.home())
        with self.assertRaises(CleanupSafetyError):
            validate_cleanup_target(Path(Path.cwd().anchor))


class CleanupServiceTests(unittest.TestCase):
    def test_only_selected_snapshot_candidate_is_removed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first = root / "first.tmp"
            second = root / "second.tmp"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            recycle_bin = TemporaryRecycleBin(root)
            service = CleanupService(recycle_bin=recycle_bin)
            scan = service.scan(root, CleanupRules(("*.tmp",), (), True))
            selected = next(
                candidate
                for candidate in scan.candidates
                if candidate.path.name == "first.tmp"
            )

            summary = service.clean(scan, [selected.candidate_id])

            self.assertEqual(summary.moved, 1)
            self.assertEqual(summary.failed, 0)
            self.assertFalse(first.exists())
            self.assertTrue(second.exists())
            self.assertEqual(
                [path.name for path in recycle_bin.moved], ["first.tmp"]
            )

    def test_unknown_id_and_changed_file_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            candidate_path = root / "cache.tmp"
            candidate_path.write_bytes(b"old")
            service = CleanupService(recycle_bin=TemporaryRecycleBin(root))
            scan = service.scan(root, CleanupRules(("*.tmp",), (), True))

            with self.assertRaises(CleanupSafetyError):
                service.clean(scan, ["not-from-scan"])

            candidate_path.write_bytes(b"changed-content")
            summary = service.clean(scan, [scan.candidates[0].candidate_id])
            self.assertEqual(summary.moved, 0)
            self.assertEqual(summary.failed, 1)
            self.assertTrue(candidate_path.exists())

    def test_empty_directories_are_removed_and_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            deep = root / "nested" / "deep"
            deep.mkdir(parents=True)
            (deep / "junk.tmp").write_bytes(b"junk")
            kept = root / "nested" / "keep"
            kept.mkdir()
            (kept / "keep.txt").write_bytes(b"keep")
            journal = RecordingJournal()
            service = CleanupService(recycle_bin=TemporaryRecycleBin(root))
            scan = service.scan(root, CleanupRules(("*.tmp",), (), True))

            summary = service.clean(
                scan, [scan.candidates[0].candidate_id], journal=journal
            )

            self.assertEqual(summary.moved, 1)
            self.assertFalse(deep.exists())
            self.assertTrue(kept.exists())
            self.assertTrue((kept / "keep.txt").exists())
            self.assertTrue(root.exists())
            self.assertEqual(
                summary.removed_empty_directories,
                (
                    str(Path("nested") / "deep"),
                ),
            )
            self.assertEqual(
                [Path(directory).name for directory, _ in journal.directories],
                ["deep"],
            )

    def test_scan_root_and_non_empty_directories_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "junk.tmp").write_bytes(b"junk")
            (root / "keep.txt").write_bytes(b"keep")
            journal = RecordingJournal()
            service = CleanupService(recycle_bin=TemporaryRecycleBin(root))
            scan = service.scan(root, CleanupRules(("*.tmp",), (), True))

            summary = service.clean(
                scan, [scan.candidates[0].candidate_id], journal=journal
            )

            self.assertEqual(summary.moved, 1)
            self.assertTrue(root.exists())
            self.assertEqual(summary.removed_empty_directories, ())
            self.assertEqual(journal.directories, [])


if __name__ == "__main__":
    unittest.main()

"""扫描、配置、服务编排和真实 7-Zip 后端测试。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Tuple
from unittest.mock import patch

from tool_unrar.backend import ArchiveBackend, BackendNotFoundError, SevenZipBackend
from tool_unrar.cli import build_parser, main
from tool_unrar.config import (
    ConfigError,
    application_directory,
    default_settings,
    load_settings,
    normalize_excluded_extensions,
    normalize_extensions,
    settings_from_mapping,
)
from tool_unrar.models import (
    AppSettings,
    CancellationToken,
    CommandResult,
    OverwriteMode,
    PasswordCandidate,
    PasswordCheck,
    PasswordCheckStatus,
    ResultStatus,
)
from tool_unrar.passwords import (
    PasswordBook,
    PasswordBookError,
    load_password_text,
    save_password_text,
)
from tool_unrar.scanner import ArchiveScanner, archive_base_name
from tool_unrar.service import BatchExtractionService


class FakeBackend(ArchiveBackend):
    """按文件名配置正确密码的内存后端。"""

    def __init__(self, valid_passwords: Dict[str, str]) -> None:
        self.valid_passwords = valid_passwords
        self.test_calls: List[Tuple[str, str]] = []

    def test_password(
        self,
        archive: Path,
        candidate: PasswordCandidate,
        cancellation: CancellationToken,
    ) -> PasswordCheck:
        self.test_calls.append((archive.name, candidate.value))
        if cancellation.is_cancelled:
            return PasswordCheck(PasswordCheckStatus.CANCELLED)
        if self.valid_passwords[archive.name] == candidate.value:
            return PasswordCheck(PasswordCheckStatus.MATCH)
        return PasswordCheck(PasswordCheckStatus.MISMATCH)

    def extract(
        self,
        archive: Path,
        destination: Path,
        candidate: PasswordCandidate,
        overwrite_mode: OverwriteMode,
        cancellation: CancellationToken,
    ) -> CommandResult:
        destination.mkdir(parents=True, exist_ok=True)
        return CommandResult(return_code=0)


class GeneratedArchiveBackend(ArchiveBackend):
    """模拟外层压缩包生成内层压缩包的后端。"""

    def __init__(self) -> None:
        self.extracted_names: List[str] = []

    def test_password(
        self,
        archive: Path,
        candidate: PasswordCandidate,
        cancellation: CancellationToken,
    ) -> PasswordCheck:
        if cancellation.is_cancelled:
            return PasswordCheck(PasswordCheckStatus.CANCELLED)
        return PasswordCheck(PasswordCheckStatus.MATCH)

    def extract(
        self,
        archive: Path,
        destination: Path,
        candidate: PasswordCandidate,
        overwrite_mode: OverwriteMode,
        cancellation: CancellationToken,
    ) -> CommandResult:
        destination.mkdir(parents=True, exist_ok=True)
        self.extracted_names.append(archive.name)
        if archive.name.casefold() == "outer.rar":
            (destination / "inner.ZIP").write_bytes(b"nested archive")
        else:
            (destination / "nested-payload.txt").write_text(
                "嵌套解压成功", encoding="utf-8"
            )
        return CommandResult(return_code=0)


class ConfigurationTests(unittest.TestCase):
    def test_normalize_extensions(self) -> None:
        self.assertEqual(
            normalize_extensions("rar, .ZIP; tar.gz rar"),
            (".tar.gz", ".rar", ".zip"),
        )
        with self.assertRaises(ConfigError):
            normalize_extensions("*.rar")
        self.assertEqual(normalize_excluded_extensions(""), ())
        self.assertEqual(
            normalize_excluded_extensions("ZIP; tar.gz zip"),
            (".tar.gz", ".zip"),
        )

    def test_command_line_accepts_exclusions_and_generated_archives(self) -> None:
        args = build_parser().parse_args(
            [
                "--exclude-extensions",
                ".zip,.tar.gz",
                "--extract-generated-archives",
                "--include-extensionless",
            ]
        )
        self.assertEqual(args.exclude_extensions, ".zip,.tar.gz")
        self.assertTrue(args.extract_generated_archives)
        self.assertTrue(args.include_extensionless_files)
        multiple_targets = build_parser().parse_args(
            ["first-folder", "second-folder", "--dry-run"]
        )
        self.assertEqual(
            multiple_targets.target,
            ["first-folder", "second-folder"],
        )

    def test_windows_without_target_still_starts_web_interface(self) -> None:
        with patch("tool_unrar.cli.platform.system", return_value="Windows"), patch(
            "tool_unrar.cli._load_merged_settings",
            return_value=(default_settings(), Path("config.json")),
        ), patch("tool_unrar.cli._run_web", return_value=0) as run_web:
            result = main([])

        self.assertEqual(result, 0)
        run_web.assert_called_once()

    def test_source_archives_are_deleted_by_default_and_can_be_kept(self) -> None:
        self.assertTrue(default_settings().delete_after_success)
        self.assertIsNone(build_parser().parse_args([]).delete_after_success)
        self.assertFalse(
            build_parser().parse_args(["--keep-archives"]).delete_after_success
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings = settings_from_mapping(
                {"delete_after_success": False},
                Path(temporary_directory),
            )
        self.assertFalse(settings.delete_after_success)

    def test_generated_archives_are_enabled_by_default_and_can_be_disabled(self) -> None:
        self.assertTrue(default_settings().extract_generated_archives)
        self.assertIsNone(
            build_parser().parse_args([]).extract_generated_archives
        )
        self.assertFalse(
            build_parser()
            .parse_args(["--no-extract-generated-archives"])
            .extract_generated_archives
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings = settings_from_mapping(
                {"extract_generated_archives": False},
                Path(temporary_directory),
            )
        self.assertFalse(settings.extract_generated_archives)

    def test_frozen_application_uses_executable_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            executable = Path(temporary_directory) / "toolUnRar-Launcher.exe"
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys,
                "executable",
                str(executable),
            ):
                self.assertEqual(
                    application_directory(),
                    executable.parent.resolve(),
                )

    def test_relative_paths_are_based_on_config_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "passwords.txt").write_text("secret\n", encoding="utf-8")
            config_path = root / "settings.json"
            config_path.write_text(
                json.dumps(
                    {
                        "target_path": "archives",
                        "extensions": ["rar"],
                        "excluded_extensions": ["zip"],
                        "include_extensionless_files": True,
                        "password_file": "passwords.txt",
                        "extract_generated_archives": True,
                    }
                ),
                encoding="utf-8",
            )
            settings = load_settings(config_path)
            self.assertEqual(settings.target_path, (root / "archives").resolve())
            self.assertEqual(settings.password_file, (root / "passwords.txt").resolve())
            self.assertEqual(settings.excluded_extensions, (".zip",))
            self.assertTrue(settings.include_extensionless_files)
            self.assertTrue(settings.extract_generated_archives)

    def test_multiple_target_paths_are_normalized_and_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            settings = settings_from_mapping(
                {
                    "target_paths": ["archives", "incoming", "archives"],
                    "password_file": "passwords.txt",
                },
                root,
            )

            self.assertEqual(
                settings.scan_targets,
                (
                    (root / "archives").resolve(),
                    (root / "incoming").resolve(),
                ),
            )
            self.assertEqual(settings.target_path, settings.scan_targets[0])

    def test_old_configuration_uses_safe_new_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "passwords.txt").touch()
            config_path = root / "old-settings.json"
            config_path.write_text(
                json.dumps(
                    {
                        "target_path": "archives",
                        "extensions": ["rar"],
                        "password_file": "passwords.txt",
                    }
                ),
                encoding="utf-8",
            )

            settings = load_settings(config_path)

            self.assertEqual(
                settings.excluded_extensions,
                default_settings().excluded_extensions,
            )
            self.assertFalse(settings.include_extensionless_files)
            self.assertTrue(settings.extract_generated_archives)
            self.assertTrue(settings.delete_after_success)


class PasswordBookTests(unittest.TestCase):
    def test_password_order_deduplication_and_whitespace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            password_path = Path(temporary_directory) / "passwords.txt"
            password_path.write_text("first\n spaced \nfirst\n\n", encoding="utf-8")
            candidates = tuple(PasswordBook.from_file(password_path))
            self.assertEqual([item.value for item in candidates], ["", "first", " spaced "])
            self.assertEqual(candidates[2].source_line, 2)

    def test_null_character_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            password_path = Path(temporary_directory) / "passwords.txt"
            password_path.write_bytes(b"valid\ninvalid\x00value\n")
            with self.assertRaises(PasswordBookError):
                PasswordBook.from_file(password_path)

    def test_web_editor_text_is_saved_as_normalized_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            password_path = Path(temporary_directory) / "nested" / "passwords.txt"
            self.assertEqual(load_password_text(password_path), "")

            count = save_password_text(
                password_path,
                "first\r\n spaced \r\nfirst\r\n中文密码",
            )

            self.assertEqual(count, 3)
            self.assertEqual(
                password_path.read_bytes(),
                "first\n spaced \nfirst\n中文密码\n".encode("utf-8"),
            )
            self.assertEqual(
                load_password_text(password_path),
                "first\n spaced \nfirst\n中文密码\n",
            )
            self.assertEqual(
                [
                    candidate.value
                    for candidate in PasswordBook.from_text(
                        load_password_text(password_path),
                        include_no_password=False,
                    )
                ],
                ["first", " spaced ", "中文密码"],
            )


class ScannerTests(unittest.TestCase):
    def test_recursive_scan_and_multipart_filter(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            nested = root / "nested"
            nested.mkdir()
            for relative_path in (
                "one.RAR",
                "movie.part1.rar",
                "movie.part2.rar",
                "set.7z.001",
                "set.7z.002",
                "ignore.txt",
                "nested/two.zip",
            ):
                (root / relative_path).touch()

            result = ArchiveScanner().scan(
                root, (".rar", ".zip", ".001", ".002"), recursive=True
            )
            self.assertEqual(
                {item.name for item in result.archives},
                {"one.RAR", "movie.part1.rar", "set.7z.001", "two.zip"},
            )

            shallow = ArchiveScanner().scan(root, (".zip",), recursive=False)
            self.assertEqual(shallow.archives, ())

    def test_archive_base_name(self) -> None:
        self.assertEqual(
            archive_base_name(Path("demo.part01.rar"), (".rar",)), "demo"
        )
        self.assertEqual(
            archive_base_name(Path("demo.7z.001"), (".001",)), "demo"
        )
        self.assertEqual(
            archive_base_name(Path("demo.tar.gz"), (".tar.gz", ".gz")), "demo"
        )

    def test_excluded_extensions_take_priority(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            for name in ("keep.RAR", "skip.zip", "skip.tar.gz"):
                (root / name).touch()

            result = ArchiveScanner().scan(
                root,
                (".rar", ".zip", ".tar.gz", ".gz"),
                excluded_extensions=(".zip", ".tar.gz"),
            )

            self.assertEqual(
                [archive.name for archive in result.archives],
                ["keep.RAR"],
            )

    def test_extensionless_archive_is_detected_by_file_signature(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            archive = root / "archive_without_suffix"
            archive.write_bytes(b"7z\xbc\xaf'\x1c" + b"\x00" * 64)
            plain_file = root / "README"
            plain_file.write_text("普通无后缀文本", encoding="utf-8")

            result = ArchiveScanner().scan(
                root,
                (".7z",),
                include_extensionless_files=True,
            )
            disabled = ArchiveScanner().scan(root, (".7z",))

            self.assertEqual(len(result.archives), 1)
            self.assertTrue(result.archives[0].samefile(archive))
            self.assertEqual(disabled.archives, ())


class ServiceTests(unittest.TestCase):
    def test_multiple_target_folders_are_scanned_in_one_task(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first_root = root / "first"
            second_root = root / "second"
            first_root.mkdir()
            second_root.mkdir()
            (first_root / "alpha.rar").touch()
            (second_root / "bravo.rar").touch()
            password_file = root / "passwords.txt"
            password_file.touch()
            backend = FakeBackend({"alpha.rar": "", "bravo.rar": ""})
            settings = AppSettings(
                target_path=first_root,
                target_paths=(first_root, second_root),
                extensions=(".rar",),
                password_file=password_file,
                delete_after_success=False,
            )

            summary = BatchExtractionService(backend).run(
                settings,
                PasswordBook((PasswordCandidate("", None),)),
            )

            self.assertEqual(summary.total, 2)
            self.assertEqual(summary.succeeded, 2)
            self.assertEqual(
                [name for name, _ in backend.test_calls],
                ["alpha.rar", "bravo.rar"],
            )

    def test_generated_archive_is_added_to_the_same_task(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            (source / "outer.rar").touch()
            password_file = root / "passwords.txt"
            password_file.touch()
            output = root / "output"
            backend = GeneratedArchiveBackend()
            settings = AppSettings(
                target_path=source,
                extensions=(".rar", ".zip"),
                password_file=password_file,
                output_directory=output,
                extract_generated_archives=True,
            )

            summary = BatchExtractionService(backend).run(
                settings,
                PasswordBook((PasswordCandidate("", None),)),
            )

            self.assertEqual(summary.total, 2)
            self.assertEqual(summary.succeeded, 2)
            self.assertEqual(backend.extracted_names, ["outer.rar", "inner.ZIP"])
            self.assertEqual(
                (output / "outer" / "inner" / "nested-payload.txt").read_text(
                    encoding="utf-8"
                ),
                "嵌套解压成功",
            )

    def test_generated_archive_respects_excluded_extensions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source"
            source.mkdir()
            (source / "outer.rar").touch()
            password_file = root / "passwords.txt"
            password_file.touch()
            output = root / "output"
            backend = GeneratedArchiveBackend()
            settings = AppSettings(
                target_path=source,
                extensions=(".rar", ".zip"),
                excluded_extensions=(".zip",),
                password_file=password_file,
                output_directory=output,
                extract_generated_archives=True,
            )

            summary = BatchExtractionService(backend).run(
                settings,
                PasswordBook((PasswordCandidate("", None),)),
            )

            self.assertEqual(summary.total, 1)
            self.assertEqual(backend.extracted_names, ["outer.rar"])
            self.assertTrue((output / "outer" / "inner.ZIP").is_file())

    def test_successful_password_is_prioritized_for_next_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first = root / "a.rar"
            second = root / "b.rar"
            first.touch()
            second.touch()
            password_file = root / "passwords.txt"
            password_file.touch()
            candidates = PasswordBook(
                (
                    PasswordCandidate("", None),
                    PasswordCandidate("wrong", 1),
                    PasswordCandidate("right", 2),
                )
            )
            backend = FakeBackend({"a.rar": "right", "b.rar": "right"})
            settings = AppSettings(
                target_path=root,
                extensions=(".rar",),
                password_file=password_file,
            )

            summary = BatchExtractionService(backend).run(settings, candidates)

            self.assertEqual(summary.succeeded, 2)
            self.assertEqual(summary.results[0].attempts, 3)
            self.assertEqual(summary.results[1].attempts, 1)
            self.assertEqual(summary.results[0].status, ResultStatus.SUCCESS)
            self.assertNotIn("right", summary.results[0].message)

    def test_delete_successful_multipart_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first = root / "demo.part1.rar"
            second = root / "demo.part2.rar"
            first.touch()
            second.touch()
            password_file = root / "passwords.txt"
            password_file.touch()
            backend = FakeBackend({"demo.part1.rar": ""})
            settings = AppSettings(
                target_path=root,
                extensions=(".rar",),
                password_file=password_file,
                delete_after_success=True,
            )

            summary = BatchExtractionService(backend).run(
                settings, PasswordBook((PasswordCandidate("", None),))
            )

            self.assertEqual(summary.succeeded, 1)
            self.assertFalse(first.exists())
            self.assertFalse(second.exists())
            self.assertEqual(len(summary.results[0].deleted_sources), 2)


class SevenZipIntegrationTests(unittest.TestCase):
    def _create_encrypted_archive(
        self,
        backend: SevenZipBackend,
        archive: Path,
        payload: Path,
        password: str,
    ) -> None:
        """使用真实 7-Zip 创建带文件名加密的测试压缩包。"""

        archive.parent.mkdir(parents=True, exist_ok=True)
        create_result = subprocess.run(
            [
                str(backend.executable),
                "a",
                str(archive),
                payload.name,
                "-p" + password,
                "-mhe=on",
                "-y",
                "-bso0",
                "-bsp0",
            ],
            cwd=str(payload.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        self.assertEqual(
            create_result.returncode,
            0,
            create_result.stdout.decode("utf-8", errors="replace"),
        )

    def test_real_encrypted_archive(self) -> None:
        try:
            backend = SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            payload = root / "payload.txt"
            payload.write_text("integration test", encoding="utf-8")
            archive = root / "protected.7z"
            self._create_encrypted_archive(
                backend, archive, payload, "test-password"
            )
            payload.unlink()
            password_file = root / "passwords.txt"
            password_file.write_text(
                "not-correct\ntest-password\n", encoding="utf-8"
            )
            output_root = root / "output"
            settings = AppSettings(
                target_path=root,
                extensions=(".7z",),
                password_file=password_file,
                output_directory=output_root,
            )
            password_book = PasswordBook.from_file(password_file)

            summary = BatchExtractionService(backend).run(settings, password_book)

            self.assertEqual(summary.succeeded, 1)
            self.assertEqual(summary.results[0].attempts, 3)
            self.assertTrue((output_root / "protected" / "payload.txt").is_file())

    def test_real_generated_archive_is_extracted(self) -> None:
        """验证真实 7-Zip 产出的内层压缩包会继续进入任务。"""

        try:
            backend = SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source_root = root / "source"
            archive_root = root / "archives"
            source_root.mkdir()
            archive_root.mkdir()
            payload = source_root / "nested.txt"
            payload.write_text("真实嵌套解压内容", encoding="utf-8")
            inner_with_extension = source_root / "inner.7z"
            self._create_encrypted_archive(
                backend,
                inner_with_extension,
                payload,
                "inner-password",
            )
            payload.unlink()
            inner_archive = source_root / "inner"
            inner_with_extension.replace(inner_archive)
            outer_archive = archive_root / "outer.7z"
            self._create_encrypted_archive(
                backend,
                outer_archive,
                inner_archive,
                "outer-password",
            )
            inner_archive.unlink()
            password_file = root / "passwords.txt"
            password_file.write_text(
                "outer-password\ninner-password\n", encoding="utf-8"
            )
            output_root = root / "output"
            settings = AppSettings(
                target_path=archive_root,
                extensions=(".7z",),
                password_file=password_file,
                output_directory=output_root,
                extract_generated_archives=True,
                include_extensionless_files=True,
            )

            summary = BatchExtractionService(backend).run(
                settings,
                PasswordBook.from_file(password_file),
            )

            self.assertEqual(summary.total, 2)
            self.assertEqual(summary.succeeded, 2)
            self.assertEqual(
                (
                    output_root
                    / "outer"
                    / "inner_extracted"
                    / "nested.txt"
                ).read_text(encoding="utf-8"),
                "真实嵌套解压内容",
            )

    def test_real_extensionless_archive_is_extracted(self) -> None:
        """验证没有文件后缀的真实加密压缩包和安全输出目录。"""

        try:
            backend = SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            payload = root / "payload.txt"
            payload.write_text("无后缀压缩包内容", encoding="utf-8")
            archive_with_extension = root / "protected.7z"
            self._create_encrypted_archive(
                backend,
                archive_with_extension,
                payload,
                "extensionless-password",
            )
            payload.unlink()
            archive = root / "protected"
            archive_with_extension.replace(archive)
            password_file = root / "passwords.txt"
            password_file.write_text(
                "extensionless-password\n", encoding="utf-8"
            )
            settings = AppSettings(
                target_path=root,
                extensions=(".7z",),
                password_file=password_file,
                include_extensionless_files=True,
            )

            summary = BatchExtractionService(backend).run(
                settings,
                PasswordBook.from_file(password_file),
            )

            self.assertEqual(summary.total, 1)
            self.assertEqual(summary.succeeded, 1)
            self.assertEqual(
                (root / "protected_extracted" / "payload.txt").read_text(
                    encoding="utf-8"
                ),
                "无后缀压缩包内容",
            )

    def test_multiple_recursive_archives_with_different_passwords(self) -> None:
        """验证递归发现多个压缩包并为每个包遍历不同密码。"""

        try:
            backend = SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source_root = root / "sources"
            archive_root = root / "archives"
            output_root = root / "output"
            source_root.mkdir()
            samples = (
                (
                    Path("alpha.7z"),
                    "alpha.txt",
                    "第一份加密内容",
                    "alpha-2026",
                ),
                (
                    Path("nested") / "bravo.7z",
                    "bravo-中文.txt",
                    "第二份蓝白界面测试内容",
                    "蓝白密码2026",
                ),
                (
                    Path("nested") / "deep" / "charlie.7z",
                    "charlie.txt",
                    "third encrypted payload",
                    "space password 03",
                ),
            )

            for relative_archive, file_name, content, password in samples:
                payload = source_root / file_name
                payload.write_text(content, encoding="utf-8")
                self._create_encrypted_archive(
                    backend,
                    archive_root / relative_archive,
                    payload,
                    password,
                )
                payload.unlink()

            password_file = root / "passwords.txt"
            passwords = (
                "definitely-wrong",
                "alpha-2026",
                "蓝白密码2026",
                "space password 03",
            )
            password_file.write_text("\n".join(passwords) + "\n", encoding="utf-8")
            settings = AppSettings(
                target_path=archive_root,
                extensions=(".7z",),
                password_file=password_file,
                output_directory=output_root,
                recursive=True,
            )

            summary = BatchExtractionService(backend).run(
                settings, PasswordBook.from_file(password_file)
            )

            self.assertEqual(summary.total, 3)
            self.assertEqual(summary.succeeded, 3)
            self.assertEqual(summary.failed, 0)
            self.assertGreater(sum(result.attempts for result in summary.results), 9)
            for relative_archive, file_name, content, _ in samples:
                destination = (
                    output_root
                    / relative_archive.parent
                    / relative_archive.stem
                    / file_name
                )
                self.assertEqual(destination.read_text(encoding="utf-8"), content)
            messages = "\n".join(result.message for result in summary.results)
            for password in passwords:
                self.assertNotIn(password, messages)


if __name__ == "__main__":
    unittest.main()

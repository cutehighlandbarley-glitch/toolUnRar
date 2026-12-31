"""验证空白安装、独立配置目录与密码本的无损落盘。"""

import io
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tool_unrar import cli
from tool_unrar.backend import BackendNotFoundError, SevenZipBackend
from tool_unrar.config import ConfigError, load_settings, settings_from_mapping
from tool_unrar.passwords import (
    MAX_PASSWORD_BOOK_BYTES, PasswordBook, PasswordBookError, ensure_empty_book,
    load_password_text, save_password_text,
)
from tool_unrar.web_app import WebTaskController


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.config = self.root / "config.json"
        self.book = self.root / "passwords.txt"
        self.archive = self.root / "测试.zip"
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("file.txt", b"payload")

    def run_cli(self, *args):
        self.error = io.StringIO()
        with patch.object(cli, "DEFAULT_CONFIG_PATH", self.config), redirect_stderr(self.error), redirect_stdout(io.StringIO()):
            return cli.main([str(self.archive), "--keep-archives", *args])

    def test_clean_cli_without_existing_files(self):
        try:
            SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))
        self.assertEqual(self.run_cli(), 0, self.error.getvalue())
        self.assertTrue(self.archive.is_file())
        self.assertEqual((self.root / "测试/file.txt").read_bytes(), b"payload")
        self.assertEqual(self.book.read_bytes(), b"")

    def test_dry_run_has_no_side_effects(self):
        self.assertEqual(self.run_cli("--dry-run"), 0)
        self.assertEqual(list(self.root.iterdir()), [self.archive])

    def test_web_uses_config_sibling_without_reading_installation_book(self):
        self.config.write_text("{}", encoding="utf-8")
        with patch.object(cli, "_run_web", return_value=0) as serve:
            self.assertEqual(self.run_cli("--web", "--config", str(self.config)), 0)
        self.assertEqual(serve.call_args.args[0].password_file, self.book)
        self.assertEqual(self.book.read_bytes(), b"")

    def test_explicit_missing_file_does_not_change_defaults(self):
        self.assertEqual(self.run_cli("--password-file", str(self.root / "指定文件.txt")), 2)
        self.assertIn("密码本不存在", self.error.getvalue())
        self.assertEqual(list(self.root.iterdir()), [self.archive])

    def test_invalid_utf8_configuration_not_overwritten(self):
        self.config.write_bytes(b"\x80\xff")
        with self.assertRaisesRegex(ConfigError, "UTF-8"):
            load_settings(self.config)
        self.assertEqual(self.config.read_bytes(), b"\x80\xff")

    def test_atomic_save_does_not_claim_an_existing_tmp_file(self):
        existing = self.book.with_name("passwords.txt.tmp")
        existing.write_bytes(b"keep")
        save_password_text(self.book, "第一行")
        ensure_empty_book(self.book)
        with patch("tool_unrar.settings_file.os.replace", side_effect=OSError("模拟磁盘错误")):
            with self.assertRaisesRegex(PasswordBookError, "模拟磁盘错误"):
                save_password_text(self.book, "第二行")
        self.assertEqual(load_password_text(self.book), "第一行\n")
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertEqual(list(self.root.glob("*.tmp")), [existing])

    def test_size_limit_on_read_and_after_newline_normalization(self):
        text = "x" * MAX_PASSWORD_BOOK_BYTES
        with self.assertRaisesRegex(PasswordBookError, "512"):
            save_password_text(self.book, text)
        self.assertFalse(self.book.exists())
        self.book.write_bytes(text.encode() + b"x")
        for read_book in (load_password_text, PasswordBook.from_file):
            with self.assertRaisesRegex(PasswordBookError, "512"):
                read_book(self.book)

    def test_simultaneous_appends_from_two_instances(self):
        settings = settings_from_mapping({}, self.root)
        instances = [WebTaskController(settings, self.config) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(instances[i % 2].append_passwords, ["共同条目", f"条目{i}"]) for i in range(20)]
            self.assertEqual(sum(f.result(timeout=12)["added"] for f in tasks), 21)
        self.assertCountEqual(load_password_text(self.book).splitlines(), ["共同条目", *(f"条目{i}" for i in range(20))])

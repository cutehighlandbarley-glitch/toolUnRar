"""检查发布边界、升级回滚、版本一致性和自检对用户数据的隔离。"""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.build_release import ROOT, RUNTIME, check_defaults, check_entry, install_program, verify_workspace
from tool_unrar.release_files import RUNTIME_FILES, WEB_FILES, runtime_files
from tool_unrar import __version__, cli
from tool_unrar.backend import BackendNotFoundError, SevenZipBackend
from tool_unrar.desktop import main as desktop_main


class ReleaseTests(unittest.TestCase):
    def test_version_and_default_config(self):
        self.assertIn(f"toolunrar-fnos:{__version__}", (ROOT / "deploy/fnos/compose.yaml").read_text(encoding="utf-8"))
        self.assertIn(f"toolUnRar {__version__}", (ROOT / "README.md").read_text(encoding="utf-8"))
        template = (ROOT / "config.example.json").read_bytes()
        check_defaults(template)
        edited = json.loads(template)
        edited["ssh"]["hosts"].append({"address": "private.example.invalid"})
        with self.assertRaisesRegex(ValueError, "默认配置"):
            check_defaults(json.dumps(edited).encode())

    def test_release_inventory_contains_all_modules_and_ui_files(self):
        package = ROOT / "tool_unrar"
        files = {name for name, _ in runtime_files(package)}
        self.assertEqual(len(files), len(RUNTIME_FILES))
        sources = [*package.glob("*.py"), *(package / "web").iterdir(), *(package / "licenses").iterdir()]
        self.assertEqual(files, {item.relative_to(package).as_posix() for item in sources if item.is_file()})

    def test_release_rejects_missing_modified_or_extra_workspace_files(self):
        files = {}
        for name, path in runtime_files(ROOT / "tool_unrar"):
            files["workspace_sources/tool_unrar/" + name] = path.read_bytes()
            if name in WEB_FILES:
                files["tool_unrar/" + name] = path.read_bytes()
        verify_workspace(files, files.__getitem__)
        for key in ("tool_unrar/web/archive-preview.js", "workspace_sources/tool_unrar/service.py"):
            with self.subTest(name=key):
                content = files.pop(key)
                with self.assertRaisesRegex(ValueError, "发布清单"):
                    verify_workspace(files, files.__getitem__)
                files[key] = b""
                with self.assertRaisesRegex(ValueError, "源码不一致"):
                    verify_workspace(files, files.__getitem__)
                files[key] = content
        files["workspace_sources/tool_unrar/私人笔记.py"] = b""
        with self.assertRaisesRegex(ValueError, "发布清单"):
            verify_workspace(files, files.__getitem__)

    def test_reject_private_and_unsafe_paths(self):
        for name in ["config.json", "sub/Passwords.txt", r"a\desktop_profile\cache", "../config.example.json",
                     "/abs", "C:relative", "junk_files/sample.png", "a/b/history.sqlite3-wal", "data.db",
                     "abc/website_credentials.json", ".config.json-state/lock", "nested/.session_token",
                     "a/.env.production", "cache.sqlite3-journal", "Desktop_State.json", "pending_restore.json", ".workbench.instance"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_entry(name)
        self.assertEqual(check_entry(r"tool_unrar\web\app.js"), "tool_unrar/web/app.js")

    def _setup_release(self, root):
        user = root / "dist"
        package = root / "empty-build"
        for parent, payload in ((user, b"old"), (package, b"new")):
            (parent / RUNTIME).mkdir(parents=True)
            (parent / RUNTIME / "7z.exe").write_bytes(payload)
            (parent / "toolUnRar-Desktop.exe").write_bytes(payload)
            (parent / "toolUnRar-Launcher.exe").write_bytes(payload)
        for name in ("config.json", "passwords.txt", "my.sqlite3"):
            (user / name).write_bytes(b"user")
        return user, package

    def test_update_only_program_and_owned_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            user, package = self._setup_release(root)
            with redirect_stdout(io.StringIO()):
                install_program(package, "Desktop", user, root / "old")
            self.assertEqual((user / RUNTIME / "7z.exe").read_bytes(), b"new")
            self.assertEqual((user / "toolUnRar-Launcher.exe").read_bytes(), b"old")
            install_program(package, "Launcher", user, root / "old")
            self.assertEqual((user / "toolUnRar-Launcher.exe").read_bytes(), b"new")
            for name in ("config.json", "passwords.txt", "my.sqlite3"):
                self.assertEqual((user / name).read_bytes(), b"user")

    def test_busy_desktop_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            user, package = self._setup_release(root)
            with patch("scripts.build_release.os.replace", side_effect=PermissionError("文件占用")):
                with self.assertRaises(PermissionError):
                    install_program(package, "Desktop", user, root / "old")
            self.assertEqual((user / RUNTIME / "7z.exe").read_bytes(), b"old")
            self.assertEqual((user / "toolUnRar-Desktop.exe").read_bytes(), b"old")
            self.assertEqual((user / "config.json").read_bytes(), b"user")

    def test_cli_self_check_ignores_invalid_user_config(self):
        try:
            SevenZipBackend.discover()
        except BackendNotFoundError as error:
            self.skipTest(str(error))
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_bytes(b"broken")
            with patch.object(cli, "DEFAULT_CONFIG_PATH", config), redirect_stdout(io.StringIO()) as output:
                code = cli.main(["--self-test"])
            self.assertEqual(code, 0, output.getvalue())
            self.assertEqual(config.read_bytes(), b"broken")
            self.assertEqual(list(Path(tmp).iterdir()), [config])

    def test_desktop_self_test_uses_own_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            private = root / "passwords.txt"
            private.write_bytes(b"unchanged")

            def run(directory, **options):
                self.assertNotEqual(directory, root)
                self.assertFalse((directory / "passwords.txt").exists())
                (directory / "desktop-check.json").write_text('{"passed": true}', encoding="utf-8")
                return 0

            with patch("tool_unrar.desktop.run_desktop", side_effect=run), \
                    patch("tool_unrar.self_check.run_self_check", return_value=0):
                self.assertEqual(desktop_main(["--data-dir", str(root), "--self-test"]), 0)
            self.assertTrue(json.loads((root / "desktop-check.json").read_text(encoding="utf-8"))["extraction_test"])
            self.assertEqual(private.read_bytes(), b"unchanged")

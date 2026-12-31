"""验证原生发布包和版本切换的任务边界。"""

import io
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
import unittest
import zipfile

from tool_unrar import __version__
from tool_unrar.remote import RemoteConfigError, host_from_mapping
from tool_unrar.ssh_native import workspace_bundle
from tool_unrar.release_files import RUNTIME_FILES
from tool_unrar.web_app import NativeWorkspaceUpdate


class NativeWorkspaceTests(unittest.TestCase):
    def test_same_version_retries_only_incomplete_offline_install(self):
        with patch.dict(sys.modules, fcntl=Mock()):
            from tool_unrar import native_workspace_runtime as runtime

        with tempfile.TemporaryDirectory() as tmp, patch.object(runtime, "wheel_tag", return_value="cp311-x86_64"):
            root = Path(tmp)
            state = {"release": "测试版本", "optional_packages": ""}
            folder = root / "releases" / state["release"] / "wheels"
            folder.mkdir(parents=True)
            self.assertFalse(runtime.needs_package_retry(root, state))
            wheel = folder / "av-test.whl"
            wheel.touch()
            self.assertTrue(runtime.needs_package_retry(root, state))
            identifier = runtime.package_id([wheel])
            state["optional_packages"] = identifier
            self.assertTrue(runtime.needs_package_retry(root, state))
            (root / "python-cp311-x86_64" / identifier).mkdir(parents=True)
            self.assertFalse(runtime.needs_package_retry(root, state))
            (folder / "tesserocr-test.whl").touch()
            self.assertTrue(runtime.needs_package_retry(root, state))

    def test_program_bundle_omits_user_settings_and_records(self):
        with zipfile.ZipFile(io.BytesIO(workspace_bundle(False))) as bundle:
            paths = set(bundle.namelist())
            self.assertEqual(paths, {"tool_unrar/" + name for name in RUNTIME_FILES})
            self.assertIn("tool_unrar/web/index.html", paths)
            self.assertIn("tool_unrar/native_workspace_rpc.py", paths)
            self.assertIn(__version__.encode(), bundle.read("tool_unrar/__init__.py"))
            self.assertFalse(any(path.endswith((".sqlite3", "config.json", "passwords.txt")) for path in paths))

    def test_extra_private_sources_are_not_transmitted(self):
        import shutil

        source = Path(__file__).resolve().parents[1] / "tool_unrar"
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "tool_unrar"
            for name in RUNTIME_FILES:
                target = directory / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, target)
            for extra in ["私人配置.py", "web/临时调试.js", "licenses/本机记录.txt"]:
                (directory / extra).write_bytes(b"private fixture")
            with patch("tool_unrar.ssh_native.source_directory", return_value=directory):
                payload = workspace_bundle.__wrapped__(False)
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                self.assertEqual(set(archive.namelist()), {"tool_unrar/" + name for name in RUNTIME_FILES})

    def test_upgrade_refuses_active_tasks_and_rejects_new_work_after_accepting(self):
        update = NativeWorkspaceUpdate("本机测试令牌")
        self.assertTrue(update.enter())
        self.assertFalse(update.prepare(lambda: False))
        update.leave()
        self.assertFalse(update.prepare(lambda: True))
        self.assertTrue(update.prepare(lambda: False))
        self.assertFalse(update.enter())

    def test_existing_ssh_profile_defaults_to_existing_workbench(self):
        source = {"address": "nas.example.invalid", "username": "tester", "password": "测试密码"}
        self.assertEqual(host_from_mapping(source).workspace_native_root, "")
        self.assertEqual(host_from_mapping({**source, "workspace_native_root": "~/.toolunrar"}).workspace_native_root,
                         "~/.toolunrar")
        with self.assertRaises(RemoteConfigError):
            host_from_mapping({**source, "workspace_native_root": "relative/workspace"})

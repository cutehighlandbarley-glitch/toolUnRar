"""验证原生发布包和版本切换的任务边界。"""

import io
import unittest
import zipfile

from tool_unrar import __version__
from tool_unrar.remote import RemoteConfigError, host_from_mapping
from tool_unrar.ssh_native import workspace_bundle
from tool_unrar.web_app import NativeWorkspaceUpdate


class NativeWorkspaceTests(unittest.TestCase):
    def test_program_bundle_omits_user_settings_and_records(self):
        with zipfile.ZipFile(io.BytesIO(workspace_bundle(False))) as bundle:
            paths = set(bundle.namelist())
            self.assertIn("tool_unrar/web/index.html", paths)
            self.assertIn("tool_unrar/native_workspace_rpc.py", paths)
            self.assertIn(__version__.encode(), bundle.read("tool_unrar/__init__.py"))
            self.assertFalse(any(path.endswith((".sqlite3", "config.json", "passwords.txt")) for path in paths))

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

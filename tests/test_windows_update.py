"""Windows 更新流程只使用临时文件和模拟响应，覆盖断网、等待任务、回退和版本匹配。"""

from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from scripts import windows_update_worker as worker
from tests.test_software_updates import DATA, NEXT, Response, published
from tool_unrar import __version__
from tool_unrar import software_updates as updates
from tool_unrar.config import save_settings, settings_from_mapping
from tool_unrar.desktop import DesktopService
from tool_unrar.github_releases import Release, ReleaseError
from tool_unrar.settings_file import atomic_json
from tool_unrar.update_download import DOWNLOAD_DIRECTORY, download_package
from tool_unrar.web_app import NativeWorkspaceUpdate
from tool_unrar import windows_update as windows


DESKTOP = "Windows-x64-Desktop"
SINGLE = DESKTOP + "-exe"
LAUNCHER = "Windows-x64-Launcher-exe"


def package(variant=SINGLE, data=DATA, version=NEXT):
    return Release.parse(published(version, variant, data), variant)


def wait_for(installer, status):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        state = installer.snapshot()
        if state["status"] == status:
            return state
        time.sleep(0.01)
    raise AssertionError(f"未进入预期状态 {status}，当前为 {installer.snapshot()}")


class UpdateTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.store = self.root / DOWNLOAD_DIRECTORY
        self.stage = self.root / "临时 程序"
        self.stage.mkdir()
        self.backup = self.root / "旧版备份"
        self.backup.mkdir()
        self.program = self.root / "自定名称.exe"

    def test_identify_packaged_entry_point_even_if_renamed(self):
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "_MEIPASS", str(self.stage), create=True), \
                patch.object(updates, "os", SimpleNamespace(name="nt")):
            self.assertEqual(updates.package_variant(updates.distribution()), LAUNCHER)
            with patch.object(sys, "_toolunrar_desktop", True, create=True):
                self.assertEqual(updates.package_variant(updates.distribution()), SINGLE)
            with patch.object(sys, "_MEIPASS", str(self.root / worker.RUNTIME)):
                self.assertEqual(updates.package_variant(updates.distribution()), DESKTOP)
        for name in ("source", "native", "NAS-linux-amd64"):
            self.assertEqual(updates.package_variant(name), name)

    def test_fixed_names_download_to_separate_versions(self):
        with patch("tool_unrar.update_download.open_package", side_effect=[Response(), Response(b"new")]):
            for release in (package(), package(data=b"new", version="82.0.1")):
                path = download_package(self.store, release, threading.Event(), lambda _: None)
                self.assertEqual(path, self.store / ("v" + release.version) / "toolUnRar-Desktop.exe")
            self.assertEqual(path.read_bytes(), b"new")
            self.assertEqual((self.store / ("v" + NEXT) / path.name).read_bytes(), DATA)

    def test_install_needs_current_verified_download_and_no_external_arguments(self):
        with patch.object(updates, "distribution", return_value="Windows-x64-Launcher"):
            client = updates.SoftwareUpdates(self.root / "config.json")
        self.addCleanup(client.close)
        installer = Mock()
        installer.snapshot.return_value = {"status": "idle"}
        client.installer = installer
        request = {"version": NEXT}
        with patch.object(updates, "fetch_latest", return_value=(published(variant=LAUNCHER), "")):
            state = client.check()
        self.assertTrue(state["can_install"] and state["single_exe"])
        with self.assertRaisesRegex(ReleaseError, "请先下载"):
            client.action("install", request)
        with patch("tool_unrar.update_download.open_package", return_value=Response()):
            path = client.download_latest(NEXT)
        for args in ({}, {"version": __version__}, {**request, "path": str(path)}, {**request, "args": [""]}):
            with self.assertRaises(ValueError):
                client.action("install", args)
        installer.start.assert_not_called()
        client.action("install", request)
        installer.start.assert_called_once_with(package(LAUNCHER), path)
        installer.snapshot.return_value = {"status": "waiting"}
        with self.assertRaisesRegex(ReleaseError, "正在准备"):
            client.action("download", request)
        client.action("cancel-install", {})
        installer.cancel.assert_called_once()
        installer.snapshot.return_value = {"status": "cancelled"}
        path.unlink()
        with self.assertRaisesRegex(ReleaseError, "请先下载"):
            client.action("install", request)

    def test_latest_release_rechecks_version_platform_and_fresh_digest(self):
        data = published(variant=SINGLE)
        with patch.object(worker, "fetch_latest", return_value=(data, "")) as fetch:
            for key, version in ((SINGLE, __version__), ("source", NEXT), ("Windows-x64-Launcher", NEXT)):
                with self.assertRaises(ValueError):
                    worker.latest_release(key, version)
            fetch.assert_not_called()
            self.assertEqual(worker.latest_release(SINGLE, NEXT), package())
            with self.assertRaisesRegex(ValueError, "正式版已变化"):
                worker.latest_release(SINGLE, "80.0.1")
            data["assets"][0].pop("digest")
            with self.assertRaises(ValueError):
                worker.latest_release(SINGLE, NEXT)

    def test_only_verified_bytes_may_run(self):
        release = package()
        cache = self.root / release.name
        cache.write_bytes(b"?" * release.size)
        with self.assertRaisesRegex(ValueError, "摘要"):
            worker.stage_package(cache, release, self.stage)
        (self.stage / release.name).unlink()
        cache.write_bytes(DATA)
        path = worker.stage_package(cache, release, self.stage)
        expected = worker.staged_digest(self.stage)
        cache.write_bytes(b"removed")
        self.assertEqual(path.read_bytes(), DATA)
        path.write_bytes(b"!" * release.size)
        self.assertNotEqual(worker.staged_digest(self.stage), expected)

    def test_desktop_archive_excludes_personal_files_and_rejects_unsafe_entries(self):
        for extra in ["../new", "_desktop_runtime/../config.json", "_desktop_runtime/a:b", "config.json",
                      "_desktop_runtime/a.", "a\\b", "第三方许可/../../bad"]:
            with self.subTest(extra=extra), BytesIO() as stream:
                with ZipFile(stream, "w") as archive:
                    archive.writestr(Path(package(DESKTOP).name).stem + "/" + extra, b"data")
                with self.assertRaises(ValueError):
                    worker.extract_runtime(stream, self.stage, package(DESKTOP))
        self.assertFalse((self.root / "new").exists())
        with BytesIO() as stream:
            with ZipFile(stream, "w") as archive:
                prefix = Path(package(DESKTOP).name).stem + "/"
                for member in (worker.PROGRAM, worker.RUNTIME + "/7z.exe", worker.RUNTIME + "/toolUnRar-Update.exe",
                               worker.RUNTIME + "/workspace_sources/tool_unrar/__init__.py", "使用说明.md", "第三方许可/说明"):
                    archive.writestr(prefix + member, DATA)
            release = package(DESKTOP, stream.getvalue())
            cache = self.root / release.name
            cache.write_bytes(stream.getvalue())
            self.assertEqual(worker.stage_package(cache, release, self.stage), self.stage / worker.PROGRAM)
        self.assertEqual({x.name for x in self.stage.iterdir()}, {worker.PROGRAM, worker.RUNTIME})

    def test_original_runtime_and_program_restored_on_launch_failure(self):
        self.program.write_bytes(b"old")
        incoming = self.stage / worker.PROGRAM
        incoming.write_bytes(b"new")
        for parent, version in [(self.root, b"old"), (self.stage, b"new")]:
            (parent / worker.RUNTIME).mkdir()
            (parent / worker.RUNTIME / "7z.exe").write_bytes(version)
        with self.assertRaises(OSError):
            worker.install(incoming, self.program, self.backup, Mock(side_effect=OSError()))
        self.assertEqual(self.program.read_bytes(), b"old")
        self.assertEqual((self.root / worker.RUNTIME / "7z.exe").read_bytes(), b"old")

    def test_program_lock_reverts_runtime_and_does_not_start_partial_update(self):
        self.program.write_bytes(b"old")
        incoming = self.stage / worker.PROGRAM
        incoming.write_bytes(b"new")
        for parent, version in [(self.root, b"old"), (self.stage, b"new")]:
            (parent / worker.RUNTIME).mkdir()
            (parent / worker.RUNTIME / "7z.exe").write_bytes(version)

        def replace(source, target):
            if source == incoming:
                raise PermissionError()
            source.replace(target)

        start = Mock()
        with patch.object(worker, "replace_retry", side_effect=replace), self.assertRaises(PermissionError):
            worker.install(incoming, self.program, self.backup, start)
        start.assert_not_called()
        self.assertEqual(self.program.read_bytes(), b"old")
        self.assertEqual((self.root / worker.RUNTIME / "7z.exe").read_bytes(), b"old")

    def test_successful_install_preserves_user_data_renamed_exe_and_original_backup(self):
        self.program.write_bytes(b"old")
        config = self.root / "config.json"
        config.write_bytes(b"existing")
        incoming = self.stage / worker.PROGRAM
        incoming.write_bytes(b"new")
        start = Mock()
        worker.install(incoming, self.program, self.backup, start)
        self.assertEqual(self.program.read_bytes(), b"new")
        self.assertEqual((self.backup / self.program.name).read_bytes(), b"old")
        self.assertEqual(config.read_bytes(), b"existing")
        start.assert_called_once()
        atomic_json(self.store / "install-result.json", {"program": self.program.name, "previous": "1.0.0",
                                                     "version": __version__, "backup": str(self.backup)})
        with patch.object(sys, "executable", str(self.program)):
            self.assertIn(str(self.backup), windows.last_result(self.store))
        self.assertFalse(windows.last_result(self.store))

    def test_copied_helper_must_match_bundled_program(self):
        helper = self.stage / windows.HELPER
        helper.write_bytes(DATA)
        copied = windows._copy_helper(self.store, helper)
        self.assertEqual(copied.read_bytes(), DATA)
        copied.write_bytes(b"other")
        with self.assertRaisesRegex(ReleaseError, "不一致"):
            windows._copy_helper(self.store, helper)

    def test_real_server_waits_for_scans_connections_and_paused_tasks(self):
        config = self.root / "config.json"
        settings = settings_from_mapping({}, self.root)
        save_settings(settings, config)
        settings.password_file.touch()
        service = DesktopService(config)
        self.addCleanup(service.close)
        with patch.object(updates, "distribution", return_value="Windows-x64-Launcher"):
            service.start(automatic_updates=False)
        server = service.server
        server.enable_windows_updates(Mock())
        self.assertTrue(server.updates.snapshot()["can_install"])
        self.assertFalse(server.update_busy())
        for progress in (server.operation_progress, server.ssh_connection_progress):
            operation = "a" * 32
            token = progress.begin(operation, "测试操作")
            try:
                self.assertFalse(server.native_update.prepare(server.update_busy))
            finally:
                progress.finish(operation, 200, {})
                progress.reset(token)
        with patch.object(server.controller, "queue_overview", return_value={"active_task_id": "暂停中"}):
            self.assertTrue(server.update_busy())
        with patch.object(server.netdisk_controller, "active_task_id", return_value="正在转存"):
            self.assertTrue(server.update_busy())
        with patch.object(server.remote_controller, "active_tasks", return_value={"tasks": ["SSH 任务"]}):
            self.assertTrue(server.update_busy())
        self.assertTrue(server.native_update.prepare(server.update_busy))
        server.native_update.reset()
        self.assertFalse(server.update_busy())

    def test_cancel_while_waiting_keeps_old_program_and_allows_new_tasks(self):
        gate = NativeWorkspaceUpdate("")
        self.assertTrue(gate.enter())
        stop, commit = Mock(), Mock()

        @contextmanager
        def helper(*_):
            yield commit

        installer = windows.WindowsInstaller(lambda: gate.prepare(lambda: False), gate.reset, stop)
        with patch.object(windows, "start_helper", helper):
            installer.start(package(), self.stage)
            wait_for(installer, "waiting")
            with self.assertRaises(ReleaseError):
                installer.start(package(), self.stage)
            installer.cancel()
            wait_for(installer, "cancelled")
        gate.leave()
        self.assertTrue(gate.enter())
        gate.leave()
        stop.assert_not_called()
        commit.assert_not_called()

    def test_reservation_follows_active_tasks_and_rejects_new_work_during_handover(self):
        gate = NativeWorkspaceUpdate("")
        busy = threading.Event()
        busy.set()
        steps = []
        finished = threading.Event()

        @contextmanager
        def helper(*_):
            yield lambda: steps.append(("install", gate.enter()))

        def stop():
            steps.append(("stop", gate.enter()))
            finished.set()

        installer = windows.WindowsInstaller(lambda: gate.prepare(busy.is_set), gate.reset, stop)
        with patch.object(windows, "start_helper", helper):
            installer.start(package(), self.stage)
            wait_for(installer, "waiting")
            busy.clear()
            self.assertTrue(finished.wait(timeout=5))
        self.assertEqual(steps, [("install", False), ("stop", False)])
        self.assertEqual(installer.snapshot()["status"], "restarting")

    def test_helper_error_releases_gate_without_stopping_program(self):
        gate = NativeWorkspaceUpdate("")
        stop = Mock()

        @contextmanager
        def helper(*_):
            yield Mock(side_effect=BrokenPipeError())

        installer = windows.WindowsInstaller(lambda: gate.prepare(lambda: False), gate.reset, stop)
        with patch.object(windows, "start_helper", helper):
            installer.start(package(), self.stage)
            wait_for(installer, "failed")
        self.assertTrue(gate.enter())
        gate.leave()
        stop.assert_not_called()

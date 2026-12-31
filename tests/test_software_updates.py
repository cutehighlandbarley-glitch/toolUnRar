"""用临时数据与可控响应核对版本查询、下载和界面设置，绝不访问真实账户。"""

from contextlib import redirect_stdout, redirect_stderr
import hashlib
from http.client import HTTPConnection
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from tool_unrar import __version__, cli
from tool_unrar.config import load_settings, save_settings, settings_from_mapping
from tool_unrar.desktop import DesktopService
from tool_unrar.github_releases import (
    LATEST_API, MAX_METADATA_SIZE, MAX_PACKAGE_SIZE, RELEASES, Release, ReleaseError,
    _ReleaseRedirect, fetch_latest, package_name, version_key,
)
from tool_unrar.managed_paths import application_paths
from tool_unrar.settings_file import SettingsFile
from tool_unrar.software_updates import CHECK_INTERVAL, SoftwareUpdates, distribution
from tool_unrar.update_download import DOWNLOAD_DIRECTORY, download_package


NEXT = f"{version_key(__version__)[0] + 1}.0.0"
DATA = b"test zip content"


def published(version=NEXT, variant="source", payload=DATA):
    name = package_name(version, variant)
    return {
        "tag_name": f"v{version}", "draft": False, "prerelease": False,
        "body": "改进大批量解压", "published_at": "2026-12-30T14:00:00Z",
        "assets": [{"name": name, "state": "uploaded", "size": len(payload),
                    "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
                    "browser_download_url": f"{RELEASES}/download/v{version}/{name}"}],
    }


class Response(BytesIO):
    def __init__(self, data=DATA, *, status=200, **headers):
        super().__init__(data)
        self.status = status
        self.headers = headers


class ReleaseTests(unittest.TestCase):
    def test_version_comparison_is_numeric_and_stable_only(self):
        self.assertGreater(version_key("5.10.0"), version_key("5.9.99"))
        self.assertLess(version_key("5.27.11"), version_key("5.28.1"))
        for value in ["5.1", "05.1.1", "1.2.3-beta", "1.2.x", "1.2.-1", "../0", None, 123]:
            with self.subTest(value=value), self.assertRaises(ReleaseError):
                version_key(value)
        for fields in ({"draft": True}, {"prerelease": True}, {"assets": {}}, {"tag_name": NEXT},
                       {"tag_name": "v1.2.3/../bad"}, {"draft": 0}):
            with self.assertRaises(ReleaseError):
                Release.parse({**published(), **fields}, "source")

    def test_only_real_assets_for_the_selected_platform_are_used(self):
        for variant in ("source", "Windows-x64-Desktop", "Windows-x64-Launcher", "NAS-linux-amd64"):
            release = Release.parse(published(variant=variant), variant)
            self.assertIn(variant, release.name)
            self.assertEqual(release.sha256, hashlib.sha256(DATA).hexdigest())
            self.assertTrue(release.download_url.startswith(RELEASES))
        self.assertFalse(Release.parse(published(), "Windows-x64-Desktop").download_url)
        for fields in ({"browser_download_url": "https://example.org/other.zip"}, {"size": True}, {"state": "new"},
                       {"size": MAX_PACKAGE_SIZE + 1}, {"size": -1}, {"name": "../example.zip"}):
            record = published()
            record["assets"][0].update(fields)
            self.assertFalse(Release.parse(record, "source").download_url)
        record = published()
        record["assets"][0]["digest"] = "sha256:bad"
        self.assertFalse(Release.parse(record, "source").sha256)

    def test_no_rewriting_release_api_or_redirect_to_arbitrary_hosts(self):
        handler = _ReleaseRedirect()
        url = "https://release-assets.githubusercontent.com/shared/file?signature=example"
        start = Request(f"{RELEASES}/download/v1.0.0/file.zip")
        self.assertEqual(handler.redirect_request(start, None, 302, "", {}, url).full_url, url)
        for origin, target in [(Request(LATEST_API), url), (start, "http://github.com/data"),
                               (start, "https://github.com.example.org/data"), (start, "https://github.com:8443/a"),
                               (start, "https://name@github.com/data"), (start, "https://127.0.0.1/data")]:
            with self.assertRaises(ReleaseError):
                handler.redirect_request(origin, None, 302, "", {}, target)

    def test_fetch_limits_and_revalidation(self):
        body = json.dumps(published()).encode()
        with patch("tool_unrar.github_releases._get", return_value=Response(body, ETag='W/"test"')) as get:
            meta, etag = fetch_latest('bad\r\nX-Test: yes')
            self.assertEqual(meta, published())
            self.assertEqual(etag, 'W/"test"')
            self.assertEqual(get.call_args.args, (LATEST_API,))
            self.assertEqual(get.call_args.kwargs, {"Accept": "application/vnd.github+json"})
        with patch("tool_unrar.github_releases._get", side_effect=HTTPError(LATEST_API, 304, "", {}, None)) as get:
            self.assertEqual(fetch_latest(etag), (None, etag))
            self.assertEqual(get.call_args.kwargs["If-None-Match"], etag)
        for payload in (b"invalid", b" " * (MAX_METADATA_SIZE + 1), b"\xff"):
            with patch("tool_unrar.github_releases._get", return_value=Response(payload)):
                with self.assertRaises(ReleaseError):
                    fetch_latest()
        for error in (URLError("sensitive-host"), HTTPError(LATEST_API, 403, "", {}, None),
                      HTTPError(LATEST_API, 404, "", {}, None), HTTPError(LATEST_API, 503, "", {}, None)):
            with patch("tool_unrar.github_releases._get", side_effect=error):
                with self.assertRaises(ReleaseError) as caught:
                    fetch_latest()
                self.assertNotIn("sensitive-host", str(caught.exception))

    def test_nas_package_is_not_offered_on_arm_or_ssh(self):
        runtime = SimpleNamespace(native_identity="")
        with patch.dict(os.environ, TOOL_UNRAR_CONTAINER="1"):
            with patch("platform.machine", return_value="aarch64"):
                self.assertEqual(distribution(runtime), "source")
            with patch("platform.machine", return_value="x86_64"):
                self.assertEqual(distribution(runtime), "NAS-linux-amd64")
                self.assertEqual(distribution(SimpleNamespace(native_identity="ssh")), "native")


class SoftwareUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.config = self.root / "config.json"
        self.directory = self.root / DOWNLOAD_DIRECTORY
        self.settings = settings_from_mapping({"target_paths": []}, self.root)
        save_settings(self.settings, self.config)
        env = patch.dict(os.environ, TOOL_UNRAR_NO_UPDATE_CHECK="0")
        env.start()
        self.addCleanup(env.stop)
        self.fetch = patch("tool_unrar.software_updates.fetch_latest", return_value=(published(), '"a"'))
        self.remote = self.fetch.start()
        self.addCleanup(self.fetch.stop)
        self.client = self.create_client()
        self.release = Release.parse(published(), "source")

    def create_client(self, *args, **kwargs):
        result = SoftwareUpdates(self.config, *args, **kwargs)
        self.addCleanup(result.close)
        return result

    def test_prefers_newer_versions_only_and_caches_across_restarts(self):
        self.assertTrue(self.client.snapshot()["due"])
        self.assertTrue(self.client.check(automatic=True)["available"])
        again = self.create_client()
        self.assertFalse(again.check(automatic=True)["due"])
        self.remote.assert_called_once()
        self.remote.return_value = None, '"a"'
        with patch("time.time", return_value=time.time() + CHECK_INTERVAL + 1):
            self.assertEqual(again.check(automatic=True)["latest"], NEXT)
            self.remote.assert_called_with('"a"')
        for version in (__version__, "0.1.0"):
            self.remote.return_value = published(version), '"b"'
            self.assertFalse(again.check()["available"])
            with self.assertRaises(ValueError):
                again.action("download", {"version": version})

    def test_preferences_survive_unrelated_config_saves_and_skip_one_version_only(self):
        file = SettingsFile(self.config)
        file.section("interface").write({"compact": True})
        self.client.check()
        self.client.configure({"automatic": False, "ignore": NEXT})
        save_settings(load_settings(self.config), self.config)
        self.assertTrue(file.section("interface").read()["compact"])
        second = self.create_client()
        self.assertTrue(second.snapshot()["ignored"])
        self.assertFalse(second.snapshot()["automatic"])
        self.remote.return_value = published(NEXT[:-1] + "1"), '"next"'
        self.assertFalse(second.check()["ignored"])
        self.assertTrue(second.configure({"automatic": True})["automatic"])
        for payload in ({"automatic": "true"}, {"ignore": NEXT}, {"url": "test"}, {}):
            with self.assertRaises(ValueError):
                second.configure(payload)

    def test_offline_last_success_is_retained_and_manual_check_is_available(self):
        self.client.check()
        self.remote.side_effect = ReleaseError("暂时无法检查")
        state = self.client.check()
        self.assertEqual(state["latest"], NEXT)
        self.assertIn("暂时", state["error"])
        self.client.check(automatic=True)
        self.assertEqual(self.remote.call_count, 2)
        self.client.cache.write_text("[]", encoding="utf-8")
        offline = self.create_client()
        self.assertTrue(offline.snapshot()["due"])
        self.assertFalse(offline.check()["due"])
        self.assertFalse(offline.check(automatic=True)["latest"])
        self.assertEqual(self.remote.call_count, 3)
        self.remote.side_effect = None
        self.assertTrue(offline.check()["available"])

    def test_disabled_and_ssh_do_not_make_automatic_requests(self):
        with patch.dict(os.environ, TOOL_UNRAR_NO_UPDATE_CHECK="1"):
            disabled = self.create_client()
        self.assertFalse(disabled.check(automatic=True)["automatic"])
        self.assertFalse(self.create_client(automatic=False).check(automatic=True)["due"])
        native = self.create_client(SimpleNamespace(native_identity="test"))
        self.assertFalse(native.check()["available"])
        self.remote.assert_not_called()
        with self.assertRaises(ValueError):
            native.action("download", {"version": NEXT})
        self.assertTrue(disabled.check()["available"])

    def test_concurrent_check_does_not_block_settings_or_fetch_twice(self):
        entered, finish = threading.Event(), threading.Event()

        def hold_request(_):
            entered.set()
            finish.wait(4)
            return published(), '"test"'

        self.remote.side_effect = hold_request
        worker = threading.Thread(target=self.client.check)
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.client.check()["checking"])
            self.assertFalse(self.client.configure({"automatic": False})["automatic"])
            self.remote.assert_called_once()
        finally:
            finish.set()
            worker.join(4)
        self.assertTrue(self.client.snapshot()["available"])
        self.assertFalse(self.client.snapshot()["automatic"])

    def test_valid_package_and_duplicate_are_verified_without_overwriting(self):
        self.assertIn(self.directory, application_paths(self.config))
        self.client.check()
        with patch("tool_unrar.update_download.open_package", return_value=Response()) as fetch:
            path = self.client.download_latest(NEXT)
            self.assertEqual(path.read_bytes(), DATA)
            self.assertEqual(self.client.ready_directory(), self.directory)
            modified = path.stat().st_mtime_ns
            self.assertEqual(self.client.download_latest(NEXT), path)
            self.assertEqual(path.stat().st_mtime_ns, modified)
            fetch.assert_called_once()
            other = b"?" * len(DATA)
            path.write_bytes(other)
            with self.assertRaises(ReleaseError):
                self.client.download_latest(NEXT)
            self.assertEqual(path.read_bytes(), other)

    def test_partial_wrong_oversized_and_cancelled_packages_leave_nothing(self):
        for reply in [Response(b"x"), Response(b"?" * len(DATA)), Response(DATA + b"extra"),
                      Response(status=206), Response(**{"Content-Length": "1"})]:
            with patch("tool_unrar.update_download.open_package", return_value=reply):
                with self.assertRaises(ReleaseError):
                    download_package(self.directory, self.release, threading.Event(), lambda _: None)
                self.assertEqual(list(self.directory.iterdir()), [])
        cancel = threading.Event()
        with patch("tool_unrar.update_download.open_package", return_value=Response()):
            with self.assertRaises(InterruptedError):
                download_package(self.directory, self.release, cancel, lambda _: cancel.set())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_download_does_not_replace_a_concurrent_file(self):
        target = self.directory / self.release.name
        with patch("tool_unrar.update_download.open_package", return_value=Response()):
            with self.assertRaises(FileExistsError):
                download_package(self.directory, self.release, threading.Event(), lambda _: target.write_bytes(b"other"))
        self.assertEqual(target.read_bytes(), b"other")
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_client_cannot_supply_a_url_and_missing_digest_is_not_trusted(self):
        meta = published()
        meta["assets"][0].pop("digest")
        self.remote.return_value = meta, '"none"'
        self.client.check()
        for action, payload in [("check", {"url": "anything"}), ("download", {"version": NEXT}),
                                ("download", {"version": NEXT, "url": "anything"}), ("download", {})]:
            with self.assertRaises(ValueError):
                self.client.action(action, payload)
        self.assertFalse(self.directory.exists())

    def test_cli_maintenance_does_not_run_an_extraction(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch.object(cli, "_run_cli") as extract:
            args = ["--config", str(self.config)]
            self.assertEqual(cli.main(args + ["--check-update"]), 0)
            with patch("tool_unrar.update_download.open_package", return_value=Response()):
                self.assertEqual(cli.main(args + ["--download-update"]), 0)
            self.remote.side_effect = ReleaseError("网络不可用")
            self.assertEqual(cli.main(args + ["--check-update"]), 2)
            extract.assert_not_called()
        self.assertIn("SHA-256", out.getvalue())
        self.assertIn("网络不可用", err.getvalue())
        self.assertFalse(self.settings.password_file.exists())

    def test_authenticated_http_actions_share_cache_and_keep_health_separate(self):
        self.settings.password_file.touch()
        service = DesktopService(self.config)
        self.addCleanup(service.close)
        service.start()

        def call(path, data=None, authenticated=True):
            connection = HTTPConnection("127.0.0.1", service.server.server_port, timeout=4)
            headers = {"Content-Type": "application/json"}
            if authenticated:
                headers["X-Tool-Token"] = service.server.session_token
            try:
                body = None if data is None else json.dumps(data).encode()
                connection.request("GET" if body is None else "POST", path, body, headers)
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        self.assertEqual(call("/api/updates", authenticated=False)[0], 403)
        self.assertEqual(call("/api/updates/check", {}, authenticated=False)[0], 403)
        self.assertEqual(call("/api/updates/install", {"version": NEXT}, authenticated=False)[0], 403)
        self.assertTrue(call("/api/updates")[1]["due"])
        self.assertFalse(call("/api/updates")[1]["can_install"])
        self.remote.assert_not_called()
        for _ in range(2):
            self.assertEqual(call("/api/updates/check", {"automatic": True})[1]["latest"], NEXT)
        self.remote.assert_called_once()
        self.assertEqual(call("/api/updates/install", {"version": NEXT})[0], 400)
        self.assertEqual(call("/api/updates/cancel-install", {})[0], 400)
        self.assertEqual(call("/api/updates/preferences", {"automatic": 1})[0], 400)
        self.assertEqual(call("/api/updates/open", {})[0], 400)
        self.assertEqual(call("/api/updates/download", {"version": "1.0.0"})[0], 400)
        self.assertEqual(call("/api/health")[1]["status"], "ok")

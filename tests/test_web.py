"""本机网页服务、鉴权和异步任务接口测试。"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from pathlib import Path
from types import SimpleNamespace
from typing import List, Tuple
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from tool_unrar.backend import ArchiveBackend
from tool_unrar.cleanup import MAX_PATTERN_LENGTH, MAX_RULE_COUNT, CleanupService, RecycleBin
from tool_unrar.config import load_settings
from tool_unrar.models import (
    AppSettings,
    CancellationToken,
    CommandResult,
    OverwriteMode,
    PasswordCandidate,
    PasswordCheck,
    PasswordCheckStatus,
)
from tool_unrar.netdisk import FetchedWebsite, NetdiskSettings
from tool_unrar.password_stats import PasswordStatistics, PasswordStatisticsError
from tool_unrar.web_app import (
    create_web_server,
    local_web_url,
    settings_to_web_mapping,
)


class WebFakeBackend(ArchiveBackend):
    """用于网页异步任务测试的可预测后端。"""

    def __init__(self, correct_password: str) -> None:
        self.correct_password = correct_password
        self.attempts: List[Tuple[str, str]] = []

    def test_password(
        self,
        archive: Path,
        candidate: PasswordCandidate,
        cancellation: CancellationToken,
    ) -> PasswordCheck:
        self.attempts.append((archive.name, candidate.value))
        status = (
            PasswordCheckStatus.MATCH
            if candidate.value == self.correct_password
            else PasswordCheckStatus.MISMATCH
        )
        return PasswordCheck(status)

    def extract(
        self,
        archive: Path,
        destination: Path,
        candidate: PasswordCandidate,
        overwrite_mode: OverwriteMode,
        cancellation: CancellationToken,
    ) -> CommandResult:
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "extracted.txt").write_text("ok", encoding="utf-8")
        return CommandResult(return_code=0)


class WebTemporaryRecycleBin(RecycleBin):
    """把测试候选项限制在临时目录内并执行可验证移除。"""

    def __init__(self, allowed_root: Path) -> None:
        self.allowed_root = allowed_root.resolve()

    def move(self, path: Path) -> None:
        path.relative_to(self.allowed_root)
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(str(path))
        else:
            path.unlink()


class WebFakeNetdiskFetcher:
    """为网页接口返回固定的百度分享页面。"""

    def __init__(self) -> None:
        self.fetch_count = 0

    def fetch(self, source_url: str) -> FetchedWebsite:
        self.fetch_count += 1
        return FetchedWebsite(
            source_url,
            source_url,
            "测试资源页",
            (
                "https://pan.baidu.com/s/1WebDemo 提取码：B2c3 "
                "解压码：archive-secret"
            ),
        )


class WebFakeNetdiskConnector:
    """模拟已完成 OAuth 的 bdpan 连接器。"""

    @staticmethod
    def effective_mode(settings: NetdiskSettings) -> str:
        return "wsl" if settings.connector_mode == "auto" else settings.connector_mode

    def status(self, settings: NetdiskSettings) -> dict:
        return {
            "mode": self.effective_mode(settings),
            "available": True,
            "authenticated": True,
            "state": "connected",
            "message": "OAuth 已连接",
            "username": "网页测试账号",
        }

    def launch_login(self, settings: NetdiskSettings) -> dict:
        return {"launched": True, "message": "已打开测试登录终端"}

    def begin_oauth(self, settings: NetdiskSettings) -> dict:
        return {
            "auth_url": "https://openapi.baidu.com/oauth/2.0/authorize?client_id=test",
            "expires_in": 600,
            "message": "测试授权链接已生成",
        }

    def complete_oauth(
        self,
        settings: NetdiskSettings,
        authorization_code: str,
    ) -> dict:
        if len(authorization_code) != 32:
            raise ValueError("授权码长度无效")
        return {
            "message": "测试 OAuth 登录成功",
            "connector": self.status(settings),
        }

    def transfer(
        self,
        settings: NetdiskSettings,
        share_url: str,
        extraction_code: str,
    ) -> dict:
        return {
            "success": True,
            "status": "success",
            "message": "转存成功",
            "remote_path": "website-imports/demo.txt",
            "file_count": 1,
        }


class LocalWebServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.archive = self.root / "protected.7z"
        self.archive.touch()
        self.password_file = self.root / "passwords.txt"
        self.password_file.write_text("wrong\ncorrect\n", encoding="utf-8")
        self.config_path = self.root / "config.json"
        self.settings = AppSettings(
            target_path=self.root,
            extensions=(".7z",),
            excluded_extensions=(".zip",),
            include_extensionless_files=True,
            password_file=self.password_file,
            output_directory=self.root / "output",
            extract_generated_archives=True,
        )
        self.backend = WebFakeBackend("correct")
        self.server = create_web_server(
            self.settings,
            self.config_path,
            backend_factory=lambda _: self.backend,
            cleanup_service=CleanupService(
                recycle_bin=WebTemporaryRecycleBin(self.root)
            ),
            folder_monitor_start_worker=False,
        )
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()
        self.base_url = "http://127.0.0.1:{0}".format(
            self.server.server_address[1]
        )
        self.opener = build_opener(ProxyHandler({}))
        self.netdisk_fetcher = WebFakeNetdiskFetcher()
        self.server.netdisk_controller.fetcher = self.netdisk_fetcher
        self.server.netdisk_controller.connector = WebFakeNetdiskConnector()

    def tearDown(self) -> None:
        self.server.controller.cancel_current()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary_directory.cleanup()

    def request(
        self,
        path: str,
        method: str = "GET",
        payload: object = None,
        authorized: bool = True,
    ) -> Tuple[int, dict, object]:
        headers = {}
        if authorized:
            headers["X-Tool-Token"] = self.server.session_token
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(
            self.base_url + path,
            data=body,
            headers=headers,
            method=method,
        )
        response = self.opener.open(request, timeout=5)
        raw = response.read()
        content_type = response.headers.get("Content-Type", "")
        parsed = (
            json.loads(raw.decode("utf-8"))
            if content_type.startswith("application/json")
            else raw.decode("utf-8")
        )
        return response.status, response.headers, parsed

    def upload_sample(
        self, file_name: str, content: bytes
    ) -> Tuple[int, dict, object]:
        """向本机样本接口发送原始文件流。"""

        request = Request(
            self.base_url + "/api/cleanup/sample",
            data=content,
            headers={
                "X-Tool-Token": self.server.session_token,
                "X-File-Name": quote(file_name),
                "Content-Type": "application/octet-stream",
            },
            method="POST",
        )
        response = self.opener.open(request, timeout=5)
        return (
            response.status,
            response.headers,
            json.loads(response.read().decode("utf-8")),
        )

    def test_static_page_and_api_authorization(self) -> None:
        status, headers, page = self.request("/", authorized=False)
        self.assertEqual(status, 200)
        self.assertIn("文件处理工作台", page)
        self.assertIn("垃圾清理", page)
        self.assertIn("网盘转存", page)
        self.assertIn('id="netdisk-view"', page)
        self.assertIn('id="netdisk-source-url"', page)
        self.assertIn('id="netdisk-force-refresh"', page)
        self.assertIn('id="netdisk-login-button"', page)
        self.assertIn('id="netdisk-oauth-panel"', page)
        self.assertIn('id="netdisk-oauth-code"', page)
        self.assertIn('id="netdisk-oauth-complete-button"', page)
        self.assertIn('id="website-account-panel"', page)
        self.assertIn('id="website-account-origin"', page)
        self.assertIn('id="website-account-password"', page)
        self.assertIn('id="netdisk-link-list"', page)
        self.assertIn('id="netdisk-history-list"', page)
        self.assertIn('id="netdisk-scan-history-list"', page)
        self.assertIn("本次运行记录", page)
        self.assertIn("转存记录", page)
        self.assertIn("网页解析记录", page)
        self.assertIn("百度提取码和压缩包解压密码", page)
        self.assertNotIn('id="password-book-content"', page)
        self.assertNotIn('id="save-password-book-button"', page)
        self.assertIn('<ol id="password-statistics-list"', page)
        self.assertIn('id="excluded-extensions"', page)
        self.assertIn('<ul id="extensions"', page)
        self.assertIn('<ul id="excluded-extensions"', page)
        self.assertIn('src="/extension-lists.js"', page)
        self.assertIn('src="/folder-lists.js"', page)
        self.assertIn('src="/workspace-layout.js"', page)
        self.assertIn('href="/ui-theme.css"', page)
        self.assertEqual(page.count('id="folder-list-template"'), 1)
        for identifier in ("target-path", "remote-target-path", "queue-targets"):
            self.assertIn(f'data-folder-list="{identifier}"', page)
        for slot in ("extract", "cleanup", "tools"):
            self.assertIn(f'data-shared-folder-slot="{slot}"', page)
        self.assertIn('id="extension-add-button"', page)
        self.assertIn('id="excluded-extension-add-button"', page)
        self.assertIn('<ul id="cleanup-file-patterns"', page)
        self.assertIn('<ul id="cleanup-directory-patterns"', page)
        self.assertIn('id="cleanup-file-rule-add"', page)
        self.assertIn('id="cleanup-directory-rule-add"', page)
        self.assertNotIn('<textarea\n                    id="cleanup-file-patterns"', page)
        self.assertIn('id="include-extensionless-files"', page)
        self.assertIn('id="extract-generated-archives"', page)
        self.assertIn(
            'id="delete-after-success" type="checkbox" checked', page
        )
        self.assertNotIn('id="password-file"', page)
        self.assertIn('id="junk-sample-input"', page)
        self.assertIn('id="pick-local-junk-samples-button"', page)
        self.assertIn('id="local-junk-learn-state"', page)
        self.assertIn('id="junk-log-list"', page)
        self.assertIn('id="junk-overview-signatures"', page)
        self.assertIn('id="junk-overview-matches"', page)
        self.assertIn('id="library-samples-tab"', page)
        self.assertIn('id="workspace-records"', page)
        self.assertNotIn('id="workspace-records-mode"', page)
        self.assertIn('id="workspace-run-records"', page)
        self.assertIn('id="library-quarantine-tab"', page)
        self.assertIn('id="quarantine-item-list"', page)
        self.assertIn('id="restore-quarantine-button"', page)
        self.assertIn('id="purge-quarantine-button"', page)
        self.assertIn('id="monitor-enabled"', page)
        self.assertIn('id="monitor-candidate-list"', page)
        self.assertIn('id="process-monitor-button"', page)
        self.assertIn('id="monitor-search"', page)
        self.assertIn('id="monitor-status-filter"', page)
        self.assertIn('id="junk-quarantine-state"', page)
        self.assertIn('id="quick-navigation"', page)
        self.assertIn('id="settings-save-state"', page)
        self.assertIn('id="cleanup-save-state"', page)
        self.assertIn('id="open-quarantine-button"', page)
        self.assertIn('id="quarantine-search"', page)
        self.assertIn('id="quarantine-status-filter"', page)
        self.assertIn('id="global-file-drop-overlay"', page)
        self.assertIn('id="global-file-drop-state"', page)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])

        status, _, script = self.request("/app.js", authorized=False)
        self.assertEqual(status, 200)
        self.assertNotIn("sessionToken", script)
        self.assertNotIn("X-Tool-Token", script)
        self.assertNotIn("window.alert", script)
        self.assertNotIn("window.confirm", script)
        self.assertNotIn("requireSecondClick", script)
        self.assertNotIn("window.confirm", script)
        self.assertIn("target_paths: folderEditors.extract.values", script)
        self.assertIn("target_paths: folderEditors.cleanup.values", script)
        self.assertIn("target_paths: folderEditors.tools.values", script)
        status, _, folder_script = self.request("/folder-lists.js", authorized=False)
        self.assertEqual(status, 200)
        self.assertIn("class FolderListEditor", folder_script)
        status, _, layout_script = self.request("/workspace-layout.js", authorized=False)
        self.assertEqual(status, 200)
        self.assertIn("const WorkspaceLayout", layout_script)
        status, headers, theme = self.request("/ui-theme.css", authorized=False)
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("Content-Type", ""))
        self.assertIn(".workspace-status", theme)
        self.assertIn("scheduleSettingsAutoSave", script)
        self.assertIn("scheduleCleanupAutoSave", script)
        self.assertIn("applyMonitorFilters", script)
        self.assertIn("applyQuarantineFilters", script)
        self.assertIn("/api/cleanup/quarantine/open", script)
        self.assertIn("showGlobalFileDropOverlay", script)
        self.assertIn("showJunkSampleWorkspace", script)
        self.assertIn("loadNetdiskOverview", script)
        self.assertIn("renderNetdiskLinks", script)
        self.assertIn("/api/netdisk/scan", script)
        self.assertIn("/api/netdisk/transfer", script)
        self.assertIn("/api/folder-tools/scan", script)
        self.assertIn("/api/folder-tools/apply", script)
        self.assertIn('id="tools-view"', page)
        self.assertIn('id="folder-tool-naming"', page)
        self.assertIn('id="password-quick-add-input"', page)
        self.assertNotIn('id="password-book-content"', page)
        self.assertNotIn('id="password-visibility-button"', page)
        self.assertNotIn("is-masked", page)
        self.assertNotIn("setPasswordVisibility", script)
        self.assertIn('id="connection-banner"', page)
        self.assertIn('id="compact-mode-button"', page)
        self.assertIn('id="check-seven-zip-button"', page)
        self.assertIn('id="history-search"', page)
        self.assertIn('id="junk-signature-search"', page)
        self.assertIn("addPasswordFromQuickInput", script)
        self.assertIn("applyJunkSignatureFilter", script)
        self.assertIn("updateFolderEditorControls", script)
        self.assertIn("folderEditors.extract.commitDraft", script)
        self.assertIn('key === "enter"', script)
        self.assertIn("/api/netdisk/oauth/start", script)
        self.assertIn("/api/netdisk/oauth/complete", script)
        self.assertIn("result.password_book?.added", script)
        self.assertIn("/api/netdisk/accounts", script)
        self.assertIn("/api/netdisk/account/delete", script)
        self.assertIn('document.addEventListener("drop"', script)
        self.assertIn("/api/cleanup/library/learn-samples", script)
        self.assertIn("勾选扫描结果后可直接清理", page)
        self.assertIn('id="toast-region"', page)
        self.assertIn('role="status"', page)
        self.assertIn('data-folder-label="任务目录（全局共享）"', page)
        self.assertIn('data-append-lines="true"', page)
        self.assertIn('id="extraction-history-list"', page)
        self.assertIn('id="refresh-history-button"', page)
        self.assertIn('id="log-auto-follow" type="checkbox" checked', page)
        self.assertIn('id="log-count-success"', page)
        self.assertIn('id="log-count-failed"', page)
        self.assertIn('id="live-log-activity"', page)
        self.assertIn('data-log-filter="process"', page)
        self.assertIn("selectLiveLogFilter", script)
        self.assertIn("updateLiveLogSummary", script)
        self.assertIn("fillFolderMonitor", script)
        self.assertIn("fillQuarantineOverview", script)
        self.assertIn("checkServiceHealth", script)
        self.assertIn("ensureFeatureLoaded", script)
        self.assertIn("scheduleHistorySearch", script)
        self.assertIn('src="/extraction-history.js"', page)
        status, _, history_script = self.request("/extraction-history.js", authorized=False)
        self.assertEqual(status, 200)
        self.assertIn("loadExtractionHistory", history_script)
        self.assertIn("historyFiles", history_script)
        status, _, history_page = self.request("/api/history?view=runs&limit=12&q=example")
        self.assertEqual(status, 200)
        self.assertEqual(history_page["matched"], 0)
        self.assertEqual(history_page["runs"], [])
        with self.assertRaises(HTTPError) as invalid:
            self.request("/api/history?view=files&limit=50")
        self.assertEqual(invalid.exception.code, 400)

        status, _, health = self.request("/api/health", authorized=False)
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        self.assertTrue(health["version"])

        with self.assertRaises(HTTPError) as context:
            self.request("/api/config", authorized=False)
        self.assertEqual(context.exception.code, 403)
        with self.assertRaises(HTTPError) as context:
            self.request("/api/history", authorized=False)
        self.assertEqual(context.exception.code, 403)
        with self.assertRaises(HTTPError) as context:
            self.request("/api/backend/status", authorized=False)
        self.assertEqual(context.exception.code, 403)

        status, _, settings = self.request("/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(settings["target_path"], str(self.root))
        self.assertEqual(settings["target_paths"], [str(self.root)])
        self.assertEqual(settings["extensions"], [".7z"])
        self.assertEqual(settings["excluded_extensions"], [".zip"])
        self.assertTrue(settings["include_extensionless_files"])
        self.assertTrue(settings["extract_generated_archives"])
        self.assertNotIn("password_file", settings)

        status, _, backend = self.request("/api/backend/status")
        self.assertEqual(status, 200)
        self.assertTrue(backend["available"])
        self.assertEqual(backend["version"], "测试后端")

    def test_backend_probe_is_hidden_cached_and_refreshable(self) -> None:
        """重复读取不反复启动 7-Zip，文件变化、缓存过期和主动检测会重查。"""

        executable = self.root / "7z.exe"
        executable.write_bytes("测试后端".encode("utf-8"))
        self.server.controller._backend_factory = lambda _: SimpleNamespace(executable=executable)
        completed = subprocess.CompletedProcess([str(executable)], 0, "7-Zip 测试版本", "")
        with patch("tool_unrar.web_app.subprocess.run", return_value=completed) as runner, patch(
            "tool_unrar.web_app.background_process_options", return_value={"creationflags": 0x08000000},
        ):
            self.assertTrue(self.request("/api/backend/status")[2]["available"])
            self.request("/api/backend/status")
            self.assertEqual(runner.call_count, 1)
            self.request("/api/backend/status?refresh=1")
            self.assertEqual(runner.call_count, 2)
            executable.write_bytes("新版本后端数据".encode("utf-8"))
            self.request("/api/backend/status")
            self.assertEqual(runner.call_count, 3)
            self.server.controller._backend_status_at -= 301
            self.request("/api/backend/status")
            self.assertEqual(runner.call_count, 4)
            self.assertEqual(runner.call_args.kwargs["creationflags"], 0x08000000)
            runner.side_effect = subprocess.TimeoutExpired([str(executable)], 5)
            self.assertFalse(self.request("/api/backend/status?refresh=1")[2]["available"])
            self.assertIsNone(self.server.controller._backend_status_cache)

    def test_netdisk_lightweight_overview_does_not_call_connector(self) -> None:
        """历史与配置接口不等待 WSL，连接检查有单独的异步请求。"""

        controller = self.server.netdisk_controller
        with patch.object(controller.connector, "status", side_effect=AssertionError("轻量页面不应启动连接器")):
            status, _, overview = self.request("/api/netdisk?check_connector=0")
            self.assertEqual(status, 200)
            self.assertEqual(overview["connector"]["state"], "unchecked")
            self.assertIn("history", overview)
            status, _, saved = self.request(
                "/api/netdisk/settings", method="POST", payload={"destination": "测试目录"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(saved["connector"]["state"], "unchecked")

    def test_open_existing_directory(self) -> None:
        """只允许打开已存在的目录，并调用跨平台目录打开器。"""

        with patch("tool_unrar.web_app.NativeDirectoryOpener.open") as opener:
            status, _, result = self.request(
                "/api/open-directory",
                method="POST",
                payload={"path": str(self.root)},
            )
        self.assertEqual(status, 200)
        self.assertEqual(result["message"], "已打开目录")
        opener.assert_called_once_with(self.root.resolve())

        with self.assertRaises(HTTPError) as context:
            self.request(
                "/api/open-directory",
                method="POST",
                payload={"path": str(self.root / "missing")},
            )
        self.assertEqual(context.exception.code, 400)

    def test_remote_hosts_api_round_trip(self) -> None:
        """远端主机配置通过本机接口保存、读取和删除，密码保持明文。"""

        status, _, empty = self.request("/api/remote/hosts")
        self.assertEqual(status, 200)
        self.assertEqual(empty["hosts"], [])

        status, _, saved = self.request(
            "/api/remote/hosts/save",
            method="POST",
            payload={
                "name": "测试机",
                "address": "192.0.2.10",
                "port": 22,
                "username": "root",
                "password": "secret",
            },
        )
        self.assertEqual(status, 200)
        host_id = saved["host"]["id"]
        self.assertEqual(saved["host"]["password"], "secret")
        self.assertEqual(saved["hosts"][0]["address"], "192.0.2.10")

        status, _, listed = self.request("/api/remote/hosts")
        self.assertEqual(status, 200)
        self.assertEqual(listed["hosts"][0]["username"], "root")

        status, _, deleted = self.request(
            "/api/remote/hosts/delete",
            method="POST",
            payload={"id": host_id},
        )
        self.assertEqual(status, 200)
        self.assertEqual(deleted["hosts"], [])

    def test_browser_cookie_authorizes_clean_local_url(self) -> None:
        cookie_jar = CookieJar()
        opener = build_opener(
            ProxyHandler({}),
            HTTPCookieProcessor(cookie_jar),
        )
        with opener.open(self.base_url + "/", timeout=5) as response:
            self.assertEqual(response.geturl(), local_web_url(self.server))
            self.assertNotIn("token=", response.geturl())
            self.assertIn("HttpOnly", response.headers["Set-Cookie"])
            response.read()

        with opener.open(self.base_url + "/api/config", timeout=5) as response:
            settings = json.loads(response.read().decode("utf-8"))
        self.assertEqual(settings["target_path"], str(self.root))

    def test_netdisk_scan_transfer_and_history_api(self) -> None:
        status, _, overview = self.request("/api/netdisk")
        self.assertEqual(status, 200)
        self.assertTrue(overview["connector"]["authenticated"])
        self.assertFalse(overview["security"]["stores_oauth_token"])
        self.assertTrue(overview["security"]["stores_extraction_code"])
        self.assertTrue(overview["security"]["stores_archive_passwords"])
        self.assertTrue(overview["page_cache"]["persistent"])
        self.assertEqual(overview["page_cache"]["ttl_seconds"], 0)
        self.assertEqual(overview["page_cache"]["max_items"], 1000)

        status, _, oauth = self.request(
            "/api/netdisk/oauth/start",
            method="POST",
            payload={},
        )
        self.assertEqual(status, 200)
        self.assertTrue(oauth["auth_url"].startswith("https://openapi.baidu.com/"))

        status, _, completed = self.request(
            "/api/netdisk/oauth/complete",
            method="POST",
            payload={
                "authorization_code": "0123456789abcdef0123456789abcdef"
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(completed["connector"]["authenticated"])

        status, _, scan = self.request(
            "/api/netdisk/scan",
            method="POST",
            payload={"url": "https://example.test/resources"},
        )
        self.assertEqual(status, 200)
        self.assertFalse(scan["cache_hit"])
        self.assertEqual(scan["link_count"], 1)
        self.assertEqual(scan["links"][0]["extraction_code"], "B2c3")
        self.assertEqual(scan["password_book"]["detected"], 1)
        self.assertEqual(scan["password_book"]["added"], 1)
        self.assertEqual(scan["history"]["scans"][0]["archive_passwords"], ["archive-secret"])
        self.assertTrue(scan["history"]["scans"][0]["cache_active"])
        self.assertEqual(
            scan["history"]["scans"][0]["links"][0]["extraction_code"],
            "B2c3",
        )
        self.assertIn("archive-secret", self.password_file.read_text(encoding="utf-8"))

        status, _, cached_scan = self.request(
            "/api/netdisk/scan",
            method="POST",
            payload={"url": "https://example.test/resources#fragment"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(cached_scan["cache_hit"])
        self.assertEqual(cached_scan["scan_id"], scan["scan_id"])
        self.assertEqual(self.netdisk_fetcher.fetch_count, 1)
        self.assertEqual(len(cached_scan["history"]["scans"]), 1)

        status, _, started = self.request(
            "/api/netdisk/transfer",
            method="POST",
            payload={
                "scan_id": scan["scan_id"],
                "item_ids": [scan["links"][0]["id"]],
            },
        )
        self.assertEqual(status, 202)
        task = None
        for _ in range(40):
            _, _, task = self.request(
                "/api/netdisk/task?task_id={0}&after=0".format(
                    started["task_id"]
                )
            )
            if task["status"] in ("completed", "cancelled", "error"):
                break
            time.sleep(0.02)
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["summary"]["succeeded"], 1)

        _, _, refreshed = self.request("/api/netdisk")
        self.assertEqual(len(refreshed["history"]["transfers"]), 1)
        self.assertEqual(refreshed["history"]["transfer_summary"]["total"], 1)
        self.assertEqual(refreshed["history"]["transfer_summary"]["succeeded"], 1)
        self.assertEqual(refreshed["history"]["transfer_summary"]["failed"], 0)
        self.assertEqual(refreshed["history"]["scan_summary"]["total"], 1)
        self.assertEqual(
            refreshed["history"]["scan_summary"]["active_cache"],
            1,
        )
        self.assertEqual(
            refreshed["history"]["scans"][0]["archive_passwords"],
            ["archive-secret"],
        )
        self.assertEqual(
            refreshed["history"]["scans"][0]["links"][0]["extraction_code"],
            "B2c3",
        )
        self.assertEqual(
            refreshed["history"]["transfers"][0]["has_code"],
            1,
        )
        self.assertEqual(
            refreshed["history"]["transfers"][0]["extraction_code"],
            "B2c3",
        )
        self.assertEqual(
            refreshed["history"]["transfers"][0]["page_title"],
            "测试资源页",
        )
        database = self.root / "netdisk_history.sqlite3"
        self.assertTrue(database.is_file())
        self.assertIn(b"B2c3", database.read_bytes())
        self.assertIn(b"archive-secret", database.read_bytes())

    def test_save_configuration(self) -> None:
        payload = settings_to_web_mapping(self.settings)
        payload["recursive"] = False
        second_target = self.root / "second-target"
        payload["target_paths"] = [str(self.root), str(second_target)]
        status, _, result = self.request(
            "/api/config", method="POST", payload=payload
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["message"], "配置已保存")
        self.assertFalse(result["settings"]["recursive"])
        self.assertEqual(result["settings"]["excluded_extensions"], [".zip"])
        self.assertTrue(result["settings"]["include_extensionless_files"])
        self.assertTrue(result["settings"]["extract_generated_archives"])
        returned_targets = [
            Path(path) for path in result["settings"]["target_paths"]
        ]
        self.assertTrue(returned_targets[0].samefile(self.root))
        self.assertEqual(returned_targets[1].resolve(), second_target.resolve())
        self.assertTrue(self.config_path.is_file())
        saved_config = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_config["password_file"], "passwords.txt")
        self.assertEqual(saved_config["excluded_extensions"], [".zip"])
        self.assertTrue(saved_config["include_extensionless_files"])
        self.assertTrue(saved_config["extract_generated_archives"])
        self.assertEqual(len(saved_config["target_paths"]), 2)

    def test_password_book_accepts_additions_without_exposing_its_path(self) -> None:
        status, _, password_book = self.request("/api/password-book")
        self.assertEqual(status, 200)
        self.assertEqual(password_book["count"], 2)
        self.assertEqual(password_book["content"], "wrong\ncorrect\n")
        self.assertNotIn("path", password_book)
        self.assertEqual(password_book["mode"], "append_only")
        self.assertEqual(password_book["passwords"], [
            {"password": "wrong", "source_line": 1},
            {"password": "correct", "source_line": 2},
        ])

        status, _, result = self.request(
            "/api/password-book",
            method="POST",
            payload={"content": "wrong\ncorrect\n中文密码\n"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["existing"], 2)
        self.assertEqual(
            self.password_file.read_text(encoding="utf-8"),
            "wrong\ncorrect\n中文密码\n",
        )

    def test_password_book_old_clients_cannot_clear_or_replace_existing_entries(self) -> None:
        """旧页面的覆盖请求变为只追加，不删除或改变原有顺序。"""

        before = self.password_file.read_bytes()
        for content in ("", "correct\n", "correct\nwrong\ncorrect\n"):
            with self.subTest(content=content):
                _, _, result = self.request("/api/password-book", method="POST", payload={"content": content})
                self.assertEqual(result["added"], 0)
                self.assertEqual(result["count"], 2)
                self.assertEqual(self.password_file.read_bytes(), before)

    def test_password_book_additions_deduplicate_without_trimming_or_merging_case(self) -> None:
        _, _, result = self.request("/api/password-book", method="POST", payload={
            "passwords": ["correct", " 中文 ", "中文", "A", "a", " 中文 "],
        })
        self.assertEqual(result["added"], 4)
        self.assertEqual(result["existing"], 1)
        self.assertEqual(result["count"], 6)
        expected = "wrong\ncorrect\n 中文 \n中文\nA\na\n"
        self.assertEqual(result["content"], expected)
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), expected)
        before = self.password_file.read_bytes()
        _, _, repeated = self.request("/api/password-book", method="POST", payload={"passwords": [" 中文 "]})
        self.assertEqual(repeated["added"], 0)
        self.assertEqual(self.password_file.read_bytes(), before)

    def test_password_book_concurrent_additions_preserve_all_existing_passwords(self) -> None:
        """模拟多页面同时追加，过期列表不能使其他页面刚添加的密码丢失。"""

        def append(index: int) -> None:
            self.request("/api/password-book", method="POST", payload={
                "content": "wrong\ncorrect\n并发新增-{0}\n".format(index),
            })

        with ThreadPoolExecutor(max_workers=6) as executor:
            list(executor.map(append, range(12)))
        _, _, result = self.request("/api/password-book")
        self.assertEqual(result["count"], 14)
        self.assertEqual(result["content"].splitlines()[:2], ["wrong", "correct"])
        self.assertEqual(set(result["content"].splitlines()[2:]), {
            "并发新增-{0}".format(index) for index in range(12)
        })

    def test_invalid_password_additions_leave_existing_book_untouched(self) -> None:
        before = self.password_file.read_bytes()
        for values in (None, "不是列表", [1], [""], ["a\nb"], ["a\u2028b"], ["含\x00空字符"], ["合法新增", "x" * 1025]):
            with self.subTest(values=values), self.assertRaises(HTTPError) as raised:
                self.request("/api/password-book", method="POST", payload={"passwords": values})
            self.assertEqual(raised.exception.code, 400)
            self.assertEqual(self.password_file.read_bytes(), before)

    def test_password_book_additions_require_local_authorization(self) -> None:
        before = self.password_file.read_bytes()
        with self.assertRaises(HTTPError) as raised:
            self.request("/api/password-book", method="POST", payload={"passwords": ["不会写入"]}, authorized=False)
        self.assertEqual(raised.exception.code, 403)
        self.assertEqual(self.password_file.read_bytes(), before)

    def test_password_list_remains_available_when_statistics_fail(self) -> None:
        with patch.object(self.server.controller, "_password_statistics_overview", side_effect=PasswordStatisticsError("测试统计库暂不可用")):
            _, _, initial = self.request("/api/password-book")
            self.assertEqual(len(initial["passwords"]), 2)
            _, _, added = self.request("/api/password-book", method="POST", payload={"passwords": ["新密码"]})
            self.assertEqual(added["count"], 3)
            self.assertEqual(len(added["passwords"]), 3)
            self.assertEqual(added["statistics"]["error"], "测试统计库暂不可用")

    def test_async_extraction_task(self) -> None:
        payload = settings_to_web_mapping(self.settings)
        second_target = self.root / "second-target"
        second_target.mkdir()
        payload["target_paths"] = [str(self.root), str(second_target)]
        status, _, started = self.request(
            "/api/start", method="POST", payload=payload
        )
        self.assertEqual(status, 202)
        task_id = started["task_id"]

        deadline = time.monotonic() + 5
        snapshot = {}
        while time.monotonic() < deadline:
            _, _, snapshot = self.request(
                "/api/task?task_id={0}&after=0".format(task_id)
            )
            if snapshot["status"] in ("completed", "cancelled", "error"):
                break
            time.sleep(0.03)

        self.assertEqual(snapshot["status"], "completed")
        self.assertEqual(snapshot["summary"]["succeeded"], 1)
        _, _, statistics = self.request("/api/password-stats")
        self.assertEqual(statistics["total_successes"], 1)
        self.assertEqual(statistics["entries"][0]["password"], "correct")
        self.assertEqual(statistics["entries"][0]["success_count"], 1)
        self.assertEqual(
            [password for _, password in self.backend.attempts],
            ["", "wrong", "correct"],
        )
        self.assertTrue(
            (self.root / "output" / "protected" / "extracted.txt").is_file()
        )
        serialized_events = json.dumps(snapshot["events"], ensure_ascii=False)
        self.assertNotIn('"correct"', serialized_events)
        self.assertTrue(snapshot["events"])
        self.assertTrue(
            all(event.get("occurred_at") for event in snapshot["events"])
        )
        remembered = load_settings(self.config_path)
        self.assertEqual(
            remembered.scan_targets,
            (self.root.resolve(), second_target.resolve()),
        )
        status, _, history = self.request("/api/history")
        self.assertEqual(status, 200)
        self.assertEqual(history["database_file"], "extraction_history.sqlite3")
        self.assertEqual(history["run_count"], 1)
        run = history["runs"][0]
        self.assertEqual(run["run_id"], task_id)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["succeeded"], 1)
        self.assertEqual(run["failed"], 0)
        self.assertEqual(len(run["results"]), 1)
        self.assertEqual(run["results"][0]["status"], "success")
        self.assertEqual(run["results"][0]["attempts"], 3)
        self.assertEqual(Path(run["results"][0]["archive_path"]).name, "protected.7z")
        self.assertTrue(self.root.joinpath("extraction_history.sqlite3").is_file())

    def test_password_statistics_preserve_counts_and_lines_after_legacy_save(self) -> None:
        statistics = PasswordStatistics.for_password_file(self.password_file)
        statistics.record_success("correct")
        statistics.record_success("correct")
        _, _, response = self.request("/api/password-book")
        self.assertEqual(response["statistics"]["entries"][0]["success_count"], 2)
        _, _, saved = self.request(
            "/api/password-book", method="POST",
            payload={"content": "correct\nwrong\ncorrect\n"},
        )
        self.assertEqual(saved["count"], 2)
        self.assertEqual(saved["statistics"]["entries"][0]["success_count"], 2)
        self.assertEqual(saved["statistics"]["entries"][0]["source_line"], 2)
        self.assertEqual(saved["added"], 0)
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), "wrong\ncorrect\n")

    def test_password_weights_are_saved_without_editing_password_book(self) -> None:
        weights = {"total": 10, "recency": 60, "recent": 30}
        _, _, saved = self.request(
            "/api/password-stats", method="POST", payload={"weights": weights},
        )
        self.assertEqual(saved["statistics"]["weights"], weights)
        _, _, refreshed = self.request("/api/password-stats")
        self.assertEqual(refreshed["weights"], weights)
        self.assertEqual(self.password_file.read_text(encoding="utf-8"), "wrong\ncorrect\n")

    def test_password_statistics_require_local_authorization(self) -> None:
        for method in ("GET", "POST"):
            with self.subTest(method=method), self.assertRaises(HTTPError) as raised:
                self.request("/api/password-stats", method=method, authorized=False)
            self.assertEqual(raised.exception.code, 403)

    def test_invalid_password_weights_return_readable_error(self) -> None:
        for weights in (
            {"total": 0, "recency": 0, "recent": 0},
            {"total": -1, "recency": 30, "recent": 20},
            {"total": True, "recency": 30, "recent": 20},
            {"total": "35", "recency": 30, "recent": 20},
            {"total": 35},
        ):
            with self.subTest(weights=weights), self.assertRaises(HTTPError) as raised:
                self.request("/api/password-stats", method="POST", payload={"weights": weights})
            self.assertEqual(raised.exception.code, 400)
            self.assertIn("error", json.loads(raised.exception.read().decode("utf-8")))

    def test_password_statistics_database_is_excluded_from_cleanup(self) -> None:
        self.request("/api/password-stats")
        (self.root / "ordinary.sqlite3").write_bytes(b"junk")
        _, _, response = self.request(
            "/api/cleanup/scan", method="POST",
            payload={
                "target_paths": [str(self.root)], "file_patterns": ["*.sqlite3"],
                "directory_patterns": [], "recursive": True,
            },
        )
        self.assertEqual(response["total_count"], 1)
        self.assertEqual(response["candidates"][0]["relative_path"], "ordinary.sqlite3")

    def test_cleanup_rule_normalization_preserves_matching_semantics(self) -> None:
        status, _, result = self.request(
            "/api/cleanup/rules/normalize", method="POST",
            payload={"field": "file_patterns", "patterns": [
                " *.TMP ", "*.tmp", "广告 名称.txt", "Straße.txt", "STRASSE.TXT",
                "ı.txt", "i.txt", ".tmp", "a,b.txt", "<script>.txt",
            ]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["patterns"], [
            "*.TMP", "广告 名称.txt", "Straße.txt", "ı.txt", "i.txt", ".tmp", "a,b.txt", "<script>.txt",
        ])
        status, _, result = self.request(
            "/api/cleanup/rules/normalize", method="POST",
            payload={"field": "directory_patterns", "patterns": ["缓存 文件夹", "__MACOSX", "__macosx"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["patterns"], ["缓存 文件夹", "__MACOSX"])

    def test_cleanup_rule_normalization_rejects_invalid_batches(self) -> None:
        invalid = [
            {"field": "other", "patterns": []},
            {"field": [], "patterns": []},
            {"field": "file_patterns", "patterns": None},
            {"field": "file_patterns", "patterns": ["*.tmp", 7]},
            {"field": "directory_patterns", "patterns": ["缓存", "*"]},
            {"field": "file_patterns", "patterns": ["*.tmp", "???"]},
            {"field": "file_patterns", "patterns": ["*.tmp", "../bad"]},
            {"field": "directory_patterns", "patterns": ["good", "a\\b"]},
            {"field": "file_patterns", "patterns": [".."]},
            {"field": "file_patterns", "patterns": ["a\x00b"]},
            {"field": "file_patterns", "patterns": ["a" * (MAX_PATTERN_LENGTH + 1)]},
            {"field": "file_patterns", "patterns": [f"file{index}" for index in range(MAX_RULE_COUNT + 1)]},
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(HTTPError) as context:
                self.request("/api/cleanup/rules/normalize", method="POST", payload=payload)
            self.assertEqual(context.exception.code, 400)

    def test_cleanup_rule_normalization_is_authorized_and_read_only(self) -> None:
        payload = {"field": "file_patterns", "patterns": ["*.tmp"]}
        with self.assertRaises(HTTPError) as context:
            self.request("/api/cleanup/rules/normalize", method="POST", payload=payload, authorized=False)
        self.assertEqual(context.exception.code, 403)
        _, _, before = self.request("/api/cleanup/rules")
        config_path = self.root / "config.json"
        initial_config = config_path.read_bytes()
        self.request("/api/cleanup/rules/normalize", method="POST", payload=payload)
        self.assertEqual(config_path.read_bytes(), initial_config)
        self.assertEqual(self.request("/api/cleanup/rules")[2], before)
        self.assertIsNone(self.server.cleanup_controller._latest_scan)
        self.request("/api/cleanup/rules", method="POST", payload={
            "file_patterns": ["keep.txt"], "directory_patterns": [], "recursive": True,
        })
        content = config_path.read_bytes()
        self.request("/api/cleanup/rules/normalize", method="POST", payload=payload)
        self.assertEqual(config_path.read_bytes(), content)
        self.assertEqual(self.request("/api/cleanup/rules")[2]["file_patterns"], ["keep.txt"])

    def test_cleanup_rule_lists_allow_empty_and_preserve_existing_arrays(self) -> None:
        payload = {"file_patterns": ["a,b.txt", "带 空格.tmp", "*.TMP"], "directory_patterns": [], "recursive": True}
        self.request("/api/cleanup/rules", method="POST", payload=payload)
        self.assertEqual(self.request("/api/cleanup/rules")[2]["file_patterns"], payload["file_patterns"])
        payload["file_patterns"] = []
        self.request("/api/cleanup/rules", method="POST", payload=payload)
        result = self.request("/api/cleanup/rules")[2]
        self.assertEqual(result["file_patterns"], [])
        self.assertEqual(result["directory_patterns"], [])

    def test_download_junk_scan_across_targets_and_persisted_switches(self) -> None:
        targets = []
        for index in range(3):
            target = self.root / f"download-{index}"
            target.mkdir()
            (target / f"广告-{index}.txt").write_bytes(b"same promotional contents")
            targets.append(str(target))
        payload = {"target_paths": targets, "file_patterns": [], "directory_patterns": [], "recursive": True,
                   "download": {"enabled": True, "repeat_min_folders": 3}}
        self.request("/api/cleanup/rules", method="POST", payload=payload)
        _, _, stored = self.request("/api/cleanup/rules")
        self.assertTrue(stored["download"]["enabled"])
        self.assertEqual(stored["download"]["repeat_min_folders"], 3)
        _, _, scan = self.request("/api/cleanup/scan", method="POST", payload=payload)
        self.assertEqual(scan["total_count"], 3)
        self.assertEqual(scan["download_count"], 3)
        self.assertTrue(all(item["download"]["requires_review"] for item in scan["candidates"]))
        self.assertEqual({Path(item["root_path"]).resolve() for item in scan["candidates"]}, {Path(target).resolve() for target in targets})
        for index, target in enumerate(targets):
            self.assertTrue((Path(target) / f"广告-{index}.txt").exists())

    def test_download_only_preview_and_cleanup_log_do_not_learn_samples(self) -> None:
        target = self.root / "downloads"
        target.mkdir()
        shortcut = target / "推广.url"
        shortcut.write_text("[InternetShortcut]\nURL=https://example.invalid/", encoding="utf-8")
        keep = target / "keep.tmp"
        keep.write_bytes(b"keep")
        payload = {"target_paths": [str(target)], "file_patterns": ["*.tmp"], "directory_patterns": [],
                   "recursive": True, "download": {"enabled": True}}
        self.request("/api/cleanup/rules", method="POST", payload=payload)
        rule_data = json.loads((self.root / "config.json").read_bytes())["cleanup"]
        _, _, scan = self.request("/api/cleanup/scan", method="POST", payload={**payload, "download_only": True})
        self.assertEqual([item["relative_path"] for item in scan["candidates"]], ["推广.url"])
        self.assertEqual(json.loads((self.root / "config.json").read_bytes())["cleanup"], rule_data)
        self.assertEqual(self.request("/api/cleanup/rules")[2]["file_patterns"], ["*.tmp"])
        before = self.server.cleanup_controller._junk_library.signature_count()
        _, _, result = self.request("/api/cleanup/clean", method="POST", payload={
            "scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]],
        })
        self.assertEqual(result["moved"], 1)
        self.assertFalse(shortcut.exists())
        self.assertTrue(keep.exists())
        self.assertEqual(self.server.cleanup_controller._junk_library.signature_count(), before)
        logs = self.server.cleanup_controller._junk_library.recent_logs()
        self.assertTrue(any("网站快捷方式" in item["matched_rule"] for item in logs))

    def test_candidate_thumbnails_are_bounded_authorized_and_read_only(self) -> None:
        import io
        from PIL import Image

        path = self.root / "图片.png"
        with Image.new("RGB", (800, 400), "steelblue") as image:
            image.save(path)
        before = path.read_bytes()
        payload = {"target_paths": [str(self.root)], "file_patterns": ["*.png"], "directory_patterns": [], "download": {"enabled": False}}
        scan = self.request("/api/cleanup/scan", "POST", payload)[2]
        candidate = scan["candidates"][0]
        self.assertTrue(candidate["image_preview"])
        url = self.base_url + "/api/cleanup/thumbnail?scan_id=" + scan["scan_id"] + "&candidate_id=" + candidate["id"]
        for edge in (160, 640):
            with self.opener.open(Request(url + "&size=" + str(edge), headers={"X-Tool-Token": self.server.session_token}), timeout=5) as response:
                self.assertEqual(response.headers["Content-Type"], "image/jpeg")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                with Image.open(io.BytesIO(response.read())) as image:
                    self.assertEqual(image.size, (edge, edge // 2))
        with self.assertRaises(HTTPError) as unauthorized:
            self.opener.open(url, timeout=5)
        self.assertEqual(unauthorized.exception.code, 403)
        with self.assertRaises(HTTPError) as arbitrary:
            self.request("/api/cleanup/thumbnail?scan_id=" + scan["scan_id"] + "&candidate_id=" + quote(str(path)))
        self.assertEqual(arbitrary.exception.code, 404)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.server.cleanup_controller._junk_library.signature_count(), 0)
        self.request("/api/cleanup/scan", "POST", payload)
        with self.assertRaises(HTTPError) as expired:
            self.opener.open(Request(url, headers={"X-Tool-Token": self.server.session_token}), timeout=5)
        self.assertEqual(expired.exception.code, 404)

    def test_warm_thumbnail_cache_rejects_changed_files_and_invalid_size(self) -> None:
        from PIL import Image

        path = self.root / "广告.png"
        with Image.new("RGB", (100, 100), "blue") as image:
            image.save(path)
        scan = self.request("/api/cleanup/scan", "POST", {"target_paths": [str(self.root)], "file_patterns": ["*.png"], "download": {"enabled": False}})[2]
        candidate = scan["candidates"][0]
        controller = self.server.cleanup_controller
        self.assertTrue(controller.image_preview(scan["scan_id"], candidate["id"]))
        query = "/api/cleanup/thumbnail?scan_id=" + scan["scan_id"] + "&candidate_id=" + candidate["id"]
        with self.assertRaises(HTTPError) as invalid:
            self.request(query + "&size=999999")
        self.assertEqual(invalid.exception.code, 409)
        path.write_bytes(b"changed")
        with self.assertRaises(HTTPError) as changed:
            self.request(query)
        self.assertEqual(changed.exception.code, 409)

    def test_download_protection_counts_and_switch_are_persisted(self) -> None:
        target = self.root / "正常合集"
        target.mkdir()
        for index in range(5):
            (target / f"V({index}).mp4").write_bytes(bytes([index]))
        (target / ".packing_date").write_bytes(b"metadata")
        payload = {"target_paths": [str(target)], "file_patterns": [], "directory_patterns": [],
                   "download": {"enabled": True}}
        _, _, scan = self.request("/api/cleanup/scan", method="POST", payload=payload)
        self.assertEqual(scan["download_protected_count"], 6)
        self.assertEqual(scan["total_count"], 0)
        payload["download"]["protect_collections"] = False
        self.request("/api/cleanup/rules", method="POST", payload=payload)
        self.assertFalse(self.request("/api/cleanup/rules")[2]["download"]["protect_collections"])
        _, _, scan = self.request("/api/cleanup/scan", method="POST", payload=payload)
        self.assertEqual(scan["download_protected_count"], 1)

    def test_run_records_share_one_feed_and_survive_reopening(self) -> None:
        from tool_unrar.run_records import RunRecords

        root = self.root / "运行记录测试"
        root.mkdir()
        (root / "正文.txt").write_text("文件分析测试", encoding="utf-8")
        self.request("/api/file-analysis/scan", "POST", {"target_paths": [str(root)]})
        self.request("/api/cleanup/scan", "POST", {"target_paths": [str(root)]})
        _, _, scan = self.request("/api/netdisk/scan", "POST", {"url": "https://example.test/demo?token=sample"})
        _, _, transfer = self.request("/api/netdisk/transfer", "POST", {
            "scan_id": scan["scan_id"], "item_ids": [link["id"] for link in scan["links"]],
        })
        _, _, extraction = self.request("/api/start", "POST", {"target_paths": [str(self.archive)]})
        for _ in range(50):
            runs = self.request("/api/run-records")[2]["runs"]
            by_id = {item["id"]: item for item in runs}
            if all(by_id.get(job["task_id"], {}).get("state") == "completed" for job in (extraction, transfer)):
                break
            time.sleep(.04)
        self.assertEqual({item["category"] for item in runs}, {"extract", "netdisk", "cleanup", "tools"})
        self.assertEqual(by_id[extraction["task_id"]]["counts"]["成功"], 1)
        self.assertEqual(by_id[transfer["task_id"]]["counts"]["成功"], 1)
        self.assertEqual(sum(item["id"] == transfer["task_id"] for item in runs), 1)
        for scope, category in (("extract", "extract"), ("netdisk", "netdisk"), ("cleanup", "cleanup"), ("analysis", "tools")):
            filtered = self.request(f"/api/run-records?scope={scope}&limit=1")[2]["runs"]
            self.assertEqual([item["category"] for item in filtered], [category])
        self.assertEqual(self.request("/api/run-records?scope=flatten")[2]["runs"], [])
        logs = RunRecords(self.root / "run_records.sqlite3").recent(20)
        self.assertTrue(any(item["label"] == "分析目录空间" and item["counts"]["文件"] == 1 for item in logs))
        summary = json.dumps(runs)
        for private_value in ("archive-secret", "B2c3", "token=sample"):
            self.assertNotIn(private_value, summary)
        with self.assertRaises(HTTPError) as denied:
            self.request("/api/run-records", authorized=False)
        self.assertEqual(denied.exception.code, 403)

    def test_live_operation_progress_and_duplicate_request_guard(self) -> None:
        from tool_unrar.progress import report_progress

        entered, release = threading.Event(), threading.Event()
        controller = self.server.cleanup_controller
        original = controller.scan
        payload = {"target_paths": [str(self.root)], "_progress_id": "a" * 32}
        def delayed(data):
            report_progress("测试扫描", 2, 8, self.root / "中文.tmp")
            entered.set()
            release.wait(3)
            return original(data)
        with patch.object(controller, "scan", side_effect=delayed) as wrapped, ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.request, "/api/cleanup/scan", "POST", payload)
            try:
                self.assertTrue(entered.wait(2))
                state = self.request("/api/operation-progress/" + "a" * 32)[2]
                self.assertEqual((state["stage"], state["current"], state["total"]), ("测试扫描", 2, 8))
                with self.assertRaises(HTTPError) as blocked:
                    self.request("/api/cleanup/scan", "POST", payload)
                self.assertEqual(blocked.exception.code, 409)
                with self.assertRaises(HTTPError) as unauthorized:
                    self.request("/api/operation-progress/" + "a" * 32, authorized=False)
                self.assertEqual(unauthorized.exception.code, 403)
            finally:
                release.set()
            result = future.result(timeout=4)[2]
        snapshot = self.request("/api/operation-progress/" + "a" * 32)[2]
        self.assertEqual(snapshot["state"], "completed")
        self.assertEqual(snapshot["result"]["scan_id"], result["scan_id"])
        self.assertEqual(wrapped.call_count, 1)

    def test_scan_candidates_and_thumbnail_arrive_before_scan_completes(self) -> None:
        from PIL import Image
        from tool_unrar.cleanup import CleanupSafetyError

        target = self.root / "实时结果"
        target.mkdir()
        path = target / "图片.png"
        with Image.new("RGB", (200, 100), "blue") as image:
            image.save(path)
        original_bytes = path.read_bytes()
        entered, release = threading.Event(), threading.Event()
        controller = self.server.cleanup_controller
        original = controller._publish_candidate
        def delayed(**item):
            original(**item)
            entered.set()
            release.wait(3)
        payload = {"target_paths": [str(target)], "file_patterns": ["*.png"], "directory_patterns": [],
                   "download": {"enabled": False}, "_progress_id": "3" * 32}
        with patch.object(controller, "_publish_candidate", side_effect=delayed), ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.request, "/api/cleanup/scan", "POST", payload)
            try:
                self.assertTrue(entered.wait(2))
                state = self.request("/api/operation-progress/" + "3" * 32)[2]
                self.assertEqual(state["state"], "running")
                self.assertFalse(future.done())
                candidate = state["candidate_updates"][0]
                self.assertEqual(candidate["relative_path"], "图片.png")
                query = "/api/cleanup/thumbnail?scan_id=" + candidate["preview_scan_id"] + "&candidate_id=" + candidate["id"]
                with self.opener.open(Request(self.base_url + query, headers={"X-Tool-Token": self.server.session_token}), timeout=2) as response:
                    self.assertEqual(response.headers["Content-Type"], "image/jpeg")
                with self.assertRaises(CleanupSafetyError):
                    controller.clean({"scan_id": candidate["preview_scan_id"], "selected_ids": [candidate["id"]]})
                cursor = state["candidate_cursor"]
                self.assertEqual(self.request("/api/operation-progress/" + "3" * 32 + "?after=" + str(cursor))[2]["candidate_updates"], [])
                for suffix in ("-1", "invalid", "999999"):
                    with self.assertRaises(HTTPError) as invalid:
                        self.request("/api/operation-progress/" + "3" * 32 + "?after=" + suffix)
                    self.assertEqual(invalid.exception.code, 400)
            finally:
                release.set()
            final = future.result(timeout=4)[2]
        self.assertEqual(final["scan_id"], candidate["preview_scan_id"])
        self.assertEqual(final["candidates"][0]["id"], candidate["id"])
        self.assertEqual(path.read_bytes(), original_bytes)
        self.assertEqual(controller._junk_library.signature_count(), 0)
        self.assertEqual(controller._preview_candidates, {})

    def test_stream_merges_download_and_name_matches_and_expires_on_failure(self) -> None:
        from tool_unrar.cleanup import CleanupSafetyError
        from tool_unrar.progress import report_candidate
        from tool_unrar.download_junk import identity

        target = self.root / "合并测试"
        target.mkdir()
        path = target / "推广.url"
        path.write_text("[InternetShortcut]\nURL=https://example.invalid/", encoding="utf-8")
        controller = self.server.cleanup_controller
        original = controller._publish_candidate
        updates = []
        def record(**item):
            original(**item)
            updates.append(next(iter(controller._preview_candidates.values()))[1])
        payload = {"target_paths": [str(target)], "file_patterns": ["*.url"], "directory_patterns": []}
        with patch.object(controller, "_publish_candidate", side_effect=record):
            final = self.request("/api/cleanup/scan", "POST", payload)[2]
        self.assertGreaterEqual(len(updates), 2)
        self.assertEqual(len({item["id"] for item in updates}), 1)
        self.assertEqual(final["total_count"], 1)
        self.assertEqual(final["candidates"][0]["id"], updates[0]["id"])
        self.assertIn("download", updates[-1])
        self.assertEqual(updates[-1]["match_source"], "rule")
        failed_preview = []
        def fail(*args, **kwargs):
            report_candidate(target, path, identity(path), "file", path.stat().st_size, "规则", "rule")
            failed_preview.append(next(iter(controller._preview_candidates.values()))[1])
            raise CleanupSafetyError("测试扫描中断")
        with patch.object(controller._service, "scan_many", side_effect=fail), self.assertRaises(HTTPError):
            self.request("/api/cleanup/scan", "POST", {**payload, "_progress_id": "4" * 32})
        self.assertEqual(self.request("/api/operation-progress/" + "4" * 32)[2]["state"], "failed")
        self.assertEqual(controller._preview_candidates, {})
        self.assertIsNone(controller._latest_scan)
        self.assertTrue(path.exists())
        item = failed_preview[0]
        with self.assertRaises(KeyError):
            controller.image_preview(item["preview_scan_id"], item["id"])

    def test_archive_preview_protects_backup_and_updated_quarantine_without_changing_switches(self):
        backup = self.root / "backups"
        backup.mkdir(exist_ok=True)
        (backup / "备份.7z").touch()
        updated = self.root / "新隔离目录"
        updated.mkdir()
        (updated / "广告.7z").touch()
        payload = {"target_paths": [str(self.root)]}
        snapshot = self.request("/api/config")[2]
        self.assertEqual(self.request("/api/extract/preview", "POST", payload)[2]["total_count"], 2)
        self.server.cleanup_controller._junk_library.set_quarantine_directory(updated)
        result = self.request("/api/extract/preview", "POST", payload)[2]
        self.assertEqual(result["total_count"], 1)
        self.assertTrue(self.archive.samefile(result["items"][0]["path"]))
        current = self.request("/api/config")[2]
        for key in ("target_paths", "disabled_target_paths"):
            self.assertEqual(snapshot[key], current[key])

    def test_archive_preview_does_not_queue_persist_settings_or_run_extractor(self):
        identity = "9" * 32
        prior = self.request("/api/config")[2]
        payload = {"target_paths": [str(self.archive)], "delete_after_success": False, "_progress_id": identity}
        with patch.object(self.server.controller, "_backend_factory", side_effect=AssertionError("预览不应启动解压器")):
            result = self.request("/api/extract/preview", "POST", payload)[2]
        self.assertEqual(result["total_count"], 1)
        self.assertFalse(result["delete_after_success"])
        self.assertTrue(self.archive.samefile(result["items"][0]["path"]))
        self.assertEqual(self.request("/api/operation-progress/" + identity)[2]["result"], result)
        self.assertTrue(self.archive.is_file())
        self.assertFalse(self.settings.output_directory.exists())
        self.assertEqual(self.request("/api/config")[2], prior)
        self.assertEqual(self.request("/api/history")[2]["runs"], [])
        self.assertFalse(self.request("/api/queue")[2]["active_task_id"])
        records = self.request("/api/run-records?scope=extract")[2]["runs"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["category"], "extract")
        self.assertFalse(self.request("/api/extract/preview/stop", "POST", {"operation_id": identity})[2]["accepted"])

    def test_progress_validation_and_failed_result_are_queryable(self) -> None:
        payload = {"target_paths": [], "_progress_id": "b" * 32}
        with self.assertRaises(HTTPError):
            self.request("/api/cleanup/scan", "POST", payload)
        state = self.request("/api/operation-progress/" + "b" * 32)[2]
        self.assertEqual(state["state"], "failed")
        self.assertEqual(state["status"], 400)
        with self.assertRaises(HTTPError):
            self.request("/api/config", "POST", {"_progress_id": "c" * 32})

    def test_preview_cache_checks_live_snapshot_and_refreshes_baseline(self) -> None:
        from tool_unrar.scan_cache import ScanCache

        def preview(name, **options):
            return self.request("/api/file-analysis/scan", "POST",
                                {"target_paths": [str(self.root / name)], **options})[2]

        for name in ("甲", "乙"):
            (self.root / name).mkdir()
            (self.root / name / "数据.txt").write_bytes(b"cache")
        first = preview("甲")
        cached = preview("甲")
        self.assertTrue(cached["cached"])
        self.assertTrue(cached["cached_at"])
        self.assertEqual(cached["scan_id"], first["scan_id"])
        self.assertEqual(self.server.scan_cache.recent_history()[0]["item_count"], 1)
        preview("乙")
        renewed = preview("甲")
        self.assertNotEqual(renewed["scan_id"], first["scan_id"])
        self.assertFalse(renewed.get("cached"))
        forced = preview("甲", force_rescan=True)
        self.assertNotEqual(forced["scan_id"], renewed["scan_id"])
        self.assertEqual(preview("甲")["scan_id"], forced["scan_id"])
        self.server.scan_cache = ScanCache(self.server.scan_cache.path)
        fresh = preview("甲")
        self.assertNotEqual(fresh["scan_id"], forced["scan_id"])
        for scan in (fresh, preview("甲")):
            result = self.request("/api/file-analysis/hash", "POST", {
                "scan_id": scan["scan_id"], "selected_ids": [scan["largest_files"][0]["id"]],
            })[2]
            self.assertEqual(result["failed"], 0)

    def test_file_analysis_and_hash_are_authorized_scoped_and_read_only(self) -> None:
        import hashlib

        target = self.root / "只读分析"
        target.mkdir()
        source = target / "文件.txt"
        source.write_bytes(b"analysis fixture")
        disabled = target / "关闭目录"
        disabled.mkdir()
        (disabled / "不参与.bin").write_bytes(b"ignore")
        before = source.stat().st_mtime_ns
        payload = {"target_paths": [str(target), str(disabled)], "disabled_target_paths": [str(disabled)], "_progress_id": "5" * 32}
        with self.assertRaises(HTTPError) as unauthorized:
            self.request("/api/file-analysis/scan", "POST", payload, authorized=False)
        self.assertEqual(unauthorized.exception.code, 403)
        scan = self.request("/api/file-analysis/scan", "POST", payload)[2]
        self.assertEqual(scan["file_count"], 1)
        self.assertEqual(scan["total_size"], len(b"analysis fixture"))
        self.assertEqual(self.request("/api/operation-progress/" + "5" * 32)[2]["state"], "completed")
        expected = hashlib.sha256(b"analysis fixture").hexdigest()
        query = {"scan_id": scan["scan_id"], "selected_ids": [scan["largest_files"][0]["id"]], "expected_sha256": expected, "_progress_id": "6" * 32}
        result = self.request("/api/file-analysis/hash", "POST", query)[2]
        self.assertTrue(result["results"][0]["matched"], result)
        self.assertEqual(self.request("/api/operation-progress/" + "6" * 32)[2]["result"]["failed"], 0)
        with self.assertRaises(HTTPError) as invalid:
            self.request("/api/file-analysis/hash", "POST", {**query, "_progress_id": "7" * 32, "selected_ids": [str(source)]})
        self.assertEqual(invalid.exception.code, 400)
        self.assertEqual(source.stat().st_mtime_ns, before)
        source.write_bytes(b"changed")
        result = self.request("/api/file-analysis/hash", "POST", {**query, "_progress_id": "8" * 32})[2]
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["results"][0]["sha256"], "")
        self.assertEqual(source.read_bytes(), b"changed")
        self.assertEqual(self.server.cleanup_controller._junk_library.signature_count(), 0)
        self.assertTrue((disabled / "不参与.bin").exists())
        self.assertGreaterEqual(source.stat().st_mtime_ns, before)

    def test_download_preview_rejects_disabled_invalid_and_unknown_candidate(self) -> None:
        payload = {"target_path": str(self.root), "file_patterns": [], "directory_patterns": [], "download_only": True}
        for change in ({"download": {"enabled": False}}, {"download_only": "true"}, {"download": {"enabled": True, "repeat_min_folders": 1}}):
            with self.subTest(change=change), self.assertRaises(HTTPError) as context:
                self.request("/api/cleanup/scan", method="POST", payload={**payload, **change})
            self.assertEqual(context.exception.code, 400)

    def test_automatic_sample_cleanup_does_not_inherit_enabled_preview_rules(self) -> None:
        sample = self.root / "已学习样本.bin"
        sample.write_bytes(b"known junk signature")
        controller = self.server.cleanup_controller
        controller._junk_library.register_local_file(sample)
        with patch.object(controller._service, "scan", return_value=SimpleNamespace(candidates=())) as scan:
            controller.clean_learned_outputs((self.root,))
        self.assertEqual(scan.call_count, 1)
        self.assertFalse(scan.call_args.args[1].download.active)

    def test_cleanup_rules_scan_and_move(self) -> None:
        junk_file = self.root / "download.TMP"
        keep_file = self.root / "keep.txt"
        junk_file.write_bytes(b"junk")
        keep_file.write_bytes(b"keep")

        status, _, rules = self.request("/api/cleanup/rules")
        self.assertEqual(status, 200)
        self.assertEqual(
            Path(rules["target_path"]).resolve(),
            self.root.resolve(),
        )
        self.assertEqual(
            [Path(path).resolve() for path in rules["target_paths"]],
            [self.root.resolve()],
        )

        scan_payload = {
            "target_path": str(self.root),
            "file_patterns": ["*.tmp"],
            "directory_patterns": [],
            "recursive": True,
        }
        status, _, saved = self.request(
            "/api/cleanup/rules", method="POST", payload=scan_payload
        )
        self.assertEqual(status, 200)
        self.assertEqual(saved["rules"]["file_patterns"], ["*.tmp"])
        self.assertEqual(json.loads((self.root / "config.json").read_bytes())["cleanup"]["file_patterns"], ["*.tmp"])

        status, _, scan = self.request(
            "/api/cleanup/scan", method="POST", payload=scan_payload
        )
        self.assertEqual(status, 200)
        self.assertEqual(scan["total_count"], 1)
        self.assertEqual(scan["candidates"][0]["relative_path"], "download.TMP")
        self.assertEqual(
            Path(scan["candidates"][0]["root_path"]).resolve(),
            self.root.resolve(),
        )
        self.assertNotIn("path", scan["candidates"][0])

        status, _, summary = self.request(
            "/api/cleanup/clean",
            method="POST",
            payload={
                "scan_id": scan["scan_id"],
                "selected_ids": [scan["candidates"][0]["id"]],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(summary["moved"], 1)
        self.assertFalse(junk_file.exists())
        self.assertTrue(keep_file.exists())

        with self.assertRaises(HTTPError) as context:
            self.request(
                "/api/cleanup/clean",
                method="POST",
                payload={
                    "scan_id": scan["scan_id"],
                    "selected_ids": [scan["candidates"][0]["id"]],
                },
            )
        self.assertEqual(context.exception.code, 404)

    def test_multiple_cleanup_targets_are_persisted_and_combined(self) -> None:
        first_target = self.root / "cleanup-a"
        nested_target = first_target / "nested"
        second_target = self.root / "cleanup-b"
        nested_target.mkdir(parents=True)
        second_target.mkdir()
        first_junk = nested_target / "first.tmp"
        second_junk = second_target / "second.tmp"
        first_junk.write_bytes(b"first")
        second_junk.write_bytes(b"second")
        payload = {
            "target_paths": [
                str(nested_target),
                str(first_target),
                str(second_target),
            ],
            "file_patterns": ["*.tmp"],
            "directory_patterns": [],
            "recursive": True,
        }

        status, _, saved = self.request(
            "/api/cleanup/rules", method="POST", payload=payload
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(saved["rules"]["target_paths"]), 3)

        status, _, scan = self.request(
            "/api/cleanup/scan", method="POST", payload=payload
        )
        self.assertEqual(status, 200)
        self.assertEqual(scan["total_count"], 2)
        self.assertEqual(
            set(scan["target_paths"]),
            {str(first_target.resolve()), str(second_target.resolve())},
        )
        self.assertEqual(
            scan["ignored_target_paths"],
            [str(nested_target.resolve())],
        )
        self.assertEqual(
            {candidate["root_path"] for candidate in scan["candidates"]},
            {str(first_target.resolve()), str(second_target.resolve())},
        )

        status, _, persisted = self.request("/api/cleanup/rules")
        self.assertEqual(status, 200)
        self.assertEqual(
            set(persisted["target_paths"]),
            {str(first_target.resolve()), str(nested_target.resolve()), str(second_target.resolve())},
        )

        status, _, summary = self.request(
            "/api/cleanup/clean",
            method="POST",
            payload={
                "scan_id": scan["scan_id"],
                "selected_ids": [
                    candidate["id"] for candidate in scan["candidates"]
                ],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(summary["requested"], 2)
        self.assertEqual(summary["moved"], 2)
        self.assertFalse(first_junk.exists())
        self.assertFalse(second_junk.exists())

    def test_uploaded_sample_is_matched_quarantined_and_logged(self) -> None:
        quarantine = self.root / "isolated-junk"
        status, _, settings = self.request(
            "/api/cleanup/library/settings",
            method="POST",
            payload={"quarantine_directory": str(quarantine)},
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            Path(settings["quarantine_directory"]).resolve(),
            quarantine.resolve(),
        )

        payload = b"web-uploaded-junk-signature"
        status, _, uploaded = self.upload_sample("known-junk.tmp", payload)
        self.assertEqual(status, 200)
        self.assertTrue(uploaded["created"])
        self.assertEqual(uploaded["signature_count"], 1)
        self.assertEqual(uploaded["storage_action"], "copied")
        self.assertEqual(
            Path(uploaded["stored_path"]).resolve(),
            (quarantine / "known-junk.tmp").resolve(),
        )
        self.assertEqual(
            (quarantine / "known-junk.tmp").read_bytes(),
            payload,
        )

        learned_file = self.root / "nested" / "renamed-file.bin"
        learned_file.parent.mkdir()
        learned_file.write_bytes(payload)
        scan_payload = {
            "target_path": str(self.root),
            "file_patterns": [],
            "directory_patterns": [],
            "recursive": True,
        }
        status, _, scan = self.request(
            "/api/cleanup/scan", method="POST", payload=scan_payload
        )
        self.assertEqual(status, 200)
        self.assertEqual(scan["total_count"], 1)
        self.assertEqual(scan["candidates"][0]["match_source"], "sample")

        status, _, summary = self.request(
            "/api/cleanup/clean",
            method="POST",
            payload={
                "scan_id": scan["scan_id"],
                "selected_ids": [scan["candidates"][0]["id"]],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(summary["moved"], 1)
        self.assertFalse(learned_file.exists())
        self.assertEqual(
            (quarantine / learned_file.name).read_bytes(),
            payload,
        )

        status, _, library = self.request("/api/cleanup/library")
        self.assertEqual(status, 200)
        self.assertEqual(library["signature_count"], 1)
        self.assertEqual(library["signatures"][0]["match_count"], 1)
        move_log = next(
            item for item in library["logs"] if item["destination_path"]
        )
        self.assertEqual(move_log["status"], "success")
        self.assertEqual(
            Path(move_log["destination_path"]).resolve(),
            (quarantine / learned_file.name).resolve(),
        )

        learned_file.parent.mkdir(parents=True, exist_ok=True)
        learned_file.write_bytes(payload)
        status, _, duplicate_scan = self.request(
            "/api/cleanup/scan", method="POST", payload=scan_payload
        )
        self.assertEqual(status, 200)
        status, _, duplicate_summary = self.request(
            "/api/cleanup/clean",
            method="POST",
            payload={
                "scan_id": duplicate_scan["scan_id"],
                "selected_ids": [duplicate_scan["candidates"][0]["id"]],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(duplicate_summary["duplicates_deleted"], 1)
        self.assertEqual(duplicate_summary["renamed"], 0)
        self.assertFalse(learned_file.exists())
        self.assertEqual(
            (quarantine / learned_file.name).read_bytes(),
            payload,
        )
        status, _, refreshed_library = self.request("/api/cleanup/library")
        self.assertEqual(status, 200)
        self.assertTrue(
            any(
                item["action"] == "duplicate_deleted"
                for item in refreshed_library["logs"]
            )
        )

    def test_local_picker_learns_multiple_files_for_future_scans(self) -> None:
        first = self.root / "first-selected.tmp"
        second = self.root / "second-selected.cache"
        first.write_bytes(b"first-local-junk-signature")
        second.write_bytes(b"second-local-junk-signature")

        with patch(
            "tool_unrar.web_app.NativePathPicker.choose_files",
            return_value=(str(first), str(second)),
        ) as choose_files:
            status, _, learned = self.request(
                "/api/cleanup/library/pick-samples",
                method="POST",
                payload={"initial_path": str(self.root)},
            )

        self.assertEqual(status, 200)
        choose_files.assert_called_once_with(str(self.root))
        self.assertFalse(learned["cancelled"])
        self.assertEqual(learned["selected_count"], 2)
        self.assertEqual(learned["succeeded_count"], 2)
        self.assertEqual(learned["created_count"], 2)
        self.assertEqual(learned["failed_count"], 0)
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())

        status, _, scan = self.request(
            "/api/cleanup/scan",
            method="POST",
            payload={
                "target_path": str(self.root),
                "file_patterns": [],
                "directory_patterns": [],
                "recursive": False,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(scan["total_count"], 2)
        self.assertEqual(
            {candidate["relative_path"] for candidate in scan["candidates"]},
            {first.name, second.name},
        )
        self.assertTrue(
            all(
                candidate["match_source"] == "sample"
                for candidate in scan["candidates"]
            )
        )

    def test_folder_monitor_stabilizes_and_starts_without_overwriting_targets(self) -> None:
        status, _, initial = self.request("/api/monitor")
        self.assertEqual(status, 200)
        self.assertFalse(initial["enabled"])
        self.assertEqual(initial["target_paths"], [str(self.root)])

        status, _, saved = self.request(
            "/api/monitor/settings",
            method="POST",
            payload={
                "enabled": True,
                "auto_extract": False,
                "interval_seconds": 30,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(saved["enabled"])

        self.request("/api/monitor/scan", method="POST", payload={})
        new_archive = self.root / "arrived.7z"
        new_archive.write_bytes(b"new monitored archive")
        _, _, observed = self.request(
            "/api/monitor/scan", method="POST", payload={}
        )
        self.assertEqual(observed["observing_count"], 1)

        connection = sqlite3.connect(str(self.root / "folder_monitor.sqlite3"))
        try:
            with connection:
                connection.execute(
                    "UPDATE monitor_candidates SET first_seen_ts = ? WHERE archive_path = ?",
                    (time.time() - 20, str(new_archive.resolve())),
                )
        finally:
            connection.close()
        _, _, ready = self.request(
            "/api/monitor/scan", method="POST", payload={}
        )
        candidate = next(
            item for item in ready["candidates"] if item["state"] == "pending"
        )

        status, _, processed = self.request(
            "/api/monitor/process",
            method="POST",
            payload={"item_ids": [candidate["id"]]},
        )
        self.assertEqual(status, 200)
        self.assertTrue(processed["process_result"]["started"])
        self.assertEqual(processed["queued_count"], 1)
        task_id = processed["process_result"]["task_id"]

        deadline = time.monotonic() + 5
        snapshot = {}
        while time.monotonic() < deadline:
            _, _, snapshot = self.request(
                "/api/task?task_id={0}&after=0".format(task_id)
            )
            if snapshot["status"] in ("completed", "cancelled", "error"):
                break
            time.sleep(0.03)
        self.assertEqual(snapshot["status"], "completed")
        self.assertEqual(snapshot["summary"]["succeeded"], 1)

        _, _, configuration = self.request("/api/config")
        self.assertEqual(configuration["target_paths"], [str(self.root)])
        self.assertNotEqual(configuration["target_paths"], [str(new_archive)])

    def test_quarantine_api_restores_and_permanently_deletes_by_snapshot_ids(self) -> None:
        quarantine = self.root / "managed-quarantine"
        self.request(
            "/api/cleanup/library/settings",
            method="POST",
            payload={"quarantine_directory": str(quarantine)},
        )
        source = self.root / "restore-me.tmp"
        source.write_bytes(b"old junk")
        scan_payload = {
            "target_path": str(self.root),
            "file_patterns": ["restore-me.tmp"],
            "directory_patterns": [],
            "recursive": False,
        }
        _, _, scan = self.request(
            "/api/cleanup/scan", method="POST", payload=scan_payload
        )
        self.request(
            "/api/cleanup/clean",
            method="POST",
            payload={
                "scan_id": scan["scan_id"],
                "selected_ids": [scan["candidates"][0]["id"]],
            },
        )
        source.write_bytes(b"new file at original location")

        status, _, overview = self.request("/api/cleanup/quarantine")
        self.assertEqual(status, 200)
        self.assertEqual(overview["total_count"], 1)
        self.assertEqual(overview["restorable_count"], 1)
        item = overview["items"][0]
        self.assertNotIn("move_log_id", item)
        status, _, restored = self.request(
            "/api/cleanup/quarantine/restore",
            method="POST",
            payload={
                "snapshot_id": overview["snapshot_id"],
                "item_ids": [item["id"]],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(restored["succeeded"], 1)
        self.assertEqual(source.read_bytes(), b"new file at original location")
        restored_path = Path(restored["restored_paths"][0])
        self.assertEqual(restored_path.read_bytes(), b"old junk")

        orphan = quarantine / "orphan.bin"
        orphan.write_bytes(b"orphan")
        _, _, refreshed = self.request("/api/cleanup/quarantine")
        orphan_item = next(
            item for item in refreshed["items"] if item["name"] == orphan.name
        )
        status, _, deleted = self.request(
            "/api/cleanup/quarantine/delete",
            method="POST",
            payload={
                "snapshot_id": refreshed["snapshot_id"],
                "item_ids": [orphan_item["id"]],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(deleted["succeeded"], 1)
        self.assertFalse(orphan.exists())
        self.assertEqual(deleted["overview"]["management_logs"][0]["action"], "delete")

    def test_open_quarantine_uses_only_saved_server_directory(self) -> None:
        """打开目录接口忽略客户端路径，只使用服务端已保存位置。"""

        quarantine = self.root / "open-this-quarantine"
        other_path = self.root / "must-not-open"
        self.request(
            "/api/cleanup/library/settings",
            method="POST",
            payload={"quarantine_directory": str(quarantine)},
        )
        with patch("tool_unrar.web_app.NativeDirectoryOpener.open") as opener:
            status, _, result = self.request(
                "/api/cleanup/quarantine/open",
                method="POST",
                payload={"path": str(other_path)},
            )

        self.assertEqual(status, 200)
        self.assertEqual(Path(result["directory"]).resolve(), quarantine.resolve())
        self.assertIn("已在系统文件管理器中打开", result["message"])
        opener.assert_called_once_with(quarantine.resolve())


if __name__ == "__main__":
    unittest.main()

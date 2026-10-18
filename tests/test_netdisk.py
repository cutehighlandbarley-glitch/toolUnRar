"""百度网盘网页提取、连接器与持久化记录测试。"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from tool_unrar.netdisk import (
    DiscoveredNetdiskLink,
    FetchedWebsite,
    NetdiskHistoryRepository,
    NetdiskConnectorError,
    NetdiskSettings,
    NetdiskSettingsStore,
    NetdiskWebController,
    OfficialBdpanConnector,
    SafeWebsiteFetcher,
    UnsafeWebsiteError,
    WebsiteFetchError,
    extract_archive_passwords,
    extract_baidu_netdisk_links,
    validate_public_website_url,
)
from tool_unrar.website_auth import WebsiteAccount


class FakeWebsiteFetcher:
    """返回固定页面内容，避免单元测试访问外部网站。"""

    def __init__(self) -> None:
        self.fetch_count = 0

    def fetch(self, source_url: str) -> FetchedWebsite:
        self.fetch_count += 1
        return FetchedWebsite(
            source_url=source_url,
            final_url=source_url,
            title="资源页面",
            content=(
                '<a href="https://pan.baidu.com/s/1DemoLink">资源</a>'
                " 提取码：a1B2 解压密码：archive-secret"
            ),
        )


class FakeConnector:
    """提供可预测的连接状态和转存结果。"""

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
            "username": "测试账号",
        }

    def launch_login(self, settings: NetdiskSettings) -> dict:
        return {"launched": True, "message": "已打开测试终端"}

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
            "remote_path": settings.destination + "/demo.txt",
            "file_count": 1,
        }


class NetdiskParserTests(unittest.TestCase):
    def test_extracts_new_old_links_and_nearby_codes(self) -> None:
        content = """
        <p>第一份：https://pan.baidu.com/s/1AbC_def?pwd=X9y8</p>
        <p>提取码：q2W3 <a href="https://yun.baidu.com/share/init?surl=OldDemo">旧链接</a></p>
        <p><a href="https://pan.baidu.com/s/5Public">公开资源</a></p>
        """
        links = extract_baidu_netdisk_links(content)
        self.assertEqual(len(links), 3)
        by_url = {item.share_url: item for item in links}
        self.assertEqual(
            by_url["https://pan.baidu.com/s/1AbC_def"].extraction_code,
            "X9y8",
        )
        self.assertEqual(
            by_url["https://pan.baidu.com/s/1OldDemo"].extraction_code,
            "q2W3",
        )
        self.assertEqual(
            by_url["https://pan.baidu.com/s/5Public"].extraction_code,
            "",
        )

    def test_deduplicates_link_and_keeps_detected_code(self) -> None:
        content = (
            "https://pan.baidu.com/s/1Same "
            "https://pan.baidu.com/s/1Same 提取码: z9Y8"
        )
        links = extract_baidu_netdisk_links(content)
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].extraction_code, "z9Y8")

    def test_public_url_validation_rejects_private_address(self) -> None:
        def private_resolver(*args: object, **kwargs: object) -> list:
            return [(2, 1, 6, "", ("127.0.0.1", 80))]

        with self.assertRaises(UnsafeWebsiteError):
            validate_public_website_url(
                "http://example.test/page",
                resolver=private_resolver,
                proxies={},
            )

    def test_public_url_validation_accepts_public_address(self) -> None:
        def public_resolver(*args: object, **kwargs: object) -> list:
            return [(2, 1, 6, "", ("93.184.216.34", 443))]

        self.assertEqual(
            validate_public_website_url(
                "https://example.test/resources#part",
                resolver=public_resolver,
                proxies={},
            ),
            "https://example.test/resources",
        )


class AuthenticatedWebsiteFetcherTests(unittest.TestCase):
    def test_b2_jwt_login_and_dynamic_data_use_same_origin(self) -> None:
        fetcher = SafeWebsiteFetcher()
        calls = []

        def fake_post_json(url, origin, data, headers=None):
            calls.append((url, origin, dict(data), dict(headers or {})))
            if url.endswith("/jwt-auth/v1/token"):
                return {"token": "temporary-jwt-token"}
            return [
                {
                    "name": "合集",
                    "button": [
                        {
                            "name": "百度网盘",
                            "link": "/download?post_id=64569&index=0&i=0",
                            "attr": {"tq": "A1b2"},
                        }
                    ],
                    "current_user": {"can": {"allow": True}},
                }
            ]

        fetcher._post_json = fake_post_json
        resolved_links = []

        def fake_resolve(link, origin, headers):
            resolved_links.append((link, origin, dict(headers)))
            return "https://pan.baidu.com/s/1DynamicDemo", "", "archive-secret"

        fetcher._resolve_b2_download_link = fake_resolve
        account = WebsiteAccount(
            "https://example.com",
            "reader@example.com",
            "b2_jwt",
        )

        headers = fetcher._authentication_headers(account, "secret-password")
        dynamic = fetcher._load_b2_download_data(
            "https://example.com/64569",
            '<body class="postid-64569"></body>',
            account.origin,
            headers,
        )

        self.assertEqual(headers["Authorization"], "Bearer temporary-jwt-token")
        self.assertEqual(headers["Cookie"], "b2_token=temporary-jwt-token")
        self.assertEqual(calls[0][0], "https://example.com/wp-json/jwt-auth/v1/token")
        self.assertEqual(calls[0][1], account.origin)
        self.assertEqual(calls[0][2]["password"], "secret-password")
        self.assertEqual(calls[1][2]["post_id"], "64569")
        self.assertEqual(calls[1][3], headers)
        self.assertEqual(
            resolved_links[0][0],
            "/download?post_id=64569&index=0&i=0",
        )
        links = extract_baidu_netdisk_links(dynamic)
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].extraction_code, "A1b2")
        self.assertEqual(extract_archive_passwords(dynamic), ("archive-secret",))

    def test_http_basic_header_is_created_only_for_current_request(self) -> None:
        fetcher = SafeWebsiteFetcher()
        account = WebsiteAccount(
            "https://example.com",
            "reader",
            "http_basic",
        )

        headers = fetcher._authentication_headers(account, "secret")

        self.assertEqual(headers["Authorization"], "Basic cmVhZGVyOnNlY3JldA==")

    def test_b2_download_redirect_is_not_requested_on_external_origin(self) -> None:
        fetcher = SafeWebsiteFetcher()
        fetcher._post_json = Mock(return_value=None)
        response_headers = Message()
        response_headers["Location"] = (
            "https://pan.baidu.com/s/1RedirectDemo?pwd=q2W3"
        )
        opener = Mock()
        opener.open.side_effect = HTTPError(
            "https://example.com/download?post_id=1",
            302,
            "Found",
            response_headers,
            None,
        )

        with patch(
            "tool_unrar.netdisk.validate_public_website_url",
            side_effect=lambda value: value,
        ), patch("tool_unrar.netdisk.build_opener", return_value=opener):
            target = fetcher._resolve_b2_download_link(
                "/download?post_id=1&index=0&i=0",
                "https://example.com",
                {"Authorization": "Bearer temporary-token"},
            )

        self.assertEqual(
            target,
            ("https://pan.baidu.com/s/1RedirectDemo", "q2W3", ""),
        )
        self.assertEqual(opener.open.call_count, 1)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.com/download?post_id=1&index=0&i=0")
        self.assertEqual(
            request.get_header("Authorization"),
            "Bearer temporary-token",
        )

    def test_b2_download_page_api_resolves_redirect_token_and_code(self) -> None:
        fetcher = SafeWebsiteFetcher()
        fetcher._post_json = Mock(
            return_value={
                "button": {
                    "url": "encrypted-download-token",
                    "attr": {"tq": "A1b2", "jy": "archive-secret"},
                },
                "current_user": {"can": {"allow": True}},
            }
        )
        fetcher._resolve_b2_redirect_token = Mock(
            return_value=("https://pan.baidu.com/s/1DynamicPage", "")
        )

        with patch(
            "tool_unrar.netdisk.validate_public_website_url",
            side_effect=lambda value: value,
        ):
            target = fetcher._resolve_b2_download_link(
                "/download?post_id=64569&index=0&i=0",
                "https://example.com",
                {"Authorization": "Bearer temporary-token"},
            )

        self.assertEqual(
            target,
            (
                "https://pan.baidu.com/s/1DynamicPage",
                "A1b2",
                "archive-secret",
            ),
        )
        call = fetcher._post_json.call_args
        self.assertEqual(
            call.args[0],
            "https://example.com/wp-json/b2/v1/getDownloadPageData",
        )
        self.assertEqual(
            call.args[2],
            {"post_id": "64569", "index": "0", "i": "0", "guest": "null"},
        )
        fetcher._resolve_b2_redirect_token.assert_called_once_with(
            "encrypted-download-token",
            "https://example.com",
            {"Authorization": "Bearer temporary-token"},
        )

    def test_b2_download_page_reports_account_without_permission(self) -> None:
        fetcher = SafeWebsiteFetcher()
        fetcher._post_json = Mock(
            return_value={
                "button": {"url": "encrypted-download-token"},
                "current_user": {"can": {"allow": False}},
            }
        )

        with patch(
            "tool_unrar.netdisk.validate_public_website_url",
            side_effect=lambda value: value,
        ), self.assertRaisesRegex(WebsiteFetchError, "没有这个资源的下载权限"):
            fetcher._resolve_b2_download_link(
                "/download?post_id=64569&index=0&i=0",
                "https://example.com",
                {"Authorization": "Bearer temporary-token"},
            )

    def test_b2_download_without_permission_never_resolves_jump_link(self) -> None:
        fetcher = SafeWebsiteFetcher()
        fetcher._resolve_b2_download_link = Mock()
        payload = [
            {
                "name": "会员资源",
                "button": [{"link": "/download?post_id=1"}],
                "current_user": {"can": {"allow": False}},
            }
        ]

        content = fetcher._authorized_b2_download_text(
            payload,
            "https://example.com",
            {"Authorization": "Bearer temporary-token"},
        )

        fetcher._resolve_b2_download_link.assert_not_called()
        self.assertEqual(extract_baidu_netdisk_links(content), ())

    def test_archive_password_extractor_ignores_baidu_extraction_code(self) -> None:
        content = (
            "<script>const placeholder = '解压码：not-a-password';</script>"
            "https://pan.baidu.com/s/1Demo 提取码：A1b2 "
            "解压码（点击复制）：archive-secret "
            "解压密码：\"password with spaces\""
        )

        self.assertEqual(
            extract_archive_passwords(content),
            ("archive-secret", "password with spaces"),
        )


class NetdiskSettingsAndConnectorTests(unittest.TestCase):
    def test_decode_wsl_utf16_diagnostic_without_garbled_text(self) -> None:
        from tool_unrar.netdisk import _decode_process_stream

        warning = "wsl: 检测到 localhost 代理配置"
        self.assertEqual(
            _decode_process_stream(warning.encode("utf-16-le")),
            warning,
        )

    def test_ignore_wsl_warning_when_connector_has_no_message(self) -> None:
        from tool_unrar.netdisk import _useful_connector_output

        self.assertEqual(
            _useful_connector_output("", "wsl: 检测到代理配置\n"),
            "",
        )

    def test_settings_limit_destination_to_application_directory(self) -> None:
        settings = NetdiskSettings.from_mapping(
            {
                "connector_mode": "wsl",
                "executable": "bdpan",
                "wsl_distribution": "Ubuntu",
                "login_script": "/home/demo/baidu-drive/scripts/login.sh",
                "destination": "/apps/bdpan/site-links/2026",
            }
        )
        self.assertEqual(settings.destination, "site-links/2026")
        with self.assertRaisesRegex(Exception, "不能包含"):
            NetdiskSettings.from_mapping({"destination": "../outside"})

    def test_connector_builds_transfer_arguments_without_shell(self) -> None:
        calls = []

        def runner(arguments: object, timeout_seconds: int) -> subprocess.CompletedProcess[str]:
            calls.append((list(arguments), timeout_seconds))
            if "list" in arguments:
                return subprocess.CompletedProcess(
                    list(arguments),
                    0,
                    json.dumps(
                        {
                            "items": [
                                {"fs_id": 1001, "name": "demo.txt", "is_dir": False, "size": 12},
                                {"fs_id": 1002, "name": "another.txt", "is_dir": False, "size": 34},
                            ],
                            "has_more": False,
                        }
                    ),
                    "",
                )
            if "ls" in arguments:
                return subprocess.CompletedProcess(
                    list(arguments), 0,
                    json.dumps([
                        {"server_filename": "demo.txt", "isdir": False, "size": 12},
                        {"server_filename": "another.txt", "isdir": False, "size": 34},
                    ]), "",
                )
            return subprocess.CompletedProcess(
                list(arguments),
                0,
                json.dumps(
                    {
                        "status": "success",
                        "remote_path": "site/demo.txt",
                        "file_count": 1,
                    }
                ),
                "",
            )

        connector = OfficialBdpanConnector(runner=runner)
        settings = NetdiskSettings(
            connector_mode="native",
            executable=sys.executable,
            destination="site",
        )
        result = connector.transfer(
            settings,
            "https://pan.baidu.com/s/1Demo",
            "a1B2",
        )
        self.assertTrue(result["success"])
        self.assertEqual(len(calls), 3)
        list_arguments = calls[0][0]
        select_arguments = calls[1][0]
        self.assertIn("list", list_arguments)
        self.assertIn("select", select_arguments)
        self.assertEqual(select_arguments.count("--fsid"), 2)
        self.assertIn("1001", select_arguments)
        self.assertIn("1002", select_arguments)
        self.assertIn("-p", select_arguments)
        self.assertIn("a1B2", select_arguments)
        self.assertIn("-d", select_arguments)
        self.assertIn("site", select_arguments)
        self.assertNotIn("shell", select_arguments)
        self.assertTrue(all("--no-check-update" in arguments for arguments, _ in calls))
        self.assertEqual(result["file_count"], 2)

    def test_connector_verifies_submitted_transfer_in_remote_directory(self) -> None:
        def runner(arguments: object, timeout_seconds: int) -> subprocess.CompletedProcess[str]:
            command = list(arguments)
            if "list" in command:
                output = json.dumps(
                    {"items": [{"fs_id": 1001, "name": "demo.txt", "is_dir": False, "size": 12}], "has_more": False}
                )
            elif "select" in command:
                output = json.dumps({"status": "submitted"})
            else:
                output = json.dumps(
                    [
                        {
                            "server_filename": "demo.txt",
                            "path": "/apps/bdpan/site/demo.txt",
                            "server_ctime": time.time(),
                            "isdir": False,
                            "size": 12,
                        }
                    ]
                )
            return subprocess.CompletedProcess(command, 0, output, "")

        result = OfficialBdpanConnector(runner=runner).transfer(
            NetdiskSettings(
                connector_mode="native",
                executable=sys.executable,
                destination="site",
            ),
            "https://pan.baidu.com/s/1Demo",
            "",
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["remote_path"], "/apps/bdpan/site")
        self.assertIn("核验", result["message"])

    def test_wsl_login_uses_configured_bdpan_directory_in_path(self) -> None:
        launched = []

        def launcher(arguments, **options):
            launched.append((list(arguments), dict(options)))
            return Mock()

        connector = OfficialBdpanConnector(process_launcher=launcher)
        settings = NetdiskSettings(
            connector_mode="wsl",
            executable="/home/demo/.local/bin/bdpan",
            wsl_distribution="Ubuntu",
            login_script="/home/demo/bdpan/scripts/login.sh",
        )

        with patch(
            "tool_unrar.netdisk.shutil.which",
            return_value="C:\\Windows\\System32\\wsl.exe",
        ):
            result = connector.launch_login(settings)

        self.assertTrue(result["launched"])
        command, options = launched[0]
        self.assertEqual(command[1:3], ["-d", "Ubuntu"])
        self.assertIn("/home/demo/.local/bin", command)
        self.assertIn(settings.login_script, command)
        self.assertIn("按回车键关闭此窗口", command[6])
        self.assertIn("creationflags", options)

    def test_web_oauth_only_accepts_baidu_https_authorization_url(self) -> None:
        def valid_runner(
            arguments: object,
            timeout_seconds: int,
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                list(arguments),
                0,
                (
                    "请访问：https://openapi.baidu.com/oauth/2.0/authorize"
                    "?client_id=demo&redirect_uri=oob"
                ),
                "",
            )

        settings = NetdiskSettings(
            connector_mode="native",
            executable=sys.executable,
        )
        result = OfficialBdpanConnector(runner=valid_runner).begin_oauth(settings)
        self.assertTrue(result["auth_url"].startswith("https://openapi.baidu.com/oauth/"))

        def invalid_runner(
            arguments: object,
            timeout_seconds: int,
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                list(arguments),
                0,
                "https://example.test/oauth/authorize",
                "",
            )

        with self.assertRaises(NetdiskConnectorError):
            OfficialBdpanConnector(runner=invalid_runner).begin_oauth(settings)

    def test_web_oauth_code_only_passes_through_standard_input(self) -> None:
        input_calls = []

        def runner(
            arguments: object,
            timeout_seconds: int,
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                list(arguments),
                0,
                json.dumps({"authenticated": True, "username": "测试账号"}),
                "",
            )

        def input_runner(
            arguments: object,
            input_text: str,
            timeout_seconds: int,
        ) -> subprocess.CompletedProcess[str]:
            input_calls.append((list(arguments), input_text, timeout_seconds))
            return subprocess.CompletedProcess(list(arguments), 0, "登录成功", "")

        code = "0123456789abcdef0123456789abcdef"
        settings = NetdiskSettings(
            connector_mode="native",
            executable=sys.executable,
        )
        result = OfficialBdpanConnector(
            runner=runner,
            input_runner=input_runner,
        ).complete_oauth(settings, code)

        self.assertTrue(result["connector"]["authenticated"])
        arguments, input_text, timeout_seconds = input_calls[0]
        self.assertNotIn(code, arguments)
        self.assertEqual(input_text, code + "\n")
        self.assertEqual(timeout_seconds, 60)
        self.assertIn("--set-code-stdin", arguments)
        with self.assertRaisesRegex(NetdiskConnectorError, "32 位"):
            OfficialBdpanConnector(
                runner=runner,
                input_runner=input_runner,
            ).complete_oauth(settings, "not-a-code")


class NetdiskTransferVerificationTests(unittest.TestCase):
    """用模拟分享和网盘验证内容核验，测试期间不会写入真实网盘。"""

    def setUp(self) -> None:
        self.calls = []
        self.settings = NetdiskSettings(
            connector_mode="native", executable=sys.executable, destination="site",
        )
        self.share = {
            "": [{"fs_id": "1", "name": "旧目录", "is_dir": True, "path": "/旧目录", "size": 0}],
            "/旧目录": [{"fs_id": "2", "name": "资料.zip", "is_dir": False, "size": 123, "md5": "abc"}],
        }
        self.remote = {
            "/apps/bdpan/site": [
                {"server_filename": "无关目录", "isdir": True, "server_ctime": "完全无效的日期"},
                {"server_filename": "旧目录", "isdir": True, "server_ctime": "2025-11-20T17:04:17+08:00"},
            ],
            "/apps/bdpan/site/旧目录": [
                {"server_filename": "资料.zip", "isdir": False, "size": "123", "md5": "abc", "server_ctime": "2025-01-06T22:13:52+08:00"},
            ],
        }
        self.response = {"status": "submitted"}

    def runner(self, arguments, timeout_seconds):
        command = list(arguments)
        self.calls.append(command)
        self.assertIn("--no-check-update", command)
        if "list" in command:
            path = command[command.index("--source-dir") + 1] if "--source-dir" in command else ""
            output = {"items": self.share[path], "has_more": False}
        elif "select" in command:
            output = self.response
        else:
            path = command[command.index("ls") + 1]
            output = self.remote[path]
        # 前后普通日志和数组内部对象不能影响顶层 JSON 的读取。
        text = "连接器日志\n" + json.dumps(output, ensure_ascii=False) + "\n检查结束"
        return subprocess.CompletedProcess(command, 0, text, "")

    def transfer(self, runner=None):
        with patch("tool_unrar.netdisk.time.sleep"):
            return OfficialBdpanConnector(runner=runner or self.runner).transfer(
                self.settings, "https://pan.baidu.com/s/1Demo", "a1B2",
            )

    def assert_pending(self, result):
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["file_count"], 0)
        self.assertIn("待核验", result["message"])
        self.assertEqual(sum("select" in call for call in self.calls), 1)

    def test_existing_directory_with_iso_dates_and_matching_contents_succeeds(self):
        result = self.transfer()
        self.assertTrue(result["success"])
        self.assertEqual(result["file_count"], 1)
        self.assertIn("2 个项目", result["message"])
        self.assertTrue(any("--source-dir" in call for call in self.calls))

    def test_same_name_directory_with_missing_contents_is_pending(self):
        self.remote["/apps/bdpan/site/旧目录"] = []
        result = self.transfer()
        self.assert_pending(result)
        self.assertIn("缺少项目", result["message"])

    def test_size_type_and_digest_mismatches_cannot_report_success(self):
        for field, value in (("size", 122), ("isdir", True), ("md5", "different")):
            with self.subTest(field=field):
                self.calls.clear()
                old = self.remote["/apps/bdpan/site/旧目录"][0][field]
                self.remote["/apps/bdpan/site/旧目录"][0][field] = value
                self.assert_pending(self.transfer())
                self.remote["/apps/bdpan/site/旧目录"][0][field] = old

    def test_claimed_success_is_also_verified(self):
        for status in ("success", "ok"):
            with self.subTest(status=status):
                self.calls.clear()
                self.response = {"status": status, "file_count": 999}
                self.remote["/apps/bdpan/site/旧目录"] = []
                self.assert_pending(self.transfer())

    def test_remote_visibility_delay_only_retries_reads(self):
        queries = 0

        def delayed(arguments, timeout_seconds):
            nonlocal queries
            result = self.runner(arguments, timeout_seconds)
            if "ls" in arguments and "/apps/bdpan/site" in arguments:
                queries += 1
                if queries == 1:
                    return subprocess.CompletedProcess(list(arguments), 0, "[]", "")
            return result

        result = self.transfer(delayed)
        self.assertTrue(result["success"])
        self.assertEqual(queries, 2)
        self.assertEqual(sum("select" in call for call in self.calls), 1)

    def test_malformed_remote_json_is_not_treated_as_empty_directory(self):
        def malformed(arguments, timeout_seconds):
            result = self.runner(arguments, timeout_seconds)
            if "ls" in arguments:
                return subprocess.CompletedProcess(list(arguments), 0, "格式不支持", "")
            return result

        result = self.transfer(malformed)
        self.assert_pending(result)
        self.assertIn("格式不兼容", result["message"])

    def test_read_timeout_retains_submitted_state_and_reason(self):
        def timed_out(arguments, timeout_seconds):
            if "ls" in arguments:
                self.calls.append(list(arguments))
                raise subprocess.TimeoutExpired(arguments, timeout_seconds)
            return self.runner(arguments, timeout_seconds)

        result = self.transfer(timed_out)
        self.assert_pending(result)
        self.assertIn("读取文件清单超时", result["message"])

    def test_submit_timeout_is_unknown_and_never_automatically_resubmitted(self):
        def timed_out(arguments, timeout_seconds):
            if "select" in arguments:
                self.calls.append(list(arguments))
                raise subprocess.TimeoutExpired(arguments, timeout_seconds)
            return self.runner(arguments, timeout_seconds)

        self.assert_pending(self.transfer(timed_out))

    def test_share_api_error_with_zero_process_exit_code_prevents_submission(self):
        def error_runner(arguments, timeout_seconds):
            self.calls.append(list(arguments))
            return subprocess.CompletedProcess(list(arguments), 0, json.dumps({"code": 13003, "data": None, "error": "提取码错误"}), "")

        with self.assertRaisesRegex(NetdiskConnectorError, "提取码"):
            self.transfer(error_runner)
        self.assertFalse(any("select" in call for call in self.calls))

    def test_missing_file_metadata_and_unsafe_name_prevent_submission(self):
        for mutation in ({"size": None}, {"name": "../资料.zip"}, {"is_dir": "未知"}):
            with self.subTest(mutation=mutation):
                self.calls.clear()
                original = dict(self.share["/旧目录"][0])
                self.share["/旧目录"][0].update(mutation)
                with self.assertRaises(NetdiskConnectorError):
                    self.transfer()
                self.assertFalse(any("select" in call for call in self.calls))
                self.share["/旧目录"][0] = original

    def test_manifest_limits_prevent_submission(self):
        with patch("tool_unrar.netdisk.MAX_TRANSFER_MANIFEST_ITEMS", 1):
            with self.assertRaisesRegex(NetdiskConnectorError, "超过核验上限"):
                self.transfer()
        self.assertFalse(any("select" in call for call in self.calls))

    def test_share_and_remote_directory_pagination_are_fully_read(self):
        from tool_unrar.netdisk import NetdiskFileEntry

        def paged(arguments, timeout_seconds):
            command = list(arguments)
            if "list" in command:
                page = int(command[command.index("--page") + 1])
                output = {"items": [{"fs_id": str(page), "name": str(page), "is_dir": False, "size": page}], "has_more": page == 1}
            else:
                offset = int(command[command.index("--start") + 1])
                count = 1000 if offset == 0 else 1
                output = [{"server_filename": str(offset + i), "isdir": False, "size": i} for i in range(count)]
            return subprocess.CompletedProcess(command, 0, json.dumps(output), "")

        connector = OfficialBdpanConnector(runner=paged)
        entries = connector._share_directory([], "链接", "", "", time.monotonic() + 60)
        self.assertEqual([entry.name for entry in entries], ["1", "2"])
        remote = connector._remote_directory([], "/apps/bdpan/site", time.monotonic() + 60)
        self.assertEqual(len(remote), 1001)
        self.assertIsInstance(remote["1000"], NetdiskFileEntry)


class NetdiskControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.store = NetdiskSettingsStore(self.root / "settings.json")
        self.history = NetdiskHistoryRepository(self.root / "history.sqlite3")
        self.fetcher = FakeWebsiteFetcher()
        self.controller = NetdiskWebController(
            settings_store=self.store,
            history=self.history,
            fetcher=self.fetcher,
            connector=FakeConnector(),
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_status_cache_refresh_expiry_and_settings_change(self) -> None:
        """常规检查复用缓存，主动检测、过期或配置变化时重新读取。"""

        with patch.object(self.controller.connector, "status", wraps=self.controller.connector.status) as status:
            self.assertTrue(self.controller.connector_status()["authenticated"])
            self.controller.connector_status()
            self.assertEqual(status.call_count, 1)
            self.assertTrue(self.controller.overview(check_connector=False)["connector"]["authenticated"])
            self.controller.connector_status(force=True)
            self.assertEqual(status.call_count, 2)
            self.controller._connector_status_at -= 61
            self.assertEqual(self.controller.overview(check_connector=False)["connector"]["state"], "unchecked")
            self.controller.connector_status()
            self.assertEqual(status.call_count, 3)
            self.controller.save_settings({"executable": "新的连接器"})
            self.assertEqual(status.call_count, 3)
            self.assertEqual(self.controller.overview(check_connector=False)["connector"]["state"], "unchecked")
            self.controller.connector_status()
            self.assertEqual(status.call_count, 4)

    def test_old_status_request_cannot_repopulate_cache_after_oauth(self) -> None:
        """登录清空缓存时，尚未完成的旧请求不能覆盖新的授权状态。"""

        started = threading.Event()
        release = threading.Event()

        def old_status(settings: NetdiskSettings) -> dict:
            started.set()
            if not release.wait(3):
                raise RuntimeError("测试连接器等待超时")
            return {"available": True, "authenticated": False, "state": "login_required"}

        with patch.object(self.controller.connector, "status", side_effect=old_status):
            worker = threading.Thread(target=self.controller.connector_status)
            worker.start()
            try:
                self.assertTrue(started.wait(3))
                self.controller._clear_connector_status_cache()
            finally:
                release.set()
                worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.controller._connector_status_cache)
        self.assertTrue(self.controller.connector_status()["authenticated"])

    def test_scan_transfer_and_history_store_both_password_types(self) -> None:
        scan = self.controller.scan({"url": "https://example.test/resources"})
        self.assertFalse(scan["cache_hit"])
        self.assertEqual(scan["link_count"], 1)
        self.assertEqual(scan["links"][0]["extraction_code"], "a1B2")
        task = self.controller.start_transfer(
            {
                "scan_id": scan["scan_id"],
                "item_ids": [scan["links"][0]["id"]],
            }
        )
        task.thread.join(timeout=3)
        self.assertEqual(task.status, "completed")
        self.assertEqual(task.summary["succeeded"], 1)
        history = self.history.recent()
        self.assertEqual(history["scans"][0]["archive_passwords"], ["archive-secret"])
        self.assertEqual(
            history["scans"][0]["links"][0]["extraction_code"],
            "a1B2",
        )
        self.assertEqual(len(history["transfers"]), 1)
        self.assertEqual(history["transfers"][0]["has_code"], 1)
        self.assertEqual(history["transfers"][0]["extraction_code"], "a1B2")

    def test_pending_transfer_is_persisted_without_counting_as_success_or_failure(self):
        scan = self.controller.scan({"url": "https://example.test/resources"})
        with patch.object(self.controller.connector, "transfer", return_value={
            "success": False, "status": "submitted", "message": "待核验：目标内容不完整", "file_count": 0,
        }):
            task = self.controller.start_transfer({"scan_id": scan["scan_id"], "item_ids": [scan["links"][0]["id"]]})
            task.thread.join(timeout=3)
        self.assertEqual(task.summary["pending"], 1)
        self.assertEqual(task.summary["succeeded"], 0)
        self.assertEqual(task.summary["failed"], 0)
        history = self.history.recent()
        self.assertEqual(history["transfers"][0]["status"], "submitted")
        self.assertEqual(history["transfer_summary"]["pending"], 1)
        self.assertEqual(history["transfer_summary"]["failed"], 0)
        self.assertEqual(task.snapshot()["events"][-1]["current"], 1)

    def test_unexpected_connector_error_keeps_details_in_events_and_database(self):
        scan = self.controller.scan({"url": "https://example.test/resources"})
        with patch.object(self.controller.connector, "transfer", side_effect=ValueError(
            '日期格式不支持；"access_token": "不能泄露的令牌"',
        )):
            task = self.controller.start_transfer({"scan_id": scan["scan_id"], "item_ids": [scan["links"][0]["id"]]})
            task.thread.join(timeout=3)
        message = self.history.recent()["transfers"][0]["message"]
        self.assertIn("ValueError", message)
        self.assertIn("日期格式不支持", message)
        self.assertNotIn("不能泄露的令牌", message)
        self.assertTrue(any(event["message"] == message for event in task.snapshot()["events"]))
        database_bytes = (self.root / "history.sqlite3").read_bytes()
        self.assertIn(b"a1B2", database_bytes)
        self.assertIn(b"archive-secret", database_bytes)

    def test_page_scan_cache_is_persistent_and_force_refreshable(self) -> None:
        first = self.controller.scan({"url": "https://example.test/resources"})
        second_controller = NetdiskWebController(
            settings_store=self.store,
            history=self.history,
            fetcher=self.fetcher,
            connector=FakeConnector(),
        )

        cached = second_controller.scan(
            {"url": "https://example.test/resources#same-page"}
        )

        self.assertTrue(cached["cache_hit"])
        self.assertEqual(cached["scan_id"], first["scan_id"])
        self.assertEqual(self.fetcher.fetch_count, 1)
        self.assertEqual(len(self.history.recent()["scans"]), 1)

        refreshed = second_controller.scan(
            {
                "url": "https://example.test/resources",
                "force_refresh": True,
            }
        )

        self.assertFalse(refreshed["cache_hit"])
        self.assertNotEqual(refreshed["scan_id"], first["scan_id"])
        self.assertEqual(self.fetcher.fetch_count, 2)
        self.assertEqual(len(self.history.recent()["scans"]), 2)

        with closing(sqlite3.connect(self.history.database_path)) as connection:
            connection.execute(
                "UPDATE netdisk_page_cache SET expires_at = ?",
                ("2000-01-01T00:00:00+00:00",),
            )
            connection.commit()
        permanent = second_controller.scan(
            {"url": "https://example.test/resources"}
        )
        self.assertTrue(permanent["cache_hit"])
        self.assertEqual(self.fetcher.fetch_count, 2)

    def test_account_change_invalidates_matching_origin_cache(self) -> None:
        self.controller.scan({"url": "https://example.test/resources"})
        self.assertIsNotNone(
            self.history.cached_scan("https://example.test/resources")
        )

        account_store = Mock()
        account_store.save_account.return_value = {
            "message": "网站账号已安全保存",
            "account": {"origin": "https://example.test"},
        }
        self.controller.account_store = account_store
        result = self.controller.save_account(
            {"origin": "https://example.test"}
        )

        self.assertEqual(result["cache_invalidated"], 1)
        self.assertIn("缓存已清除", result["message"])
        self.assertIsNone(
            self.history.cached_scan("https://example.test/resources")
        )

    def test_existing_history_database_is_migrated_without_data_loss(self) -> None:
        database_path = self.root / "legacy-history.sqlite3"
        with closing(sqlite3.connect(database_path)) as connection:
            connection.executescript(
                """
                CREATE TABLE netdisk_scans (
                    scan_id TEXT PRIMARY KEY,
                    source_url TEXT NOT NULL,
                    final_url TEXT NOT NULL,
                    page_title TEXT NOT NULL DEFAULT '',
                    link_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE netdisk_discovered_links (
                    id INTEGER PRIMARY KEY,
                    scan_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    share_url TEXT NOT NULL,
                    has_code INTEGER NOT NULL DEFAULT 0,
                    context TEXT NOT NULL DEFAULT '',
                    UNIQUE (scan_id, position)
                );
                CREATE TABLE netdisk_transfers (
                    id INTEGER PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    scan_id TEXT NOT NULL,
                    share_url TEXT NOT NULL,
                    has_code INTEGER NOT NULL DEFAULT 0,
                    destination TEXT NOT NULL,
                    status TEXT NOT NULL,
                    message TEXT NOT NULL DEFAULT '',
                    remote_path TEXT NOT NULL DEFAULT '',
                    file_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                INSERT INTO netdisk_scans VALUES (
                    'legacy', 'https://example.test', 'https://example.test',
                    '旧记录', 0, '2026-01-01T00:00:00+00:00'
                );
                PRAGMA user_version = 1;
                """
            )
            connection.commit()

        repository = NetdiskHistoryRepository(database_path)
        history = repository.recent()

        self.assertEqual(history["scans"][0]["page_title"], "旧记录")
        with closing(sqlite3.connect(database_path)) as connection:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(netdisk_discovered_links)"
                )
            }
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            cache_table = connection.execute(
                """
                SELECT COUNT(*) FROM sqlite_master
                WHERE type = 'table' AND name = 'netdisk_page_cache'
                """
            ).fetchone()[0]
        self.assertIn("extraction_code", columns)
        self.assertEqual(cache_table, 1)
        self.assertEqual(version, 3)

    def test_settings_are_saved_without_oauth_token_fields(self) -> None:
        result = self.controller.save_settings(
            {
                "connector_mode": "native",
                "executable": "bdpan",
                "destination": "web",
            }
        )
        self.assertEqual(result["settings"]["destination"], "web")
        content = (self.root / "settings.json").read_text(encoding="utf-8")
        self.assertNotIn("access_token", content)
        self.assertNotIn("refresh_token", content)


if __name__ == "__main__":
    unittest.main()

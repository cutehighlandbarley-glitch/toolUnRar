"""远端 SSH/SFTP 解压的配置、命令拼接和结果处理测试。"""

from __future__ import annotations

import json
import shlex
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tool_unrar.models import AppSettings, OverwriteMode
from tool_unrar.web_app import RemoteWebController
from tool_unrar.remote import (
    CommandResult,
    RemoteCancelled,
    RemoteConfigError,
    RemoteEntry,
    RemoteError,
    RemoteExtractOptions,
    RemoteExtractionService,
    RemoteHost,
    RemoteHostStore,
    RemoteToolError,
    archive_stem,
    archive_suffix,
    build_extract_command,
    command_summary,
    host_from_mapping,
    output_directory_for,
    parse_tools,
    quote,
)


class FakeConnection:
    """可预测的 SSH/SFTP 替身，按命令前缀返回结果。"""

    def __init__(
        self,
        tools=None,
        entries=None,
        file_exists=True,
        extract_exit=0,
        extract_stderr="",
        executables=None,
        upload_error=None,
        folders=None,
        find_files=None,
        find_exit=0,
        mkdir_exit=0,
        chmod_exit=0,
        password_results=None,
        platform="Linux x86_64",
    ) -> None:
        self.tools = {"7z": "/usr/bin/7z"} if tools is None else tools
        self.entries = entries or []
        self.file_exists = file_exists
        self.extract_exit = extract_exit
        self.extract_stderr = extract_stderr
        self.executables = set(executables or ())
        self.upload_error = upload_error
        self.folders = set(folders if folders is not None else ("/home/tester",))
        self.find_files = list(find_files or [])
        self.find_exit = find_exit
        self.mkdir_exit = mkdir_exit
        self.chmod_exit = chmod_exit
        self.password_results = dict(password_results or {})
        self.platform = platform
        self.commands = []
        self.uploads = []
        self.closed = False

    def fingerprint(self) -> str:
        return "SHA256:fake"

    def server_version(self) -> str:
        return "SSH-2.0-OpenSSH_9.6"

    def home(self) -> str:
        return "/home/tester"

    def listdir(self, path):
        if path != "/home/tester":
            raise OSError("no such directory")
        return list(self.entries)

    def stat(self, path):
        if not self.file_exists:
            raise FileNotFoundError(path)
        return 0o100644

    def file_version(self, path):
        return (0, 0.0)

    def realpath(self, path):
        return path

    def read_bytes(self, path, limit):
        return b""

    def upload(self, local_path, remote_path):
        if self.upload_error is not None:
            raise self.upload_error
        self.uploads.append((Path(local_path), remote_path))

    def run(self, command, timeout=60.0, cancel=None):
        self.commands.append(command)
        if command.startswith("for t in"):
            output = "".join("{0}={1}\n".format(name, path) for name, path in self.tools.items())
            return CommandResult(0, output, "")
        if command == "uname -s -m":
            return CommandResult(0, self.platform, "")
        if command.startswith("test -x"):
            target = command.split("test -x", 1)[1].split("&&", 1)[0].strip().strip("'\"")
            return CommandResult(0, "OK" if target in self.executables else "NO", "")
        if command.startswith("test -d"):
            target = command.split("test -d", 1)[1].split("&&", 1)[0].strip().strip("'\"")
            return CommandResult(0, "OK" if target in self.folders else "NO", "")
        if command.startswith("test -f"):
            return CommandResult(0, "OK" if self.file_exists else "MISSING", "")
        if command.startswith("find "):
            output = "\n".join(self.find_files)
            return CommandResult(self.find_exit, output, "")
        if command.startswith("mkdir -p"):
            target = command.split("mkdir -p", 1)[1].strip().strip("'\"")
            if self.mkdir_exit == 0:
                self.folders.add(target)
                return CommandResult(0, "", "")
            return CommandResult(self.mkdir_exit, "", "Permission denied")
        if command.startswith("chmod "):
            if self.chmod_exit == 0:
                return CommandResult(0, "", "")
            return CommandResult(self.chmod_exit, "", "Operation not permitted")
        if " x " in command or " t " in command:
            summary = "7-Zip\n- 测试文件\nEverything is Ok\n\nSize: 1\nCompressed: 100\n"
            for key, (code, error) in self.password_results.items():
                if "-p" + quote(key) in command:
                    return CommandResult(code, summary if code == 0 else "", error)
            return CommandResult(self.extract_exit, summary if self.extract_exit == 0 else "", self.extract_stderr)
        if command.startswith("rm -f"):
            return CommandResult(0, "", "")
        if " i < /dev/null" in command:
            return CommandResult(0, "7-Zip", "")
        return CommandResult(0, "", "")

    def close(self) -> None:
        self.closed = True


def make_host(**overrides) -> RemoteHost:
    values = dict(
        host_id="host-1",
        name="测试机",
        address="192.0.2.10",
        port=22,
        username="tester",
        password="secret",
        default_path="/home/tester",
        output_mode="subdir",
        delete_after_success=False,
    )
    values.update(overrides)
    return RemoteHost(**values)


def entry(name, directory=False, size=0):
    return RemoteEntry(
        name=name,
        path="/home/tester/" + name,
        is_directory=directory,
        size=size,
        modified=0.0,
        mode=0o040755 if directory else 0o100644,
    )


class ArchiveNameTests(unittest.TestCase):
    def test_suffix_and_stem(self) -> None:
        self.assertEqual(archive_suffix("movie.7z.001"), ".7z.001")
        self.assertEqual(archive_stem("movie.7z.001"), "movie")
        self.assertEqual(archive_stem("data.tar.gz"), "data")
        self.assertEqual(archive_stem("notes.txt"), "notes.txt")
        self.assertEqual(archive_suffix("notes.txt"), "")


class RemoteHostTests(unittest.TestCase):
    def test_store_round_trip_keeps_plaintext_and_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "remote_hosts.json"
            store = RemoteHostStore(path)
            host = store.upsert(
                {
                    "name": "机房",
                    "address": "10.0.0.5",
                    "username": "root",
                    "password": "p@ss word",
                }
            )
            self.assertTrue(path.is_file())
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["hosts"][0]["password"], "p@ss word")
            store.set_fingerprint(host.host_id, "SHA256:abc")
            updated = store.upsert(
                {
                    "id": host.host_id,
                    "name": "机房",
                    "address": "10.0.0.5",
                    "username": "root",
                    "password": "p@ss word",
                    "tool_path": "/opt/7z/7zz",
                    "auto_install_tool": False,
                    "tool_directory": "~/bin",
                }
            )
            self.assertEqual(updated.fingerprint, "SHA256:abc")
            self.assertEqual(updated.tool_path, "/opt/7z/7zz")
            self.assertFalse(updated.auto_install_tool)
            self.assertEqual(updated.tool_directory, "~/bin")
            self.assertEqual(len(store.load()), 1)
            store.delete(host.host_id)
            self.assertEqual(store.load(), ())

    def test_remote_targets_are_stored_per_host(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "remote_hosts.json"
            store = RemoteHostStore(path)
            host = store.upsert(
                {
                    "name": "机房",
                    "address": "10.0.0.5",
                    "username": "root",
                    "password": "pw",
                }
            )
            saved = store.save_targets(
                host.host_id,
                ["/data/main", "/data/backup", "/data/main"],
                ["/data/backup"],
            )
            self.assertEqual(saved["paths"], ["/data/main", "/data/backup"])
            self.assertEqual(saved["disabled"], ["/data/backup"])
            self.assertEqual(store.targets(host.host_id)["paths"], ["/data/main", "/data/backup"])

            store.upsert(
                {
                    "id": host.host_id,
                    "name": "机房",
                    "address": "10.0.0.5",
                    "username": "root",
                    "password": "pw",
                }
            )
            self.assertEqual(store.targets(host.host_id)["disabled"], ["/data/backup"])

            store.delete(host.host_id)
            self.assertEqual(store.targets(host.host_id)["paths"], [])

    def test_host_requires_credentials_and_valid_port(self) -> None:
        with self.assertRaises(RemoteConfigError):
            host_from_mapping({"address": "10.0.0.5", "username": "root"})
        with self.assertRaises(RemoteConfigError):
            host_from_mapping(
                {
                    "address": "10.0.0.5",
                    "username": "root",
                    "password": "x",
                    "port": 70000,
                }
            )
        with self.assertRaises(RemoteConfigError):
            host_from_mapping(
                {
                    "address": "ssh://10.0.0.5/path",
                    "username": "root",
                    "password": "x",
                }
            )


class CommandTests(unittest.TestCase):
    def test_paths_and_passwords_are_quoted_and_masked(self) -> None:
        command = build_extract_command(
            "7z", "/usr/bin/7z", "/srv/it's a dir/a b.7z", "/srv/out dir", "p a'ss"
        )
        self.assertIn(quote("/srv/it's a dir/a b.7z"), command)
        self.assertIn("-p" + quote("p a'ss"), command)
        self.assertLess(command.index(quote("/srv/out dir")), command.index("--"))
        summary = command_summary(command)
        self.assertIn("-p***", summary)
        self.assertNotIn("p a'ss", summary)

    def test_unrar_and_bsdtar_commands(self) -> None:
        self.assertIn("unrar", build_extract_command("unrar", "/usr/bin/unrar", "/a.rar", "/out"))
        self.assertNotIn("--", build_extract_command("unrar", "/usr/bin/unrar", "/a.rar", "/out"))
        self.assertIn(
            "-C " + quote("/out"),
            build_extract_command("bsdtar", "/usr/bin/bsdtar", "/a.tar", "/out"),
        )

    def test_overwrite_switches_follow_local_settings(self) -> None:
        skip = build_extract_command("7z", "/usr/bin/7z", "/a.7z", "/out", "", "skip")
        rename = build_extract_command("7z", "/usr/bin/7z", "/a.7z", "/out", "", "rename")
        overwrite = build_extract_command("7z", "/usr/bin/7z", "/a.7z", "/out", "", "overwrite")
        self.assertIn("-aos", skip)
        self.assertIn("-aou", rename)
        self.assertIn("-aoa", overwrite)
        self.assertIn("-o-", build_extract_command("unrar", "/usr/bin/unrar", "/a.rar", "/out", "", "skip"))
        self.assertIn("-or", build_extract_command("unrar", "/usr/bin/unrar", "/a.rar", "/out", "", "rename"))
        self.assertIn("-o+", build_extract_command("unrar", "/usr/bin/unrar", "/a.rar", "/out", "", "overwrite"))

    def test_output_directory_modes(self) -> None:
        archive = "/data/movie.7z.001"
        self.assertEqual(
            output_directory_for(make_host(), archive), "/data/movie"
        )
        self.assertEqual(
            output_directory_for(make_host(), archive, False), "/data"
        )


class RemoteServiceTests(unittest.TestCase):
    def test_probe_lists_tools_and_home(self) -> None:
        connection = FakeConnection(
            tools={"7z": "/usr/bin/7z", "unrar": "/usr/bin/unrar"}
        )
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.probe(make_host())
        self.assertEqual(result["home"], "/home/tester")
        self.assertEqual(result["tool"], "7z")
        self.assertEqual(result["tools"]["unrar"], "/usr/bin/unrar")
        self.assertTrue(connection.closed)

    def test_list_directory_marks_archives(self) -> None:
        connection = FakeConnection(
            entries=[entry("sub", True), entry("a.zip", size=10), entry("b.txt")]
        )
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.list_directory(make_host(), "~")
        self.assertEqual(result["path"], "/home/tester")
        self.assertEqual(result["parent"], "/home")
        names = [item["name"] for item in result["entries"]]
        self.assertEqual(names, ["sub", "a.zip", "b.txt"])
        self.assertTrue(result["entries"][1]["is_archive"])
        self.assertFalse(result["entries"][2]["is_archive"])

    def test_extract_success_deletes_source_when_requested(self) -> None:
        connection = FakeConnection()
        service = RemoteExtractionService(connector=lambda host: connection)
        events = []
        result = service.extract(
            make_host(),
            ["/home/tester/a.7z"],
            RemoteExtractOptions(password="secret", delete_after_success=True),
            emit=events.append,
        )
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["results"][0]["output_directory"], "/home/tester/a")
        self.assertIn("已删除源压缩包", result["results"][0]["message"])
        self.assertTrue(any(command.startswith("rm -f") for command in connection.commands))
        self.assertTrue(any(event["type"] == "remote_done" for event in events))
        self.assertNotIn("secret", result["results"][0]["command"])

    def test_password_candidates_retry_until_success(self) -> None:
        connection = FakeConnection(
            password_results={
                "bad": (2, "Wrong password"),
                "good": (0, ""),
            }
        )
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.extract(
            make_host(),
            ["/home/tester/a.7z"],
            RemoteExtractOptions(passwords=("bad", "good")),
        )
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual(result["results"][0]["attempts"], 2)
        self.assertIn("远端解压完成", result["results"][0]["message"])

    def test_local_style_options_apply_to_remote_command(self) -> None:
        connection = FakeConnection()
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.extract(
            make_host(),
            ["/data/movie.7z"],
            RemoteExtractOptions(
                overwrite_mode="overwrite",
                extract_to_subdirectory=False,
            ),
        )
        self.assertEqual(result["results"][0]["output_directory"], "/data")
        self.assertIn("-aoa", result["results"][0]["command"])

    def test_extract_reports_wrong_password(self) -> None:
        connection = FakeConnection(extract_exit=2, extract_stderr="Wrong password")
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.extract(
            make_host(), ["/home/tester/a.7z"], RemoteExtractOptions(password="bad")
        )
        self.assertEqual(result["failed"], 1)
        self.assertIn("密码不正确", result["results"][0]["message"])

    def test_extract_without_password_hints_encrypted_archive(self) -> None:
        connection = FakeConnection(extract_exit=2, extract_stderr="Enter password")
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.extract(make_host(), ["/home/tester/a.7z"], RemoteExtractOptions())
        self.assertEqual(result["failed"], 1)
        self.assertIn("密码本中没有可用密码", result["results"][0]["message"])

    def test_missing_remote_file_and_missing_tool(self) -> None:
        service = RemoteExtractionService(
            connector=lambda host: FakeConnection(file_exists=False)
        )
        result = service.extract(make_host(), ["/home/tester/gone.7z"], RemoteExtractOptions())
        self.assertEqual(result["failed"], 1)
        self.assertIn("不存在", result["results"][0]["message"])

        service = RemoteExtractionService(
            connector=lambda host: FakeConnection(tools={})
        )
        with self.assertRaises(RemoteToolError):
            service.extract(
                make_host(auto_install_tool=False),
                ["/home/tester/a.7z"],
                RemoteExtractOptions(),
            )


class ToolInstallTests(unittest.TestCase):
    def test_explicit_tool_path_is_used(self) -> None:
        connection = FakeConnection(
            tools={}, executables={"/opt/7z/7zz"}
        )
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.probe(make_host(tool_path="/opt/7z/7zz"))
        self.assertEqual(result["tool"], "7z")
        self.assertEqual(result["tool_path"], "/opt/7z/7zz")
        self.assertFalse(result["installed"])

    def test_invalid_explicit_tool_path_is_rejected(self) -> None:
        service = RemoteExtractionService(
            connector=lambda host: FakeConnection(tools={})
        )
        with self.assertRaises(RemoteToolError):
            service.extract(
                make_host(tool_path="/opt/missing/7zz"),
                ["/home/tester/a.7z"],
                RemoteExtractOptions(),
            )

    def test_missing_tool_is_uploaded_to_configured_directory(self) -> None:
        connection = FakeConnection(tools={})
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.probe(
            make_host(tool_directory="~/.local/bin", auto_install_tool=True)
        )
        self.assertTrue(result["installed"])
        self.assertEqual(result["tool"], "7z")
        self.assertEqual(result["tool_path"], "/home/tester/.local/bin/7zzs")
        self.assertIn("已上传", result["install_message"])
        self.assertEqual(len(connection.uploads), 1)
        self.assertEqual(connection.uploads[0][1], "/home/tester/.local/bin/7zzs")
        self.assertEqual(connection.uploads[0][0].name, "7zzs")
        self.assertTrue(
            any(command.startswith("mkdir -p") for command in connection.commands)
        )
        self.assertTrue(
            any(command.startswith("chmod 755") for command in connection.commands)
        )

    def test_already_installed_upload_is_skipped(self) -> None:
        connection = FakeConnection(
            tools={}, executables={"/home/tester/.local/bin/7zzs"}
        )
        service = RemoteExtractionService(connector=lambda host: connection)
        with patch("tool_unrar.remote.local_tool_binary", return_value=None):
            result = service.probe(make_host(tool_directory="~/.local/bin", auto_install_tool=False))
        self.assertTrue(result["installed"])
        self.assertEqual(result["install_message"], "使用上次安装的 7zzs")
        self.assertEqual(connection.uploads, [])

    def test_existing_static_tool_on_path_is_used_for_extraction(self) -> None:
        connection = FakeConnection(tools={"7zzs": "/opt/7zzs"})
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.extract(make_host(), ["/home/tester/a.7z"], RemoteExtractOptions())
        self.assertEqual(result["succeeded"], 1)
        self.assertEqual(connection.uploads, [])
        self.assertTrue(any("/opt/7zzs x " in command for command in connection.commands))

    def test_unsupported_architecture_does_not_upload(self) -> None:
        connection = FakeConnection(tools={}, platform="Linux aarch64")
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.probe(make_host())
        self.assertIn("Linux x86_64", result["install_message"])
        self.assertEqual(connection.uploads, [])
        self.assertFalse(any(command.startswith("mkdir -p") for command in connection.commands))

    def test_upload_failure_is_reported(self) -> None:
        from tool_unrar.remote import RemoteError

        connection = FakeConnection(tools={}, upload_error=RemoteError("无法写入"))
        service = RemoteExtractionService(connector=lambda host: connection)
        with self.assertRaises(RemoteToolError) as context:
            service.extract(
                make_host(tool_directory="~/.local/bin"),
                ["/home/tester/a.7z"],
                RemoteExtractOptions(),
            )
        message = str(context.exception)
        self.assertIn("上传 7zzs 失败", message)
        self.assertIn("远端目录 /home/tester/.local/bin", message)

    def test_relative_tool_directory_uses_remote_home(self) -> None:
        connection = FakeConnection(tools={})
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.probe(make_host(tool_directory="bin"))
        self.assertEqual(result["tool_path"], "/home/tester/bin/7zzs")

    def test_mkdir_failure_is_reported(self) -> None:
        connection = FakeConnection(tools={}, mkdir_exit=1)
        service = RemoteExtractionService(connector=lambda host: connection)
        with self.assertRaises(RemoteToolError) as context:
            service.extract(
                make_host(tool_directory="/root/bin"),
                ["/home/tester/a.7z"],
                RemoteExtractOptions(),
            )
        self.assertIn("无法创建远端工具目录", str(context.exception))

    def test_missing_local_file_is_reported(self) -> None:
        service = RemoteExtractionService(
            connector=lambda host: FakeConnection(tools={})
        )
        with patch(
            "tool_unrar.remote.local_tool_binary",
            return_value=Path("/missing/7zzs"),
        ):
            with self.assertRaises(RemoteToolError) as context:
                service.extract(
                    make_host(tool_directory="~/.local/bin"),
                    ["/home/tester/a.7z"],
                    RemoteExtractOptions(),
                )
        self.assertIn("本机 7zzs 不存在", str(context.exception))

    def test_missing_local_binary_is_reported(self) -> None:
        service = RemoteExtractionService(
            connector=lambda host: FakeConnection(tools={})
        )
        with patch("tool_unrar.remote.local_tool_binary", return_value=None):
            with self.assertRaises(RemoteToolError):
                service.extract(
                    make_host(tool_directory="~/.local/bin"),
                    ["/home/tester/a.7z"],
                    RemoteExtractOptions(),
                )

    def test_probe_without_tool_keeps_browsing_available(self) -> None:
        service = RemoteExtractionService(
            connector=lambda host: FakeConnection(tools={})
        )
        with patch("tool_unrar.remote.local_tool_binary", return_value=None):
            result = service.probe(make_host(tool_directory="~/.local/bin"))
        self.assertEqual(result["tool"], "")
        self.assertIn("7zzs", result["install_message"])

    def test_cancel_stops_before_next_archive(self) -> None:
        connection = FakeConnection()
        service = RemoteExtractionService(connector=lambda host: connection)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(RemoteCancelled):
            service.extract(
                make_host(),
                ["/home/tester/a.7z", "/home/tester/b.7z"],
                RemoteExtractOptions(),
                cancel=cancel,
            )


class RemoteFolderScanTests(unittest.TestCase):
    def test_scan_filters_archives_and_dedupes(self) -> None:
        connection = FakeConnection(
            folders={"/data"},
            find_files=["/data/a.7z", "/data/b.txt", "/data/a.7z", "/data/sub/c.rar"],
        )
        service = RemoteExtractionService(connector=lambda host: connection)
        result = service.scan_folders(make_host(), ["/data"], recursive=True)
        self.assertEqual(
            [item["path"] for item in result["archives"]],
            ["/data/a.7z", "/data/sub/c.rar"],
        )
        self.assertEqual(result["total"], 2)
        self.assertNotIn("-maxdepth", connection.commands[-1])

    def test_scan_non_recursive_limits_depth(self) -> None:
        connection = FakeConnection(folders={"/data"}, find_files=["/data/a.7z"])
        service = RemoteExtractionService(connector=lambda host: connection)
        service.scan_folders(make_host(), ["/data"], recursive=False)
        self.assertTrue(any("-maxdepth 1" in command for command in connection.commands))

    def test_scan_missing_folder_and_empty_selection(self) -> None:
        service = RemoteExtractionService(
            connector=lambda host: FakeConnection(folders=set())
        )
        with self.assertRaises(RemoteError):
            service.scan_folders(make_host(), ["/data"], recursive=True)
        with self.assertRaises(RemoteError):
            service.scan_folders(make_host(), [], recursive=True)

    def test_scan_too_many_archives_is_rejected(self) -> None:
        connection = FakeConnection(
            folders={"/data"},
            find_files=["/data/a.7z", "/data/b.7z", "/data/c.7z"],
        )
        service = RemoteExtractionService(connector=lambda host: connection)
        with patch("tool_unrar.remote.MAX_SCAN_ARCHIVES", 2):
            with self.assertRaises(RemoteError):
                service.scan_folders(make_host(), ["/data"], recursive=True)

    def test_scan_failure_is_reported(self) -> None:
        connection = FakeConnection(folders={"/data"}, find_exit=2)
        service = RemoteExtractionService(connector=lambda host: connection)
        with self.assertRaises(RemoteError):
            service.scan_folders(make_host(), ["/data"], recursive=True)


class RemoteControllerSettingsTests(unittest.TestCase):
    def test_remote_options_follow_local_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            password_file = root / "passwords.txt"
            password_file.write_text("pw-one\n", encoding="utf-8")
            settings = AppSettings(
                target_path=None,
                extensions=(".7z",),
                password_file=password_file,
                extract_to_subdirectory=False,
                overwrite_mode=OverwriteMode.OVERWRITE,
                try_empty_password=False,
                delete_after_success=True,
            )
            store = RemoteHostStore(root / "remote_hosts.json")
            host = store.upsert(
                {
                    "name": "测试",
                    "address": "192.0.2.10",
                    "username": "root",
                    "password": "secret",
                }
            )
            captured = {}

            class FakeService:
                def scan_folders(self, host, folders, recursive, **options):
                    captured["folders"] = list(folders)
                    captured["recursive"] = recursive
                    captured["scan_options"] = options
                    return {
                        "total": 1,
                        "archives": [{"path": "/data/a.7z", "name": "a.7z"}],
                    }

                def extract(self, host, paths, options, emit=None, cancel=None, *, before_archive=None):
                    captured["options"] = options
                    captured["paths"] = list(paths)
                    if emit:
                        emit({"type": "remote_done", "succeeded": 1, "failed": 0, "total": 1})
                    return {"succeeded": 1, "failed": 0, "total": 1, "results": []}

            controller = RemoteWebController(
                store,
                service=FakeService(),
                settings_provider=lambda: settings,
            )
            task = controller.start_extract(
                {"host_id": host.host_id, "paths": [], "folders": ["/data"], "disabled_folders": ["/data/closed"]}
            )
            for _ in range(100):
                snapshot = controller.task_snapshot(task["task_id"])
                if snapshot["status"] != "running":
                    break
                time.sleep(0.01)
            options = captured["options"]
            self.assertEqual(captured["folders"], ["/data"])
            self.assertTrue(captured["recursive"])
            self.assertEqual(captured["scan_options"]["disabled_folders"], ["/data/closed"])
            self.assertEqual(captured["scan_options"]["extensions"], settings.extensions)
            self.assertEqual(options.disabled_folders, ("/data/closed",))
            self.assertEqual(captured["paths"], ["/data/a.7z"])
            self.assertEqual(options.passwords, ("pw-one",))
            self.assertEqual(options.overwrite_mode, "overwrite")
            self.assertFalse(options.extract_to_subdirectory)
            self.assertTrue(options.delete_after_success)
            self.assertFalse(options.try_empty_password)


if __name__ == "__main__":
    unittest.main()

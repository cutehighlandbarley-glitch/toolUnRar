"""在临时目录运行回环 SSH/SFTP 服务和真实 7-Zip，不连接用户服务器。"""

from __future__ import annotations

import os
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path

import paramiko

from tool_unrar.remote import RemoteExtractOptions, RemoteExtractionService, RemoteHost, RemoteCancelled, ParamikoConnection, quote
from tool_unrar.password_stats import PasswordStatistics
from tool_unrar.process_utils import background_process_options


def posix_path(path):
    text = Path(path).resolve().as_posix()
    return "/" + text[0].lower() + text[2:] if os.name == "nt" else text


class SandboxSftp(paramiko.SFTPServerInterface):
    """SFTP 仅允许访问本次测试目录。"""

    def __init__(self, server, *args, root, **kwargs):
        super().__init__(server, *args, **kwargs)
        self.root = root
        self.prefix = posix_path(root)

    def local(self, path):
        if path in (".", "~"):
            return self.root
        if not path.startswith(self.prefix + "/") and path != self.prefix:
            raise PermissionError(path)
        target = (self.root / path[len(self.prefix):].lstrip("/")).resolve()
        target.relative_to(self.root)
        return target

    def canonicalize(self, path):
        return posix_path(self.local(path))

    def stat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(self.local(path).stat())
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    lstat = stat

    def list_folder(self, path):
        result = []
        for child in self.local(path).iterdir():
            item = paramiko.SFTPAttributes.from_stat(child.stat())
            item.filename = child.name
            result.append(item)
        return result

    def open(self, path, flags, attr):
        try:
            source = self.local(path).open("rb")
            handle = paramiko.SFTPHandle(flags)
            handle.readfile = source
            return handle
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)


class SandboxServer(paramiko.ServerInterface):
    def __init__(self, root, bash):
        self.root, self.bash = root, bash

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ("tester", "test-only") else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        def execute():
            process = subprocess.Popen([self.bash, "--noprofile", "--norc", "-c", command.decode()],
                                       cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       start_new_session=os.name != "nt",
                                       **background_process_options())
            def pump(source, send):
                try:
                    while True:
                        chunk = source.read1(65536)
                        if not chunk:
                            break
                        send(chunk)
                except (OSError, EOFError):
                    pass
                finally:
                    source.close()
            pumps = [threading.Thread(target=pump, args=(process.stdout, channel.sendall), daemon=True),
                     threading.Thread(target=pump, args=(process.stderr, channel.sendall_stderr), daemon=True)]
            for worker in pumps:
                worker.start()
            try:
                process.wait(timeout=60)
                for worker in pumps:
                    worker.join(2)
                channel.send_exit_status(process.returncode)
            except (OSError, EOFError):
                pass
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                channel.close()
        threading.Thread(target=execute, daemon=True).start()
        return True


class RemoteIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bash = str(Path("C:/Program Files/Git/bin/bash.exe")) if os.name == "nt" else shutil.which("bash")
        cls.seven = Path(__file__).resolve().parents[1] / "7z.exe" if os.name == "nt" else shutil.which("7zz") or shutil.which("7z")
        if not cls.bash or not Path(cls.bash).is_file() or not cls.seven or not Path(cls.seven).is_file():
            raise unittest.SkipTest("未安装真实压缩包集成测试需要的 Bash 和 7-Zip")
        cls.key = paramiko.RSAKey.generate(2048)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="tool-unrar-ssh-test-")
        self.root = Path(self.temporary.name).resolve()
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.listener.settimeout(0.2)
        self.stopped = threading.Event()
        self.transports = []
        self.workers = []

        def accept():
            while not self.stopped.is_set():
                try:
                    client, _ = self.listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                transport = paramiko.Transport(client)
                self.transports.append(transport)
                transport.add_server_key(self.key)
                transport.set_subsystem_handler("sftp", paramiko.SFTPServer, SandboxSftp, root=self.root)
                worker = threading.Thread(target=lambda current=transport: current.start_server(server=SandboxServer(self.root, self.bash)), daemon=True)
                self.workers.append(worker)
                worker.start()
        self.acceptor = threading.Thread(target=accept, daemon=True)
        self.acceptor.start()
        self.host = RemoteHost(host_id="integration", name="隔离回环测试", address="127.0.0.1", port=self.listener.getsockname()[1],
                               username="tester", password="test-only", tool_path=posix_path(self.seven), auto_install_tool=False)
        self.service = RemoteExtractionService()

    def tearDown(self):
        self.stopped.set()
        self.listener.close()
        for transport in self.transports:
            transport.close()
        self.acceptor.join(2)
        for worker in self.workers:
            worker.join(2)
        self.temporary.cleanup()

    def archive(self, name, files, password="", extra=()):
        target = self.root / name
        args = [str(self.seven), "a", "-t7z", "-y", "-bd", str(target)]
        if password:
            args.extend(["-p" + password, "-mhe=on"])
        args.extend(extra)
        args.extend(str(self.root / filename) for filename in files)
        subprocess.run(args, cwd=self.root, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **background_process_options())
        return target

    def test_nested_encryption_extensionless_and_learning_over_real_ssh(self):
        (self.root / "内容.txt").write_text("回环 SSH 真实解压验证", encoding="utf-8")
        self.archive("inner.7z", ["内容.txt"], "correct-password")
        inner = self.root / "inner.7z"
        inner.rename(self.root / "没有后缀")
        browser = self.service.list_directory(self.host, posix_path(self.root), extensions=(".7z",), include_extensionless_files=True)
        self.assertTrue(next(item for item in browser["entries"] if item["name"] == "没有后缀")["is_archive"])
        outer = self.archive("外层.7z", ["没有后缀"], "correct-password")
        (self.root / "没有后缀").unlink()
        password_file = self.root / "passwords.txt"
        password_file.write_text("wrong\ncorrect-password\n", encoding="utf-8")
        events = []
        result = self.service.extract(self.host, [posix_path(outer)], RemoteExtractOptions(
            passwords=("wrong", "correct-password"), password_file=password_file,
            extensions=(".7z",), include_extensionless_files=True, extract_generated_archives=True,
            delete_after_success=True,
        ), emit=events.append)
        self.assertEqual((result["succeeded"], result["failed"]), (2, 0), result)
        self.assertEqual([item["attempts"] for item in result["results"]], [2, 1])
        self.assertEqual((self.root / "外层" / "没有后缀_extracted" / "内容.txt").read_text(encoding="utf-8"), "回环 SSH 真实解压验证")
        self.assertFalse(outer.exists())
        self.assertFalse((self.root / "外层" / "没有后缀").exists())
        self.assertEqual(PasswordStatistics.for_password_file(password_file).snapshot().records["correct-password"].success_count, 2)
        self.assertTrue(any(event["type"] == "remote_discovered" for event in events))

    def test_remote_skip_is_not_a_success_and_preserves_source(self):
        (self.root / "内容.txt").write_text("新的内容", encoding="utf-8")
        archive = self.archive("重名.7z", ["内容.txt"])
        existing = self.root / "重名" / "内容.txt"
        existing.parent.mkdir()
        existing.write_text("旧的内容", encoding="utf-8")
        result = self.service.extract(self.host, [posix_path(archive)], RemoteExtractOptions(delete_after_success=True))
        self.assertEqual(result["failed"], 1, result)
        self.assertIn("解压不完整", result["results"][0]["message"])
        self.assertEqual(existing.read_text(encoding="utf-8"), "旧的内容")
        self.assertTrue(archive.is_file())

    def test_remote_command_preserves_nonzero_status_from_session_leader(self):
        connection = ParamikoConnection(self.host).connect()
        try:
            self.assertEqual(connection.run("exit 17").exit_code, 17)
        finally:
            connection.close()

    def test_scan_primary_volumes_closed_folder_and_large_listing(self):
        closed = self.root / "closed"
        closed.mkdir()
        (closed / "excluded.7z").write_bytes(b"test")
        for name in ("a.part01.rar", "a.part02.rar", "b.7z.001", "b.7z.002", "skip.zip"):
            (self.root / name).write_bytes(b"test")
        for index in range(600):
            (self.root / (str(index).zfill(4) + "-" + "x" * 130 + ".7z")).write_bytes(b"test")
        updates = []
        result = self.service.scan_folders(self.host, [posix_path(self.root)], disabled_folders=[posix_path(closed)],
                                           excluded_extensions=(".zip",), emit=updates.append)
        self.assertEqual(result["total"], 602)
        self.assertFalse(any(item["name"] in ("excluded.7z", "a.part02.rar", "b.7z.002", "skip.zip") for item in result["archives"]))
        self.assertTrue(any(event["scan"]["stage"] == "正在读取远端目录" for event in updates))
        self.assertEqual((updates[-1]["scan"]["files"], updates[-1]["scan"]["archives"]), (605, 602))

    def test_real_multivolume_extraction_removes_only_its_volumes(self):
        (self.root / "data.bin").write_bytes(os.urandom(12000))
        self.archive("volumes.7z", ["data.bin"], "volume-password", extra=("-v4k",))
        unrelated = self.root / "volumes.7z.backup"
        unrelated.write_text("保留", encoding="utf-8")
        first = self.root / "volumes.7z.001"
        result = self.service.extract(self.host, [posix_path(first)], RemoteExtractOptions(password="volume-password", delete_after_success=True))
        self.assertEqual(result["succeeded"], 1, result)
        self.assertGreater(result["results"][0]["deleted_count"], 1)
        self.assertEqual((self.root / "volumes" / "data.bin").read_bytes(), (self.root / "data.bin").read_bytes())
        self.assertFalse(first.exists())
        self.assertTrue(unrelated.exists())

    def test_cancel_terminates_the_actual_remote_command(self):
        marker = self.root / "不应生成.txt"
        cancel = threading.Event()
        connection = ParamikoConnection(self.host).connect()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        try:
            with self.assertRaises(RemoteCancelled):
                connection.run("sleep 2; printf unexpected > " + quote(posix_path(marker)), cancel=cancel)
        finally:
            timer.cancel()
            connection.close()
        time.sleep(2.2)
        self.assertFalse(marker.exists(), "取消后远端命令仍在后台写文件")

    def test_unchanged_existing_nested_archive_is_not_reprocessed(self):
        (self.root / "content.txt").write_text("测试", encoding="utf-8")
        nested = self.archive("old.7z", ["content.txt"])
        output = self.root / "outer"
        output.mkdir()
        shutil.copy2(nested, output / "old.7z")
        outer = self.archive("outer.7z", ["content.txt"])
        result = self.service.extract(self.host, [posix_path(outer)], RemoteExtractOptions(extract_generated_archives=True))
        self.assertEqual(result["succeeded"], 1, result)
        self.assertTrue((output / "old.7z").is_file())
        self.assertFalse((output / "old").exists())

    def test_custom_remote_output_keeps_relative_subdirectory(self):
        (self.root / "content.txt").write_text("测试", encoding="utf-8")
        source_root = self.root / "downloads"
        (source_root / "sub").mkdir(parents=True)
        archive = self.archive("downloads/sub/outer.7z", ["content.txt"])
        host = replace(self.host, output_mode="custom", output_directory=posix_path(self.root / "output"))
        result = self.service.extract(host, [posix_path(archive)], RemoteExtractOptions(scan_roots=(posix_path(source_root),)))
        self.assertEqual(result["succeeded"], 1, result)
        self.assertTrue((self.root / "output" / "sub" / "outer" / "content.txt").is_file())


if __name__ == "__main__":
    unittest.main()

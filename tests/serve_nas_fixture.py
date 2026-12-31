"""为网页检查提供完全隔离的 NAS 目录和数据库。"""

import json
import secrets
import socket
import sys
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path

import paramiko

from tests.test_remote_integration import SandboxServer
from tool_unrar.backend import SevenZipBackend
from tool_unrar.models import AppSettings
from tool_unrar.nas import prepare_nas
from tool_unrar.progress import report_progress
from tool_unrar.web_app import create_web_server


@contextmanager
def forward_to(remote):
    """通过真实 SSH 通道把测试请求转发到隔离的 NAS 测试服务。"""

    destination = remote.server_address
    key = paramiko.RSAKey.generate(2048)
    stop = threading.Event()
    workspace_ready = threading.Event()
    workspace_ready.set()
    transports = []

    def drop_connections():
        for transport in tuple(transports):
            transport.close()

    class ForwardingServer(SandboxServer):
        def __init__(self):
            super().__init__(None, None)
            self.forwarded_channels = set()

        def check_channel_direct_tcpip_request(self, chanid, origin, target):
            if target == destination and workspace_ready.is_set():
                self.forwarded_channels.add(chanid)
                return paramiko.OPEN_SUCCEEDED
            return paramiko.OPEN_FAILED_CONNECT_FAILED

        def check_channel_exec_request(self, channel, command):
            unit = b"toolunrar-nas.service"
            if unit not in command:
                return False

            def reply():
                if b"systemctl show --property=LoadState --value " + unit in command:
                    channel.sendall(b"loaded\n")
                    channel.send_exit_status(0)
                elif b"sudo -S" in command and b"systemctl start --no-ask-password " + unit in command:
                    if channel.makefile("rb").readline() == b"test-only\n":
                        workspace_ready.set()
                        channel.send_exit_status(0)
                    else:
                        channel.send_exit_status(1)
                else:
                    channel.send_exit_status(1)
                # 由客户端读完再关闭通道，避免提前关闭打断 SSH 的请求确认。
                channel.shutdown_write()

            threading.Thread(target=reply, daemon=True).start()
            return True

    def relay(channel):
        with channel, socket.create_connection(destination, timeout=15) as upstream:
            def pump(source, send, finish):
                try:
                    while data := source.recv(65536):
                        send(data)
                    finish()
                except (OSError, EOFError):
                    pass

            upload = threading.Thread(target=pump, args=(channel, upstream.sendall, lambda: upstream.shutdown(socket.SHUT_WR)),
                                      daemon=True)
            upload.start()
            pump(upstream, channel.sendall, channel.shutdown_write)

    def accept_channels(transport):
        forwarding = ForwardingServer()
        transport.start_server(server=forwarding)
        while transport.is_active() and not stop.is_set():
            channel = transport.accept(0.2)
            if channel is not None and channel.chanid in forwarding.forwarded_channels:
                forwarding.forwarded_channels.remove(channel.chanid)
                threading.Thread(target=relay, args=(channel,), daemon=True).start()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        listener.settimeout(0.2)

        def accept_connections():
            while not stop.is_set():
                try:
                    client, _ = listener.accept()
                except socket.timeout:
                    continue
                transport = paramiko.Transport(client)
                transports.append(transport)
                transport.add_server_key(key)
                threading.Thread(target=accept_channels, args=(transport,), daemon=True).start()

        worker = threading.Thread(target=accept_connections, daemon=True)
        worker.start()
        try:
            yield listener.getsockname()[1], drop_connections, workspace_ready.clear
        finally:
            stop.set()
            worker.join(2)
            drop_connections()


def serve_workspace_fixture(remote, root, payload, release_archive, release_operation):
    local_data = root / "local"
    local_data.mkdir()
    local = create_web_server(AppSettings(target_path=None, extensions=(".7z",), password_file=local_data / "passwords.txt"),
                              local_data / "config.json", folder_monitor_start_worker=False, automatic_updates=False)
    with forward_to(remote) as (ssh_port, drop_connections, stop_workspace):
        local.remote_controller.store.upsert({"name": "测试 NAS", "address": "127.0.0.1", "port": ssh_port,
                                               "username": "tester", "password": "test-only",
                                               "workspace_autostart": True})
        worker = threading.Thread(target=local.serve_forever, daemon=True)
        worker.start()
        try:
            print(json.dumps({**payload, "remote_port": remote.server_address[1],
                              "local_url": "http://127.0.0.1:" + str(local.server_address[1])}), flush=True)
            for instruction in sys.stdin:
                instruction = instruction.strip()
                if instruction == "rotate-session":
                    remote.session_token = secrets.token_urlsafe(32)
                elif instruction == "rotate-local-session":
                    local.session_token = secrets.token_urlsafe(32)
                elif instruction == "drop-connection":
                    drop_connections()
                elif instruction == "stop-workspace":
                    stop_workspace()
                elif instruction == "release-archive":
                    release_archive.set()
                elif instruction == "release-operation":
                    release_operation.set()
                else:
                    break
                print(instruction, flush=True)
        finally:
            release_archive.set()
            release_operation.set()
            local.shutdown()
            local.server_close()
            worker.join(3)


def main():
    with tempfile.TemporaryDirectory(prefix="toolunrar-nas-ui-") as temporary:
        root = Path(temporary)
        environment = {key: str(root / name) for key, name in (("TOOL_UNRAR_DATA_DIR", "data"),
            ("TOOL_UNRAR_DOWNLOAD_DIR", "downloads"), ("TOOL_UNRAR_OUTPUT_DIR", "output"), ("TOOL_UNRAR_JUNK_DIR", "junk"))}
        environment["TOOL_UNRAR_DOWNLOAD_SMB_PREFIX"] = r"\\cutefn\Main\Baidu"
        environment["TOOL_UNRAR_BROWSE_START"] = environment["TOOL_UNRAR_DOWNLOAD_DIR"]
        runtime, settings, config = prepare_nas(environment)
        (runtime.junk_directory / "已隔离样本.txt").write_text("用于验证垃圾隔离目录浏览", encoding="utf-8")
        folder = runtime.download_directory / "网页选择测试目录"
        folder.mkdir()
        (folder / "垃圾样本.txt").write_text("虚构垃圾样本，供界面验证", encoding="utf-8")
        organize = runtime.download_directory / "整理测试"
        (organize / "单文件夹").mkdir(parents=True)
        (organize / "单文件夹" / "正文.txt").write_text("用于验证移动预览", encoding="utf-8")
        (organize / "关闭的文件夹").mkdir()
        (organize / "关闭的文件夹" / "保留.txt").write_text("关闭目录中的文件", encoding="utf-8")
        release_archive = threading.Event()

        class PausableBackend(SevenZipBackend):
            def extract(self, archive, destination, candidate, overwrite_mode, cancellation):
                if archive.name == "02-等待测试.zip" and not release_archive.wait(40):
                    raise RuntimeError("测试未及时释放解压任务")
                return super().extract(archive, destination, candidate, overwrite_mode, cancellation)

        server = create_web_server(settings, config, nas_runtime=runtime, folder_monitor_start_worker=False,
                                   backend_factory=PausableBackend.discover, automatic_updates=False)
        release_operation = threading.Event()
        if "--operations" in sys.argv:
            def hold(action):
                def process(data):
                    report_progress("正在处理测试目录", 1, 3)
                    if not release_operation.wait(35):
                        raise RuntimeError("测试未及时释放操作")
                    release_operation.clear()
                    return action(data)
                return process

            server.folder_tools.apply = hold(server.folder_tools.apply)
            server.cleanup_controller.scan = hold(server.cleanup_controller.scan)
            server.cleanup_controller.clean = hold(server.cleanup_controller.clean)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        payload = {"url": "http://127.0.0.1:" + str(server.server_address[1]), "folder": str(folder),
                   "browse_start": str(runtime.download_directory),
                   "organize": str(organize), "organize_share": r"\\cutefn\Main\Baidu\整理测试"}
        try:
            if "--ssh" in sys.argv:
                with zipfile.ZipFile(folder / "回环测试.zip", "w") as archive:
                    archive.writestr("正文.txt", "验证 SSH 工作台解压")
                active_folder = runtime.download_directory / "已有任务测试"
                active_folder.mkdir()
                for name in ("01-先完成.zip", "02-等待测试.zip", "03-暂停后完成.zip"):
                    with zipfile.ZipFile(active_folder / name, "w") as archive:
                        archive.writestr("正文.txt", "验证重新打开时读取已有任务")
                serve_workspace_fixture(server, root, {**payload, "active_folder": str(active_folder)},
                                        release_archive, release_operation)
            else:
                print(json.dumps(payload), flush=True)
                input()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == "__main__":
    main()

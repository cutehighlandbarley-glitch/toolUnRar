"""通过 SSH 启动并连接兼容的 NAS 工作台。"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import shlex
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from http.cookies import CookieError, SimpleCookie
from typing import Callable

from . import __version__
from .progress import report_progress
from .remote import ParamikoConnection, RemoteError, RemoteHost, RemoteHostStore
from .ssh_native import ensure_native_workspace


SESSION_COOKIE_NAME = "tool_unrar_session"
SSH_WORKSPACE_API = "/api/ssh-workspace"
PROXY_PATH = re.compile(r"/api/ssh-workspace/([0-9a-f]{32})(/api/[a-z0-9_-]+(?:/[a-z0-9_-]+)*)")
MAX_WORKSPACES = 12
WORKSPACE_API_VERSION = 1
LEGACY_WORKSPACE_RELEASES = frozenset({"5.26.7", "5.26.8", "5.26.9", "5.26.10"})
WORKSPACE_UNIT = "toolunrar-nas.service"
WORKSPACE_START_TIMEOUT = 35


class WorkspaceDisconnected(RemoteError):
    """当前网页绑定的连接已结束。"""


class WorkspaceSessionExpired(RemoteError):
    """远端服务重启后需要重新取得会话。"""


class WorkspaceEndpointUnavailable(RemoteError):
    """SSH 已认证，但目标工作台端口尚未响应。"""


class ForwardedHTTPConnection(http.client.HTTPConnection):
    """让标准 HTTP 客户端使用 SSH 通道收发数据。"""

    def __init__(self, connection: ParamikoConnection, address: str, port: int, timeout: float):
        super().__init__(address, port, timeout=timeout)
        self.ssh_connection = connection
        self._reading_headers = False

    def connect(self) -> None:
        self.sock = self.ssh_connection.open_forward(self.host, self.port, self.timeout)

    def getresponse(self) -> http.client.HTTPResponse:
        self._reading_headers = True
        try:
            return super().getresponse()
        finally:
            self._reading_headers = False

    def close(self) -> None:
        # 标准 HTTP 客户端会提前关闭 HTTP/1.0 的套接字，普通套接字会保留读流。
        # SSH 通道关闭后无法再接收数据，因此等请求结束后再由调用方关闭。
        if not self._reading_headers:
            super().close()


@contextmanager
def workspace_response(connection, address, port, timeout, method, path, headers, body=None, rpc_path=""):
    if rpc_path:
        channel = connection.open_command_stream(shlex.join(["python3", rpc_path]), timeout)
        try:
            channel.sendall(json.dumps({"method": method, "route": path, "headers": headers}).encode("utf-8") + b"\n")
            if body is not None:
                for chunk in body:
                    channel.sendall(chunk)
            channel.shutdown_write()
            with http.client.HTTPResponse(channel, method=method) as response:
                response.begin()
                yield response
        finally:
            channel.close()
        return
    destination = ForwardedHTTPConnection(connection, address, port, timeout)
    try:
        destination.request(method, path, body=body, headers=headers)
        with destination.getresponse() as response:
            yield response
    finally:
        destination.close()


def service_origin(address: str, port: int) -> str:
    address = address.strip("[]")
    authority = f"[{address}]" if ":" in address else address
    return f"http://{authority}:{port}"


@dataclass(frozen=True)
class SshWorkspace:
    session_id: str
    host: RemoteHost
    address: str
    port: int
    connection: ParamikoConnection
    service_cookie: str
    runtime: str = "existing"
    version: str = ""
    update_deferred: bool = False
    rpc_path: str = ""
    recovery_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @property
    def origin(self) -> str:
        return service_origin(self.address if self.runtime == "native" else self.host.address, self.port)

    def metadata(self) -> dict:
        return {"id": self.session_id, "host_id": self.host.host_id, "name": self.host.name,
                "address": self.host.address,
                "origin": self.origin, "port": self.port, "runtime": self.runtime,
                "version": self.version, "update_deferred": self.update_deferred}

    @contextmanager
    def request(self, method: str, path: str, headers: dict, body=None, *, timeout: float = 3600):
        forwarded = {**headers, "Origin": service_origin(self.address, self.port), "Cookie": self.service_cookie}
        with workspace_response(self.connection, self.address, self.port, timeout, method, path,
                                forwarded, body, self.rpc_path) as response:
            if response.status == 403:
                raise WorkspaceSessionExpired("远端服务会话已失效，正在重新连接")
            yield response


class SshWorkspaces:
    """管理浏览器工作台与 SSH 连接的绑定。"""

    def __init__(self, store: RemoteHostStore | None,
                 connector: Callable[[RemoteHost], ParamikoConnection] = ParamikoConnection):
        self.store = store
        self.connector = connector
        self._workspaces: dict[str, SshWorkspace] = {}
        self._lock = threading.Lock()
        self._closed = False

    def overview(self, session_id: str) -> dict:
        with self._lock:
            current = self._workspaces.get(session_id)
        hosts = [dict(id=host.host_id, name=host.name, address=host.address,
                      username=host.username, port=host.port, workspace_autostart=host.workspace_autostart,
                      workspace_native=bool(host.workspace_native_root))
                 for host in self.store.load()] if self.store is not None else []
        return {"hosts": hosts, "connection": current.metadata() if current else None,
                "startup": self.store.startup_workspace() if self.store else {},
                "last": self.store.last_workspace() if self.store else {}}

    def get(self, session_id: str) -> SshWorkspace:
        with self._lock:
            workspace = self._workspaces.get(session_id)
        if workspace is None:
            raise WorkspaceDisconnected("SSH 工作台连接已结束，请在顶部重新连接")
        return workspace

    def connect(self, host_id: str, port: int, previous_id: str = "",
                remember: bool | None = None) -> SshWorkspace:
        if self.store is None:
            raise RemoteError("此工作台未启用 SSH")
        if not 1 <= port <= 65535:
            raise ValueError("工作台端口必须在 1 到 65535 之间")
        host = self.store.get(host_id)
        report_progress("正在登录 SSH")
        connection = self.connector(host).connect()
        try:
            address, actual_port, cookie, runtime, version, update_deferred, rpc_path = self._establish_workspace(
                connection, host, port
            )
            verified_host = replace(host, fingerprint=connection.fingerprint())
            stable_id = hashlib.sha256(f"{host.host_id}:{actual_port}".encode("utf-8")).hexdigest()[:32]
            workspace = SshWorkspace(stable_id, verified_host, address, actual_port, connection, cookie,
                                     runtime, version, update_deferred, rpc_path)
            with self._lock:
                if self._closed:
                    raise RemoteError("本机工作台正在关闭")
                previous = self._workspaces.get(previous_id) if previous_id != stable_id else None
                replaced_same = self._workspaces.get(stable_id)
                if len(self._workspaces) >= MAX_WORKSPACES and previous is None and replaced_same is None:
                    raise RemoteError("SSH 工作台连接数已满，请先断开闲置连接")
                if not host.fingerprint:
                    self.store.set_fingerprint(host.host_id, verified_host.fingerprint)
                if remember is not None:
                    self.store.save_startup_workspace(host_id, port, remember)
                self._workspaces[workspace.session_id] = workspace
                if previous_id and previous_id != stable_id:
                    self._workspaces.pop(previous_id, None)
        except BaseException:
            connection.close()
            raise
        if previous is not None:
            previous.connection.close()
        if replaced_same is not None and replaced_same is not previous:
            replaced_same.connection.close()
        return workspace

    def _establish_workspace(self, connection: ParamikoConnection, host: RemoteHost,
                             port: int) -> tuple[str, int, str, str, str, bool, str]:
        native = {}
        actual_port = port
        if host.workspace_native_root:
            native = ensure_native_workspace(connection, host, port)
            address = "127.0.0.1"
            rpc_path = native.get("rpc_path", "")
            if not isinstance(rpc_path, str) or not rpc_path.startswith("/") or not rpc_path.endswith("/rpc.py"):
                raise RemoteError("远端原生工作台接口入口无效")
            cookie = self._verify_service(connection, address, port, rpc_path)
        else:
            try:
                address, cookie = self._connect_endpoint(connection, host, port)
                rpc_path = ""
            except WorkspaceEndpointUnavailable:
                # 远端未运行常驻服务时，自动部署原生工作台，提高各类 Linux/NAS 的普适性。
                actual_port = port if port >= 1024 else 18765
                native = ensure_native_workspace(connection, host, actual_port)
                address = "127.0.0.1"
                rpc_path = native.get("rpc_path", "")
                if not isinstance(rpc_path, str) or not rpc_path.startswith("/") or not rpc_path.endswith("/rpc.py"):
                    raise RemoteError("远端原生工作台接口入口无效")
                cookie = self._verify_service(connection, address, actual_port, rpc_path)
        return (
            address,
            actual_port,
            cookie,
            "native" if native else "existing",
            str(native.get("version", "")),
            bool(native.get("deferred") or native.get("rollback")),
            rpc_path,
        )

    def _connect_endpoint(self, connection: ParamikoConnection, host: RemoteHost, port: int) -> tuple[str, str]:
        def probe() -> tuple[str, str]:
            for address in dict.fromkeys((host.address.strip("[]"), "127.0.0.1")):
                try:
                    return address, self._verify_service(connection, address, port)
                except WorkspaceEndpointUnavailable:
                    continue
            raise WorkspaceEndpointUnavailable(
                f"SSH 已连接，但工作台端口 {port} 暂无响应，请检查远端服务和 SSH 转发"
            )

        report_progress("正在检查远端工作台端口")
        try:
            return probe()
        except WorkspaceEndpointUnavailable:
            if not host.workspace_autostart:
                raise

        report_progress("正在启动远端工作台")
        self._start_remote_service(connection, host)
        deadline = time.monotonic() + WORKSPACE_START_TIMEOUT
        while True:
            try:
                return probe()
            except WorkspaceEndpointUnavailable as error:
                if time.monotonic() >= deadline:
                    raise RemoteError(f"已请求启动远端服务，端口 {port} 仍未就绪，请检查容器状态和 SSH 转发") from error
                time.sleep(0.75)

    @staticmethod
    def _start_remote_service(connection: ParamikoConnection, host: RemoteHost) -> None:
        service = connection.run(f"systemctl show --property=LoadState --value {WORKSPACE_UNIT}", timeout=8)
        if service.exit_code != 0 or service.stdout.strip() != "loaded":
            raise RemoteError(f"远端未找到已安装的 {WORKSPACE_UNIT} 服务")
        start = f"/usr/bin/systemctl start --no-ask-password {WORKSPACE_UNIT}"
        result = connection.run(f"sudo -n -- {start}", timeout=25)
        if result.exit_code != 0 and host.password and not any(linebreak in host.password for linebreak in "\r\n"):
            result = connection.run(f"sudo -S -p '' -- {start}", timeout=25,
                                    stdin=(host.password + "\n").encode("utf-8"))
        if result.exit_code != 0:
            raise RemoteError(f"SSH 已验证，但无法启动 {WORKSPACE_UNIT}。请检查该账号的 sudo 权限和飞牛服务状态")

    def check_health(self, session_id: str) -> None:
        """通过只读请求恢复连接，保留页面编号，提交中的操作仍由原请求处理。"""
        workspace = self.get(session_id)
        with workspace.recovery_lock:
            workspace = self.get(session_id)
            try:
                with workspace.request("GET", "/api/nas", {}, timeout=10) as response:
                    if response.status == 200:
                        response.read()
                        return
            except (RemoteError, OSError, http.client.HTTPException):
                pass

            connection = workspace.connection
            if not connection.is_connected():
                connection = self.connector(workspace.host).connect()
            try:
                try:
                    cookie = self._verify_service(connection, workspace.address, workspace.port, workspace.rpc_path)
                    updated = replace(workspace, connection=connection, service_cookie=cookie)
                except (RemoteError, OSError, http.client.HTTPException):
                    # 远端主机重启、原生工作台退出或端口状态变化时，重新探测或拉起远端工作台。
                    address, actual_port, cookie, runtime, version, update_deferred, rpc_path = self._establish_workspace(
                        connection, workspace.host, workspace.port
                    )
                    updated = replace(
                        workspace,
                        address=address,
                        port=actual_port,
                        connection=connection,
                        service_cookie=cookie,
                        runtime=runtime,
                        version=version,
                        update_deferred=update_deferred,
                        rpc_path=rpc_path,
                    )
                with self._lock:
                    if self._workspaces.get(session_id) is not workspace:
                        raise WorkspaceDisconnected("SSH 工作台连接已结束，请在顶部重新连接")
                    self._workspaces[session_id] = updated
            except BaseException:
                if connection is not workspace.connection:
                    connection.close()
                raise
            if connection is not workspace.connection:
                workspace.connection.close()

    @staticmethod
    def _verify_service(connection: ParamikoConnection, address: str, port: int, rpc_path: str = "") -> str:
        def read(path: str, cookie: str = "") -> tuple[bytes, str]:
            try:
                with workspace_response(connection, address, port, 10, "GET", path,
                                        {"Cookie": cookie} if cookie else {}, rpc_path=rpc_path) as response:
                    status = response.status
                    body = response.read(512 * 1024) if status == 200 else b""
                    cookie_header = response.getheader("Set-Cookie", "")
            except (OSError, http.client.HTTPException, RemoteError) as error:
                if path == "/api/health":
                    raise WorkspaceEndpointUnavailable("远端端口暂未响应") from error
                raise RemoteError(f"远端工作台接口 {path} 未完整响应") from error
            if status != 200:
                raise RemoteError(f"远端工作台接口 {path} 返回 HTTP {status}")
            return body, cookie_header

        health, _ = read("/api/health")
        try:
            info = json.loads(health)
        except ValueError as error:
            raise RemoteError("该端口未提供 toolUnRar 工作台") from error
        if not isinstance(info, dict) or info.get("status") != "ok" or not isinstance(info.get("version"), str):
            raise RemoteError("该端口未提供 toolUnRar 服务")
        revision = info.get("ssh_workspace_api")
        compatible = (type(revision) is int and revision == WORKSPACE_API_VERSION) or (
            revision is None and info["version"] in LEGACY_WORKSPACE_RELEASES | {__version__}
        )
        if not compatible:
            raise RemoteError(f"SSH 已连接，工作台接口版本不兼容。本机 {__version__}，远端 {info['version']}")
        _, raw_cookie = read("/")
        try:
            cookie = SimpleCookie(raw_cookie).get(SESSION_COOKIE_NAME)
        except CookieError:
            cookie = None
        if not cookie or not cookie.value:
            raise RemoteError("未取得远端工作台会话")
        session_cookie = f"{SESSION_COOKIE_NAME}={cookie.coded_value}"
        report_progress("正在读取远端目录配置")
        nas, _ = read("/api/nas", session_cookie)
        overview = json.loads(nas)
        if not isinstance(overview, dict) or not overview.get("enabled"):
            raise RemoteError("远端需以 NAS 常驻模式运行，才能在网页中浏览和处理文件")
        return session_cookie

    def disconnect(self, session_id: str) -> None:
        with self._lock:
            workspace = self._workspaces.pop(session_id, None)
        if workspace is not None:
            workspace.connection.close()

    def close(self) -> None:
        with self._lock:
            workspaces = tuple(self._workspaces.values())
            self._workspaces.clear()
            self._closed = True
        for workspace in workspaces:
            workspace.connection.close()

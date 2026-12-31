"""远端 SSH/SFTP 解压：主机配置、目录浏览、工具探测和解压执行。

约定：
- 主机账号密码只保存在本机配置的 ssh 区段，界面明文显示，不写入日志。
- 远端命令一律经过 shell 转义；路径和密码中的控制字符会被拒绝。
- 首次连接记录主机指纹，之后指纹变化必须由用户显式重新信任。
"""

from __future__ import annotations

import base64
import hashlib
import json
import posixpath
import re
import shlex
import stat
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple

from .scanner import ArchiveScanner, ArchiveScanProgress
from .settings_file import SettingsSection, settings_store

try:  # 远端解压是可选功能，未安装依赖时给出中文提示而不是导入失败。
    import paramiko
except ImportError:  # pragma: no cover - 仅在缺少依赖时触发
    paramiko = None


ARCHIVE_SUFFIXES = (
    ".tar.bz2",
    ".tar.xz",
    ".tar.gz",
    ".tar.zst",
    ".part1.rar",
    ".7z.001",
    ".tbz2",
    ".tgz",
    ".txz",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".bz2",
    ".xz",
    ".zst",
    ".001",
)

OUTPUT_MODES = ("subdir", "beside", "custom")
FULL_SEVEN_ZIP_TOOLS = ("7z", "7zz", "7zzs")
TOOL_CANDIDATES = (*FULL_SEVEN_ZIP_TOOLS, "7za", "unrar", "bsdtar")
UPLOAD_TOOL_NAME = "7zzs"
DEFAULT_TOOL_DIRECTORY = "~/.local/bin"
MAX_OUTPUT_BYTES = 64 * 1024
MAX_SCAN_OUTPUT_BYTES = 16 * 1024 * 1024
MAX_REMOTE_TARGETS = 50
TOOL_DETECT_COMMAND = (
    'for t in ' + " ".join(TOOL_CANDIDATES) + '; do p=$(command -v "$t" 2>/dev/null) '
    '&& printf "%s=%s\\n" "$t" "$p"; done'
)
CONNECT_TIMEOUT = 12.0
LIST_TIMEOUT = 20.0
EXTRACT_TIMEOUT = 3600.0
SCAN_TIMEOUT = 300.0
MAX_SCAN_ARCHIVES = 2000


class RemoteError(RuntimeError):
    """远端解压的统一异常基类。"""


class RemoteConfigError(RemoteError):
    """主机配置不完整或格式不正确。"""


class RemoteHostKeyError(RemoteError):
    """主机指纹与首次记录不一致，需要用户显式重新信任。"""


class RemoteAuthError(RemoteError):
    """账号、密码或私钥认证失败。"""


class RemoteToolError(RemoteError):
    """远端没有可用的解压工具。"""


class RemoteCancelled(RemoteError):
    """用户取消了远端解压。"""


def archive_suffix(name: str) -> str:
    """返回文件名命中的压缩包后缀，没有命中时返回空字符串。"""

    folded = name.casefold()
    for suffix in ARCHIVE_SUFFIXES:
        if folded.endswith(suffix) and len(name) > len(suffix):
            return suffix
    return ""


def is_archive_name(name: str) -> bool:
    return bool(archive_suffix(name))


def archive_stem(name: str) -> str:
    """去掉压缩包后缀，得到输出子目录名。"""

    suffix = archive_suffix(name)
    return name[: len(name) - len(suffix)] if suffix else name


def normalize_remote_path(value: Any, field: str = "远端路径") -> str:
    """校验远端路径，拒绝换行、控制字符和空值。"""

    text = str(value if value is not None else "").strip()
    if not text:
        raise RemoteConfigError("{0}不能为空".format(field))
    if len(text) > 4096:
        raise RemoteConfigError("{0}过长".format(field))
    if any(ord(character) < 32 or ord(character) == 127 for character in text):
        raise RemoteConfigError("{0}不能包含换行或控制字符".format(field))
    return text


def normalize_password(value: Any, field: str = "密码") -> str:
    text = str(value if value is not None else "")
    if any(ord(character) < 32 or ord(character) == 127 for character in text):
        raise RemoteConfigError("{0}不能包含换行或控制字符".format(field))
    return text


def remote_join(directory: str, name: str) -> str:
    return posixpath.join(directory or "/", name)


def quote(value: str) -> str:
    return shlex.quote(value)


def normalize_remote_targets(
    paths: Sequence[str], disabled: Sequence[str]
) -> Dict[str, List[str]]:
    """校验并去重远端文件夹列表，disabled 里只保留仍存在的路径。"""

    values: List[str] = []
    seen = set()
    for item in paths:
        path = normalize_remote_path(item, "远端文件夹")
        key = posixpath.normpath(path)
        if key in seen:
            continue
        seen.add(key)
        values.append(path)
        if len(values) > MAX_REMOTE_TARGETS:
            raise RemoteConfigError(
                "每台服务器最多保存 {0} 个远端文件夹".format(MAX_REMOTE_TARGETS)
            )
    disabled_keys = {posixpath.normpath(str(item)) for item in disabled}
    return {
        "paths": values,
        "disabled": [path for path in values if posixpath.normpath(path) in disabled_keys],
    }


@dataclass(frozen=True)
class RemoteHost:
    """一台允许远端解压的 SSH/SFTP 主机。"""

    host_id: str
    name: str
    address: str
    port: int = 22
    username: str = ""
    password: str = ""
    key_path: str = ""
    default_path: str = "~"
    output_mode: str = "subdir"
    output_directory: str = ""
    delete_after_success: bool = False
    fingerprint: str = ""
    tool_path: str = ""
    auto_install_tool: bool = True
    tool_directory: str = DEFAULT_TOOL_DIRECTORY
    workspace_autostart: bool = False
    workspace_native_root: str = ""

    def to_mapping(self) -> Dict[str, Any]:
        return {
            "id": self.host_id,
            "name": self.name,
            "address": self.address,
            "port": self.port,
            "username": self.username,
            "password": self.password,
            "key_path": self.key_path,
            "default_path": self.default_path,
            "output_mode": self.output_mode,
            "output_directory": self.output_directory,
            "delete_after_success": self.delete_after_success,
            "fingerprint": self.fingerprint,
            "tool_path": self.tool_path,
            "auto_install_tool": self.auto_install_tool,
            "tool_directory": self.tool_directory,
            "workspace_autostart": self.workspace_autostart,
            "workspace_native_root": self.workspace_native_root,
        }


def host_from_mapping(data: Dict[str, Any]) -> RemoteHost:
    """把界面或 JSON 提交的数据规范化为远端主机。"""

    address = str(data.get("address", "")).strip()
    if not address:
        raise RemoteConfigError("主机地址不能为空")
    if any(character.isspace() for character in address):
        raise RemoteConfigError("主机地址不能包含空格")
    if "://" in address or "/" in address:
        raise RemoteConfigError("主机地址只填写 IP 或域名，不要带协议或路径")
    try:
        port = int(data.get("port", 22))
    except (TypeError, ValueError) as error:
        raise RemoteConfigError("端口必须是 1-65535 的整数") from error
    if not 1 <= port <= 65535:
        raise RemoteConfigError("端口必须是 1-65535 的整数")
    username = str(data.get("username", "")).strip()
    if not username:
        raise RemoteConfigError("用户名不能为空")
    if any(ord(character) < 32 or ord(character) == 127 for character in username):
        raise RemoteConfigError("用户名不能包含控制字符")
    password = normalize_password(data.get("password", ""))
    key_path = str(data.get("key_path", "")).strip()
    if key_path:
        if not Path(key_path).is_file():
            raise RemoteConfigError("私钥文件不存在：{0}".format(key_path))
    if not password and not key_path:
        raise RemoteConfigError("请填写密码或选择私钥文件")
    default_path = normalize_remote_path(data.get("default_path", "~"), "默认目录")
    output_mode = str(data.get("output_mode", "subdir"))
    if output_mode not in OUTPUT_MODES:
        raise RemoteConfigError("输出方式不正确")
    output_directory = str(data.get("output_directory", "")).strip()
    if output_mode == "custom":
        output_directory = normalize_remote_path(output_directory, "输出目录")
    else:
        output_directory = ""
    name = str(data.get("name", "")).strip() or address
    if len(name) > 80:
        raise RemoteConfigError("主机名称过长")
    if any(ord(character) < 32 or ord(character) == 127 for character in name):
        raise RemoteConfigError("主机名称不能包含控制字符")
    tool_path = str(data.get("tool_path", "")).strip()
    if tool_path:
        tool_path = normalize_remote_path(tool_path, "远端工具路径")
    tool_directory = normalize_remote_path(
        str(data.get("tool_directory", "")).strip() or DEFAULT_TOOL_DIRECTORY,
        "工具安装目录",
    )
    native_root = str(data.get("workspace_native_root", "")).strip()
    if native_root:
        native_root = normalize_remote_path(native_root, "原生工作台目录")
        if not native_root.startswith(("/", "~/")) or native_root in ("/", "~/"):
            raise RemoteConfigError("原生工作台目录必须是绝对路径或以 ~/ 开头")
    return RemoteHost(
        host_id=str(data.get("id", "")).strip() or uuid.uuid4().hex,
        name=name,
        address=address,
        port=port,
        username=username,
        password=password,
        key_path=key_path,
        default_path=default_path,
        output_mode=output_mode,
        output_directory=output_directory,
        delete_after_success=bool(data.get("delete_after_success", False)),
        fingerprint=str(data.get("fingerprint", "")).strip(),
        tool_path=tool_path,
        auto_install_tool=bool(data.get("auto_install_tool", True)),
        tool_directory=tool_directory,
        workspace_autostart=data.get("workspace_autostart") is True,
        workspace_native_root=native_root,
    )


class RemoteHostStore:
    """保存 SSH 主机、工作台首选项和各自的远端目录。"""

    def __init__(self, path: Path | SettingsSection) -> None:
        self._settings = settings_store(path)
        self.path = self._settings.path

    def _read_document(self) -> Dict[str, Any]:
        try:
            return self._settings.read()
        except (OSError, ValueError) as error:
            raise RemoteConfigError("无法读取远端主机配置") from error

    def load(self) -> Tuple[RemoteHost, ...]:
        return self._load_hosts(self._read_document())

    @staticmethod
    def _load_hosts(data: Dict[str, Any]) -> Tuple[RemoteHost, ...]:
        entries = data.get("hosts", [])
        hosts: List[RemoteHost] = []
        for entry in entries:
            if isinstance(entry, dict):
                try:
                    hosts.append(host_from_mapping(entry))
                except RemoteConfigError:
                    continue
        return tuple(hosts)

    def save(self, hosts: Sequence[RemoteHost]) -> None:
        with self._settings.edit() as document:
            document.update(version=1, hosts=[host.to_mapping() for host in hosts])

    def targets(self, host_id: str) -> Dict[str, List[str]]:
        document = self._read_document()
        entry = document.get("targets", {}).get(host_id, {})
        paths = [str(item) for item in entry.get("paths", []) if isinstance(item, str)]
        disabled = [str(item) for item in entry.get("disabled", []) if isinstance(item, str)]
        return {"paths": paths, "disabled": disabled}

    def startup_workspace(self) -> Dict[str, Any]:
        preference = self._read_document().get("startup_workspace")
        if not isinstance(preference, dict):
            return {}
        if not any(host.host_id == preference.get("host_id") for host in self.load()):
            return {}
        port = preference.get("port")
        return preference if type(port) is int and 1 <= port <= 65535 else {}

    def save_startup_workspace(self, host_id: str, port: int, enabled: bool) -> None:
        with self._settings.edit() as document:
            document["last_workspace"] = {"host_id": host_id, "port": port}
            if enabled:
                document["startup_workspace"] = document["last_workspace"]
            else:
                document.pop("startup_workspace", None)

    def last_workspace(self) -> Dict[str, Any]:
        data = self._read_document()
        preference = data.get("last_workspace", data.get("startup_workspace", {}))
        return preference if isinstance(preference, dict) else {}

    def save_targets(
        self, host_id: str, paths: Sequence[str], disabled: Sequence[str]
    ) -> Dict[str, List[str]]:
        normalized = normalize_remote_targets(paths, disabled)
        with self._settings.edit() as document:
            if not any(host.host_id == host_id for host in self._load_hosts(document)):
                raise RemoteConfigError("远端主机不存在")
            document.setdefault("targets", {})[host_id] = normalized
        return normalized

    def upsert(self, data: Dict[str, Any]) -> RemoteHost:
        host = host_from_mapping(data)
        with self._settings.edit() as document:
            hosts = list(self._load_hosts(document))
            for index, existing in enumerate(hosts):
                if existing.host_id == host.host_id:
                    # 普通界面编辑保留已有主机指纹和未编辑的自动启动选项。
                    if not str(data.get("fingerprint", "")).strip():
                        host = replace(host, fingerprint=existing.fingerprint)
                    if "workspace_autostart" not in data:
                        host = replace(host, workspace_autostart=existing.workspace_autostart)
                    if "workspace_native_root" not in data:
                        host = replace(host, workspace_native_root=existing.workspace_native_root)
                    hosts[index] = host
                    break
            else:
                hosts.append(host)
            document.update(version=1, hosts=[item.to_mapping() for item in hosts])
        return host

    def get(self, host_id: str) -> RemoteHost:
        for host in self.load():
            if host.host_id == host_id:
                return host
        raise RemoteConfigError("远端主机不存在")

    def delete(self, host_id: str) -> None:
        with self._settings.edit() as document:
            document["hosts"] = [entry for entry in document.get("hosts", [])
                                 if not (isinstance(entry, dict) and str(entry.get("id", "")) == host_id)]
            document.get("targets", {}).pop(host_id, None)
            for name in ("startup_workspace", "last_workspace"):
                preference = document.get(name)
                if isinstance(preference, dict) and preference.get("host_id") == host_id:
                    document.pop(name, None)

    def set_fingerprint(self, host_id: str, fingerprint: str) -> RemoteHost:
        with self._settings.edit() as document:
            hosts = list(self._load_hosts(document))
            for index, host in enumerate(hosts):
                if host.host_id == host_id:
                    hosts[index] = replace(host, fingerprint=fingerprint)
                    document["hosts"] = [item.to_mapping() for item in hosts]
                    return hosts[index]
            raise RemoteConfigError("远端主机不存在")


@dataclass(frozen=True)
class RemoteEntry:
    name: str
    path: str
    is_directory: bool
    size: int
    modified: float
    mode: int

    def to_mapping(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "is_directory": self.is_directory,
            "size": self.size,
            "modified": self.modified,
            "is_archive": (not self.is_directory) and is_archive_name(self.name) and ArchiveScanner.is_primary_volume(PurePosixPath(self.name)),
        }


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    truncated: bool = False


class SshConnection(Protocol):
    """SSH/SFTP 连接的最小接口，便于测试替换。"""

    def fingerprint(self) -> str: ...
    def server_version(self) -> str: ...
    def home(self) -> str: ...
    def listdir(self, path: str) -> List[RemoteEntry]: ...
    def stat(self, path: str) -> int: ...
    def upload(self, local_path: Path, remote_path: str) -> None: ...
    def read_bytes(self, path: str, limit: int) -> bytes: ...
    def file_version(self, path: str) -> Tuple[int, float]: ...
    def realpath(self, path: str) -> str: ...
    def run(
        self, command: str, timeout: float = EXTRACT_TIMEOUT, cancel: Optional[threading.Event] = None
    ) -> CommandResult: ...
    def close(self) -> None: ...


def key_fingerprint(key: Any) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


class ParamikoConnection:
    """基于 paramiko 的 SFTP + 命令执行连接。"""

    def __init__(self, host: RemoteHost) -> None:
        if paramiko is None:
            raise RemoteToolError(
                "未安装 paramiko，无法使用远端解压。请执行：python -m pip install -r requirements.txt"
            )
        self.host = host
        self._client: Any = None
        self._sftp: Any = None
        self._fingerprint = ""

    def connect(self) -> "ParamikoConnection":
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs: Dict[str, Any] = {
            "hostname": self.host.address,
            "port": self.host.port,
            "username": self.host.username,
            "timeout": CONNECT_TIMEOUT,
            "banner_timeout": CONNECT_TIMEOUT,
            "auth_timeout": CONNECT_TIMEOUT,
            "allow_agent": False,
            "look_for_keys": False,
        }
        if self.host.key_path:
            kwargs["key_filename"] = self.host.key_path
            kwargs["password"] = self.host.password or None
        else:
            kwargs["password"] = self.host.password
        try:
            client.connect(**kwargs)
        except paramiko.AuthenticationException as error:
            client.close()
            raise RemoteAuthError(
                "SSH 认证失败：请检查用户名、密码或私钥权限"
            ) from error
        except (paramiko.SSHException, OSError) as error:
            client.close()
            raise RemoteError("无法连接 {0}:{1}：{2}".format(self.host.address, self.host.port, error)) from error
        try:
            transport = client.get_transport()
            if transport is None:
                raise RemoteError("SSH 连接未就绪")
            key = transport.get_remote_server_key()
            self._fingerprint = key_fingerprint(key)
            if self.host.fingerprint and self.host.fingerprint != self._fingerprint:
                client.close()
                raise RemoteHostKeyError(
                    "主机指纹与上次记录不一致，已阻止连接。上次：{0}；本次：{1}。确认服务器更换后可重新信任。".format(
                        self.host.fingerprint, self._fingerprint
                    )
                )
        except RemoteError:
            raise
        except Exception as error:  # pragma: no cover - paramiko 内部异常类型较多
            client.close()
            raise RemoteError("读取主机指纹失败：{0}".format(error)) from error
        self._client = client
        return self

    def is_connected(self) -> bool:
        transport = self._client.get_transport() if self._client else None
        return transport is not None and transport.is_active()

    def open_forward(self, address: str, port: int, timeout: float) -> Any:
        """在同一个 SSH 连接上打开一个独立的 HTTP 转发通道。"""

        transport = self._client.get_transport() if self._client else None
        if transport is None or not transport.is_active():
            raise RemoteError("SSH 连接已断开")
        transport.set_keepalive(30)
        try:
            channel = transport.open_channel(
                "direct-tcpip", (address, port), ("127.0.0.1", 0), timeout=CONNECT_TIMEOUT
            )
        except (paramiko.SSHException, OSError) as error:
            raise RemoteError("SSH 无法转发到远端服务端口，请检查服务是否已启动以及 SSH 转发是否可用") from error
        channel.settimeout(timeout)
        return channel

    def open_command_stream(self, command: str, timeout: float) -> Any:
        """为应用自己的流式接口打开 SSH 命令通道。"""

        transport = self._client.get_transport() if self._client else None
        if transport is None or not transport.is_active():
            raise RemoteError("SSH 连接已断开")
        transport.set_keepalive(30)
        try:
            channel = transport.open_session(timeout=CONNECT_TIMEOUT)
            try:
                channel.settimeout(timeout)
                channel.exec_command(command)
            except BaseException:
                channel.close()
                raise
            return channel
        except (paramiko.SSHException, OSError) as error:
            raise RemoteError("SSH 无法打开原生工作台命令通道") from error

    def _open_sftp(self) -> Any:
        if self._sftp is None:
            if self._client is None:
                raise RemoteError("SSH 连接已关闭")
            self._sftp = self._client.open_sftp()
        return self._sftp

    def fingerprint(self) -> str:
        return self._fingerprint

    def server_version(self) -> str:
        transport = self._client.get_transport() if self._client else None
        return str(getattr(transport, "remote_version", "") or "")

    def home(self) -> str:
        return self._open_sftp().normalize(".")

    def listdir(self, path: str) -> List[RemoteEntry]:
        sftp = self._open_sftp()
        attributes = sftp.listdir_attr(path)
        entries: List[RemoteEntry] = []
        for attribute in attributes:
            name = attribute.filename
            if name in (".", ".."):
                continue
            mode = int(getattr(attribute, "st_mode", 0) or 0)
            is_directory = stat.S_ISDIR(mode) if mode else False
            entries.append(
                RemoteEntry(
                    name=name,
                    path=remote_join(path, name),
                    is_directory=is_directory,
                    size=int(getattr(attribute, "st_size", 0) or 0),
                    modified=float(getattr(attribute, "st_mtime", 0) or 0),
                    mode=mode,
                )
            )
        entries.sort(key=lambda item: (not item.is_directory, item.name.casefold()))
        return entries

    def stat(self, path: str) -> int:
        return int(self._open_sftp().stat(path).st_mode)

    def upload(self, local_path: Path, remote_path: str) -> None:
        sftp = self._open_sftp()
        try:
            sftp.put(str(local_path), remote_path)
        except OSError as error:
            raise RemoteError("上传 7zzs 到远端失败：{0}".format(error)) from error

    def read_bytes(self, path: str, limit: int) -> bytes:
        """通过 SFTP 只读取文件头，不下载整个压缩包。"""

        with self._open_sftp().open(path, "rb") as source:
            return source.read(limit)

    def file_version(self, path: str) -> Tuple[int, float]:
        attribute = self._open_sftp().stat(path)
        return int(attribute.st_size), float(attribute.st_mtime)

    def realpath(self, path: str) -> str:
        return str(self._open_sftp().normalize(path))

    def run(
        self, command: str, timeout: float = EXTRACT_TIMEOUT, cancel: Optional[threading.Event] = None,
        *, stdin: Optional[bytes] = None, on_stdout: Optional[Callable[[bytes], None]] = None,
    ) -> CommandResult:
        if self._client is None:
            raise RemoteError("SSH 连接已关闭")
        transport = self._client.get_transport()
        if transport is None:
            raise RemoteError("SSH 连接已断开")
        channel = transport.open_session(timeout=CONNECT_TIMEOUT)
        stdout, stderr = bytearray(), bytearray()
        # 远端解压会逐行报告实际写出的文件，按目录扫描的上限接收并检查截断。
        limit = MAX_SCAN_OUTPUT_BYTES if command.startswith("find ") or " -bb1 " in command else MAX_OUTPUT_BYTES
        truncated = False
        marker = "__TOOL_UNRAR_" + uuid.uuid4().hex + "__"
        marker_pattern = re.compile(re.escape(marker).encode() + rb":([0-9]+):([01])\r?\n")

        def terminate_remote() -> None:
            """关闭 SSH 通道不保证终止命令，另外终止本次命令的进程组或子树。"""

            receive()
            match = marker_pattern.search(stderr)
            identity_deadline = time.monotonic() + 0.5
            while match is None and not channel.exit_status_ready() and time.monotonic() < identity_deadline:
                time.sleep(0.02)
                receive()
                match = marker_pattern.search(stderr)
            if match is None or int(match[1]) <= 1:
                return
            process_id = int(match[1])
            if match[2] == b"1":
                cleanup_command = "kill -TERM -- -{0} 2>/dev/null || true".format(process_id)
            else:
                cleanup_command = (
                    "stop_tree() { for child in $(ps -eo pid=,ppid= | awk -v parent=\"$1\" '$2 == parent {print $1}'); "
                    "do stop_tree \"$child\"; done; kill -TERM \"$1\" 2>/dev/null || true; }; stop_tree "
                    + str(process_id)
                )
            cleanup_channel = transport.open_session(timeout=3)
            try:
                cleanup_channel.exec_command(cleanup_command)
                stop_deadline = time.monotonic() + 2
                while not cleanup_channel.exit_status_ready() and time.monotonic() < stop_deadline:
                    time.sleep(0.02)
            finally:
                cleanup_channel.close()

        def receive() -> None:
            nonlocal truncated
            for ready, read, buffer in (
                (channel.recv_ready, channel.recv, stdout),
                (channel.recv_stderr_ready, channel.recv_stderr, stderr),
            ):
                while ready():
                    chunk = read(65536)
                    if not chunk:
                        break
                    available = max(0, limit - len(buffer))
                    accepted = chunk[:available]
                    buffer.extend(accepted)
                    if on_stdout is not None and buffer is stdout and accepted:
                        on_stdout(accepted)
                    truncated = truncated or len(chunk) > available

        try:
            channel.settimeout(timeout)
            # 用随机标记回传进程身份，取消只终止本次任务，不匹配服务器上的其他解压进程。
            grouped = "printf '{0}:%s:1\\n' \"$$\" >&2; {1}".format(marker, command)
            ungrouped = "printf '{0}:%s:0\\n' \"$$\" >&2; {1}".format(marker, command)
            # SSH 启动的进程可能已是组长，setsid 会派生子进程。等待子进程才能拿到解压工具的退出码。
            channel.exec_command("if setsid --help 2>&1 | grep -q -- '--wait'; then exec setsid -w sh -c {0}; else exec sh -c {1}; fi".format(quote(grouped), quote(ungrouped)))
            if stdin is not None:
                channel.sendall(stdin)
                channel.shutdown_write()
            deadline = time.monotonic() + timeout
            while True:
                receive()
                if cancel is not None and cancel.is_set():
                    terminate_remote()
                    raise RemoteCancelled("已取消远端解压")
                if channel.exit_status_ready():
                    eof_deadline = time.monotonic() + 2
                    while time.monotonic() < eof_deadline and not channel.eof_received:
                        receive()
                        time.sleep(0.02)
                    receive()
                    break
                if time.monotonic() > deadline:
                    terminate_remote()
                    raise RemoteError("远端命令超过 {0} 秒未完成".format(int(timeout)))
                time.sleep(0.02)
            return CommandResult(
                int(channel.recv_exit_status()), stdout.decode("utf-8", "replace"),
                marker_pattern.sub(b"", stderr).decode("utf-8", "replace"), truncated,
            )
        except RemoteError:
            raise
        except (OSError, EOFError) as error:
            raise RemoteError("远端命令连接中断：{0}".format(error)) from error
        finally:
            channel.close()

    def close(self) -> None:
        if self._sftp is not None:
            try:
                self._sftp.close()
            except Exception:
                pass
            self._sftp = None
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


def parse_tools(output: str) -> Dict[str, str]:
    """解析 `command -v` 探测结果，返回工具名到路径的映射。"""

    tools: Dict[str, str] = {}
    for line in output.splitlines():
        name, separator, path = line.partition("=")
        name = name.strip()
        path = path.strip()
        if separator and name in TOOL_CANDIDATES and path:
            tools[name] = path
    return tools


def tool_for_archive(tools: Dict[str, str]) -> Optional[str]:
    for name in TOOL_CANDIDATES:
        if tools.get(name):
            return name
    return None


def tool_name_from_path(path: str) -> str:
    """按可执行文件名判断命令语法（7zzs 与 7zz 都使用 7z 参数）。"""

    name = posixpath.basename(path).casefold()
    if name.startswith("unrar"):
        return "unrar"
    if name.startswith("bsdtar"):
        return "bsdtar"
    return "7z"


def local_tool_binary() -> Optional[Path]:
    """定位随程序提供的 Linux x64 7zzs，用于上传到远端。"""

    roots: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        roots.append(Path(meipass))
    roots.append(Path(sys.executable).resolve().parent)
    app_directory = Path(__file__).resolve().parent.parent
    roots.extend((app_directory, app_directory / "ssh-assets"))
    for root in roots:
        candidate = root / UPLOAD_TOOL_NAME
        if candidate.is_file():
            return candidate
    return None


def build_extract_command(
    tool_name: str,
    tool_path: str,
    archive: str,
    output_directory: str,
    password: str = "",
    overwrite_mode: str = "skip",
) -> str:
    """生成远端解压命令；路径和密码全部经过 shell 转义。"""

    quoted_tool = quote(tool_path)
    quoted_archive = quote(archive)
    quoted_output = quote(output_directory)
    quoted_password = quote(password)
    if tool_name in ("7z", "7zz", "7za"):
        overwrite = {
            "skip": "-aos",
            "rename": "-aou",
            "overwrite": "-aoa",
        }.get(overwrite_mode, "-aos")
        parts = [
            quoted_tool, "x", "-y", "-bd", "-bb1", "-sccUTF-8", "-spd", "-bsp0",
            overwrite, "-o" + quoted_output,
        ]
        if password:
            parts.append("-p" + quoted_password)
        parts.extend(["--", quoted_archive])
        return " ".join(parts) + " < /dev/null"
    if tool_name == "unrar":
        overwrite = {
            "skip": "-o-",
            "rename": "-or",
            "overwrite": "-o+",
        }.get(overwrite_mode, "-o-")
        parts = [quoted_tool, "x", overwrite, "-idq"]
        if password:
            parts.append("-p" + quoted_password)
        parts.extend([quoted_archive, quoted_output + "/"])
        return " ".join(parts) + " < /dev/null"
    if tool_name == "bsdtar":
        keep = " -k" if overwrite_mode == "skip" else ""
        return "{0} -xf {1}{2} -C {3} < /dev/null".format(
            quoted_tool, quoted_archive, keep, quoted_output
        )
    raise RemoteToolError("不支持的远端解压工具：{0}".format(tool_name))


def build_test_command(tool_name: str, tool_path: str, archive: str, password: str) -> str:
    """先校验密码和完整性，避免错误密码留下空文件影响跳过模式。"""

    if tool_name in ("7z", "7zz", "7za"):
        parts = [quote(tool_path), "t", "-y", "-bd", "-sccUTF-8", "-spd", "-bsp0"]
        if password:
            parts.append("-p" + quote(password))
        return " ".join(parts + ["--", quote(archive)]) + " < /dev/null"
    if tool_name == "unrar":
        return "{0} t -idq {1} -- {2} < /dev/null".format(
            quote(tool_path), "-p" + quote(password) if password else "-p-", quote(archive))
    raise RemoteToolError("当前工具不支持完整的密码校验，请配置 7-Zip 或开启自动安装工具")


def output_directory_for(
    host: RemoteHost, archive: str, extract_to_subdirectory: bool = True
) -> str:
    """按本地一致的“是否解压到同名子目录”设置计算远端输出目录。"""

    parent = posixpath.dirname(archive) or "/"
    if not extract_to_subdirectory:
        return parent
    stem = archive_stem(posixpath.basename(archive))
    return remote_join(parent, stem)


def command_summary(command: str) -> str:
    """去掉命令中的密码，避免日志或界面泄露。"""

    parts = command.split(" ")
    masked = []
    for part in parts:
        if part.startswith("-p") and len(part) > 2:
            masked.append("-p***")
        else:
            masked.append(part)
    return " ".join(masked)


@dataclass(frozen=True)
class RemoteExtractOptions:
    """与本地解压一致的选项：密码候选、覆盖方式、子目录和成功后删源。"""

    password: str = ""
    delete_after_success: bool = False
    overwrite_mode: str = "skip"
    extract_to_subdirectory: bool = True
    passwords: Optional[Tuple[str, ...]] = None
    try_empty_password: bool = False
    disabled_folders: Tuple[str, ...] = ()
    extensions: Optional[Tuple[str, ...]] = None
    excluded_extensions: Tuple[str, ...] = ()
    include_extensionless_files: bool = False
    extract_generated_archives: bool = False
    follow_symlinks: bool = False
    password_file: Optional[Path] = None
    password_origin_url: str = ""
    scan_roots: Tuple[str, ...] = ()
    config_path: Optional[Path] = None


class RemoteExtractionService:
    """串联主机探测、目录浏览和远端解压。"""

    def __init__(self, connector: Optional[Callable[[RemoteHost], SshConnection]] = None) -> None:
        self._connector = connector or self._paramiko_connection

    @staticmethod
    def _paramiko_connection(host: RemoteHost) -> SshConnection:
        return ParamikoConnection(host).connect()

    def _connect(self, host: RemoteHost) -> SshConnection:
        return self._connector(host)

    @staticmethod
    def _detect_tools(connection: SshConnection) -> Dict[str, str]:
        return parse_tools(connection.run(TOOL_DETECT_COMMAND, timeout=LIST_TIMEOUT).stdout)

    @staticmethod
    def _remote_directory(connection: SshConnection, value: str) -> str:
        text = (value or DEFAULT_TOOL_DIRECTORY).strip()
        if text == "~":
            return connection.home()
        if text.startswith("~/"):
            return posixpath.normpath(posixpath.join(connection.home(), text[2:]))
        if not text.startswith("/"):
            # 相对路径按远端家目录解析，保证 shell 与 SFTP 看到同一位置。
            return posixpath.normpath(posixpath.join(connection.home(), text))
        return posixpath.normpath(text)

    @classmethod
    def canonical_path(cls, connection: SshConnection, value: str) -> str:
        """解析远端符号链接，使关闭目录规则不会被别名路径绕过。"""

        path = cls._remote_directory(connection, value)
        missing = []
        candidate = path
        while True:
            try:
                resolved = connection.realpath(candidate)
                return posixpath.normpath(posixpath.join(resolved, *reversed(missing)))
            except OSError:
                # 输出尚未创建时继续解析最近的现有父目录，避免漏过父目录符号链接。
                parent = posixpath.dirname(candidate)
                if parent == candidate:
                    return path
                missing.append(posixpath.basename(candidate))
                candidate = parent

    def _resolve_tool(
        self,
        connection: SshConnection,
        host: RemoteHost,
        tools: Optional[Dict[str, str]] = None,
    ) -> Tuple[str, str, bool, str]:
        """返回（命令语法、路径、是否由本程序安装、说明）。"""

        if host.tool_path:
            result = connection.run(
                "test -x {0} && echo OK || echo NO".format(quote(host.tool_path)),
                timeout=LIST_TIMEOUT,
            )
            if "OK" not in result.stdout:
                raise RemoteToolError(
                    "指定的远端工具不存在或不可执行：{0}".format(host.tool_path)
                )
            return (
                tool_name_from_path(host.tool_path),
                host.tool_path,
                False,
                "使用指定工具",
            )
        available = tools if tools is not None else self._detect_tools(connection)
        # 自动探测与批量解压共用完整的 7-Zip；其他工具仍可通过显式路径配置。
        name = tool_for_archive({name: path for name, path in available.items() if name in FULL_SEVEN_ZIP_TOOLS})
        if name is not None:
            return "7z" if name == UPLOAD_TOOL_NAME else name, available[name], False, "使用远端已有工具"
        directory = self._remote_directory(connection, host.tool_directory)
        remote_path = posixpath.join(directory, UPLOAD_TOOL_NAME)
        check_command = "{0} i < /dev/null".format(quote(remote_path))
        existing = connection.run(
            "test -x {0} && echo OK || echo NO".format(quote(remote_path)),
            timeout=LIST_TIMEOUT,
        )
        if existing.stdout.strip() == "OK":
            if connection.run(check_command, timeout=LIST_TIMEOUT).exit_code == 0:
                return "7z", remote_path, True, "使用上次安装的 7zzs"
            raise RemoteToolError("远端已有的 7zzs 无法运行。请换一个工具安装目录，或指定可用的 7-Zip 路径。")
        if not host.auto_install_tool:
            raise RemoteToolError(
                "远端未找到可用解压工具。请在服务器设置中指定 7-Zip 路径，或启用自动安装。"
            )
        local = local_tool_binary()
        if local is None:
            raise RemoteToolError(
                "当前运行环境缺少用于自动安装的 7zzs。请更新安装包或镜像，或在服务器设置中填写已有的 7-Zip 路径。"
            )
        if not local.is_file():
            raise RemoteToolError("本机 7zzs 不存在：{0}".format(local))
        platform = connection.run("uname -s -m", timeout=LIST_TIMEOUT)
        if platform.exit_code != 0 or platform.stdout.split() != ["Linux", "x86_64"]:
            raise RemoteToolError("自动安装支持 Linux x86_64。请在这台服务器上安装 7-Zip，并在服务器设置中填写工具路径。")
        mkdir = connection.run(
            "mkdir -p {0}".format(quote(directory)), timeout=LIST_TIMEOUT
        )
        if mkdir.exit_code != 0:
            raise RemoteToolError(
                "无法创建远端工具目录 {0}：{1}".format(
                    directory,
                    (mkdir.stderr or mkdir.stdout).strip()[:300] or "权限不足，请填写 SSH 账号可写的绝对路径",
                )
            )
        directory_check = connection.run(
            "test -d {0} && echo OK || echo NO".format(quote(directory)),
            timeout=LIST_TIMEOUT,
        )
        if "OK" not in directory_check.stdout:
            raise RemoteToolError(
                "远端工具目录不可用：{0}；请换一个可写目录（如 ~/bin）".format(directory)
            )
        try:
            connection.upload(local, remote_path)
        except RemoteError as error:
            raise RemoteToolError(
                "上传 7zzs 失败：本机文件 {0} 存在，远端目录 {1} 已创建。{2}".format(
                    local, directory, error
                )
            ) from error
        chmod = connection.run(
            "chmod 755 {0}".format(quote(remote_path)), timeout=LIST_TIMEOUT
        )
        if chmod.exit_code != 0:
            raise RemoteToolError(
                "已上传 7zzs，但设置执行权限失败：{0}".format(
                    (chmod.stderr or chmod.stdout).strip()[:200] or "权限不足"
                )
            )
        check = connection.run(check_command, timeout=LIST_TIMEOUT)
        if check.exit_code != 0:
            raise RemoteToolError(
                "已上传 7zzs，但远端无法执行（可能是 CPU 架构不支持 x86_64）：{0}".format(
                    (check.stderr or check.stdout).strip()[:200]
                )
            )
        return "7z", remote_path, True, "已上传并安装 7zzs"

    def probe_fingerprint(self, host: RemoteHost) -> str:
        """仅在显式重新信任时读取新指纹，不安装工具或执行解压。"""

        connection = self._connect(replace(host, fingerprint=""))
        try:
            return connection.fingerprint()
        finally:
            connection.close()

    def probe(self, host: RemoteHost) -> Dict[str, Any]:
        connection = self._connect(host)
        try:
            tools = self._detect_tools(connection)
            tool_name = ""
            tool_path = ""
            installed = False
            install_message = ""
            try:
                tool_name, tool_path, installed, install_message = self._resolve_tool(
                    connection, host, tools
                )
                if tool_path:
                    tools = {**tools, tool_name: tool_path}
            except RemoteToolError as error:
                install_message = str(error)
            home = connection.home()
            return {
                "fingerprint": connection.fingerprint(),
                "server": connection.server_version(),
                "home": home,
                "tools": tools,
                "tool": tool_name,
                "tool_path": tool_path,
                "installed": installed,
                "install_message": install_message,
                "local_tool": str(local_tool_binary() or ""),
            }
        finally:
            connection.close()

    def list_directory(
        self, host: RemoteHost, path: str, *, extensions: Optional[Sequence[str]] = None,
        excluded_extensions: Sequence[str] = (), include_extensionless_files: bool = False,
    ) -> Dict[str, Any]:
        normalized = normalize_remote_path(path)
        connection = self._connect(host)
        try:
            current = self._remote_directory(connection, normalized)
            try:
                entries = connection.listdir(current)
            except OSError as error:
                raise RemoteError("无法读取远端目录 {0}：{1}".format(current, error)) from error
            mapped = []
            for entry in entries:
                item = entry.to_mapping()
                source = PurePosixPath(entry.path)
                allowed = not entry.is_directory and ArchiveScanner.is_primary_volume(source) and not ArchiveScanner.matches(source, excluded_extensions)
                matches = ArchiveScanner.matches(source, extensions) if extensions is not None else item["is_archive"]
                if allowed and not matches and include_extensionless_files and ArchiveScanner.is_extensionless(source):
                    try:
                        matches = ArchiveScanner.has_archive_header(connection.read_bytes(entry.path, ArchiveScanner._SIGNATURE_READ_BYTES))
                    except OSError:
                        matches = False
                item["is_archive"] = bool(allowed and matches)
                mapped.append(item)
            return {
                "path": current,
                "parent": posixpath.dirname(current.rstrip("/")) or "/",
                "entries": mapped,
            }
        finally:
            connection.close()

    def scan_folders(
        self, host: RemoteHost, folders: Sequence[str], recursive: bool = True, *,
        disabled_folders: Sequence[str] = (), extensions: Optional[Sequence[str]] = None,
        excluded_extensions: Sequence[str] = (), include_extensionless_files: bool = False,
        follow_symlinks: bool = False, cancel: Optional[threading.Event] = None,
        emit: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """扫描与生成文件盘点共用规则；所有阶段均可取消。"""

        connection = self._connect(host)
        try:
            return self._scan_connection(
                connection, folders, recursive, disabled_folders=disabled_folders,
                extensions=extensions, excluded_extensions=excluded_extensions,
                include_extensionless_files=include_extensionless_files,
                follow_symlinks=follow_symlinks, cancel=cancel, emit=emit,
            )
        finally:
            connection.close()

    def _scan_connection(
        self, connection: SshConnection, folders: Sequence[str], recursive: bool = True, *,
        disabled_folders: Sequence[str] = (), extensions: Optional[Sequence[str]] = None,
        excluded_extensions: Sequence[str] = (), include_extensionless_files: bool = False,
        follow_symlinks: bool = False, cancel: Optional[threading.Event] = None,
        emit: Optional[Callable[[Dict[str, Any]], None]] = None, allow_missing: bool = False,
        stage: str = "正在识别远端压缩包", initial: bool = True,
    ) -> Dict[str, Any]:
        selected = list(dict.fromkeys(self.canonical_path(
            connection, normalize_remote_path(item, "远端文件夹")) for item in folders))
        if not selected:
            raise RemoteError("请至少添加一个远端文件夹")
        disabled = tuple(self.canonical_path(connection, normalize_remote_path(item)) for item in disabled_folders)
        archives, seen = [], set()

        def publish(update) -> None:
            emit({"type": "remote_scan_progress", "scan": asdict(update)})

        matching_progress = ArchiveScanProgress(publish, stage, initial=initial) if emit else None

        def excluded(path: str) -> bool:
            return any(path == root or path.startswith(root.rstrip("/") + "/") for root in disabled)

        def check_cancel() -> None:
            if cancel is not None and cancel.is_set():
                raise RemoteCancelled("已取消远端扫描")

        for folder in selected:
            check_cancel()
            if excluded(folder):
                continue
            check = connection.run("test -d {0} && echo OK || echo NO".format(quote(folder)),
                                   timeout=LIST_TIMEOUT, cancel=cancel)
            if "OK" not in check.stdout:
                if allow_missing:
                    continue
                raise RemoteError("远端文件夹不存在：{0}".format(folder))
            depth = " -maxdepth 1" if not recursive else ""
            pruned = [root for root in disabled if root.startswith(folder.rstrip("/") + "/")]
            expression = " -type f"
            if pruned:
                expression = " \\( {0} \\) -prune -o -type f".format(" -o ".join(
                    "-path " + quote("".join("\\" + char if char in "\\*?[]" else char for char in root))
                    for root in pruned))
            # 用空字符划分路径、大小与纳秒时间，避免空格和换行造成错误切分。
            command = "find {0}{1}{2}{3} -printf '%p\\0%s\\0%T@\\0' 2>/dev/null".format(
                "-L " if follow_symlinks else "", quote(folder), depth, expression)
            if emit and isinstance(connection, ParamikoConnection):
                # SSH 回传目录项时逐块更新；依旧用完整结果进行后缀与分卷校验。
                listing = ArchiveScanProgress(publish, "正在读取远端目录")
                listing.visit(folder)
                pending = b""

                def report_listing(chunk: bytes) -> None:
                    nonlocal pending
                    fields = (pending + chunk).split(b"\0")
                    records = (len(fields) - 1) // 3
                    boundary = records * 3
                    pending = b"\0".join(fields[boundary:])
                    if records:
                        listing.checked(fields[boundary - 3].decode("utf-8", "replace"), count=records)

                result = connection.run(command, timeout=SCAN_TIMEOUT, cancel=cancel, on_stdout=report_listing)
            else:
                if matching_progress is not None:
                    matching_progress.visit(folder, force=True)
                result = connection.run(command, timeout=SCAN_TIMEOUT, cancel=cancel)
            if result.truncated:
                raise RemoteError("远端扫描结果超过读取上限，结果不完整；请缩小目录范围")
            if result.exit_code != 0:
                raise RemoteError("远端目录扫描未完整完成，请检查访问权限：{0}".format(
                    (result.stderr or "目录存在无法读取的项目").strip()[:200]))
            if "\0" in result.stdout:
                fields = result.stdout.split("\0")
                if fields[-1] != "" or (len(fields) - 1) % 3:
                    raise RemoteError("远端扫描结果格式不完整")
                records = [tuple(fields[index:index + 3]) for index in range(0, len(fields) - 1, 3)]
            else:
                # 兼容旧连接适配器；正式 SSH 连接使用上面的完整元数据格式。
                records = [(path, "", "") for path in result.stdout.splitlines()]
            if matching_progress is not None:
                matching_progress.visit(folder, force=True)
            for path, size, modified in records:
                check_cancel()
                if not path:
                    continue
                normalized = posixpath.normpath(path)
                if excluded(normalized) or not normalized.startswith(folder.rstrip("/") + "/"):
                    continue
                if matching_progress is not None:
                    matching_progress.checked(normalized)
                if any(ord(char) < 32 or ord(char) == 127 for char in normalized):
                    raise RemoteError("远端存在含控制字符的文件名，无法安全处理；请先重命名")
                pure_path = PurePosixPath(normalized)
                if normalized in seen or not ArchiveScanner.is_primary_volume(pure_path):
                    continue
                if ArchiveScanner.matches(pure_path, excluded_extensions):
                    continue
                matches = ArchiveScanner.matches(pure_path, extensions) if extensions is not None else is_archive_name(path)
                if not matches and include_extensionless_files and ArchiveScanner.is_extensionless(pure_path):
                    try:
                        matches = ArchiveScanner.has_archive_header(
                            connection.read_bytes(normalized, ArchiveScanner._SIGNATURE_READ_BYTES))
                    except OSError as error:
                        raise RemoteError("无法识别远端无后缀文件 {0}：{1}".format(normalized, error)) from error
                if not matches:
                    continue
                if follow_symlinks:
                    normalized = self.canonical_path(connection, normalized)
                    if excluded(normalized) or normalized in seen:
                        continue
                    pure_path = PurePosixPath(normalized)
                seen.add(normalized)
                archives.append({"path": normalized, "name": pure_path.name, "folder": folder,
                                 "fingerprint": (size, modified)})
                if matching_progress is not None:
                    matching_progress.checked(normalized, pure_path, count=0)
                if len(archives) > MAX_SCAN_ARCHIVES:
                    raise RemoteError("远端压缩包超过 {0} 个，请缩小文件夹范围或关闭子文件夹".format(MAX_SCAN_ARCHIVES))
        archives.sort(key=lambda item: item["path"].casefold())
        if matching_progress is not None:
            matching_progress.finish()
        return {"total": len(archives), "archives": archives, "folders": selected, "recursive": bool(recursive)}

    def extract(
        self, host: RemoteHost, paths: Sequence[str], options: RemoteExtractOptions,
        emit: Optional[Callable[[Dict[str, Any]], None]] = None,
        cancel: Optional[threading.Event] = None,
        *, before_archive: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """独立编排远端队列，密码统计与格式识别沿用本地实现。"""

        from .remote_batch import RemoteBatch
        return RemoteBatch(self, host, options, emit, cancel).run(paths, before_archive=before_archive)

    @staticmethod
    def _is_password_failure(result: CommandResult) -> bool:
        if result.exit_code == 0:
            return False
        output = (result.stdout + "\n" + result.stderr).casefold()
        markers = (
            "password", "encrypted", "密码", "口令",
            "break signaled", "user stop", "enter password",
        )
        if any(marker in output for marker in markers):
            return True
        fatal = ("no space left", "permission denied", "no such file", "is not archive", "can not open", "cannot open", "unexpected end", "unsupported method")
        return result.exit_code >= 2 and not any(marker in output for marker in fatal)

    @staticmethod
    def _ensure_remote_file(connection: SshConnection, path: str) -> None:
        try:
            mode = connection.stat(path)
        except OSError as error:
            raise RemoteError("远端文件不存在或无法读取：{0}".format(path)) from error
        if not stat.S_ISREG(mode):
            raise RemoteError("远端路径不是普通文件：{0}".format(path))

    @staticmethod
    def _interpret_result(tool_name: str, result: CommandResult, password: str) -> Tuple[bool, str]:
        output = (result.stdout + "\n" + result.stderr).strip()
        folded = output.casefold()
        if result.exit_code == 0:
            return True, "远端解压完成"
        password_markers = (
            "password", "encrypted", "密码", "口令",
            "break signaled", "user stop", "enter password",
        )
        if any(marker in folded for marker in password_markers):
            if not password:
                return False, "压缩包已加密，密码本中没有可用密码"
            return False, "密码不正确或压缩包已损坏"
        if "No space left" in output:
            return False, "远端磁盘空间不足"
        if "Permission denied" in output:
            return False, "远端没有写入权限，请检查输出目录"
        detail = output.splitlines()[-1][:200] if output else "未知错误"
        return False, "{0} 返回 {1}：{2}".format(tool_name, result.exit_code, detail)

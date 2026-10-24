"""远端 SSH/SFTP 解压：主机配置、目录浏览、工具探测和解压执行。

约定：
- 主机账号密码只保存在本机 remote_hosts.json，界面明文显示，不写入日志。
- 远端命令一律经过 shell 转义；路径和密码中的控制字符会被拒绝。
- 首次连接记录主机指纹，之后指纹变化必须由用户显式重新信任。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import posixpath
import shlex
import stat
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple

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
TOOL_CANDIDATES = ("7z", "7zz", "7za", "unrar", "bsdtar")
DEFAULT_TOOL_DIRECTORY = "~/.local/bin"
MAX_OUTPUT_BYTES = 64 * 1024
MAX_REMOTE_TARGETS = 50
TOOL_DETECT_COMMAND = (
    'for t in 7z 7zz 7za unrar bsdtar; do p=$(command -v "$t" 2>/dev/null) '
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
    )


class RemoteHostStore:
    """remote_hosts.json 的读写，保持明文、原子替换，并保存每台主机的远端文件夹。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _read_document(self) -> Dict[str, Any]:
        if not self.path.is_file():
            return {"version": 1, "hosts": [], "targets": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RemoteConfigError("无法读取远端主机配置：{0}".format(error)) from error
        if not isinstance(data, dict):
            return {"version": 1, "hosts": [], "targets": {}}
        data.setdefault("hosts", [])
        data.setdefault("targets", {})
        return data

    def _write_document(self, document: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix="remote_hosts-", suffix=".json", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(document, handle, ensure_ascii=False, indent=2)
            os.replace(temporary, self.path)
        except OSError as error:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise RemoteConfigError("无法保存远端主机配置：{0}".format(error)) from error

    def load(self) -> Tuple[RemoteHost, ...]:
        data = self._read_document()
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
        document = self._read_document()
        document["version"] = 1
        document["hosts"] = [host.to_mapping() for host in hosts]
        self._write_document(document)

    def targets(self, host_id: str) -> Dict[str, List[str]]:
        document = self._read_document()
        entry = document.get("targets", {}).get(host_id, {})
        paths = [str(item) for item in entry.get("paths", []) if isinstance(item, str)]
        disabled = [str(item) for item in entry.get("disabled", []) if isinstance(item, str)]
        return {"paths": paths, "disabled": disabled}

    def save_targets(
        self, host_id: str, paths: Sequence[str], disabled: Sequence[str]
    ) -> Dict[str, List[str]]:
        self.get(host_id)
        document = self._read_document()
        normalized = normalize_remote_targets(paths, disabled)
        document.setdefault("targets", {})[host_id] = normalized
        self._write_document(document)
        return normalized

    def upsert(self, data: Dict[str, Any]) -> RemoteHost:
        hosts = list(self.load())
        host = host_from_mapping(data)
        for index, existing in enumerate(hosts):
            if existing.host_id == host.host_id:
                # 界面编辑通常不回传指纹；保留首次记录，除非提交里明确给出。
                if not str(data.get("fingerprint", "")).strip():
                    host = replace(host, fingerprint=existing.fingerprint)
                hosts[index] = host
                break
        else:
            hosts.append(host)
        self.save(hosts)
        return host

    def get(self, host_id: str) -> RemoteHost:
        for host in self.load():
            if host.host_id == host_id:
                return host
        raise RemoteConfigError("远端主机不存在")

    def delete(self, host_id: str) -> None:
        document = self._read_document()
        document["hosts"] = [
            entry
            for entry in document.get("hosts", [])
            if not (isinstance(entry, dict) and str(entry.get("id", "")) == host_id)
        ]
        document.get("targets", {}).pop(host_id, None)
        self._write_document(document)

    def set_fingerprint(self, host_id: str, fingerprint: str) -> RemoteHost:
        hosts = list(self.load())
        for index, host in enumerate(hosts):
            if host.host_id == host_id:
                hosts[index] = replace(host, fingerprint=fingerprint)
                self.save(hosts)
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
            "is_archive": (not self.is_directory) and is_archive_name(self.name),
        }


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str


class SshConnection(Protocol):
    """SSH/SFTP 连接的最小接口，便于测试替换。"""

    def fingerprint(self) -> str: ...
    def server_version(self) -> str: ...
    def home(self) -> str: ...
    def listdir(self, path: str) -> List[RemoteEntry]: ...
    def stat(self, path: str) -> int: ...
    def upload(self, local_path: Path, remote_path: str) -> None: ...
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

    def run(
        self, command: str, timeout: float = EXTRACT_TIMEOUT, cancel: Optional[threading.Event] = None
    ) -> CommandResult:
        if self._client is None:
            raise RemoteError("SSH 连接已关闭")
        transport = self._client.get_transport()
        if transport is None:
            raise RemoteError("SSH 连接已断开")
        channel = transport.open_session(timeout=CONNECT_TIMEOUT)
        channel.settimeout(timeout)
        channel.exec_command(command)
        stdout = bytearray()
        stderr = bytearray()
        deadline = time.monotonic() + timeout
        while True:
            if cancel is not None and cancel.is_set():
                channel.close()
                raise RemoteCancelled("已取消远端解压")
            if channel.recv_ready():
                stdout.extend(channel.recv(65536))
            if channel.recv_stderr_ready():
                stderr.extend(channel.recv_stderr(65536))
            if channel.exit_status_ready():
                # 退出状态可能早于最后一段输出到达；等 EOF 再收尾，避免误判命令结果。
                eof_deadline = time.monotonic() + 2.0
                while time.monotonic() < eof_deadline and not channel.eof_received:
                    if channel.recv_ready():
                        stdout.extend(channel.recv(65536))
                    if channel.recv_stderr_ready():
                        stderr.extend(channel.recv_stderr(65536))
                    time.sleep(0.02)
                while channel.recv_ready():
                    stdout.extend(channel.recv(65536))
                while channel.recv_stderr_ready():
                    stderr.extend(channel.recv_stderr(65536))
                break
            if time.monotonic() > deadline:
                channel.close()
                raise RemoteError("远端命令超过 {0} 秒未完成".format(int(timeout)))
            time.sleep(0.05)
        exit_code = int(channel.recv_exit_status())
        channel.close()
        return CommandResult(
            exit_code=exit_code,
            stdout=stdout[:MAX_OUTPUT_BYTES].decode("utf-8", "replace"),
            stderr=stderr[:MAX_OUTPUT_BYTES].decode("utf-8", "replace"),
        )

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
    for name in ("7z", "7zz", "7za", "unrar", "bsdtar"):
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
    roots.append(Path(__file__).resolve().parent.parent)
    for root in roots:
        candidate = root / "7zzs"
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
            quoted_tool, "x", "-y", "-bd", "-bso0", "-bsp0",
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
    passwords: Tuple[str, ...] = ()
    try_empty_password: bool = False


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
            return posixpath.join(connection.home(), text[2:])
        if not text.startswith("/"):
            # 相对路径按远端家目录解析，保证 shell 与 SFTP 看到同一位置。
            return posixpath.normpath(posixpath.join(connection.home(), text))
        return text.rstrip("/") or "/"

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
        name = tool_for_archive(available)
        if name is not None:
            return name, available[name], False, "使用远端已有工具"
        if not host.auto_install_tool:
            raise RemoteToolError(
                "远端未找到可用解压工具；请安装 7z/unrar，或在主机设置中指定工具路径、启用自动安装"
            )
        local = local_tool_binary()
        if local is None:
            raise RemoteToolError(
                "本机未找到可上传的 7zzs；请确认安装包完整（EXE 旁的 _desktop_runtime 或单文件包内应包含 7zzs）"
            )
        if not local.is_file():
            raise RemoteToolError("本机 7zzs 不存在：{0}".format(local))
        directory = self._remote_directory(connection, host.tool_directory)
        remote_path = posixpath.join(directory, local.name)
        existing = connection.run(
            "test -x {0} && echo OK || echo NO".format(quote(remote_path)),
            timeout=LIST_TIMEOUT,
        )
        if "OK" in existing.stdout:
            return "7z", remote_path, True, "使用上次安装的 7zzs"
        mkdir = connection.run(
            "mkdir -p {0}".format(quote(directory)), timeout=LIST_TIMEOUT
        )
        if mkdir.exit_code != 0:
            raise RemoteToolError(
                "无法创建远端工具目录 {0}：{1}".format(
                    directory,
                    (mkdir.stderr or mkdir.stdout).strip()[:300] or "权限不足",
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
        check = connection.run(
            "{0} i < /dev/null".format(quote(remote_path)), timeout=LIST_TIMEOUT
        )
        if check.exit_code != 0:
            raise RemoteToolError(
                "已上传 7zzs，但远端无法执行（可能是 CPU 架构不支持 x86_64）：{0}".format(
                    (check.stderr or check.stdout).strip()[:200]
                )
            )
        return "7z", remote_path, True, "已上传并安装 7zzs"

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
        self, host: RemoteHost, path: str
    ) -> Dict[str, Any]:
        normalized = normalize_remote_path(path)
        connection = self._connect(host)
        try:
            current = connection.home() if normalized == "~" else normalized
            try:
                entries = connection.listdir(current)
            except OSError as error:
                raise RemoteError("无法读取远端目录 {0}：{1}".format(current, error)) from error
            return {
                "path": current,
                "parent": posixpath.dirname(current.rstrip("/")) or "/",
                "entries": [entry.to_mapping() for entry in entries],
            }
        finally:
            connection.close()

    def scan_folders(
        self,
        host: RemoteHost,
        folders: Sequence[str],
        recursive: bool = True,
    ) -> Dict[str, Any]:
        """列出远端文件夹中的压缩包，供“浏览添加”后批量解压。"""

        selected = [normalize_remote_path(item, "远端文件夹") for item in folders]
        if not selected:
            raise RemoteError("请至少添加一个远端文件夹")
        connection = self._connect(host)
        archives: List[Dict[str, str]] = []
        seen = set()
        try:
            for folder in selected:
                check = connection.run(
                    "test -d {0} && echo OK || echo NO".format(quote(folder)),
                    timeout=LIST_TIMEOUT,
                )
                if "OK" not in check.stdout:
                    raise RemoteError("远端文件夹不存在：{0}".format(folder))
                depth = " -maxdepth 1" if not recursive else ""
                result = connection.run(
                    "find {0}{1} -type f 2>/dev/null".format(quote(folder), depth),
                    timeout=SCAN_TIMEOUT,
                )
                if result.exit_code not in (0, 1):
                    raise RemoteError(
                        "扫描远端文件夹失败：{0}".format(
                            (result.stderr or result.stdout).strip()[:200]
                        )
                    )
                for line in result.stdout.splitlines():
                    path = line.strip()
                    if not path or any(ord(character) < 32 for character in path):
                        continue
                    if not is_archive_name(path):
                        continue
                    normalized = posixpath.normpath(path)
                    if normalized in seen:
                        continue
                    seen.add(normalized)
                    archives.append(
                        {
                            "path": normalized,
                            "name": posixpath.basename(normalized),
                            "folder": folder,
                        }
                    )
                    if len(archives) > MAX_SCAN_ARCHIVES:
                        raise RemoteError(
                            "远端压缩包超过 {0} 个，请缩小文件夹范围或关闭子文件夹".format(
                                MAX_SCAN_ARCHIVES
                            )
                        )
            archives.sort(key=lambda item: item["path"].casefold())
            return {
                "total": len(archives),
                "archives": archives,
                "folders": selected,
                "recursive": bool(recursive),
            }
        finally:
            connection.close()

    def extract(
        self,
        host: RemoteHost,
        paths: Sequence[str],
        options: RemoteExtractOptions,
        emit: Optional[Callable[[Dict[str, Any]], None]] = None,
        cancel: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        selected = [normalize_remote_path(item, "压缩包路径") for item in paths]
        if not selected:
            raise RemoteError("请至少选择一个远端压缩包")
        candidates = [
            normalize_password(item, "解压密码") for item in options.passwords
        ]
        if not candidates:
            candidates = (
                [normalize_password(options.password, "解压密码")]
                if options.password
                else [""]
            )
        if options.try_empty_password and "" not in candidates:
            candidates.insert(0, "")
        candidates = candidates[:50]
        connection = self._connect(host)
        results: List[Dict[str, Any]] = []
        succeeded = failed = 0
        try:
            tools = self._detect_tools(connection)
            if emit and host.auto_install_tool and not tool_for_archive(tools) and not host.tool_path:
                emit(
                    {
                        "type": "remote_progress",
                        "index": 0,
                        "total": len(selected),
                        "path": "",
                        "stage": "远端缺少工具，正在上传 7zzs",
                    }
                )
            tool_name, tool_path, _, _ = self._resolve_tool(connection, host, tools)
            for index, archive in enumerate(selected):
                if cancel is not None and cancel.is_set():
                    raise RemoteCancelled("已取消远端解压")
                if emit:
                    emit(
                        {
                            "type": "remote_progress",
                            "index": index,
                            "total": len(selected),
                            "path": archive,
                            "stage": "正在检查远端压缩包",
                        }
                    )
                item: Dict[str, Any] = {
                    "path": archive,
                    "status": "failed",
                    "output_directory": "",
                    "tool": tool_name,
                    "message": "",
                    "command": "",
                    "attempts": 0,
                    "duration": 0.0,
                }
                started = time.monotonic()
                try:
                    self._ensure_remote_file(connection, archive)
                    output = output_directory_for(
                        host, archive, options.extract_to_subdirectory
                    )
                    item["output_directory"] = output
                    success = False
                    message = ""
                    attempts = 0
                    for attempt_password in candidates:
                        if cancel is not None and cancel.is_set():
                            raise RemoteCancelled("已取消远端解压")
                        attempts += 1
                        command = build_extract_command(
                            tool_name,
                            tool_path,
                            archive,
                            output,
                            attempt_password,
                            options.overwrite_mode,
                        )
                        item["command"] = command_summary(command)
                        if emit:
                            emit(
                                {
                                    "type": "remote_progress",
                                    "index": index,
                                    "total": len(selected),
                                    "path": archive,
                                    "stage": "正在远端解压"
                                    + (
                                        "（尝试第 {0} 个密码）".format(attempts)
                                        if attempts > 1
                                        else ""
                                    ),
                                    "output_directory": output,
                                }
                            )
                        result = connection.run(
                            command, timeout=EXTRACT_TIMEOUT, cancel=cancel
                        )
                        success, message = self._interpret_result(
                            tool_name, result, attempt_password
                        )
                        if success or not self._is_password_failure(result):
                            break
                    item["attempts"] = attempts
                    item["status"] = "success" if success else "failed"
                    item["message"] = message
                    if success:
                        succeeded += 1
                        if options.delete_after_success:
                            try:
                                connection.run(
                                    "rm -f {0}".format(quote(archive)),
                                    timeout=LIST_TIMEOUT,
                                    cancel=cancel,
                                )
                                item["message"] += "；已删除源压缩包"
                            except RemoteError as error:
                                item["message"] += "；删除源压缩包失败：{0}".format(error)
                    else:
                        failed += 1
                except RemoteCancelled:
                    raise
                except RemoteError as error:
                    failed += 1
                    item["message"] = str(error)
                except OSError as error:
                    failed += 1
                    item["message"] = "远端访问失败：{0}".format(error)
                item["duration"] = round(time.monotonic() - started, 2)
                results.append(item)
                if emit:
                    emit({"type": "remote_result", **item})
        finally:
            connection.close()
        if emit:
            emit(
                {
                    "type": "remote_done",
                    "succeeded": succeeded,
                    "failed": failed,
                    "total": len(selected),
                }
            )
        return {
            "succeeded": succeeded,
            "failed": failed,
            "total": len(selected),
            "results": results,
        }

    @staticmethod
    def _is_password_failure(result: CommandResult) -> bool:
        if result.exit_code in (0, 1):
            return False
        output = (result.stdout + "\n" + result.stderr).casefold()
        markers = (
            "password", "encrypted", "密码", "口令",
            "break signaled", "user stop", "enter password",
        )
        return any(marker in output for marker in markers)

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
        if result.exit_code in (0, 1):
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

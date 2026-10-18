"""提供网站账号元数据和不保存明文密码的本地凭据保险库。"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import urlparse, urlunparse


MAX_WEBSITE_ACCOUNTS = 20
MAX_USERNAME_LENGTH = 255
MAX_PASSWORD_BYTES = 4096
ALLOWED_AUTH_ADAPTERS = ("b2_jwt", "http_basic")


class WebsiteAuthError(RuntimeError):
    """网站账号或系统凭据存储无法安全使用时抛出的异常。"""


def normalize_website_origin(value: str) -> str:
    """把账号绑定地址规范化为不包含路径和凭据的 HTTPS 来源。"""

    if not isinstance(value, str):
        raise WebsiteAuthError("网站来源必须是文本")
    parsed = urlparse(value.strip())
    if parsed.scheme.lower() != "https":
        raise WebsiteAuthError("保存账号密码的网站必须使用 HTTPS")
    if parsed.username or parsed.password:
        raise WebsiteAuthError("网站来源不能包含用户名或密码")
    hostname = (parsed.hostname or "").strip().rstrip(".").lower()
    if not hostname:
        raise WebsiteAuthError("网站来源缺少域名")
    try:
        port = parsed.port
    except ValueError as error:
        raise WebsiteAuthError("网站来源端口无效") from error
    if port not in (None, 443):
        raise WebsiteAuthError("网站账号只允许绑定 HTTPS 标准端口 443")
    netloc = hostname
    return urlunparse(("https", netloc, "", "", "", ""))


@dataclass(frozen=True)
class WebsiteAccount:
    """保存一个不含密码的网站账号配置。"""

    origin: str
    username: str
    adapter: str = "b2_jwt"

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "WebsiteAccount":
        """校验网页提交的站点、用户名和登录适配器。"""

        origin = normalize_website_origin(str(data.get("origin", "")))
        username = str(data.get("username", "")).strip()
        if not username or len(username) > MAX_USERNAME_LENGTH:
            raise WebsiteAuthError("用户名不能为空且不能超过 255 个字符")
        if any(ord(character) < 32 for character in username):
            raise WebsiteAuthError("用户名包含不支持的控制字符")
        adapter = str(data.get("adapter", "b2_jwt")).strip().lower()
        if adapter not in ALLOWED_AUTH_ADAPTERS:
            raise WebsiteAuthError("不支持的网站登录方式")
        return cls(origin, username, adapter)

    def to_mapping(self, has_password: bool) -> Dict[str, object]:
        """生成绝不包含密码的网页安全摘要。"""

        return {
            "origin": self.origin,
            "username": self.username,
            "adapter": self.adapter,
            "has_password": bool(has_password),
        }


class _DataBlob(ctypes.Structure):
    """对应 Windows DPAPI 使用的 DATA_BLOB 结构。"""

    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _data_blob(value: bytes) -> Tuple[_DataBlob, Any]:
    """创建在 DPAPI 调用结束前保持有效的二进制缓冲区。"""

    buffer = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    return _DataBlob(len(value), buffer), buffer


class WebsiteCredentialVault:
    """在 Windows DPAPI 或 Linux Secret Service 中保存网站密码。"""

    def __init__(self, encrypted_store_path: Path) -> None:
        self.path = Path(encrypted_store_path).expanduser().resolve()
        self._lock = threading.RLock()

    @staticmethod
    def _secret_key(origin: str) -> str:
        """生成不会泄露用户名或密码的稳定密钥。"""

        return hashlib.sha256(origin.encode("utf-8")).hexdigest()

    @staticmethod
    def _entropy(origin: str) -> bytes:
        """把加密结果额外绑定到 toolUnRar 和目标网站来源。"""

        return hashlib.sha256(
            ("toolUnRar\0" + origin).encode("utf-8")
        ).digest()

    def status(self) -> Dict[str, object]:
        """返回不包含任何凭据内容的系统保险库能力。"""

        if sys.platform == "win32":
            return {
                "available": True,
                "backend": "windows_dpapi",
                "label": "Windows 当前用户加密",
            }
        if sys.platform.startswith("linux"):
            available = shutil.which("secret-tool") is not None
            return {
                "available": available,
                "backend": "secret_service",
                "label": (
                    "Linux 系统密钥环"
                    if available
                    else "未安装 secret-tool，不能持久化密码"
                ),
            }
        return {
            "available": False,
            "backend": "unsupported",
            "label": "当前系统暂不支持安全密码持久化",
        }

    def _load_windows_store(self) -> Dict[str, str]:
        """读取只含 DPAPI 密文的本地 JSON 文件。"""

        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise WebsiteAuthError("无法读取网站密码加密存储") from error
        credentials = payload.get("credentials", {}) if isinstance(payload, dict) else {}
        if not isinstance(credentials, dict):
            raise WebsiteAuthError("网站密码加密存储格式不正确")
        return {
            str(key): str(value)
            for key, value in credentials.items()
            if isinstance(key, str) and isinstance(value, str)
        }

    def _save_windows_store(self, credentials: Mapping[str, str]) -> None:
        """原子写入 DPAPI 密文，不允许生成明文临时文件。"""

        temporary = self.path.with_name(
            ".{0}.{1}.tmp".format(self.path.name, os.getpid())
        )
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(
                json.dumps(
                    {"version": 1, "credentials": dict(credentials)},
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            os.replace(str(temporary), str(self.path))
        except OSError as error:
            raise WebsiteAuthError("无法保存网站密码密文") from error
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

    def _protect_windows(self, origin: str, secret: bytes) -> bytes:
        """使用当前 Windows 用户的 DPAPI 加密密码。"""

        try:
            crypt32 = ctypes.windll.crypt32
            kernel32 = ctypes.windll.kernel32
        except AttributeError as error:
            raise WebsiteAuthError("当前 Windows 无法使用 DPAPI") from error
        source, source_buffer = _data_blob(secret)
        entropy, entropy_buffer = _data_blob(self._entropy(origin))
        destination = _DataBlob()
        success = crypt32.CryptProtectData(
            ctypes.byref(source),
            "toolUnRar 网站密码",
            ctypes.byref(entropy),
            None,
            None,
            0x01,
            ctypes.byref(destination),
        )
        del source_buffer, entropy_buffer
        if not success:
            raise WebsiteAuthError("Windows 无法加密网站密码")
        try:
            return ctypes.string_at(destination.pbData, destination.cbData)
        finally:
            kernel32.LocalFree(destination.pbData)

    def _unprotect_windows(self, origin: str, encrypted: bytes) -> bytes:
        """只在发起绑定网站登录时解密当前用户的密码。"""

        try:
            crypt32 = ctypes.windll.crypt32
            kernel32 = ctypes.windll.kernel32
        except AttributeError as error:
            raise WebsiteAuthError("当前 Windows 无法使用 DPAPI") from error
        source, source_buffer = _data_blob(encrypted)
        entropy, entropy_buffer = _data_blob(self._entropy(origin))
        destination = _DataBlob()
        success = crypt32.CryptUnprotectData(
            ctypes.byref(source),
            None,
            ctypes.byref(entropy),
            None,
            None,
            0x01,
            ctypes.byref(destination),
        )
        del source_buffer, entropy_buffer
        if not success:
            raise WebsiteAuthError("Windows 无法解密网站密码")
        try:
            return ctypes.string_at(destination.pbData, destination.cbData)
        finally:
            kernel32.LocalFree(destination.pbData)

    def _secret_tool(self, action: str, origin: str, password: str = "") -> str:
        """通过标准输入调用 Linux Secret Service，避免密码出现在参数中。"""

        executable = shutil.which("secret-tool")
        if executable is None:
            raise WebsiteAuthError(
                "Linux 未安装 secret-tool，无法安全持久化网站密码"
            )
        attributes = ["application", "toolUnRar", "origin", origin]
        if action == "store":
            arguments = [
                executable,
                "store",
                "--label=toolUnRar 网站账号",
                *attributes,
            ]
            input_text = password
        else:
            arguments = [executable, action, *attributes]
            input_text = None
        try:
            result = subprocess.run(
                arguments,
                input=input_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise WebsiteAuthError("Linux 系统密钥环调用失败") from error
        if result.returncode != 0:
            raise WebsiteAuthError("Linux 系统密钥环拒绝了密码操作")
        return result.stdout.rstrip("\r\n")

    def save(self, origin: str, password: str) -> None:
        """加密并持久化绑定来源的网站密码。"""

        normalized = normalize_website_origin(origin)
        if not isinstance(password, str) or not password:
            raise WebsiteAuthError("密码不能为空")
        encoded = password.encode("utf-8")
        if len(encoded) > MAX_PASSWORD_BYTES:
            raise WebsiteAuthError("密码内容过长")
        with self._lock:
            if sys.platform == "win32":
                credentials = self._load_windows_store()
                encrypted = self._protect_windows(normalized, encoded)
                credentials[self._secret_key(normalized)] = base64.b64encode(
                    encrypted
                ).decode("ascii")
                self._save_windows_store(credentials)
                return
            if sys.platform.startswith("linux"):
                self._secret_tool("store", normalized, password)
                return
        raise WebsiteAuthError("当前系统不支持安全密码持久化")

    def load(self, origin: str) -> str:
        """读取绑定来源的密码，不输出到网页、配置或日志。"""

        normalized = normalize_website_origin(origin)
        with self._lock:
            if sys.platform == "win32":
                value = self._load_windows_store().get(
                    self._secret_key(normalized), ""
                )
                if not value:
                    raise WebsiteAuthError("该网站尚未保存密码")
                try:
                    encrypted = base64.b64decode(value, validate=True)
                    return self._unprotect_windows(normalized, encrypted).decode(
                        "utf-8"
                    )
                except (ValueError, UnicodeError) as error:
                    raise WebsiteAuthError("网站密码密文已损坏") from error
            if sys.platform.startswith("linux"):
                value = self._secret_tool("lookup", normalized)
                if not value:
                    raise WebsiteAuthError("该网站尚未保存密码")
                return value
        raise WebsiteAuthError("当前系统不支持安全密码持久化")

    def has(self, origin: str) -> bool:
        """只检查是否存在密码，不返回密码内容。"""

        try:
            self.load(origin)
            return True
        except WebsiteAuthError:
            return False

    def delete(self, origin: str) -> None:
        """从系统保险库删除一个网站密码。"""

        normalized = normalize_website_origin(origin)
        with self._lock:
            if sys.platform == "win32":
                credentials = self._load_windows_store()
                credentials.pop(self._secret_key(normalized), None)
                self._save_windows_store(credentials)
                return
            if sys.platform.startswith("linux"):
                self._secret_tool("clear", normalized)
                return
        raise WebsiteAuthError("当前系统不支持安全密码持久化")


class WebsiteAccountStore:
    """保存网站账号元数据，密码由系统凭据保险库单独管理。"""

    def __init__(self, path: Path, vault: WebsiteCredentialVault) -> None:
        self.path = Path(path).expanduser().resolve()
        self.vault = vault
        self._lock = threading.RLock()

    def _load(self) -> Dict[str, WebsiteAccount]:
        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise WebsiteAuthError("无法读取网站账号配置") from error
        rows = payload.get("accounts", []) if isinstance(payload, dict) else []
        if not isinstance(rows, list):
            raise WebsiteAuthError("网站账号配置格式不正确")
        accounts: Dict[str, WebsiteAccount] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            account = WebsiteAccount.from_mapping(row)
            accounts[account.origin] = account
        return accounts

    def _save(self, accounts: Mapping[str, WebsiteAccount]) -> None:
        temporary = self.path.with_name(
            ".{0}.{1}.tmp".format(self.path.name, os.getpid())
        )
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "accounts": [
                            {
                                "origin": account.origin,
                                "username": account.username,
                                "adapter": account.adapter,
                            }
                            for account in sorted(
                                accounts.values(), key=lambda item: item.origin
                            )
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            os.replace(str(temporary), str(self.path))
        except OSError as error:
            raise WebsiteAuthError("无法保存网站账号配置") from error
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

    def overview(self) -> Dict[str, object]:
        """列出账号安全摘要，绝不返回密码或密码密文。"""

        with self._lock:
            accounts = self._load()
            return {
                "accounts": [
                    account.to_mapping(self.vault.has(account.origin))
                    for account in accounts.values()
                ],
                "vault": self.vault.status(),
                "max_accounts": MAX_WEBSITE_ACCOUNTS,
            }

    def save_account(self, data: Mapping[str, Any]) -> Dict[str, object]:
        """保存账号元数据，并把新密码交给系统保险库。"""

        account = WebsiteAccount.from_mapping(data)
        password = data.get("password", "")
        if not isinstance(password, str):
            raise WebsiteAuthError("密码必须是文本")
        with self._lock:
            accounts = self._load()
            if account.origin not in accounts and len(accounts) >= MAX_WEBSITE_ACCOUNTS:
                raise WebsiteAuthError(
                    "网站账号最多保存 {0} 个".format(MAX_WEBSITE_ACCOUNTS)
                )
            if password:
                self.vault.save(account.origin, password)
            elif not self.vault.has(account.origin):
                raise WebsiteAuthError("首次保存账号时必须填写密码")
            accounts[account.origin] = account
            self._save(accounts)
        return {
            "message": "网站账号已安全保存",
            "account": account.to_mapping(True),
        }

    def delete_account(self, origin: str) -> Dict[str, object]:
        """删除账号元数据和对应系统密码。"""

        normalized = normalize_website_origin(origin)
        with self._lock:
            accounts = self._load()
            if normalized not in accounts:
                raise WebsiteAuthError("网站账号不存在或已删除")
            self.vault.delete(normalized)
            del accounts[normalized]
            self._save(accounts)
        return {"message": "网站账号和本地密码已删除", "origin": normalized}

    def credentials_for_url(self, url: str) -> Optional[Tuple[WebsiteAccount, str]]:
        """只为与扫描地址完全相同的来源返回账号和密码。"""

        origin = normalize_website_origin(url)
        with self._lock:
            account = self._load().get(origin)
            if account is None:
                return None
            return account, self.vault.load(origin)

    def managed_paths(self) -> Tuple[Path, ...]:
        """返回不得被垃圾扫描处理的账号元数据和密文文件。"""

        return (self.path, self.vault.path)

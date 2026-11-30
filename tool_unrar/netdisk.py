"""提供网页百度网盘链接识别、bdpan 连接器与持久化转存记录。"""

from __future__ import annotations

import html
import base64
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, getproxies

from .settings_file import SettingsSection, settings_store
from .website_auth import (
    WebsiteAccount,
    WebsiteAccountStore,
    WebsiteAuthError,
    normalize_website_origin,
)
from .process_utils import background_process_options
from .progress import report_progress
from .run_records import RunRecords, safe_web_location


MAX_WEBSITE_BYTES = 2 * 1024 * 1024
MAX_DISCOVERED_LINKS = 200
MAX_DISCOVERED_ARCHIVE_PASSWORDS = 20
MAX_ARCHIVE_PASSWORD_CHARACTERS = 256
MAX_TRANSFER_ITEMS = 50
MAX_TRANSFER_MANIFEST_ITEMS = 10000
MAX_TRANSFER_DIRECTORY_DEPTH = 16
TRANSFER_VERIFICATION_SECONDS = 120
TRANSFER_VERIFICATION_ATTEMPTS = 3
SCAN_CACHE_SECONDS = 30 * 60
PAGE_CACHE_SECONDS = 0
MAX_PAGE_CACHE_ITEMS = 1000
PERMANENT_CACHE_EXPIRES_AT = "9999-12-31T23:59:59+00:00"
MAX_HISTORY_ITEMS = 50
MAX_B2_REDIRECT_TOKEN_LENGTH = 4096
DEFAULT_DESTINATION = "website-imports"
OAUTH_CODE_PATTERN = re.compile(r"^[0-9A-Fa-f]{32}$")
OAUTH_URL_PATTERN = re.compile(r"https://[^\s<>\"']+")
ALLOWED_CONTENT_TYPES = (
    "text/html",
    "text/plain",
    "application/xhtml+xml",
)
SHARE_LINK_PATTERN = re.compile(
    r"https?://(?:pan|yun)\.baidu\.com/"
    r"(?:s/[0-9A-Za-z_-]+|(?:share|wap)/init\?surl=[0-9A-Za-z_-]+)"
    r"(?:[?&][0-9A-Za-z_.~%=&-]+)?",
    re.IGNORECASE,
)
CODE_AFTER_PATTERN = re.compile(
    r"(?:提取码|访问码|密码|pwd)\s*(?:为|是|[:：=])?\s*([0-9A-Za-z]{4})",
    re.IGNORECASE,
)
CODE_BEFORE_PATTERN = re.compile(
    r"(?:提取码|访问码|密码|pwd)\s*(?:为|是|[:：=])?\s*([0-9A-Za-z]{4})"
    r"[\s\S]{0,80}$",
    re.IGNORECASE,
)
ARCHIVE_PASSWORD_PATTERN = re.compile(
    r"(?:解压(?:缩)?(?:码|密码)|压缩包密码|archive[ \t]+password)"
    r"[ \t\u00a0]*(?:[（(][^）)\r\n]{0,24}[）)])?"
    r"[ \t\u00a0]*(?:为|是|[:：=])[ \t\u00a0]*"
    r"(?:\"(?P<double>[^\"\r\n]{1,256})\"|"
    r"'(?P<single>[^'\r\n]{1,256})'|"
    r"[“](?P<chinese>[^”\r\n]{1,256})[”]|"
    r"(?P<plain>[^\s<>\"'，。；;]{1,256}))",
    re.IGNORECASE,
)
TAG_PATTERN = re.compile(r"<[^>]+>")
NON_VISIBLE_BLOCK_PATTERN = re.compile(
    r"<(?P<tag>script|style|noscript|svg)\b[^>]*>[\s\S]*?</(?P=tag)\s*>",
    re.IGNORECASE,
)
BLOCK_TAG_PATTERN = re.compile(
    r"</?(?:p|div|li|tr|td|br|section|article|h[1-6])\b[^>]*>",
    re.IGNORECASE,
)
SPACE_PATTERN = re.compile(r"\s+")
TOKEN_PATTERN = re.compile(
    r"(?i)(access_token|refresh_token|client_secret)[\"']?\s*[:=]\s*[\"']?[^\s,}\"']+"
)
ResolvedB2Target = Tuple[str, str, str]


class NetdiskError(RuntimeError):
    """网盘扫描、设置或转存无法继续时抛出的异常。"""


class UnsafeWebsiteError(NetdiskError):
    """网页地址可能访问本机或内网资源时抛出的异常。"""


class WebsiteFetchError(NetdiskError):
    """目标网页无法安全读取时抛出的异常。"""


class NetdiskConnectorError(NetdiskError):
    """bdpan 连接器不可用或执行失败时抛出的异常。"""


class NetdiskHistoryError(NetdiskError):
    """网盘转存记录数据库不可用时抛出的异常。"""


def _utc_now() -> str:
    """生成便于 SQLite 排序的 UTC 时间文本。"""

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _page_cache_key(value: str) -> str:
    """规范化成功读取过的网址，供本地解析结果缓存使用。"""

    parsed = urlparse(str(value or "").strip())
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").strip().rstrip(".").lower()
    if scheme not in ("http", "https") or not hostname:
        return str(value or "").strip()
    try:
        port = parsed.port
    except ValueError:
        return str(value or "").strip()
    default_port = 443 if scheme == "https" else 80
    host_text = "[{0}]".format(hostname) if ":" in hostname else hostname
    netloc = host_text if port in (None, default_port) else "{0}:{1}".format(
        host_text,
        port,
    )
    return urlunparse(
        (
            scheme,
            netloc,
            parsed.path or "/",
            parsed.params,
            parsed.query,
            "",
        )
    )


def _scan_link_item_id(scan_id: str, share_url: str) -> str:
    """为同一次扫描中的分享链接生成可重复使用的不透明编号。"""

    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        "toolUnRar:{0}:{1}".format(scan_id, share_url),
    ).hex


def _clean_display_text(value: str, limit: int = 280) -> str:
    """把网页片段整理成适合界面预览的单行文本。"""

    text = TAG_PATTERN.sub(" ", html.unescape(value))
    text = SPACE_PATTERN.sub(" ", text).strip(" \t\r\n|·-—")
    return text[:limit]


def _redact_extraction_codes(value: str) -> str:
    """从准备写入数据库的上下文中移除提取码和解压码内容。"""

    redacted = re.sub(
        r"((?:提取码|访问码|密码|pwd)\s*(?:为|是|[:：=])?\s*)[0-9A-Za-z]{4}",
        r"\1<已隐藏>",
        str(value or ""),
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"((?:解压(?:缩)?(?:码|密码)|压缩包密码|archive\s+password)"
        r"\s*(?:[（(][^）)\r\n]{0,24}[）)])?\s*(?:为|是|[:：=])\s*)"
        r"(?:\"[^\"\r\n]{1,256}\"|'[^'\r\n]{1,256}'|"
        r"[^\s<>\"'，。；;]{1,256})",
        r"\1<已隐藏>",
        redacted,
        flags=re.IGNORECASE,
    )


def _sanitize_connector_message(value: object, limit: int = 600) -> str:
    """清除连接器输出中可能出现的 OAuth 敏感字段。"""

    message = TOKEN_PATTERN.sub(r"\1=<已隐藏>", str(value or ""))
    return SPACE_PATTERN.sub(" ", message).strip()[:limit]


def _nonnegative_integer(value: object) -> int:
    """把连接器返回的数量安全转换为非负整数。"""

    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _normalize_share_link(raw_link: str) -> Tuple[str, str]:
    """把新旧百度分享地址统一为 bdpan 支持的标准格式。"""

    cleaned = html.unescape(raw_link).rstrip(".,;:!?)）】》\"'")
    parsed = urlparse(cleaned)
    query = parse_qs(parsed.query)
    extraction_code = str(query.get("pwd", [""])[0]).strip()
    path = parsed.path
    if path in ("/share/init", "/wap/init"):
        short_url = str(query.get("surl", [""])[0]).strip()
        if not short_url:
            raise NetdiskError("百度网盘旧版分享链接缺少 surl 参数")
        if not short_url.startswith(("1", "5")):
            short_url = "1" + short_url
        path = "/s/" + short_url
    normalized = urlunparse(("https", "pan.baidu.com", path, "", "", ""))
    return normalized, extraction_code[:4]


@dataclass(frozen=True)
class DiscoveredNetdiskLink:
    """表示网页中识别出的一个百度网盘分享链接。"""

    item_id: str
    share_url: str
    extraction_code: str
    context: str

    def to_mapping(self) -> Dict[str, object]:
        return {
            "id": self.item_id,
            "share_url": self.share_url,
            "extraction_code": self.extraction_code,
            "has_code": bool(self.extraction_code),
            "context": self.context,
        }


@dataclass(frozen=True)
class FetchedWebsite:
    """保存一次受限网页读取的最终地址和文本内容。"""

    source_url: str
    final_url: str
    title: str
    content: str
    account_origin: str = ""
    dynamic_content_loaded: bool = False


def extract_baidu_netdisk_links(content: str) -> Tuple[DiscoveredNetdiskLink, ...]:
    """从 HTML 或纯文本中提取分享地址，并按邻近文本匹配提取码。"""

    decoded = html.unescape(str(content or ""))
    found: Dict[str, DiscoveredNetdiskLink] = {}
    for match in SHARE_LINK_PATTERN.finditer(decoded):
        if len(found) >= MAX_DISCOVERED_LINKS:
            break
        try:
            share_url, extraction_code = _normalize_share_link(match.group(0))
        except NetdiskError:
            continue
        before = decoded[max(0, match.start() - 120) : match.start()]
        after = decoded[match.end() : min(len(decoded), match.end() + 180)]
        same_block_before = BLOCK_TAG_PATTERN.split(before)[-1]
        same_block_after = BLOCK_TAG_PATTERN.split(after)[0]
        if not extraction_code:
            code_match = CODE_AFTER_PATTERN.search(
                _clean_display_text(same_block_after)
            )
            if code_match is None:
                before_matches = list(
                    CODE_BEFORE_PATTERN.finditer(
                        _clean_display_text(same_block_before)
                    )
                )
                code_match = before_matches[-1] if before_matches else None
            if code_match is not None:
                extraction_code = code_match.group(1)
        context = _clean_display_text(before[-100:] + " " + after[:150])
        previous = found.get(share_url)
        if previous is not None and previous.extraction_code:
            continue
        found[share_url] = DiscoveredNetdiskLink(
            item_id=uuid.uuid4().hex,
            share_url=share_url,
            extraction_code=extraction_code,
            context=context,
        )
    return tuple(found.values())


def extract_archive_passwords(content: str) -> Tuple[str, ...]:
    """从网页可见文本中提取明确标注的压缩包解压码。"""

    decoded = html.unescape(str(content or ""))
    decoded = NON_VISIBLE_BLOCK_PATTERN.sub(" ", decoded)
    readable = BLOCK_TAG_PATTERN.sub("\n", decoded)
    readable = TAG_PATTERN.sub(" ", readable).replace("\u00a0", " ")
    passwords: List[str] = []
    seen = set()
    ignored_values = {"无", "暂无", "未知", "点击复制", "none", "null"}
    for match in ARCHIVE_PASSWORD_PATTERN.finditer(readable):
        value = next(
            (
                group.strip()
                for group in match.groups()
                if isinstance(group, str) and group.strip()
            ),
            "",
        )
        if (
            not value
            or value.lower() in ignored_values
            or value in seen
            or len(value) > MAX_ARCHIVE_PASSWORD_CHARACTERS
            or len(value.encode("utf-8")) > 1024
            or any(ord(character) < 32 for character in value)
        ):
            continue
        seen.add(value)
        passwords.append(value)
        if len(passwords) >= MAX_DISCOVERED_ARCHIVE_PASSWORDS:
            break
    return tuple(passwords)


Resolver = Callable[..., Sequence[Tuple[Any, ...]]]


def validate_public_website_url(
    value: str,
    resolver: Resolver = socket.getaddrinfo,
    proxies: Optional[Mapping[str, str]] = None,
) -> str:
    """只接受解析到公网地址的 HTTP/HTTPS 网页，阻止本机和内网访问。"""

    if not isinstance(value, str):
        raise UnsafeWebsiteError("网站地址必须是文本")
    url = value.strip()
    if not url or len(url) > 2048:
        raise UnsafeWebsiteError("请输入不超过 2048 个字符的网站地址")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise UnsafeWebsiteError("网站地址只支持 http:// 或 https://")
    if parsed.username or parsed.password:
        raise UnsafeWebsiteError("网站地址不能包含用户名或密码")
    hostname = (parsed.hostname or "").strip().rstrip(".")
    if not hostname or hostname.lower() == "localhost" or hostname.lower().endswith(
        ".localhost"
    ):
        raise UnsafeWebsiteError("不能读取本机或内网网站")
    if hostname.lower().endswith(
        (".local", ".lan", ".internal", ".localdomain", ".home", ".corp")
    ):
        raise UnsafeWebsiteError("不能读取本机或内网网站")
    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError as error:
        raise UnsafeWebsiteError("网站端口无效") from error
    try:
        literal_address = ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        literal_address = None
    if literal_address is not None:
        if not literal_address.is_global:
            raise UnsafeWebsiteError("不能读取本机、内网或保留网络地址")
    if port not in (80, 443):
        raise UnsafeWebsiteError("为保证安全，只支持网站的 80 或 443 端口")
    active_proxies = getproxies() if proxies is None else dict(proxies)
    if literal_address is None and active_proxies.get(parsed.scheme.lower()):
        clean_path = parsed.path or "/"
        return urlunparse(
            (
                parsed.scheme.lower(),
                parsed.netloc,
                clean_path,
                parsed.params,
                parsed.query,
                "",
            )
        )
    try:
        addresses = resolver(hostname, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise UnsafeWebsiteError("网站域名无法解析") from error
    resolved_addresses = {
        str(item[4][0]).split("%", 1)[0]
        for item in addresses
        if len(item) > 4 and item[4]
    }
    if not resolved_addresses:
        raise UnsafeWebsiteError("网站域名没有可用的网络地址")
    try:
        if any(
            not ipaddress.ip_address(address).is_global
            for address in resolved_addresses
        ):
            raise UnsafeWebsiteError("不能读取本机、内网或保留网络地址")
    except ValueError as error:
        raise UnsafeWebsiteError("网站域名返回了无效网络地址") from error
    clean_path = parsed.path or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc,
            clean_path,
            parsed.params,
            parsed.query,
            "",
        )
    )


class _SafeRedirectHandler(HTTPRedirectHandler):
    """在跟随每次重定向前重新执行公网地址校验。"""

    def redirect_request(
        self,
        request: Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> Optional[Request]:
        safe_url = validate_public_website_url(new_url)
        return super().redirect_request(
            request,
            file_pointer,
            code,
            message,
            headers,
            safe_url,
        )


class _SameOriginRedirectHandler(_SafeRedirectHandler):
    """登录请求只允许在同一 HTTPS 来源内重定向。"""

    def __init__(self, origin: str) -> None:
        super().__init__()
        self.origin = origin

    def redirect_request(
        self,
        request: Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> Optional[Request]:
        safe_url = validate_public_website_url(new_url)
        parsed = urlparse(safe_url)
        redirected_origin = urlunparse(
            (parsed.scheme, parsed.netloc, "", "", "", "")
        )
        if redirected_origin != self.origin:
            raise WebsiteFetchError("登录后的网页不能重定向到其他网站")
        return HTTPRedirectHandler.redirect_request(
            self,
            request,
            file_pointer,
            code,
            message,
            headers,
            safe_url,
        )


class _StopRedirectHandler(HTTPRedirectHandler):
    """只读取重定向响应头，不自动访问跳转后的目标。"""

    def redirect_request(
        self,
        request: Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> Optional[Request]:
        return None


class SafeWebsiteFetcher:
    """读取受限制的网页，并可使用绑定来源的本地加密账号。"""

    def __init__(
        self,
        timeout_seconds: int = 15,
        account_store: Optional[WebsiteAccountStore] = None,
    ) -> None:
        self.timeout_seconds = max(3, min(int(timeout_seconds), 30))
        self.account_store = account_store

    @staticmethod
    def _origin(url: str) -> str:
        """返回已校验 HTTPS 地址的来源。"""

        return normalize_website_origin(url)

    def _post_json(
        self,
        url: str,
        origin: str,
        data: Mapping[str, str],
        headers: Optional[Mapping[str, str]] = None,
    ) -> Any:
        """向同源 HTTPS 接口提交表单，并限制 JSON 响应体大小。"""

        safe_url = validate_public_website_url(url)
        if self._origin(safe_url) != origin:
            raise WebsiteFetchError("网站登录接口必须与账号来源完全一致")
        request_headers = {
            "User-Agent": "toolUnRar/4.7 (+local authenticated scanner)",
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Origin": origin,
            "Referer": origin + "/",
            **dict(headers or {}),
        }
        request = Request(
            safe_url,
            data=urlencode(dict(data)).encode("utf-8"),
            headers=request_headers,
            method="POST",
        )
        try:
            with build_opener(_SameOriginRedirectHandler(origin)).open(
                request,
                timeout=self.timeout_seconds,
            ) as response:
                raw = response.read(512 * 1024 + 1)
        except HTTPError as error:
            raise WebsiteFetchError(
                "网站账号登录失败或没有访问权限（HTTP {0}）".format(
                    error.code
                )
            ) from error
        except (URLError, OSError, TimeoutError) as error:
            raise WebsiteFetchError("网站登录接口连接失败或响应超时") from error
        if len(raw) > 512 * 1024:
            raise WebsiteFetchError("网站登录接口响应超过 512 KB 上限")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise WebsiteFetchError("网站登录接口没有返回有效 JSON") from error

    def _authentication_headers(
        self,
        account: WebsiteAccount,
        password: str,
    ) -> Dict[str, str]:
        """执行指定登录适配器，并只返回当前扫描所需的认证头。"""

        if account.adapter == "http_basic":
            encoded = base64.b64encode(
                "{0}:{1}".format(account.username, password).encode("utf-8")
            ).decode("ascii")
            return {"Authorization": "Basic " + encoded}
        if account.adapter == "b2_jwt":
            payload = self._post_json(
                account.origin + "/wp-json/jwt-auth/v1/token",
                account.origin,
                {"username": account.username, "password": password},
            )
            token = ""
            if isinstance(payload, dict):
                token = str(payload.get("token", "")).strip()
                nested = payload.get("data")
                if not token and isinstance(nested, dict):
                    token = str(nested.get("token", "")).strip()
            if (
                not token
                or len(token) > 8192
                or re.fullmatch(r"[0-9A-Za-z._~-]+", token) is None
            ):
                raise WebsiteFetchError("网站账号登录失败，未获得有效会话令牌")
            return {
                "Authorization": "Bearer " + token,
                "Cookie": "b2_token=" + token,
            }
        raise WebsiteFetchError("当前网站账号使用了不支持的登录方式")

    def _load_b2_download_data(
        self,
        website_url: str,
        content: str,
        origin: str,
        headers: Mapping[str, str],
    ) -> str:
        """读取 B2 下载列表，并解析当前账号有权访问的站内跳转。"""

        post_match = re.search(r"\bpostid-(\d+)\b", content)
        if post_match is None:
            post_match = re.search(r'"post_id"\s*:\s*"?(\d+)"?', content)
        if post_match is None:
            parsed = urlparse(website_url)
            post_match = re.search(r"/(\d+)/?$", parsed.path)
        if post_match is None:
            return ""
        payload = self._post_json(
            origin + "/wp-json/b2/v1/getDownloadData",
            origin,
            {"post_id": post_match.group(1), "guest": "null"},
            headers=headers,
        )
        return self._authorized_b2_download_text(
            payload,
            origin,
            headers,
        )

    @staticmethod
    def _b2_download_items(payload: Any) -> List[Mapping[str, Any]]:
        """从 B2 常见响应包装中提取下载项目列表。"""

        rows: Any = payload
        if isinstance(payload, dict):
            for key in ("data", "list", "items"):
                candidate = payload.get(key)
                if isinstance(candidate, list):
                    rows = candidate
                    break
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)]

    @staticmethod
    def _baidu_redirect_target(value: str) -> Optional[Tuple[str, str]]:
        """从重定向地址或短 HTML 中提取百度链接与提取码。"""

        normalized = html.unescape(str(value or "")).replace("\\/", "/")
        links = extract_baidu_netdisk_links(normalized)
        if not links:
            return None
        first = links[0]
        return first.share_url, first.extraction_code

    def _resolve_b2_redirect_token(
        self,
        token: str,
        origin: str,
        headers: Mapping[str, str],
    ) -> Optional[Tuple[str, str]]:
        """访问 B2 固定重定向入口，并在到达百度前停止跳转。"""

        value = str(token or "").strip()
        if not value:
            return None
        if len(value) > MAX_B2_REDIRECT_TOKEN_LENGTH:
            raise WebsiteFetchError("网站下载重定向令牌过长")
        redirect_url = origin + "/redirect?" + urlencode({"token": value})
        safe_url = validate_public_website_url(redirect_url)
        if self._origin(safe_url) != origin:
            raise WebsiteFetchError("网站下载重定向必须与账号来源完全一致")
        request = Request(
            safe_url,
            headers={
                "User-Agent": "toolUnRar/4.7 (+local redirect resolver)",
                "Accept": "text/html,text/plain,*/*;q=0.1",
                "Accept-Encoding": "identity",
                "Referer": origin + "/download",
                **dict(headers),
            },
            method="GET",
        )
        try:
            with build_opener(_StopRedirectHandler()).open(
                request,
                timeout=self.timeout_seconds,
            ) as response:
                raw = response.read(128 * 1024 + 1)
                if len(raw) > 128 * 1024:
                    raise WebsiteFetchError("网站下载重定向页面超过 128 KB 上限")
                charset = response.headers.get_content_charset() or "utf-8"
                try:
                    body = raw.decode(charset, errors="replace")
                except LookupError:
                    body = raw.decode("utf-8", errors="replace")
                return self._baidu_redirect_target(body)
        except HTTPError as error:
            if error.code not in (301, 302, 303, 307, 308):
                raise WebsiteFetchError(
                    "网站下载重定向返回 HTTP {0}".format(error.code)
                ) from error
            location = str(error.headers.get("Location", "")).strip()
            if not location:
                raise WebsiteFetchError("网站下载重定向缺少目标地址") from error
            return self._baidu_redirect_target(urljoin(safe_url, location))
        except (URLError, OSError, TimeoutError) as error:
            raise WebsiteFetchError("网站下载重定向连接失败或响应超时") from error

    def _resolve_b2_download_page(
        self,
        link: str,
        origin: str,
        headers: Mapping[str, str],
    ) -> Optional[ResolvedB2Target]:
        """读取新版 B2 下载页接口，再用服务端令牌解析最终百度地址。"""

        safe_url = validate_public_website_url(urljoin(origin + "/", link))
        if self._origin(safe_url) != origin:
            return None
        parsed = urlparse(safe_url)
        if parsed.path.rstrip("/") != "/download":
            return None
        query = parse_qs(parsed.query, keep_blank_values=True)
        values: Dict[str, str] = {}
        for key in ("post_id", "index", "i"):
            candidates = query.get(key, [])
            value = str(candidates[0]).strip() if candidates else ""
            if not value or len(value) > 12 or not value.isdigit():
                return None
            values[key] = value
        try:
            payload = self._post_json(
                origin + "/wp-json/b2/v1/getDownloadPageData",
                origin,
                {**values, "guest": "null"},
                headers=headers,
            )
        except WebsiteFetchError:
            return None
        if not isinstance(payload, dict):
            return None
        current_user = payload.get("current_user")
        can = current_user.get("can") if isinstance(current_user, dict) else None
        if isinstance(can, dict) and can.get("allow") is not True:
            raise WebsiteFetchError(
                "网站账号登录成功，但当前账号没有这个资源的下载权限"
            )
        button = payload.get("button")
        if not isinstance(button, dict):
            return None
        encoded_target = str(button.get("url", "")).strip()
        target = self._baidu_redirect_target(encoded_target)
        if target is None:
            target = self._resolve_b2_redirect_token(
                encoded_target,
                origin,
                headers,
            )
        if target is None:
            return None
        share_url, redirect_code = target
        attributes = button.get("attr")
        extraction_code = ""
        archive_password = ""
        if isinstance(attributes, dict):
            extraction_code = str(attributes.get("tq", "")).strip()
            archive_password = str(attributes.get("jy", "")).strip()
        if re.fullmatch(r"[0-9A-Za-z]{4}", extraction_code) is None:
            extraction_code = redirect_code
        if (
            len(archive_password) > MAX_ARCHIVE_PASSWORD_CHARACTERS
            or len(archive_password.encode("utf-8")) > 1024
            or any(ord(character) < 32 for character in archive_password)
        ):
            archive_password = ""
        return share_url, extraction_code, archive_password

    def _resolve_b2_download_link(
        self,
        link: str,
        origin: str,
        headers: Mapping[str, str],
    ) -> Optional[ResolvedB2Target]:
        """解析 B2 站内下载跳转，认证头绝不会发送到外部网站。"""

        direct = self._baidu_redirect_target(link)
        if direct is not None:
            return direct[0], direct[1], ""
        dynamic = self._resolve_b2_download_page(link, origin, headers)
        if dynamic is not None:
            return dynamic
        current_url = urljoin(origin + "/", str(link or "").strip())
        for _ in range(4):
            safe_url = validate_public_website_url(current_url)
            if self._origin(safe_url) != origin:
                target = self._baidu_redirect_target(safe_url)
                return (target[0], target[1], "") if target is not None else None
            parsed = urlparse(safe_url)
            if parsed.path.rstrip("/") != "/download":
                raise WebsiteFetchError("网站下载跳转不是受支持的 /download 地址")
            request = Request(
                safe_url,
                headers={
                    "User-Agent": "toolUnRar/4.7 (+local redirect resolver)",
                    "Accept": "text/html,text/plain,*/*;q=0.1",
                    "Accept-Encoding": "identity",
                    "Referer": origin + "/",
                    **dict(headers),
                },
                method="GET",
            )
            try:
                with build_opener(_StopRedirectHandler()).open(
                    request,
                    timeout=self.timeout_seconds,
                ) as response:
                    raw = response.read(128 * 1024 + 1)
                    if len(raw) > 128 * 1024:
                        raise WebsiteFetchError("网站下载跳转页面超过 128 KB 上限")
                    charset = response.headers.get_content_charset() or "utf-8"
                    try:
                        body = raw.decode(charset, errors="replace")
                    except LookupError:
                        body = raw.decode("utf-8", errors="replace")
                    target = self._baidu_redirect_target(body)
                    return (
                        (target[0], target[1], "")
                        if target is not None
                        else None
                    )
            except HTTPError as error:
                if error.code not in (301, 302, 303, 307, 308):
                    raise WebsiteFetchError(
                        "网站下载跳转返回 HTTP {0}".format(error.code)
                    ) from error
                location = str(error.headers.get("Location", "")).strip()
                if not location:
                    raise WebsiteFetchError("网站下载跳转缺少目标地址") from error
                candidate = urljoin(safe_url, location)
                target = self._baidu_redirect_target(candidate)
                if target is not None:
                    return target[0], target[1], ""
                current_url = candidate
            except (URLError, OSError, TimeoutError) as error:
                raise WebsiteFetchError("网站下载跳转连接失败或响应超时") from error
        raise WebsiteFetchError("网站下载跳转次数超过安全上限")

    def _authorized_b2_download_text(
        self,
        payload: Any,
        origin: str,
        headers: Mapping[str, str],
    ) -> str:
        """只解析服务端明确标记为当前账号可下载的项目。"""

        lines = ["B2 已读取当前账号的动态下载数据"]
        for item in self._b2_download_items(payload):
            current_user = item.get("current_user")
            can = current_user.get("can") if isinstance(current_user, dict) else None
            if not isinstance(can, dict) or can.get("allow") is not True:
                continue
            buttons = item.get("button", [])
            if not isinstance(buttons, list):
                continue
            item_name = _clean_display_text(str(item.get("name", "")), 80)
            for button in buttons:
                if not isinstance(button, dict):
                    continue
                link = str(button.get("link") or button.get("url") or "").strip()
                if not link:
                    continue
                target = self._resolve_b2_download_link(link, origin, headers)
                if target is None:
                    continue
                share_url, redirect_code, archive_password = target
                attributes = button.get("attr")
                extraction_code = ""
                if isinstance(attributes, dict):
                    extraction_code = str(attributes.get("tq", "")).strip()
                if not re.fullmatch(r"[0-9A-Za-z]{4}", extraction_code):
                    extraction_code = redirect_code
                button_name = _clean_display_text(
                    str(button.get("name", "")),
                    60,
                )
                context = " ".join(
                    part for part in (item_name, button_name, share_url) if part
                )
                if extraction_code:
                    context += " 提取码：" + extraction_code
                if archive_password:
                    context += " 解压码：" + archive_password
                lines.append(context)
        return "\n".join(lines)

    def fetch(self, source_url: str) -> FetchedWebsite:
        safe_url = validate_public_website_url(source_url)
        account: Optional[WebsiteAccount] = None
        account_origin = ""
        authentication_headers: Dict[str, str] = {}
        if self.account_store is not None:
            try:
                credentials = self.account_store.credentials_for_url(safe_url)
            except WebsiteAuthError as error:
                raise WebsiteFetchError(str(error)) from error
            if credentials is not None:
                account, password = credentials
                try:
                    authentication_headers = self._authentication_headers(
                        account,
                        password,
                    )
                finally:
                    password = ""
                account_origin = account.origin
        request = Request(
            safe_url,
            headers={
                "User-Agent": "toolUnRar/4.7 (+local netdisk link scanner)",
                "Accept": "text/html,text/plain,application/xhtml+xml",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
                "Accept-Encoding": "identity",
                **authentication_headers,
            },
        )
        try:
            redirect_handler: HTTPRedirectHandler = (
                _SameOriginRedirectHandler(account_origin)
                if account_origin
                else _SafeRedirectHandler()
            )
            with build_opener(redirect_handler).open(
                request,
                timeout=self.timeout_seconds,
            ) as response:
                final_url = validate_public_website_url(response.geturl())
                content_type = str(response.headers.get_content_type() or "").lower()
                if content_type not in ALLOWED_CONTENT_TYPES:
                    raise WebsiteFetchError(
                        "目标返回的不是 HTML 或纯文本网页（{0}）".format(
                            content_type or "未知类型"
                        )
                    )
                content_encoding = str(
                    response.headers.get("Content-Encoding", "")
                ).lower()
                if content_encoding not in ("", "identity"):
                    raise WebsiteFetchError("目标网页使用了不支持的压缩响应")
                declared_length = response.headers.get("Content-Length", "")
                if declared_length:
                    try:
                        if int(declared_length) > MAX_WEBSITE_BYTES:
                            raise WebsiteFetchError("目标网页超过 2 MB 读取上限")
                    except ValueError:
                        pass
                raw = response.read(MAX_WEBSITE_BYTES + 1)
                if len(raw) > MAX_WEBSITE_BYTES:
                    raise WebsiteFetchError("目标网页超过 2 MB 读取上限")
                charset = response.headers.get_content_charset() or "utf-8"
                try:
                    content = raw.decode(charset, errors="replace")
                except LookupError:
                    content = raw.decode("utf-8", errors="replace")
        except UnsafeWebsiteError:
            raise
        except WebsiteFetchError:
            raise
        except HTTPError as error:
            raise WebsiteFetchError(
                "目标网站返回 HTTP {0}".format(error.code)
            ) from error
        except (URLError, OSError, TimeoutError) as error:
            raise WebsiteFetchError("目标网站连接失败或响应超时") from error
        title_match = re.search(
            r"<title[^>]*>([\s\S]{0,500}?)</title>",
            content,
            re.IGNORECASE,
        )
        title = _clean_display_text(title_match.group(1)) if title_match else ""
        dynamic_content_loaded = False
        if account is not None and account.adapter == "b2_jwt":
            dynamic = self._load_b2_download_data(
                final_url,
                content,
                account.origin,
                authentication_headers,
            )
            if dynamic:
                content = content + "\n" + dynamic
                dynamic_content_loaded = True
        return FetchedWebsite(
            safe_url,
            final_url,
            title,
            content,
            account_origin=account_origin,
            dynamic_content_loaded=dynamic_content_loaded,
        )


@dataclass(frozen=True)
class NetdiskSettings:
    """保存 bdpan 连接器的非敏感本地设置。"""

    connector_mode: str = "auto"
    executable: str = "bdpan"
    wsl_distribution: str = ""
    login_script: str = ""
    destination: str = DEFAULT_DESTINATION

    @classmethod
    def from_mapping(
        cls,
        data: Mapping[str, Any],
        defaults: Optional["NetdiskSettings"] = None,
    ) -> "NetdiskSettings":
        """解析网页设置，并拒绝命令注入和越权网盘路径。"""

        base = defaults or cls()
        mode = str(data.get("connector_mode", base.connector_mode)).strip().lower()
        if mode not in ("auto", "native", "wsl"):
            raise NetdiskError("连接方式必须是自动、当前系统或 WSL")
        executable = str(data.get("executable", base.executable)).strip()
        distribution = str(
            data.get("wsl_distribution", base.wsl_distribution)
        ).strip()
        login_script = str(data.get("login_script", base.login_script)).strip()
        destination = str(data.get("destination", base.destination)).strip()
        for label, value in (
            ("bdpan 程序", executable),
            ("WSL 发行版", distribution),
            ("登录脚本", login_script),
            ("转存目录", destination),
        ):
            if any(ord(character) < 32 for character in value) or len(value) > 500:
                raise NetdiskError("{0}包含不支持的字符或内容过长".format(label))
        if not executable:
            raise NetdiskError("bdpan 程序名或路径不能为空")
        if login_script:
            script_path = PurePosixPath(login_script)
            if not script_path.is_absolute() or ".." in script_path.parts:
                raise NetdiskError("OAuth 登录脚本必须填写 Linux/WSL 绝对路径")
            if script_path.name != "login.sh":
                raise NetdiskError("OAuth 登录脚本必须指向 bdpan 的 login.sh")
        destination = destination.strip("/")
        if destination.startswith("apps/bdpan/"):
            destination = destination[len("apps/bdpan/") :]
        elif destination in ("apps/bdpan", ""):
            destination = ""
        destination_path = PurePosixPath(destination or ".")
        if ".." in destination_path.parts or "~" in destination_path.parts:
            raise NetdiskError("转存目录不能包含 .. 或 ~")
        if len(destination) > 240:
            raise NetdiskError("转存目录不能超过 240 个字符")
        return cls(mode, executable, distribution, login_script, destination)

    def to_mapping(self) -> Dict[str, str]:
        return {
            "connector_mode": self.connector_mode,
            "executable": self.executable,
            "wsl_distribution": self.wsl_distribution,
            "login_script": self.login_script,
            "destination": self.destination,
            "display_destination": "我的应用数据/bdpan/{0}".format(
                self.destination
            ).rstrip("/"),
        }


class NetdiskSettingsStore:
    """保存网盘连接设置，OAuth 令牌由连接器管理。"""

    def __init__(self, path: Path | SettingsSection) -> None:
        self._settings = settings_store(path)
        self.path = self._settings.path

    def load(self) -> NetdiskSettings:
        try:
            payload = self._settings.read()
        except (OSError, ValueError) as error:
            raise NetdiskError("无法读取网盘连接设置") from error
        return NetdiskSettings.from_mapping(payload)

    def save(self, data: Mapping[str, Any]) -> NetdiskSettings:
        try:
            with self._settings.edit() as payload:
                settings = NetdiskSettings.from_mapping(data, NetdiskSettings.from_mapping(payload))
                payload.update(settings.to_mapping())
        except (OSError, ValueError) as error:
            raise NetdiskError("无法保存网盘连接设置") from error
        return settings


Runner = Callable[[Sequence[str], int], subprocess.CompletedProcess[str]]
InputRunner = Callable[
    [Sequence[str], str, int],
    subprocess.CompletedProcess[str],
]
ProcessLauncher = Callable[..., Any]


def _decode_process_stream(value: bytes) -> str:
    """兼容解码 Linux UTF-8 输出和 Windows WSL 的 UTF-16 诊断信息。"""

    if not value:
        return ""
    sample = value[:256]
    if b"\x00" in sample:
        try:
            return value.decode("utf-16-le").lstrip("\ufeff")
        except UnicodeDecodeError:
            pass
    return value.decode("utf-8", errors="replace").lstrip("\ufeff")


def _useful_connector_output(stdout: str, stderr: str) -> str:
    """优先保留连接器输出，并过滤 WSL 自身与业务无关的警告。"""

    if stdout.strip():
        return stdout
    useful_stderr = "\n".join(
        line
        for line in stderr.splitlines()
        if not line.strip().lower().startswith("wsl:")
    )
    return useful_stderr


def _default_runner(
    arguments: Sequence[str], timeout_seconds: int
) -> subprocess.CompletedProcess[str]:
    """以无 Shell 方式调用连接器，避免配置内容被解释成命令。"""

    result = subprocess.run(
        list(arguments),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout_seconds,
        check=False,
        **background_process_options(),
    )
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        _decode_process_stream(result.stdout),
        _decode_process_stream(result.stderr),
    )


def _default_input_runner(
    arguments: Sequence[str],
    input_text: str,
    timeout_seconds: int,
) -> subprocess.CompletedProcess[str]:
    """通过标准输入传递敏感授权码，避免出现在命令行参数中。"""

    result = subprocess.run(
        list(arguments),
        input=input_text.encode("utf-8"),
        capture_output=True,
        timeout=timeout_seconds,
        check=False,
        **background_process_options(),
    )
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        _decode_process_stream(result.stdout),
        _decode_process_stream(result.stderr),
    )


def _extract_baidu_oauth_url(value: str) -> str:
    """只接受百度 HTTPS OAuth 授权页面，拒绝连接器输出中的其他地址。"""

    for match in OAUTH_URL_PATTERN.finditer(str(value or "")):
        candidate = match.group(0).rstrip(").,;]")
        parsed = urlparse(candidate)
        if (
            parsed.scheme == "https"
            and (parsed.hostname or "").lower() == "openapi.baidu.com"
            and parsed.path.startswith("/oauth/")
        ):
            return candidate
    raise NetdiskConnectorError("bdpan 未返回有效的百度 OAuth 授权链接")


def _last_json_payload(value: str) -> Any:
    """提取最后一个完整顶层 JSON，容忍前后日志但不误取内部对象。"""

    text = str(value or "").strip().lstrip("\ufeff")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    payload = None
    index = 0
    while index < len(text):
        if text[index] not in "{[":
            index += 1
            continue
        try:
            candidate, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index += 1
            continue
        payload = candidate
        index = end
    return payload


def _last_json_object(value: str) -> Dict[str, Any]:
    """从连接器输出中提取顶层 JSON 对象。"""

    payload = _last_json_payload(value)
    return payload if isinstance(payload, dict) else {}


def _last_json_array(value: str) -> List[Any]:
    """从连接器输出中提取顶层 JSON 数组。"""

    payload = _last_json_payload(value)
    return payload if isinstance(payload, list) else []


@dataclass(frozen=True)
class NetdiskFileEntry:
    """仅保留转存选择和内容核验需要的文件元数据。"""

    name: str
    is_directory: bool
    size: Optional[int]
    md5: str
    file_id: str = ""
    source_path: str = ""

    @classmethod
    def from_mapping(cls, item: Mapping[str, Any]) -> NetdiskFileEntry:
        """兼容分享列表与个人网盘列表的字段，不依赖创建时间格式。"""

        name = str(item.get("name") or item.get("server_filename") or "")
        if not name or name in (".", "..") or any(c in name for c in ("/", "\x00")):
            raise NetdiskConnectorError("连接器返回了无效的文件名，无法安全核验")
        directory = item.get("is_dir", item.get("isdir"))
        if directory not in (True, False, 0, 1, "0", "1") or directory is None:
            raise NetdiskConnectorError("连接器未提供有效的文件类型，无法核验内容")
        size = None
        try:
            raw_size = item.get("size")
            if raw_size is not None and not isinstance(raw_size, bool):
                size = int(str(raw_size))
                if size < 0:
                    size = None
        except (TypeError, ValueError):
            pass
        return cls(
            name=name,
            is_directory=directory in (True, 1, "1"),
            size=size,
            md5=str(item.get("md5") or "").lower(),
            file_id=str(item.get("fs_id") or item.get("fsid") or "").strip(),
            source_path=str(item.get("path") or ""),
        )

    def matches(self, other: NetdiskFileEntry) -> bool:
        """目录核对类型，文件核对大小，双方有摘要时同时核对摘要。"""

        if self.name != other.name or self.is_directory != other.is_directory:
            return False
        if self.is_directory:
            return True
        if self.size is None or other.size != self.size:
            return False
        return not (self.md5 and other.md5 and self.md5 != other.md5)


class OfficialBdpanConnector:
    """通过 bdpan CLI 完成 OAuth 状态检查和分享转存。"""

    def __init__(
        self,
        runner: Runner = _default_runner,
        input_runner: InputRunner = _default_input_runner,
        process_launcher: ProcessLauncher = subprocess.Popen,
    ) -> None:
        self._runner = runner
        self._input_runner = input_runner
        self._process_launcher = process_launcher

    @staticmethod
    def effective_mode(settings: NetdiskSettings) -> str:
        if settings.connector_mode == "auto":
            return "wsl" if sys.platform == "win32" else "native"
        return settings.connector_mode

    def _prefix(self, settings: NetdiskSettings) -> List[str]:
        mode = self.effective_mode(settings)
        if mode == "wsl":
            wsl = shutil.which("wsl.exe") or shutil.which("wsl")
            if wsl is None:
                raise NetdiskConnectorError("当前 Windows 未安装或未启用 WSL")
            prefix = [wsl]
            if settings.wsl_distribution:
                prefix.extend(["-d", settings.wsl_distribution])
            prefix.extend(["--exec", settings.executable])
            return prefix
        executable = settings.executable
        if "/" in executable or "\\" in executable:
            resolved = Path(executable).expanduser()
            if not resolved.is_file():
                raise NetdiskConnectorError("未找到配置的 bdpan 程序")
            return [str(resolved)]
        discovered = shutil.which(executable)
        if discovered is None:
            raise NetdiskConnectorError("未找到 bdpan，请先安装 bdpan 连接器")
        return [discovered]

    def status(self, settings: NetdiskSettings) -> Dict[str, object]:
        """返回经过裁剪的登录状态，不读取或返回 OAuth 配置文件。"""

        mode = self.effective_mode(settings)
        try:
            result = self._runner(
                [*self._prefix(settings), "whoami", "--json", "--no-check-update"],
                15,
            )
        except NetdiskConnectorError as error:
            return {
                "mode": mode,
                "available": False,
                "authenticated": False,
                "state": "unavailable",
                "message": str(error),
            }
        except subprocess.TimeoutExpired:
            return {
                "mode": mode,
                "available": True,
                "authenticated": False,
                "state": "error",
                "message": "连接器状态检查超时",
            }
        except OSError:
            return {
                "mode": mode,
                "available": False,
                "authenticated": False,
                "state": "unavailable",
                "message": "无法启动 bdpan 连接器",
            }
        payload = _last_json_object(result.stdout)
        combined = "{0}\n{1}".format(result.stdout, result.stderr)
        missing_executable = result.returncode != 0 and any(
            marker in combined.lower()
            for marker in ("not found", "no such file", "execvpe", "未找到")
        )
        if missing_executable:
            return {
                "mode": mode,
                "available": False,
                "authenticated": False,
                "state": "unavailable",
                "message": "未找到 bdpan，请检查程序名或绝对路径",
            }
        authenticated = result.returncode == 0 and (
            bool(payload.get("authenticated"))
            or str(payload.get("status", "")).lower()
            in ("authenticated", "logged_in", "success", "ok", "已登录")
            or "已登录" in combined
        )
        username = _sanitize_connector_message(
            payload.get("username") or payload.get("user_name") or "",
            80,
        )
        expires_at = _sanitize_connector_message(
            payload.get("expires_at") or payload.get("expire_time") or "",
            80,
        )
        message = (
            "OAuth 已连接"
            if authenticated
            else _sanitize_connector_message(
                payload.get("message")
                or (
                    ""
                    if payload
                    else _useful_connector_output(result.stdout, result.stderr)
                ),
                240,
            )
            or "尚未完成 OAuth 登录"
        )
        return {
            "mode": mode,
            "available": True,
            "authenticated": authenticated,
            "state": "connected" if authenticated else "login_required",
            "message": message,
            "username": username,
            "expires_at": expires_at,
        }

    def begin_oauth(self, settings: NetdiskSettings) -> Dict[str, object]:
        """生成一次百度 OOB 授权链接，不启动终端也不读取浏览器数据。"""

        try:
            result = self._runner(
                [
                    *self._prefix(settings),
                    "login",
                    "--get-auth-url",
                    "--accept-disclaimer",
                    "--no-check-update",
                ],
                30,
            )
        except subprocess.TimeoutExpired as error:
            raise NetdiskConnectorError("获取 OAuth 授权链接超时") from error
        except OSError as error:
            raise NetdiskConnectorError("无法启动 bdpan OAuth 登录") from error
        if result.returncode != 0:
            message = _sanitize_connector_message(
                _useful_connector_output(result.stdout, result.stderr),
                300,
            )
            raise NetdiskConnectorError(
                message or "获取 OAuth 授权链接失败"
            )
        auth_url = _extract_baidu_oauth_url(
            "{0}\n{1}".format(result.stdout, result.stderr)
        )
        return {
            "auth_url": auth_url,
            "expires_in": 600,
            "message": "OAuth 授权链接已生成，请在 10 分钟内完成授权",
        }

    def complete_oauth(
        self,
        settings: NetdiskSettings,
        authorization_code: str,
    ) -> Dict[str, object]:
        """通过标准输入提交一次性授权码，且不保存或回显授权码。"""

        code = str(authorization_code or "").strip()
        if OAUTH_CODE_PATTERN.fullmatch(code) is None:
            raise NetdiskConnectorError("授权码必须是 32 位十六进制字符")
        arguments = [
            *self._prefix(settings),
            "login",
            "--set-code-stdin",
            "--accept-disclaimer",
            "--no-check-update",
        ]
        try:
            result = self._input_runner(arguments, code + "\n", 60)
        except subprocess.TimeoutExpired as error:
            raise NetdiskConnectorError("提交 OAuth 授权码超时") from error
        except OSError as error:
            raise NetdiskConnectorError("无法提交 OAuth 授权码") from error
        if result.returncode != 0:
            output = _useful_connector_output(result.stdout, result.stderr)
            output = output.replace(code, "[授权码已隐藏]")
            message = _sanitize_connector_message(output, 300)
            raise NetdiskConnectorError(message or "OAuth 登录失败，请重新授权")
        connector = self.status(settings)
        if not bool(connector.get("authenticated")):
            raise NetdiskConnectorError(
                "授权码已提交，但 bdpan 尚未确认登录，请重新获取授权链接"
            )
        return {
            "message": "百度网盘 OAuth 登录成功",
            "connector": connector,
        }

    def launch_login(self, settings: NetdiskSettings) -> Dict[str, object]:
        """在可交互终端中启动登录脚本，让用户自行确认和授权。"""

        if not settings.login_script:
            raise NetdiskConnectorError("请先填写 bdpan login.sh 的绝对路径")
        mode = self.effective_mode(settings)
        if mode == "wsl":
            wsl = shutil.which("wsl.exe") or shutil.which("wsl")
            if wsl is None:
                raise NetdiskConnectorError("当前 Windows 未安装或未启用 WSL")
            command = [wsl]
            if settings.wsl_distribution:
                command.extend(["-d", settings.wsl_distribution])
            executable_path = PurePosixPath(settings.executable)
            executable_directory = (
                str(executable_path.parent)
                if executable_path.is_absolute()
                else ""
            )
            login_wrapper = (
                'if [ -n "$1" ]; then export PATH="$1:$PATH"; fi; '
                'bash "$2"; result=$?; '
                'if [ "$result" -eq 0 ]; then '
                'printf "\\n登录流程已结束。\\n"; '
                'else printf "\\n登录流程失败，退出码：%s\\n" "$result"; fi; '
                'printf "按回车键关闭此窗口..."; read -r _; exit "$result"'
            )
            command.extend(
                [
                    "--exec",
                    "bash",
                    "-c",
                    login_wrapper,
                    "toolUnRar-oauth",
                    executable_directory,
                    settings.login_script,
                ]
            )
            creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            try:
                self._process_launcher(command, creationflags=creation_flags)
            except OSError as error:
                raise NetdiskConnectorError("无法打开 WSL OAuth 登录终端") from error
            return {"launched": True, "message": "已打开 WSL OAuth 登录终端"}
        terminals = (
            ("x-terminal-emulator", ["-e"]),
            ("gnome-terminal", ["--"]),
            ("konsole", ["-e"]),
        )
        for name, options in terminals:
            terminal = shutil.which(name)
            if terminal is None:
                continue
            try:
                self._process_launcher(
                    [terminal, *options, "bash", settings.login_script]
                )
            except OSError:
                continue
            return {"launched": True, "message": "已打开 OAuth 登录终端"}
        raise NetdiskConnectorError(
            "当前 Linux 环境没有图形终端，请在终端执行 bdpan login.sh"
        )

    def _run_json(
        self,
        prefix: Sequence[str],
        arguments: Sequence[str],
        deadline: float,
    ) -> Any:
        """在总时限内读取结构化数据，禁止更新提示污染 JSON。"""

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise NetdiskConnectorError("读取文件清单超过核验时限")
        try:
            result = self._runner(
                [*prefix, *arguments, "--json", "--no-check-update"],
                max(1, min(60, int(remaining))),
            )
        except subprocess.TimeoutExpired as error:
            raise NetdiskConnectorError("读取文件清单超时") from error
        except OSError as error:
            raise NetdiskConnectorError("无法启动连接器读取文件清单") from error
        payload = _last_json_payload(result.stdout)
        error_payload = payload if isinstance(payload, dict) else {}
        errno = str(error_payload.get("errno", error_payload.get("code", "")))
        if result.returncode != 0 or errno not in ("", "0") or error_payload.get("error"):
            message = _sanitize_connector_message(
                error_payload.get("message")
                or error_payload.get("error")
                or _useful_connector_output(result.stdout, result.stderr),
                400,
            )
            if errno == "13003":
                message = "提取码缺失或不正确"
            elif errno == "13004":
                message = "分享链接已失效、已取消或不存在"
            raise NetdiskConnectorError(message or "连接器无法读取文件清单")
        return payload

    def _share_directory(
        self,
        prefix: Sequence[str],
        share_url: str,
        extraction_code: str,
        source_directory: str,
        deadline: float,
    ) -> List[NetdiskFileEntry]:
        """分页读取分享目录；清单不完整时禁止报告整份分享已转存。"""

        entries: List[NetdiskFileEntry] = []
        names = set()
        for page in range(1, 21):
            arguments = [
                "transfer", "list", share_url,
                "--page", str(page), "--page-size", "100",
            ]
            if extraction_code:
                arguments.extend(["-p", extraction_code])
            if source_directory:
                arguments.extend(["--source-dir", source_directory])
            payload = self._run_json(prefix, arguments, deadline)
            if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                raise NetdiskConnectorError("bdpan 返回的分享文件列表格式不兼容")
            for item in payload["items"]:
                if not isinstance(item, dict):
                    raise NetdiskConnectorError("分享文件清单包含无效项目")
                entry = NetdiskFileEntry.from_mapping(item)
                if entry.name in names:
                    raise NetdiskConnectorError("分享分页出现重复项目，无法确认清单完整性")
                names.add(entry.name)
                entries.append(entry)
            if not bool(payload.get("has_more")):
                return entries
        raise NetdiskConnectorError("分享内容分页过多，请缩小转存范围后重试")

    def _share_manifest(
        self,
        prefix: Sequence[str],
        share_url: str,
        extraction_code: str,
    ) -> Tuple[List[NetdiskFileEntry], List[Tuple[PurePosixPath, NetdiskFileEntry]]]:
        """转存前建立有界的递归清单，防止仅凭同名目录误报成功。"""

        deadline = time.monotonic() + TRANSFER_VERIFICATION_SECONDS
        roots = self._share_directory(prefix, share_url, extraction_code, "", deadline)
        if not roots or any(not entry.file_id for entry in roots):
            raise NetdiskConnectorError("分享链接中没有可转存的文件，或 bdpan 未返回文件标识")
        manifest: List[Tuple[PurePosixPath, NetdiskFileEntry]] = []
        queue = [(PurePosixPath(entry.name), entry) for entry in roots]
        if len(queue) > MAX_TRANSFER_MANIFEST_ITEMS:
            raise NetdiskConnectorError("分享项目超过核验上限，请拆分后转存")
        position = 0
        while position < len(queue):
            relative_path, entry = queue[position]
            position += 1
            if len(relative_path.parts) > MAX_TRANSFER_DIRECTORY_DEPTH:
                raise NetdiskConnectorError("分享目录层级过深，暂无法完整核验")
            if not entry.is_directory and entry.size is None:
                raise NetdiskConnectorError("分享文件缺少大小信息，暂无法完整核验")
            manifest.append((relative_path, entry))
            if not entry.is_directory:
                continue
            source_path = entry.source_path or ("/" + str(relative_path))
            if "\x00" in source_path or ".." in PurePosixPath(source_path).parts:
                raise NetdiskConnectorError("分享目录路径无效，无法安全核验")
            children = self._share_directory(
                prefix, share_url, extraction_code, source_path, deadline,
            )
            queue.extend((relative_path / child.name, child) for child in children)
            if len(queue) > MAX_TRANSFER_MANIFEST_ITEMS:
                raise NetdiskConnectorError("分享项目超过核验上限，请拆分后转存")
        return roots, manifest

    def _remote_directory(
        self,
        prefix: Sequence[str],
        directory: str,
        deadline: float,
    ) -> Dict[str, NetdiskFileEntry]:
        """分页读取目标目录，不把格式错误当成空目录。"""

        entries: Dict[str, NetdiskFileEntry] = {}
        page_size = 1000
        for page in range(20):
            payload = self._run_json(
                prefix,
                ["ls", directory, "--start", str(page * page_size), "--limit", str(page_size)],
                deadline,
            )
            if not isinstance(payload, list):
                raise NetdiskConnectorError("bdpan 返回的网盘文件列表格式不兼容")
            for item in payload:
                if not isinstance(item, dict):
                    raise NetdiskConnectorError("网盘文件清单包含无效项目")
                entry = NetdiskFileEntry.from_mapping(item)
                if entry.name in entries:
                    raise NetdiskConnectorError("网盘分页出现重复项目，无法确认清单完整性")
                entries[entry.name] = entry
            if len(payload) < page_size:
                return entries
        raise NetdiskConnectorError("目标目录项目过多，暂无法完整核验")

    def _verify_manifest(
        self,
        prefix: Sequence[str],
        remote_path: str,
        manifest: Sequence[Tuple[PurePosixPath, NetdiskFileEntry]],
    ) -> Tuple[bool, str]:
        """只重试读取操作，逐项核验类型和大小，绝不重复发起云端转存。"""

        deadline = time.monotonic() + TRANSFER_VERIFICATION_SECONDS
        message = "尚未读取到目标内容"
        for attempt in range(TRANSFER_VERIFICATION_ATTEMPTS):
            directories: Dict[PurePosixPath, Dict[str, NetdiskFileEntry]] = {}
            try:
                for relative_path, expected in manifest:
                    parent = relative_path.parent
                    if parent not in directories:
                        path = str(PurePosixPath(remote_path) / parent)
                        directories[parent] = self._remote_directory(prefix, path, deadline)
                    actual = directories[parent].get(expected.name)
                    if actual is None:
                        message = "目标目录尚缺少项目：{0}".format(relative_path)
                        break
                    if not expected.matches(actual):
                        message = "目标项目的类型、大小或摘要不一致：{0}".format(relative_path)
                        break
                else:
                    return True, "已在目标目录核验 {0} 个项目（{1} 个文件）".format(
                        len(manifest), sum(not entry.is_directory for _, entry in manifest),
                    )
            except NetdiskConnectorError as error:
                message = str(error)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if attempt + 1 < TRANSFER_VERIFICATION_ATTEMPTS:
                time.sleep(min(2 * (attempt + 1), remaining))
        return False, _sanitize_connector_message(message, 400)

    def transfer(
        self,
        settings: NetdiskSettings,
        share_url: str,
        extraction_code: str,
    ) -> Dict[str, object]:
        """提交一次分享转存，只有实际内容通过核验才报告成功。"""

        prefix = self._prefix(settings)
        roots, manifest = self._share_manifest(prefix, share_url, extraction_code)
        remote_path = "/apps/bdpan"
        if settings.destination:
            remote_path += "/" + settings.destination.strip("/")
        arguments = [*prefix, "transfer", "select", share_url]
        for entry in roots:
            arguments.extend(["--fsid", entry.file_id])
        if extraction_code:
            arguments.extend(["-p", extraction_code])
        if settings.destination:
            arguments.extend(["-d", settings.destination])
        arguments.extend(["--json", "--no-check-update"])
        try:
            result = self._runner(arguments, 180)
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "status": "submitted",
                "message": "待核验：提交转存超时，结果未知；请检查目标目录，避免重复提交",
                "remote_path": remote_path,
                "file_count": 0,
            }
        except OSError as error:
            raise NetdiskConnectorError("无法启动 bdpan 转存命令") from error
        payload = _last_json_object(result.stdout)
        status = str(payload.get("status", "")).lower()
        errno = payload.get("errno", payload.get("code", ""))
        accepted = (
            result.returncode == 0
            and str(errno) in ("", "0")
            and not payload.get("error")
            and (status in ("success", "ok", "submitted") or (not status and "成功" in result.stdout))
        )
        succeeded = False
        if accepted:
            succeeded, message = self._verify_manifest(prefix, remote_path, manifest)
            status = "success" if succeeded else "submitted"
            if not succeeded:
                message = "待核验：转存已提交，但尚未确认完整内容；{0}".format(message)
        elif str(errno) == "13003":
            message = "提取码缺失或不正确"
        elif str(errno) == "13004":
            message = "分享链接已失效、已取消或不存在"
        elif str(errno) in ("13072", "13073"):
            message = "分享内容超过当前账号单次转存数量上限"
        else:
            message = _sanitize_connector_message(
                payload.get("message")
                or payload.get("error")
                or _useful_connector_output(result.stdout, result.stderr),
                500,
            ) or "bdpan 转存失败"
        if not accepted:
            status = "failed"
        return {
            "success": succeeded,
            "status": status,
            "message": _sanitize_connector_message(message, 600),
            "remote_path": remote_path,
            "file_count": sum(not entry.is_directory for _, entry in manifest) if succeeded else 0,
            "errno": _sanitize_connector_message(errno, 40),
        }


@dataclass(frozen=True)
class PersistedNetdiskPageCache:
    """保存一次可复用的网页解析结果，不包含原始网页正文。"""

    scan_id: str
    website: FetchedWebsite
    links: Tuple[DiscoveredNetdiskLink, ...]
    archive_passwords: Tuple[str, ...]
    cached_at: str


class NetdiskHistoryRepository:
    """持久化网页扫描、分享提取码、解压密码和转存结果。"""

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path).expanduser().resolve()
        self._lock = threading.RLock()
        self._initialize()

    def managed_paths(self) -> Tuple[Path, ...]:
        return (
            self.database_path,
            Path(str(self.database_path) + "-wal"),
            Path(str(self.database_path) + "-shm"),
        )

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(str(self.database_path), timeout=10)
        except sqlite3.Error as error:
            raise NetdiskHistoryError("无法打开网盘转存记录数据库") from error
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        try:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self._session() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS netdisk_scans (
                        scan_id TEXT PRIMARY KEY,
                        source_url TEXT NOT NULL,
                        final_url TEXT NOT NULL,
                        page_title TEXT NOT NULL DEFAULT '',
                        link_count INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS netdisk_page_cache (
                        cache_key TEXT PRIMARY KEY,
                        scan_id TEXT NOT NULL,
                        account_origin TEXT NOT NULL DEFAULT '',
                        dynamic_content_loaded INTEGER NOT NULL DEFAULT 0,
                        cached_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        FOREIGN KEY (scan_id)
                            REFERENCES netdisk_scans (scan_id) ON DELETE CASCADE
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS netdisk_discovered_links (
                        id INTEGER PRIMARY KEY,
                        scan_id TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        share_url TEXT NOT NULL,
                        has_code INTEGER NOT NULL DEFAULT 0,
                        extraction_code TEXT NOT NULL DEFAULT '',
                        context TEXT NOT NULL DEFAULT '',
                        FOREIGN KEY (scan_id)
                            REFERENCES netdisk_scans (scan_id) ON DELETE CASCADE,
                        UNIQUE (scan_id, position)
                    )
                    """
                )
                link_columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(netdisk_discovered_links)"
                    )
                }
                if "extraction_code" not in link_columns:
                    connection.execute(
                        """
                        ALTER TABLE netdisk_discovered_links
                        ADD COLUMN extraction_code TEXT NOT NULL DEFAULT ''
                        """
                    )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS netdisk_archive_passwords (
                        id INTEGER PRIMARY KEY,
                        scan_id TEXT NOT NULL,
                        position INTEGER NOT NULL,
                        password TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (scan_id)
                            REFERENCES netdisk_scans (scan_id) ON DELETE CASCADE,
                        UNIQUE (scan_id, password)
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS netdisk_transfers (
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
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (scan_id)
                            REFERENCES netdisk_scans (scan_id) ON DELETE CASCADE
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_netdisk_scans_created
                    ON netdisk_scans (created_at DESC)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_netdisk_transfers_created
                    ON netdisk_transfers (created_at DESC, id DESC)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_netdisk_passwords_scan
                    ON netdisk_archive_passwords (scan_id, position)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_netdisk_cache_expires
                    ON netdisk_page_cache (expires_at, cached_at)
                    """
                )
                connection.execute("PRAGMA user_version = 3")
                connection.execute("PRAGMA optimize")
        except (OSError, sqlite3.Error) as error:
            raise NetdiskHistoryError("无法初始化网盘转存记录数据库") from error

    def record_scan(
        self,
        scan_id: str,
        website: FetchedWebsite,
        links: Sequence[DiscoveredNetdiskLink],
        archive_passwords: Sequence[str] = (),
    ) -> None:
        """保存扫描来源、分享提取码和压缩包解压密码。"""

        try:
            with self._lock, self._session() as connection:
                recorded_at = _utc_now()
                connection.execute(
                    """
                    INSERT INTO netdisk_scans (
                        scan_id, source_url, final_url, page_title,
                        link_count, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scan_id,
                        website.source_url,
                        website.final_url,
                        website.title,
                        len(links),
                        recorded_at,
                    ),
                )
                connection.executemany(
                    """
                    INSERT INTO netdisk_discovered_links (
                        scan_id, position, share_url, has_code,
                        extraction_code, context
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            scan_id,
                            position,
                            link.share_url,
                            int(bool(link.extraction_code)),
                            str(link.extraction_code),
                            _redact_extraction_codes(link.context),
                        )
                        for position, link in enumerate(links, start=1)
                    ],
                )
                unique_passwords = tuple(
                    dict.fromkeys(
                        str(password)
                        for password in archive_passwords
                        if str(password)
                    )
                )[:MAX_DISCOVERED_ARCHIVE_PASSWORDS]
                connection.executemany(
                    """
                    INSERT INTO netdisk_archive_passwords (
                        scan_id, position, password, created_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    [
                        (scan_id, position, password, recorded_at)
                        for position, password in enumerate(
                            unique_passwords,
                            start=1,
                        )
                    ],
                )
                cache_key = _page_cache_key(website.source_url)
                if links:
                    connection.execute(
                        """
                        INSERT INTO netdisk_page_cache (
                            cache_key, scan_id, account_origin,
                            dynamic_content_loaded, cached_at, expires_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(cache_key) DO UPDATE SET
                            scan_id = excluded.scan_id,
                            account_origin = excluded.account_origin,
                            dynamic_content_loaded = excluded.dynamic_content_loaded,
                            cached_at = excluded.cached_at,
                            expires_at = excluded.expires_at
                        """,
                        (
                            cache_key,
                            scan_id,
                            website.account_origin,
                            int(website.dynamic_content_loaded),
                            recorded_at,
                            PERMANENT_CACHE_EXPIRES_AT,
                        ),
                    )
                else:
                    # 没有提取到分享链接时不缓存，便于下次重新尝试动态页面。
                    connection.execute(
                        "DELETE FROM netdisk_page_cache WHERE cache_key = ?",
                        (cache_key,),
                    )
                connection.execute(
                    """
                    DELETE FROM netdisk_page_cache
                    WHERE cache_key IN (
                        SELECT cache_key
                        FROM netdisk_page_cache
                        ORDER BY cached_at DESC
                        LIMIT -1 OFFSET ?
                    )
                    """,
                    (MAX_PAGE_CACHE_ITEMS,),
                )
        except sqlite3.Error as error:
            raise NetdiskHistoryError("无法保存网页扫描记录") from error

    def cached_scan(self, source_url: str) -> Optional[PersistedNetdiskPageCache]:
        """读取永久保存的成功网页解析缓存。"""

        try:
            with self._lock, self._session() as connection:
                cache_row = connection.execute(
                    """
                    SELECT c.scan_id, c.account_origin,
                           c.dynamic_content_loaded, c.cached_at,
                           s.source_url, s.final_url, s.page_title
                    FROM netdisk_page_cache AS c
                    JOIN netdisk_scans AS s ON s.scan_id = c.scan_id
                    WHERE c.cache_key = ?
                    """,
                    (_page_cache_key(source_url),),
                ).fetchone()
                if cache_row is None:
                    return None
                link_rows = connection.execute(
                    """
                    SELECT share_url, extraction_code, context
                    FROM netdisk_discovered_links
                    WHERE scan_id = ?
                    ORDER BY position
                    """,
                    (cache_row["scan_id"],),
                ).fetchall()
                password_rows = connection.execute(
                    """
                    SELECT password
                    FROM netdisk_archive_passwords
                    WHERE scan_id = ?
                    ORDER BY position
                    """,
                    (cache_row["scan_id"],),
                ).fetchall()
                if not link_rows:
                    # 兼容旧版本留下的“无结果缓存”，避免永久阻止后续重试。
                    connection.execute(
                        "DELETE FROM netdisk_page_cache WHERE cache_key = ?",
                        (_page_cache_key(source_url),),
                    )
                    return None
        except sqlite3.Error as error:
            raise NetdiskHistoryError("无法读取网页解析缓存") from error

        website = FetchedWebsite(
            source_url=str(cache_row["source_url"]),
            final_url=str(cache_row["final_url"]),
            title=str(cache_row["page_title"]),
            content="",
            account_origin=str(cache_row["account_origin"]),
            dynamic_content_loaded=bool(cache_row["dynamic_content_loaded"]),
        )
        links = tuple(
            DiscoveredNetdiskLink(
                item_id=_scan_link_item_id(
                    str(cache_row["scan_id"]),
                    str(row["share_url"]),
                ),
                share_url=str(row["share_url"]),
                extraction_code=str(row["extraction_code"]),
                context=str(row["context"]),
            )
            for row in link_rows
        )
        return PersistedNetdiskPageCache(
            scan_id=str(cache_row["scan_id"]),
            website=website,
            links=links,
            archive_passwords=tuple(
                str(row["password"]) for row in password_rows
            ),
            cached_at=str(cache_row["cached_at"]),
        )

    def invalidate_page_cache(self, origin: str) -> int:
        """清除指定 HTTPS 来源的缓存，供网站账号变更后重新登录读取。"""

        normalized = normalize_website_origin(origin)
        try:
            with self._lock, self._session() as connection:
                cursor = connection.execute(
                    """
                    DELETE FROM netdisk_page_cache
                    WHERE cache_key = ? OR cache_key LIKE ?
                    """,
                    (normalized, normalized + "/%"),
                )
                return max(0, int(cursor.rowcount))
        except sqlite3.Error as error:
            raise NetdiskHistoryError("无法清除网站解析缓存") from error

    def record_transfer(
        self,
        task_id: str,
        scan_id: str,
        link: DiscoveredNetdiskLink,
        destination: str,
        result: Mapping[str, object],
    ) -> None:
        """记录转存结果，提取码值通过对应的扫描链接记录关联读取。"""

        try:
            with self._lock, self._session() as connection:
                connection.execute(
                    """
                    INSERT INTO netdisk_transfers (
                        task_id, scan_id, share_url, has_code, destination,
                        status, message, remote_path, file_count, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        scan_id,
                        link.share_url,
                        int(bool(link.extraction_code)),
                        destination,
                        str(result.get("status", "failed")),
                        str(result.get("message", "")),
                        str(result.get("remote_path", "")),
                        _nonnegative_integer(result.get("file_count", 0)),
                        _utc_now(),
                    ),
                )
        except sqlite3.Error as error:
            raise NetdiskHistoryError("无法保存网盘转存结果") from error

    def transfer_run_headers(self, limit: int) -> list[dict]:
        """按转存任务聚合既有明细，运行摘要不读取提取码。"""

        try:
            with self._lock, self._session() as connection:
                rows = connection.execute("""
                    SELECT t.task_id, MIN(t.created_at) AS started_at, MAX(t.created_at) AS finished_at,
                           COUNT(*) AS total, MIN(s.source_url) AS source_url,
                           SUM(t.status IN ('success','ok')) AS succeeded, SUM(t.status = 'submitted') AS pending
                    FROM netdisk_transfers t LEFT JOIN netdisk_scans s ON s.scan_id = t.scan_id
                    GROUP BY t.task_id ORDER BY started_at DESC, t.task_id DESC LIMIT ?
                    """, (limit,)).fetchall()
        except sqlite3.Error as error:
            raise NetdiskHistoryError("无法读取网盘转存摘要") from error
        return [{
            "id": row["task_id"], "category": "netdisk", "label": "网盘转存",
            "state": "completed" if row["succeeded"] == row["total"] else "warning",
            "started_at": row["started_at"], "finished_at": row["finished_at"],
            "targets": [location] if (location := safe_web_location(row["source_url"])) else [],
            "counts": {"总计": row["total"], "成功": row["succeeded"], "待核验": row["pending"],
                       "失败": row["total"] - row["succeeded"] - row["pending"]},
        } for row in rows]

    def recent(self, limit: int = 20) -> Dict[str, object]:
        """返回含两类密码的最近扫描和转存明细。"""

        bounded = max(1, min(int(limit), MAX_HISTORY_ITEMS))
        try:
            with self._lock, self._session() as connection:
                scan_rows = connection.execute(
                    """
                    SELECT s.scan_id, s.source_url, s.final_url,
                           s.page_title, s.link_count, s.created_at,
                           c.cached_at AS cache_cached_at,
                           c.expires_at AS cache_expires_at
                    FROM netdisk_scans AS s
                    LEFT JOIN netdisk_page_cache AS c
                           ON c.scan_id = s.scan_id
                    ORDER BY s.created_at DESC
                    LIMIT ?
                    """,
                    (bounded,),
                ).fetchall()
                transfer_rows = connection.execute(
                    """
                    SELECT t.id, t.task_id, t.scan_id, t.share_url,
                           t.has_code, t.destination, t.status,
                           t.message, t.remote_path, t.file_count,
                           t.created_at, s.source_url, s.page_title
                    FROM netdisk_transfers AS t
                    LEFT JOIN netdisk_scans AS s
                           ON s.scan_id = t.scan_id
                    ORDER BY t.created_at DESC, t.id DESC
                    LIMIT ?
                    """,
                    (bounded,),
                ).fetchall()
                transfer_summary_row = connection.execute(
                    """
                    SELECT COUNT(*) AS total,
                           COUNT(DISTINCT task_id) AS tasks,
                           SUM(CASE WHEN status IN (
                               'success', 'ok'
                           ) THEN 1 ELSE 0 END) AS succeeded,
                           SUM(CASE WHEN status = 'submitted'
                               THEN 1 ELSE 0 END) AS pending,
                           SUM(file_count) AS files
                    FROM netdisk_transfers
                    """
                ).fetchone()
                scan_summary_row = connection.execute(
                    """
                    SELECT (SELECT COUNT(*) FROM netdisk_scans) AS total,
                           (SELECT COUNT(*) FROM netdisk_page_cache) AS active_cache
                    """,
                ).fetchone()
                scan_ids = [str(row["scan_id"]) for row in scan_rows]
                if scan_ids:
                    placeholders = ",".join("?" for _ in scan_ids)
                    link_rows = connection.execute(
                        """
                        SELECT scan_id, position, share_url,
                               extraction_code
                        FROM netdisk_discovered_links
                        WHERE scan_id IN ({0})
                        ORDER BY scan_id, position
                        """.format(placeholders),
                        scan_ids,
                    ).fetchall()
                    password_rows = connection.execute(
                        """
                        SELECT scan_id, position, password
                        FROM netdisk_archive_passwords
                        WHERE scan_id IN ({0})
                        ORDER BY scan_id, position
                        """.format(placeholders),
                        scan_ids,
                    ).fetchall()
                else:
                    link_rows = []
                    password_rows = []
        except sqlite3.Error as error:
            raise NetdiskHistoryError("无法读取网盘转存记录") from error

        links_by_scan: Dict[str, List[Dict[str, object]]] = {}
        codes_by_link: Dict[Tuple[str, str], str] = {}
        for row in link_rows:
            scan_id = str(row["scan_id"])
            extraction_code = str(row["extraction_code"])
            link = {
                "share_url": str(row["share_url"]),
                "extraction_code": extraction_code,
                "has_code": bool(extraction_code),
            }
            links_by_scan.setdefault(scan_id, []).append(link)
            codes_by_link[(scan_id, str(row["share_url"]))] = extraction_code

        passwords_by_scan: Dict[str, List[str]] = {}
        for row in password_rows:
            passwords_by_scan.setdefault(str(row["scan_id"]), []).append(
                str(row["password"])
            )

        scans: List[Dict[str, object]] = []
        for row in scan_rows:
            scan = dict(row)
            scan_id = str(scan["scan_id"])
            scan["cache_active"] = bool(scan.get("cache_cached_at"))
            scan["links"] = links_by_scan.get(scan_id, [])
            scan["archive_passwords"] = passwords_by_scan.get(scan_id, [])
            scan["archive_password_count"] = len(scan["archive_passwords"])
            scans.append(scan)

        transfers: List[Dict[str, object]] = []
        for row in transfer_rows:
            transfer = dict(row)
            transfer["extraction_code"] = codes_by_link.get(
                (str(transfer["scan_id"]), str(transfer["share_url"])),
                "",
            )
            transfers.append(transfer)
        return {
            "scans": scans,
            "transfers": transfers,
            "transfer_summary": {
                "total": int(transfer_summary_row["total"] or 0),
                "tasks": int(transfer_summary_row["tasks"] or 0),
                "succeeded": int(transfer_summary_row["succeeded"] or 0),
                "failed": int(transfer_summary_row["total"] or 0)
                - int(transfer_summary_row["succeeded"] or 0)
                - int(transfer_summary_row["pending"] or 0),
                "pending": int(transfer_summary_row["pending"] or 0),
                "files": int(transfer_summary_row["files"] or 0),
            },
            "scan_summary": {
                "total": int(scan_summary_row["total"] or 0),
                "active_cache": int(scan_summary_row["active_cache"] or 0),
            },
            "database_path": str(self.database_path),
        }


@dataclass(frozen=True)
class CachedNetdiskScan:
    """在短期内保存含提取码的扫描结果，服务重启后自动失效。"""

    scan_id: str
    website: FetchedWebsite
    links: Tuple[DiscoveredNetdiskLink, ...]
    created_at: float


class NetdiskTransferTask:
    """保存一批网盘转存的实时事件和统计。"""

    def __init__(self) -> None:
        self.task_id = uuid.uuid4().hex
        self.status = "preparing"
        self.summary: Optional[Dict[str, int]] = None
        self.error = ""
        self.cancelled = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self._events: List[Dict[str, object]] = []
        self._sequence = 0
        self._lock = threading.RLock()

    def append(self, payload: Mapping[str, object]) -> None:
        with self._lock:
            self._sequence += 1
            event = dict(payload)
            event["sequence"] = self._sequence
            event["occurred_at"] = _utc_now()
            self._events.append(event)

    def snapshot(self, after: int = 0) -> Dict[str, object]:
        with self._lock:
            return {
                "task_id": self.task_id,
                "status": self.status,
                "events": [
                    dict(event)
                    for event in self._events
                    if int(event["sequence"]) > after
                ],
                "last_sequence": self._sequence,
                "summary": dict(self.summary) if self.summary else None,
                "error": self.error,
            }


class NetdiskWebController:
    """编排网页扫描、连接设置、异步转存和历史记录。"""

    def __init__(
        self,
        settings_store: NetdiskSettingsStore,
        history: NetdiskHistoryRepository,
        fetcher: Optional[SafeWebsiteFetcher] = None,
        connector: Optional[OfficialBdpanConnector] = None,
        account_store: Optional[WebsiteAccountStore] = None,
        password_book_updater: Optional[
            Callable[[Sequence[str]], Mapping[str, Any]]
        ] = None,
        password_context_updater: Optional[Callable[[str, Sequence[str]], None]] = None,
    ) -> None:
        self.settings_store = settings_store
        self.history = history
        self.account_store = account_store
        self.fetcher = fetcher or SafeWebsiteFetcher(account_store=account_store)
        self.connector = connector or OfficialBdpanConnector()
        self.password_book_updater = password_book_updater
        self.password_context_updater = password_context_updater
        self.run_records: RunRecords | None = None
        self._scans: Dict[str, CachedNetdiskScan] = {}
        self._current_task: Optional[NetdiskTransferTask] = None
        self._connector_status_cache: Optional[Dict[str, object]] = None
        self._connector_status_settings: Optional[NetdiskSettings] = None
        self._connector_status_at = 0.0
        self._connector_status_revision = 0
        self._lock = threading.RLock()

    def _prune_scans(self) -> None:
        threshold = time.time() - SCAN_CACHE_SECONDS
        self._scans = {
            scan_id: scan
            for scan_id, scan in self._scans.items()
            if scan.created_at >= threshold
        }

    def _connector_status(
        self,
        settings: NetdiskSettings,
        max_age_seconds: int = 0,
    ) -> Dict[str, object]:
        """短时复用相同设置的连接状态，避免连续唤醒 WSL。"""

        with self._lock:
            revision = self._connector_status_revision
            if (
                max_age_seconds > 0
                and self._connector_status_cache is not None
                and self._connector_status_settings == settings
                and time.time() - self._connector_status_at <= max_age_seconds
            ):
                return dict(self._connector_status_cache)
        status = dict(self.connector.status(settings))
        with self._lock:
            # OAuth 操作清空缓存后，不允许旧的网络请求重新写回过期状态。
            if revision == self._connector_status_revision:
                self._connector_status_cache = dict(status)
                self._connector_status_settings = settings
                self._connector_status_at = time.time()
        return status

    def _connector_status_snapshot(self, settings: NetdiskSettings) -> Dict[str, object]:
        """只读最近的连接状态，加载配置或历史时不启动 WSL、不访问网盘。"""

        with self._lock:
            if (
                self._connector_status_cache is not None
                and self._connector_status_settings == settings
                and time.time() - self._connector_status_at <= 60
            ):
                return dict(self._connector_status_cache)
        return {
            "state": "unchecked",
            "mode": self.connector.effective_mode(settings),
            "message": "页面已就绪，连接状态将在后台检查",
        }

    def overview(self, check_connector: bool = True) -> Dict[str, object]:
        settings = self.settings_store.load()
        connector = (
            self._connector_status(settings, max_age_seconds=60)
            if check_connector
            else self._connector_status_snapshot(settings)
        )
        return {
            "settings": settings.to_mapping(),
            "connector": connector,
            "history": self.history.recent(20),
            "limits": {
                "website_bytes": MAX_WEBSITE_BYTES,
                "links": MAX_DISCOVERED_LINKS,
                "transfer_items": MAX_TRANSFER_ITEMS,
                "cache_seconds": SCAN_CACHE_SECONDS,
                "page_cache_seconds": PAGE_CACHE_SECONDS,
                "page_cache_items": MAX_PAGE_CACHE_ITEMS,
            },
            "page_cache": {
                "persistent": True,
                "ttl_seconds": PAGE_CACHE_SECONDS,
                "max_items": MAX_PAGE_CACHE_ITEMS,
                "stores_raw_html": False,
            },
            "security": {
                "stores_oauth_token": False,
                "stores_extraction_code": True,
                "stores_archive_passwords": True,
                "history_secret_storage": "本机 SQLite 明文",
                "sandbox_root": "我的应用数据/bdpan",
            },
        }

    def save_settings(self, data: Mapping[str, Any]) -> Dict[str, object]:
        settings = self.settings_store.save(data)
        return {
            "message": "网盘连接设置已保存",
            "settings": settings.to_mapping(),
            "connector": self._connector_status_snapshot(settings),
        }

    def account_overview(self) -> Dict[str, object]:
        """返回不含密码和密文的网站账号摘要。"""

        if self.account_store is None:
            return {
                "accounts": [],
                "vault": {
                    "available": False,
                    "backend": "unavailable",
                    "label": "网站账号存储未启用",
                },
                "max_accounts": 0,
            }
        return self.account_store.overview()

    def save_account(self, data: Mapping[str, Any]) -> Dict[str, object]:
        """保存与 HTTPS 来源绑定的网站账号和系统加密密码。"""

        if self.account_store is None:
            raise WebsiteAuthError("网站账号存储未启用")
        result = dict(self.account_store.save_account(data))
        account = result.get("account", {})
        origin = str(account.get("origin", "")) if isinstance(account, dict) else ""
        removed = self.history.invalidate_page_cache(origin) if origin else 0
        result["cache_invalidated"] = removed
        if removed:
            result["message"] = str(result.get("message", "")) + "，相关网页缓存已清除"
        return result

    def delete_account(self, data: Mapping[str, Any]) -> Dict[str, object]:
        """删除指定网站来源的账号和系统凭据。"""

        if self.account_store is None:
            raise WebsiteAuthError("网站账号存储未启用")
        result = dict(
            self.account_store.delete_account(str(data.get("origin", "")))
        )
        origin = str(result.get("origin", ""))
        removed = self.history.invalidate_page_cache(origin) if origin else 0
        result["cache_invalidated"] = removed
        if removed:
            result["message"] = str(result.get("message", "")) + "，相关网页缓存已清除"
        return result

    def connector_status(self, force: bool = False) -> Dict[str, object]:
        """普通刷新复用一分钟内的结果，用户主动检测时绕过缓存。"""

        return self._connector_status(
            self.settings_store.load(), max_age_seconds=0 if force else 60,
        )

    def launch_login(self) -> Dict[str, object]:
        result = self.connector.launch_login(self.settings_store.load())
        self._clear_connector_status_cache()
        return result

    def _clear_connector_status_cache(self) -> None:
        """清除 OAuth 操作前后的短期状态缓存。"""

        with self._lock:
            self._connector_status_revision += 1
            self._connector_status_cache = None
            self._connector_status_settings = None
            self._connector_status_at = 0.0

    def begin_oauth(self) -> Dict[str, object]:
        """为网页生成一次不含本地凭据的百度授权链接。"""

        result = self.connector.begin_oauth(self.settings_store.load())
        self._clear_connector_status_cache()
        return result

    def complete_oauth(self, data: Mapping[str, Any]) -> Dict[str, object]:
        """提交网页收到的一次性授权码，并立即清除状态缓存。"""

        try:
            return self.connector.complete_oauth(
                self.settings_store.load(),
                str(data.get("authorization_code", "")),
            )
        finally:
            self._clear_connector_status_cache()

    def scan(self, data: Mapping[str, Any]) -> Dict[str, object]:
        source_url = str(data.get("url", "")).strip()
        report_progress("检查网页缓存")
        force_refresh = data.get("force_refresh") is True
        persisted_cache = (
            None if force_refresh else self.history.cached_scan(source_url)
        )
        cache_hit = persisted_cache is not None
        cached_at = ""
        if persisted_cache is not None:
            scan_id = persisted_cache.scan_id
            website = persisted_cache.website
            links = persisted_cache.links
            archive_passwords = persisted_cache.archive_passwords
            cached_at = persisted_cache.cached_at
        else:
            report_progress("读取网页内容")
            website = self.fetcher.fetch(source_url)
            report_progress("识别网盘链接和提取码")
            links = extract_baidu_netdisk_links(website.content)
            archive_passwords = extract_archive_passwords(website.content)
            scan_id = uuid.uuid4().hex
            links = tuple(
                DiscoveredNetdiskLink(
                    item_id=_scan_link_item_id(scan_id, link.share_url),
                    share_url=link.share_url,
                    extraction_code=link.extraction_code,
                    context=link.context,
                )
                for link in links
            )
            self.history.record_scan(
                scan_id,
                website,
                links,
                archive_passwords,
            )
        password_book: Dict[str, object] = {
            "detected": len(archive_passwords),
            "added": 0,
            "existing": 0,
        }
        if archive_passwords and self.password_book_updater is not None:
            try:
                password_book.update(
                    self.password_book_updater(archive_passwords)
                )
                if self.password_context_updater is not None:
                    self.password_context_updater(website.source_url, archive_passwords)
            except Exception:
                password_book["warning"] = "识别到解压码，但写入密码本失败"
        scan = CachedNetdiskScan(scan_id, website, links, time.time())
        with self._lock:
            self._prune_scans()
            self._scans[scan_id] = scan
        if password_book.get("warning"):
            password_message = "；识别到解压码，但密码本写入失败"
        elif int(password_book.get("added", 0)) > 0:
            password_message = "；已把 {0} 个解压码加入密码本".format(
                password_book["added"]
            )
        elif archive_passwords:
            password_message = "；识别到的解压码已存在于密码本"
        else:
            password_message = ""
        if cache_hit:
            base_message = (
                "已从本机缓存恢复 {0} 个百度网盘分享链接".format(len(links))
                if links
                else "已从本机缓存恢复网页结果，但没有百度网盘分享链接"
            )
        else:
            base_message = (
                "已识别 {0} 个百度网盘分享链接".format(len(links))
                if links
                else "网页读取完成，但没有识别到百度网盘分享链接"
            )
        cache_age_seconds = 0
        if cached_at:
            try:
                cache_age_seconds = max(
                    0,
                    int(
                        (
                            datetime.now(timezone.utc)
                            - datetime.fromisoformat(cached_at)
                        ).total_seconds()
                    ),
                )
            except ValueError:
                cache_age_seconds = 0
        return {
            "scan_id": scan_id,
            "source_url": website.source_url,
            "final_url": website.final_url,
            "title": website.title,
            "link_count": len(links),
            "links": [link.to_mapping() for link in links],
            "truncated": len(links) >= MAX_DISCOVERED_LINKS,
            "expires_in": SCAN_CACHE_SECONDS,
            "account_used": bool(website.account_origin),
            "account_origin": website.account_origin,
            "dynamic_content_loaded": website.dynamic_content_loaded,
            "password_book": password_book,
            "history": self.history.recent(20),
            "cache_hit": cache_hit,
            "cached_at": cached_at,
            "cache_age_seconds": cache_age_seconds,
            "page_cache_ttl_seconds": PAGE_CACHE_SECONDS,
            "message": base_message + password_message,
        }

    def start_transfer(self, data: Mapping[str, Any]) -> NetdiskTransferTask:
        scan_id = str(data.get("scan_id", "")).strip()
        item_ids = data.get("item_ids", [])
        if not isinstance(item_ids, list):
            raise NetdiskError("待转存项目必须是列表")
        unique_ids = tuple(dict.fromkeys(str(item) for item in item_ids if item))
        if not unique_ids:
            raise NetdiskError("请至少选择一个分享链接")
        if len(unique_ids) > MAX_TRANSFER_ITEMS:
            raise NetdiskError("一次最多转存 {0} 个分享链接".format(MAX_TRANSFER_ITEMS))
        with self._lock:
            self._prune_scans()
            scan = self._scans.get(scan_id)
            if scan is None:
                raise NetdiskError("网页扫描结果已失效，请重新扫描")
            link_by_id = {link.item_id: link for link in scan.links}
            try:
                links = tuple(link_by_id[item_id] for item_id in unique_ids)
            except KeyError as error:
                raise NetdiskError("所选分享链接不属于当前扫描结果") from error
            if self._current_task is not None and self._current_task.status in (
                "preparing",
                "running",
            ):
                raise NetdiskError("已有网盘转存任务正在运行")
            task = NetdiskTransferTask()
            settings = self.settings_store.load()
            connector_state = self._connector_status(
                settings,
                max_age_seconds=30,
            )
            if not bool(connector_state.get("available")):
                raise NetdiskConnectorError(
                    str(connector_state.get("message") or "bdpan 连接器不可用")
                )
            if not bool(connector_state.get("authenticated")):
                raise NetdiskConnectorError(
                    "请先完成百度网盘 OAuth 登录并检查连接"
                )
            self._current_task = task
            task.thread = threading.Thread(
                target=self._run_transfer,
                args=(task, scan, links, settings),
                name="tool-unrar-netdisk-transfer",
                daemon=True,
            )
            task.thread.start()
            return task

    def _run_transfer(
        self,
        task: NetdiskTransferTask,
        scan: CachedNetdiskScan,
        links: Sequence[DiscoveredNetdiskLink],
        settings: NetdiskSettings,
    ) -> None:
        location = safe_web_location(scan.website.source_url)
        run_id = self.run_records.start("/api/netdisk/transfer", run_id=task.task_id, targets=[location] if location else []) if self.run_records else ""
        task.status = "running"
        succeeded = 0
        failed = 0
        pending = 0
        cancelled = 0
        task.append(
            {
                "kind": "started",
                "message": "开始转存 {0} 个分享链接".format(len(links)),
                "current": 0,
                "total": len(links),
            }
        )
        for position, link in enumerate(links, start=1):
            if task.cancelled.is_set():
                cancelled = len(links) - position + 1
                break
            task.append(
                {
                    "kind": "processing",
                    "message": "正在提交分享链接",
                    "share_url": link.share_url,
                    "current": position,
                    "total": len(links),
                }
            )
            try:
                result = self.connector.transfer(
                    settings,
                    link.share_url,
                    link.extraction_code,
                )
            except NetdiskConnectorError as error:
                result = {
                    "success": False,
                    "status": "failed",
                    "message": _sanitize_connector_message(error),
                    "remote_path": "",
                    "file_count": 0,
                }
            except Exception as error:
                result = {
                    "success": False,
                    "status": "failed",
                    "message": "连接器异常（{0}）：{1}".format(
                        type(error).__name__,
                        _sanitize_connector_message(error, 450) or "未提供错误详情",
                    ),
                    "remote_path": "",
                    "file_count": 0,
                }
            if bool(result.get("success")):
                succeeded += 1
                kind = "success"
            elif result.get("status") == "submitted":
                pending += 1
                kind = "submitted"
            else:
                failed += 1
                kind = "failed"
            try:
                self.history.record_transfer(
                    task.task_id,
                    scan.scan_id,
                    link,
                    settings.destination,
                    result,
                )
            except NetdiskHistoryError as error:
                result = dict(result)
                result["message"] = "{0}；但记录数据库写入失败：{1}".format(
                    result.get("message", ""), error
                )
            task.append(
                {
                    "kind": kind,
                    "message": str(result.get("message", "")),
                    "share_url": link.share_url,
                    "remote_path": str(result.get("remote_path", "")),
                    "file_count": _nonnegative_integer(
                        result.get("file_count", 0)
                    ),
                    "current": position,
                    "total": len(links),
                }
            )
        task.summary = {
            "total": len(links),
            "succeeded": succeeded,
            "failed": failed,
            "pending": pending,
            "cancelled": cancelled,
        }
        task.status = "cancelled" if cancelled else "completed"
        if self.run_records:
            self.run_records.finish(run_id, "/api/netdisk/transfer", 200, task.summary)
        task.append(
            {
                "kind": "completed",
                "message": "转存任务已结束：成功 {0}，失败 {1}，待核验 {2}".format(
                    succeeded, failed, pending,
                ),
                "current": succeeded + failed + pending,
                "total": len(links),
            }
        )

    def active_task_id(self) -> str:
        with self._lock:
            task = self._current_task
            return task.task_id if task and task.status in ("preparing", "running") else ""

    def get_task(self, task_id: str, after: int = 0) -> Dict[str, object]:
        with self._lock:
            task = self._current_task
        if task is None or task.task_id != task_id:
            raise KeyError("网盘转存任务不存在")
        return task.snapshot(max(0, int(after)))

    def cancel_task(self, task_id: str) -> Dict[str, object]:
        with self._lock:
            task = self._current_task
        if task is None or task.task_id != task_id:
            raise KeyError("网盘转存任务不存在")
        task.cancelled.set()
        task.append({"kind": "cancel_requested", "message": "已请求停止后续转存"})
        return task.snapshot()

    def cancel_current(self) -> None:
        """客户端退出时停止排队中的转存，正在提交的项目由连接器完成。"""

        with self._lock:
            task = self._current_task
        if task is not None:
            task.cancelled.set()

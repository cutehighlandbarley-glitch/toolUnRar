"""读取本项目的 GitHub 正式发行信息，所有地址都从固定仓库与规范版本号构造。"""

from __future__ import annotations

import http.client
import json
import re
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


REPOSITORY = "cutehighlandbarley-glitch/toolUnRar"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
LATEST_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
PACKAGES = ("Windows-x64-Desktop", "Windows-x64-Launcher", "NAS-linux-amd64", "source")
# 固定文件名用于 GitHub 的长期直链，实际下载和校验仍锁定具体版本。
EXECUTABLES = {
    "Windows-x64-Desktop-exe": "toolUnRar-Desktop.exe",
    "Windows-x64-Launcher-exe": "toolUnRar-Launcher.exe",
}
MAX_PACKAGE_SIZE = 1024 * 1024 * 1024
MAX_METADATA_SIZE = 512 * 1024
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}")
_ASSET_HOSTS = frozenset({"release-assets.githubusercontent.com", "objects.githubusercontent.com",
                          "github-releases.githubusercontent.com", "github.com"})


class ReleaseError(ValueError):
    """对用户展示简短原因，不携带下载签名、系统代理或原始网络错误。"""


def version_key(version: str) -> tuple[int, ...]:
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ReleaseError("无法识别 GitHub 正式版本号")
    return tuple(map(int, version.split(".")))


def package_name(version: str, variant: str) -> str:
    version_key(version)
    if variant in EXECUTABLES:
        return EXECUTABLES[variant]
    if variant not in PACKAGES:
        raise ReleaseError("没有适合当前安装方式的发布包")
    return f"toolUnRar-{version}-{variant}.zip"


def _etag(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r'(?:W/)?"[!#-~]{1,192}"', value):
        return value
    return ""


@dataclass(frozen=True)
class Release:
    version: str
    published: str
    notes: str
    variant: str
    size: int
    sha256: str

    @classmethod
    def parse(cls, data: dict, variant: str) -> Release:
        if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
            raise ReleaseError("GitHub 没有返回可用的正式版")
        tag = data.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith("v"):
            raise ReleaseError("GitHub 正式版标签格式无效")
        version = tag[1:]
        name = package_name(version, variant)
        assets = data.get("assets")
        if not isinstance(assets, list):
            raise ReleaseError("无法读取 GitHub 发布文件列表")
        files = [a for a in assets if isinstance(a, dict) and a.get("name") == name and a.get("state") == "uploaded"]
        size, digest = 0, ""
        # 发布说明或缓存中的外部链接都不能指定下载来源。
        if len(files) == 1:
            item = files[0]
            if (item.get("browser_download_url") == f"{RELEASES}/download/{tag}/{name}"
                    and type(item.get("size")) is int and 0 < item["size"] <= MAX_PACKAGE_SIZE):
                size = item["size"]
                value = item.get("digest")
                if isinstance(value, str) and re.fullmatch("sha256:[0-9a-f]{64}", value):
                    digest = value[7:]
        published = data.get("published_at")
        body = data.get("body")
        return cls(version, published[:32] if isinstance(published, str) else "",
                   body.strip()[:3500] if isinstance(body, str) else "", variant, size, digest)

    @property
    def name(self) -> str:
        return package_name(self.version, self.variant)

    @property
    def url(self) -> str:
        return f"{RELEASES}/tag/v{self.version}"

    @property
    def download_url(self) -> str:
        return f"{RELEASES}/download/v{self.version}/{self.name}" if self.size else ""


class _ReleaseRedirect(HTTPRedirectHandler):
    """元数据只读固定 API。安装包仅接受 GitHub 托管的 HTTPS 下载跳转。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (req.full_url == LATEST_API or target.scheme != "https" or target.hostname not in _ASSET_HOSTS
                or target.username is not None or target.password is not None or target.port not in (None, 443)):
            raise ReleaseError("GitHub 返回了不支持的跳转地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, **headers):
    request = Request(url, headers={"User-Agent": "toolUnRar-update", **headers})
    return build_opener(_ReleaseRedirect()).open(request, timeout=10)


def fetch_latest(etag: str = "") -> tuple[dict | None, str]:
    """返回最新的正式版及缓存标记。304 仅复用已成功验证过的本地记录。"""

    headers = {"Accept": "application/vnd.github+json"}
    if _etag(etag):
        headers["If-None-Match"] = etag
    try:
        with _get(LATEST_API, **headers) as response:
            if response.status != 200:
                raise ReleaseError("GitHub 版本服务暂时不可用")
            raw = response.read(MAX_METADATA_SIZE + 1)
            if len(raw) > MAX_METADATA_SIZE:
                raise ReleaseError("版本信息过大，已停止读取")
            result = json.loads(raw.decode("utf-8"))
            if not isinstance(result, dict):
                raise ReleaseError("GitHub 未提供有效的正式版信息")
            return result, _etag(response.headers.get("ETag"))
    except HTTPError as error:
        with error:
            if error.code == 304 and "If-None-Match" in headers:
                return None, etag
            if error.code == 404:
                raise ReleaseError("暂未找到 GitHub 正式版，可稍后重试") from None
            if error.code in (403, 429):
                raise ReleaseError("GitHub 暂时限制了检查频率，请稍后重试") from None
            raise ReleaseError(f"GitHub 版本服务返回 HTTP {error.code}，请稍后重试") from None
    except (URLError, OSError, http.client.HTTPException):
        raise ReleaseError("暂时连接不到 GitHub，请检查网络或稍后重试") from None
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ReleaseError("无法识别 GitHub 版本信息，请稍后重试") from None


def open_package(release: Release):
    if not release.download_url or not release.sha256:
        raise ReleaseError("此安装包没有可校验的摘要，请前往正式发布页查看")
    return _get(release.download_url, Accept="application/octet-stream")

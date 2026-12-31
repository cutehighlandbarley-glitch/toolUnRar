"""工作台版本检查、限频、忽略版本及更新包管理。"""

from __future__ import annotations

import os
from pathlib import Path
import platform
import sys
import threading
import time

from . import __version__
from .github_releases import EXECUTABLES, RELEASES, Release, ReleaseError, fetch_latest, version_key
from .path_selection import plain_path
from .settings_file import SettingsFile, atomic_json, read_json
from .update_download import DOWNLOAD_DIRECTORY, UpdateDownload, package_directory
from .windows_update import ACTIVE, WindowsInstaller


CHECK_INTERVAL = 24 * 3600
RETRY_INTERVAL = 3600


def distribution(nas_runtime=None) -> str:
    """识别实际运行环境，SSH 原生工作台仍由连接它的客户端同步。"""

    if nas_runtime is not None and getattr(nas_runtime, "native_identity", ""):
        return "native"
    if (nas_runtime is not None and os.environ.get("TOOL_UNRAR_CONTAINER") == "1"
            and platform.machine().lower() in {"x86_64", "amd64"}):
        return "NAS-linux-amd64"
    if getattr(sys, "frozen", False) and os.name == "nt":
        runtime = Path(getattr(sys, "_MEIPASS", "")).name
        desktop = getattr(sys, "_toolunrar_desktop", False) or runtime == "_desktop_runtime"
        return "Windows-x64-Desktop" if desktop else "Windows-x64-Launcher"
    return "source"


def package_variant(variant: str) -> str:
    """目录版沿用 ZIP，单文件启动器只下载对应 EXE。"""

    if variant == "Windows-x64-Launcher" or (
        variant == "Windows-x64-Desktop" and Path(getattr(sys, "_MEIPASS", "")).name != "_desktop_runtime"
    ):
        return variant + "-exe"
    return variant


class SoftwareUpdates:
    """多窗口共用最近一次检查。网络请求不持有配置锁，也不参与解压队列。"""

    def __init__(self, config_path: Path, nas_runtime=None, *, automatic: bool = True):
        self.variant = distribution(nas_runtime)
        self.package_variant = package_variant(self.variant)
        self.installer: WindowsInstaller | None = None
        self.config = SettingsFile(config_path)
        # 复用旧版已认识的界面区段，回退后仍能正常打开同一份配置。
        self.preferences = self.config.section("interface")
        self.cache = self.config.staging / f"release-{self.package_variant}.json"
        self._lock = threading.RLock()
        self._closed = False
        self._checking = False
        self._allowed = automatic and os.environ.get("TOOL_UNRAR_NO_UPDATE_CHECK") != "1"
        self._release: Release | None = None
        self._cache: dict = {}
        self._error = ""
        self._retry_at = 0.0
        self._download = None if nas_runtime is not None else UpdateDownload(self.config.path.parent / DOWNLOAD_DIRECTORY)
        self._restore()

    def _restore(self) -> None:
        try:
            if plain_path(self.cache).stat().st_size > 600_000:
                return
            data = read_json(self.cache)
            now = time.time()
            if not 0 < data["checked"] <= now:
                return
            self._release = Release.parse(data["metadata"], self.package_variant)
            self._cache = data
        except (KeyError, TypeError, OSError, ValueError, RecursionError):
            # 缓存丢失或损坏时按首次启动处理，不影响文件操作。
            return

    def snapshot(self) -> dict:
        with self._lock:
            prefs = self.preferences.read()
            current = self._release
            enabled = prefs.get("auto_check_updates", True) is True
            checked = self._cache.get("checked", 0)
            next_check = max(checked + CHECK_INTERVAL if checked else 0, self._retry_at)
            available = bool(current and version_key(current.version) > version_key(__version__))
            automatic = self._allowed and self.variant != "native"
            state = {
                "current": __version__, "variant": self.variant, "automatic": enabled and automatic,
                "can_enable": automatic, "checking": self._checking, "error": self._error,
                "checked_at": checked, "next_check": next_check, "available": available,
                "due": automatic and enabled and not self._checking and time.time() >= next_check,
                "ignored": available and current.version == prefs.get("ignored_version"),
                "release_url": current.url if current else RELEASES, "latest": current.version if current else "",
                "can_download": self._download is not None,
                "single_exe": self.package_variant in EXECUTABLES,
                "can_install": self.installer is not None,
                "install": self.installer.snapshot() if self.installer else {"status": "idle"},
                "download": self._download.snapshot() if self._download else {"status": "idle"},
            }
            if current:
                state.update(published=current.published, notes=current.notes, name=current.name, size=current.size,
                             sha256=current.sha256, download_url=current.download_url)
            return state

    def check(self, *, automatic: bool = False) -> dict:
        with self._lock:
            state = self.snapshot()
            if self._closed or self._checking or self.variant == "native" or (automatic and not state["due"]):
                return state
            self._checking = True
        try:
            metadata, etag = fetch_latest(self._cache.get("etag", ""))
            if metadata is None:
                metadata = self._cache.get("metadata")
            release = Release.parse(metadata, self.package_variant)
            # 仅缓存本工具需要的公开字段，避免把无关的用户资料与下载统计写到本机。
            item = {"tag_name": "v" + release.version, "draft": False, "prerelease": False,
                    "published_at": release.published, "body": release.notes, "assets": []}
            if release.size:
                item["assets"].append({"name": release.name, "state": "uploaded", "size": release.size,
                                       "digest": "sha256:" + release.sha256,
                                       "browser_download_url": release.download_url})
            with self._lock:
                if not self._closed:
                    self._cache = {"checked": time.time(), "etag": etag, "metadata": item}
                    self._release, self._error, self._retry_at = release, "", 0
                    try:
                        atomic_json(plain_path(self.cache), self._cache)
                    except (OSError, ValueError):
                        # 只读环境仍能使用本次结果，下一次启动重新检查。
                        pass
        except ReleaseError as error:
            with self._lock:
                self._error = str(error)
                self._retry_at = time.time() + RETRY_INTERVAL
        finally:
            with self._lock:
                self._checking = False
        return self.snapshot()

    def configure(self, data: dict) -> dict:
        if not data or set(data) - {"automatic", "ignore"}:
            raise ValueError("更新设置无效")
        with self._lock:
            if "automatic" in data and (type(data["automatic"]) is not bool or not self.snapshot()["can_enable"]):
                raise ValueError("此环境不允许更改自动检查设置")
            if "ignore" in data and data["ignore"] != "":
                if not self.snapshot()["available"] or data["ignore"] != self._release.version:
                    raise ValueError("可用版本已变化，请重新检查")
            with self.preferences.edit() as prefs:
                if "automatic" in data:
                    prefs["auto_check_updates"] = data["automatic"]
                if "ignore" in data:
                    prefs["ignored_version"] = data["ignore"]
            return self.snapshot()

    def action(self, action: str, data: dict) -> dict:
        if action == "check":
            if set(data) - {"automatic"} or type(data.get("automatic", False)) is not bool:
                raise ValueError("检查参数无效")
            return self.check(automatic=data.get("automatic", False))
        if action == "preferences":
            return self.configure(data)
        if self._download is None:
            raise ValueError("请从浏览器下载，NAS 服务不会自行安装或替换镜像")
        with self._lock:
            if action == "cancel-install" and not data and self.installer:
                self.installer.cancel()
                return self.snapshot()
            if self.installer and self.installer.snapshot()["status"] in ACTIVE:
                raise ReleaseError("正在准备安装，请先取消安装")
            if action in {"download", "install"}:
                release = self._release
                if not release or data != {"version": release.version} or not self.snapshot()["available"]:
                    raise ValueError("没有对应的新版本，请重新检查")
                if not release.sha256:
                    raise ValueError("缺少可校验的发布包，请在 GitHub 查看该版本")
                if action == "install":
                    item = self._download.snapshot()
                    path = package_directory(self._download.directory, release) / release.name
                    if not self.installer or self._closed:
                        raise ReleaseError("当前运行环境不支持自动安装")
                    if (item["status"] != "ready" or item["version"] != release.version
                            or Path(item["path"]) != path or not plain_path(path).is_file()):
                        raise ReleaseError("请先下载并校验当前版本的更新包")
                    self.installer.start(release, path)
                else:
                    self._download.start(release)
            elif action == "cancel" and not data:
                self._download.cancel()
            else:
                raise ValueError("未知的版本操作")
            return self.snapshot()

    def download_latest(self, version: str) -> Path:
        """命令行与工作台共用同一下载、校验和取消流程。"""

        self.action("download", {"version": version})
        result = self._download.wait()
        if result["status"] != "ready":
            raise ReleaseError(result["message"])
        return Path(result["path"])

    def ready_directory(self) -> Path:
        if self._download is not None:
            item = self._download.snapshot()
            if item["status"] == "ready" and plain_path(Path(item["path"])).is_file():
                return Path(item['path']).parent
        raise ValueError("更新包尚未下载完成或已移动")

    def close(self) -> None:
        with self._lock:
            self._closed = True
        if self.installer:
            self.installer.cancel()
        if self._download:
            self._download.close()

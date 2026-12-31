"""NAS 常驻入口：独立数据目录、挂载目录浏览和下载完成回调。"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import sys
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, Mapping, Optional, Tuple

from . import __version__
from .backend import SevenZipBackend
from .config import load_settings, save_settings, settings_from_mapping
from .folder_monitor import FolderMonitorRepository, FolderMonitorSettings
from .junk_library import JunkLibrary


@dataclass(frozen=True)
class NasRuntime:
    data_directory: Path
    download_directory: Path
    output_directory: Path
    junk_directory: Path
    download_key: str
    source_prefix: str = "/downloads"
    download_share: str = ""
    extra_scan_directory: Optional[Path] = None
    browse_start: str = ""
    native_identity: str = ""

    def _named_roots(self) -> Tuple[Tuple[Path, str], ...]:
        roots = ((self.download_directory, "下载目录"), (self.output_directory, "解压结果"),
                 (self.junk_directory, "垃圾隔离"))
        if self.extra_scan_directory is not None:
            roots += ((self.extra_scan_directory, self.extra_scan_directory.name),)
        return roots

    @property
    def roots(self) -> Tuple[Path, ...]:
        return tuple(path for path, _ in self._named_roots())

    def map_shared_path(self, value: str) -> str:
        """将配置的 Windows 共享目录映射到下载挂载，保留子目录名称。"""

        text = value.strip()
        if not text.startswith(("\\\\", "//")):
            return value
        shared = PureWindowsPath(text)
        prefix = PureWindowsPath(self.download_share)
        if not self.download_share or (shared != prefix and prefix not in shared.parents):
            raise ValueError("此 Windows 共享路径未配置映射，请通过“浏览添加”选择 NAS 目录")
        parts = shared.parts[len(prefix.parts):]
        if ".." in parts or any(":" in part for part in parts):
            raise ValueError("Windows 共享路径包含无效的子目录")
        target = self.download_directory.joinpath(*parts)
        resolved = target.resolve()
        if resolved != self.download_directory and self.download_directory not in resolved.parents:
            raise ValueError("Windows 共享路径超出 NAS 下载目录")
        return str(target)

    def map_target_paths(self, data: Dict[str, Any]) -> None:
        """在各目录工具解析路径之前，统一转换目标和关闭列表。"""

        if isinstance(data.get("target_paths"), str):
            data["target_paths"] = "\n".join(self.map_shared_path(path) for path in data["target_paths"].splitlines())
        elif "target_paths" not in data and isinstance(data.get("target_path"), str):
            data["target_path"] = "\n".join(self.map_shared_path(path) for path in data["target_path"].splitlines())
        for field in ("target_paths", "disabled_target_paths"):
            if isinstance(data.get(field), list):
                data[field] = [self.map_shared_path(path) if isinstance(path, str) else path for path in data[field]]

    def allowed_path(self, value: str) -> Path:
        """浏览和回调只能访问挂载目录，解析符号链接后再检查范围。"""

        path = Path(self.map_shared_path(value)).expanduser().resolve()
        if not any(path == root or root in path.parents for root in self.roots):
            raise ValueError("路径不在 NAS 已挂载的文件目录内")
        return path

    def map_download_path(self, value: str) -> str:
        """将下载器看到的目录前缀映射到本容器，保持边界匹配。"""

        prefix = self.source_prefix.rstrip("/")
        if value == prefix or value.startswith(prefix + "/"):
            relative = value[len(prefix):].lstrip("/")
            path = (self.download_directory / relative).resolve()
        else:
            path = self.allowed_path(value)
        if not (path == self.download_directory or self.download_directory in path.parents):
            raise ValueError("下载回调路径不在下载挂载目录内")
        return str(path)

    def overview(self) -> Dict[str, Any]:
        return {"enabled": True, "version": __version__, "data_directory": str(self.data_directory),
                "roots": [{"path": str(path), "name": name} for path, name in self._named_roots()],
                "browse_start": self.browse_start,
                "download_hook": {"path": "/api/downloads/completed", "key": self.download_key,
                                  "source_prefix": self.source_prefix},
                "message": "任务在 NAS 常驻运行；浏览器关闭后继续处理，配置和记录保存在数据挂载目录。"}

    def browse(self, value: str = "", kind: str = "directory") -> Dict[str, Any]:
        if not value:
            return {"path": "", "parent": "", "entries": [
                {"name": name, "path": str(path), "is_directory": True}
                for path, name in self._named_roots()]}
        path = self.allowed_path(value)
        if path.is_file():
            path = path.parent
            self.allowed_path(str(path))
        if not path.is_dir():
            raise ValueError("NAS 目录不存在或无法读取")
        entries = []
        truncated = False
        with os.scandir(path) as children:
            for scanned, child in enumerate(children):
                if len(entries) >= 1000 or scanned >= 5000:
                    truncated = True
                    break
                try:
                    target = self.allowed_path(child.path)
                    if child.is_symlink():
                        continue
                    directory = child.is_dir(follow_symlinks=False)
                    if directory or kind != "directory":
                        entries.append({"name": child.name, "path": str(target), "is_directory": directory})
                except (OSError, ValueError):
                    continue
        entries.sort(key=lambda item: (not item["is_directory"], item["name"].casefold()))
        parent = str(path.parent) if path not in self.roots and any(path.parent == root or root in path.parent.parents for root in self.roots) else ""
        return {"path": str(path), "parent": parent, "entries": entries, "truncated": truncated}


def prepare_nas(environment: Mapping[str, str] = os.environ):
    """只初始化新数据目录；已有密码本、数据库和设置均原样保留。"""

    download_share = environment.get("TOOL_UNRAR_DOWNLOAD_SMB_PREFIX", "").strip()
    if download_share:
        prefix = PureWindowsPath(download_share)
        if (not prefix.drive.startswith("\\\\") or not prefix.is_absolute()
                or prefix.drive.startswith(("\\\\?\\", "\\\\.\\")) or ".." in prefix.parts):
            raise ValueError("下载共享前缀必须是 Windows 共享目录，例如 \\\\NAS\\共享\\下载")
    values = [Path(environment.get(key, default)).expanduser().resolve() for key, default in (
        ("TOOL_UNRAR_DATA_DIR", "/config"), ("TOOL_UNRAR_DOWNLOAD_DIR", "/downloads"),
        ("TOOL_UNRAR_OUTPUT_DIR", "/output"), ("TOOL_UNRAR_JUNK_DIR", "/junk"))]
    extra = environment.get("TOOL_UNRAR_EXTRA_SCAN_DIR", "").strip()
    extra_directory = Path(extra).expanduser().resolve() if extra else None
    if extra_directory is not None:
        # 额外目录必须由部署配置挂载，避免把拼错的路径当成一个新目录。
        if not extra_directory.is_dir():
            raise ValueError("额外扫描目录不存在，请检查容器挂载：" + str(extra_directory))
        values.append(extra_directory)
    for path in values:
        if path.parent == path:
            raise ValueError("NAS 挂载目录不能是磁盘根目录")
        path.mkdir(parents=True, exist_ok=True)
        if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            raise ValueError("NAS 目录不可读写，请核对容器用户和共享目录权限：" + str(path))
    for index, first in enumerate(values):
        for second in values[index + 1:]:
            if first == second or first in second.parents or second in first.parents or os.path.samefile(first, second):
                raise ValueError("配置、下载、解压结果、垃圾隔离和额外扫描目录必须使用独立目录")
    data, downloads, output, junk = values[:4]
    native_identity = environment.get("TOOL_UNRAR_NATIVE_WORKSPACE", "")
    key_path = data / "nas_download_key.txt"
    if not key_path.exists():
        try:
            with key_path.open("x", encoding="utf-8") as target:
                target.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
    key = key_path.read_text(encoding="utf-8").strip()
    if len(key) < 32:
        raise ValueError("下载回调密钥文件不完整，请核对 nas_download_key.txt")
    password_file = data / "passwords.txt"
    if not password_file.exists():
        password_file.touch(exist_ok=False)
    config_path = data / "config.json"
    fresh = not config_path.exists()
    if fresh:
        settings = settings_from_mapping({"target_paths": [str(downloads)], "password_file": str(password_file),
            "output_directory": str(output), "overwrite_mode": "rename", "include_extensionless_files": True,
            "workflow_cleanup": True}, data)
        save_settings(settings, config_path)
    else:
        settings = load_settings(config_path)
    if fresh and not native_identity:
        FolderMonitorRepository(data / "folder_monitor.sqlite3").save_settings(
            FolderMonitorSettings(enabled=True, auto_extract=True, interval_seconds=30))
    if fresh:
        JunkLibrary(data / "junk_library.sqlite3", junk).set_quarantine_directory(junk)
    runtime = NasRuntime(data, downloads, output, junk, key,
                         environment.get("TOOL_UNRAR_DOWNLOAD_SOURCE_PREFIX", str(downloads)), download_share,
                         extra_scan_directory=extra_directory,
                         browse_start=environment.get("TOOL_UNRAR_BROWSE_START", "").strip(),
                         native_identity=native_identity)
    return runtime, settings, config_path


def service_host(runtime: NasRuntime, environment: Mapping[str, str] = os.environ) -> str:
    """只有容器内监听所有接口，由宿主机控制发布范围。原生工作台始终只监听本机。"""

    if not runtime.native_identity and environment.get("TOOL_UNRAR_CONTAINER") == "1":
        return "0.0.0.0"
    return "127.0.0.1"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="toolUnRar NAS 常驻服务")
    parser.add_argument("--check", action="store_true", help="只检查挂载目录和解压工具，不启动任务")
    parser.add_argument("--health-check", action="store_true", help="检查当前 NAS 服务是否响应")
    args = parser.parse_args(argv)
    port = int(os.environ.get("TOOL_UNRAR_PORT", "8765"))
    if args.health_check:
        try:
            with urllib.request.urlopen("http://127.0.0.1:{0}/api/health".format(port), timeout=3) as response:
                return 0 if response.status == 200 else 1
        except OSError:
            return 1
    try:
        runtime, settings, config_path = prepare_nas()
        backend = SevenZipBackend.discover(settings.seven_zip_path)
        if args.check:
            print(json.dumps({"passed": True, "version": __version__, "data_directory": str(runtime.data_directory), "seven_zip": str(backend.executable)}, ensure_ascii=False))
            return 0
        from .web_app import create_web_server
        bind_host = service_host(runtime)
        server = create_web_server(settings, config_path, host=bind_host, port=port, nas_runtime=runtime)
        def stop(signum, frame):
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        print(f"NAS 服务已启动，监听 {bind_host}:{port}，数据目录位于 {runtime.data_directory}", flush=True)
        try:
            server.serve_forever(poll_interval=0.2)
        finally:
            server.server_close()
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print("NAS 服务启动失败：" + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

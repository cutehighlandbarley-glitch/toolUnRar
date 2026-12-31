"""用户主动下载时逐块核对 GitHub 安装包，保持当前程序和既有文件不变。"""

from __future__ import annotations

import hashlib
import http.client
import os
from pathlib import Path
import shutil
import tempfile
import threading
from typing import Callable, BinaryIO
from urllib.error import HTTPError

from .file_moves import rename_no_replace
from .github_releases import EXECUTABLES, Release, ReleaseError, open_package, version_key
from .path_selection import plain_path, STAGE_PREFIX


DOWNLOAD_DIRECTORY = "toolUnRar-updates"
_BLOCK = 512 * 1024


def _transfer(source: BinaryIO, target: BinaryIO | None, release: Release,
              cancel: threading.Event, on_progress: Callable[[int], None]) -> None:
    """同名文件只读复核，下载文件边写边核验，长度与摘要必须全部一致。"""

    digest = hashlib.sha256()
    total = 0
    while not cancel.is_set():
        block = source.read(min(_BLOCK, release.size - total + 1))
        if not block:
            break
        total += len(block)
        if total > release.size:
            raise ReleaseError("文件超过发布大小，未保存更新包")
        digest.update(block)
        if target is not None:
            target.write(block)
        on_progress(total)
    if cancel.is_set():
        raise InterruptedError("下载已取消")
    if total != release.size or digest.hexdigest() != release.sha256:
        if target is None:
            raise ReleaseError("同名文件与发布包不同，请先移走原文件再重试")
        raise ReleaseError("更新包大小或 SHA-256 不匹配，未保留下载内容")


def package_directory(directory: Path, release: Release) -> Path:
    # 不同版本的单文件版同名，必须分开保存，避免覆盖旧包。
    if release.variant in EXECUTABLES:
        version_key(release.version)
        return directory / ("v" + release.version)
    return directory


def download_package(directory: Path, release: Release, cancel: threading.Event,
                     progress: Callable[[int], None]) -> Path:
    if not release.sha256 or not release.size:
        raise ReleaseError("缺少文件大小或 SHA-256，无法校验更新包")
    directory = package_directory(directory, release)
    destination = plain_path(directory / release.name)
    directory.mkdir(parents=True, exist_ok=True)
    plain_path(directory)
    if os.path.lexists(destination):
        if not destination.is_file() or destination.stat().st_size != release.size:
            raise ReleaseError("更新目录里已有其他同名项目，请先移走再重试")
        with destination.open("rb") as existing:
            _transfer(existing, None, release, cancel, progress)
        return destination
    if shutil.disk_usage(directory).free < release.size:
        raise ReleaseError("下载目录空间不足，请释放空间后重试")
    if cancel.is_set():
        raise InterruptedError("下载已取消")
    with tempfile.TemporaryDirectory(prefix=STAGE_PREFIX, dir=directory) as temporary:
        stage = Path(temporary) / "package.part"
        with open_package(release) as response:
            length = response.headers.get("Content-Length")
            if response.status != 200 or (length is not None and length != str(release.size)):
                raise ReleaseError("GitHub 返回的文件大小或状态异常，未保存更新包")
            with stage.open("xb") as output:
                _transfer(response, output, release, cancel, progress)
                output.flush()
                os.fsync(output.fileno())
        if cancel.is_set():
            raise InterruptedError("下载已取消")
        plain_path(destination)
        try:
            rename_no_replace(stage, destination)
        except NotImplementedError:
            os.link(stage, destination)
    return destination


class UpdateDownload:
    """每个工作台只允许一个下载，与文件处理队列独立，退出可取消。"""

    def __init__(self, directory: Path):
        self.directory = directory
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._state = {"status": "idle"}

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)

    def start(self, release: Release) -> None:
        with self._lock:
            if self._closed:
                raise ReleaseError("工作台正在退出")
            if self._state["status"] == "running":
                return
            self._cancel.clear()
            self._state = {"status": "running", "name": release.name, "version": release.version,
                           "size": release.size, "received": 0, "message": "正在下载并核验"}
            self._thread = threading.Thread(target=self._run, args=(release,), name="下载更新包", daemon=True)
            self._thread.start()

    def _update(self, **changes) -> None:
        with self._lock:
            self._state.update(changes)

    def _run(self, release: Release) -> None:
        try:
            path = download_package(self.directory, release, self._cancel, lambda size: self._update(received=size))
        except InterruptedError:
            self._update(status="cancelled", message="已取消下载")
        except ReleaseError as error:
            self._update(status="failed", message=str(error))
        except HTTPError as error:
            error.close()
            self._update(status="failed", message=f"下载失败，GitHub 返回 HTTP {error.code}")
        except (OSError, http.client.HTTPException, ValueError):
            self._update(status="failed", message="下载失败，请检查网络、磁盘空间和目录写入权限")
        else:
            self._update(status="ready", path=str(path), message="下载完成，SHA-256 已核验")

    def wait(self) -> dict:
        if self._thread is not None:
            self._thread.join()
        return self.snapshot()

    def cancel(self) -> None:
        self._cancel.set()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            worker = self._thread
            self._cancel.set()
        if worker is not None:
            worker.join(timeout=12)

"""Windows 工作台的升级交接。下载和试运行不中断工作，仅在空闲时重启。"""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Callable

from . import __version__
from .github_releases import Release, ReleaseError
from .path_selection import plain_path
from .settings_file import read_json
from .update_download import DOWNLOAD_DIRECTORY


HELPER = "toolUnRar-Update.exe"
ACTIVE = {"testing", "waiting", "restarting"}


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with plain_path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(512 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _copy_helper(store: Path, bundled: Path) -> Path:
    """把当前版本自带的助手复制到独立位置，不调用下载目录里来源不明的程序。"""

    store = plain_path(store)
    store.mkdir(exist_ok=True)
    digest = _digest(bundled)
    dest = plain_path(store / f"helper-{__version__}-{digest[:16]}.exe")
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=store) as folder:
            temporary = Path(folder) / HELPER
            shutil.copyfile(bundled, temporary)
            temporary.rename(dest)
    if _digest(dest) != digest:
        raise ReleaseError("更新助手与内置版本不一致，已停止安装")
    return dest


def last_result(store: Path) -> str:
    try:
        path = plain_path(store / "install-result.json")
        if path.stat().st_size > 8192:
            return ""
        data = read_json(path)
        if data.get("program") != Path(sys.executable).name:
            return ""
        if data.get("failed") and data.get("previous") == __version__:
            return "上次安装未完成，当前仍在使用原版。请检查程序目录权限和剩余空间。"
        if data.get("version") == __version__ and not data.get("failed"):
            return f"已从 v{data['previous']} 更新。旧版备份位于 {data['backup']}"
    except (OSError, ValueError, KeyError, AttributeError, RecursionError):
        pass
    return ""


@contextmanager
def start_helper(release: Release, package: Path):
    store = Path(sys.executable).parent / DOWNLOAD_DIRECTORY
    helper = _copy_helper(store, Path(sys._MEIPASS) / HELPER)
    request = {"pid": os.getpid(), "version": release.version, "variant": release.variant,
               "package": str(plain_path(package)), "args": sys.argv[1:], "cwd": os.getcwd(),
               "console": bool(ctypes.windll.kernel32.GetConsoleWindow())}
    payload = json.dumps(request, ensure_ascii=True).encode("ascii") + b"\n"
    if len(payload) > 65535:
        raise ReleaseError("程序启动参数过长，请手动更新")
    process = subprocess.Popen(
        [str(helper)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        cwd=store, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    handed_over = False

    def commit():
        nonlocal handed_over
        process.stdin.write(b"INSTALL\n")
        process.stdin.flush()
        handed_over = True

    try:
        process.stdin.write(payload)
        process.stdin.flush()
        line = process.stdout.readline(4096).strip()
        if line != b"READY":
            if line.startswith(b"{"):
                raise ReleaseError(json.loads(line)["error"])
            raise ReleaseError("更新助手未就绪，当前版本保持不变")
        yield commit
    finally:
        # 关闭输入管道即放弃尚未提交的更新。交接成功后由助手等待本进程退出。
        process.stdout.close()
        process.stdin.close()
        if not handed_over:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


class WindowsInstaller:
    """同一进程共享一次安装意图，等待期间允许随时取消。"""

    def __init__(self, reserve: Callable[[], bool], release: Callable[[], None], stop: Callable[[], None]):
        self._reserve = reserve
        self._release = release
        self._stop = stop
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._state = {"status": "idle", "message": last_result(Path(sys.executable).parent / DOWNLOAD_DIRECTORY)}

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)

    def start(self, release: Release, package: Path) -> None:
        with self._lock:
            if self._state["status"] in ACTIVE:
                raise ReleaseError("更新已在准备中")
            self._cancel.clear()
            self._state = {"status": "testing", "message": "正在复核 GitHub 摘要并试运行新版…"}
            threading.Thread(target=self._run, args=(release, package), daemon=True, name="准备版本更新").start()

    def cancel(self) -> None:
        with self._lock:
            if self._state["status"] in {"testing", "waiting"}:
                self._cancel.set()
                self._state["message"] = "正在取消，保留已下载的文件…"

    def _run(self, release: Release, package: Path) -> None:
        reserved = False
        try:
            with start_helper(release, package) as commit:
                while not self._cancel.is_set():
                    if self._reserve():
                        reserved = True
                        with self._lock:
                            if self._cancel.is_set():
                                break
                            commit()
                            self._state = {"status": "restarting", "message": "正在重启更新，请稍候…"}
                        self._stop()
                        return
                    with self._lock:
                        self._state = {"status": "waiting", "message": "正在等待任务完成，工作台空闲后自动重启更新。"}
                    self._cancel.wait(1)
            message = "已取消安装，当前版本保持不变"
        except Exception as error:
            message = str(error) if isinstance(error, ReleaseError) else "无法准备安装，请检查程序目录权限和剩余空间"
        if reserved:
            self._release()
        with self._lock:
            cancelled = self._cancel.is_set()
            self._state = {"status": "cancelled" if cancelled else "failed",
                           "message": "已取消安装，当前版本保持不变" if cancelled else message}

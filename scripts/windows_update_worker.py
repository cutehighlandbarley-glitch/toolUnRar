"""仅随 Windows 程序分发的独立更新进程。校验、试运行、等待旧程序退出后再替换。"""

from __future__ import annotations

import ctypes
from contextlib import contextmanager
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

from tool_unrar import __version__
from tool_unrar.github_releases import EXECUTABLES, Release, ReleaseError, fetch_latest, version_key
from tool_unrar.path_selection import STAGE_PREFIX, plain_path
from tool_unrar.settings_file import atomic_json
from tool_unrar.update_download import DOWNLOAD_DIRECTORY


RUNTIME = "_desktop_runtime"
PROGRAM = "toolUnRar-Desktop.exe"
MAX_EXPANDED = 2 * 1024 ** 3


def latest_release(variant: str, expected: str) -> Release:
    """重新从固定仓库取得摘要，安装时不采信页面、本地缓存或用户传入的哈希。"""

    if variant not in (*EXECUTABLES, "Windows-x64-Desktop") or version_key(expected) <= version_key(__version__):
        raise ValueError("版本或平台不符合要求")
    metadata, _ = fetch_latest()
    release = Release.parse(metadata, variant)
    if release.version != expected or not release.sha256 or not release.size:
        raise ValueError("正式版已变化，请重新检查更新")
    return release


def extract_runtime(stream, target: Path, release: Release) -> None:
    """便携包只接受程序和专属运行库，不写入任何用户文件。"""

    prefix = Path(release.name).stem + "/"
    with zipfile.ZipFile(stream) as archive:
        members = archive.infolist()
        if len(members) > 16000 or sum(item.file_size for item in members) > MAX_EXPANDED:
            raise ValueError("运行库体积异常")
        for item in members:
            path = item.filename
            if not path.startswith(prefix) or "\\" in path or ":" in path or stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError("安装包路径异常")
            parts = path[len(prefix):].split("/")
            if any(not part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved() for part in parts):
                raise ValueError("安装包路径无效")
            if parts[0] == "第三方许可" or parts in (["LICENSE.txt"], ["使用说明.md"]):
                continue
            if parts != [PROGRAM] and not (parts[0] == RUNTIME and len(parts) > 1):
                raise ValueError("安装包包含未知文件")
            dest = target.joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source, dest.open("xb") as output:
                shutil.copyfileobj(source, output, 512 * 1024)
        for name in (PROGRAM, RUNTIME + "/7z.exe", RUNTIME + "/toolUnRar-Update.exe",
                     RUNTIME + "/workspace_sources/tool_unrar/__init__.py"):
            if not (target / name).is_file():
                raise ValueError("安装包缺少运行文件")


def stage_package(package: Path, release: Release, staging: Path) -> Path:
    """将已验证的同一份字节用于试运行和安装，防止下载文件在核验后被替换。"""

    package = plain_path(package)
    if package.name != release.name or not package.is_file() or package.stat().st_size != release.size:
        raise ValueError("下载文件大小与发行版不符")
    single = release.variant in EXECUTABLES
    payload = staging / (release.name if single else "package.zip")
    digest = hashlib.sha256()
    with package.open("rb") as source, payload.open("xb") as output:
        for block in iter(lambda: source.read(512 * 1024), b""):
            if output.tell() + len(block) > release.size:
                raise ValueError("文件大小已变化")
            digest.update(block)
            output.write(block)
        output.flush()
        os.fsync(output.fileno())
    if digest.hexdigest() != release.sha256:
        raise ValueError("更新文件摘要校验失败")
    if single:
        return payload
    with payload.open("rb") as stream:
        extract_runtime(stream, staging, release)
    payload.unlink()
    return staging / PROGRAM


def staged_digest(root: Path) -> bytes:
    """等待任务完成可能跨越数小时，交接后再核对试运行过的文件和相对路径。"""

    tree = hashlib.sha256()
    for item in sorted(root.rglob("*")):
        if plain_path(item).is_dir():
            continue
        relative = item.relative_to(root).as_posix().encode("utf-8")
        tree.update(len(relative).to_bytes(4, "big"))
        tree.update(relative)
        content = hashlib.sha256()
        with item.open("rb") as source:
            for block in iter(lambda: source.read(512 * 1024), b""):
                content.update(block)
        tree.update(content.digest())
    return tree.digest()


def clean_env() -> dict[str, str]:
    # 新旧进程不能共享 PyInstaller 的解包目录，旧进程退出后其中的文件会失效。
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def smoke_test(binary: Path, release: Release) -> None:
    """在独立数据目录试运行新程序，实际配置与密码本保持不动。"""

    with tempfile.TemporaryDirectory(prefix="toolUnRar-check-") as work:
        args = [str(binary), "--self-test"]
        desktop = "Desktop" in release.variant
        if desktop:
            args.extend(["--data-dir", work])
        result = subprocess.run(args, cwd=work, env=clean_env(), stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=150, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError("新版程序自检失败")
        if desktop:
            report = json.loads((Path(work) / "desktop-check.json").read_text(encoding="utf-8"))
            if not report.get("passed") or not report.get("extraction_test"):
                raise ValueError("新版桌面自检失败")


def replace_retry(source: Path, target: Path) -> None:
    """单文件启动器的外层进程可能比窗口稍晚释放 EXE。"""

    until = time.monotonic() + 30
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() >= until:
                raise
            time.sleep(0.2)


def install(staged: Path, current: Path, backup: Path, relaunch) -> None:
    """在同一个卷切换，启动失败则恢复原件。备份独立于暂存目录，不随清理移除。"""

    current = plain_path(current)
    runtime = current.parent / RUNTIME
    incoming = staged.parent / RUNTIME
    directory_mode = incoming.is_dir()
    if directory_mode and not plain_path(runtime / "7z.exe").is_file():
        raise ValueError("原运行库无法识别")
    previous = backup / current.name
    with current.open("rb") as source, previous.open("xb") as copy:
        shutil.copyfileobj(source, copy, 512 * 1024)
        copy.flush()
        os.fsync(copy.fileno())
    moved = runtime_switched = binary_switched = False
    try:
        if directory_mode:
            replace_retry(runtime, backup / RUNTIME)
            moved = True
            replace_retry(incoming, runtime)
            runtime_switched = True
        replace_retry(staged, current)
        binary_switched = True
        relaunch()
    except BaseException:
        if binary_switched:
            replace_retry(previous, current)
        if runtime_switched:
            replace_retry(runtime, incoming)
        if moved:
            replace_retry(backup / RUNTIME, runtime)
        raise


@contextmanager
def running_program(pid: int, home: Path):
    """通过系统句柄取得当前程序路径，不接受来自网页的安装目录或程序名。"""

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD)]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    parent = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)
    if not parent:
        raise ValueError("无法确认正在运行的程序")
    try:
        text = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(text))
        if not kernel.QueryFullProcessImageNameW(parent, 0, text, ctypes.byref(size)):
            raise ValueError("无法读取程序位置")
        current = plain_path(Path(text.value))
        if current.parent != home or current.suffix.lower() != ".exe":
            raise ValueError("程序目录已变化")
        yield current, lambda: kernel.WaitForSingleObject(parent, 90000) == 0
    finally:
        kernel.CloseHandle(parent)


def main() -> int:
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return 2
    store = plain_path(Path(sys.executable)).parent
    if store.name != DOWNLOAD_DIRECTORY:
        return 2
    # 子进程必须自行加载自己的依赖，不能继承更新助手临时目录下的动态库。
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        request = json.loads(sys.stdin.buffer.readline(65536))
        with running_program(request["pid"], store.parent) as (program, exited):
            release = latest_release(request["variant"], request["version"])
            previous = program.stat()
            with tempfile.TemporaryDirectory(dir=store, prefix=STAGE_PREFIX) as folder:
                staged = stage_package(Path(request["package"]), release, Path(folder))
                fingerprint = staged_digest(staged.parent)
                smoke_test(staged, release)
                if shutil.disk_usage(store).free < previous.st_size:
                    raise ValueError("程序目录不足以备份旧版，请释放空间后重试")
                # 只有工作台取得空闲锁并明确交接，才可在原进程完全退出后切换文件。
                print("READY", flush=True)
                if sys.stdin.buffer.readline(24).strip() != b"INSTALL" or not exited():
                    return 1
                actual = program.stat()
                if (not os.path.samestat(previous, actual) or actual.st_mtime_ns != previous.st_mtime_ns
                        or actual.st_size != previous.st_size):
                    raise ValueError("旧程序在等待过程中已发生变化")
                def restart():
                    flags = 0
                    if release.variant == "Windows-x64-Launcher-exe":
                        flags = subprocess.CREATE_NEW_CONSOLE if request["console"] else subprocess.CREATE_NO_WINDOW
                    cwd = request["cwd"] if os.path.isdir(request["cwd"]) else str(program.parent)
                    subprocess.Popen([str(program), *request["args"]], cwd=cwd, env=clean_env(),
                                     close_fds=True, creationflags=flags)

                report = store / "install-result.json"
                status = {"program": program.name, "version": release.version, "previous": __version__}
                try:
                    if staged_digest(staged.parent) != fingerprint:
                        raise ValueError("试运行后的程序文件发生变化，已取消安装")
                    backup = Path(tempfile.mkdtemp(prefix=f"backup-{__version__}-", dir=store))
                    status["backup"] = str(backup)
                    atomic_json(report, status)
                    install(staged, program, backup, restart)
                except Exception:
                    # 写入报告或创建备份失败时也要尽量重新打开原版工作台。
                    try:
                        atomic_json(report, {**status, "failed": True})
                    except OSError:
                        pass
                    if program.is_file():
                        restart()
                    raise
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        reason = str(exc) if isinstance(exc, ReleaseError) or type(exc) is ValueError else "无法准备更新，请检查文件及权限"
        print(json.dumps({"error": reason}, ensure_ascii=True), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

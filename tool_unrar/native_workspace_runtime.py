"""由 SSH 在 Linux 上执行的原生工作台安装与启动入口，仅用标准库。"""

import argparse
import errno
import fcntl
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath


def result(**values):
    print(json.dumps(values, ensure_ascii=False), flush=True)


def request(port, path, token=""):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    headers = {"X-Tool-UnRar-Native": token} if token else {}
    message = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"{}" if token else None, headers=headers)
    try:
        with client.open(message, timeout=3) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 409:
            return {"busy": True}
        raise ValueError("原生工作台拒绝了服务请求") from error
    except urllib.error.URLError as error:
        if isinstance(error.reason, OSError) and error.reason.errno == errno.ECONNREFUSED:
            return None
        raise ValueError("无法读取原生工作台状态") from error


def version_parts(version):
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("工作台版本号无效")
    return tuple(int(part) for part in version.split("."))


def private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    status = path.lstat()
    if stat.S_ISDIR(status.st_mode) and status.st_uid == os.getuid() and (status.st_mode & 0o022):
        try:
            os.chmod(path, 0o700)
            status = path.lstat()
        except OSError:
            pass
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o022:
        raise ValueError(f"原生工作台目录需要由 SSH 用户管理：{path}")
    return path


@contextmanager
def workspace_lock(root):
    descriptor = os.open(root / "update.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a+b") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("另一会话正在更新原生工作台，请稍后重连") from error
        yield


def _discover_nas_user_dirs():
    uid = str(os.getuid())
    found = []
    try:
        for entry in sorted(Path("/").iterdir(), key=lambda item: item.name):
            if not entry.name.startswith("vol") or not entry.is_dir():
                continue
            candidate = entry / uid
            if candidate.is_dir() and os.access(candidate, os.R_OK | os.W_OK | os.X_OK):
                found.append(candidate.resolve())
    except OSError:
        pass
    return found


def auto_discover_root(download_hint=""):
    home = Path.home()
    hint_path = None
    if download_hint and download_hint != "~":
        try:
            candidate = Path(download_hint).expanduser()
            if candidate.is_absolute() and candidate.is_dir():
                hint_path = candidate.resolve()
        except OSError:
            pass
    if home.is_dir() and os.access(home, os.R_OK | os.W_OK | os.X_OK):
        home_root = (home / ".toolunrar-workspace").resolve()
        if hint_path is None or not (hint_path == home_root or hint_path in home_root.parents or home_root in hint_path.parents):
            return home_root
    uid = os.getuid()
    for base in (Path("/var/tmp"), Path("/tmp")):
        if base.is_dir() and os.access(base, os.R_OK | os.W_OK | os.X_OK):
            return (base / f"toolunrar-workspace-{uid}").resolve()
    raise ValueError("远端未找到当前 SSH 用户可写的工作台目录，请在主机设置中手动指定原生工作台目录")


def configured_roots(root, download):
    data = private_directory(root / "data")
    output = private_directory(root / "output")
    junk = private_directory(root / "junk")
    candidates = []
    if download and download != "~":
        candidates.append(Path(download).expanduser())
    candidates.extend(_discover_nas_user_dirs())
    home = Path.home()
    if home.is_dir():
        candidates.append(home)
    downloads = None
    for candidate in candidates:
        try:
            if not candidate.is_absolute() or not candidate.is_dir():
                continue
            resolved = candidate.resolve()
            if resolved == root or resolved in root.parents or root in resolved.parents:
                continue
            if os.access(resolved, os.R_OK | os.W_OK | os.X_OK):
                downloads = resolved
                break
        except OSError:
            continue
    if downloads is None:
        downloads = private_directory(root / "downloads")
    return data, downloads, output, junk


def verify_instance(info, identity):
    if not isinstance(info, dict) or info.get("native_workspace") != identity or info.get("status") != "ok":
        raise ValueError("该端口已由其他工作台占用，请为原生工作台选择独立端口")
    return info


def ready_reply(root, version, **values):
    result(ready=True, version=version, rpc_path=str(root / "rpc.py"), **values)


def wait_for_change(port, identity, *, stopped=False):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            info = request(port, "/api/health")
        except (ConnectionResetError, http.client.RemoteDisconnected, TimeoutError):
            # 关闭监听的瞬间可能仍接收连接，却来不及返回完整响应。
            time.sleep(0.2)
            continue
        if stopped and info is None:
            return None
        if not stopped and info is not None:
            return verify_instance(info, identity)
        time.sleep(0.2)
    if stopped:
        raise ValueError("原生旧版尚未退出，更新已暂缓")
    raise ValueError("原生工作台启动超时，请检查原生工作台目录中的 workspace.log")


def unpack(releases, archive, checksum, version):
    if not re.fullmatch(r"[0-9a-f]{64}", checksum) or archive.parent != releases.parent / "incoming":
        raise ValueError("原生工作台更新包路径无效")
    with archive.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != checksum:
            raise ValueError("原生工作台更新包校验失败")
    destination = releases / f"{version}-{checksum[:16]}"
    if destination.is_dir():
        return destination
    with tempfile.TemporaryDirectory(dir=releases, prefix=".prepare-") as staging, zipfile.ZipFile(archive) as package:
        extracted = Path(staging) / "release"
        extracted.mkdir()
        if sum(item.file_size for item in package.infolist()) > 64 * 1024 * 1024:
            raise ValueError("原生工作台更新包大小无效")
        for item in package.infolist():
            path = PurePosixPath(item.filename)
            if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] not in ("tool_unrar", "7zzs", "wheels"):
                raise ValueError("原生工作台更新包文件名无效")
            package.extract(item, extracted)
        backend = extracted / "7zzs"
        if backend.is_file():
            backend.chmod(0o700)
        if not (extracted / "tool_unrar" / "web" / "index.html").is_file():
            raise ValueError("原生工作台更新包缺少网页资源")
        extracted.rename(destination)
    return destination


def wheel_tag():
    arch = platform.machine()
    libc, version = platform.libc_ver()
    if (arch == "x86_64" and sys.version_info[:2] == (3, 11)
        and platform.python_implementation() == "CPython" and libc == "glibc"
        and tuple(map(int, version.split(".")[:2])) >= (2, 28)):
        return "cp311-x86_64"
    return ""


def package_id(wheels):
    return hashlib.sha256("\n".join(wheel.name for wheel in wheels).encode()).hexdigest()[:16]


def needs_package_retry(root, state):
    """上次只启动了基础服务时，允许同版本的下次空闲连接补装组件。"""
    release = state.get("release", "")
    if not release or Path(release).name != release or not wheel_tag():
        return False
    wheels = sorted((root / "releases" / release / "wheels").glob("*.whl"))
    if not wheels:
        return False
    identifier = package_id(wheels)
    return (state.get("optional_packages") != identifier
            or not (root / f"python-{wheel_tag()}" / identifier).is_dir())


def prepare_optional_packages(root, release, previous, env):
    tag = wheel_tag()
    if not tag:
        return ""
    wheels = sorted((release / "wheels").glob("*.whl"))
    parent = private_directory(root / f"python-{tag}")
    prior = parent / previous if re.fullmatch(r"[a-f0-9]{16}", previous) else None
    if prior and not prior.is_dir():
        prior = None
    directory = prior
    if wheels:
        identifier = package_id(wheels)
        target = parent / identifier
        if not target.is_dir():
            try:
                with tempfile.TemporaryDirectory(dir=parent, prefix=".prepare-") as stage:
                    prepared = Path(stage) / "packages"
                    completed = subprocess.run(
                        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                         "--no-index", "--no-deps", "--no-compile", "--no-cache-dir",
                         "--target", str(prepared), *map(str, wheels)],
                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=75,
                    )
                    if completed.returncode == 0:
                        prepared.rename(target)
            except (OSError, subprocess.SubprocessError):
                # 解码与文字识别组件均为可选项，失败时保留上一套可用组件。
                pass
        if target.is_dir():
            directory = target
    if directory:
        env["PYTHONPATH"] = str(directory)
        return directory.name
    return ""


def start_release(release, port, identity, env, log):
    with log.open("ab") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "tool_unrar.nas"], cwd=release, env=env,
            stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True,
        )
    try:
        return wait_for_change(port, identity)
    except Exception:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        raise


def main():
    if sys.version_info < (3, 10):
        raise ValueError("远端原生工作台需要 Python 3.10 或更新版本")
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("probe", "apply"))
    parser.add_argument("root")
    parser.add_argument("downloads")
    parser.add_argument("port", type=int)
    parser.add_argument("version")
    parser.add_argument("archive", nargs="?")
    parser.add_argument("checksum", nargs="?")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        raise ValueError("原生工作台端口应在 1024 和 65535 之间")
    local_version = version_parts(args.version)
    if args.root == "auto":
        root = auto_discover_root(args.downloads)
    else:
        root = Path(args.root).expanduser()
        if not root.is_absolute() or root == root.parent or not root.parent.is_dir():
            raise ValueError("请在 SSH 主机设置中指定有效的原生工作台绝对路径，其上级目录需要已存在")
    root = private_directory(root.resolve())
    identity = hashlib.sha256(os.fsencode(root)).hexdigest()
    releases = private_directory(root / "releases")
    incoming = private_directory(root / "incoming")
    with workspace_lock(root):
        data, downloads, output, junk = configured_roots(root, args.downloads)
        state_path = root / "current.json"
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        if state.get("port", args.port) != args.port:
            raise ValueError(f"此原生工作台已绑定端口 {state['port']}，请使用原端口或选择其他原生目录")
        live = request(args.port, "/api/health")
        if live is not None:
            verify_instance(live, identity)
            remote_version = version_parts(live["version"])
            if (remote_version > local_version or (
                remote_version == local_version and not needs_package_retry(root, state)
            )) and (root / "rpc.py").is_file():
                ready_reply(root, live["version"])
                return
        if args.action == "probe":
            result(ready=False, architecture=platform.machine(), wheel_tag=wheel_tag(), incoming=str(incoming))
            return

        archive = Path(args.archive)
        release = unpack(releases, archive, args.checksum, args.version)
        archive.unlink()
        token_file = root / "control.key"
        try:
            token = token_file.read_text(encoding="ascii")
        except FileNotFoundError:
            import secrets
            token = secrets.token_hex(32)
            descriptor = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "w", encoding="ascii") as target:
                target.write(token)
        env = {key: value for key, value in os.environ.items() if not key.startswith("TOOL_UNRAR_")}
        optional_packages = prepare_optional_packages(root, release, state.get("optional_packages", ""), env)
        if live and version_parts(live["version"]) == local_version:
            wheels = sorted((release / "wheels").glob("*.whl"))
            if not wheels or optional_packages != package_id(wheels):
                # 同版本补装失败时继续使用现有服务，避免无效重启。
                ready_reply(root, live["version"])
                return
        env.update(TOOL_UNRAR_NATIVE_WORKSPACE=identity, TOOL_UNRAR_NATIVE_CONTROL=token,
                   TOOL_UNRAR_BIND_HOST="127.0.0.1", TOOL_UNRAR_PORT=str(args.port),
                   TOOL_UNRAR_DATA_DIR=str(data), TOOL_UNRAR_DOWNLOAD_DIR=str(downloads),
                   TOOL_UNRAR_DOWNLOAD_SOURCE_PREFIX=str(downloads), TOOL_UNRAR_OUTPUT_DIR=str(output),
                   TOOL_UNRAR_JUNK_DIR=str(junk), TOOL_UNRAR_BROWSE_START=str(downloads))
        preflight = subprocess.run([sys.executable, "-c",
            "import sys,tool_unrar.web_app; from tool_unrar.backend import SevenZipBackend; assert tool_unrar.__version__ == sys.argv[1]; SevenZipBackend.discover()", args.version],
            cwd=release, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10, text=True)
        if preflight.returncode:
            raise ValueError("远端 Python 或 7-Zip 检查失败：" + preflight.stderr.strip().splitlines()[-1])

        if live is not None:
            response = request(args.port, "/api/native-workspace/upgrade", token)
            if response and response.get("busy"):
                ready_reply(root, live["version"], deferred=True)
                return
            if response is not None and response.get("stopping") is not True:
                raise ValueError("原生工作台暂不能更新")
            wait_for_change(args.port, identity, stopped=True)
        log = root / "workspace.log"
        try:
            ready = start_release(release, args.port, identity, env, log)
            if ready["version"] != args.version:
                raise ValueError("原生工作台实际版本与更新包不符")
        except (OSError, ValueError, subprocess.SubprocessError):
            previous = state.get("release", "")
            if previous and Path(previous).name == previous and (releases / previous).is_dir() and previous != release.name:
                start_release(releases / previous, args.port, identity, env, log)
                ready_reply(root, state["version"], rollback=True)
                return
            raise
        next_state = state_path.with_suffix(".tmp")
        next_state.write_text(json.dumps({"release": release.name, "version": args.version, "port": args.port,
                                          "optional_packages": optional_packages}), encoding="utf-8")
        next_state.replace(state_path)
        rpc = root / "rpc.py"
        temporary_rpc = root / "rpc.tmp"
        shutil.copyfile(release / "tool_unrar" / "native_workspace_rpc.py", temporary_rpc)
        temporary_rpc.replace(rpc)
        ready_reply(root, args.version)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        result(error=str(error))
        raise SystemExit(1)

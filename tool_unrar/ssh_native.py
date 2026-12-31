"""通过已认证 SSH 连接启用原生工作台，更新包只包含程序资源。"""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import shlex
import sys
import tempfile
import uuid
import zipfile
from functools import lru_cache
from pathlib import Path

from . import __version__
from .progress import report_progress
from .remote import ParamikoConnection, RemoteError, RemoteHost, local_tool_binary


def source_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "workspace_sources" / "tool_unrar"
    return Path(__file__).resolve().parent


@lru_cache(maxsize=4)
def workspace_bundle(include_tool: bool, wheel_tag: str = "") -> bytes:
    source = source_directory()
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        if not (source / "web" / "index.html").is_file():
            raise RemoteError("安装包缺少原生工作台程序资源")
        for path in sorted((*source.glob("*.py"), *(source / "web").iterdir())):
            if path.is_file() and path.suffix in {".py", ".html", ".js", ".css", ".png", ".svg", ".ico"}:
                bundle.writestr("tool_unrar/" + path.relative_to(source).as_posix(), path.read_bytes())
        for license_name in ("7-Zip.md", "7-Zip-linux.txt", "7-Zip-windows.txt", "LGPL-2.1.txt"):
            notice = source / "licenses" / license_name
            if notice.is_file():
                bundle.writestr("tool_unrar/licenses/" + license_name, notice.read_bytes())
        if include_tool:
            executable = local_tool_binary()
            if executable and executable.is_file():
                bundle.writestr("7zzs", executable.read_bytes())
        if wheel_tag == "cp311-x86_64":
            wheels = (Path(sys._MEIPASS) / "workspace_wheels" if getattr(sys, "frozen", False)
                      else source.parent / "build" / "native-python311-wheels")
            for wheel in sorted((*wheels.glob("*-cp311-cp311-*x86_64*.whl"),
                                 *wheels.glob("av-*-cp311-abi3-*x86_64.whl"))):
                bundle.writestr(f"wheels/{wheel.name}", wheel.read_bytes())
            for name in ("chi_sim.traineddata", "eng.traineddata"):
                if (wheels / name).is_file():
                    bundle.writestr(f"wheels/{name}", (wheels / name).read_bytes())
    return content.getvalue()


def ensure_native_workspace(connection: ParamikoConnection, host: RemoteHost, port: int) -> dict:
    script_path = source_directory() / "native_workspace_runtime.py"
    try:
        script = script_path.read_bytes()
    except OSError as error:
        raise RemoteError("安装包缺少原生工作台启动程序") from error
    arguments = [host.workspace_native_root or "auto", host.default_path, str(port), __version__]

    def run(action, *extra):
        command = shlex.join(["python3", "-", action, *arguments, *extra])
        execution = connection.run(command, timeout=130 if action == "apply" else 10, stdin=script)
        try:
            reply = json.loads(execution.stdout)
        except ValueError as error:
            detail = execution.stderr.splitlines()[-1:] or ["无响应"]
            raise RemoteError(f"远端原生工作台无法运行，请检查 Linux Python 版本：{detail[0]}") from error
        if execution.exit_code or not isinstance(reply, dict) or reply.get("error"):
            message = reply.get("error", "远端原生工作台启动失败") if isinstance(reply, dict) else "远端响应无效"
            raise RemoteError(str(message))
        return reply

    report_progress("正在检查远端原生服务和更新目录")
    status = run("probe")
    if status.get("ready"):
        return status
    staging = status.get("incoming", "")
    if not isinstance(staging, str) or not staging.startswith("/") or not staging.endswith("/incoming"):
        raise RemoteError("远端更新目录无效")
    contents = workspace_bundle(status.get("architecture") in ("x86_64", "amd64"), status.get("wheel_tag", ""))
    digest = hashlib.sha256(contents).hexdigest()
    remote_archive = posixpath.join(staging, f"workspace-{uuid.uuid4().hex}.zip")
    with tempfile.TemporaryDirectory(prefix="toolunrar-native-") as directory:
        archive = Path(directory) / "workspace.zip"
        archive.write_bytes(contents)
        try:
            report_progress("正在上传新版工作台")
            connection.upload(archive, remote_archive)
            report_progress("正在启动或升级远端原生工作台")
            return run("apply", remote_archive, digest)
        finally:
            try:
                connection.run(shlex.join(["rm", "-f", "--", remote_archive]), timeout=8)
            except RemoteError:
                # 保留最初的连接或安装失败信息。
                pass

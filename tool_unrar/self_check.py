"""用隔离目录验证本机服务、嵌套解压与历史记录，不读取已有配置和下载目录。"""

from __future__ import annotations

import http.client
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import zipfile

from . import __version__
from .config import settings_from_mapping
from .passwords import ensure_empty_book
from .web_app import create_web_server


def _verify(server, inbox: Path, log) -> None:
    def request(path: str, data: dict | None = None, *, raw: bool = False):
        client = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        headers = {"X-Tool-Token": server.session_token}
        body = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            client.request("POST" if data is not None else "GET", path, body, headers)
            response = client.getresponse()
            content = response.read()
            if not 200 <= response.status < 300:
                raise RuntimeError(f"接口 {path.partition('?')[0]} 返回 HTTP {response.status}")
            return content if raw else json.loads(content)
        finally:
            client.close()

    if request("/api/health").get("version") != __version__:
        raise RuntimeError("本机服务的版本与程序不一致")
    for path in ("/", "/app.js", "/extraction-history.js", "/archive-preview.js", "/software-updates.js", "/app.css"):
        if not request(path, raw=True):
            raise RuntimeError(f"页面文件为空，{path}")
    updates = request("/api/updates")
    if updates["current"] != __version__:
        raise RuntimeError("更新入口与程序的版本不一致")
    if getattr(sys, "frozen", False):
        kind = "Desktop" if Path(sys._MEIPASS).name == "_desktop_runtime" else "Launcher"
        if updates["variant"] != "Windows-x64-" + kind:
            raise RuntimeError("未能识别 Windows 更新包类型")
    log("本机服务和页面资源正常")
    log("版本检查入口正常  " + updates["variant"])
    info = request("/api/backend/status")
    if not info.get("available"):
        raise RuntimeError("未能启动 7-Zip，请检查程序是否完整、工具是否具备执行权限")
    log(f"解压引擎正常  {info.get('version', '')}")

    payload = "中文路径与嵌套内容自检".encode("utf-8")
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("正文.txt", payload)
    outer = inbox / "外层.zip"
    with zipfile.ZipFile(outer, "w") as archive:
        archive.writestr("内层.zip", inner.getvalue())
    settings = request("/api/config")
    task_id = request("/api/start", settings)["task_id"]
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        snapshot = request(f"/api/task?task_id={task_id}&after=0")
        if snapshot["status"] in {"completed", "cancelled", "error"}:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("嵌套解压超时，请检查磁盘和 7-Zip 运行状态")
    if snapshot["status"] != "completed" or snapshot.get("summary", {}).get("succeeded") != 2:
        raise RuntimeError("嵌套解压未成功完成，请检查 7-Zip 和当前账户的临时目录权限")
    entry = inbox / "外层" / "内层"
    if (not outer.is_file() or entry.with_suffix(".zip").read_bytes() != inner.getvalue()
            or (entry / "正文.txt").read_bytes() != payload):
        raise RuntimeError("解压结果或保留的源压缩包与测试内容不符")
    log("中文路径、两层 ZIP、保留源包与内容校验正常")
    runs = request("/api/history?view=runs")["runs"]
    if len(runs) != 1 or runs[0]["succeeded"] != 2:
        raise RuntimeError("任务结果未完整写入本地历史")
    log("队列和 SQLite 历史记录正常")


def run_self_check(log=print) -> int:
    """在回环随机端口执行自检，仅输出版本与失败环节。"""

    log(f"toolUnRar {__version__} 安装自检")
    try:
        with tempfile.TemporaryDirectory(prefix="toolunrar-check-") as directory:
            root = Path(directory).resolve()
            inbox = root / "测试目录"
            inbox.mkdir()
            settings = settings_from_mapping({"target_paths": [str(inbox)], "delete_after_success": False}, root)
            ensure_empty_book(settings.password_file)
            with create_web_server(settings, root / "config.json", folder_monitor_start_worker=False) as server:
                worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
                worker.start()
                try:
                    _verify(server, inbox, log)
                finally:
                    server.shutdown()
                    worker.join(timeout=3)
    except Exception as error:
        log(f"自检未通过，{error}")
        return 2
    log("自检通过，临时文件已清理")
    return 0

"""用真实 7-Zip、HTTP、SQLite 和临时文件验证批量、失败、停止与重启续跑。"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tool_unrar.config import settings_from_mapping
from tool_unrar.web_app import TaskState, create_web_server


def require(result: bool, message: str) -> None:
    if not result:
        raise RuntimeError(message)


@contextmanager
def serve(root: Path):
    settings = settings_from_mapping({
        "target_paths": [str(root / "输入")], "output_directory": str(root / "输出"),
        "disabled_target_paths": [str(root / "输入/不处理")], "delete_after_success": True,
    }, root)
    settings.password_file.touch(exist_ok=True)
    server = create_web_server(settings, root / "config.json", folder_monitor_start_worker=False)

    def request(path: str, payload: dict | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
        headers = {"X-Tool-Token": server.session_token, "Content-Type": "application/json"}
        try:
            body = None if payload is None else json.dumps(payload).encode()
            connection.request("GET" if body is None else "POST", path, body, headers)
            response = connection.getresponse()
            data = json.loads(response.read())
            require(200 <= response.status < 300, f"{path} 请求失败，{data.get('error')}")
            return data
        finally:
            connection.close()

    with server:
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield request
        finally:
            server.shutdown()
            worker.join(timeout=5)


def wait_for_task(request, key: str, count: int, cancel_after: int = 0) -> dict:
    deadline = time.monotonic() + max(120, count * 2)
    sequence = 0
    logged = 0
    while time.monotonic() < deadline:
        state = request(f"/api/task?task_id={key}&after={sequence}")
        require(state["last_sequence"] >= sequence, "实时进度倒退")
        sequence = state["last_sequence"]
        if state["status"] in {"completed", "error", "cancelled"}:
            require(state["status"] != "error", state["error"])
            return state
        done = state["counts"]["succeeded"]
        if done - logged >= 200:
            print(f"  已完成 {done} 个正常压缩包", flush=True)
            logged = done
        if cancel_after and done >= cancel_after:
            request("/api/cancel", {"task_id": key})
            cancel_after = 0
        time.sleep(0.08)
    request("/api/cancel", {"task_id": key})
    raise RuntimeError("批量验证超时")


def run(root: Path, count: int, restart: bool) -> None:
    inbox = root / "输入"
    (inbox / "不处理").mkdir(parents=True)
    skipped = inbox / "不处理/关闭.zip"
    skipped.write_bytes(b"disabled")
    broken = inbox / "损坏包.zip"
    broken.write_bytes(b"incomplete")
    for i in range(count):
        with zipfile.ZipFile(inbox / f"批次-{i:05}.zip", "x", compression=zipfile.ZIP_DEFLATED) as package:
            package.writestr("内容.txt", str(i).encode())

    began = time.monotonic()
    partial = 0
    with serve(root) as request:
        settings = request("/api/config")
        preview = request("/api/extract/preview", settings)
        require(preview["total_count"] == count + 1 and not (root / "输出").exists(), "只读预览结果错误")
        original = request("/api/start", settings)["task_id"]
        state = wait_for_task(request, original, count, count // 4 if restart else 0)
        if not restart:
            state = request(f"/api/task?task_id={original}&after=0")
        if restart:
            require(state["status"] == "cancelled", "未能在批次中间停止")
            partial = state["summary"]["succeeded"]
            require(0 < partial < count, "停止时的完成数量异常")
            print(f"  已完成 {partial} 个，重启工作台并继续原队列", flush=True)

    with serve(root) as request:
        current = original
        if restart:
            current = request("/api/queue/resume", {"task_id": original})["task_id"]
            state = wait_for_task(request, current, count)
        require(state["status"] == "completed", f"批次未结束，{state['status']}")
        require(state["summary"]["succeeded"] == count - partial and state["summary"]["failed"] == 1,
                f"处理结果不符，{state['summary']}")
        require(state["counts"]["succeeded"] == count - partial, "实时计数与完成结果不一致")
        query = f"/api/history?view=files&run_id={current}"
        failed = request(query + "&status=failed")
        require(failed["matched"] == 1, "失败记录不完整")
        positions = []
        for offset in range(0, count + 1 - partial, 100):
            page = request(f"{query}&offset={offset}&limit=100")
            positions.extend(row["position"] for row in page["results"])
        require(sorted(positions) == list(range(1, count + 2 - partial)), "历史分页有缺失或重复")
        require(request("/api/queue")["tasks"][0]["state"] == "completed", "队列未保存完成状态")
        latest = request(f"/api/task?task_id={current}&after=0") if restart else state
        require(len(latest["events"]) <= TaskState.MAX_EVENTS, "实时记录未限制长度")
        require(latest["events_truncated"] == (latest["last_sequence"] > TaskState.MAX_EVENTS), "截断标志不正确")

    require(set(inbox.rglob("*.zip")) == {skipped, broken}, "待保留的源文件不正确")
    require(skipped.read_bytes() == b"disabled" and broken.read_bytes() == b"incomplete", "保留的文件内容被改变")
    outputs = list((root / "输出").rglob("内容.txt"))
    require(len(outputs) == count, "输出文件总数不正确")
    for i in range(count):
        result = root / "输出" / f"批次-{i:05}" / "内容.txt"
        require(result.read_bytes() == str(i).encode(), "落盘内容与原始数据不一致")
    require(not list(root.rglob(".toolunrar-stage-*")), "解压临时目录未清理")
    elapsed = time.monotonic() - began
    print(f"批量验收通过，{count} 个成功、1 个预期失败、1 个关闭，处理与核验共用时 {elapsed:.2f} 秒")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=1000, help="临时生成的正常压缩包数量，默认 1000")
    parser.add_argument("--restart", action="store_true", help="中途停止任务，重启服务并按持久队列恢复")
    args = parser.parse_args()
    if not 20 <= args.count <= 20000:
        parser.error("请使用 20 至 20000 个正常压缩包")
    with tempfile.TemporaryDirectory(prefix="toolunrar-batch-") as temp:
        run(Path(temp).resolve(), args.count, args.restart)


if __name__ == "__main__":
    main()

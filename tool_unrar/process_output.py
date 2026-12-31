"""同时排空解压工具的日志和进度管道，保持常量内存并及时响应停止。"""

from __future__ import annotations

import re
import subprocess
import threading
from typing import BinaryIO, Callable, Optional

from .models import CancellationToken


# 7-Zip 在开头打印分卷信息，在结尾打印统计。两端都必须保留。
HEAD_BYTES = 64 * 1024
TAIL_BYTES = 128 * 1024
_PERCENT = re.compile(rb"(?:^|[\r\n\x08]) *([0-9]{1,3})%")


class ToolOutput:
    """只保存必要的诊断信息，进度单独读取，不把路径或密码拼入事件。"""

    def __init__(self) -> None:
        self._head = bytearray()
        self._tail = bytearray()
        self._progress_tail = b""
        self.percent: Optional[int] = None

    def append(self, chunk: bytes) -> None:
        room = HEAD_BYTES - len(self._head)
        if room:
            self._head.extend(chunk[:room])
            chunk = chunk[room:]
        if chunk:
            self._tail.extend(chunk)
            if len(self._tail) > TAIL_BYTES:
                del self._tail[:-TAIL_BYTES]

    def progress(self, chunk: bytes) -> None:
        # Windows 使用回车，Linux 可能用退格。百分数还可能在两次读取之间断开。
        data = self._progress_tail + chunk
        for match in _PERCENT.finditer(data):
            value = int(match[1])
            if value <= 100:
                self.percent = value
        self._progress_tail = data[-12:]

    def output(self) -> bytes:
        return bytes(self._head + self._tail)


def read_tool_output(
    process: subprocess.Popen, token: CancellationToken,
    notify: Callable[[Optional[int]], None],
) -> tuple[bytes, bool]:
    """两个管道独立读取，回调只在执行任务的线程上触发。"""

    capture = ToolOutput()
    errors = []

    def drain(pipe: BinaryIO, receive: Callable[[bytes], None]) -> None:
        try:
            with pipe:
                for data in iter(lambda: pipe.read1(64 * 1024), b""):
                    receive(data)
        except OSError as error:
            errors.append(error)

    readers = [
        threading.Thread(target=drain, args=(pipe, consumer), daemon=True)
        for pipe, consumer in ((process.stdout, capture.append), (process.stderr, capture.progress))
    ]
    running = []
    interrupted = False
    try:
        for thread in readers:
            thread.start()
            running.append(thread)
        while process.poll() is None:
            if token.is_cancelled or errors:
                interrupted = True
                break
            try:
                process.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                notify(capture.percent)
    finally:
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            except ProcessLookupError:
                process.wait()
        for thread in running:
            thread.join()
    if errors:
        raise OSError(f"读取解压工具日志失败，{errors[0]}")
    return capture.output(), interrupted or token.is_cancelled

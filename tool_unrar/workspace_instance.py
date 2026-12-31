"""同一数据目录只允许一个工作台初始化数据库，重复启动可接回已经就绪的服务。"""

from __future__ import annotations

import errno
import http.client
import json
import os
from pathlib import Path
import stat
import time
from typing import BinaryIO
import uuid

from .path_selection import is_link_info


INSTANCE_NAME = ".workbench.instance"


class InstanceFile:
    """首字节由操作系统锁定，后续字节提供启动信息。进程退出时锁自动释放。"""

    def __init__(self, path: Path):
        self.path = path
        self._file: BinaryIO | None = None

    def acquire(self) -> bool:
        if self._file is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(self.path):
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or is_link_info(info) or info.st_nlink != 1:
                raise OSError("工作台状态文件不应为链接或特殊文件")
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        stream = os.fdopen(os.open(self.path, flags, 0o600), "r+b", buffering=0)
        try:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not os.path.samestat(info, self.path.lstat()):
                raise OSError("工作台状态文件在打开时已变化")
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    stream.close()
                    return False
                raise
            # 持有锁之后才能清空过期元数据，不允许第二个启动进程覆盖当前服务地址。
            stream.truncate(1)
        except BaseException:
            stream.close()
            raise
        self._file = stream
        return True

    def save(self, data: dict) -> None:
        if self._file is None:
            raise RuntimeError("尚未取得工作台运行锁")
        self._file.seek(1)
        self._file.truncate()
        self._file.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def read(self) -> dict:
        # Windows 不能读取其他进程锁定的第一个字节。
        with self.path.open("rb", buffering=0) as stream:
            stream.seek(1)
            value = json.loads(stream.read(8192))
        if not isinstance(value, dict):
            raise ValueError("工作台启动信息无效")
        return value

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


class WorkspaceInstance(InstanceFile):
    """校验同一份配置与服务标识。只在本机回环地址探测，无需会话令牌。"""

    def __init__(self, config_path: Path):
        config = Path(config_path).expanduser().resolve()
        super().__init__(config.parent / INSTANCE_NAME)
        self.config_name = os.path.normcase(config.name)
        self.identity = uuid.uuid4().hex

    def publish(self, port: int, local: bool) -> None:
        self.save({"config": self.config_name, "port": port, "instance": self.identity, "local": local})

    def _probe(self, metadata: dict, timeout: float) -> str:
        port = metadata.get("port")
        identifier = metadata.get("instance")
        if (type(port) is not int or not 0 < port <= 65535 or not isinstance(identifier, str)
                or len(identifier) != 32 or metadata.get("local") is not True
                or metadata.get("config") != self.config_name):
            return ""
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            client.request("GET", "/api/health")
            response = client.getresponse()
            if response.status != 200:
                return ""
            payload = json.loads(response.read(8192))
            if isinstance(payload, dict) and payload.get("status") == "ok" and payload.get("instance") == identifier:
                return f"http://127.0.0.1:{port}/"
        finally:
            client.close()
        return ""

    def existing_url(self, wait: float = 6.0) -> str:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                return self._probe(self.read(), min(1.0, wait))
            except (OSError, ValueError, http.client.HTTPException):
                # 第一个进程可能仍在建表、绑定端口或等待后台线程开始监听。
                time.sleep(0.1)
        return ""

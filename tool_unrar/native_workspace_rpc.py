"""原生工作台的 SSH 请求入口，只访问本目录对应的本机服务。"""

import hashlib
import http.client
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit


def read_body(length):
    while length:
        chunk = sys.stdin.buffer.read(min(length, 65536))
        if not chunk:
            raise ValueError("SSH 请求提前结束")
        length -= len(chunk)
        yield chunk


def main():
    root = Path(__file__).resolve().parent
    state = json.loads((root / "current.json").read_text(encoding="utf-8"))
    port = int(state["port"])
    identity = hashlib.sha256(os.fsencode(root)).hexdigest()
    envelope = json.loads(sys.stdin.buffer.readline(16 * 1024))
    method, route, headers = envelope["method"], envelope["route"], envelope["headers"]
    parts = urlsplit(route)
    if parts.netloc or parts.scheme or parts.fragment or method not in ("GET", "POST"):
        raise ValueError("SSH 工作台接口地址无效")
    if route != "/" and not re.fullmatch(r"/api/[a-z0-9_-]+(?:/[a-z0-9_-]+)*", parts.path):
        raise ValueError("SSH 工作台接口地址无效")
    if (route == "/" and method != "GET") or parts.path.startswith((
        "/api/native-workspace/", "/api/remote/", "/api/desktop/", "/api/ssh-workspace",
    )) or parts.path in ("/api/pick", "/api/open-directory", "/api/downloads/completed"):
        raise ValueError("SSH 工作台接口不可用")
    if set(headers) - {"Cookie", "Origin", "Content-Type", "Content-Length", "X-File-Name"}:
        raise ValueError("SSH 工作台请求头无效")
    length = int(headers.get("Content-Length", "0"))
    maximum = 128 * 1024 * 1024 if parts.path == "/api/cleanup/sample" else 2 * 1024 * 1024
    if not 0 <= length <= maximum or (method == "GET" and length):
        raise ValueError("SSH 工作台请求内容长度无效")

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3600)
    try:
        connection.request("GET", "/api/health")
        with connection.getresponse() as response:
            health = json.load(response)
        if health.get("native_workspace") != identity:
            raise ValueError("原生工作台服务标识不匹配")
        connection.request(method, route, headers=headers, body=read_body(length) if length else None)
        with connection.getresponse() as response:
            output = sys.stdout.buffer
            output.write(f"HTTP/1.0 {response.status} {response.reason}\r\n".encode("latin-1"))
            for key in ("Content-Type", "Content-Length", "Content-Disposition", "Set-Cookie"):
                value = response.getheader(key)
                if value:
                    output.write(f"{key}: {value}\r\n".encode("latin-1"))
            output.write(b"\r\n")
            shutil.copyfileobj(response, output, length=65536)
            output.flush()
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, http.client.HTTPException) as error:
        print(f"原生工作台请求失败：{error}", file=sys.stderr)
        raise SystemExit(1)

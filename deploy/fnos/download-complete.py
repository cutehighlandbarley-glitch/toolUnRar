"""供下载器完成事件调用；只提交路径，不上传下载内容。"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description="通知 NAS 工具登记下载完成内容")
    parser.add_argument("path", help="下载完成的文件或内容目录")
    parser.add_argument("--url", default=os.environ.get("TOOL_UNRAR_URL", "http://127.0.0.1:8765"), help="NAS 工具网页地址")
    parser.add_argument("--key-file", help="下载回调密钥文本文件")
    parser.add_argument("--source", default="下载器", help="下载器名称")
    parser.add_argument("--id", default="", help="下载任务编号，用于回调去重")
    args = parser.parse_args(argv)
    key = Path(args.key_file).read_text(encoding="utf-8").strip() if args.key_file else os.environ.get("TOOL_UNRAR_DOWNLOAD_KEY", "").strip()
    if not key:
        parser.error("请配置 TOOL_UNRAR_DOWNLOAD_KEY 或 --key-file")
    payload = json.dumps({"path": args.path, "source": args.source, "download_id": args.id}, ensure_ascii=False).encode()
    request = urllib.request.Request(args.url.rstrip("/") + "/api/downloads/completed", data=payload,
        headers={"Content-Type": "application/json", "X-Tool-Download-Key": key}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
        print(result.get("message", "下载完成通知已提交"))
        return 0
    except (OSError, ValueError) as error:
        print("下载完成通知未提交，请保留原文件并稍后重试：" + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""为网页检查提供完全隔离的 NAS 目录和数据库。"""

import json
import tempfile
import threading
from pathlib import Path

from tool_unrar.nas import prepare_nas
from tool_unrar.web_app import create_web_server


def main():
    with tempfile.TemporaryDirectory(prefix="toolunrar-nas-ui-") as temporary:
        root = Path(temporary)
        environment = {key: str(root / name) for key, name in (("TOOL_UNRAR_DATA_DIR", "data"),
            ("TOOL_UNRAR_DOWNLOAD_DIR", "downloads"), ("TOOL_UNRAR_OUTPUT_DIR", "output"), ("TOOL_UNRAR_JUNK_DIR", "junk"))}
        environment["TOOL_UNRAR_DOWNLOAD_SMB_PREFIX"] = r"\\cutefn\Main\Baidu"
        environment["TOOL_UNRAR_BROWSE_START"] = environment["TOOL_UNRAR_DOWNLOAD_DIR"]
        runtime, settings, config = prepare_nas(environment)
        folder = runtime.download_directory / "网页选择测试目录"
        folder.mkdir()
        (folder / "垃圾样本.txt").write_text("虚构垃圾样本，供界面验证", encoding="utf-8")
        organize = runtime.download_directory / "整理测试"
        (organize / "单文件夹").mkdir(parents=True)
        (organize / "单文件夹" / "正文.txt").write_text("用于验证移动预览", encoding="utf-8")
        (organize / "关闭的文件夹").mkdir()
        (organize / "关闭的文件夹" / "保留.txt").write_text("关闭目录中的文件", encoding="utf-8")
        server = create_web_server(settings, config, nas_runtime=runtime, folder_monitor_start_worker=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print(json.dumps({"url": "http://127.0.0.1:" + str(server.server_address[1]), "folder": str(folder),
                          "browse_start": str(runtime.download_directory),
                          "organize": str(organize), "organize_share": r"\\cutefn\Main\Baidu\整理测试"}), flush=True)
        try:
            input()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == "__main__":
    main()

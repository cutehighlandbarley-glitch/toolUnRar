"""使用独立临时挂载和真实容器验证 NAS 全流程，不读取用户目录。"""

import http.cookiejar
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path

from tool_unrar import __version__
from tool_unrar.process_utils import background_process_options


def main():
    docker = shutil.which("docker")
    if not docker:
        raise RuntimeError("未安装 Docker，无法执行真实容器验证")
    def command(*args):
        result = subprocess.run([docker, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", **background_process_options())
        if result.returncode:
            raise RuntimeError(result.stderr or result.stdout)
        return result.stdout.strip()
    with tempfile.TemporaryDirectory(prefix="toolunrar-nas-container-") as temporary:
        root = Path(temporary)
        for name in ("config", "downloads", "output", "junk", "extra"):
            (root / name).mkdir()
        password = "NAS-端到端测试-2026"
        (root / "config" / "passwords.txt").write_text("wrong\n" + password + "\n", encoding="utf-8")
        fixture = root / "config" / "fixture"
        fixture.mkdir()
        (fixture / "正文.txt").write_text("这是需要保留的文件", encoding="utf-8")
        junk = b"isolated advertisement sample"
        (fixture / "推广.txt").write_bytes(junk)
        uid = int(os.environ.get("TOOL_UNRAR_DOCKER_UID", "1000"))
        gid = int(os.environ.get("TOOL_UNRAR_DOCKER_GID", "1000"))
        if os.name != "nt" and os.geteuid() == 0:
            # 只调整刚创建的隔离测试文件，模拟生产容器使用 NAS 普通用户运行。
            for target in (root, *root.rglob("*")):
                target.resolve().relative_to(root.resolve())
                os.chown(target, uid, gid)
        arguments = ["run", "-d", "--user", str(uid) + ":" + str(gid), "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
                     "-p", "127.0.0.1::8765"]
        extra_path = "/Main/待处理/待解压"
        for name, target in (("config", "/config"), ("downloads", "/downloads"), ("output", "/output"),
                             ("junk", "/junk"), ("extra", extra_path)):
            arguments.extend(["--mount", "type=bind,source={0},target={1}".format(root / name, target)])
        share_prefix = r"\\cutefn\Main\Baidu"
        arguments.extend(["-e", "TOOL_UNRAR_DOWNLOAD_SMB_PREFIX=" + share_prefix,
                          "-e", "TOOL_UNRAR_EXTRA_SCAN_DIR=" + extra_path,
                          "-e", "TOOL_UNRAR_DOWNLOAD_SOURCE_PREFIX=/volume/测试 下载"])
        container = command(*arguments, "toolunrar-fnos:" + __version__)
        try:
            port = command("port", container, "8765/tcp").rsplit(":", 1)[1]
            base = "http://127.0.0.1:" + port
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            def request(path, payload=None, headers=None, body=None):
                headers = dict(headers or {})
                if payload is not None:
                    body = json.dumps(payload, ensure_ascii=False).encode()
                    headers["Content-Type"] = "application/json"
                with opener.open(urllib.request.Request(base + path, data=body, headers=headers), timeout=10) as response:
                    return json.load(response)
            def wait_for(action, predicate, timeout=45):
                deadline = time.monotonic() + timeout
                error = None
                while time.monotonic() < deadline:
                    try:
                        result = action()
                        if predicate(result):
                            return result
                    except (OSError, ValueError) as caught:
                        error = caught
                    time.sleep(0.25)
                raise RuntimeError("容器等待超时：" + str(error or "目标状态未出现"))
            wait_for(lambda: request("/api/health"), lambda data: data["status"] == "ok")
            with opener.open(base, timeout=10) as response:
                assert response.status == 200
            assert command("exec", container, "id", "-u") == str(uid)
            seven_zip = command("exec", container, "python", "-c", "from tool_unrar.backend import SevenZipBackend; print(SevenZipBackend.discover().executable)")
            assert "Rar" in command("exec", container, seven_zip, "i")
            assert seven_zip.startswith("/usr/bin/")
            upload_tool = command("exec", container, "python", "-c", "from tool_unrar.remote import local_tool_binary; print(local_tool_binary())")
            assert upload_tool == "/app/ssh-assets/7zzs"
            runtime = request("/api/nas")
            key = runtime["download_hook"]["key"]
            assert len(key) >= 32
            folder = root / "downloads" / "整理测试" / "单文件夹"
            folder.mkdir(parents=True)
            (folder / "正文.txt").write_text("验证 Windows 共享路径", encoding="utf-8")
            scan = request("/api/folder-tools/scan", {"target_paths": [share_prefix + r"\整理测试"]})
            assert scan["target_paths"] == ["/downloads/整理测试"]
            assert scan["total_count"] == 1 and (folder / "正文.txt").is_file()
            host_path = "/volume/测试 下载/整理测试"
            assert request("/api/nas/browse?" + urllib.parse.urlencode({"path": host_path}))["path"] == "/downloads/整理测试"
            by_prefix = request("/api/folder-tools/scan", {"target_paths": [host_path]})
            assert by_prefix["target_paths"] == scan["target_paths"] and by_prefix["total_count"] == 1
            for endpoint in ("extract/preview", "folder-tools/scan", "cleanup/scan"):
                try:
                    request("/api/" + endpoint, {"target_paths": ["/volume/未挂载"]})
                except urllib.error.HTTPError as error:
                    with error:
                        assert error.code == 400 and "浏览添加" in json.load(error)["error"]
                else:
                    raise AssertionError("未挂载路径不应被接受")
            request("/api/monitor/settings", {"enabled": True, "auto_extract": True, "interval_seconds": 5})
            wait_for(lambda: request("/api/monitor"), lambda data: bool(data["last_scan_at"]))
            request("/api/cleanup/sample", headers={"Content-Type": "application/octet-stream", "X-File-Name": urllib.parse.quote("推广.txt")}, body=junk)
            command("exec", "-w", "/config/fixture", container, seven_zip, "a", "-t7z", "-mhe=on", "-p" + password,
                    "/downloads/加密测试.7z", "正文.txt", "推广.txt")
            callback = {"path": "/volume/测试 下载/加密测试.7z", "source": "隔离容器测试", "download_id": "container-one"}
            first = request("/api/downloads/completed", callback, {"X-Tool-Download-Key": key})
            assert first["accepted"] == 1
            assert request("/api/downloads/completed", callback, {"X-Tool-Download-Key": key})["accepted"] == 0
            history = wait_for(lambda: request("/api/history"), lambda data: bool(data["runs"]) and data["runs"][0]["status"] == "completed", timeout=45)
            assert history["runs"][0]["succeeded"] == 1, history
            assert (root / "output" / "加密测试" / "正文.txt").read_text(encoding="utf-8") == "这是需要保留的文件"
            task = request("/api/task?" + urllib.parse.urlencode({"task_id": history["runs"][0]["run_id"], "after": 0}))
            workflow = [(event["kind"], event.get("message", "")) for event in task["events"]
                        if event["kind"].startswith("workflow")]
            assert not (root / "output" / "加密测试" / "推广.txt").exists(), (workflow, [event.get("result", {}).get("message") for event in task["events"] if event.get("result")])
            assert workflow and not any(kind == "workflow_failed" for kind, _ in workflow), workflow
            assert not (root / "downloads" / "加密测试.7z").exists()
            assert (root / "junk" / "推广.txt").read_bytes() == junk
            assert request("/api/downloads/completed", callback, {"X-Tool-Download-Key": key})["already_received"]
            run_id = history["runs"][0]["run_id"]
            command("restart", "-t", "20", container)
            port = command("port", container, "8765/tcp").rsplit(":", 1)[1]
            base = "http://127.0.0.1:" + port
            wait_for(lambda: request("/api/health"), lambda data: data["status"] == "ok")
            with opener.open(base, timeout=10):
                pass
            assert request("/api/nas")["download_hook"]["key"] == key
            assert request("/api/history")["runs"][0]["run_id"] == run_id
            assert request("/api/cleanup/library")["signature_count"] == 1
            entry = {"name": "待解压", "path": extra_path, "is_directory": True}
            assert entry in request("/api/nas/browse")["entries"]
            assert request("/api/nas/browse?" + urllib.parse.urlencode({"path": extra_path}))["path"] == extra_path
            request("/api/monitor/settings", {"enabled": False})
            command("exec", "-w", "/config/fixture", container, seven_zip, "a", "-t7z", "-mhe=on", "-p" + password,
                    extra_path + "/额外目录测试.7z", "正文.txt")
            settings = {"target_paths": [extra_path], "delete_after_success": False}
            preview = request("/api/extract/preview", settings)
            assert preview["total_count"] == 1 and preview["items"][0]["path"] == extra_path + "/额外目录测试.7z"
            assert not (root / "output" / "额外目录测试").exists()
            assert request("/api/history")["runs"][0]["run_id"] == run_id
            request("/api/start", settings)
            runs = wait_for(lambda: request("/api/history"),
                            lambda data: data["runs"][0]["run_id"] != run_id and data["runs"][0]["status"] == "completed")
            assert runs["runs"][0]["succeeded"] == 1
            assert (root / "output" / "额外目录测试" / "正文.txt").read_text(encoding="utf-8") == "这是需要保留的文件"
            assert (root / "extra" / "额外目录测试.7z").is_file()
            print("NAS 真实容器验证通过：只读预览、加密解压、下载回调、垃圾隔离、重启持久化和额外扫描目录")
        except Exception:
            print(command("logs", "--tail", "60", container))
            raise
        finally:
            command("rm", "-f", container)


if __name__ == "__main__":
    main()

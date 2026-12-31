"""为界面回归测试提供隔离的本机服务，不读取用户配置或真实网盘。"""

from __future__ import annotations

import sys
import tempfile
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tool_unrar.config import save_settings
from tool_unrar.desktop import DesktopService
from tool_unrar.models import AppSettings
from tool_unrar.password_stats import PasswordStatistics
from tool_unrar.passwords import save_password_text
from tests.test_web import WebFakeNetdiskConnector


def install_release_fixture() -> None:
    """提供两次新版本、一次离线和一份可取消的慢速下载，不依赖外网。"""

    import time
    from tool_unrar import software_updates, update_download
    from tests.test_software_updates import NEXT, Response, published

    content = b"x" * (6 * 1024 * 1024)
    attempts = 0

    class SlowDownload(Response):
        def read(self, size=-1):
            time.sleep(0.12)
            return super().read(size)

    def fetch(_etag):
        nonlocal attempts
        attempts += 1
        if attempts == 3:
            raise software_updates.ReleaseError("测试网络暂时不可用")
        tag = NEXT if attempts == 1 else NEXT[:-1] + "1"
        kind = "Windows-x64-Launcher-exe" if "--windows-update" in sys.argv else "source"
        record = published(tag, variant=kind, payload=content)
        record["body"] = "改进大批量解压，支持暂停后继续。\n<script>测试文本</script>"
        return record, '"fixture"'

    if "--windows-update" in sys.argv:
        software_updates.distribution = lambda _runtime: "Windows-x64-Launcher"
    software_updates.fetch_latest = fetch
    update_download.open_package = lambda _release: SlowDownload(content)


def main() -> None:
    """所有写入均位于测试临时目录，收到停止消息后释放服务。"""

    with tempfile.TemporaryDirectory(prefix="toolUnRar-ui-fixture-") as directory:
        root = Path(directory).resolve()
        config = root / "config.json"
        save_settings(AppSettings(target_path=None, extensions=(".7z",), password_file=root / "passwords.txt"), config)
        save_password_text(root / "passwords.txt", "普通密码\n中文密码\n带 空格\n<script>测试</script>\n")
        statistics = PasswordStatistics.for_password_file(root / "passwords.txt")
        statistics.record_success("中文密码")
        statistics.record_success("中文密码")
        statistics.record_success("带 空格")
        folder_paths = []
        if "--folder-lists" in sys.argv:
            parent = root / "目录列表测试"
            parent.mkdir()
            for index in range(51):
                path = parent / ("带 空格,逗号;分号" if index == 1 else f"测试目录-{index:02d}")
                path.mkdir()
                (path / "需要保留.txt").write_text("列表编辑不得处理此文件", encoding="utf-8")
                folder_paths.append(str(path))
            save_settings(AppSettings(target_path=Path(folder_paths[0]), target_paths=tuple(Path(path) for path in folder_paths[:2]),
                                      extensions=(".7z",), password_file=root / "passwords.txt"), config)
        if "--updates" in sys.argv:
            install_release_fixture()
        service = DesktopService(config)
        try:
            url = service.start(automatic_updates="--updates" in sys.argv)
            if "--windows-update" in sys.argv:
                from contextlib import contextmanager
                from tool_unrar import windows_update

                @contextmanager
                def dry_run(_release, _path):
                    # 只测试等待与取消，绝不调用真正的替换进程。
                    yield lambda: None

                windows_update.start_helper = dry_run
                service.server.updates.installer = windows_update.WindowsInstaller(
                    lambda: False, lambda: None, lambda: None,
                )
            service.server.netdisk_controller.connector = WebFakeNetdiskConnector()
            if "--history-pages" in sys.argv:
                from tests.test_history_pages import populate_history
                populate_history(service.server.controller._history)
            if "--stream-results" in sys.argv:
                import time
                from tool_unrar.progress import report_progress

                controller = service.server.cleanup_controller
                publish = controller._publish_candidate
                seen = set()
                def slow_publish(**item):
                    publish(**item)
                    if item["path"] not in seen:
                        seen.add(item["path"])
                        time.sleep(.25)
                controller._publish_candidate = slow_publish
                scan_many = controller._service.scan_many
                def finish_later(*args, **kwargs):
                    result = scan_many(*args, **kwargs)
                    report_progress("测试：等待结果复核", detail="仅隔离测试延迟，不修改文件")
                    time.sleep(3)
                    return result
                controller._service.scan_many = finish_later
            if "--progress" in sys.argv:
                import time
                from tool_unrar.progress import report_progress

                def delayed(original):
                    def run(*args, **kwargs):
                        # 仅在隔离测试中模拟慢盘，便于观察未知总量及确定总量两种进度。
                        report_progress("测试：盘点目录", 3, path=root / ("长目录/" * 12) / "<纯文本>.tmp", unit="个文件")
                        time.sleep(1)
                        for index in range(6):
                            report_progress("测试：校验内容", index, 6, root / "正在处理.tmp", unit="个文件")
                            time.sleep(.18)
                        return original(*args, **kwargs)
                    return run
                service.server.cleanup_controller._service.scan_many = delayed(service.server.cleanup_controller._service.scan_many)
                service.server.cleanup_controller._service.clean = delayed(service.server.cleanup_controller._service.clean)
            if "--workbench" in sys.argv:
                tools = root / "工具测试"
                tools.mkdir()
                (tools / "原文件.txt").write_text("重复内容", encoding="utf-8")
                (tools / "同内容.bin").write_text("重复内容", encoding="utf-8")
                (tools / "广告_照片.jpg").write_bytes(b"photo")
                (tools / "空目录").mkdir()
                if "--analysis" in sys.argv:
                    closed_analysis = tools / "关闭分析"
                    closed_analysis.mkdir()
                    (closed_analysis / "不参与分析.bin").write_bytes(b"excluded analysis fixture")
                archives = root / "队列测试"
                archives.mkdir()
                (archives / "test.7z").touch()
                if "--archive-preview" in sys.argv:
                    (archives / "已存在.7z").touch()
                    (archives / "已存在").mkdir()
                    (archives / "目标被占用.7z").touch()
                    (archives / "目标被占用").write_bytes(b"keep")
                if "--extract-progress" in sys.argv:
                    import time
                    from tool_unrar.scanner import ArchiveScanner

                    for index in range(16):
                        (archives / f"普通文件-{index:02d}.txt").touch()
                    match = ArchiveScanner._matches_candidate

                    def delayed_match(cls, path, *options):
                        if path.parent == archives:
                            time.sleep(.25)
                        return match(path, *options)

                    ArchiveScanner._matches_candidate = classmethod(delayed_match)
                if "--folder-switches" in sys.argv:
                    closed_archives = archives / "关闭子目录"
                    closed_archives.mkdir()
                    (closed_archives / "不应解压.7z").touch()
                    (closed_archives / "不应清理.tmp").write_bytes(b"keep")
                    (archives / "可清理.tmp").write_bytes(b"junk")
                    closed_tools = tools / "关闭子目录"
                    closed_tools.mkdir()
                    (closed_tools / "不应重命名.txt").write_bytes(b"keep")
                from tests.test_web import WebFakeBackend
                service.server.controller._backend_factory = lambda _: WebFakeBackend("普通密码")
                print(json.dumps({"url": url, "tools": str(tools), "archives": str(archives)}, ensure_ascii=False), flush=True)
            elif "--folder-extraction" in sys.argv:
                target = root / "上移测试"
                target.mkdir()
                child = target / "外层" / "内容.v1"
                child.mkdir(parents=True)
                (child / "一.txt").write_bytes(b"one")
                (child / "二.txt").write_bytes(b"two")
                (child / "空子目录").mkdir()
                single = target / "文件外层" / "文件.txt"
                single.parent.mkdir()
                single.write_bytes(b"single")
                same = target / "同名" / "同名"
                same.mkdir(parents=True)
                (same / "一.txt").write_bytes(b"one")
                (same / "二.txt").write_bytes(b"two")
                closed = target / "关闭外层"
                protected = closed / "关闭内容"
                protected.mkdir(parents=True)
                (protected / "一.txt").write_bytes(b"one")
                (protected / "二.txt").write_bytes(b"two")
                deep = target / "链外层" / "链中层" / "链底层" / "多文件.v2"
                deep.mkdir(parents=True)
                (deep / "一.txt").write_bytes(b"one")
                (deep / "二.txt").write_bytes(b"two")
                deep_file = target / "文件链外层" / "文件链中层" / "最深文件.txt"
                deep_file.parent.mkdir(parents=True)
                deep_file.write_bytes(b"deep file")
                print(json.dumps({"url": url, "target": str(target), "child": str(child),
                                  "single": str(single), "same": str(same), "closed": str(closed),
                                  "deep": str(deep), "deep_file": str(deep_file)}, ensure_ascii=False), flush=True)
            elif "--folder-lists" in sys.argv:
                print(json.dumps({"url": url, "paths": folder_paths}, ensure_ascii=False), flush=True)
            elif "--download-junk" in sys.argv:
                from PIL import Image
                from tests.test_image_junk import make_qr_image

                target = root / "下载识别测试"
                target.mkdir()
                photos = target / "图片测试"
                photos.mkdir()
                for index in range(9):
                    with Image.new("RGB", (1200, 800), (index * 15, 80, 100)) as image:
                        image.save(photos / f"{index:04}.jpg")
                with make_qr_image("https://example.invalid/<script>不会运行</script>") as image:
                    image.resize((160, 160), Image.Resampling.NEAREST).save(photos / "252.png")
                with Image.new("RGB", (64, 64), "white") as image:
                    image.save(photos / "999.png")
                for index in range(3):
                    folder = target / ("下载目录-" + str(index))
                    folder.mkdir()
                    (folder / ("重复附带-" + str(index) + ".txt")).write_text("相同推广内容", encoding="utf-8")
                    (folder / ".packing_date").write_text("相同打包日期", encoding="utf-8")
                collection = target / "正常编号合集"
                collection.mkdir()
                for index in range(6):
                    with (collection / f"V({index}).mp4").open("wb") as stream:
                        stream.truncate((100 if index == 0 else 1) * 1024 * 1024)
                main_video = target / "主要视频.mkv"
                with main_video.open("wb") as stream:
                    stream.truncate(100 * 1024 * 1024)
                (target / "小广告.mp4").write_bytes(b"small preview video")
                (target / "最新网站.url").write_text("[InternetShortcut]\nURL=https://example.invalid/", encoding="utf-8")
                (target / "推广网站.txt").write_text("<script>不会运行</script>\nhttps://example.invalid/", encoding="utf-8")
                (target / "安卓二维码.png").write_bytes(b"fixture picture for name recognition")
                (target / "宣傳文件").mkdir()
                (target / "宣傳文件" / "安卓发布器.apk").write_bytes(b"fixture installer never executed")
                (target / "論壇文宣").mkdir()
                (target / "論壇文宣" / "地址收藏.txt").write_bytes("永久主域名：https://example.invalid/\n防屏蔽".encode("gb18030"))
                (target / "原始下载.torrent").write_bytes(b"test torrent")
                (target / "重要字幕.srt").write_text("需要保留的字幕", encoding="utf-8")
                (target / "other.tmp").write_bytes(b"ordinary rule")
                print(json.dumps({"url": url, "target": str(target)}, ensure_ascii=False), flush=True)
            elif "--rules" in sys.argv:
                target = root / "垃圾规则测试"
                target.mkdir()
                for name in ("download.TMP", "temporary.log", "广告 名称.txt", "keep.bin"):
                    (target / name).write_text("测试内容：" + name, encoding="utf-8")
                (target / "缓存 文件夹").mkdir()
                (target / "缓存 文件夹" / "keep.dat").write_bytes(b"test")
                print(json.dumps({"url": url, "target": str(target)}, ensure_ascii=False), flush=True)
            else:
                print(url, flush=True)
            sys.stdin.readline()
        finally:
            service.close()


if __name__ == "__main__":
    main()

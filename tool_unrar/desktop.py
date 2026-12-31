"""桌面外壳、单实例锁与本机服务生命周期管理。"""

from __future__ import annotations

import argparse
import http.client
import io
import json
import logging
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional, Sequence
from urllib.parse import urlparse
from urllib.request import ProxyHandler, build_opener

from . import __version__
from .config import application_directory, load_settings
from .settings_file import SettingsFile, SettingsSection, settings_store
from .workspace_instance import InstanceFile
from .web_app import (
    NativeDirectoryOpener,
    PathPickerError,
    ToolUnRarHTTPServer,
    WebAppError,
    WorkspaceInUse,
    create_web_server,
    local_web_url,
)


LOGGER = logging.getLogger("tool_unrar.desktop")
WINDOW_TITLE = "toolUnRar · 桌面文件工作台"
DESKTOP_ICON = Path(__file__).resolve().parent / "web" / "app-icon.ico"
LOCAL_OPENER = build_opener(ProxyHandler({}))


class DesktopState:
    """只保存窗口与监听端口，业务配置继续由现有模块负责。"""

    def __init__(self, path: Path | SettingsSection) -> None:
        self._settings = settings_store(path)
        self.path = self._settings.path
        try:
            self.values = self._settings.read()
        except (OSError, ValueError):
            self.values = {}

    def window_options(self) -> Dict[str, Any]:
        """限制异常尺寸，位置由系统居中处理以兼容显示器变化。"""

        def dimension(key: str, default: int, minimum: int, maximum: int) -> int:
            value = self.values.get(key, default)
            if isinstance(value, bool) or not isinstance(value, int):
                return default
            return min(max(value, minimum), maximum)

        return {
            "width": dimension("width", 1280, 900, 2200),
            "height": dimension("height", 820, 600, 1400),
            "maximized": self.values.get("maximized") is True,
        }

    @property
    def port(self) -> int:
        value = self.values.get("port", 0)
        return value if type(value) is int and 1024 <= value <= 65535 else 0

    def save(self, **values: Any) -> None:
        """原子替换配置，避免关闭窗口时留下不完整文件。"""

        try:
            with self._settings.edit() as document:
                document.update(values)
            self.values.update(values)
        except (OSError, ValueError):
            LOGGER.exception("无法保存桌面窗口状态")


class DesktopInstance(InstanceFile):
    """同一个数据目录只保留一个桌面窗口。"""

    def publish(self, url: str, *, attached: bool = False) -> None:
        self.save({"url": url, "pid": os.getpid(), "attached": attached})

    @staticmethod
    def _activate_attached(pid: int) -> bool:
        """网页服务属于另一个进程时，直接定位同名且进程号匹配的 Windows 窗口。"""

        if os.name != "nt" or type(pid) is not int or pid <= 0:
            return False
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        find = user32.FindWindowExW
        find.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
        find.restype = wintypes.HWND
        owner = wintypes.DWORD()
        previous = None
        while handle := find(None, previous, None, WINDOW_TITLE):
            hwnd = wintypes.HWND(handle)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                if user32.IsIconic(hwnd):
                    user32.ShowWindowAsync(hwnd, 9)  # 还原最小化窗口。
                return bool(user32.SetForegroundWindow(hwnd))
            previous = handle
        return False

    def activate_existing(self) -> bool:
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            try:
                metadata = self.read()
                if metadata.get("attached"):
                    if self._activate_attached(metadata.get("pid")):
                        return True
                else:
                    # 只请求本机激活地址，不跟随重定向。
                    parsed = urlparse(str(metadata.get("url", "")))
                    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
                        return False
                    client = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=2)
                    try:
                        client.request("GET", "/api/desktop/activate")
                        response = client.getresponse()
                        if response.status == 200:
                            data = json.loads(response.read(8192))
                            if isinstance(data, dict) and data.get("activated") is True:
                                return True
                    finally:
                        client.close()
            except (OSError, ValueError, http.client.HTTPException):
                pass
            time.sleep(0.1)
        return False


class DesktopService:
    """在后台线程提供现有 HTTP 接口，窗口退出时有序释放资源。"""

    def __init__(self, config_path: Path, preferred_port: int = 0) -> None:
        self.config_path = config_path
        self.preferred_port = preferred_port
        self.server: Optional[ToolUnRarHTTPServer] = None
        self.thread: Optional[threading.Thread] = None

    def start(self, *, automatic_updates: bool = True) -> str:
        settings = load_settings(self.config_path)
        try:
            server = create_web_server(settings, self.config_path, port=self.preferred_port,
                                       fallback_if_port_in_use=True, automatic_updates=automatic_updates)
        except WorkspaceInUse as error:
            url = error.instance.existing_url()
            if not url:
                raise
            # 只有启动服务的进程可以关闭它，附加的桌面窗口不会停止网页任务。
            LOGGER.info("复用已启动的本机工作台 %s", url)
            return url
        self.server = server
        self.thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="toolUnRar桌面服务",
            daemon=True,
        )
        self.thread.start()
        url = local_web_url(server)
        try:
            with LOCAL_OPENER.open(url + "api/health", timeout=5) as response:
                if json.load(response).get("status") != "ok":
                    raise WebAppError("桌面本机服务未就绪")
        except Exception:
            self.close()
            raise
        return url

    def close(self) -> None:
        server = self.server
        if server is None:
            return
        self.server = None
        try:
            server.shutdown()
        finally:
            server.server_close()
            if self.thread is not None:
                self.thread.join(timeout=5)


class DesktopPathPicker:
    """用桌面窗口拥有的原生选择框替代网页服务中的 Tk 选择框。"""

    def __init__(self, window: Any, webview: Any, data_directory: Path) -> None:
        self._window = window
        self._webview = webview
        self._data_directory = data_directory
        self._lock = threading.Lock()

    def _directory(self, value: str) -> str:
        initial = Path(value).expanduser() if value else self._data_directory
        if not initial.is_dir():
            initial = initial.parent
        return str(initial if initial.is_dir() else self._data_directory)

    def choose(self, kind: str, initial_path: str = "") -> str:
        if kind not in ("target", "output", "quarantine", "seven_zip"):
            raise PathPickerError("不支持的路径选择类型")
        with self._lock:
            result = self._window.create_file_dialog(
                self._webview.FileDialog.OPEN if kind == "seven_zip" else self._webview.FileDialog.FOLDER,
                directory=self._directory(initial_path),
                allow_multiple=False,
                file_types=("可执行文件 (*.exe)", "所有文件 (*.*)") if kind == "seven_zip" and os.name == "nt" else (),
            )
        return str(result[0]) if result else ""

    def choose_files(self, initial_path: str = "") -> tuple[str, ...]:
        with self._lock:
            result = self._window.create_file_dialog(
                self._webview.FileDialog.OPEN,
                directory=self._directory(initial_path),
                allow_multiple=True,
            )
        return tuple(str(value) for value in result or ())


def run_desktop(
    data_directory: Path, *, debug: bool = False, self_test: bool = False,
) -> int:
    """启动独立窗口；桌面依赖按需导入以保持命令行零额外依赖。"""

    from toolUnRarLauncher import ensure_initial_files

    data_directory = data_directory.expanduser().resolve()
    data_directory.mkdir(parents=True, exist_ok=True)
    instance = DesktopInstance(data_directory / "desktop.instance")
    if not instance.acquire():
        activated = instance.activate_existing()
        LOGGER.info("已有桌面实例，窗口激活结果：%s", activated)
        return 0 if activated else 2

    service = None
    try:
        try:
            import webview
            from webview.menu import Menu, MenuAction, MenuSeparator
        except ImportError as error:
            raise RuntimeError("桌面依赖未安装，请执行：python -m pip install -r requirements-desktop.txt") from error

        ensure_initial_files(data_directory)
        # 浏览器与桌面共用报告下载；桌面由原生保存窗口选择输出位置。
        webview.settings["ALLOW_DOWNLOADS"] = True
        config = SettingsFile(data_directory / "config.json")
        config.migrate_legacy()
        state = DesktopState(config.section("desktop"))
        service = DesktopService(config.path, state.port)
        url = service.start(automatic_updates=not self_test)
        if service.server is not None:
            state.save(port=service.server.server_address[1])
        elif self_test:
            raise WebAppError("独立自检需要使用未被占用的数据目录")
        instance.publish(url, attached=service.server is None)
        window = webview.create_window(
            WINDOW_TITLE,
            url=url + "?desktop=1",
            min_size=(900, 600),
            confirm_close=False,
            hidden=self_test,
            background_color="#edf5ff",
            text_select=True,
            zoomable=True,
            **state.window_options(),
        )

        def activate() -> None:
            if window.events.shown.wait(15):
                window.restore()
                window.show()
                window.on_top = True
                window.on_top = False

        if service.server is not None:
            if not self_test:
                service.server.enable_windows_updates(window.destroy)
            service.server.path_picker = DesktopPathPicker(window, webview, data_directory)
            service.server.desktop_activate = lambda: threading.Thread(
                target=activate, name="激活桌面窗口", daemon=True,
            ).start()

        maximized = state.window_options()["maximized"]

        def remember_size(width: int, height: int) -> None:
            if not maximized:
                state.save(width=int(width), height=int(height))

        def remember_maximized() -> None:
            nonlocal maximized
            maximized = True
            state.save(maximized=True)

        def remember_restored() -> None:
            nonlocal maximized
            maximized = False
            state.save(maximized=False)

        window.events.resized += remember_size
        window.events.maximized += remember_maximized
        window.events.restored += remember_restored
        menu = [Menu("工具", [
            MenuAction("打开数据文件夹", lambda: NativeDirectoryOpener.open(data_directory)),
            MenuAction("在浏览器中打开", lambda: webbrowser.open(url, new=2)),
            MenuSeparator(),
            MenuAction("退出", window.destroy),
        ])]
        verification: Dict[str, Any] = {}

        def verify_window() -> None:
            """自检只读取页面与接口，结果不包含密码或用户文件内容。"""

            try:
                # 冷启动时 WebView2 要先初始化独立配置目录，正常加载不额外等待。
                if not window.events.loaded.wait(60):
                    raise RuntimeError("WebView2 页面在 60 秒内未加载，请检查 WebView2 运行时")
                window.run_js("""
                    (async function () {
                        try {
                            const backend = await api('/api/backend/status');
                            await ensureFeatureLoaded('extract');
                            const start = document.querySelector('#start-button').getBoundingClientRect();
                            const checks = {
                                desktop_mode: document.body.classList.contains('is-desktop'),
                                feature_count: document.querySelectorAll('#workspace-tabs [role="tab"]').length,
                                plaintext_passwords: Boolean(document.querySelector('#password-statistics-list')) &&
                                    document.querySelectorAll('#password-statistics-list input[type="password"]').length === 0,
                                password_book_append_only: !document.querySelector('#password-book-content') &&
                                    !document.querySelector('#save-password-book-button') &&
                                    Boolean(document.querySelector('#password-quick-add-button')) &&
                                    (await api('/api/password-book')).mode === 'append_only',
                                password_statistics_loaded: Boolean(passwordStatisticsData && Array.isArray(passwordStatisticsData.entries)),
                                password_success_details_available: document.querySelectorAll('.password-statistics-row').length === passwordBookEntries.length &&
                                    [...document.querySelectorAll('.password-statistics-row')].every(row =>
                                        row.querySelector('[data-metric="count"] dd') && row.querySelector('[data-metric="time"] dd')
                                    ),
                                password_weights_available: Boolean(passwordStatisticsData?.weights && document.querySelector('#save-password-weights')),
                                extension_lists_available: ['#extensions', '#excluded-extensions'].every(selector =>
                                    document.querySelector(selector)?.tagName === 'UL') &&
                                    Array.isArray(extensionEditors.included.values) &&
                                    extensionEditors.included.values.length > 0 &&
                                    Boolean(document.querySelector('#extension-add-button')),
                                native_cookie_authorized: Boolean(await api('/api/config')),
                                seven_zip_available: Boolean(backend.available),
                                start_button_visible: start.top >= 0 && start.bottom <= innerHeight,
                                netdisk_pending_present: Boolean(document.querySelector('#netdisk-task-pending')),
                                netdisk_log_navigation_available: Boolean(document.querySelector('#netdisk-log-jump')),
                                netdisk_history_readable: Boolean((await api('/api/netdisk?check_connector=0')).history),
                                app_icon_loaded: Boolean(document.querySelector('.brand-mark img')?.naturalWidth),
                                update_entry: Boolean(document.querySelector('#update-version') &&
                                    document.querySelector('#update-dialog') && document.querySelector('#update-auto')),
                                update_variant: (await api('/api/updates', {localWorkspace: true})).variant,
                                controls_in_document_flow: ['.quick-navigation', '.task-status-strip', '.connection-banner'].every(
                                    selector => getComputedStyle(document.querySelector(selector)).position === 'static'
                                ),
                                folder_lists_available: ['target-path', 'queue-targets', 'remote-target-path'].every(
                                    id => document.getElementById(id)?.tagName === 'UL') &&
                                    document.querySelectorAll('.folder-list-editor').length === 3 &&
                                    folderEditors.extract === folderEditors.cleanup && folderEditors.extract === folderEditors.tools &&
                                    Object.values(folderEditors).every(editor => Array.isArray(editor.values)),
                                folder_switches_available: Object.values(folderEditors).every(editor =>
                                    Array.isArray(editor.disabledValues) && Array.isArray(editor.activeValues) &&
                                    editor.list.querySelectorAll('input[role="switch"]').length === editor.values.length),
                                extraction_split_workspace: Boolean(document.querySelector('.extraction-input-panel #start-button')) &&
                                    Boolean(document.querySelector('.extraction-input-panel #target-path')) &&
                                    Boolean(document.querySelector('#workspace-run-records #event-log')) &&
                                    document.querySelectorAll('[data-extraction-tool-panel]').length === 3,
                                compact_help_available: document.querySelector('#workspace-navigation > summary')?.textContent.trim() === '?' &&
                                    Boolean(document.querySelector('.brand-lockup #workspace-navigation')) &&
                                    !document.getElementById('workspace-navigation').open,
                                unified_theme_loaded: [...document.styleSheets].some(sheet => sheet.href?.endsWith('/ui-theme.css')) &&
                                    document.getElementById('task-state').getAttribute('role') === 'status' &&
                                    getComputedStyle(document.getElementById('task-state')).backgroundColor === 'rgba(0, 0, 0, 0)',
                                primary_actions_at_top: ['start-button', 'cancel-button', 'scan-cleanup-button',
                                    'preview-download-junk', 'clean-selected-button', 'netdisk-scan-button',
                                    'netdisk-transfer-button', 'folder-tool-scan', 'folder-tool-apply',
                                    'local-tools-scan', 'local-tools-apply'].every(id => {
                                        const action = document.getElementById(id);
                                        return Boolean(action?.closest('.panel-primary-toolbar, [data-workspace-action-compact]')
                                            ?.closest('.panel')?.querySelector(':scope > .section-heading'));
                                    }) &&
                                    document.getElementById('netdisk-scan-button').form?.id === 'netdisk-scan-form',
                                secondary_panels_collapsed: Boolean(document.querySelector('#workspace-more-button')) &&
                                    !document.querySelector('#workspace-tool-dialog').open &&
                                    [...document.querySelectorAll('[data-workspace-tool]')].every(panel => panel.hidden),
                                viewport: {width: innerWidth, height: innerHeight}
                            };
                            switchFeature('cleanup');
                            await ensureFeatureLoaded('cleanup');
                            checks.cleanup_loaded = Boolean(document.querySelector('#junk-signature-search'));
                            checks.cleanup_rule_lists_available = ['#cleanup-file-patterns', '#cleanup-directory-patterns'].every(
                                selector => document.querySelector(selector)?.tagName === 'UL') &&
                                Object.values(cleanupRuleEditors).every(editor => editor.loaded && Array.isArray(editor.values));
                            checks.download_junk_preview_available = Boolean(document.querySelector('#preview-download-junk')) &&
                                Boolean(document.querySelector('#scan-media-button')) &&
                                ['video_ads', 'video_watermarks', 'poster_ads'].every(
                                    key => document.querySelector('[data-download-option="' + key + '"]')) &&
                                Boolean(document.querySelector('[data-download-option="qr_images"]')) &&
                                Boolean(document.querySelector('[data-download-option="image_outliers"]')) &&
                                document.querySelector('[data-download-option="protect_collections"]').checked &&
                                Boolean((await api('/api/cleanup/rules')).download);
                            checks.live_operation_progress_available = typeof runWorkspaceOperation === 'function' &&
                                Boolean(document.getElementById('workspace-tabs')) &&
                                ['cleanup-progress', 'folder-tool-progress', 'local-tools-progress'].every(id => Boolean(document.getElementById(id)));
                            checks.live_scan_results_available = typeof renderCleanupScanProgress === 'function' &&
                                cleanupCandidateRows instanceof Map;
                            await new Promise(resolve => {
                                requestAnimationFrame(() => requestAnimationFrame(resolve));
                                setTimeout(resolve, 250);
                            });
                            checks.cleanup_compact_layout_available = typeof WorkspaceLayout.refreshViewport === 'function' &&
                                !document.getElementById('cleanup-scan-notice-panel').open &&
                                document.getElementById('cleanup-candidate-list').tabIndex === 0 &&
                                Boolean(document.querySelector('.cleanup-results-panel .task-heading .cleanup-summary'));
                            checks.remote_shared_workspace_available = Boolean(window.RemoteExtraction) &&
                                Boolean(document.querySelector('#workspace-tool-dialog #remote-section')) &&
                                !document.getElementById('remote-progress') && !document.getElementById('remote-results');
                            checks.shared_workspace_layout_available = document.querySelectorAll('.viewport-fit-panel').length === 4 &&
                                document.querySelectorAll('#workspace-records [data-workspace-records]').length === 4 &&
                                Boolean(document.querySelector('#workspace-records #workspace-run-records #local-history-list')) &&
                                !document.getElementById('workspace-records-mode') &&
                                Boolean(document.querySelector('#workspace-records #batch-tools-panel')) &&
                                document.getElementById('folder-tool-naming').form?.id === 'folder-tool-form';
                            checks.interaction_tools_available = cleanupResults instanceof CleanupResultsView &&
                                Boolean(document.getElementById('cleanup-result-search')) &&
                                typeof FolderListEditor.prototype.focusIssue === 'function' &&
                                document.querySelectorAll('#workspace-tabs').length === 1 &&
                                ['workspace-tool-dialog', 'ssh-workspace-settings'].every(id => document.getElementById(id)?.tagName === 'DIALOG') && !document.querySelector('dialog[open]');
                            switchFeature('tools');
                            checks.tools_loaded = activeFeatureName() === 'tools';
                            checks.tools_save_available = Boolean(document.querySelector('#folder-tool-save-settings'));
                            checks.single_directory_extraction_available =
                                document.querySelector('[data-file-tool-input="flatten"] .primary-action-hint').textContent.includes('最深层') &&
                                document.querySelector('#folder-tool-apply').textContent.includes('项目');
                            checks.local_tools_available = Boolean(document.querySelector('#local-tools-mode')) &&
                                Array.isArray((await api('/api/local-tools/history')).operations);
                            checks.persistent_queue_available = Array.isArray((await api('/api/queue')).tasks) &&
                                Boolean(document.querySelector('#queue-pause'));
                            checks.backups_available = Array.isArray((await api('/api/backups')).backups) &&
                                Boolean(document.querySelector('#backup-create'));
                            checks.file_analysis_tools_available = typeof updateFileAnalysisControls === 'function' &&
                                typeof ReportExport.download === 'function' &&
                                Boolean(document.getElementById('file-analysis-panel')) &&
                                document.getElementById('file-analysis-panel').hidden;
                            switchFeature('extract');
                            checks.passed = checks.desktop_mode && checks.feature_count === 4 &&
                                checks.plaintext_passwords && checks.password_book_append_only && checks.password_statistics_loaded &&
                                checks.password_success_details_available &&
                                checks.password_weights_available && checks.native_cookie_authorized &&
                                checks.extension_lists_available &&
                                checks.seven_zip_available && checks.start_button_visible &&
                                checks.cleanup_loaded && checks.cleanup_rule_lists_available && checks.download_junk_preview_available &&
                                checks.tools_loaded && checks.tools_save_available && checks.single_directory_extraction_available &&
                                checks.local_tools_available && checks.persistent_queue_available && checks.backups_available &&
                                checks.netdisk_log_navigation_available &&
                                checks.netdisk_pending_present && checks.netdisk_history_readable &&
                                checks.app_icon_loaded && checks.controls_in_document_flow && checks.primary_actions_at_top &&
                                checks.folder_lists_available && checks.folder_switches_available && checks.secondary_panels_collapsed &&
                                checks.extraction_split_workspace && checks.compact_help_available && checks.unified_theme_loaded &&
                                checks.live_operation_progress_available && checks.live_scan_results_available && checks.interaction_tools_available &&
                                checks.file_analysis_tools_available && checks.cleanup_compact_layout_available &&
                                checks.shared_workspace_layout_available && checks.remote_shared_workspace_available;
                            window.desktopVerification = checks;
                        } catch (error) {
                            window.desktopVerification = {passed: false, error: String(error.message)};
                        }
                    })();
                """)
                for _ in range(100):
                    raw_result = window.run_js("JSON.stringify(window.desktopVerification || null)")
                    result = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
                    if isinstance(result, dict):
                        verification.update(result)
                        expected = "Windows-x64-Desktop" if getattr(sys, "frozen", False) else "source"
                        if not verification.get("update_entry") or verification.get("update_variant") != expected:
                            raise RuntimeError("更新入口或桌面更新包类型不正确")
                        break
                    time.sleep(0.2)
                else:
                    raise RuntimeError("桌面页面自检未返回结果")
                # 直接运行打包后的图像解码器，避免只验证界面开关却漏装运行依赖。
                from PIL import Image
                import zxingcpp

                content = "toolUnRar 图片识别自检"
                buffer = memoryview(zxingcpp.create_barcode(content, zxingcpp.BarcodeFormat.QRCode).to_image(scale=5))
                with Image.frombytes("L", (buffer.shape[1], buffer.shape[0]), buffer.tobytes()) as image:
                    png = io.BytesIO()
                    image.save(png, format="PNG")
                png.seek(0)
                with Image.open(png) as image:
                    decoded = zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode)
                verification["image_analysis_available"] = any(item.valid and item.text == content for item in decoded)
                # 仅使用临时生成图片验证打包后的缩略图链路，不扫描用户目录。
                import tempfile
                from .cleanup import CleanupCandidate
                from .download_junk import identity
                from .image_preview import ThumbnailRenderer

                with tempfile.TemporaryDirectory(prefix="toolUnRar-thumbnail-self-test-") as directory:
                    path = (Path(directory) / "预览自检.png").resolve()
                    with Image.new("RGB", (320, 160), "steelblue") as image:
                        image.save(path)
                    from .media_ocr import open_reader
                    from .media_junk import _extract_frames, SAMPLE_POINTS
                    import av

                    reader = open_reader()
                    with Image.open(path) as image:
                        verification["media_ocr_available"] = reader is not None and isinstance(reader.read(image), list)
                    video = path.with_suffix(".mp4")
                    with av.open(str(video), "w") as container:
                        stream = container.add_stream("mpeg4", rate=4)
                        stream.codec_context.width, stream.codec_context.height, stream.codec_context.gop_size = 320, 160, 1
                        for level in range(0, 240, 20):
                            with Image.new("RGB", (320, 160), (level, level, level)) as image:
                                container.mux(stream.encode(av.VideoFrame.from_image(image)))
                        container.mux(stream.encode())
                    verification["media_decoder_available"] = len(_extract_frames(video, SAMPLE_POINTS)) == 3
                    video.unlink()
                    candidate = CleanupCandidate("thumbnail-self-test", path, path.name, "file", path.stat().st_size, "自检", identity(path))
                    thumbnail = ThumbnailRenderer().render(candidate, 160)
                    with Image.open(io.BytesIO(thumbnail)) as image:
                        verification["image_preview_available"] = image.size == (160, 80) and image.format == "JPEG"
                    # 使用同一个临时目录验证打包后的真实盘点和文件内容校验。
                    import hashlib
                    scan = service.server.file_analysis.scan({"target_paths": [directory]})
                    item = scan["largest_files"][0]
                    check = service.server.file_analysis.hash_files({"scan_id": scan["scan_id"], "selected_ids": [item["id"]],
                                                                      "expected_sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
                    verification["file_hash_available"] = check["results"][0]["matched"] is True
                verification["report_downloads_enabled"] = webview.settings["ALLOW_DOWNLOADS"] is True
                verification["passed"] = bool(verification.get("passed") and verification["image_analysis_available"] and verification["image_preview_available"]
                                            and verification["media_decoder_available"] and verification["file_hash_available"]
                                            and verification["report_downloads_enabled"])
            except Exception as error:
                verification.update(passed=False, error=str(error))
                LOGGER.exception("桌面窗口自检失败")
            finally:
                (data_directory / "desktop-check.json").write_text(
                    json.dumps(verification, ensure_ascii=False, indent=2), encoding="utf-8",
                )
                window.destroy()

        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        LOGGER.info("桌面客户端 %s 已启动，地址：%s，数据目录：%s", __version__, url, data_directory)
        webview.start(
            func=verify_window if self_test else None,
            gui="edgechromium" if os.name == "nt" else None,
            debug=debug,
            private_mode=False,
            storage_path=str(data_directory / "desktop_profile"),
            icon=str(DESKTOP_ICON) if DESKTOP_ICON.is_file() else None,
            menu=menu,
            localization={
                "global.quitConfirmation": "确定关闭客户端？",
                "global.ok": "确定",
                "global.cancel": "取消",
                "global.saveFile": "保存文件",
                "global.openFiles": "选择文件",
                "global.openFolder": "选择文件夹",
                "global.allFiles": "所有文件",
            },
        )
        return 0 if not self_test or verification.get("passed") else 2
    finally:
        try:
            if service is not None:
                service.close()
        finally:
            instance.close()


def main(arguments: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="toolUnRar 独立桌面客户端")
    parser.add_argument("--data-dir", type=Path, default=application_directory(), help="本地数据目录，默认在程序旁边")
    parser.add_argument("--debug", action="store_true", help="打开桌面网页调试工具")
    parser.add_argument("--self-test", action="store_true", help="读取页面与本机接口进行自检，完成后关闭窗口")
    parser.add_argument("--version", action="version", version=__version__)
    options = parser.parse_args(arguments)
    data_directory = options.data_dir.expanduser().resolve()
    handler = None
    try:
        data_directory.mkdir(parents=True, exist_ok=True)
        from logging.handlers import RotatingFileHandler

        handler = RotatingFileHandler(data_directory / "desktop.log", maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOGGER.addHandler(handler)
        LOGGER.setLevel(logging.INFO)
        if options.self_test:
            # 独立目录防止自检唤醒已打开的窗口、触发真实目录监控或读取账号配置。
            import tempfile
            with tempfile.TemporaryDirectory(prefix="toolunrar-window-") as temporary:
                root = Path(temporary).resolve()
                code = run_desktop(root, debug=options.debug, self_test=True)
                report = root / "desktop-check.json"
                details = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {"passed": False}
                if not code and details.get("passed"):
                    from .self_check import run_self_check

                    code = run_self_check(LOGGER.info)
                    details["extraction_test"] = code == 0
                    details["passed"] = code == 0
                from .settings_file import atomic_json

                atomic_json(data_directory / "desktop-check.json", details)
                return code or (0 if details.get("passed") else 2)
        return run_desktop(data_directory, debug=options.debug)
    except Exception as error:
        LOGGER.exception("桌面客户端启动失败")
        if sys.stderr is not None:
            print("桌面客户端启动失败：{0}。详情请查看 desktop.log".format(error), file=sys.stderr)
        return 2
    finally:
        if handler is not None:
            LOGGER.removeHandler(handler)
            handler.close()

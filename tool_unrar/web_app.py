"""提供仅监听本机的网页界面和异步解压任务接口。"""

from __future__ import annotations

import errno
import hmac
import http.client
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from collections import deque
from contextlib import ExitStack
from dataclasses import asdict, replace
from functools import wraps
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    BinaryIO,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .progress import OperationProgress, ProgressConflict, report_progress, observe_candidates, report_candidate_update
from .run_records import RunRecords, run_targets
from .image_preview import ThumbnailRenderer
from .backend import ArchiveBackend, SevenZipBackend
from .cleanup import (
    MAX_CANDIDATES,
    SCAN_TTL_SECONDS,
    CleanupError,
    CleanupCandidate,
    CleanupRuleError,
    CleanupRuleStore,
    CleanupRules,
    CleanupSafetyError,
    CleanupScan,
    CleanupService,
    normalize_patterns,
    validate_cleanup_target,
)
from .config import (
    ConfigError,
    MAX_TARGET_PATHS,
    save_settings,
    load_settings,
    settings_from_mapping,
    validate_for_run,
)
from .settings_file import SettingsFile, SettingsSection
from .extraction_history import ExtractionHistory, ExtractionHistoryError
from .remote import (
    RemoteConfigError,
    RemoteError,
    RemoteExtractOptions,
    RemoteExtractionService,
    RemoteHostKeyError,
    RemoteHostStore,
)
from .download_junk import DownloadJunkOptions
from .folder_monitor import (
    FolderMonitorError,
    FolderMonitorRepository,
    FolderMonitorService,
)
from .folder_tools import FolderToolError, FolderToolService, VALID_NAMING_MODES, VALID_CONFLICT_MODES
from .models import (
    AppSettings,
    BatchSummary,
    CancellationToken,
    EventKind,
    ExtractionEvent,
    ExtractionResult,
    ResultStatus,
)
from .netdisk import (
    NetdiskError,
    NetdiskHistoryError,
    NetdiskHistoryRepository,
    NetdiskSettingsStore,
    NetdiskWebController,
)
from .junk_library import (
    MAX_CLEANUP_TARGETS,
    MAX_JUNK_SAMPLE_FILES,
    MAX_JUNK_SAMPLE_BYTES,
    JunkLibrary,
)
from .passwords import MAX_PASSWORD_BOOK_BYTES, PasswordBook, load_password_text, save_password_text
from .password_stats import PasswordStatistics, PasswordStatisticsError, PasswordWeights
from .process_utils import background_process_options
from .quarantine import QuarantineManager
from .website_auth import (
    WebsiteAccountStore,
    WebsiteAuthError,
    WebsiteCredentialVault,
)
from .archive_preview import preview_archives
from .managed_paths import application_paths
from .software_updates import SoftwareUpdates
from .windows_update import WindowsInstaller
from .scanner import ArchiveScanner
from .service import BatchExtractionService
from .workspace_instance import WorkspaceInstance
from .scan_cache import ScanCache
from .task_queue import PauseGate, TaskQueueRepository
from .local_tools import LocalFileTools, OperationJournal
from .file_analysis import FileAnalysisService
from .backups import LocalBackups
from .failure_reasons import classify_failure
from .workflows import OutputWorkflow
from .path_selection import PathExclusions, absolute_path, disabled_paths_from_data
from .ssh_workspace import PROXY_PATH, SESSION_COOKIE_NAME, SSH_WORKSPACE_API, WORKSPACE_API_VERSION, SshWorkspaces, WorkspaceDisconnected, WorkspaceSessionExpired


WEB_DIRECTORY = Path(__file__).resolve().parent / "web"
MAX_REQUEST_BYTES = 1024 * 1024


class WebAppError(RuntimeError):
    """本地网页无法启动或执行请求时抛出的异常。"""


class WorkspaceInUse(WebAppError):
    """同一数据目录已在服务中，不能再次初始化数据库或恢复备份。"""

    def __init__(self, instance: WorkspaceInstance):
        super().__init__("这个数据目录已有工作台运行，请使用已启动的页面，或为其他实例指定独立数据目录")
        self.instance = instance


class TaskConflictError(WebAppError):
    """已有解压任务运行时再次启动任务所抛出的异常。"""


class PathPickerError(WebAppError):
    """系统路径选择框不可用时抛出的异常。"""


def browse_local_paths(value: str, kind: str) -> Dict[str, Any]:
    """列出当前系统可访问的目录，供页面内的路径选择使用。"""

    if kind not in ("directory", "file"):
        raise ValueError("请选择文件或目录")
    if not value:
        list_drives = getattr(os, "listdrives", None)
        roots = list_drives() if os.name == "nt" and list_drives else [Path.home().anchor or os.sep]
        return {"path": "", "parent": "", "entries": [
            {"name": root, "path": root, "is_directory": True} for root in roots
        ]}
    if value.startswith(("\\\\.\\", "\\\\?\\")) or any(ord(character) < 32 for character in value):
        raise ValueError("请输入普通的文件夹路径")
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("请输入完整的文件夹路径")
    path = path.resolve(strict=True)
    if path.is_file():
        path = path.parent
    if not path.is_dir():
        raise ValueError("目录不存在或无法读取")
    entries = []
    truncated = False
    with os.scandir(path) as children:
        for index, child in enumerate(children):
            if len(entries) >= 1000 or index >= 5000:
                truncated = True
                break
            try:
                directory = child.is_dir()
                if directory or (kind == "file" and child.is_file()):
                    entries.append({"name": child.name, "path": child.path, "is_directory": directory})
            except OSError:
                continue
    entries.sort(key=lambda entry: (not entry["is_directory"], entry["name"].casefold()))
    return {"path": str(path), "parent": "" if path == path.parent else str(path.parent),
            "entries": entries, "truncated": truncated}


def settings_to_web_mapping(settings: AppSettings) -> Dict[str, Any]:
    """把内部配置转换为适合网页表单显示的绝对路径数据。"""

    targets = settings.configured_targets
    return {
        "target_path": str(targets[0]) if targets else "",
        "target_paths": [str(target) for target in targets],
        "disabled_target_paths": [str(path) for path in settings.disabled_target_paths],
        "extensions": list(settings.extensions),
        "excluded_extensions": list(settings.excluded_extensions),
        "include_extensionless_files": settings.include_extensionless_files,
        "seven_zip_path": (
            str(settings.seven_zip_path) if settings.seven_zip_path else ""
        ),
        "output_directory": (
            str(settings.output_directory) if settings.output_directory else ""
        ),
        "extract_to_subdirectory": settings.extract_to_subdirectory,
        "recursive": settings.recursive,
        "extract_generated_archives": settings.extract_generated_archives,
        "try_empty_password": settings.try_empty_password,
        "overwrite_mode": settings.overwrite_mode.value,
        "delete_after_success": settings.delete_after_success,
        "follow_symlinks": settings.follow_symlinks,
        "password_origin_url": settings.password_origin_url,
        "workflow_cleanup": settings.workflow_cleanup,
        "workflow_flatten": settings.workflow_flatten,
        "workflow_empty": settings.workflow_empty,
    }


def extraction_event_to_mapping(event: ExtractionEvent) -> Dict[str, Any]:
    """把服务层事件转换成不包含密码值的 JSON 数据。"""

    payload: Dict[str, Any] = {
        "kind": event.kind.value,
        "message": event.message,
        "current": event.current,
        "total": event.total,
        "attempt": event.attempt,
    }
    if event.scan is not None:
        payload["scan"] = asdict(event.scan)
    if event.phase is not None:
        payload["phase"] = asdict(event.phase)
    if event.result is not None:
        payload["result"] = {
            "archive": str(event.result.archive),
            "status": event.result.status.value,
            "attempts": event.result.attempts,
            "output_directory": (
                str(event.result.output_directory)
                if event.result.output_directory
                else ""
            ),
            "message": event.result.message,
            "deleted_count": len(event.result.deleted_sources),
            "failure_reason": classify_failure(event.result.message) if event.result.status.value == "failed" else None,
        }
    return payload


def summary_to_mapping(summary: BatchSummary) -> Dict[str, Any]:
    return {
        "total": summary.total,
        "succeeded": summary.succeeded,
        "failed": summary.failed,
        "cancelled": summary.cancelled,
        "interrupted": summary.interrupted,
        "exit_code": summary.exit_code,
    }


class TaskState:
    """仅保留最近的实时事件。完整的逐包结果仍由历史库保存。"""

    MAX_EVENTS = 1200

    def __init__(self) -> None:
        self.task_id = uuid.uuid4().hex
        self.cancellation = CancellationToken()
        self.status = "preparing"
        self.summary: Optional[Dict[str, Any]] = None
        self.error = ""
        self.thread: Optional[threading.Thread] = None
        self._events = deque(maxlen=self.MAX_EVENTS)
        self._last_discarded = 0
        self._counts = {"total": 0, "succeeded": 0, "failed": 0, "cancelled": 0}
        self._sequence = 0
        self._lock = threading.Lock()

        self.pause_gate = PauseGate()
        self.queue_id = self.task_id

    def append_event(self, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._sequence += 1
            item = dict(payload)
            item["sequence"] = self._sequence
            item.setdefault(
                "occurred_at",
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            kind = item.get("kind")
            if item.get("total") and kind in ("scan_completed", "archive_started", "archives_discovered", "archive_completed"):
                self._counts["total"] = item["total"]
            if kind == "archive_completed":
                status = (item.get("result") or {}).get("status")
                name = {"success": "succeeded", "failed": "failed", "cancelled": "cancelled"}.get(status)
                if name:
                    self._counts[name] += 1
            if kind in ("scan_progress", "archive_progress") and self._events and self._events[-1].get("kind") == kind:
                self._events[-1] = item
            else:
                self._append(item)

    def _append(self, item: dict) -> None:
        if len(self._events) == self.MAX_EVENTS:
            self._last_discarded = self._events[0]["sequence"]
        self._events.append(item)

    def set_status(self, status: str) -> None:
        with self._lock:
            self.status = status

    def complete(self, summary: BatchSummary) -> None:
        with self._lock:
            self.summary = summary_to_mapping(summary)
            self.status = "cancelled" if summary.interrupted else "completed"

    def fail(self, message: str) -> None:
        with self._lock:
            self.error = message
            self.status = "error"
            self._sequence += 1
            self._append(
                {
                    "sequence": self._sequence,
                    "kind": "task_error",
                    "message": message,
                    "occurred_at": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
                    ),
                }
            )

    def snapshot(self, after_sequence: int = 0) -> Dict[str, Any]:
        with self._lock:
            recent = []
            # 轮询通常只新增一两条，倒序遇到已读游标即可结束。
            for event in reversed(self._events):
                if event["sequence"] <= after_sequence:
                    break
                recent.append(dict(event))
            return {
                "task_id": self.task_id,
                "status": self.status,
                "events": list(reversed(recent)),
                "events_truncated": self._last_discarded > after_sequence,
                "counts": dict(self._counts),
                "last_sequence": self._sequence,
                "summary": dict(self.summary) if self.summary else None,
                "error": self.error,
            }


BackendFactory = Callable[[Optional[Path]], ArchiveBackend]


class WebTaskController:
    """连接网页请求、配置文件与批量解压服务。"""

    def __init__(
        self,
        settings: AppSettings,
        config_path: Path,
        backend_factory: BackendFactory = SevenZipBackend.discover,
        extraction_history: Optional[ExtractionHistory] = None,
        nas_runtime=None,
    ) -> None:
        self._nas = nas_runtime
        self.archive_scanner = ArchiveScanner(nas_runtime.check_scan_path if nas_runtime else None)
        self._settings = settings
        self.config_path = Path(config_path).resolve()
        self._backend_factory = backend_factory
        self._history = extraction_history or ExtractionHistory(
            self.config_path.parent / "extraction_history.sqlite3"
        )
        self._current_task: Optional[TaskState] = None
        self._lock = threading.Lock()
        self._local_action_running = False
        self._backend_probe_lock = threading.Lock()
        self._password_statistics_lock = threading.Lock()
        self._password_statistics: Optional[PasswordStatistics] = None
        self._backend_status_cache: Optional[Dict[str, Any]] = None
        self._backend_status_signature: Optional[Tuple[str, int, int]] = None
        self._backend_status_at = 0.0
        self.queue = TaskQueueRepository(self.config_path.parent / "task_queue.sqlite3")
        self._tasks: Dict[str, TaskState] = {}
        self._pending = deque()
        self._queue_stopped = False
        self.after_extraction = None
        self.protected_output_paths: Tuple[Path, ...] = application_paths(self.config_path)
        self.managed_provider: Callable[[], Tuple[Path, ...]] = tuple
        self.backups = LocalBackups(self.config_path.parent, settings.password_file)

    def get_settings(self) -> Dict[str, Any]:
        with self._lock:
            return settings_to_web_mapping(self._settings)

    def get_backend_status(self, force: bool = False) -> Dict[str, Any]:
        """静默检测 7-Zip，短时复用未变化的可执行文件版本。"""

        with self._lock:
            explicit_path = self._settings.seven_zip_path
        try:
            backend = self._backend_factory(explicit_path)
        except Exception as error:
            return {
                "available": False,
                "path": "",
                "version": "",
                "message": str(error) or "没有找到可用的 7-Zip",
            }

        executable = getattr(backend, "executable", None)
        if executable is None:
            return {
                "available": True,
                "path": "",
                "version": "测试后端",
                "message": "解压后端可用",
            }

        resolved = Path(executable).resolve(strict=False)
        try:
            metadata = resolved.stat()
            signature = (str(resolved), metadata.st_mtime_ns, metadata.st_size)
        except OSError:
            return {
                "available": False,
                "path": str(resolved),
                "version": "",
                "message": "7-Zip 可执行文件不存在或无法读取",
            }
        with self._backend_probe_lock:
            if (
                not force
                and self._backend_status_cache is not None
                and self._backend_status_signature == signature
                and time.monotonic() - self._backend_status_at < 300
            ):
                return dict(self._backend_status_cache)
            status = self._probe_backend_status(resolved)
            if status["available"]:
                self._backend_status_cache = dict(status)
                self._backend_status_signature = signature
                self._backend_status_at = time.monotonic()
            else:
                self._backend_status_cache = None
                self._backend_status_signature = None
            return status

    @staticmethod
    def _probe_backend_status(resolved: Path) -> Dict[str, Any]:
        """捕获版本输出时同时隐藏子进程，不依赖主程序是否有终端。"""

        version = "版本未知"
        try:
            completed = subprocess.run(
                [str(resolved)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
                **background_process_options(),
            )
            output = "\n".join(
                part for part in (completed.stdout, completed.stderr) if part
            )
            for line in output.splitlines():
                candidate = line.strip()
                if "7-Zip" in candidate or candidate.lower().startswith("p7zip"):
                    version = candidate[:160]
                    break
        except (OSError, subprocess.TimeoutExpired):
            return {
                "available": False,
                "path": str(resolved),
                "version": "",
                "message": "7-Zip 启动失败或版本读取超时，请重新检测",
            }
        return {
            "available": True,
            "path": str(resolved),
            "version": version,
            "message": "7-Zip 可以正常启动",
        }

    def parse_settings(self, data: Mapping[str, Any]) -> AppSettings:
        with self._lock:
            defaults = self._settings
        settings = settings_from_mapping(data, self.config_path.parent, defaults=defaults)
        if self._nas:
            self._nas.validate_extraction(settings)
        return settings

    def get_password_book(self) -> Dict[str, Any]:
        """读取只追加的明文密码列表，不向网页暴露文件路径。"""

        with self._lock:
            settings = self._settings
            content = load_password_text(settings.password_file)
        password_book = PasswordBook.from_text(content, include_no_password=False)
        try:
            statistics = self._password_statistics_overview(settings, content)
        except PasswordStatisticsError as error:
            # 统计库不可用不能阻止查看和添加明文密码。
            statistics = {"error": str(error), "entries": []}
        return {
            "content": content,
            "count": len(password_book),
            "passwords": [
                {"password": candidate.value, "source_line": candidate.source_line}
                for candidate in password_book
            ],
            "mode": "append_only",
            "statistics": statistics,
        }

    def _statistics_for(self, password_file: Path) -> PasswordStatistics:
        """按密码本位置缓存数据库仓库，避免每次刷新重复初始化表结构。"""

        database_path = password_file.expanduser().resolve().parent / "password_stats.sqlite3"
        with self._password_statistics_lock:
            if self._password_statistics is None or self._password_statistics.database_path != database_path:
                self._password_statistics = PasswordStatistics(database_path, self.config_path)
            return self._password_statistics

    def _password_statistics_overview(
        self, settings: AppSettings, content: str
    ) -> Dict[str, object]:
        candidates = tuple(PasswordBook.from_text(
            content, include_no_password=settings.try_empty_password,
        ))
        statistics = self._statistics_for(settings.password_file)
        return statistics.snapshot().to_mapping(candidates)

    def get_password_statistics(self) -> Dict[str, object]:
        """只刷新命中统计，不修改密码本或正在输入的新密码。"""

        with self._lock:
            settings = self._settings
            content = load_password_text(settings.password_file)
        return self._password_statistics_overview(settings, content)

    def save_password_weights(self, data: Mapping[str, Any]) -> Dict[str, object]:
        """持久化权重；下一次任务启动时使用新的排序规则。"""

        weights = PasswordWeights.from_mapping(data.get("weights"))
        with self._lock:
            password_file = self._settings.password_file
        self._statistics_for(password_file).save_weights(weights)
        return {"message": "排序权重已保存，下次任务生效", "statistics": self.get_password_statistics()}

    def password_statistics_paths(self) -> Tuple[Path, ...]:
        """无需打开数据库即可取得垃圾清理和监控应排除的路径。"""

        with self._lock:
            database_path = self._settings.password_file.expanduser().resolve().parent / "password_stats.sqlite3"
        return tuple(Path(str(database_path) + suffix) for suffix in ("", "-wal", "-shm", "-journal"))

    def save_password_book(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """只追加去重后的新密码，旧页面提交整本内容也不能覆盖已有条目。"""

        if "passwords" in data:
            values = data["passwords"]
            if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
                raise ValueError("新增密码必须是文本列表")
            for value in values:
                if not value or value.splitlines() != [value] or "\x00" in value:
                    raise ValueError("每个密码必须是非空的单行文本")
        else:
            # 兼容旧版网页的整本文本格式，但保留现有顺序且只追加新条目。
            content = data.get("content")
            values = [candidate.value for candidate in PasswordBook.from_text(
                content, include_no_password=False,
            )]
        if any(len(value.encode("utf-8")) > 1024 for value in values):
            raise ValueError("单个新增密码不能超过 1024 字节")
        if len("\n".join(values).encode("utf-8")) > MAX_PASSWORD_BOOK_BYTES:
            raise ValueError("新增密码内容不能超过 512 KB")
        appended = self.append_passwords(values)
        result = self.get_password_book()
        result.update({key: appended[key] for key in ("detected", "added", "existing")})
        result["message"] = (
            "已添加 {0} 个新密码，自动跳过 {1} 个已有密码".format(
                appended["added"], appended["existing"],
            ) if appended["added"] else "没有新密码，已有密码保持不变"
        )
        return result

    def append_passwords(self, values: Sequence[str]) -> Dict[str, int]:
        """把网页识别出的解压码安全去重后追加到当前密码本。"""

        candidates: List[str] = []
        seen = set()
        for raw_value in values:
            value = str(raw_value)
            if (
                not value
                or value in seen
                or value.splitlines() != [value]
                or "\x00" in value
                or len(value.encode("utf-8")) > 1024
            ):
                continue
            seen.add(value)
            candidates.append(value)
        # 桌面端、网页端可同时运行，追加前在跨进程锁内重新读取最新内容。
        with self._lock, SettingsFile(self.config_path).locked():
            content = load_password_text(self._settings.password_file)
            lines = content.splitlines()
            existing = set(lines)
            added = [value for value in candidates if value not in existing]
            if added:
                merged = lines + added
                normalized = "\n".join(merged) + "\n"
                count = save_password_text(
                    self._settings.password_file,
                    normalized,
                )
            else:
                count = len(
                    PasswordBook.from_text(
                        content,
                        include_no_password=False,
                    )
                )
        return {
            "detected": len(candidates),
            "added": len(added),
            "existing": len(candidates) - len(added),
            "count": count,
        }

    def save(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        settings = self.parse_settings(data)
        save_settings(settings, self.config_path)
        with self._lock:
            self._settings = settings
        return settings_to_web_mapping(settings)

    def start(self, data: Mapping[str, Any]) -> TaskState:
        settings = self.parse_settings(data)
        validate_for_run(settings)
        return self._start_with_settings(settings, persist_settings=True)

    def start_monitored_archives(self, archives: Sequence[Path]) -> str:
        """使用当前解压策略处理监控候选，但不覆盖持久化扫描目录。"""

        normalized = tuple(absolute_path(path) for path in archives)
        if not normalized:
            raise ValueError("没有可处理的监控压缩包")
        with self._lock:
            base = self._settings
        settings = replace(
            base,
            target_path=normalized[0],
            target_paths=normalized,
        )
        validate_for_run(settings)
        return self._start_with_settings(
            settings,
            persist_settings=False,
            allow_queue=True,
        ).task_id

    def protected_paths(self) -> Tuple[Path, ...]:
        """本次任务的固定路径和最新隔离目录，不改变用户的持久化目录开关。"""

        return (*self.protected_output_paths, *self.managed_provider())

    def get_settings_model(self) -> AppSettings:
        """为同一进程内的监控服务提供不可变配置快照。"""

        with self._lock:
            return self._settings

    def _start_with_settings(
        self,
        settings: AppSettings,
        persist_settings: bool,
        allow_queue: bool = False,
    ) -> TaskState:
        """统一创建网页手动任务和监控任务。"""

        if self._nas:
            self._nas.validate_extraction(settings)
        with self._lock:
            if not allow_queue and self._local_action_running:
                raise TaskConflictError("已有文件整理正在运行，请等待完成")
            if not allow_queue and self._current_task is not None and self._current_task.status in (
                "preparing",
                "running",
                "pausing",
                "paused",
            ):
                raise TaskConflictError("已有任务正在运行，请先等待或停止当前任务")
            if persist_settings:
                save_settings(settings, self.config_path)
            task = TaskState()
            self.queue.add(task.queue_id, {**settings_to_web_mapping(settings), "password_file": str(settings.password_file)})
            task.set_status("queued")
            self._tasks[task.task_id] = task
            self._pending.append((task, settings, False))
            if persist_settings:
                self._settings = settings
            if not allow_queue:
                self._queue_stopped = False
            self._dispatch_locked()
        return task

    def _dispatch_locked(self) -> None:
        """持有控制器锁时启动下一项，始终只允许一个文件处理任务运行。"""

        if self._local_action_running or self._queue_stopped or not self._pending or (self._current_task is not None and self._current_task.status in ("preparing", "running", "paused", "pausing")):
            return
        task, settings, resume = self._pending.popleft()
        self._current_task = task
        # 保留近期任务供重连，长期结果从历史库读取，避免常驻 NAS 内存随任务数增长。
        finished = [key for key, item in self._tasks.items() if item.status in ("completed", "cancelled", "error", "removed")]
        for key in finished[:-12]:
            self._tasks.pop(key, None)
        task.set_status("preparing")
        self.queue.state(task.queue_id, "preparing")
        task.thread = threading.Thread(target=self._run_task, args=(task, settings, resume), name="tool-unrar-web-worker", daemon=True)
        task.thread.start()

    def enqueue(self, data: Mapping[str, Any]) -> TaskState:
        settings = self.parse_settings(data)
        validate_for_run(settings)
        return self._start_with_settings(settings, persist_settings=False, allow_queue=True)

    def queue_overview(self) -> Dict[str, object]:
        with self._lock:
            active = self._current_task
            return {**self.queue.overview(), "active_task_id": active.task_id if active is not None and active.status in ("preparing", "running", "paused", "pausing") else "", "stopped": self._queue_stopped}

    def local_action(self, action):
        """文件修改期间阻止其他处理，进度和配置读取仍可并行。"""

        with self._lock:
            if self._local_action_running:
                raise TaskConflictError("已有文件整理正在运行，请等待完成")
            if self._current_task is not None and self._current_task.status in ("preparing", "running", "paused", "pausing"):
                raise TaskConflictError("请先完成或停止解压任务，再执行文件整理或撤销")
            self._local_action_running = True
        try:
            return action()
        finally:
            with self._lock:
                self._local_action_running = False
                self._dispatch_locked()

    def remember_website_passwords(self, url: str, values: Sequence[str]) -> None:
        settings = self.get_settings_model()
        self._statistics_for(settings.password_file).remember_website(url, values)

    def remove_queued(self, queue_id: str) -> Dict[str, object]:
        with self._lock:
            if self._current_task is not None and self._current_task.queue_id == queue_id and self._current_task.status in ("preparing", "running", "paused", "pausing"):
                raise ValueError("当前任务正在运行，请使用停止任务")
            record = self.queue.get(queue_id, include_items=False)
            if record["state"] not in ("queued", "interrupted", "cancelled", "error"):
                raise ValueError("该任务不能移出队列")
            for waiting, _, _ in self._pending:
                if waiting.queue_id == queue_id:
                    waiting.set_status("removed")
            self._pending = deque(item for item in self._pending if item[0].queue_id != queue_id)
            self.queue.state(queue_id, "removed", "已手动移出队列，不会执行文件操作")
        return {"message": "已移出队列，文件保持不变"}

    def pause(self, task_id: str) -> Dict[str, object]:
        with self._lock:
            task = self._current_task
            if task is None or task.task_id != task_id or task.status not in ("preparing", "running", "pausing", "paused"):
                raise ValueError("当前没有可暂停的任务")
            if task.pause_gate.requested.is_set():
                return task.snapshot()
            task.pause_gate.requested.set()
            task.set_status("pausing")
            self.queue.state(task.queue_id, "pausing")
            task.append_event({"kind": "pause_requested", "message": "当前压缩包完成后暂停"})
        return task.snapshot()

    def resume_queue(self, task_id: str = "") -> Dict[str, object]:
        with self._lock:
            active = self._current_task
            if active is not None and active.status in ("preparing", "running", "paused", "pausing"):
                if task_id and task_id not in (active.task_id, active.queue_id):
                    raise TaskConflictError("请先完成或停止当前任务")
                active.pause_gate.requested.clear()
                active.set_status("running")
                self.queue.state(active.queue_id, "running")
                active.append_event({"kind": "task_resumed", "message": "已继续处理队列"})
                self._queue_stopped = False
                return {"task_id": active.task_id, "message": "已继续任务"}
            scheduled = {task.queue_id for task, _, _ in self._pending}
            ids = [task_id] if task_id else [
                item["id"] for item in reversed(self.queue.overview()["tasks"])
                if item["state"] in ("queued", "interrupted", "cancelled")
            ]
            prepared = []
            for key in ids:
                record = self.queue.get(key, include_items=False)
                if record["state"] not in ("queued", "interrupted", "cancelled", "error"):
                    raise ValueError("该任务已经完成，不能重复续跑")
                if record["id"] in scheduled:
                    continue
                settings = settings_from_mapping(record["settings"], self.config_path.parent, defaults=self._settings)
                if self._nas:
                    self._nas.validate_extraction(settings)
                if not settings.password_file.is_file():
                    raise ValueError("密码本不存在，无法继续任务")
                resume = bool(record["checkpoint"].get("initialized"))
                if not resume:
                    validate_for_run(settings)
                prepared.append((record, settings, resume))
            for record, settings, resume in prepared:
                task = TaskState()
                task.queue_id = record["id"]
                task.set_status("queued")
                self._tasks[task.task_id] = task
                self.queue.state(task.queue_id, "queued")
                self._pending.append((task, settings, resume))
            self._queue_stopped = False
            self._dispatch_locked()
            return {"task_id": self._current_task.task_id if self._current_task else "", "message": "已继续未完成任务"}

    def retry_failed(self, run_id: str) -> Dict[str, object]:
        paths = self._history.failed_archives(run_id)
        if not paths:
            raise ValueError("没有仍然存在的失败压缩包可重试")
        tasks = []
        base = self.get_settings_model()
        excluded = PathExclusions(base.disabled_target_paths)
        paths = tuple(path for path in paths if not excluded.contains(path))
        if not paths:
            raise ValueError("失败压缩包所在路径均已关闭，请先启用后重试")
        for offset in range(0, len(paths), 50):
            chunk = paths[offset:offset + 50]
            settings = replace(base, target_path=chunk[0], target_paths=chunk)
            validate_for_run(settings)
            tasks.append(self._start_with_settings(settings, persist_settings=False, allow_queue=True).task_id)
        return {"task_ids": tasks, "total": len(paths), "message": "已将 {0} 个失败压缩包加入队列，不重新扫描整个目录".format(len(paths))}

    def _restore_plan(self, task: TaskState):
        """文件内容核对可能需要较长时间，在工作线程内执行，允许查询进度或停止。"""

        started = time.monotonic()
        last = started - 1

        def progress(path: Path, index: int, total: int) -> None:
            nonlocal last
            now = time.monotonic()
            if now - last < 0.3 and index != total:
                return
            last = now
            task.append_event({"kind": "scan_progress", "scan": {
                "stage": "正在核对已完成项目", "files": index - 1, "archives": 0,
                "elapsed": now - started, "path": str(path), "check_total": total,
            }})

        try:
            return self.queue.resume_plan(
                task.queue_id, cancelled=lambda: task.cancellation.is_cancelled, progress=progress,
            )
        except InterruptedError:
            if not task.cancellation.is_cancelled:
                raise
            # 服务层会直接返回取消状态，不会用空列表覆盖已有检查点。
            return ()

    def _run_task(self, task: TaskState, settings: AppSettings, resume: bool = False) -> None:
        try:
            self._history.start_run(task.task_id, settings.scan_targets)
            with self._lock:
                if task.status == "preparing":
                    task.set_status("running")
                    self.queue.state(task.queue_id, "running")
            backend = self._backend_factory(settings.seven_zip_path)
            password_book = PasswordBook.from_file(
                settings.password_file,
                include_no_password=settings.try_empty_password,
            )
            plan = self._restore_plan(task) if resume else None
            if self._nas and plan:
                for path, _ in plan:
                    if task.cancellation.is_cancelled:
                        break
                    self._nas.check_scan_path(path)
            summary = BatchExtractionService(
                backend,
                scanner=self.archive_scanner,
                config_path=self.config_path,
                scan_cache=getattr(self, "scan_cache", None),
                protected_output_paths=self.protected_paths(),
            ).run(
                settings=settings,
                password_book=password_book,
                cancellation=task.cancellation,
                callback=lambda event: self._record_event(task, event),
                initial_queue=plan,
                before_archive=lambda: self._wait_at_boundary(task),
                checkpoint_writer=self.queue.writer(task.queue_id),
                restored_generated_count=int(self.queue.get(task.queue_id, include_items=False)["checkpoint"].get("generated_count", 0)),
            )
            needs_workflow = settings.workflow_cleanup or settings.workflow_flatten or settings.workflow_empty
            if not summary.interrupted and self.after_extraction is not None and needs_workflow:
                if self._wait_at_boundary(task):
                    completed = self.queue.get(task.queue_id)["checkpoint"].get("completed", [])
                    latest = {item["path"]: item for item in completed}
                    task.workflow_outputs = [item["output"] for item in latest.values() if item["status"] == "success" and item["output"]]
                    task.workflow_failures = [item["path"] for item in latest.values() if item["status"] != "success"]
                    task.record_workflow_event = lambda event: self.queue.record_workflow(task.queue_id, event)
                    self.after_extraction(task, settings, summary)
                else:
                    summary = replace(summary, interrupted=True)
            try:
                self._history.complete_run(task.task_id, summary)
            except ExtractionHistoryError as error:
                self._append_history_warning(task, error)
            task.complete(summary)
            self.queue.state(task.queue_id, task.status)
        except Exception as error:
            message = str(error) or error.__class__.__name__
            try:
                self._history.fail_run(task.task_id, message)
            except ExtractionHistoryError as history_error:
                self._append_history_warning(task, history_error)
            task.fail(message)
            self.queue.state(task.queue_id, "error", message)
        finally:
            try:
                self.backups.maybe_backup()
            except Exception as error:
                task.append_event({"kind": "backup_warning", "message": "自动备份失败：{0}".format(error)})
            with self._lock:
                self._dispatch_locked()

    def _wait_at_boundary(self, task: TaskState) -> bool:
        def paused():
            with self._lock:
                if task.status == "pausing" and task.pause_gate.requested.is_set() and not task.cancellation.is_cancelled:
                    task.set_status("paused")
                    self.queue.state(task.queue_id, "paused")
                    task.append_event({"kind": "task_paused", "message": "任务已暂停，当前文件已处理完成"})
        return task.pause_gate.wait(lambda: task.cancellation.is_cancelled, paused)

    def _record_event(self, task: TaskState, event: ExtractionEvent) -> None:
        """同步实时事件，并把每个压缩包的最终结果写入数据库。"""

        task.append_event(extraction_event_to_mapping(event))
        if event.kind is not EventKind.ARCHIVE_COMPLETED or event.result is None:
            return
        try:
            self._history.record_result(task.task_id, event.current, event.result)
        except ExtractionHistoryError as error:
            self._append_history_warning(task, error)

    @staticmethod
    def _append_history_warning(
        task: TaskState,
        error: ExtractionHistoryError,
    ) -> None:
        """数据库异常不打断解压，但会明确显示持久化失败。"""

        task.append_event(
            {
                "kind": "history_warning",
                "message": "运行记录写入数据库失败：{0}".format(error),
            }
        )

    def get_history(self, limit: int = 12) -> Dict[str, object]:
        """返回最近的持久化任务和压缩包结果。"""

        return self._history.to_mapping(limit)

    def history_page(self, query: Mapping[str, list[str]]) -> Dict[str, object]:
        def field(name, default=""):
            return query.get(name, [default])[0]

        return self._history.page(
            field("view"), limit=int(field("limit", "12")), offset=int(field("offset", "0")),
            query=field("q"), since=field("since"), status=field("status", "all"), run_id=field("run_id"),
        )

    def get_run_headers(self, limit: int) -> list[dict]:
        return self._history.run_headers(limit)

    def get_task(self, task_id: str, after_sequence: int = 0) -> Dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise KeyError("任务不存在或已失效")
        return task.snapshot(after_sequence)

    def cancel(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            task = self._current_task
        if task is None or task.task_id != task_id:
            raise KeyError("任务不存在或已失效")
        task.cancellation.cancel()
        with self._lock:
            self._queue_stopped = True
        task.append_event({"kind": "cancel_requested", "message": "正在停止任务……"})
        return task.snapshot()

    def cancel_current(self) -> None:
        with self._lock:
            task = self._current_task
            self._queue_stopped = True
        if task is not None and task.status in ("preparing", "running", "paused", "pausing"):
            task.cancellation.cancel()
            if task.thread is not None:
                task.thread.join(timeout=3)


class CleanupScanBatch:
    """保存一次多目录扫描的服务端快照。"""

    def __init__(
        self,
        targets: Sequence[Path],
        scans: Sequence[CleanupScan],
        ignored_targets: Sequence[Path] = (),
        warnings: Sequence[str] = (),
        truncated: bool = False,
        scan_id: Optional[str] = None,
    ) -> None:
        self.scan_id = scan_id or uuid.uuid4().hex
        self.targets = tuple(targets)
        self.scans = tuple(scans)
        self.ignored_targets = tuple(ignored_targets)
        self.warnings = tuple(warnings)
        self.truncated = truncated or any(scan.truncated for scan in self.scans)

    def candidate_ids(self) -> set:
        """返回批次内所有候选项编号，用于拒绝客户端伪造路径。"""

        return {
            candidate.candidate_id
            for scan in self.scans
            for candidate in scan.candidates
        }

    def to_mapping(self) -> Dict[str, Any]:
        """生成包含来源目录的网页扫描结果。"""

        candidates: List[Dict[str, Any]] = []
        warnings = list(self.warnings)
        for scan in self.scans:
            for candidate in scan.candidates:
                item = candidate.to_mapping()
                item["root_path"] = str(scan.target)
                candidates.append(item)
            warnings.extend(
                "{0}：{1}".format(scan.target, warning)
                for warning in scan.warnings
            )
        return {
            "scan_id": self.scan_id,
            "target_path": str(self.targets[0]) if self.targets else "",
            "target_paths": [str(target) for target in self.targets],
            "ignored_target_paths": [
                str(target) for target in self.ignored_targets
            ],
            "candidates": candidates,
            "total_count": len(candidates),
            "total_size": sum(
                candidate.size
                for scan in self.scans
                for candidate in scan.candidates
            ),
            "warnings": warnings,
            "truncated": self.truncated,
            "download_count": sum(candidate.download_evidence is not None for scan in self.scans for candidate in scan.candidates),
            "download_protected_count": sum(scan.download_protected_count for scan in self.scans),
        }


class CleanupWebController:
    """连接垃圾清理网页接口、规则文件、样本库和安全扫描快照。"""

    def __init__(
        self,
        rule_path: Path | SettingsSection,
        junk_library: JunkLibrary,
        initial_target: Optional[Path] = None,
        service: Optional[CleanupService] = None,
        managed_paths: Sequence[Path] = (),
    ) -> None:
        self._store = CleanupRuleStore(rule_path)
        self._junk_library = junk_library
        self._quarantine_manager = QuarantineManager(junk_library)
        self._service = service or CleanupService()
        self._managed_paths = tuple(Path(path) for path in managed_paths)
        self._initial_target = initial_target
        self._latest_scan: Optional[CleanupScanBatch] = None
        self._preview_scan_id = ""
        self._preview_started = 0.0
        self._preview_candidates: Dict[Tuple[Path, Path], Tuple[CleanupCandidate, Dict[str, Any]]] = {}
        self._thumbnail_renderer = ThumbnailRenderer()
        self._lock = threading.Lock()
        try:
            self._rules = self._store.load()
            self._load_warning = ""
        except CleanupError as error:
            self._rules = CleanupRules()
            self._load_warning = str(error)

    def image_preview(self, scan_id: str, candidate_id: str, edge: int = 160) -> bytes:
        """只接受当前扫描内的候选编号，不能提交任意本地文件路径。"""

        with self._lock:
            batch = self._latest_scan
            preview = self._preview_scan_id == scan_id and bool(scan_id)
            if preview and time.monotonic() - self._preview_started <= SCAN_TTL_SECONDS:
                candidate = next((item for item, _ in self._preview_candidates.values()
                                  if item.candidate_id == candidate_id), None)
                if candidate is None:
                    raise KeyError("图片不属于当前扫描候选")
            elif batch is None or batch.scan_id != scan_id:
                raise KeyError("图片预览对应的扫描已失效，请重新扫描")
            else:
                selected = next(((scan, candidate) for scan in batch.scans for candidate in scan.candidates
                                 if candidate.candidate_id == candidate_id), None)
                if selected is None:
                    raise KeyError("图片不属于当前扫描候选")
                scan, candidate = selected
                if time.monotonic() - scan.created_at > SCAN_TTL_SECONDS:
                    raise KeyError("图片预览对应的扫描已过期")
        content = self._thumbnail_renderer.render(candidate, edge)
        with self._lock:
            if not (self._preview_scan_id == scan_id or
                    (self._latest_scan is not None and self._latest_scan.scan_id == scan_id)):
                raise KeyError("扫描已变化，请重新扫描后再预览")
        return content

    def _publish_candidate(self, *, root: Path, path: Path, fingerprint: tuple, kind: str, size: int,
                           matched_rule: str, match_source: str, download: Optional[dict] = None) -> None:
        """按来源目录与路径合并候选，保持编号和已显示条目稳定。"""

        with self._lock:
            key = (root, path)
            previous = self._preview_candidates.get(key)
            if previous is None and len(self._preview_candidates) >= MAX_CANDIDATES:
                return
            if previous and previous[0].fingerprint != fingerprint:
                previous = None
            candidate = CleanupCandidate(uuid.uuid4().hex if previous is None else previous[0].candidate_id,
                                         path, str(path.relative_to(root)), kind, size, matched_rule, fingerprint, match_source)
            item = candidate.to_mapping()
            if previous:
                old, old_item = previous
                if old.match_source == "sample" or (old.match_source == "rule" and match_source == "download"):
                    candidate = replace(candidate, matched_rule=old.matched_rule, match_source=old.match_source)
                    item = candidate.to_mapping()
                if old_item.get("download"):
                    item["download"] = old_item["download"]
            if download:
                merged = dict(download)
                old_download = item.get("download", {})
                for field in ("categories", "reasons", "details"):
                    merged[field] = list(dict.fromkeys(old_download.get(field, []) + download.get(field, [])))
                merged["sha256"] = download.get("sha256") or old_download.get("sha256", "")
                item["download"] = merged
            item.update(root_path=str(root), preview_scan_id=self._preview_scan_id)
            self._preview_candidates[key] = (candidate, item)
        report_candidate_update(item)

    def get_rules(self) -> Dict[str, Any]:
        targets = self._junk_library.get_cleanup_target_paths(
            self._initial_target
        )
        with self._lock:
            payload = self._rules.to_mapping()
            payload["target_paths"] = [str(target) for target in targets]
            payload["target_path"] = str(targets[0]) if targets else ""
            payload["disabled_target_paths"] = [str(path) for path in self._junk_library.get_cleanup_disabled_paths()]
            payload["warning"] = self._load_warning
            return payload

    def save_rules(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        rules = CleanupRules.from_mapping(data)
        target_paths = self._target_paths_from_data(data, required=False)
        previous_paths = self._junk_library.get_cleanup_target_paths(self._initial_target)
        previous_disabled = self._junk_library.get_cleanup_disabled_paths()
        disabled = disabled_paths_from_data(data.get("disabled_target_paths", previous_disabled))
        if target_paths is None:
            target_paths = self._junk_library.get_cleanup_target_paths(
                self._initial_target
            )
        target_paths = self._junk_library.set_cleanup_target_paths(target_paths, disabled)
        self._store.save(rules)
        with self._lock:
            self._rules = rules
            self._load_warning = ""
            if target_paths != previous_paths or disabled != previous_disabled:
                self._latest_scan = None
        payload = rules.to_mapping()
        payload["target_paths"] = [str(target) for target in target_paths]
        payload["target_path"] = str(target_paths[0]) if target_paths else ""
        payload["disabled_target_paths"] = [str(path) for path in disabled]
        return payload

    @staticmethod
    def _path_key(path: Path) -> str:
        """生成适合当前平台比较的规范化路径键。"""

        return os.path.normcase(str(path.resolve(strict=False)))

    @classmethod
    def _path_contains(cls, parent: Path, candidate: Path) -> bool:
        """判断候选路径是否等于父路径或位于父路径内部。"""

        parent_key = cls._path_key(parent)
        candidate_key = cls._path_key(candidate)
        try:
            return os.path.commonpath((parent_key, candidate_key)) == parent_key
        except ValueError:
            return False

    @classmethod
    def _target_paths_from_data(
        cls,
        data: Mapping[str, Any],
        required: bool,
    ) -> Optional[Tuple[Path, ...]]:
        """兼容新旧字段并解析每行一个目录的路径列表。"""

        if "target_paths" in data:
            raw_value = data.get("target_paths")
        elif "target_path" in data:
            raw_value = data.get("target_path")
        elif required:
            raise ValueError("请至少添加一个待清理文件夹")
        else:
            return None

        if isinstance(raw_value, str):
            raw_items: Sequence[Any] = raw_value.splitlines()
        elif isinstance(raw_value, Sequence) and not isinstance(
            raw_value, (bytes, bytearray)
        ):
            raw_items = raw_value
        else:
            raise ValueError("待清理目录必须是文本或文本列表")

        paths: List[Path] = []
        seen = set()
        for raw_item in raw_items:
            if not isinstance(raw_item, str):
                raise ValueError("待清理目录列表中的每一项都必须是文本")
            for value in raw_item.splitlines():
                path_text = value.strip()
                if not path_text:
                    continue
                if "\x00" in path_text:
                    raise ValueError("待清理目录包含不支持的控制字符")
                try:
                    path = Path(path_text).expanduser().resolve(strict=False)
                except (OSError, RuntimeError) as error:
                    raise ValueError("待清理目录路径无效") from error
                key = cls._path_key(path)
                if key in seen:
                    continue
                seen.add(key)
                paths.append(path)
                if len(paths) > MAX_CLEANUP_TARGETS:
                    raise ValueError(
                        "待清理目录最多允许 {0} 个".format(
                            MAX_CLEANUP_TARGETS
                        )
                    )
        if required and not paths:
            raise ValueError("请至少添加一个待清理文件夹")
        return tuple(paths)

    def _validate_scan_targets(
        self,
        targets: Sequence[Path],
        collapse_nested: bool,
    ) -> Tuple[Tuple[Path, ...], Tuple[Path, ...]]:
        """校验扫描目录并折叠父子重叠路径。"""

        quarantine = self._junk_library.get_quarantine_directory()
        validated: List[Path] = []
        seen = set()
        for target in targets:
            resolved = validate_cleanup_target(target)
            key = self._path_key(resolved)
            if key in seen:
                continue
            if self._path_contains(quarantine, resolved):
                raise CleanupSafetyError(
                    "待清理目录不能是垃圾文件夹本身或其子目录：{0}".format(
                        resolved
                    )
                )
            seen.add(key)
            validated.append(resolved)

        if not collapse_nested:
            return tuple(validated), ()

        effective: List[Path] = []
        ignored: List[Path] = []
        for target in sorted(
            validated,
            key=lambda path: (len(path.parts), self._path_key(path)),
        ):
            if any(
                self._path_contains(parent, target) for parent in effective
            ):
                ignored.append(target)
            else:
                effective.append(target)
        return tuple(effective), tuple(ignored)

    def get_library(self) -> Dict[str, object]:
        """读取样本特征、隔离目录和最近清理日志。"""

        return self._junk_library.to_mapping()

    def save_library_settings(self, data: Mapping[str, Any]) -> Dict[str, object]:
        """持久化统一垃圾文件夹位置。"""

        value = data.get("quarantine_directory")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("请填写垃圾文件夹位置")
        directory = self._junk_library.set_quarantine_directory(
            Path(value.strip())
        )
        return {
            "message": "垃圾文件夹设置已保存",
            "quarantine_directory": str(directory),
        }

    def get_quarantine(self) -> Dict[str, Any]:
        """读取垃圾文件夹容量、项目列表和最近管理日志。"""

        return self._quarantine_manager.scan()

    def open_quarantine_directory(self) -> Dict[str, str]:
        """使用系统文件管理器打开当前已保存的垃圾文件夹。"""

        directory = self._junk_library.get_quarantine_directory()
        NativeDirectoryOpener.open(directory)
        return {
            "message": "已在系统文件管理器中打开垃圾文件夹",
            "directory": str(directory),
        }

    def save_quarantine_retention(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """保存过期清理所使用的保留天数。"""

        value = data.get("retention_days")
        if isinstance(value, bool):
            raise ValueError("保留天数必须是整数")
        return self._quarantine_manager.save_retention_days(value)

    @staticmethod
    def _quarantine_selection(data: Mapping[str, Any]) -> Tuple[str, Sequence[str]]:
        """解析垃圾文件夹快照编号和选中项目编号。"""

        snapshot_id = data.get("snapshot_id")
        item_ids = data.get("item_ids")
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise ValueError("垃圾文件夹列表已失效，请刷新后重试")
        if not isinstance(item_ids, Sequence) or isinstance(
            item_ids,
            (str, bytes, bytearray),
        ):
            raise ValueError("垃圾文件夹项目编号格式不正确")
        return snapshot_id, tuple(str(item_id) for item_id in item_ids)

    def restore_quarantine_items(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """恢复垃圾文件夹中的选中项目。"""

        snapshot_id, item_ids = self._quarantine_selection(data)
        return self._quarantine_manager.restore(snapshot_id, item_ids)

    def delete_quarantine_items(
        self,
        data: Mapping[str, Any],
        expired: bool = False,
    ) -> Dict[str, Any]:
        """永久删除选中项目，或只删除达到保留天数的项目。"""

        snapshot_id, item_ids = self._quarantine_selection(data)
        return self._quarantine_manager.delete(
            snapshot_id,
            item_ids,
            expired=expired,
        )

    def add_sample(
        self,
        file_name: str,
        mime_type: str,
        stream: BinaryIO,
        file_size: int,
    ) -> Dict[str, object]:
        """把浏览器上传样本复制到垃圾文件夹并学习精确特征。"""

        signature, created, stored_path, storage_action = (
            self._junk_library.store_uploaded_sample(
                file_name,
                mime_type,
                stream,
                file_size,
            )
        )
        return {
            "message": (
                "垃圾样本已复制到垃圾文件夹并加入特征库"
                if created
                else "样本文件已保存，相同特征记录已更新"
            ),
            "created": created,
            "stored_path": str(stored_path),
            "storage_action": storage_action,
            "signature": signature.to_mapping(),
            "signature_count": self._junk_library.signature_count(),
        }

    def add_local_samples(
        self,
        file_paths: Sequence[str],
    ) -> Dict[str, object]:
        """批量学习选中的本地文件，不移动原文件。"""

        if len(file_paths) > MAX_JUNK_SAMPLE_FILES:
            raise ValueError(
                "一次最多选择 {0} 个垃圾文件".format(
                    MAX_JUNK_SAMPLE_FILES
                )
            )
        if not file_paths:
            return {
                "message": "已取消选择",
                "cancelled": True,
                "selected_count": 0,
                "succeeded_count": 0,
                "created_count": 0,
                "updated_count": 0,
                "failed_count": 0,
                "errors": [],
                "items": [],
                "signature_count": self._junk_library.signature_count(),
            }

        selected_paths: List[Path] = []
        seen = set()
        for raw_path in file_paths:
            path = Path(raw_path).expanduser()
            try:
                key = self._path_key(path)
            except (OSError, RuntimeError) as error:
                raise ValueError("选择的垃圾文件路径无效") from error
            if key in seen:
                continue
            seen.add(key)
            selected_paths.append(path)

        created_count = 0
        updated_count = 0
        errors: List[str] = []
        items: List[Dict[str, object]] = []
        for path in selected_paths:
            try:
                signature, created = self._junk_library.register_local_file(
                    path
                )
                if created:
                    created_count += 1
                else:
                    updated_count += 1
                items.append(
                    {
                        "name": signature.sample_name,
                        "signature_id": signature.signature_id,
                        "created": created,
                    }
                )
            except CleanupError as error:
                errors.append("{0}：{1}".format(path.name or "未命名文件", error))

        succeeded_count = len(items)
        failed_count = len(errors)
        return {
            "message": (
                "已学习 {0} 个垃圾文件特征".format(succeeded_count)
                if succeeded_count
                else "所选文件均未能加入垃圾特征库"
            ),
            "cancelled": False,
            "selected_count": len(selected_paths),
            "succeeded_count": succeeded_count,
            "created_count": created_count,
            "updated_count": updated_count,
            "failed_count": failed_count,
            "errors": errors,
            "items": items,
            "signature_count": self._junk_library.signature_count(),
        }

    def remove_sample(self, data: Mapping[str, Any]) -> Dict[str, object]:
        """删除用户指定的垃圾样本特征。"""

        signature_id = data.get("signature_id")
        if isinstance(signature_id, bool):
            raise ValueError("垃圾样本编号无效")
        try:
            normalized_id = int(signature_id)
        except (TypeError, ValueError) as error:
            raise ValueError("垃圾样本编号无效") from error
        self._junk_library.remove_signature(normalized_id)
        return {
            "message": "垃圾样本特征已删除",
            "signature_count": self._junk_library.signature_count(),
        }

    def scan(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        """实时预览只能看图和选择；清理仍必须等待完整快照生成。"""

        preview_id = uuid.uuid4().hex
        with self._lock:
            if self._preview_scan_id:
                raise CleanupSafetyError("已有垃圾扫描进行中，请等待完成")
            self._preview_scan_id = preview_id
            self._preview_started = time.monotonic()
            self._preview_candidates = {}
        try:
            with observe_candidates(self._publish_candidate):
                return self._scan(data, preview_id)
        finally:
            with self._lock:
                self._preview_scan_id = ""
                self._preview_candidates = {}

    def preview_context(self) -> Dict[str, Any]:
        return {
            "rules": self.get_rules(),
            "library": self._junk_library.signature_revision(),
            "quarantine": str(self._junk_library.get_quarantine_directory()),
        }

    def can_reuse_scan(self, scan_id: str) -> bool:
        with self._lock:
            batch = self._latest_scan
            return bool(not self._preview_scan_id and batch and batch.scan_id == scan_id
                        and all(time.monotonic() - scan.created_at <= SCAN_TTL_SECONDS for scan in batch.scans))

    def _scan(self, data: Mapping[str, Any], preview_id: str) -> Dict[str, Any]:
        requested_targets = self._target_paths_from_data(data, required=True)
        if requested_targets is None:
            raise ValueError("请至少添加一个待清理文件夹")
        disabled = disabled_paths_from_data(data.get("disabled_target_paths", self._junk_library.get_cleanup_disabled_paths()))
        excluded = PathExclusions(disabled)
        active_targets = tuple(path for path in requested_targets if not excluded.contains(path))
        if not active_targets:
            raise ValueError("请至少添加并启用一个待清理文件夹")
        rules = CleanupRules.from_mapping(data)
        download_only = data.get("download_only", False)
        if not isinstance(download_only, bool):
            raise CleanupRuleError("下载识别预览选项必须是布尔值")
        media_only = data.get("media_only", False)
        if not isinstance(media_only, bool) or (media_only and download_only):
            raise CleanupRuleError("请选择一种扫描方式")
        if media_only and not rules.download.media_active:
            raise CleanupRuleError("请启用下载识别，并勾选至少一项广告或水印识别方式")
        if download_only and not rules.download.active:
            raise CleanupRuleError("请先启用下载附带垃圾识别，并勾选至少一种识别方式")
        signature_catalog = self._junk_library.build_catalog()
        if (
            not rules.file_patterns
            and not rules.directory_patterns
            and signature_catalog.count == 0
            and not rules.download.active and not media_only
        ):
            raise CleanupRuleError("请配置名称规则、上传垃圾样本或启用下载附带垃圾识别")
        targets, ignored_targets = self._validate_scan_targets(
            active_targets,
            collapse_nested=rules.recursive,
        )
        if not targets:
            raise ValueError("请至少添加一个可扫描的待清理文件夹")
        self._junk_library.set_cleanup_target_paths(requested_targets, disabled)

        scans: List[CleanupScan] = []
        warnings: List[str] = []
        remaining = MAX_CANDIDATES
        truncated = False
        excluded_paths = (
            self._junk_library.managed_paths() + self._managed_paths + disabled
        )
        scan_rules = replace(rules, file_patterns=(), directory_patterns=()) if download_only or media_only else rules
        with self._lock:
            self._latest_scan = None
        prepared_scans = self._service.scan_many(
            targets, scan_rules,
            signature_matcher=None if download_only or media_only else signature_catalog,
            excluded_paths=excluded_paths,
            **({"media_only": True} if media_only else {}),
        )
        for index, current in enumerate(prepared_scans):
            # 最终复核可能剔除变化文件；只对仍然有效的项目沿用预览编号。
            current = replace(current, candidates=tuple(
                replace(item, candidate_id=self._preview_candidates[(current.target, item.path)][0].candidate_id)
                if (current.target, item.path) in self._preview_candidates else item for item in current.candidates))
            if remaining <= 0:
                truncated = True
                warnings.append(
                    "候选项已达到全局安全上限，后续目录未继续扫描"
                )
                break
            if len(current.candidates) > remaining:
                candidates = current.candidates[:remaining]
                current = CleanupScan(
                    scan_id=current.scan_id,
                    target=current.target,
                    candidates=candidates,
                    total_size=sum(item.size for item in candidates),
                    warnings=current.warnings,
                    truncated=True,
                    created_at=current.created_at,
                    download_protected_count=current.download_protected_count,
                    media_stats=current.media_stats,
                )
                truncated = True
            scans.append(current)
            remaining -= len(current.candidates)
            truncated = truncated or current.truncated
            if remaining == 0 and index < len(targets) - 1:
                truncated = True
                warnings.append(
                    "候选项已达到全局安全上限，后续目录未继续扫描"
                )
                break

        scan = CleanupScanBatch(
            targets=targets,
            scans=scans,
            ignored_targets=ignored_targets,
            warnings=warnings,
            truncated=truncated,
            scan_id=preview_id,
        )
        with self._lock:
            self._latest_scan = scan
            self._rules = rules
        result = scan.to_mapping()
        if media_only:
            result["media_stats"] = scans[0].media_stats
        return result

    def clean_learned_outputs(self, roots: Sequence[Path], excluded_paths: Sequence[Path] = ()) -> Dict[str, int]:
        """自动流程只清理精确样本命中，不修改手动扫描快照或名称规则。"""

        catalog = self._junk_library.build_catalog()
        total = failed = 0
        if not catalog.count:
            return {"succeeded": 0, "failed": 0}
        for root in roots:
            if PathExclusions(excluded_paths).contains(root):
                continue
            validate_cleanup_target(root)
            # 自动清理始终仅匹配精确样本，不继承手动预览的推测识别默认值。
            scan = self._service.scan(root, CleanupRules((), (), True, DownloadJunkOptions(enabled=False)), signature_matcher=catalog,
                                      excluded_paths=self._junk_library.managed_paths() + self._managed_paths + tuple(excluded_paths))
            ids = [item.candidate_id for item in scan.candidates if item.match_source == "library"]
            if not ids:
                # 兼容样本匹配器的持久化来源标记。
                ids = [item.candidate_id for item in scan.candidates if item.signature_id is not None]
            if ids:
                summary = self._service.clean(scan, ids, quarantine_directory=self._junk_library.get_quarantine_directory(), journal=self._junk_library)
                total += summary.moved
                failed += summary.failed
        return {"succeeded": total, "failed": failed}

    def clean(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        scan_id = str(data.get("scan_id", ""))
        selected_ids = data.get("selected_ids")
        if not isinstance(selected_ids, list):
            raise ValueError("选中项目必须是列表")
        with self._lock:
            if self._preview_scan_id:
                raise CleanupSafetyError("扫描尚未完成，请等待结果复核后再清理")
            batch = self._latest_scan
            if batch is None or batch.scan_id != scan_id:
                raise KeyError("扫描结果不存在或已失效，请重新扫描")
            unique_ids = list(
                dict.fromkeys(str(item) for item in selected_ids)
            )
            if not unique_ids:
                raise CleanupSafetyError("请至少选择一个待清理项目")
            candidate_ids = batch.candidate_ids()
            if any(item not in candidate_ids for item in unique_ids):
                raise CleanupSafetyError(
                    "选中项目不属于当前扫描结果，请重新扫描"
                )
            if any(
                time.monotonic() - scan.created_at > SCAN_TTL_SECONDS
                for scan in batch.scans
            ):
                raise CleanupSafetyError("扫描结果已过期，请重新扫描后再清理")
            quarantine = self._junk_library.get_quarantine_directory()
            if any(
                self._path_contains(quarantine, target)
                for target in batch.targets
            ):
                raise CleanupSafetyError(
                    "垃圾文件夹不能包含待清理目录，请重新扫描"
                )
            self._latest_scan = None

        requested = 0
        moved = 0
        failed = 0
        moved_size = 0
        overwritten = 0
        duplicates_deleted = 0
        renamed = 0
        errors: List[str] = []
        removed_empty_directories: List[str] = []
        selected_set = set(unique_ids)
        for scan in batch.scans:
            scan_ids = [
                candidate.candidate_id
                for candidate in scan.candidates
                if candidate.candidate_id in selected_set
            ]
            if not scan_ids:
                continue
            report_progress("清理选中项目", requested, len(unique_ids), scan.target)
            summary = self._service.clean(
                scan,
                scan_ids,
                quarantine_directory=quarantine,
                journal=self._junk_library,
            )
            requested += summary.requested
            moved += summary.moved
            failed += summary.failed
            moved_size += summary.moved_size
            overwritten += summary.overwritten
            duplicates_deleted += summary.duplicates_deleted
            renamed += summary.renamed
            removed_empty_directories.extend(summary.removed_empty_directories)
            errors.extend(
                "{0}：{1}".format(scan.target, error)
                for error in summary.errors
            )
        report_progress("汇总清理结果", requested, len(unique_ids), detail="成功 {0} 项，失败 {1} 项".format(moved, failed))
        return {
            "requested": requested,
            "moved": moved,
            "failed": failed,
            "moved_size": moved_size,
            "errors": errors,
            "overwritten": overwritten,
            "duplicates_deleted": duplicates_deleted,
            "renamed": renamed,
            "destination_directory": str(quarantine),
            "removed_empty_directories": removed_empty_directories,
        }


class NativePathPicker:
    """通过系统原生对话框选择本机文件或文件夹。"""

    _lock = threading.Lock()

    @classmethod
    def choose(cls, kind: str, initial_path: str = "") -> str:
        if kind not in ("target", "output", "quarantine", "seven_zip"):
            raise PathPickerError("不支持的路径选择类型")
        with cls._lock:
            return cls._choose_locked(kind, initial_path)

    @classmethod
    def choose_files(
        cls,
        initial_path: str = "",
    ) -> Tuple[str, ...]:
        """从当前目录打开系统文件框，并允许一次选择多个垃圾样本。"""

        with cls._lock:
            return cls._choose_files_locked(initial_path)

    @staticmethod
    def _choose_files_locked(initial_path: str) -> Tuple[str, ...]:
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError as error:
            raise PathPickerError(
                "当前 Python 未包含 tkinter，请使用下方浏览器多选或拖入文件"
            ) from error

        initial = Path(initial_path).expanduser() if initial_path else Path.cwd()
        if not initial.is_dir():
            initial = initial.parent
        if not initial.exists():
            initial = Path.cwd()

        try:
            root = tk.Tk()
        except Exception as error:
            raise PathPickerError(
                "无法打开系统文件选择框，请使用下方浏览器多选或拖入文件"
            ) from error
        root.withdraw()
        root.attributes("-topmost", True)
        root.update_idletasks()
        try:
            values = filedialog.askopenfilenames(
                title="选择垃圾文件，可按 Ctrl 或 Shift 多选",
                initialdir=str(initial),
                parent=root,
                filetypes=(("所有文件", "*"),),
            )
            if isinstance(values, str):
                return (values,) if values else ()
            return tuple(str(value) for value in values if value)
        finally:
            root.destroy()
    @staticmethod
    def _choose_locked(kind: str, initial_path: str) -> str:
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError as error:
            raise PathPickerError(
                "当前 Python 未包含 tkinter，请直接在输入框中填写绝对路径"
            ) from error

        initial = Path(initial_path).expanduser() if initial_path else Path.cwd()
        if not initial.is_dir():
            initial = initial.parent
        if not initial.exists():
            initial = Path.cwd()

        try:
            root = tk.Tk()
        except Exception as error:
            raise PathPickerError(
                "无法打开系统路径选择框，请直接在输入框中填写绝对路径"
            ) from error
        root.withdraw()
        root.attributes("-topmost", True)
        root.update_idletasks()
        try:
            if kind in ("target", "output", "quarantine"):
                title = {
                    "target": "选择待扫描文件夹",
                    "output": "选择输出文件夹",
                    "quarantine": "选择统一垃圾文件夹",
                }[kind]
                value = filedialog.askdirectory(
                    title=title,
                    initialdir=str(initial),
                    parent=root,
                    mustexist=kind == "target",
                )
            else:
                title = "选择 7-Zip 可执行文件"
                filetypes = (("可执行文件", "*.exe"), ("所有文件", "*.*"))
                value = filedialog.askopenfilename(
                    title=title,
                    initialdir=str(initial),
                    parent=root,
                    filetypes=filetypes,
                )
            return str(value or "")
        finally:
            root.destroy()


class NativeDirectoryOpener:
    """跨平台调用系统文件管理器打开一个经过服务端确认的目录。"""

    @staticmethod
    def open(directory: Path) -> None:
        """确保目录存在，并使用当前系统的默认文件管理器打开。"""

        resolved = Path(directory).resolve(strict=False)
        try:
            resolved.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                startfile = getattr(os, "startfile", None)
                if startfile is None:
                    raise OSError("当前系统不支持默认文件管理器调用")
                startfile(str(resolved))
                return
            if sys.platform == "darwin":
                command = ["open", str(resolved)]
            else:
                executable = shutil.which("xdg-open")
                if executable is None:
                    raise PathPickerError(
                        "当前 Linux 环境未找到 xdg-open，请直接使用页面显示的路径"
                    )
                command = [executable, str(resolved)]
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except PathPickerError:
            raise
        except OSError as error:
            raise PathPickerError(
                "无法使用系统文件管理器打开垃圾文件夹"
            ) from error


class RemoteTask:
    """远端解压后台任务：缓冲事件供页面按序号增量读取。"""

    ACTIVE_STATES = ("running", "pausing", "paused")

    def __init__(self, task_id: Optional[str] = None, host_id: str = "", execution_host: str = "") -> None:
        self.task_id = task_id or uuid.uuid4().hex
        self.host_id = host_id
        self.execution_host = execution_host
        self.created_at = time.time()
        self.events: List[Dict[str, Any]] = []
        self.sequence = 0
        self.status = "running"
        self.error = ""
        self.cancel = threading.Event()
        self.pause_gate = PauseGate()
        self.thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self.summary = {"total": 0, "succeeded": 0, "failed": 0, "cancelled": 0}

    def emit(self, event: Dict[str, Any]) -> None:
        with self._lock:
            self.sequence += 1
            item = {"sequence": self.sequence, **event}
            if item.get("type") == "remote_scan_progress" and self.events and self.events[-1].get("type") == item["type"]:
                self.events[-1] = item
            else:
                self.events.append(item)
            if len(self.events) > 4000:
                self.events = self.events[-2000:]
            kind = item.get("type")
            if kind == "remote_result":
                key = {"success": "succeeded", "failed": "failed", "cancelled": "cancelled"}.get(item.get("status"))
                if key:
                    self.summary[key] += 1
                self.summary["total"] = max(self.summary["total"], sum(self.summary[key] for key in ("succeeded", "failed", "cancelled")))
            elif kind in ("remote_scan_done", "remote_discovered"):
                self.summary["total"] = int(item.get("total", 0))
            elif kind in ("remote_done", "remote_cancelled"):
                for key in self.summary:
                    if key in item:
                        self.summary[key] = int(item[key])
            if kind == "remote_done":
                self.status = "completed"
            elif kind == "remote_error":
                self.status = "failed"
                self.error = str(item.get("message", ""))
            elif kind == "remote_cancelled":
                self.status = "cancelled"

    def set_paused(self, pause: bool) -> Dict[str, Any]:
        with self._lock:
            if self.status not in self.ACTIVE_STATES or self.cancel.is_set():
                raise RemoteError("当前任务已结束或正在停止")
            if pause and self.status == "running":
                self.pause_gate.requested.set()
                self.status = "pausing"
                self.emit({"type": "remote_pausing", "message": "当前压缩包完成后暂停"})
            elif not pause and self.status in ("paused", "pausing"):
                self.pause_gate.requested.clear()
                self.status = "running"
                self.emit({"type": "remote_resumed", "message": "已继续远端解压"})
            return self.snapshot(self.sequence)

    def wait_at_boundary(self) -> bool:
        def paused() -> None:
            with self._lock:
                if self.status == "pausing" and self.pause_gate.requested.is_set() and not self.cancel.is_set():
                    self.status = "paused"
                    self.emit({"type": "remote_paused", "message": "任务已暂停"})
        return self.pause_gate.wait(self.cancel.is_set, paused)

    def snapshot(self, after: Optional[int] = 0) -> Dict[str, Any]:
        with self._lock:
            return {
                "task_id": self.task_id,
                "host_id": self.host_id,
                "execution_host": self.execution_host,
                "status": self.status,
                "cancelling": self.cancel.is_set() and self.status in self.ACTIVE_STATES,
                "error": self.error,
                "summary": dict(self.summary),
                "events": [] if after is None else [event for event in self.events if event["sequence"] > after],
            }


class RemoteWebController:
    """远端主机配置和 SSH 解压任务的网页接口。"""

    def __init__(
        self,
        store: RemoteHostStore,
        service: Optional[RemoteExtractionService] = None,
        keep_tasks: int = 8,
        settings_provider: Optional[Callable[[], AppSettings]] = None,
        history: Optional[ExtractionHistory] = None,
        config_path: Optional[Path] = None,
    ) -> None:
        self.store = store
        self._config_path = config_path
        self.service = service or RemoteExtractionService()
        self._tasks: Dict[str, RemoteTask] = {}
        self._lock = threading.Lock()
        self._keep_tasks = max(1, int(keep_tasks))
        self._settings_provider = settings_provider
        self._history = history

    def hosts(self) -> Dict[str, Any]:
        return {"hosts": [host.to_mapping() for host in self.store.load()]}

    def save_host(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        host = self.store.upsert(dict(data))
        return {"host": host.to_mapping(), **self.hosts()}

    def delete_host(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        host_id = str(data.get("id", "")).strip()
        if host_id:
            self.store.delete(host_id)
        return self.hosts()

    def trust_host(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        host = self._host(data)
        fingerprint = self.service.probe_fingerprint(host)
        self.store.set_fingerprint(host.host_id, fingerprint)
        return {"fingerprint": fingerprint, "message": "已信任新的主机指纹"}

    def probe(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        host = self._host(data)
        result = self.service.probe(host)
        if not host.fingerprint and result.get("fingerprint"):
            self.store.set_fingerprint(host.host_id, str(result["fingerprint"]))
        return result

    def list_directory(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        host = self._host(data)
        settings = self._settings_provider() if self._settings_provider else None
        return self.service.list_directory(host, str(data.get("path", "~")),
            extensions=settings.extensions if settings else None,
            excluded_extensions=settings.excluded_extensions if settings else (),
            include_extensionless_files=settings.include_extensionless_files if settings else False)

    def targets(self, host_id: str) -> Dict[str, Any]:
        host = self.store.get(host_id)
        data = self.store.targets(host.host_id)
        return {"host_id": host.host_id, **data}

    def save_targets(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        host = self._host(data)
        paths = data.get("paths")
        disabled = data.get("disabled", [])
        if not isinstance(paths, list) or not isinstance(disabled, list):
            raise RemoteConfigError("远端文件夹列表格式不正确")
        result = self.store.save_targets(
            host.host_id,
            [str(item) for item in paths],
            [str(item) for item in disabled],
        )
        return {"host_id": host.host_id, **result}

    def scan_folders(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        host = self._host(data)
        folders = data.get("folders")
        if not isinstance(folders, list) or not folders:
            raise RemoteError("请至少添加一个远端文件夹")
        settings = self._settings_provider() if self._settings_provider else None
        return self.service.scan_folders(
            host,
            [str(item) for item in folders],
            settings.recursive if settings else bool(data.get("recursive", True)),
            disabled_folders=tuple(data.get("disabled_folders") or ()),
            extensions=settings.extensions if settings else None,
            excluded_extensions=settings.excluded_extensions if settings else (),
            include_extensionless_files=settings.include_extensionless_files if settings else False,
            follow_symlinks=settings.follow_symlinks if settings else False,
        )

    def start_extract(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        submission_id = str(data.get("submission_id", ""))
        if submission_id:
            try:
                if uuid.UUID(submission_id).hex != submission_id:
                    raise ValueError
            except ValueError as error:
                raise RemoteError("远端任务提交编号格式不正确") from error
        host = self._host(data)
        paths = data.get("paths") or []
        folders = data.get("folders") or []
        disabled_folders = data.get("disabled_folders") or []
        if not isinstance(paths, list) or not isinstance(folders, list):
            raise RemoteError("压缩包或文件夹列表格式不正确")
        if not isinstance(disabled_folders, list) or any(not isinstance(item, str) for item in disabled_folders):
            raise RemoteError("关闭的远端文件夹列表格式不正确")
        if not paths and not folders:
            raise RemoteError("请至少添加一个远端文件夹或压缩包")
        settings = self._settings_provider() if self._settings_provider else None
        passwords: Tuple[str, ...] = ()
        overwrite_mode = "skip"
        extract_to_subdirectory = True
        delete_after_success = bool(data.get("delete_after_success", False))
        recursive = True
        if settings is not None:
            try:
                book = PasswordBook.from_file(
                    settings.password_file,
                    include_no_password=settings.try_empty_password,
                )
                passwords = tuple(candidate.value for candidate in book)
            except ValueError as error:
                raise RemoteError(str(error)) from error
            overwrite_mode = settings.overwrite_mode.value
            extract_to_subdirectory = settings.extract_to_subdirectory
            delete_after_success = settings.delete_after_success
            recursive = bool(settings.recursive)
        options = RemoteExtractOptions(
            passwords=passwords,
            try_empty_password=settings.try_empty_password if settings else True,
            delete_after_success=delete_after_success,
            overwrite_mode=overwrite_mode,
            extract_to_subdirectory=extract_to_subdirectory,
            disabled_folders=tuple(disabled_folders),
            extensions=settings.extensions if settings else None,
            excluded_extensions=settings.excluded_extensions if settings else (),
            include_extensionless_files=settings.include_extensionless_files if settings else False,
            extract_generated_archives=settings.extract_generated_archives if settings else False,
            follow_symlinks=settings.follow_symlinks if settings else False,
            password_file=settings.password_file if settings else None,
            password_origin_url=settings.password_origin_url if settings else "",
            scan_roots=tuple(str(item) for item in folders),
            config_path=self._config_path,
        )
        identity = "{0}@{1}:{2}".format(host.username, host.address, host.port)
        task = RemoteTask(submission_id or None, host.host_id, identity)
        with self._lock:
            if submission_id in self._tasks:
                existing = self._tasks[submission_id]
                if existing.host_id != host.host_id:
                    raise RemoteError("任务提交编号已经用于另一台服务器")
                return {"task_id": existing.task_id, "status": existing.status}
            if any(item.status in RemoteTask.ACTIVE_STATES and item.host_id == host.host_id for item in self._tasks.values()):
                raise RemoteError("该服务器已有远端解压任务，请等待完成后再开始")
            self._tasks[task.task_id] = task
            self._prune_locked()

        def worker() -> None:
            history_results = []
            history_warnings = []
            terminal = None

            def history_call(method, *values, **keywords):
                if self._history is not None:
                    try:
                        getattr(self._history, method)(*values, **keywords)
                    except ExtractionHistoryError as error:
                        task.emit({"type": "remote_warning", "message": "运行记录写入数据库失败：{0}".format(error)})

            def record_event(event):
                nonlocal terminal
                kind = event.get("type")
                if kind == "remote_result":
                    result = ExtractionResult(
                        archive=PurePosixPath(event["path"]), status=ResultStatus(event["status"]),
                        attempts=int(event.get("attempts", 0)),
                        output_directory=PurePosixPath(event["output_directory"]) if event.get("output_directory") else None,
                        message=str(event.get("message", "")),
                        deleted_sources=tuple(PurePosixPath(path) for path in event.get("deleted_sources", ())),
                    )
                    history_results.append(result)
                    history_call("record_result", task.task_id, len(history_results), result)
                elif kind == "remote_warning":
                    history_warnings.append(str(event.get("message", "")))
                elif kind in ("remote_done", "remote_cancelled"):
                    terminal = event
                    return
                task.emit(event)

            try:
                history_call("start_run", task.task_id, [*folders, *paths], execution_host=identity)
                selected = [str(item) for item in paths]
                if folders:
                    task.emit(
                        {
                            "type": "remote_progress",
                            "index": 0,
                            "total": 0,
                            "path": "",
                            "stage": "正在扫描远端文件夹",
                        }
                    )
                    scan = self.service.scan_folders(
                        host, [str(item) for item in folders], recursive,
                        disabled_folders=disabled_folders,
                        extensions=settings.extensions if settings else None,
                        excluded_extensions=settings.excluded_extensions if settings else (),
                        include_extensionless_files=settings.include_extensionless_files if settings else False,
                        follow_symlinks=settings.follow_symlinks if settings else False,
                        cancel=task.cancel, emit=record_event,
                    )
                    selected.extend(item["path"] for item in scan["archives"])
                    selected = list(dict.fromkeys(selected))
                    task.emit({"type": "remote_scan_done", "total": len(selected)})
                    if not selected:
                        history_call("complete_run", task.task_id, BatchSummary(()))
                        task.emit({"type": "remote_done", "succeeded": 0, "failed": 0, "total": 0})
                        return
                self.service.extract(
                    host,
                    selected,
                    options,
                    emit=record_event,
                    cancel=task.cancel,
                    before_archive=task.wait_at_boundary,
                )
                interrupted = bool(task.cancel.is_set() or (terminal and terminal.get("type") == "remote_cancelled"))
                summary = BatchSummary(tuple(history_results), tuple(history_warnings), interrupted=interrupted)
                history_call("complete_run", task.task_id, summary)
                task.emit(terminal or {"type": "remote_done", "succeeded": summary.succeeded, "failed": summary.failed, "total": summary.total})
            except RemoteError as error:
                kind = "remote_cancelled" if task.cancel.is_set() else "remote_error"
                if task.cancel.is_set():
                    history_call("complete_run", task.task_id, BatchSummary(tuple(history_results), tuple(history_warnings), interrupted=True))
                else:
                    history_call("fail_run", task.task_id, str(error))
                task.emit({"type": kind, "message": str(error)})
            except Exception as error:  # pragma: no cover - 防御未知远端异常
                history_call("fail_run", task.task_id, str(error))
                task.emit(
                    {
                        "type": "remote_error",
                        "message": "远端解压失败：{0}".format(error),
                    }
                )

        task.thread = threading.Thread(
            target=worker, name="remote-extract", daemon=True
        )
        task.thread.start()
        return {"task_id": task.task_id, "status": task.status}

    def retry_failed(self, data: Mapping[str, Any]) -> Dict[str, Any]:
        if self._history is None:
            raise RemoteError("远端历史记录不可用")
        identity, paths = self._history.remote_failed_archives(str(data.get("run_id", "")))
        host = self._host(data)
        if identity != "{0}@{1}:{2}".format(host.username, host.address, host.port):
            raise RemoteError("当前服务器与历史记录不一致，未提交任务")
        if not paths:
            raise RemoteError("没有可重试的远端失败压缩包")
        return self.start_extract({**data, "paths": list(paths), "folders": []})

    def task_snapshot(self, task_id: str, after: int = 0) -> Dict[str, Any]:
        task = self._task(task_id)
        return task.snapshot(max(0, int(after)))

    def active_tasks(self) -> Dict[str, Any]:
        with self._lock:
            tasks = sorted(self._tasks.values(), key=lambda task: task.created_at, reverse=True)
        snapshots = [task.snapshot(after=None) for task in tasks]
        return {"tasks": [snapshot for snapshot in snapshots if snapshot["status"] in RemoteTask.ACTIVE_STATES]}

    def set_task_paused(self, task_id: str, paused: bool) -> Dict[str, Any]:
        return self._task(task_id).set_paused(paused)

    def cancel_task(self, task_id: str) -> Dict[str, Any]:
        task = self._task(task_id)
        task.cancel.set()
        return task.snapshot()

    def close(self) -> None:
        with self._lock:
            tasks = [task for task in self._tasks.values() if task.status in RemoteTask.ACTIVE_STATES]
        for task in tasks:
            task.cancel.set()
        deadline = time.monotonic() + 10
        for task in tasks:
            if task.thread and task.thread.ident is not None and task.thread is not threading.current_thread():
                task.thread.join(timeout=max(0, deadline - time.monotonic()))

    def _task(self, task_id: str) -> RemoteTask:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise KeyError("远端解压任务不存在或已过期")
        return task

    def _host(self, data: Mapping[str, Any]):
        host_id = str(data.get("host_id", "")).strip()
        if not host_id:
            raise RemoteConfigError("请选择远端主机")
        return self.store.get(host_id)

    def _prune_locked(self) -> None:
        while len(self._tasks) > self._keep_tasks:
            finished = [task for task in self._tasks.values() if task.status not in RemoteTask.ACTIVE_STATES]
            if not finished:
                break
            oldest = min(finished, key=lambda item: item.created_at)
            self._tasks.pop(oldest.task_id, None)


class NativeWorkspaceUpdate:
    """原生 SSH 工作台与 Windows 程序共用，更新期间禁止分配新任务。"""

    def __init__(self, token: str) -> None:
        self.token = token
        self._lock = threading.Lock()
        self._in_flight = 0
        self._stopping = False

    def enter(self) -> bool:
        with self._lock:
            if self._stopping:
                return False
            self._in_flight += 1
            return True

    def leave(self) -> None:
        with self._lock:
            self._in_flight -= 1

    def prepare(self, busy: Callable[[], bool]) -> bool:
        with self._lock:
            if self._in_flight or busy() or self._stopping:
                return False
            self._stopping = True
            return True

    def reset(self) -> None:
        with self._lock:
            self._stopping = False


class ToolUnRarHTTPServer(ThreadingHTTPServer):
    """携带应用状态和本机会话凭据的 HTTP 服务。"""

    daemon_threads = True
    # 首屏会并行读取设置、记录及各工作台状态，给多窗口同时加载留出连接队列。
    request_queue_size = 64
    allow_reuse_address = os.name != "nt"

    def __init__(
        self,
        address: Tuple[str, int],
        controller: WebTaskController,
        cleanup_controller: CleanupWebController,
        folder_monitor: FolderMonitorService,
        folder_tools: FolderToolService,
        netdisk_controller: NetdiskWebController,
        session_token: str,
        remote_controller: Optional[RemoteWebController] = None,
        *,
        fallback_if_port_in_use: bool = False,
        run_records: Optional[RunRecords] = None,
    ) -> None:
        self.controller = controller
        self.cleanup_controller = cleanup_controller
        self.folder_monitor = folder_monitor
        self.folder_tools = folder_tools
        self.netdisk_controller = netdisk_controller
        self.remote_controller = remote_controller
        self.instance: Optional[WorkspaceInstance] = None
        self.updates: Optional[SoftwareUpdates] = None
        self.ssh_workspaces = SshWorkspaces(remote_controller.store if remote_controller is not None else None)
        self.session_token = session_token
        self.path_picker = NativePathPicker
        self.desktop_activate = None
        self.web_directory = WEB_DIRECTORY.resolve()
        self.local_tools = None
        self.file_analysis = None
        self.operation_progress = OperationProgress()
        self.run_records = run_records or RunRecords(controller.config_path.parent / "run_records.sqlite3")
        self.scan_cache = getattr(controller, "scan_cache", None) or ScanCache(controller.config_path.parent / "scan_history.sqlite3")
        controller.scan_cache = self.scan_cache
        self.ssh_connection_progress = OperationProgress(max_records=24, ttl=90, max_running=12)
        self.nas_runtime = None
        self.native_update = None
        self.fallback_if_port_in_use = fallback_if_port_in_use
        super().__init__(address, ToolUnRarRequestHandler)

    def update_busy(self) -> bool:
        return bool(
            self.controller.queue_overview()["active_task_id"]
            or self.netdisk_controller.active_task_id()
            or (self.remote_controller and self.remote_controller.active_tasks()["tasks"])
            or any(row["state"] == "running" for row in self.operation_progress.recent())
            or any(row["state"] == "running" for row in self.ssh_connection_progress.recent())
        )

    def enable_windows_updates(self, stop: Callable[[], None]) -> None:
        gate = self.native_update
        if (self.updates and self.updates.variant.startswith("Windows-x64-") and gate is not None
                and self.nas_runtime is None and not gate.token):
            self.updates.installer = WindowsInstaller(lambda: gate.prepare(self.update_busy), gate.reset, stop)

    def server_bind(self) -> None:
        # Windows 的地址复用允许新版与旧版同时监听，浏览器可能收到旧版响应。
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            super().server_bind()
        except OSError as error:
            host, port = self.server_address
            conflict = error.errno == errno.EADDRINUSE or (
                os.name == "nt" and getattr(error, "winerror", None) == errno.WSAEACCES
            )
            if not port or not conflict:
                raise
            if not self.fallback_if_port_in_use:
                raise WebAppError(f"端口 {port} 无法独占监听，请关闭占用程序或指定其他端口") from error
            self.server_address = (host, 0)
            super().server_bind()

    def server_close(self) -> None:
        """统一关闭各入口的后台任务，最后才释放数据目录和监听端口。"""

        # 回调逆序执行。即使某项清理失败，也要通知其他任务退出并释放系统资源。
        with ExitStack() as cleanup:
            if self.instance:
                cleanup.callback(self.instance.close)
            cleanup.callback(super().server_close)
            cleanup.callback(self._join_extraction)
            if self.updates:
                cleanup.callback(self.updates.close)
            if self.remote_controller is not None:
                cleanup.callback(self.remote_controller.close)
            cleanup.callback(self.ssh_workspaces.close)
            cleanup.callback(self.netdisk_controller.cancel_current)
            cleanup.callback(self.controller.cancel_current)
            cleanup.callback(self.folder_monitor.close)

    def _join_extraction(self) -> None:
        # 子进程结束后还需要清理暂存目录并提交最后的检查点。
        task = self.controller._current_task
        if task is not None and task.thread is not None and task.thread is not threading.current_thread():
            task.thread.join(timeout=10)


class ToolUnRarRequestHandler(BaseHTTPRequestHandler):
    """处理静态页面和需要本机会话校验的 JSON 接口。"""

    server: ToolUnRarHTTPServer
    server_version = "toolUnRar/{0}".format(__version__)
    # 仅限制网络读写长时间无数据的连接，不限制耗时的扫描和解压。
    timeout = 60

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == SSH_WORKSPACE_API:
            if self._require_authorization():
                session_id = parse_qs(parsed.query).get("id", [""])[0]
                self._send_json(HTTPStatus.OK, self.server.ssh_workspaces.overview(session_id))
            return
        if parsed.path.startswith(SSH_WORKSPACE_API + "/attempts/"):
            if self._require_authorization():
                try:
                    snapshot = self.server.ssh_connection_progress.snapshot(parsed.path.rsplit("/", 1)[-1])
                    self._send_json(HTTPStatus.OK, {"state": snapshot["state"], "stage": snapshot["stage"]})
                except KeyError:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "SSH 连接进度尚未建立")
            return
        if parsed.path.startswith(SSH_WORKSPACE_API + "/"):
            if self._require_authorization():
                self._forward_workspace(parsed.path, parsed.query)
            return
        if parsed.path in ("/api/nas", "/api/nas/browse"):
            if not self._require_authorization():
                return
            runtime = self.server.nas_runtime
            try:
                if parsed.path == "/api/nas":
                    payload = runtime.overview() if runtime else {"enabled": False}
                else:
                    query = parse_qs(parsed.query)
                    browse = runtime.browse if runtime else browse_local_paths
                    payload = browse(query.get("path", [""])[0], query.get("kind", ["directory"])[0])
                self._send_json(HTTPStatus.OK, payload)
            except (OSError, ValueError) as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
            return
        if parsed.path == "/api/cleanup/thumbnail":
            if not self._require_authorization():
                return
            query = parse_qs(parsed.query)
            try:
                content = self.server.cleanup_controller.image_preview(
                    query.get("scan_id", [""])[0], query.get("candidate_id", [""])[0],
                    int(query.get("size", ["160"])[0]))
                self._send_bytes(HTTPStatus.OK, content, "image/jpeg")
            except KeyError as error:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(error))
            except (CleanupError, OSError, ValueError) as error:
                self._send_error_json(HTTPStatus.CONFLICT, str(error))
            return
        if parsed.path == "/api/workspace-activity":
            if self._require_authorization():
                self._send_json(HTTPStatus.OK, {"operations": self.server.operation_progress.recent(),
                    "transfer_task_id": self.server.netdisk_controller.active_task_id()})
            return
        if parsed.path == "/api/run-records":
            if self._require_authorization():
                self._get_run_records(parsed.query)
            return
        if parsed.path.startswith("/api/operation-progress/"):
            if not self._require_authorization():
                return
            try:
                after = int(parse_qs(parsed.query).get("after", ["0"])[0])
                payload = self.server.operation_progress.snapshot(parsed.path.rsplit("/", 1)[-1], after)
                self._send_json(HTTPStatus.OK, payload)
            except KeyError as error:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(error))
            except ValueError as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
            return
        if parsed.path == "/api/backups/download":
            if not self._require_authorization():
                return
            backup_id = parse_qs(parsed.query).get("id", [""])[0]
            try:
                source = self.server.controller.backups.open_download(backup_id)
            except (OSError, ValueError) as error:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(error))
                return
            with source:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", 'attachment; filename="{0}"'.format(backup_id))
                self.send_header("Content-Length", str(os.fstat(source.fileno()).st_size))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    shutil.copyfileobj(source, self.wfile)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            return
        if parsed.path in ("/api/queue", "/api/local-tools/history", "/api/backups"):
            if not self._require_authorization():
                return
            try:
                payload = {"/api/queue": self.server.controller.queue_overview,
                           "/api/local-tools/history": self.server.local_tools.journal.recent,
                           "/api/backups": self.server.controller.backups.overview}[parsed.path]()
                self._send_json(HTTPStatus.OK, payload)
            except Exception as error:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "本地记录读取失败：{0}".format(error))
            return
        if parsed.path in ("/api/remote/hosts", "/api/remote/targets", "/api/remote/active", "/api/remote/task"):
            if not self._require_authorization():
                return
            if self.server.remote_controller is None:
                self._send_error_json(HTTPStatus.SERVICE_UNAVAILABLE, "远端解压未启用")
                return
            if parsed.path == "/api/remote/hosts":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.hosts())
                return
            if parsed.path == "/api/remote/active":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.active_tasks())
                return
            query = parse_qs(parsed.query)
            if parsed.path == "/api/remote/targets":
                try:
                    self._send_json(
                        HTTPStatus.OK,
                        self.server.remote_controller.targets(
                            query.get("host_id", [""])[0]
                        ),
                    )
                except (KeyError, RemoteError) as error:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
                return
            try:
                after = int(query.get("after", ["0"])[0])
            except ValueError:
                after = 0
            try:
                self._send_json(
                    HTTPStatus.OK,
                    self.server.remote_controller.task_snapshot(
                        query.get("task_id", [""])[0], after
                    ),
                )
            except KeyError as error:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(error))
            return
        if parsed.path == "/api/desktop/activate" and self.server.desktop_activate is not None:
            self.server.desktop_activate()
            self._send_json(HTTPStatus.OK, {"activated": True})
            return
        if parsed.path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "version": __version__,
                    "ssh_workspace_api": WORKSPACE_API_VERSION,
                    "instance": self.server.instance.identity if self.server.instance else "",
                    "native_workspace": getattr(self.server.nas_runtime, "native_identity", ""),
                    "time": time.time(),
                },
            )
            return
        if parsed.path == "/api/config":
            if not self._require_authorization():
                return
            self._send_json(HTTPStatus.OK, self.server.controller.get_settings())
            return
        if parsed.path == "/api/updates":
            if self._require_authorization():
                try:
                    self._send_json(HTTPStatus.OK, self.server.updates.snapshot())
                except (OSError, ValueError):
                    self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "暂时无法读取版本设置")
            return
        if parsed.path == "/api/workspace-settings":
            if self._require_authorization():
                try:
                    self._send_json(HTTPStatus.OK, workspace_settings(self.server.controller.config_path))
                except (OSError, ValueError):
                    self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "无法读取工作台设置")
            return
        if parsed.path == "/api/password-book":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK, self.server.controller.get_password_book()
            )
            return
        if parsed.path == "/api/password-stats":
            if not self._require_authorization():
                return
            try:
                self._send_json(HTTPStatus.OK, self.server.controller.get_password_statistics())
            except (PasswordStatisticsError, ValueError) as error:
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(error))
            return
        if parsed.path == "/api/task":
            if not self._require_authorization():
                return
            query = parse_qs(parsed.query)
            task_id = query.get("task_id", [""])[0]
            try:
                after = int(query.get("after", ["0"])[0])
                payload = self.server.controller.get_task(task_id, max(after, 0))
            except (KeyError, ValueError) as error:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(error))
                return
            self._send_json(HTTPStatus.OK, payload)
            return
        if parsed.path == "/api/history":
            if not self._require_authorization():
                return
            query = parse_qs(parsed.query)
            try:
                if "view" in query:
                    payload = self.server.controller.history_page(query)
                else:
                    payload = self.server.controller.get_history(int(query.get("limit", ["12"])[0]))
            except ValueError as error:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
                return
            except ExtractionHistoryError as error:
                print("解压历史读取失败：{0}".format(error), file=sys.stderr)
                self._send_error_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "解压历史数据库暂时不可用",
                )
                return
            self._send_json(HTTPStatus.OK, payload)
            return
        if parsed.path == "/api/backend/status":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK,
                self.server.controller.get_backend_status(
                    force=parse_qs(parsed.query).get("refresh", ["0"])[0] == "1",
                ),
            )
            return
        if parsed.path == "/api/monitor":
            if not self._require_authorization():
                return
            self._send_json(HTTPStatus.OK, self.server.folder_monitor.get_status())
            return
        if parsed.path == "/api/cleanup/rules":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK, self.server.cleanup_controller.get_rules()
            )
            return
        if parsed.path == "/api/cleanup/library":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK, self.server.cleanup_controller.get_library()
            )
            return
        if parsed.path == "/api/cleanup/quarantine":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK,
                self.server.cleanup_controller.get_quarantine(),
            )
            return
        if parsed.path == "/api/netdisk":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK,
                self.server.netdisk_controller.overview(
                    check_connector=parse_qs(parsed.query).get("check_connector", ["1"])[0] != "0",
                ),
            )
            return
        if parsed.path == "/api/netdisk/status":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK,
                self.server.netdisk_controller.connector_status(
                    force=parse_qs(parsed.query).get("refresh", ["0"])[0] == "1",
                ),
            )
            return
        if parsed.path == "/api/netdisk/accounts":
            if not self._require_authorization():
                return
            self._send_json(
                HTTPStatus.OK,
                self.server.netdisk_controller.account_overview(),
            )
            return
        if parsed.path == "/api/netdisk/task":
            if not self._require_authorization():
                return
            query = parse_qs(parsed.query)
            task_id = query.get("task_id", [""])[0]
            try:
                after = int(query.get("after", ["0"])[0])
                payload = self.server.netdisk_controller.get_task(
                    task_id,
                    max(after, 0),
                )
            except (KeyError, ValueError) as error:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(error))
                return
            self._send_json(HTTPStatus.OK, payload)
            return
        self._serve_static(parsed.path)

    def do_POST(self) -> None:
        update = self.server.native_update
        if urlparse(self.path).path == "/api/native-workspace/upgrade":
            provided = self.headers.get("X-Tool-UnRar-Native", "")
            if update is None or self.client_address[0] != "127.0.0.1" or not update.token or not provided.isascii() or not secrets.compare_digest(update.token, provided):
                self._reply_to_unread_post(HTTPStatus.FORBIDDEN, "原生更新许可无效")
                return

            if not update.prepare(self.server.update_busy):
                self._reply_to_unread_post(HTTPStatus.CONFLICT, "有任务正在执行，更新将在下次空闲连接时继续")
                return
            try:
                self._discard_small_body()
                self._send_json(HTTPStatus.OK, {"stopping": True})
            finally:
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if update is not None and not update.enter():
            self._reply_to_unread_post(HTTPStatus.SERVICE_UNAVAILABLE, "程序正在更新，请稍后重连")
            return
        try:
            self._handle_post()
        finally:
            if update is not None:
                update.leave()

    def _handle_post(self) -> None:
        parsed = urlparse(self.path)
        if not self._require_authorization():
            return
        if parsed.path.startswith(SSH_WORKSPACE_API + "/") and parsed.path not in (
            SSH_WORKSPACE_API + "/connect", SSH_WORKSPACE_API + "/disconnect",
        ):
            self._forward_workspace(parsed.path, parsed.query)
            return
        progress_token = None
        self._progress_id = None
        self._progress_store = self.server.operation_progress
        self._run_record_id = ""
        self._run_action = parsed.path
        try:
            if parsed.path == "/api/cleanup/sample":
                self._run_record_id = self.server.run_records.start(parsed.path)
                result = self._read_junk_sample()
                self._send_json(HTTPStatus.OK, result)
                return
            data = self._read_json()
            if parsed.path.startswith("/api/updates/"):
                # 版本属于当前打开的客户端。检查与下载不占用文件操作队列。
                action = parsed.path.removeprefix("/api/updates/")
                updates = self.server.updates
                if action in {"install", "cancel-install"} and self.client_address[0] != "127.0.0.1":
                    self._send_error_json(HTTPStatus.FORBIDDEN, "只能在本机安装程序更新")
                    return
                if action == "open" and not data:
                    NativeDirectoryOpener.open(updates.ready_directory())
                    result = updates.snapshot()
                else:
                    result = updates.action(action, data)
                self._send_json(HTTPStatus.OK, result)
                return
            preview_token = CancellationToken() if parsed.path == "/api/extract/preview" else None
            if parsed.path == SSH_WORKSPACE_API + "/connect" and "attempt_id" in data:
                operation_id = data["attempt_id"]
                self._progress_store = self.server.ssh_connection_progress
                progress_token = self._progress_store.begin(operation_id, parsed.path)
                self._progress_id = operation_id
            elif "_progress_id" in data:
                if parsed.path not in ("/api/cleanup/scan", "/api/cleanup/clean", "/api/folder-tools/scan",
                                       "/api/folder-tools/apply", "/api/local-tools/scan", "/api/local-tools/apply",
                                       "/api/file-analysis/scan", "/api/file-analysis/hash",
                                       "/api/monitor/scan", "/api/netdisk/scan", "/api/extract/preview"):
                    raise ValueError("该接口不支持操作进度")
                operation_id = data.pop("_progress_id")
                progress_token = self.server.operation_progress.begin(
                    operation_id, parsed.path, cancel=preview_token.cancel if preview_token else None,
                )
                self._progress_id = operation_id
            if self.server.nas_runtime is not None and parsed.path in (
                "/api/config", "/api/start", "/api/extract/preview", "/api/queue/enqueue", "/api/cleanup/rules", "/api/cleanup/scan",
                "/api/folder-tools/scan", "/api/local-tools/scan", "/api/file-analysis/scan", "/api/file-analysis/hash",
                "/api/cleanup/library/settings",
            ):
                self.server.nas_runtime.map_target_paths(data)
            if parsed.path != "/api/netdisk/transfer":
                self._run_record_id = self.server.run_records.start(
                    parsed.path, progress_id=self._progress_id or "", targets=run_targets(parsed.path, data),
                )
            if parsed.path == SSH_WORKSPACE_API + "/connect":
                try:
                    port = int(str(data.get("port", 8765)))
                except ValueError as error:
                    raise ValueError("工作台端口必须是整数") from error
                workspace = self.server.ssh_workspaces.connect(
                    str(data.get("host_id", "")), port, str(data.get("previous_id", "")),
                    data["remember"] if isinstance(data.get("remember"), bool) else None,
                )
                self._send_json(HTTPStatus.OK, workspace.metadata())
            elif parsed.path == SSH_WORKSPACE_API + "/disconnect":
                self.server.ssh_workspaces.disconnect(str(data.get("id", "")))
                self._send_json(HTTPStatus.OK, {"message": "SSH 工作台已断开"})
            elif parsed.path == "/api/downloads/completed":
                if self.server.nas_runtime is None:
                    raise ValueError("下载回调仅用于 NAS 常驻模式")
                data["path"] = self.server.nas_runtime.map_download_path(str(data.get("path", "")))
                self._send_json(HTTPStatus.OK, self.server.folder_monitor.notify_download_complete(data))
            elif parsed.path in ("/api/nas/learn-samples", "/api/cleanup/library/learn-samples"):
                runtime = self.server.nas_runtime
                if not runtime and parsed.path == "/api/nas/learn-samples":
                    raise ValueError("当前不是 NAS 常驻模式")
                paths = data.get("paths")
                if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
                    raise ValueError("垃圾样本列表格式不正确")
                if runtime:
                    paths = tuple(runtime.allowed_path(path) for path in paths)
                elif not all(Path(path).is_absolute() for path in paths):
                    raise ValueError("垃圾样本需要使用完整的文件路径")
                self._send_json(HTTPStatus.OK, self.server.cleanup_controller.add_local_samples(paths))
            elif parsed.path == "/api/pick":
                if self.server.nas_runtime is not None:
                    raise ValueError("NAS 模式请使用网页目录选择器")
                value = self.server.path_picker.choose(
                    str(data.get("kind", "")), str(data.get("initial_path", ""))
                )
                self._send_json(HTTPStatus.OK, {"path": value})
            elif parsed.path == "/api/open-directory":
                raw_path = str(data.get("path", "")).strip()
                if not raw_path:
                    raise PathPickerError("没有可打开的目录")
                try:
                    directory = Path(raw_path).expanduser().resolve(strict=True)
                except OSError as error:
                    raise PathPickerError("目录不存在或已被移动") from error
                if not directory.is_dir():
                    raise PathPickerError("目录不存在或已被移动")
                NativeDirectoryOpener.open(directory)
                self._send_json(HTTPStatus.OK, {"message": "已打开目录"})
            elif parsed.path == "/api/config":
                settings = self.server.controller.save(data)
                self._send_json(
                    HTTPStatus.OK,
                    {"message": "配置已保存", "settings": settings},
                )
            elif parsed.path == "/api/workspace-settings":
                result = workspace_settings(self.server.controller.config_path, data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/password-book":
                result = self.server.controller.save_password_book(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/password-stats":
                result = self.server.controller.save_password_weights(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/extract/preview":
                settings = self.server.controller.parse_settings(data)
                result = self.server.controller.local_action(
                    lambda: preview_archives(
                        settings, preview_token, self.server.controller.protected_paths(),
                        self.server.controller.archive_scanner,
                    )
                )
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/extract/preview/stop":
                accepted = self.server.operation_progress.request_stop(
                    str(data.get("operation_id", "")), "/api/extract/preview",
                )
                self._send_json(HTTPStatus.OK, {"accepted": accepted})
            elif parsed.path == "/api/start":
                task = self.server.controller.start(data)
                self._send_json(
                    HTTPStatus.ACCEPTED,
                    {"task_id": task.task_id, "status": task.status},
                )
            elif parsed.path == "/api/cancel":
                task_id = str(data.get("task_id", ""))
                snapshot = self.server.controller.cancel(task_id)
                self._send_json(HTTPStatus.OK, snapshot)
            elif parsed.path == "/api/queue/enqueue":
                task = self.server.controller.enqueue(data)
                self._send_json(HTTPStatus.ACCEPTED, {"task_id": task.task_id, "status": task.status, "message": "已加入任务队列"})
            elif parsed.path == "/api/queue/pause":
                self._send_json(HTTPStatus.OK, self.server.controller.pause(str(data.get("task_id", ""))))
            elif parsed.path == "/api/queue/resume":
                self._send_json(HTTPStatus.OK, self.server.controller.resume_queue(str(data.get("task_id", ""))))
            elif parsed.path == "/api/queue/retry":
                self._send_json(HTTPStatus.ACCEPTED, self.server.controller.retry_failed(str(data.get("run_id", ""))))
            elif parsed.path == "/api/queue/remove":
                self._send_json(HTTPStatus.OK, self.server.controller.remove_queued(str(data.get("task_id", ""))))
            elif parsed.path == "/api/local-tools/scan":
                self._send_json(HTTPStatus.OK, self.server.scan_cache.preview("local_tools", data, self.server.local_tools))
            elif parsed.path == "/api/file-analysis/scan":
                self._send_json(HTTPStatus.OK, self.server.scan_cache.preview("file_analysis", data, self.server.file_analysis))
            elif parsed.path == "/api/file-analysis/hash":
                self._send_json(HTTPStatus.OK, self.server.file_analysis.hash_files(data))
            elif parsed.path == "/api/local-tools/apply":
                result = self.server.controller.local_action(lambda: self.server.local_tools.apply(data))
                self.server.scan_cache.invalidate()
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/local-tools/undo":
                result = self.server.controller.local_action(lambda: self.server.local_tools.journal.undo(data.get("operation_ids")))
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/backups/create":
                self._send_json(HTTPStatus.OK, self.server.controller.backups.create())
            elif parsed.path == "/api/backups/settings":
                self._send_json(HTTPStatus.OK, self.server.controller.backups.save_policy(data))
            elif parsed.path == "/api/backups/restore":
                self._send_json(HTTPStatus.OK, self.server.controller.backups.schedule_restore(data.get("id")))
            elif parsed.path == "/api/backups/cancel-restore":
                self._send_json(HTTPStatus.OK, self.server.controller.backups.cancel_restore())
            elif parsed.path == "/api/monitor/settings":
                result = self.server.folder_monitor.save_settings(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/monitor/scan":
                result = self.server.folder_monitor.scan_now(
                    allow_auto_extract=False
                )
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/monitor/process":
                result = self.server.folder_monitor.process(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/monitor/ignore":
                result = self.server.folder_monitor.ignore(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/rules/normalize":
                labels = {
                    "file_patterns": "文件名或后缀特征",
                    "directory_patterns": "文件夹名称特征",
                }
                field = data.get("field")
                if not isinstance(field, str) or field not in labels:
                    raise CleanupRuleError("请选择文件名规则或文件夹名称规则")
                patterns = normalize_patterns(data.get("patterns"), labels[field])
                # 只校验输入，不保存配置、不扫描，也不改变任何文件。
                self._send_json(HTTPStatus.OK, {"patterns": list(patterns)})
            elif parsed.path == "/api/cleanup/rules":
                rules = self.server.cleanup_controller.save_rules(data)
                self._send_json(
                    HTTPStatus.OK,
                    {"message": "垃圾清理规则已保存", "rules": rules},
                )
            elif parsed.path == "/api/cleanup/library/settings":
                result = self.server.cleanup_controller.save_library_settings(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/library/pick-samples":
                selected_paths = self.server.path_picker.choose_files(
                    str(data.get("initial_path", ""))
                )
                result = self.server.cleanup_controller.add_local_samples(
                    selected_paths
                )
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/library/remove":
                result = self.server.cleanup_controller.remove_sample(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/quarantine/settings":
                result = self.server.cleanup_controller.save_quarantine_retention(
                    data
                )
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/quarantine/open":
                result = self.server.cleanup_controller.open_quarantine_directory()
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/quarantine/restore":
                result = self.server.cleanup_controller.restore_quarantine_items(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/quarantine/delete":
                result = self.server.cleanup_controller.delete_quarantine_items(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/quarantine/purge":
                result = self.server.cleanup_controller.delete_quarantine_items(
                    data,
                    expired=True,
                )
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/cleanup/scan":
                cleanup = self.server.cleanup_controller
                scan = self.server.scan_cache.preview("cleanup", data, cleanup, context=cleanup.preview_context())
                self._send_json(HTTPStatus.OK, scan)
            elif parsed.path == "/api/cleanup/clean":
                summary = self.server.cleanup_controller.clean(data)
                self.server.scan_cache.invalidate()
                self._send_json(HTTPStatus.OK, summary)
            elif parsed.path == "/api/folder-tools/scan":
                result = self.server.scan_cache.preview("folder_tools", data, self.server.folder_tools)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/folder-tools/apply":
                result = self.server.controller.local_action(lambda: self.server.folder_tools.apply(data))
                self.server.scan_cache.invalidate()
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/netdisk/settings":
                result = self.server.netdisk_controller.save_settings(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/netdisk/scan":
                result = self.server.netdisk_controller.scan(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/netdisk/account":
                result = self.server.netdisk_controller.save_account(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/netdisk/account/delete":
                result = self.server.netdisk_controller.delete_account(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/netdisk/login":
                result = self.server.netdisk_controller.launch_login()
                self._send_json(HTTPStatus.ACCEPTED, result)
            elif parsed.path == "/api/netdisk/oauth/start":
                result = self.server.netdisk_controller.begin_oauth()
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/netdisk/oauth/complete":
                result = self.server.netdisk_controller.complete_oauth(data)
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/netdisk/transfer":
                task = self.server.netdisk_controller.start_transfer(data)
                self._send_json(
                    HTTPStatus.ACCEPTED,
                    {"task_id": task.task_id, "status": task.status},
                )
            elif parsed.path == "/api/netdisk/cancel":
                result = self.server.netdisk_controller.cancel_task(
                    str(data.get("task_id", ""))
                )
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/remote/hosts/save":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.save_host(data))
            elif parsed.path == "/api/remote/targets":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.save_targets(data))
            elif parsed.path == "/api/remote/hosts/delete":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.delete_host(data))
            elif parsed.path == "/api/remote/hosts/trust":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.trust_host(data))
            elif parsed.path == "/api/remote/probe":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.probe(data))
            elif parsed.path == "/api/remote/list":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.list_directory(data))
            elif parsed.path == "/api/remote/scan":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.scan_folders(data))
            elif parsed.path == "/api/remote/extract":
                self._send_json(
                    HTTPStatus.ACCEPTED,
                    self.server.remote_controller.start_extract(data),
                )
            elif parsed.path == "/api/remote/retry":
                self._send_json(HTTPStatus.OK, self.server.remote_controller.retry_failed(data))
            elif parsed.path in ("/api/remote/pause", "/api/remote/resume"):
                result = self.server.remote_controller.set_task_paused(
                    str(data.get("task_id", "")), parsed.path.endswith("/pause")
                )
                self._send_json(HTTPStatus.OK, result)
            elif parsed.path == "/api/remote/cancel":
                self._send_json(
                    HTTPStatus.OK,
                    self.server.remote_controller.cancel_task(str(data.get("task_id", ""))),
                )
            else:
                self._send_error_json(HTTPStatus.NOT_FOUND, "接口不存在")
        except (TaskConflictError, ProgressConflict) as error:
            self._send_error_json(HTTPStatus.CONFLICT, str(error))
        except RemoteHostKeyError as error:
            self._send_error_json(HTTPStatus.CONFLICT, str(error))
        except KeyError as error:
            self._send_error_json(HTTPStatus.NOT_FOUND, str(error))
        except (
            ConfigError,
            CleanupError,
            FolderMonitorError,
            FolderToolError,
            NetdiskError,
            PathPickerError,
            WebsiteAuthError,
            RemoteError,
            ValueError,
        ) as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except PasswordStatisticsError as error:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, str(error))
        except TimeoutError:
            self._send_error_json(HTTPStatus.REQUEST_TIMEOUT, "请求超时，请查看运行记录后再操作")
        except Exception as error:
            print("本地网页请求处理失败：{0}".format(error), file=sys.stderr)
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "本地服务处理失败")
        finally:
            if self._run_record_id:
                self.server.run_records.finish(self._run_record_id, self._run_action, 500, {})
            if progress_token is not None:
                self._progress_store.finish(self._progress_id, 500, {"error": "操作未正常返回结果，请先核对记录，不要重复执行"})
                self._progress_store.reset(progress_token)
                self._progress_id = None

    def _get_run_records(self, query: str) -> None:
        params = parse_qs(query)
        scope = params.get("scope", [""])[0]
        if scope not in ("", "extract", "cleanup", "netdisk", "tools", "flatten", "batch", "analysis"):
            self._send_error_json(HTTPStatus.BAD_REQUEST, "运行记录类型无效")
            return
        try:
            limit = max(1, min(int(params.get("limit", ["60"])[0]), 200))
        except ValueError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "运行记录数量无效")
            return
        records = {}
        partial = False
        sources = [(self.server.run_records.recent, (limit + 1, scope))]
        if scope in ("", "extract"):
            sources.append((self.server.controller.get_run_headers, (limit + 1,)))
        if scope in ("", "netdisk"):
            sources.append((self.server.netdisk_controller.history.transfer_run_headers, (limit + 1,)))
        for read, args in sources:
            try:
                for item in read(*args):
                    records.setdefault(item["id"], item)
            except (sqlite3.Error, ExtractionHistoryError, NetdiskHistoryError):
                partial = True
        ordered = sorted(records.values(), key=lambda item: (item["started_at"], item["id"]), reverse=True)
        for item in ordered[:limit]:
            progress_id = item.pop("progress_id", "")
            if progress_id:
                item["progress"] = self.server.operation_progress.running_summary(progress_id)
        self._send_json(HTTPStatus.OK, {"runs": ordered[:limit], "has_more": len(ordered) > limit, "partial": partial})

    def _forward_workspace(self, path: str, query: str) -> None:
        matched = PROXY_PATH.fullmatch(path)
        if matched is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "SSH 工作台地址无效，请在顶部重新连接",
                                                   "ssh_workspace_error": True})
            return
        session_id, endpoint = matched.groups()
        if endpoint.startswith(("/api/ssh-workspace", "/api/remote/", "/api/desktop/", "/api/native-workspace/")) or endpoint in (
            "/api/pick", "/api/open-directory", "/api/downloads/completed",
        ):
            self._send_error_json(HTTPStatus.NOT_FOUND, "该操作请使用当前工作台的网页入口")
            return
        response_started = False
        try:
            if self.command == "GET" and endpoint == "/api/health":
                self.server.ssh_workspaces.check_health(session_id)
                self._send_json(HTTPStatus.OK, {"status": "ok", "version": __version__})
                return
            workspace = self.server.ssh_workspaces.get(session_id)
            headers = {}
            body = None
            if self.command == "POST":
                length = int(self.headers.get("Content-Length", "0"))
                maximum = MAX_JUNK_SAMPLE_BYTES if endpoint == "/api/cleanup/sample" else MAX_REQUEST_BYTES
                if not 0 < length <= maximum:
                    raise ValueError("请求内容为空或超过大小限制")
                headers = {"Content-Length": str(length),
                           "Content-Type": self.headers.get("Content-Type", "application/json")}
                if endpoint == "/api/cleanup/sample":
                    headers["X-File-Name"] = self.headers.get("X-File-Name", "")
                body = self._workspace_body(length)
            request_path = endpoint + ("?" + query if query else "")
            attempts = 2 if self.command == "GET" else 1
            for attempt in range(attempts):
                try:
                    with workspace.request(self.command, request_path, headers, body) as response:
                        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                        if response.status == HTTPStatus.NOT_FOUND and content_type not in ("application/json", "image/jpeg", "application/zip"):
                            self._send_error_json(HTTPStatus.NOT_FOUND, "远端版本暂未提供此接口")
                            return
                        if content_type not in ("application/json", "image/jpeg", "application/zip"):
                            raise RemoteError("远端服务返回了无法识别的响应")
                        self.send_response(response.status)
                        for name in ("Content-Type", "Content-Length", "Content-Disposition"):
                            value = response.getheader(name)
                            if value:
                                self.send_header(name, value)
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        response_started = True
                        self.end_headers()
                        shutil.copyfileobj(response, self.wfile, length=64 * 1024)
                    break
                except (RemoteError, WorkspaceSessionExpired, OSError, http.client.HTTPException):
                    if response_started or attempt + 1 >= attempts:
                        raise
                    self.server.ssh_workspaces.check_health(session_id)
                    workspace = self.server.ssh_workspaces.get(session_id)
        except WorkspaceDisconnected as error:
            self._send_json(HTTPStatus.GONE, {"error": str(error), "ssh_workspace_error": True})
        except WorkspaceSessionExpired as error:
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(error), "ssh_workspace_error": True})
        except ValueError as error:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(error))
        except (RemoteError, OSError, http.client.HTTPException) as error:
            if not response_started:
                try:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {
                        "error": str(error) if endpoint == "/api/health" and isinstance(error, RemoteError)
                        else "远端工作台暂时无法响应。已提交的操作可在远端任务记录中查看。",
                        "ssh_workspace_error": True,
                    })
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

    def _workspace_body(self, length: int):
        while length:
            chunk = self.rfile.read(min(length, 64 * 1024))
            if not chunk:
                raise OSError("请求体传输提前结束")
            length -= len(chunk)
            yield chunk

    def _serve_static(self, request_path: str) -> None:
        relative_name = "index.html" if request_path in ("", "/") else unquote(
            request_path.lstrip("/")
        )
        candidate = (self.server.web_directory / relative_name).resolve()
        try:
            candidate.relative_to(self.server.web_directory)
        except ValueError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".svg": "image/svg+xml; charset=utf-8",
            ".png": "image/png",
            ".ico": "image/vnd.microsoft.icon",
        }.get(candidate.suffix.lower(), "application/octet-stream")
        try:
            content = candidate.read_bytes()
        except OSError:
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        if relative_name == "index.html":
            # 页面版本号由服务端注入，避免每次发版忘记同步静态文本。
            content = content.replace(
                b"{{APP_VERSION}}", __version__.encode("ascii")
            )
        extra_headers = None
        if relative_name == "index.html":
            extra_headers = {
                "Set-Cookie": self._session_cookie_header(),
            }
        self._send_bytes(
            HTTPStatus.OK,
            content,
            content_type,
            extra_headers=extra_headers,
        )

    def _session_cookie_header(self) -> str:
        """生成不会暴露给网页脚本的本机会话 Cookie。"""

        return "{0}={1}; Path=/; HttpOnly; SameSite=Strict".format(
            SESSION_COOKIE_NAME,
            self.server.session_token,
        )

    def _session_cookie_value(self) -> str:
        """从请求 Cookie 中读取本机会话值。"""

        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return ""
        cookies = SimpleCookie()
        try:
            cookies.load(raw_cookie)
        except CookieError:
            return ""
        morsel = cookies.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel is not None else ""

    def _discard_small_body(self) -> None:
        """提前回复时读完小请求体，避免 Windows 关闭连接后客户端丢失错误详情。"""

        if self.command != "POST":
            return
        previous = self.connection.gettimeout()
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if 0 < length <= MAX_REQUEST_BYTES:
                self.connection.settimeout(2)
                self.rfile.read(length)
        except (ValueError, OSError):
            pass
        finally:
            self.connection.settimeout(previous)

    def _reply_to_unread_post(self, status: HTTPStatus, message: str) -> None:
        self._discard_small_body()
        self._send_error_json(status, message)

    def _require_authorization(self) -> bool:
        if self.server.nas_runtime is not None:
            origin = self.headers.get("Origin", "")
            if self.command == "POST" and origin:
                try:
                    parsed = urlparse(origin)
                    matches = parsed.scheme in ("http", "https") and parsed.netloc.casefold() == self.headers.get("Host", "").casefold()
                except ValueError:
                    matches = False
                if not matches:
                    self._reply_to_unread_post(HTTPStatus.FORBIDDEN, "请求来源与当前 NAS 页面不一致")
                    return False
            download_key = self.headers.get("X-Tool-Download-Key", "")
            if (urlparse(self.path).path == "/api/downloads/completed" and download_key and download_key.isascii()
                    and hmac.compare_digest(download_key, self.server.nas_runtime.download_key)):
                return True
        supplied = self.headers.get("X-Tool-Token", "") or self._session_cookie_value()
        if not supplied.isascii() or not hmac.compare_digest(supplied, self.server.session_token):
            self._reply_to_unread_post(HTTPStatus.FORBIDDEN, "本机会话无效，请刷新启动页面")
            return False
        return True

    def _read_json(self) -> Dict[str, Any]:
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("请求长度无效") from error
        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            raise ValueError("请求内容为空或过大")
        content = self.rfile.read(content_length)
        if len(content) != content_length:
            raise ValueError("请求内容未接收完整，未执行操作")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
            raise ValueError("请求不是有效的 UTF-8 JSON") from error
        if not isinstance(payload, dict):
            raise ValueError("请求最外层必须是 JSON 对象")
        return payload

    def _read_junk_sample(self) -> Dict[str, object]:
        """读取单个样本上传流，并交给安全复制与特征计算流程。"""

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("样本文件长度无效") from error
        if content_length <= 0:
            raise ValueError("不能上传空的垃圾样本")
        if content_length > MAX_JUNK_SAMPLE_BYTES:
            raise ValueError("单个垃圾样本不能超过 128 MB")
        encoded_name = self.headers.get("X-File-Name", "")
        file_name = unquote(encoded_name)
        mime_type = self.headers.get("Content-Type", "")
        return self.server.cleanup_controller.add_sample(
            file_name,
            mime_type,
            self.rfile,
            content_length,
        )

    def _send_error_json(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"error": message})

    def _send_json(self, status: HTTPStatus, payload: Mapping[str, Any]) -> None:
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if getattr(self, "_progress_id", None):
            # 先保存终态；即使响应连接断开，页面也能读取结果，不能重放清理请求。
            self._progress_store.finish(self._progress_id, int(status), payload)
        if getattr(self, "_run_record_id", ""):
            self.server.run_records.finish(self._run_record_id, self._run_action, int(status), payload)
            self._run_record_id = ""
        self._send_bytes(status, content, "application/json; charset=utf-8")

    def _send_bytes(
        self,
        status: HTTPStatus,
        content: bytes,
        content_type: str,
        extra_headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; "
            "frame-ancestors 'none'",
        )
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        try:
            self.end_headers()
            self.wfile.write(content)
        except (ConnectionError, TimeoutError):
            # 浏览器换页或 SSH 通道断开时，当前响应已无人接收。
            pass

    def log_message(self, format_string: str, *arguments: object) -> None:
        return


_WORKSPACE_SETTINGS_SECTIONS = frozenset(("folder_tools", "interface"))


def workspace_settings(config_path: Path, changes: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    config = SettingsFile(config_path)
    if changes is None:
        document = config.read()
        return {name: document.get(name, {}) for name in _WORKSPACE_SETTINGS_SECTIONS}
    if not changes or set(changes) - _WORKSPACE_SETTINGS_SECTIONS:
        raise ValueError("未知的工作台设置")
    normalized = {}
    if "interface" in changes:
        interface = changes["interface"]
        if not isinstance(interface, dict) or set(interface) - {"compact", "active_feature"}:
            raise ValueError("界面设置无效")
        if "compact" in interface and type(interface["compact"]) is not bool:
            raise ValueError("紧凑模式必须是布尔值")
        if "active_feature" in interface and interface["active_feature"] not in ("extract", "cleanup", "netdisk", "tools"):
            raise ValueError("工作台功能无效")
        normalized["interface"] = interface
    if "folder_tools" in changes:
        tools = changes["folder_tools"]
        directory_keys = ("target_paths", "disabled_target_paths")
        if not isinstance(tools, dict) or set(tools) - {*directory_keys, "naming_mode", "conflict_mode", "recursive"}:
            raise ValueError("文件工具设置无效")
        for key in directory_keys:
            if key not in tools:
                continue
            paths = tools[key]
            if not isinstance(paths, list) or len(paths) > MAX_TARGET_PATHS or any(
                not isinstance(path, str) or not path.strip() or len(path) > 4096 or "\0" in path for path in paths
            ):
                raise ValueError("文件工具目录列表无效")
        for key, allowed in (("naming_mode", VALID_NAMING_MODES), ("conflict_mode", VALID_CONFLICT_MODES)):
            if key in tools and (not isinstance(tools[key], str) or tools[key] not in allowed):
                raise ValueError("文件工具命名或冲突规则无效")
        if "recursive" in tools and type(tools["recursive"]) is not bool:
            raise ValueError("递归设置必须是布尔值")
        normalized["folder_tools"] = tools
    with config.edit() as document:
        for key, value in normalized.items():
            document.setdefault(key, {}).update(value)
        return {name: document.get(name, {}) for name in _WORKSPACE_SETTINGS_SECTIONS}


def _single_workbench(create):
    @wraps(create)
    def start(settings, config_path, *args, **kwargs):
        # 必须在建表、恢复备份及标记中断任务之前取得所有权，端口是否空闲不能代表目录可用。
        instance = WorkspaceInstance(config_path)
        try:
            if not instance.acquire():
                raise WorkspaceInUse(instance)
        except OSError as error:
            raise WebAppError(f"无法锁定数据目录，请检查目录权限和文件系统，{error}") from error
        server = None
        try:
            server = create(settings, config_path, *args, **kwargs)
            server.instance = instance
            instance.publish(server.server_port, local=server.nas_runtime is None)
            return server
        except BaseException:
            if server is not None:
                server.server_close()
            instance.close()
            raise

    return start


@_single_workbench
def create_web_server(
    settings: AppSettings,
    config_path: Path,
    host: str = "127.0.0.1",
    port: int = 0,
    backend_factory: BackendFactory = SevenZipBackend.discover,
    cleanup_service: Optional[CleanupService] = None,
    junk_library: Optional[JunkLibrary] = None,
    extraction_history: Optional[ExtractionHistory] = None,
    folder_monitor_repository: Optional[FolderMonitorRepository] = None,
    folder_monitor_start_worker: bool = True,
    netdisk_controller: Optional[NetdiskWebController] = None,
    folder_tool_service: Optional[FolderToolService] = None,
    nas_runtime=None,
    *,
    fallback_if_port_in_use: bool = False,
    automatic_updates: bool = True,
) -> ToolUnRarHTTPServer:
    """创建服务实例，便于生产入口和自动化测试共用。"""

    if host not in ("127.0.0.1", "localhost") and nas_runtime is None:
        raise WebAppError("网页服务只能监听本机回环地址")
    if port < 0 or port > 65535:
        raise WebAppError("端口必须在 0 到 65535 之间")
    config = SettingsFile(config_path)
    config_directory = config.path.parent
    if not config.path.is_file():
        save_settings(settings, config.path)
    config.migrate_legacy()
    nas_managed = (nas_runtime.data_directory,) if nas_runtime else ()
    active_backups = LocalBackups(config_directory, settings.password_file, config)
    if active_backups.apply_pending_restore():
        settings = load_settings(config_path)
    active_history = extraction_history or ExtractionHistory(
        config_directory / "extraction_history.sqlite3"
    )
    controller = WebTaskController(
        settings,
        config_path,
        backend_factory,
        extraction_history=active_history,
        nas_runtime=nas_runtime,
    )
    controller.backups = active_backups
    try:
        controller._statistics_for(settings.password_file).use_configured_weights()
    except (OSError, ValueError, PasswordStatisticsError):
        # 无法读取统计时，解压任务仍会按原顺序尝试密码。
        pass
    journal = OperationJournal(config_directory / "file_operations.sqlite3")
    run_records = RunRecords(config_directory / "run_records.sqlite3")
    scan_cache = ScanCache(config_directory / "scan_history.sqlite3")
    controller.scan_cache = scan_cache
    active_junk_library = junk_library or JunkLibrary(
        database_path=config_directory / "junk_library.sqlite3",
        default_quarantine=config_directory / "junk_files",
    )
    active_monitor_repository = (
        folder_monitor_repository
        or FolderMonitorRepository(config_directory / "folder_monitor.sqlite3")
    )
    active_junk_library.use_settings(config.section("junk"))
    active_monitor_repository.use_settings(config.section("monitor"))
    if netdisk_controller is None:
        credential_vault = WebsiteCredentialVault(config.section("website_credentials"))
        account_store = WebsiteAccountStore(config.section("website_accounts"), credential_vault)
        active_netdisk_controller = NetdiskWebController(
            settings_store=NetdiskSettingsStore(config.section("netdisk")),
            history=NetdiskHistoryRepository(
                config_directory / "netdisk_history.sqlite3"
            ),
            account_store=account_store,
            password_book_updater=controller.append_passwords,
            password_context_updater=controller.remember_website_passwords,
        )
    else:
        active_netdisk_controller = netdisk_controller
    active_netdisk_controller.run_records = run_records
    account_managed_paths = (
        active_netdisk_controller.account_store.managed_paths()
        if active_netdisk_controller.account_store is not None
        else ()
    )
    # 各入口共享数据边界，隔离目录由每次操作开始时的设置决定。
    protected = tuple(dict.fromkeys((
        *nas_managed, *controller.protected_output_paths, settings.password_file,
        *active_history.managed_paths(), *controller.password_statistics_paths(), *controller.queue.managed_paths(),
        *journal.managed_paths(), *run_records.managed_paths(), *scan_cache.managed_paths(),
        *active_monitor_repository.managed_paths(), *active_junk_library.database_paths(),
        *active_netdisk_controller.history.managed_paths(), *account_managed_paths,
        active_netdisk_controller.settings_store.path,
    )))
    controller.protected_output_paths = protected
    controller.managed_provider = active_junk_library.managed_paths
    cleanup_controller = CleanupWebController(
        rule_path=config.section("cleanup"),
        junk_library=active_junk_library,
        initial_target=(settings.scan_targets[0] if settings.scan_targets else None),
        service=cleanup_service,
        managed_paths=protected,
    )
    updates = SoftwareUpdates(config.path, nas_runtime, automatic=automatic_updates)
    native_update = None
    if getattr(nas_runtime, "native_identity", ""):
        native_update = NativeWorkspaceUpdate(os.environ.get("TOOL_UNRAR_NATIVE_CONTROL", ""))
    elif nas_runtime is None and updates.variant.startswith("Windows-x64-"):
        native_update = NativeWorkspaceUpdate("")

    def start_monitored_archives(paths):
        if native_update is None:
            return controller.start_monitored_archives(paths)
        if not native_update.enter():
            raise FolderMonitorError("程序正在更新，自动入队已暂缓")
        try:
            return controller.start_monitored_archives(paths)
        finally:
            native_update.leave()

    folder_monitor = FolderMonitorService(
        repository=active_monitor_repository,
        settings_provider=controller.get_settings_model,
        start_archives=start_monitored_archives,
        scanner=controller.archive_scanner,
        start_worker=False,
        run_records=run_records,
        managed_provider=controller.protected_paths,
    )
    session_token_path = config_directory / ".session_token"
    session_token = ""
    try:
        saved_token = session_token_path.read_text(encoding="utf-8").strip()
        if len(saved_token) >= 24:
            session_token = saved_token
    except OSError:
        pass
    if not session_token:
        session_token = secrets.token_urlsafe(32)
        try:
            session_token_path.parent.mkdir(parents=True, exist_ok=True)
            session_token_path.write_text(session_token + "\n", encoding="utf-8")
            if os.name != "nt":
                os.chmod(session_token_path, 0o600)
        except OSError:
            pass
    remote_controller = RemoteWebController(
        RemoteHostStore(config.section("ssh")),
        settings_provider=controller.get_settings_model,
        history=active_history,
        config_path=config.path,
    )
    active_folder_tools = folder_tool_service or FolderToolService(journal=journal)
    local_tools = LocalFileTools(journal, active_junk_library.get_quarantine_directory, excluded=protected)
    active_folder_tools.managed_provider = active_junk_library.managed_paths
    controller.after_extraction = OutputWorkflow(cleanup_controller, active_folder_tools, local_tools).run
    active_folder_tools.excluded_paths = tuple(dict.fromkeys((*active_folder_tools.excluded_paths, *local_tools.protected_paths)))
    active_backups.maybe_backup()
    try:
        server = ToolUnRarHTTPServer(
            (host, port),
            controller,
            cleanup_controller,
            folder_monitor,
            active_folder_tools,
            active_netdisk_controller,
            session_token,
            remote_controller,
            fallback_if_port_in_use=fallback_if_port_in_use,
            run_records=run_records,
        )
        server.local_tools = local_tools
        server.nas_runtime = nas_runtime
        server.updates = updates
        server.native_update = native_update
        server.file_analysis = FileAnalysisService(lambda: (*local_tools.protected_paths, active_junk_library.get_quarantine_directory()))
        if folder_monitor_start_worker:
            folder_monitor.start()
        return server
    except OSError as error:
        folder_monitor.close()
        raise WebAppError("无法启动本地网页服务：{0}".format(error)) from error


def local_web_url(server: ToolUnRarHTTPServer) -> str:
    """生成不含会话凭据的本机网页地址。"""

    return "http://127.0.0.1:{0}/".format(int(server.server_address[1]))


def launch_web_ui(
    settings: AppSettings,
    config_path: Path,
    port: int = 0,
    open_browser: bool = True,
    *,
    fallback_if_port_in_use: bool = False,
) -> None:
    """启动本机网页服务，并按需在默认浏览器中打开页面。"""

    try:
        server = create_web_server(settings, config_path, port=port, fallback_if_port_in_use=fallback_if_port_in_use)
    except WorkspaceInUse as error:
        url = error.instance.existing_url()
        if not url:
            raise
        print(f"已接回当前工作台 {url}")
        if open_browser:
            webbrowser.open(url, new=2)
        return
    server.enable_windows_updates(server.shutdown)
    url = local_web_url(server)
    if port and server.server_port != port:
        print(f"端口 {port} 无法独占监听，已改用 {server.server_port}。")
    print("本地网页已启动：{0}".format(url))
    print("关闭此终端或按 Ctrl+C 可停止网页服务。")
    if open_browser:
        threading.Timer(0.25, lambda: webbrowser.open(url, new=2)).start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()

"""命令行、图形界面和解压核心共同使用的数据模型。"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple

from .archive_checks import ArchiveTotals
from .path_selection import PathExclusions


class OverwriteMode(str, Enum):
    """定义 7-Zip 遇到同名文件时的处理方式。"""

    SKIP = "skip"
    RENAME = "rename"
    OVERWRITE = "overwrite"

    @property
    def seven_zip_switch(self) -> str:
        return {
            OverwriteMode.SKIP: "-aos",
            OverwriteMode.RENAME: "-aou",
            OverwriteMode.OVERWRITE: "-aoa",
        }[self]


class ResultStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


class EventKind(str, Enum):
    SCAN_STARTED = "scan_started"
    SCAN_PROGRESS = "scan_progress"
    SCAN_WARNING = "scan_warning"
    SCAN_COMPLETED = "scan_completed"
    ARCHIVE_STARTED = "archive_started"
    ARCHIVE_PROGRESS = "archive_progress"
    ARCHIVES_DISCOVERED = "archives_discovered"
    PASSWORD_ATTEMPT = "password_attempt"
    ARCHIVE_COMPLETED = "archive_completed"
    BATCH_COMPLETED = "batch_completed"


@dataclass(frozen=True)
class AppSettings:
    """经过解析的运行配置。

    ``target_paths`` 保存待扫描路径列表，每一项都可以是文件夹或单个压缩包。
    ``target_path`` 保留用于兼容旧配置和旧调用代码。JSON 配置文件中的相对路径
    会在创建此模型前完成解析。
    """

    target_path: Optional[Path]
    extensions: Tuple[str, ...]
    password_file: Path
    excluded_extensions: Tuple[str, ...] = ()
    include_extensionless_files: bool = False
    seven_zip_path: Optional[Path] = None
    output_directory: Optional[Path] = None
    extract_to_subdirectory: bool = True
    recursive: bool = True
    extract_generated_archives: bool = True
    try_empty_password: bool = True
    overwrite_mode: OverwriteMode = OverwriteMode.SKIP
    delete_after_success: bool = True
    follow_symlinks: bool = False
    target_paths: Tuple[Path, ...] = ()
    password_origin_url: str = ""
    workflow_cleanup: bool = False
    workflow_flatten: bool = False
    workflow_empty: bool = False
    disabled_target_paths: Tuple[Path, ...] = ()

    @property
    def scan_targets(self) -> Tuple[Path, ...]:
        """只返回开启的目录；全部关闭时不能回退到旧版单路径。"""

        excluded = PathExclusions(self.disabled_target_paths)
        return tuple(path for path in self.configured_targets if not excluded.contains(path))

    @property
    def configured_targets(self) -> Tuple[Path, ...]:
        """返回包含关闭条目的完整列表，用于保存与展示。"""

        if self.target_paths:
            return self.target_paths
        if self.target_path is not None:
            return (self.target_path,)
        return ()


@dataclass(frozen=True)
class PasswordCandidate:
    """密码候选项，不在日志或界面事件中暴露实际密码。"""

    value: str = field(repr=False)
    source_line: Optional[int] = None

    @property
    def description(self) -> str:
        if self.source_line is None:
            return "无密码"
        return "密码本第 {0} 行".format(self.source_line)


class PasswordCheckStatus(str, Enum):
    MATCH = "match"
    MISMATCH = "mismatch"
    FATAL = "fatal"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class PasswordCheck:
    status: PasswordCheckStatus
    message: str = ""
    totals: Optional[ArchiveTotals] = None


@dataclass(frozen=True)
class CommandResult:
    return_code: int
    output: str = ""
    cancelled: bool = False
    totals: Optional[ArchiveTotals] = None

    @property
    def succeeded(self) -> bool:
        # 警告也可能表示文件未写出，不能作为删源依据。
        return not self.cancelled and self.return_code == 0


@dataclass(frozen=True)
class ExtractionResult:
    archive: Path
    status: ResultStatus
    attempts: int
    output_directory: Optional[Path] = None
    password_source_line: Optional[int] = None
    used_password: bool = False
    message: str = ""
    deleted_sources: Tuple[Path, ...] = ()
    # 只有本次独占创建的目录可交给后续自动清理和提取。
    output_is_new: bool = True


@dataclass(frozen=True)
class BatchSummary:
    results: Tuple[ExtractionResult, ...]
    scan_warnings: Tuple[str, ...] = ()
    interrupted: bool = False

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def succeeded(self) -> int:
        return sum(item.status is ResultStatus.SUCCESS for item in self.results)

    @property
    def failed(self) -> int:
        return sum(item.status is ResultStatus.FAILED for item in self.results)

    @property
    def cancelled(self) -> int:
        return sum(item.status is ResultStatus.CANCELLED for item in self.results)

    @property
    def exit_code(self) -> int:
        if self.interrupted or self.cancelled:
            return 130
        return 1 if self.failed else 0


@dataclass(frozen=True)
class ArchiveScanUpdate:
    """递归扫描期间已获得的实际数量，总文件数尚未知。"""

    stage: str
    path: str
    files: int
    archives: int
    elapsed: float
    initial: bool = False


@dataclass(frozen=True)
class ArchivePhase:
    """同一压缩包的阶段进度。百分比为空时只显示阶段与用时。"""

    path: str
    percent: Optional[int]
    elapsed: float


@dataclass(frozen=True)
class ExtractionEvent:
    kind: EventKind
    message: str = ""
    current: int = 0
    total: int = 0
    attempt: int = 0
    result: Optional[ExtractionResult] = None
    summary: Optional[BatchSummary] = None
    scan: Optional[ArchiveScanUpdate] = None
    phase: Optional[ArchivePhase] = None


class CancellationToken:
    """供工作线程与子进程处理逻辑共享的线程安全取消标记。"""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

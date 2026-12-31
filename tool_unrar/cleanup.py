"""提供可配置的垃圾文件扫描、安全快照和回收站清理能力。"""

from __future__ import annotations

import ctypes
import fnmatch
import os
import platform
import re
import shutil
import stat
import subprocess
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import (
    Any,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    Tuple,
)

from .settings_file import SettingsSection, settings_store
from .download_junk import DownloadEvidence, DownloadJunkAnalyzer, DownloadJunkOptions, IMAGE_EXTENSIONS, stable_sha256
from .guarded_transfer import FileFingerprint, fingerprint as _fingerprint, transfer_exclusive
from .local_tools import tree_identity
from .path_selection import PathExclusions, is_link_or_unreadable, plain_path
from .progress import report_progress, report_candidate


DEFAULT_FILE_PATTERNS = (
    "Thumbs.db",
    ".DS_Store",
    "desktop.ini",
    "*.tmp",
    "*.temp",
    "*.bak",
    "*.old",
    "*.crdownload",
    "*.part",
)

DEFAULT_DIRECTORY_PATTERNS = (
    "__MACOSX",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
)

MAX_RULE_COUNT = 200
MAX_PATTERN_LENGTH = 200
MAX_CANDIDATES = 20000
SCAN_TTL_SECONDS = 30 * 60


class CleanupError(RuntimeError):
    """垃圾扫描或清理无法安全完成时抛出的异常。"""


class CleanupRuleError(CleanupError):
    """垃圾文件特征配置不合法时抛出的异常。"""


class CleanupSafetyError(CleanupError):
    """目标路径或清理快照不满足安全约束时抛出的异常。"""


class RecycleBinError(CleanupError):
    """无法把文件移动到系统回收站时抛出的异常。"""


class QuarantineMoveError(CleanupError):
    """无法把文件安全移动到统一垃圾文件夹时抛出的异常。"""


def normalize_patterns(value: Any, label: str) -> Tuple[str, ...]:
    """规范化名称通配规则，并拒绝包含路径或过宽的危险规则。"""

    if isinstance(value, str):
        raw_items: Iterable[Any] = re.split(r"[\r\n,;]+", value)
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        raw_items = value
    else:
        raise CleanupRuleError("{0}必须是文本或文本列表".format(label))

    result: List[str] = []
    seen = set()
    for raw_item in raw_items:
        if not isinstance(raw_item, str):
            raise CleanupRuleError("{0}中的每一项都必须是文本".format(label))
        pattern = raw_item.strip()
        if not pattern:
            continue
        if len(pattern) > MAX_PATTERN_LENGTH:
            raise CleanupRuleError("{0}中的单条规则过长".format(label))
        if "\x00" in pattern or "/" in pattern or "\\" in pattern:
            raise CleanupRuleError("{0}只能匹配名称，不能包含路径分隔符".format(label))
        if pattern in (".", ".."):
            raise CleanupRuleError("{0}不能使用当前目录或上级目录".format(label))
        if all(character in "*?" for character in pattern):
            raise CleanupRuleError("{0}不能使用匹配全部名称的规则".format(label))
        key = pattern.casefold()
        if key not in seen:
            seen.add(key)
            result.append(pattern)
        if len(result) > MAX_RULE_COUNT:
            raise CleanupRuleError("{0}最多允许 {1} 条规则".format(label, MAX_RULE_COUNT))
    return tuple(result)


@dataclass(frozen=True)
class CleanupRules:
    """描述需要识别的文件名、目录名以及扫描范围。"""

    file_patterns: Tuple[str, ...] = DEFAULT_FILE_PATTERNS
    directory_patterns: Tuple[str, ...] = DEFAULT_DIRECTORY_PATTERNS
    recursive: bool = True
    download: DownloadJunkOptions = field(default_factory=DownloadJunkOptions)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "CleanupRules":
        """从网页或 JSON 数据构造并校验规则。"""

        file_patterns = normalize_patterns(
            data.get("file_patterns", DEFAULT_FILE_PATTERNS), "文件特征"
        )
        directory_patterns = normalize_patterns(
            data.get("directory_patterns", DEFAULT_DIRECTORY_PATTERNS), "文件夹特征"
        )
        recursive = data.get("recursive", True)
        if not isinstance(recursive, bool):
            raise CleanupRuleError("递归扫描选项必须是布尔值")
        try:
            download = DownloadJunkOptions.from_mapping(data.get("download", {}))
        except ValueError as error:
            raise CleanupRuleError(str(error)) from error
        return cls(file_patterns, directory_patterns, recursive, download)

    def to_mapping(self) -> Dict[str, Any]:
        """转换为可写入 JSON 和网页表单的数据。"""

        return {
            "file_patterns": list(self.file_patterns),
            "directory_patterns": list(self.directory_patterns),
            "recursive": self.recursive,
            "download": self.download.to_mapping(),
        }


class CleanupRuleStore:
    """负责垃圾特征配置的加载和原子保存。"""

    def __init__(self, path: Path | SettingsSection) -> None:
        self._settings = settings_store(path)
        self.path = self._settings.path

    def load(self) -> CleanupRules:
        try:
            payload = self._settings.read()
        except (OSError, ValueError) as error:
            raise CleanupRuleError(f"无法读取垃圾清理规则：{self.path}") from error
        return CleanupRules.from_mapping(payload)

    def save(self, rules: CleanupRules) -> None:
        try:
            self._settings.write(rules.to_mapping())
        except (OSError, ValueError) as error:
            raise CleanupRuleError(f"无法保存垃圾清理规则：{self.path}") from error


@dataclass(frozen=True)
class LearnedFileMatch:
    """表示文件命中了样本库中的精确内容特征。"""

    signature_id: int
    sample_name: str


class FileSignatureMatcher(Protocol):
    """定义扫描器所需的精确文件特征匹配接口。"""

    @property
    def count(self) -> int:
        """返回当前特征快照中的记录数量。"""

    def match_file(
        self, path: Path, file_size: int
    ) -> Optional[LearnedFileMatch]:
        """返回精确匹配结果；不匹配时返回空值。"""


class CleanupJournal(Protocol):
    """定义统一垃圾文件夹操作所需的持久化日志接口。"""

    def begin_move_log(
        self,
        source_path: Path,
        destination_path: Path,
        file_size: int,
        matched_rule: str,
        signature_id: Optional[int],
    ) -> int:
        """在文件移动前建立待处理日志。"""

    def finish_move_log(
        self,
        log_id: int,
        status: str,
        message: str,
        action: str,
        destination_path: Path,
        signature_id: Optional[int],
    ) -> None:
        """把待处理日志更新为成功或失败。"""

    def record_directory_removal(self, directory: Path, message: str) -> None:
        """记录清理后产生的空目录删除，供清理记录回溯。"""


@dataclass(frozen=True)
class CleanupCandidate:
    """表示一次扫描快照中的单个可清理项目。"""

    candidate_id: str
    path: Path
    relative_path: str
    kind: str
    size: int
    matched_rule: str
    fingerprint: FileFingerprint
    match_source: str = "rule"
    signature_id: Optional[int] = None
    download_evidence: Optional[DownloadEvidence] = None
    directory_manifest: str = ""

    def to_mapping(self) -> Dict[str, Any]:
        payload = {
            "id": self.candidate_id,
            "relative_path": self.relative_path,
            "kind": self.kind,
            "size": self.size,
            "matched_rule": self.matched_rule,
            "match_source": self.match_source,
        }
        if self.download_evidence is not None:
            payload["download"] = self.download_evidence.to_mapping()
        if self.kind == "file" and self.path.suffix.casefold() in IMAGE_EXTENSIONS:
            payload["image_preview"] = True
        return payload


@dataclass(frozen=True)
class CleanupScan:
    """保存扫描时固定下来的候选项目，防止客户端提交任意路径。"""

    scan_id: str
    target: Path
    candidates: Tuple[CleanupCandidate, ...]
    total_size: int
    warnings: Tuple[str, ...]
    truncated: bool
    created_at: float
    download_protected_count: int = 0
    media_stats: Dict[str, Any] = field(default_factory=dict)

    def to_mapping(self) -> Dict[str, Any]:
        return {
            "scan_id": self.scan_id,
            "target_path": str(self.target),
            "candidates": [candidate.to_mapping() for candidate in self.candidates],
            "total_count": len(self.candidates),
            "total_size": self.total_size,
            "warnings": list(self.warnings),
            "truncated": self.truncated,
            "download_protected_count": self.download_protected_count,
        }


@dataclass(frozen=True)
class CleanupSummary:
    """记录一次回收站或统一垃圾文件夹移动的结果。"""

    requested: int
    moved: int
    failed: int
    moved_size: int
    errors: Tuple[str, ...]
    overwritten: int = 0
    duplicates_deleted: int = 0
    renamed: int = 0
    destination_directory: str = ""
    removed_empty_directories: Tuple[str, ...] = ()

    def to_mapping(self) -> Dict[str, Any]:
        return {
            "requested": self.requested,
            "moved": self.moved,
            "failed": self.failed,
            "moved_size": self.moved_size,
            "errors": list(self.errors),
            "overwritten": self.overwritten,
            "duplicates_deleted": self.duplicates_deleted,
            "renamed": self.renamed,
            "destination_directory": self.destination_directory,
            "removed_empty_directories": list(self.removed_empty_directories),
        }


def _matches(name: str, patterns: Sequence[str]) -> Optional[str]:
    folded_name = name.casefold()
    for pattern in patterns:
        if fnmatch.fnmatchcase(folded_name, pattern.casefold()):
            return pattern
    return None


def _is_present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _path_key(path: Path) -> str:
    """生成适合当前平台比较的绝对路径键。"""

    try:
        resolved = Path(path).expanduser().resolve(strict=False)
    except (OSError, RuntimeError):
        resolved = Path(path).expanduser().absolute()
    return os.path.normcase(str(resolved))


def validate_cleanup_target(target: Path) -> Path:
    """解析目标目录，并拒绝文件系统根目录和用户主目录。"""

    try:
        resolved = plain_path(Path(target).expanduser()).resolve(strict=True)
    except ValueError as error:
        raise CleanupSafetyError(str(error)) from error
    except (OSError, RuntimeError) as error:
        raise CleanupSafetyError("垃圾清理目标路径不存在") from error
    if not resolved.is_dir():
        raise CleanupSafetyError("垃圾清理目标必须是文件夹")
    if resolved.parent == resolved:
        raise CleanupSafetyError("为避免误操作，不能扫描文件系统根目录")
    try:
        home = Path.home().resolve(strict=True)
    except OSError:
        home = Path.home().resolve()
    if resolved == home:
        raise CleanupSafetyError("为避免误操作，不能直接扫描用户主目录")
    return resolved


def validate_quarantine_directory(directory: Path) -> Path:
    """解析统一垃圾文件夹，并拒绝根目录、用户主目录和文件路径。"""

    try:
        resolved = plain_path(Path(directory).expanduser()).resolve(strict=False)
    except ValueError as error:
        raise CleanupSafetyError(str(error)) from error
    except (OSError, RuntimeError) as error:
        raise CleanupSafetyError("垃圾文件夹路径无效") from error
    if resolved.parent == resolved:
        raise CleanupSafetyError("垃圾文件夹不能设置为文件系统根目录")
    try:
        home = Path.home().resolve(strict=False)
    except OSError:
        home = Path.home().absolute()
    if resolved == home:
        raise CleanupSafetyError("垃圾文件夹不能直接设置为用户主目录")
    if resolved.exists() and not resolved.is_dir():
        raise CleanupSafetyError("垃圾文件夹路径已存在，但不是文件夹")
    return resolved


class CleanupScanner:
    """按名称规则和精确样本特征生成稳定的垃圾候选快照。"""

    def __init__(self, max_candidates: int = MAX_CANDIDATES) -> None:
        if max_candidates <= 0:
            raise ValueError("候选数量上限必须大于零")
        self.max_candidates = max_candidates

    def scan(
        self,
        target: Path,
        rules: CleanupRules,
        signature_matcher: Optional[FileSignatureMatcher] = None,
        excluded_paths: Sequence[Path] = (),
    ) -> CleanupScan:
        root = validate_cleanup_target(target)
        excluded = PathExclusions(excluded_paths)
        if excluded.contains(root):
            raise CleanupSafetyError("扫描目标不能与程序管理的文件夹相同")
        warnings: List[str] = []
        candidates: List[CleanupCandidate] = []
        truncated = False
        observed = 0
        report_progress("匹配名称规则与样本", path=root, unit="个文件")

        def record_error(error: OSError) -> None:
            warnings.append("无法访问：{0}".format(error.filename or str(error)))

        for current_text, directory_names, file_names in os.walk(
            str(root), topdown=True, followlinks=False, onerror=record_error
        ):
            current = Path(current_text)
            report_progress("匹配名称规则与样本", observed, path=current, detail="已发现 {0} 个候选项".format(len(candidates)), unit="个文件")
            directory_names.sort(key=str.casefold)
            file_names.sort(key=str.casefold)

            for directory_name in tuple(directory_names):
                path = current / directory_name
                if is_link_or_unreadable(path) or excluded.contains(path):
                    directory_names.remove(directory_name)
                    continue
                matched_rule = _matches(directory_name, rules.directory_patterns)
                if matched_rule is not None and excluded.protects_descendant(path):
                    warnings.append("保留包含关闭路径或程序管理文件的目录：{0}".format(path))
                    matched_rule = None
                if matched_rule is not None:
                    if directory_name in directory_names:
                        directory_names.remove(directory_name)
                    candidate = self._make_candidate(
                        root, path, matched_rule, warnings
                    )
                    if candidate is not None:
                        candidates.append(candidate)
                        report_candidate(root, candidate.path, candidate.fingerprint, candidate.kind,
                                         candidate.size, candidate.matched_rule, candidate.match_source)
                if len(candidates) >= self.max_candidates:
                    truncated = True
                    break
            if truncated:
                break

            for file_name in file_names:
                path = current / file_name
                observed += 1
                report_progress("匹配名称规则与样本", observed, path=path, detail="已发现 {0} 个候选项".format(len(candidates)), unit="个文件")
                if excluded.contains(path):
                    continue
                matched_rule = _matches(file_name, rules.file_patterns)
                match_source = "rule"
                signature_id: Optional[int] = None
                learned_match, known_fingerprint = self._match_signature(
                    path, signature_matcher, warnings
                )
                if learned_match is not None:
                    learned_label = "样本库：{0}".format(
                        learned_match.sample_name
                    )
                    matched_rule = (
                        "{0}；名称规则：{1}".format(
                            learned_label, matched_rule
                        )
                        if matched_rule is not None
                        else learned_label
                    )
                    match_source = "sample"
                    signature_id = learned_match.signature_id
                elif matched_rule is None:
                    continue
                candidate = self._make_candidate(
                    root,
                    path,
                    matched_rule,
                    warnings,
                    match_source=match_source,
                    signature_id=signature_id,
                    known_fingerprint=known_fingerprint,
                )
                if candidate is not None:
                    candidates.append(candidate)
                    report_candidate(root, candidate.path, candidate.fingerprint, candidate.kind,
                                     candidate.size, candidate.matched_rule, candidate.match_source)
                if len(candidates) >= self.max_candidates:
                    truncated = True
                    break
            if truncated:
                break
            if not rules.recursive:
                directory_names.clear()

        candidates.sort(key=lambda item: item.relative_path.casefold())
        return CleanupScan(
            scan_id=uuid.uuid4().hex,
            target=root,
            candidates=tuple(candidates),
            total_size=sum(candidate.size for candidate in candidates),
            warnings=tuple(warnings),
            truncated=truncated,
            created_at=time.monotonic(),
        )

    def _make_candidate(
        self,
        root: Path,
        path: Path,
        matched_rule: str,
        warnings: List[str],
        match_source: str = "rule",
        signature_id: Optional[int] = None,
        known_fingerprint: Optional[FileFingerprint] = None,
    ) -> Optional[CleanupCandidate]:
        try:
            fingerprint = known_fingerprint or _fingerprint(path)
            manifest_hash = ""
            if fingerprint[2] == stat.S_IFDIR:
                kind = "directory"
                summary, _ = tree_identity(path)
                size = int(summary["size"])
                manifest_hash = str(summary["manifest"])
            elif fingerprint[2] == stat.S_IFREG:
                kind = "file"
                size = max(0, fingerprint[3])
            else:
                return None
            relative_path = str(path.relative_to(root))
        except (OSError, ValueError) as error:
            warnings.append("无法读取：{0}（{1}）".format(path, error))
            return None
        return CleanupCandidate(
            candidate_id=uuid.uuid4().hex,
            path=path,
            relative_path=relative_path,
            kind=kind,
            size=size,
            matched_rule=matched_rule,
            fingerprint=fingerprint,
            match_source=match_source,
            signature_id=signature_id,
            directory_manifest=manifest_hash,
        )

    @staticmethod
    def _match_signature(
        path: Path,
        signature_matcher: Optional[FileSignatureMatcher],
        warnings: List[str],
    ) -> Tuple[Optional[LearnedFileMatch], Optional[FileFingerprint]]:
        """在哈希前后复核文件身份，避免把扫描中变化的文件加入快照。"""

        if signature_matcher is None or signature_matcher.count == 0:
            return None, None
        try:
            before = _fingerprint(path)
            if before[2] != stat.S_IFREG:
                return None, None
            learned_match = signature_matcher.match_file(path, max(0, before[3]))
            if learned_match is None:
                return None, None
            after = _fingerprint(path)
            if before != after:
                warnings.append("文件在特征识别期间发生变化：{0}".format(path))
                return None, None
            return learned_match, after
        except OSError as error:
            warnings.append("无法计算文件特征：{0}（{1}）".format(path, error))
            return None, None


class RecycleBin(ABC):
    """定义把一个路径移动到系统回收站的策略接口。"""

    @abstractmethod
    def move(self, path: Path) -> None:
        """把指定路径移动到回收站，失败时抛出异常。"""


class WindowsRecycleBin(RecycleBin):
    """使用 Windows Shell API 执行可恢复删除。"""

    def move(self, path: Path) -> None:
        from ctypes import wintypes

        class FileOperation(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", wintypes.WORD),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        operation = FileOperation()
        operation.wFunc = 3
        operation.pFrom = os.path.abspath(str(path)) + "\0\0"
        operation.pTo = None
        operation.fFlags = 0x0004 | 0x0010 | 0x0040 | 0x0400
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
        if result != 0 or operation.fAnyOperationsAborted:
            raise RecycleBinError(
                "Windows 回收站操作失败，错误码 {0}".format(result)
            )


class GioRecycleBin(RecycleBin):
    """使用 Linux 桌面环境常见的 gio 命令移动到回收站。"""

    def __init__(self, executable: str) -> None:
        self.executable = executable

    def move(self, path: Path) -> None:
        try:
            result = subprocess.run(
                [self.executable, "trash", str(path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RecycleBinError("无法调用 Linux 回收站服务") from error
        if result.returncode != 0:
            message = result.stdout.decode("utf-8", errors="replace").strip()
            raise RecycleBinError(message or "Linux 回收站操作失败")


def discover_recycle_bin() -> RecycleBin:
    """根据当前平台选择可恢复删除策略。"""

    system_name = platform.system()
    if system_name == "Windows":
        return WindowsRecycleBin()
    if system_name == "Linux":
        executable = shutil.which("gio")
        if executable:
            return GioRecycleBin(executable)
        raise RecycleBinError(
            "当前 Linux 环境未找到 gio，无法保证可恢复删除；请安装 GLib 工具"
        )
    raise RecycleBinError("当前平台暂未提供安全的系统回收站接口")


@dataclass(frozen=True)
class QuarantineMoveResult:
    """记录一次统一垃圾文件夹清理的实际目标和处理动作。"""

    destination: Path
    action: str
    warning: str = ""


def _regular_files_are_identical(first: Path, second: Path) -> bool:
    """逐块比较两个普通文件，读取失败时按不相同处理。"""

    try:
        if first.is_symlink() or second.is_symlink():
            return False
        if not first.is_file() or not second.is_file():
            return False
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as first_stream, second.open("rb") as second_stream:
            while True:
                first_chunk = first_stream.read(1024 * 1024)
                second_chunk = second_stream.read(1024 * 1024)
                if first_chunk != second_chunk:
                    return False
                if not first_chunk:
                    return True
    except OSError:
        return False


def _next_available_destination(source: Path, destination: Path) -> Path:
    """为同名但内容不同的项目生成可读且不冲突的新名称。"""

    suffix = ""
    stem = destination.name
    if not source.is_dir() or source.is_symlink():
        suffix = "".join(destination.suffixes)
        if suffix and len(suffix) < len(destination.name):
            stem = destination.name[: -len(suffix)]
    for index in range(2, 10002):
        candidate = destination.with_name(
            "{0} ({1}){2}".format(stem, index, suffix)
        )
        if not _is_present(candidate):
            return candidate
    raise QuarantineMoveError("同名项目过多，无法生成新的垃圾文件名")


class LocalQuarantineMover:
    """把项目移入统一垃圾文件夹，并安全处理重复或同名项目。"""

    def move(self, source: Path, directory: Path, *, expected: Optional[FileFingerprint] = None,
             manifest_hash: str = "") -> QuarantineMoveResult:
        quarantine = validate_quarantine_directory(directory)
        try:
            source = plain_path(source)
            expected = expected or _fingerprint(source)
            if source == quarantine or source in quarantine.parents or quarantine in source.parents:
                raise QuarantineMoveError("来源和垃圾文件夹不能相互包含")
            quarantine.mkdir(parents=True, exist_ok=True)
            destination = plain_path(quarantine) / source.name
            action = "moved"
            if _is_present(destination):
                if expected[2] == stat.S_IFREG and not is_link_or_unreadable(destination):
                    existing = _fingerprint(destination)
                    if existing[2] == stat.S_IFREG and _regular_files_are_identical(source, destination):
                        # 只删除比对过的普通文件，任一端发生替换都不能继续去重。
                        if (_fingerprint(plain_path(source)) != expected
                                or _fingerprint(plain_path(destination)) != existing
                                or source.resolve(strict=True) == destination.resolve(strict=True)):
                            raise QuarantineMoveError("比对期间文件发生变化，已保留来源")
                        source.unlink()
                        return QuarantineMoveResult(destination, "duplicate_deleted")
                destination = _next_available_destination(source, destination)
                action = "renamed"
            transfer_exclusive(source, destination, expected=expected, manifest_hash=manifest_hash)
        except (OSError, ValueError) as error:
            raise QuarantineMoveError(f"无法移动到垃圾文件夹（{error}）") from error
        return QuarantineMoveResult(destination, action)


class CleanupService:
    """编排扫描快照校验、回收站或统一垃圾文件夹移动操作。"""

    def __init__(
        self,
        scanner: Optional[CleanupScanner] = None,
        recycle_bin: Optional[RecycleBin] = None,
        quarantine_mover: Optional[LocalQuarantineMover] = None,
    ) -> None:
        self.scanner = scanner or CleanupScanner()
        self._recycle_bin = recycle_bin
        self._quarantine_mover = quarantine_mover or LocalQuarantineMover()

    def scan(
        self,
        target: Path,
        rules: CleanupRules,
        signature_matcher: Optional[FileSignatureMatcher] = None,
        excluded_paths: Sequence[Path] = (),
    ) -> CleanupScan:
        return self.scan_many((target,), rules, signature_matcher, excluded_paths)[0]

    def scan_many(
        self, targets: Sequence[Path], rules: CleanupRules,
        signature_matcher: Optional[FileSignatureMatcher] = None,
        excluded_paths: Sequence[Path] = (),
        *, media_only: bool = False,
    ) -> Tuple[CleanupScan, ...]:
        """共享本轮目录盘点，跨多个扫描根目录识别重复附带文件。"""

        roots = tuple(dict.fromkeys(validate_cleanup_target(target) for target in targets))
        # 深度检查单独盘点，不执行重复内容分组和合集推测，可容纳更大的照片库。
        analyzer = DownloadJunkAnalyzer(max_files=300_000) if media_only else DownloadJunkAnalyzer()
        analysis = analyzer.analyze(
            roots, rules.download, rules.recursive, excluded_paths, rules.directory_patterns,
            media_only=media_only,
        )
        by_root: Dict[Path, List[DownloadEvidence]] = {}
        for evidence in analysis.matches.values():
            by_root.setdefault(evidence.file.root, []).append(evidence)
        protected_by_root = {root: 0 for root in roots}
        for path in analysis.protected_files:
            for root in roots:
                if root in path.parents:
                    protected_by_root[root] += 1
                    break
        scans: List[CleanupScan] = []
        remaining = self.scanner.max_candidates
        for index, root in enumerate(roots):
            if remaining <= 0:
                break
            if media_only:
                report_progress("复核媒体候选", index, len(roots), root, unit="个目录")
                scan = CleanupScan(uuid.uuid4().hex, root, (), 0, (), False, time.monotonic())
            else:
                report_progress("扫描名称规则与样本", index, len(roots), root, unit="个目录")
                scan = self.scanner.scan(root, rules, signature_matcher, excluded_paths)
            warnings = list(scan.warnings)
            if index == 0:
                warnings.extend(analysis.warnings)
            candidates = {item.path: item for item in scan.candidates}
            overflow = False
            for evidence in by_root.get(root, ()):
                item = evidence.file
                try:
                    if item.path.resolve(strict=True) != item.path or _fingerprint(item.path) != item.fingerprint:
                        raise CleanupSafetyError("文件在识别后发生变化")
                    previous = candidates.get(item.path)
                    if previous is not None:
                        candidates[item.path] = replace(previous, download_evidence=evidence)
                    elif len(candidates) < remaining:
                        candidates[item.path] = CleanupCandidate(
                            uuid.uuid4().hex, item.path, str(item.path.relative_to(root)), "file", item.size,
                            "；".join(evidence.reasons), item.fingerprint, "download", download_evidence=evidence,
                        )
                    else:
                        overflow = True
                except (OSError, ValueError, CleanupError) as error:
                    warnings.append("下载识别跳过变化文件：{0}（{1}）".format(item.path, error))
            ordered = tuple(sorted(candidates.values(), key=lambda item: item.relative_path.casefold()))
            truncated = scan.truncated or analysis.truncated or overflow or len(ordered) > remaining
            ordered = ordered[:remaining]
            remaining -= len(ordered)
            if remaining == 0 and index < len(roots) - 1:
                truncated = True
                warnings.append("候选项达到上限，后续目录未继续生成预览。")
            scans.append(replace(scan, candidates=ordered, total_size=sum(item.size for item in ordered),
                                 warnings=tuple(warnings), truncated=truncated,
                                 download_protected_count=protected_by_root[root],
                                 media_stats=analysis.media_stats if index == 0 else {}))
        return tuple(scans)

    def _record_directory_removal(
        self, journal: Optional[CleanupJournal], directory: Path
    ) -> None:
        recorder = getattr(journal, "record_directory_removal", None)
        if recorder is None:
            return
        try:
            recorder(directory, "清理后目录为空，已删除")
        except CleanupError:
            # 目录已经删除；记录失败不应把清理结果改成失败。
            pass

    def _prune_empty_directories(
        self,
        start: Path,
        root: Path,
        journal: Optional[CleanupJournal],
        removed: List[str],
        seen: set,
    ) -> None:
        """从清理项的父目录向上删除空目录，扫描根目录和符号链接保持不变。"""

        directory = start
        while directory != root and root in directory.parents:
            try:
                if is_link_or_unreadable(directory) or not directory.is_dir():
                    return
                if any(directory.iterdir()):
                    return
                directory.rmdir()
            except OSError:
                return
            try:
                relative = str(directory.relative_to(root))
            except ValueError:
                return
            if relative not in seen:
                seen.add(relative)
                removed.append(relative)
            self._record_directory_removal(journal, directory)
            directory = directory.parent

    def clean(
        self,
        scan: CleanupScan,
        selected_ids: Sequence[str],
        quarantine_directory: Optional[Path] = None,
        journal: Optional[CleanupJournal] = None,
    ) -> CleanupSummary:
        """只处理服务端快照中的选中项，并在操作前复核文件身份。"""

        if time.monotonic() - scan.created_at > SCAN_TTL_SECONDS:
            raise CleanupSafetyError("扫描结果已过期，请重新扫描后再清理")
        if isinstance(selected_ids, (str, bytes)):
            raise CleanupSafetyError("选中项目格式不正确")
        unique_ids = list(dict.fromkeys(str(item) for item in selected_ids))
        if not unique_ids:
            raise CleanupSafetyError("请至少选择一个待清理项目")

        candidates_by_id = {
            candidate.candidate_id: candidate for candidate in scan.candidates
        }
        if any(candidate_id not in candidates_by_id for candidate_id in unique_ids):
            raise CleanupSafetyError("选中项目不属于当前扫描结果，请重新扫描")

        quarantine: Optional[Path] = None
        recycle_bin: Optional[RecycleBin] = None
        if quarantine_directory is None:
            recycle_bin = self._recycle_bin or discover_recycle_bin()
        else:
            quarantine = validate_quarantine_directory(quarantine_directory)
            if quarantine == scan.target:
                raise CleanupSafetyError("垃圾文件夹不能与扫描目标相同")
            try:
                scan.target.relative_to(quarantine)
            except ValueError:
                pass
            else:
                raise CleanupSafetyError("不能扫描垃圾文件夹本身或其子目录")
        selected = [candidates_by_id[candidate_id] for candidate_id in unique_ids]
        selected.sort(
            key=lambda item: len(item.path.parts),
            reverse=True,
        )
        moved = 0
        moved_size = 0
        duplicates_deleted = 0
        renamed = 0
        errors: List[str] = []
        removed_directories: List[str] = []
        removed_seen: set = set()

        for index, candidate in enumerate(selected):
            report_progress("清理选中项目", index, len(selected), candidate.path,
                            "已成功 {0} 项，失败 {1} 项".format(moved, len(errors)))
            log_id: Optional[int] = None
            action = "moved"
            destination = (
                quarantine / candidate.path.name if quarantine is not None else None
            )
            try:
                if journal is not None and destination is not None:
                    log_id = journal.begin_move_log(
                        candidate.path,
                        destination,
                        candidate.size,
                        candidate.matched_rule,
                        candidate.signature_id,
                    )
                candidate.path.relative_to(scan.target)
                if candidate.path == scan.target:
                    raise CleanupSafetyError("不能清理扫描根目录")
                if quarantine is not None and candidate.kind == "directory":
                    try:
                        quarantine.relative_to(
                            candidate.path.resolve(strict=False)
                        )
                    except ValueError:
                        pass
                    else:
                        raise CleanupSafetyError(
                            "不能移动包含垃圾文件夹本身的目录"
                        )
                if not _is_present(candidate.path):
                    raise CleanupSafetyError("项目已不存在")
                if _fingerprint(plain_path(candidate.path)) != candidate.fingerprint:
                    raise CleanupSafetyError("项目在扫描后发生变化，请重新扫描")
                if candidate.kind not in {"file", "directory"} or candidate.path.resolve(strict=True) != candidate.path:
                    raise CleanupSafetyError("路径发生变化，请重新扫描")
                if candidate.kind == "directory" and not candidate.directory_manifest:
                    raise CleanupSafetyError("文件夹缺少内容快照，请重新扫描")
                if candidate.download_evidence is not None and candidate.download_evidence.sha256:
                    if stable_sha256(candidate.path, candidate.fingerprint) != candidate.download_evidence.sha256:
                        raise CleanupSafetyError("重复文件的内容在扫描后发生变化，请重新扫描")
                message = "已移入系统回收站"
                if quarantine is not None:
                    move_result = self._quarantine_mover.move(
                        candidate.path, quarantine, expected=candidate.fingerprint,
                        manifest_hash=candidate.directory_manifest,
                    )
                    destination = move_result.destination
                    action = move_result.action
                    message = {
                        "duplicate_deleted": (
                            "垃圾文件夹已有内容完全相同的文件，"
                            "已删除来源并保留现有文件"
                        ),
                        "renamed": (
                            "垃圾文件夹存在同名但内容不同的项目，"
                            "已自动改名后移动"
                        ),
                    }.get(action, "已移动到垃圾文件夹")
                    if move_result.warning:
                        message = "{0}；{1}".format(
                            message, move_result.warning
                        )
                elif recycle_bin is not None:
                    if candidate.kind == "directory" and tree_identity(candidate.path)[0]["manifest"] != candidate.directory_manifest:
                        raise CleanupSafetyError("文件夹内容已变化，请重新扫描")
                    recycle_bin.move(candidate.path)
                if journal is not None and log_id is not None:
                    journal.finish_move_log(
                        log_id,
                        "success",
                        message,
                        action,
                        destination,
                        candidate.signature_id,
                    )
                moved += 1
                moved_size += candidate.size
                duplicates_deleted += int(action == "duplicate_deleted")
                renamed += int(action == "renamed")
                self._prune_empty_directories(
                    candidate.path.parent,
                    scan.target,
                    journal,
                    removed_directories,
                    removed_seen,
                )
            except (CleanupError, OSError, ValueError) as error:
                if journal is not None and log_id is not None:
                    try:
                        journal.finish_move_log(
                            log_id,
                            "failed",
                            str(error),
                            "failed",
                            destination,
                            candidate.signature_id,
                        )
                    except CleanupError:
                        pass
                errors.append("{0}：{1}".format(candidate.relative_path, error))

        report_progress("清理选中项目", len(selected), len(selected), detail="已成功 {0} 项，失败 {1} 项".format(moved, len(errors)))
        return CleanupSummary(
            requested=len(selected),
            moved=moved,
            failed=len(errors),
            moved_size=moved_size,
            errors=tuple(errors),
            overwritten=0,
            duplicates_deleted=duplicates_deleted,
            renamed=renamed,
            destination_directory=str(quarantine) if quarantine else "",
            removed_empty_directories=tuple(removed_directories),
        )

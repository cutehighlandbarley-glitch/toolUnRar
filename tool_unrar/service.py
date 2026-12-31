"""协调扫描、密码测试和实际解压的应用服务层。"""

from __future__ import annotations

import os
from collections import deque
from dataclasses import replace
from datetime import datetime
from pathlib import Path, PurePath
from typing import Callable, Deque, Dict, List, Optional, Sequence, Tuple

from .archive_checks import compare_totals
from .archive_sources import ArchiveSources, source_volumes
from .archive_index import DirectoryListing
from .backend import ArchiveBackend
from .extraction_output import output_stage, publish_output
from .managed_paths import application_paths, scan_exclusions
from .models import (
    AppSettings,
    ArchivePhase,
    BatchSummary,
    CancellationToken,
    EventKind,
    ExtractionEvent,
    ExtractionResult,
    PasswordCandidate,
    PasswordCheckStatus,
    ResultStatus,
)
from .passwords import PasswordBook
from .progress import observe_archive, report_archive
from .password_stats import PasswordRanking, PasswordStatistics, PasswordStatisticsError
from .scan_cache import ScanCache
from .task_queue import QueueCheckpoint
from .scanner import ArchiveScanner, ArchiveScanProgress, ScanResult, archive_base_name
from .local_tools import file_snapshot
from .path_selection import PathExclusions, absolute_path, input_path


EventCallback = Callable[[ExtractionEvent], None]
ArchiveFingerprint = Tuple[int, int, int, int]
ArchiveSnapshot = Dict[str, Tuple[Path, ArchiveFingerprint]]
MAX_GENERATED_ARCHIVE_DEPTH = 8
MAX_GENERATED_ARCHIVES = 1000


def _normalized_path_key(path: PurePath) -> str:
    """生成用于跨平台去重的绝对路径键。"""

    try:
        resolved = Path(path).resolve(strict=False)
    except (OSError, RuntimeError):
        resolved = Path(os.path.abspath(str(path)))
    return os.path.normcase(str(resolved))


def scan_configured_targets(
    settings: AppSettings,
    scanner: Optional[ArchiveScanner] = None,
    cancellation: Optional[CancellationToken] = None,
    progress: Optional[ArchiveScanProgress] = None,
    scan_cache: Optional[ScanCache] = None,
    managed_paths: Sequence[Path] = (),
) -> ScanResult:
    """按配置顺序扫描多个路径，并对重复压缩包和警告去重；目录无变更时复用上次扫描结果。"""

    targets = settings.scan_targets
    if not targets:
        raise ValueError("请至少添加并启用一个待扫描路径")

    excluded_paths = scan_exclusions(targets, settings.disabled_target_paths, managed_paths, settings.follow_symlinks)
    cache_options = {
        "cache_format": 3,
        "extensions": [ext.casefold() for ext in settings.extensions],
        "excluded_extensions": [ext.casefold() for ext in settings.excluded_extensions],
        "include_extensionless_files": bool(settings.include_extensionless_files),
        "recursive": bool(settings.recursive),
        "follow_symlinks": bool(settings.follow_symlinks),
        "disabled_target_paths": sorted(str(p) for p in excluded_paths),
    }
    fingerprint = ""
    entry_count = 0
    complete = False
    inventory: dict[Path, DirectoryListing] = {}
    directory_index = None
    if scan_cache is not None and not settings.follow_symlinks:
        hit, fingerprint, entry_count, complete = scan_cache.lookup(
            "extract",
            targets,
            cache_options,
            inventory=inventory,
            disabled_paths=excluded_paths,
            recursive=settings.recursive,
            follow_symlinks=settings.follow_symlinks,
            progress=progress.checking_tree if progress else None,
            cancelled=(lambda: cancellation.is_cancelled) if cancellation else None,
        )
        if cancellation and cancellation.is_cancelled:
            return ScanResult((), cancelled=True)
        if hit is not None and isinstance(hit.payload, dict):
            names = hit.payload.get("archives")
            if isinstance(names, list) and all(isinstance(name, str) for name in names):
                cached_archives = tuple(Path(item) for item in names)
                # 只有盘点中见过的普通文件或用户指定的单个文件才可以进入执行队列。
                omitted = PathExclusions(excluded_paths)
                single_targets = {absolute_path(path) for path in targets if path.is_file() and not omitted.contains(path)}
                by_dir = {}
                for item in cached_archives:
                    if item not in single_targets:
                        by_dir.setdefault(item.parent, set()).add(item.name)
                valid = all(parent in inventory and files.issubset(inventory[parent].files)
                            for parent, files in by_dir.items())
                if valid and len(set(cached_archives)) == len(cached_archives) and all(
                    not ArchiveScanner.matches(path, settings.excluded_extensions)
                    and ArchiveScanner.is_primary_volume(path)
                    and (ArchiveScanner.matches(path, settings.extensions)
                         or (settings.include_extensionless_files and ArchiveScanner.is_extensionless(path)))
                    for path in cached_archives
                ):
                    if progress is not None:
                        progress.files = sum(len(record.files) for record in inventory.values()) + len(single_targets)
                        for archive in cached_archives:
                            progress.checked(archive, archive, count=0)
                        progress.finish()
                    return ScanResult(cached_archives, cached=True, cached_at=hit.scanned_at)
        if inventory:
            directory_index = scan_cache.open_directory_index(cache_options, inventory)

    active_scanner = scanner or ArchiveScanner()
    archives: List[Path] = []
    warnings: List[str] = []
    skipped_dirs: List[Path] = []
    cached_dir_count = 0
    archive_keys = set()
    warning_keys = set()
    target_keys = set()

    for target in targets:
        if cancellation is not None and cancellation.is_cancelled:
            return ScanResult(
                tuple(archives),
                tuple(warnings),
                cancelled=True,
                skipped_dirs=tuple(skipped_dirs),
                cached_dir_count=cached_dir_count,
            )
        target_key = absolute_path(target)
        if target_key in target_keys:
            continue
        target_keys.add(target_key)
        result = active_scanner.scan(
            target=target,
            extensions=settings.extensions,
            recursive=settings.recursive,
            follow_symlinks=settings.follow_symlinks,
            cancellation=cancellation,
            excluded_extensions=settings.excluded_extensions,
            include_extensionless_files=settings.include_extensionless_files,
            excluded_paths=excluded_paths,
            progress=progress,
            directory_index=directory_index,
        )
        skipped_dirs.extend(result.skipped_dirs)
        cached_dir_count += result.cached_dir_count
        for warning in result.warnings:
            if warning not in warning_keys:
                warning_keys.add(warning)
                warnings.append(warning)
        for archive in result.archives:
            archive_key = absolute_path(archive)
            if archive_key not in archive_keys:
                archive_keys.add(archive_key)
                archives.append(archive)
        if result.cancelled:
            return ScanResult(
                tuple(archives),
                tuple(warnings),
                cancelled=True,
                skipped_dirs=tuple(skipped_dirs),
                cached_dir_count=cached_dir_count,
            )

    if scan_cache is not None and complete and fingerprint and not warnings:
        scan_cache.store(
            "extract",
            targets,
            cache_options,
            fingerprint,
            entry_count,
            {"archives": [str(item) for item in archives], "warnings": list(warnings)},
            item_count=len(archives),
            message="找到 {0} 个压缩包".format(len(archives)),
        )

    return ScanResult(
        tuple(archives),
        tuple(warnings),
        skipped_dirs=tuple(skipped_dirs),
        cached_dir_count=cached_dir_count,
    )


class BatchExtractionService:
    """不依赖命令行或图形界面的批量解压服务。"""

    def __init__(
        self,
        backend: ArchiveBackend,
        scanner: Optional[ArchiveScanner] = None,
        password_statistics: Optional[PasswordStatistics] = None,
        config_path: Optional[Path] = None,
        scan_cache: Optional[ScanCache] = None,
        protected_output_paths: Sequence[Path] = (),
    ) -> None:
        self._backend = backend
        self._scanner = scanner or ArchiveScanner()
        self._password_statistics = password_statistics
        self._config_path = config_path
        self._scan_cache = scan_cache
        built_in = application_paths(config_path) if config_path is not None else ()
        self._protected_output_paths = tuple(dict.fromkeys((*built_in, *protected_output_paths)))

    def scan(
        self,
        settings: AppSettings,
        cancellation: Optional[CancellationToken] = None,
        progress: Optional[ArchiveScanProgress] = None,
    ) -> ScanResult:
        return scan_configured_targets(
            settings=settings,
            scanner=self._scanner,
            cancellation=cancellation,
            progress=progress,
            scan_cache=self._scan_cache,
            managed_paths=(*self._protected_output_paths, settings.password_file),
        )

    @staticmethod
    def _scan_progress(
        callback: Optional[EventCallback], stage: str, *, initial: bool = False,
    ) -> Optional[ArchiveScanProgress]:
        if callback is None:
            return None
        return ArchiveScanProgress(
            lambda update: callback(ExtractionEvent(EventKind.SCAN_PROGRESS, scan=update)),
            stage, initial=initial, archive_key=_normalized_path_key,
        )

    def run(
        self,
        settings: AppSettings,
        password_book: PasswordBook,
        cancellation: Optional[CancellationToken] = None,
        callback: Optional[EventCallback] = None,
        initial_queue: Optional[Sequence[Tuple[Path, int]]] = None,
        before_archive: Optional[Callable[[], bool]] = None,
        checkpoint: Optional[Callable[..., None]] = None,
        restored_generated_count: int = 0,
        checkpoint_writer: Optional[QueueCheckpoint] = None,
    ) -> BatchSummary:
        token = cancellation or CancellationToken()
        excluded = PathExclusions((*settings.disabled_target_paths, *self._protected_output_paths, settings.password_file))
        if initial_queue is not None:
            initial_queue = tuple((path, depth) for path, depth in initial_queue if not excluded.contains(path))
        self._emit(callback, ExtractionEvent(EventKind.SCAN_STARTED))
        if initial_queue is None:
            progress = self._scan_progress(callback, "正在扫描压缩包", initial=True)
            scan_result = self.scan(settings, token, progress)
            if progress is not None:
                progress.finish()
        else:
            scan_result = ScanResult(tuple(path for path, _ in initial_queue))
        for warning in scan_result.warnings:
            self._emit(
                callback,
                ExtractionEvent(EventKind.SCAN_WARNING, message=warning),
            )

        if scan_result.cancelled or token.is_cancelled:
            if scan_result.cached_dir_count > 0:
                self._emit(
                    callback,
                    ExtractionEvent(
                        EventKind.SCAN_WARNING,
                        message="扫描已停止，已缓存 {0} 个已完成目录，下次无变更将自动跳过".format(
                            scan_result.cached_dir_count
                        ),
                    ),
                )
            summary = BatchSummary(
                results=(),
                scan_warnings=scan_result.warnings,
                interrupted=True,
            )
            self._emit(
                callback,
                ExtractionEvent(EventKind.BATCH_COMPLETED, summary=summary),
            )
            return summary

        total = len(scan_result.archives)
        if scan_result.cached:
            try:
                stamp = datetime.fromisoformat(scan_result.cached_at).astimezone().strftime("%m-%d %H:%M")
            except (ValueError, TypeError, OverflowError, OSError):
                stamp = "上次"
            scan_message = f"目录无变更，复用{stamp}的扫描结果，找到 {total} 个压缩包"
        elif scan_result.skipped_dirs:
            scan_message = "找到 {0} 个压缩包（已跳过 {1} 个无变更目录树）".format(total, len(scan_result.skipped_dirs))
        else:
            scan_message = "找到 {0} 个压缩包".format(total)
        self._emit(
            callback,
            ExtractionEvent(
                EventKind.SCAN_COMPLETED,
                message=scan_message,
                total=total,
            ),
        )

        results: List[ExtractionResult] = []
        scan_warnings = list(scan_result.warnings)
        warning_keys = set(scan_warnings)
        interrupted = False
        queue: Deque[Tuple[Path, int]] = deque(initial_queue if initial_queue is not None else ((archive, 0) for archive in scan_result.archives))
        pending_keys = {
            self._archive_path_key(archive) for archive in scan_result.archives
        }
        seen_versions = set()
        generated_count = restored_generated_count
        generated_limit_warned = False
        depth_limit_warned = False
        current = 0

        def record_warning(message: str) -> None:
            """记录一次去重警告并同步给调用界面。"""

            if not message or message in warning_keys:
                return
            warning_keys.add(message)
            scan_warnings.append(message)
            self._emit(
                callback,
                ExtractionEvent(EventKind.SCAN_WARNING, message=message),
            )

        statistics = self._password_statistics
        ranking = PasswordRanking()
        if queue:
            try:
                statistics = statistics or PasswordStatistics.for_password_file(settings.password_file, self._config_path)
                ranking = statistics.snapshot()
            except PasswordStatisticsError as error:
                statistics = None
                record_warning("{0}；本次按密码本顺序尝试，不影响解压".format(error))
        candidates = tuple(password_book)
        ordered_candidates = ranking.ordered(candidates)

        if checkpoint_writer is not None:
            checkpoint_writer.begin(queue, generated_count)

        while queue:
            if token.is_cancelled or (before_archive is not None and not before_archive()):
                interrupted = True
                break
            if checkpoint is not None:
                checkpoint(tuple(queue), None, None, generated_count)
            archive, depth = queue.popleft()
            current += 1
            archive_key = self._archive_path_key(archive)
            pending_keys.discard(archive_key)
            current_version = self._archive_version(archive)
            if current_version is not None:
                seen_versions.add(current_version)
            total = current + len(queue)
            self._emit(
                callback,
                ExtractionEvent(
                    EventKind.ARCHIVE_STARTED,
                    message=str(archive),
                    current=current,
                    total=total,
                ),
            )

            def phase(stage: str, percent: Optional[int], elapsed: float) -> None:
                self._emit(callback, ExtractionEvent(
                    EventKind.ARCHIVE_PROGRESS, message=stage, current=current, total=total,
                    phase=ArchivePhase(str(archive), percent, elapsed),
                ))

            with observe_archive(phase):
                archive_fingerprint = None
                # 删除成功的源包不会留在原处，若以后出现同名文件，恢复时始终把它当作新输入。
                if (checkpoint_writer is not None or checkpoint is not None) and not settings.delete_after_success:
                    try:
                        archive_fingerprint = file_snapshot(
                            archive, cancelled=lambda: token.is_cancelled,
                            on_read=lambda done, size: report_archive("正在校验源包", done * 100 // max(1, size)),
                        )
                    except InterruptedError:
                        interrupted = True
                        break
                    except (OSError, ValueError) as error:
                        record_warning("无法建立文件检查点：{0}".format(error))
                published: List[Path] = []
                new_entries: list[tuple[Path, int]] = []
                archive_candidates = ordered_candidates
                if statistics is not None:
                    try:
                        archive_candidates = statistics.context_order(archive.parent, settings.password_origin_url, ordered_candidates)
                    except PasswordStatisticsError as error:
                        record_warning("目录密码优先级读取失败：{0}；继续使用全局排序".format(error))
                result, matched_candidate = self._extract_one(
                    archive=archive,
                    settings=settings,
                    candidates=archive_candidates,
                    published=published,
                    excluded=excluded,
                    pending_keys=pending_keys,
                    cancellation=token,
                    callback=callback,
                    current=current,
                    total=total,
                )
            results.append(result)
            if matched_candidate is not None and result.status is ResultStatus.SUCCESS:
                if statistics is not None:
                    try:
                        updated = statistics.record_success(matched_candidate.value, str(archive.parent))
                        # 一次任务内固定权重；用户的新设置从下一次任务开始使用。
                        ranking = replace(updated, weights=ranking.weights)
                    except PasswordStatisticsError as error:
                        statistics = None
                        record_warning("{0}；后续统计仅在内存中学习，解压结果不受影响".format(error))
                if statistics is None:
                    ranking = ranking.learned(matched_candidate.value)
                ordered_candidates = ranking.ordered(candidates)
            if result.status is ResultStatus.CANCELLED:
                interrupted = True

            if (
                result.status is ResultStatus.SUCCESS
                and settings.extract_generated_archives
            ):
                if depth >= MAX_GENERATED_ARCHIVE_DEPTH:
                    if not depth_limit_warned:
                        record_warning(
                            "已达到嵌套解压 {0} 层安全上限，未继续扫描更深层输出".format(
                                MAX_GENERATED_ARCHIVE_DEPTH
                            )
                        )
                        depth_limit_warned = True
                elif result.output_directory is not None:
                    generated_after, warnings = self._generated_archives(
                        published, settings, token,
                        self._scan_progress(callback, "正在扫描新生成的压缩包"),
                    )
                    for warning in warnings:
                        record_warning(warning)
                    discovered = []
                    for key, (path, fingerprint) in generated_after.items():
                        version = (key,) + fingerprint
                        if key in pending_keys or version in seen_versions:
                            continue
                        discovered.append((key, path, version))
                    discovered.sort(
                        key=lambda item: str(item[1]).casefold()
                    )
                    remaining = max(
                        0, MAX_GENERATED_ARCHIVES - generated_count
                    )
                    accepted = discovered[:remaining]
                    for key, path, _ in accepted:
                        new_entries.append((path, depth + 1))
                        queue.append((path, depth + 1))
                        pending_keys.add(key)
                    generated_count += len(accepted)
                    if accepted:
                        total = current + len(queue)
                        self._emit(
                            callback,
                            ExtractionEvent(
                                EventKind.ARCHIVES_DISCOVERED,
                                message="发现 {0} 个新生成的压缩包，已加入队列".format(
                                    len(accepted)
                                ),
                                current=current,
                                total=total,
                            ),
                        )
                    if len(discovered) > len(accepted) and not generated_limit_warned:
                        record_warning(
                            "新生成压缩包已达到 {0} 个任务安全上限，其余项目未加入队列".format(
                                MAX_GENERATED_ARCHIVES
                            )
                        )
                        generated_limit_warned = True
            total = current + len(queue)
            if checkpoint_writer is not None:
                checkpoint_writer.advance(result, archive_fingerprint, new_entries, generated_count)
            if checkpoint is not None:
                remaining = ((archive, depth), *queue) if result.status is ResultStatus.CANCELLED else tuple(queue)
                checkpoint(remaining, result, archive_fingerprint, generated_count)
            self._emit(
                callback,
                ExtractionEvent(
                    EventKind.ARCHIVE_COMPLETED,
                    message=result.message,
                    current=current,
                    total=total,
                    result=result,
                ),
            )
            if interrupted:
                break

        summary = BatchSummary(
            results=tuple(results),
            scan_warnings=tuple(scan_warnings),
            interrupted=interrupted,
        )
        self._emit(
            callback,
            ExtractionEvent(EventKind.BATCH_COMPLETED, summary=summary),
        )
        return summary

    @staticmethod
    def _archive_path_key(path: Path) -> str:
        """生成用于跨平台去重的压缩包绝对路径键。"""

        return _normalized_path_key(path)

    @classmethod
    def _archive_version(
        cls, path: Path
    ) -> Optional[Tuple[str, int, int, int, int]]:
        """读取路径和文件元数据组成的版本标识。"""

        try:
            file_stat = Path(path).stat()
        except OSError:
            return None
        return (
            cls._archive_path_key(path),
            int(file_stat.st_dev),
            int(file_stat.st_ino),
            int(file_stat.st_size),
            int(file_stat.st_mtime_ns),
        )

    def _generated_archives(
        self,
        published: Sequence[Path],
        settings: AppSettings,
        cancellation: CancellationToken,
        progress: Optional[ArchiveScanProgress] = None,
    ) -> Tuple[ArchiveSnapshot, Tuple[str, ...]]:
        """只检查实际新增的目录与文件，避免反复扫描共用输出目录或解压无关文件。"""

        snapshot: ArchiveSnapshot = {}
        warnings: List[str] = []
        for root in published:
            if cancellation.is_cancelled:
                break
            if root.is_file() and not (
                ArchiveScanner.matches(root, settings.extensions)
                or (settings.include_extensionless_files and ArchiveScanner.is_extensionless(root))
            ):
                continue
            scan = self._scanner.scan(
                target=root,
                extensions=settings.extensions,
                recursive=True,
                follow_symlinks=False,
                cancellation=cancellation,
                excluded_extensions=settings.excluded_extensions,
                include_extensionless_files=settings.include_extensionless_files,
                excluded_paths=settings.disabled_target_paths,
                progress=progress,
            )
            warnings.extend(scan.warnings)
            try:
                resolved_root = root.resolve(strict=True)
            except (OSError, RuntimeError) as error:
                warnings.append(f"无法读取解压输出 {root}，{error}")
                continue
            for archive in scan.archives:
                try:
                    if archive.is_symlink():
                        continue
                    resolved = archive.resolve(strict=True)
                    resolved.relative_to(resolved_root)
                    info = resolved.stat()
                    fingerprint = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
                    snapshot[self._archive_path_key(resolved)] = (resolved, fingerprint)
                except (OSError, RuntimeError, ValueError) as error:
                    warnings.append(f"忽略不安全或无法读取的新压缩包 {archive}，{error}")
        if progress is not None:
            progress.finish()
        return snapshot, tuple(warnings)

    def _extract_one(
        self,
        archive: Path,
        settings: AppSettings,
        candidates: Sequence[PasswordCandidate],
        published: List[Path],
        excluded: PathExclusions,
        pending_keys: set[str],
        cancellation: CancellationToken,
        callback: Optional[EventCallback],
        current: int,
        total: int,
    ) -> Tuple[ExtractionResult, Optional[PasswordCandidate]]:
        destination = self.destination_for(archive, settings)
        if excluded.contains(archive) or excluded.contains(destination):
            return ExtractionResult(archive=archive, status=ResultStatus.FAILED, attempts=0,
                                    message="源路径或解压输出路径已关闭或由程序管理，未执行解压"), None
        if not candidates:
            return (
                ExtractionResult(
                    archive=archive,
                    status=ResultStatus.FAILED,
                    attempts=0,
                    message="密码本为空，且没有启用无密码尝试",
                ),
                None,
            )

        try:
            sources = ArchiveSources.capture(archive, excluded)
        except (OSError, ValueError) as error:
            return ExtractionResult(archive, ResultStatus.FAILED, 0, message=f"无法核对源文件，{error}"), None

        matched: Optional[PasswordCandidate] = None
        fatal_message = ""
        attempts = 0
        for attempts, candidate in enumerate(candidates, start=1):
            if cancellation.is_cancelled:
                return (
                    ExtractionResult(
                        archive=archive,
                        status=ResultStatus.CANCELLED,
                        attempts=attempts - 1,
                        message="操作已取消",
                    ),
                    None,
                )
            self._emit(
                callback,
                ExtractionEvent(
                    EventKind.PASSWORD_ATTEMPT,
                    message=candidate.description,
                    current=current,
                    total=total,
                    attempt=attempts,
                ),
            )
            check = self._backend.test_password(archive, candidate, cancellation)
            if check.status is PasswordCheckStatus.MATCH:
                matched = candidate
                break
            if check.status is PasswordCheckStatus.CANCELLED:
                return (
                    ExtractionResult(
                        archive=archive,
                        status=ResultStatus.CANCELLED,
                        attempts=attempts,
                        message="操作已取消",
                    ),
                    None,
                )
            if check.status is PasswordCheckStatus.FATAL:
                fatal_message = check.message
                break

        if matched is None:
            message = fatal_message or "已尝试全部 {0} 个候选密码，均未通过测试；压缩包也可能已损坏".format(
                attempts
            )
            return (
                ExtractionResult(
                    archive=archive,
                    status=ResultStatus.FAILED,
                    attempts=attempts,
                    message=message,
                ),
                None,
            )

        try:
            if cancellation.is_cancelled:
                raise InterruptedError("操作已取消")
            sources.check()
            with output_stage(destination, check.totals) as stage:
                command_result = self._backend.extract(
                    archive=archive,
                    destination=stage,
                    candidate=matched,
                    overwrite_mode=settings.overwrite_mode,
                    cancellation=cancellation,
                )
                if command_result.cancelled or cancellation.is_cancelled:
                    raise InterruptedError("操作已取消")
                if not command_result.succeeded:
                    detail = self._concise_message(command_result.output)
                    if command_result.return_code == 1:
                        raise ValueError("7-Zip 返回警告，未确认完整解压。" + detail)
                    raise ValueError(detail or f"解压失败（7-Zip 退出码 {command_result.return_code}）")
                sources.check()
                if self._backend.requires_totals or check.totals or command_result.totals:
                    problem = compare_totals(check.totals, command_result.totals)
                    if problem:
                        raise ValueError(problem)
                protected = (*self._protected_output_paths, *sources.paths, settings.password_file)
                if self._config_path:
                    protected = (*protected, self._config_path)
                paths, output_is_new = publish_output(
                    stage, destination, settings.overwrite_mode, check.totals,
                    excluded, protected, pending_keys, cancellation,
                )
                published.extend(paths)
        except (OSError, ValueError) as error:
            cancelled = isinstance(error, InterruptedError) or cancellation.is_cancelled
            message = str(error)
            if "保留源压缩包" not in message:
                message += "。未删除源压缩包"
            return (
                ExtractionResult(
                    archive=archive,
                    status=ResultStatus.CANCELLED if cancelled else ResultStatus.FAILED,
                    attempts=attempts,
                    output_directory=destination,
                    password_source_line=matched.source_line,
                    used_password=bool(matched.value),
                    message=message,
                ),
                matched,
            )

        deleted: Tuple[Path, ...] = ()
        warnings: List[str] = []
        if settings.delete_after_success and not cancellation.is_cancelled:
            deleted, warning = sources.delete(check.totals)
            if warning:
                warnings.append(warning)
        if not output_is_new and (settings.workflow_cleanup or settings.workflow_flatten or settings.workflow_empty):
            warnings.append("输出目录已有内容，已跳过该目录的自动整理")
        message = "解压成功（{0}）".format(matched.description)
        if warnings:
            message += "；" + "；".join(warnings)
        return (
            ExtractionResult(
                archive=archive,
                status=ResultStatus.SUCCESS,
                attempts=attempts,
                output_directory=destination,
                password_source_line=matched.source_line,
                used_password=bool(matched.value),
                message=message,
                deleted_sources=deleted,
                output_is_new=output_is_new,
            ),
            matched,
        )

    @staticmethod
    def destination_for(archive: Path, settings: AppSettings) -> Path:
        if settings.output_directory is None:
            parent = archive.parent
        else:
            output_root = input_path(settings.output_directory)
            archive_parent = archive.parent.resolve(strict=False)
            try:
                archive_parent.relative_to(output_root)
            except ValueError:
                relative_parent = Path()
                for target in settings.scan_targets:
                    if not target.is_dir():
                        continue
                    try:
                        relative_parent = archive_parent.relative_to(
                            target.resolve(strict=False)
                        )
                    except ValueError:
                        continue
                    break
                parent = output_root / relative_parent
            else:
                parent = archive_parent

        if settings.extract_to_subdirectory:
            base_name = archive_base_name(archive, settings.extensions)
            if ArchiveScanner.is_extensionless(archive):
                base_name = archive.name + "_extracted"
            return parent / base_name
        return parent

    # 文件夹监控和下载就绪检查也使用同一组分卷规则。
    _volume_sources = staticmethod(source_volumes)

    @staticmethod
    def _concise_message(output: str) -> str:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if not lines:
            return ""
        result = " | ".join(lines[-3:])
        return result if len(result) <= 500 else result[:497] + "..."

    @staticmethod
    def _emit(
        callback: Optional[EventCallback], event: ExtractionEvent
    ) -> None:
        if callback is not None:
            callback(event)

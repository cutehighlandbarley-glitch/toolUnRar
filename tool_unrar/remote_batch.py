"""远端解压队列：复用本地识别与密码学习，集中处理嵌套、取消和删源。"""

from __future__ import annotations

import posixpath
import stat
import threading
import time
from collections import deque
from dataclasses import replace
from pathlib import PurePosixPath
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from .archive_checks import compare_totals, seven_zip_totals, volume_names, volume_pattern, volumes_confirmed
from .models import PasswordCandidate
from .password_stats import PasswordRanking, PasswordStatistics, PasswordStatisticsError
from .scanner import ArchiveScanner, archive_base_name
from .service import MAX_GENERATED_ARCHIVES, MAX_GENERATED_ARCHIVE_DEPTH
from .remote import (
    EXTRACT_TIMEOUT, LIST_TIMEOUT, RemoteCancelled, RemoteError,
    RemoteExtractOptions, RemoteExtractionService, RemoteHost,
    build_extract_command, build_test_command, command_summary, normalize_password,
    normalize_remote_path, quote,
)


class RemoteBatch:
    """每个任务独立持有连接、候选顺序和已见文件版本，避免任务间串状态。"""

    def __init__(self, service: RemoteExtractionService, host: RemoteHost, options: RemoteExtractOptions,
                 emit: Optional[Callable[[Dict[str, Any]], None]], cancel: Optional[threading.Event]) -> None:
        self.service, self.host, self.options = service, host, options
        self.emit, self.cancel = emit, cancel
        self.results, self.warnings = [], []
        self.ranking, self.statistics = PasswordRanking(), None
        self.generated = 0
        self.pending, self.seen = set(), set()

    def send(self, kind: str, **values: Any) -> None:
        if self.emit:
            self.emit({"type": kind, **values})

    def check_cancel(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise RemoteCancelled("已取消远端解压")

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)
            self.send("remote_warning", message=message)

    def excluded(self, path: str) -> bool:
        return any(path == root or path.startswith(root.rstrip("/") + "/") for root in self.disabled)

    def scan_output(self, directory: str, stage: str) -> Dict[str, tuple]:
        result = self.service._scan_connection(
            self.connection, [directory], True, disabled_folders=self.disabled,
            extensions=self.options.extensions, excluded_extensions=self.options.excluded_extensions,
            include_extensionless_files=self.options.include_extensionless_files,
            follow_symlinks=self.options.follow_symlinks, cancel=self.cancel, allow_missing=True,
            emit=self.emit, stage=stage, initial=False,
        )
        return {item["path"]: tuple(item["fingerprint"]) for item in result["archives"]}

    def destination(self, archive: str) -> str:
        parent = posixpath.dirname(archive)
        if self.host.output_mode == "custom" and self.host.output_directory:
            output_root = self.service._remote_directory(self.connection, self.host.output_directory)
            if not (parent == output_root or parent.startswith(output_root.rstrip("/") + "/")):
                relative = ""
                for root in self.options.scan_roots:
                    root = self.service._remote_directory(self.connection, root)
                    if parent == root or parent.startswith(root.rstrip("/") + "/"):
                        relative = posixpath.relpath(parent, root)
                        break
                parent = posixpath.normpath(posixpath.join(output_root, relative))
        if not self.options.extract_to_subdirectory:
            return parent
        source = PurePosixPath(archive)
        stem = source.name + "_extracted" if ArchiveScanner.is_extensionless(source) else archive_base_name(
            source, self.options.extensions or (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".zip", ".7z", ".rar"))
        return posixpath.join(parent, stem)

    def initialize_passwords(self) -> None:
        values = self.options.passwords
        if values is None:
            values = (self.options.password,) if self.options.password else ("",)
        values = list(dict.fromkeys(normalize_password(value, "解压密码") for value in values))
        if self.options.try_empty_password and "" not in values:
            values.insert(0, "")
        self.candidates = tuple(PasswordCandidate(value, index + 1 if value else None) for index, value in enumerate(values))
        if self.options.password_file:
            try:
                self.statistics = PasswordStatistics.for_password_file(self.options.password_file, self.options.config_path)
                self.ranking = self.statistics.snapshot()
            except PasswordStatisticsError as error:
                self.statistics = None
                self.warn("密码统计读取失败，按密码本顺序继续：{0}".format(error))

    def context(self, archive: str) -> str:
        return "ssh://{0}@{1}:{2}{3}".format(
            self.host.username, self.host.address, self.host.port, posixpath.dirname(archive))

    def password_order(self, archive: str) -> Tuple[PasswordCandidate, ...]:
        ordered = self.ranking.ordered(self.candidates)
        if self.statistics:
            try:
                ordered = self.statistics.context_order(self.context(archive), self.options.password_origin_url, ordered)
            except PasswordStatisticsError as error:
                self.warn("远端目录密码优先级读取失败，使用全局排序：{0}".format(error))
        return ordered

    def learn(self, password: str, archive: str) -> None:
        if self.statistics:
            try:
                self.ranking = replace(self.statistics.record_success(password, self.context(archive)), weights=self.ranking.weights)
                return
            except PasswordStatisticsError as error:
                self.statistics = None
                self.warn("密码统计保存失败，本次继续在内存中学习：{0}".format(error))
        self.ranking = self.ranking.learned(password)

    def volume_sources(self, archive: str, version: tuple) -> Dict[str, tuple]:
        """只枚举完整同名分卷；不使用 shell 通配符删除相似文件。"""

        source = PurePosixPath(archive)
        sources = {archive: version}
        if volume_pattern(source.name) is None:
            return sources
        siblings = {entry.name: entry for entry in self.connection.listdir(str(source.parent))}
        for name in volume_names(source.name, siblings)[1:]:
            entry = siblings[name]
            path = str(source.with_name(name))
            if not stat.S_ISREG(entry.mode) or path != entry.path or self.excluded(path):
                raise RemoteError("同组分卷无法确认或已关闭，已保留全部源文件")
            sources[path] = (entry.size, entry.modified)
        return sources

    def delete_sources(self, item: Dict[str, Any], sources: Dict[str, tuple]) -> None:
        # 先检查所有分卷，避免删除第一卷后才发现最后一卷已被替换。
        for path, version in sources.items():
            self.check_cancel()
            try:
                if self.connection.file_version(path) != version:
                    item["message"] += "；源文件在解压期间发生变化，已保留全部源文件"
                    return
            except (RemoteError, OSError) as error:
                if isinstance(error, RemoteCancelled):
                    raise
                item["message"] += f"；无法复核源文件，已保留全部源文件。{error}"
                return
        deleted = []
        for path, version in sources.items():
            self.check_cancel()
            if self.excluded(path):
                item["message"] += "；保留已关闭的源分卷：" + path
                continue
            try:
                if self.connection.file_version(path) != version:
                    raise RemoteError("源文件在解压期间发生变化，已保留")
                result = self.connection.run("rm -f -- " + quote(path), timeout=LIST_TIMEOUT, cancel=self.cancel)
                if result.exit_code != 0:
                    raise RemoteError("远端删除命令未成功")
                deleted.append(path)
                item.update(deleted_sources=deleted, deleted_count=len(deleted), source_deleted=item["path"] in deleted)
            except (RemoteError, OSError) as error:
                if isinstance(error, RemoteCancelled):
                    raise
                item["message"] += "；删除源压缩包失败：{0}：{1}".format(path, error)
                break
        item["deleted_sources"] = deleted
        item["deleted_count"] = len(deleted)
        item["source_deleted"] = item["path"] in deleted
        if deleted:
            item["message"] += "；已删除源压缩包 {0} 个".format(len(deleted))

    def extract_one(self, archive: str, index: int, total: int) -> Tuple[Dict[str, Any], Dict[str, tuple]]:
        item = {"path": archive, "status": "failed", "output_directory": "", "tool": self.tool_name,
                "message": "", "command": "", "attempts": 0, "duration": 0.0,
                "source_deleted": False, "deleted_count": 0, "deleted_sources": []}
        started = time.monotonic()
        try:
            output = self.destination(archive)
            if self.excluded(archive) or self.excluded(self.service.canonical_path(self.connection, output)):
                raise RemoteError("源路径或解压输出路径已关闭，未执行解压")
            self.service._ensure_remote_file(self.connection, archive)
            pure_path = PurePosixPath(archive)
            if not ArchiveScanner.is_primary_volume(pure_path):
                raise RemoteError("该文件不是首个分卷，请选择第一卷")
            if ArchiveScanner.matches(pure_path, self.options.excluded_extensions):
                raise RemoteError("该文件后缀已设置为不解压")
            if self.options.extensions is not None and not ArchiveScanner.matches(pure_path, self.options.extensions):
                if not (self.options.include_extensionless_files and ArchiveScanner.is_extensionless(pure_path)
                        and ArchiveScanner.has_archive_header(self.connection.read_bytes(archive, ArchiveScanner._SIGNATURE_READ_BYTES))):
                    raise RemoteError("该文件不符合需要解压的后缀或无后缀识别规则")
            version = self.connection.file_version(archive)
            self.seen.add((archive, version))
            item["output_directory"] = output
            candidates = self.password_order(archive)
            if not candidates:
                raise RemoteError("密码本为空，且没有启用无密码尝试")
            baseline = self.scan_output(output, "正在检查已有输出") if self.options.extract_generated_archives else {}
            sources = self.volume_sources(archive, version) if self.options.delete_after_success else {}
            for attempt, candidate in enumerate(candidates, 1):
                self.check_cancel()
                item["attempts"] = attempt
                self.send("remote_progress", index=index, total=total, path=archive,
                          stage="正在测试第 {0}/{1} 个候选密码".format(attempt, len(candidates)))
                check = self.connection.run(build_test_command(self.tool_name, self.tool_path, archive, candidate.value),
                                            timeout=EXTRACT_TIMEOUT, cancel=self.cancel)
                success, message = self.service._interpret_result(self.tool_name, check, candidate.value)
                item["message"] = message
                if not success:
                    if self.service._is_password_failure(check):
                        continue
                    break
                self.check_cancel()
                created = self.connection.run("mkdir -p -- " + quote(output), timeout=LIST_TIMEOUT, cancel=self.cancel)
                if created.exit_code != 0:
                    raise RemoteError("无法创建远端输出目录")
                command = build_extract_command(self.tool_name, self.tool_path, archive, output,
                                                candidate.value, self.options.overwrite_mode)
                item["command"] = command_summary(command)
                self.send("remote_progress", index=index, total=total, path=archive, stage="密码测试通过，正在远端解压")
                result = self.connection.run(command, timeout=EXTRACT_TIMEOUT, cancel=self.cancel)
                success, item["message"] = self.service._interpret_result(self.tool_name, result, candidate.value)
                totals = None
                if success and self.tool_name in ("7z", "7zz", "7za"):
                    expected = None if check.truncated else seven_zip_totals(check.stdout)
                    totals = None if result.truncated else seven_zip_totals(result.stdout)
                    problem = compare_totals(expected, totals)
                    # 部分 7z 包把被跳过的文件计入汇总，另核对实际写出行。
                    if not problem:
                        written = sum(
                            line.startswith("- ") and not line.endswith(("/", "\\"))
                            for line in result.stdout.splitlines()
                        )
                        if written != expected.files:
                            problem = (
                                f"远端解压不完整，预计 {expected.files} 个文件，实际写入 {written} 个。"
                                "请核对同名文件，已保留源压缩包"
                            )
                    if problem:
                        item["message"] = problem
                        break
                if success:
                    item["status"] = "success"
                    self.learn(candidate.value, archive)
                    if self.options.delete_after_success:
                        names = tuple(posixpath.basename(path) for path in sources)
                        if totals is None or not volumes_confirmed(names, totals):
                            item["message"] += "；无法确认输出或分卷范围，已保留全部源文件"
                        else:
                            self.delete_sources(item, sources)
                break
            if item["status"] == "success" and self.options.extract_generated_archives:
                try:
                    after = self.scan_output(output, "正在扫描新生成的压缩包")
                    return item, {path: version for path, version in after.items() if baseline.get(path) != version}
                except RemoteCancelled:
                    raise
                except RemoteError as error:
                    self.warn("解压成功，但新压缩包扫描未完成：{0}".format(error))
        except RemoteCancelled:
            item["status"] = "cancelled" if item["status"] != "success" else "success"
            item["message"] += "；任务已取消"
        except (RemoteError, OSError) as error:
            item["message"] = str(error)
        finally:
            item["duration"] = round(time.monotonic() - started, 2)
        return item, {}

    def run(self, paths: Sequence[str], *, before_archive: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
        selected = list(dict.fromkeys(normalize_remote_path(path, "压缩包路径") for path in paths))
        if not selected:
            raise RemoteError("请至少选择一个远端压缩包")
        self.check_cancel()
        self.connection = self.service._connect(self.host)
        interrupted = False
        try:
            self.disabled = tuple(self.service.canonical_path(self.connection, path) for path in self.options.disabled_folders)
            selected = list(dict.fromkeys(self.service.canonical_path(self.connection, path) for path in selected))
            queue = deque((path, 0) for path in selected)
            self.pending = set(selected)
            self.initialize_passwords()
            self.tool_name, self.tool_path, _, _ = self.service._resolve_tool(self.connection, self.host)
            while queue:
                self.check_cancel()
                if before_archive is not None and not before_archive():
                    interrupted = True
                    break
                archive, depth = queue.popleft()
                self.pending.discard(archive)
                index, total = len(self.results), len(self.results) + len(queue) + 1
                item, discovered = self.extract_one(archive, index, total)
                self.results.append(item)
                self.send("remote_result", **item)
                if item["status"] == "cancelled":
                    interrupted = True
                    break
                if discovered:
                    if depth >= MAX_GENERATED_ARCHIVE_DEPTH:
                        self.warn("已达到嵌套解压 {0} 层上限，未继续更深层输出".format(MAX_GENERATED_ARCHIVE_DEPTH))
                        continue
                    accepted = 0
                    for path, version in sorted(discovered.items()):
                        if path in self.pending or (path, version) in self.seen:
                            continue
                        if self.generated >= MAX_GENERATED_ARCHIVES:
                            self.warn("新生成压缩包已达到 {0} 个上限，剩余文件未入队".format(MAX_GENERATED_ARCHIVES))
                            break
                        queue.append((path, depth + 1))
                        self.pending.add(path)
                        self.seen.add((path, version))
                        self.generated += 1
                        accepted += 1
                    if accepted:
                        self.send("remote_discovered", count=accepted, total=len(self.results) + len(queue))
        except RemoteCancelled:
            interrupted = True
        finally:
            self.connection.close()
        succeeded = sum(item["status"] == "success" for item in self.results)
        failed = sum(item["status"] == "failed" for item in self.results)
        summary = {"total": len(self.results), "succeeded": succeeded, "failed": failed,
                   "cancelled": sum(item["status"] == "cancelled" for item in self.results),
                   "interrupted": interrupted, "results": self.results, "warnings": self.warnings}
        self.send("remote_cancelled" if interrupted else "remote_done", **{key: value for key, value in summary.items() if key not in ("results", "warnings")})
        return summary

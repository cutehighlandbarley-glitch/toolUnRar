"""隔离每次本地操作的实时进度，保留同步接口且不重复执行文件任务。"""

from __future__ import annotations

import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

_reporter: ContextVar[Callable[..., None] | None] = ContextVar("operation_progress", default=None)
_archive_observer: ContextVar[Callable[..., None] | None] = ContextVar("archive_progress", default=None)
_candidate_observer: ContextVar[Callable[..., None] | None] = ContextVar("scan_candidates", default=None)


@contextmanager
def observe_archive(callback: Callable[[str, int | None, float], None]) -> Iterator[None]:
    """短任务无需显示中间状态。大文件按时间合并进度，避免高频写日志和更新界面。"""

    started = last = time.monotonic()
    last_value = None

    def publish(stage: str, percentage: int | None) -> None:
        nonlocal last, last_value
        now = time.monotonic()
        if now - started < 0.18:
            return
        if last_value and last_value[0] == stage:
            if now - last < 0.2 or (last_value[1] == percentage and now - last < 2):
                return
        last = now
        last_value = (stage, percentage)
        callback(stage, percentage, round(now - started, 1))

    token = _archive_observer.set(publish)
    try:
        yield
    finally:
        _archive_observer.reset(token)


def report_archive(stage: str, percentage: int | None = None) -> None:
    callback = _archive_observer.get()
    if callback:
        callback(stage, None if percentage is None else max(0, min(100, int(percentage))))


@contextmanager
def observe_candidates(callback: Callable[..., None]) -> Iterator[None]:
    """只在当前扫描请求内接收发现事件，不影响命令行和其他线程。"""

    token = _candidate_observer.set(callback)
    try:
        yield
    finally:
        _candidate_observer.reset(token)


def report_candidate(root: Path, path: Path, fingerprint: tuple[int, ...], kind: str, size: int,
                     matched_rule: str, match_source: str, download: Mapping[str, Any] | None = None) -> None:
    """报告只读候选；发现事件不是允许执行清理的最终快照。"""

    callback = _candidate_observer.get()
    if callback is not None:
        callback(root=root, path=path, fingerprint=fingerprint, kind=kind, size=size,
                 matched_rule=matched_rule, match_source=match_source, download=download)


def report_candidate_update(candidate: dict[str, Any]) -> None:
    """把面向网页的候选更新交给已有进度通道，避免另开扫描任务。"""

    callback = _reporter.get()
    if callback is not None:
        callback(candidate_update=candidate)


def report_progress(stage: str, current: int = 0, total: int | None = None,
                    path: object = "", detail: str = "", unit: str = "项") -> None:
    """总量未知时保持为空，不预先遍历目录或伪造总体百分比。"""

    callback = _reporter.get()
    if callback is not None:
        callback(stage=stage, current=max(0, current), total=total, path=str(path), detail=detail, unit=unit,
                 bytes_current=None, bytes_total=None)


def report_bytes(current: int, total: int, path: object) -> None:
    """补充当前文件的读取量，不覆盖所属阶段的文件计数。"""

    callback = _reporter.get()
    if callback is not None:
        callback(bytes_current=current, bytes_total=total, path=str(path))


class ProgressConflict(ValueError):
    """进度标识重复或已有操作进行中时拒绝重复提交。"""


class OperationProgress:
    """只在内存保留少量最近结果；文件操作由原有请求执行一次。"""

    def __init__(self, max_records: int = 6, ttl: float = 600, *, max_running: int = 1) -> None:
        if not 1 <= max_running <= max_records or ttl <= 0:
            raise ValueError("进度缓存数量与有效期必须大于零")
        self._records: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self.max_records = max_records
        self.max_running = max_running
        self.ttl = ttl

    def _prune(self) -> None:
        now = time.monotonic()
        for key, record in tuple(self._records.items()):
            if record["state"] != "running" and now - record["finished"] > self.ttl:
                del self._records[key]
        while len(self._records) >= self.max_records:
            expired = next((key for key, value in self._records.items() if value["state"] != "running"), None)
            if expired is None:
                break
            del self._records[expired]

    def begin(self, operation_id: str, kind: str, *, cancel: Callable[[], None] | None = None):
        if not isinstance(operation_id, str) or not re.fullmatch(r"[a-f0-9]{32}", operation_id):
            raise ValueError("操作进度标识无效")
        with self._lock:
            # 先检查重复标识，不能先清除旧记录再把相同请求当成新操作。
            if operation_id in self._records:
                raise ProgressConflict("该操作已提交，请读取原操作结果，不要重复执行")
            if sum(item["state"] == "running" for item in self._records.values()) >= self.max_running:
                message = "已有扫描或整理正在进行，请等待完成" if self.max_running == 1 else "正在连接的主机过多，请稍后重试"
                raise ProgressConflict(message)
            self._prune()
            self._records[operation_id] = {"id": operation_id, "kind": kind, "state": "running", "stage": "正在准备",
                "current": 0, "total": None, "path": "", "detail": "", "unit": "项", "started": time.monotonic(),
                "_candidates": {}, "_revision": 0, "candidate_total_size": 0, "_cancel": cancel}
        return _reporter.set(lambda **values: self.update(operation_id, **values))

    def request_stop(self, operation_id: str, kind: str) -> bool:
        """仅停止明确支持取消且类型匹配的任务，保留原请求及其最终结果。"""

        with self._lock:
            item = self._records.get(operation_id)
            if not item or item["kind"] != kind or item["state"] != "running" or not item["_cancel"]:
                return False
            item["_cancel"]()
            return True

    @staticmethod
    def reset(token) -> None:
        _reporter.reset(token)

    def update(self, operation_id: str, **values: Any) -> None:
        with self._lock:
            record = self._records.get(operation_id)
            if record and record["state"] == "running":
                candidate = values.pop("candidate_update", None)
                if candidate is not None:
                    items = record["_candidates"]
                    key = candidate["id"]
                    if key in items or len(items) < 20000:
                        previous = items.pop(key, None)
                        record["candidate_total_size"] += candidate["size"] - (previous[1]["size"] if previous else 0)
                        record["_revision"] += 1
                        items[key] = (record["_revision"], candidate)
                record.update(values)

    def finish(self, operation_id: str, status: int, payload: Any) -> None:
        with self._lock:
            record = self._records.get(operation_id)
            if record is not None and record["state"] == "running":
                record.update(state="completed" if status < 400 else "failed", status=status, result=payload,
                              finished=time.monotonic())

    def recent(self) -> list[dict[str, Any]]:
        """按提交时间返回可接回的操作，避免重复传输候选项和结果。"""

        with self._lock:
            now = time.monotonic()
            return [
                {key: record[key] for key in ("id", "kind", "state")}
                for record in reversed(self._records.values())
                if record["state"] == "running" or now - record["finished"] <= self.ttl
            ]

    def running_summary(self, operation_id: str) -> dict[str, Any] | None:
        """只读取进度摘要，避免为总记录列表重复读取扫描候选。"""

        with self._lock:
            value = self._records.get(operation_id)
            if not value or value["state"] != "running":
                return None
            return {key: value[key] for key in ("stage", "current", "total", "path", "unit", "detail")}

    def snapshot(self, operation_id: str, after: int = 0) -> dict[str, Any]:
        """按游标返回至多 256 个合并更新，不反复传输整个候选列表。"""

        if not isinstance(after, int) or after < 0:
            raise ValueError("扫描结果游标无效")
        with self._lock:
            record = self._records.get(operation_id)
            if record is None or (record["state"] != "running" and time.monotonic() - record["finished"] > self.ttl):
                raise KeyError("操作进度不存在或已过期")
            if after > record["_revision"]:
                raise ValueError("扫描结果游标超出当前进度")
            changes = [(revision, item) for revision, item in record["_candidates"].values() if revision > after][:256]
            cursor = changes[-1][0] if changes else after
            return {key: value for key, value in record.items() if not key.startswith("_") and key not in ("started", "finished")} | {
                "elapsed": round(record.get("finished", time.monotonic()) - record["started"], 1),
                "candidate_updates": [item for _, item in changes], "candidate_cursor": cursor,
                "candidate_has_more": cursor < record["_revision"], "candidate_count": len(record["_candidates"])}

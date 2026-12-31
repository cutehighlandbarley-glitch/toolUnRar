"""统一工作台的任务摘要。文件明细仍由原任务资料库保存。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Mapping, Sequence
from urllib.parse import urlsplit


RUN_ACTIONS = {
    "/api/cleanup/scan": ("cleanup", "扫描垃圾文件"),
    "/api/cleanup/clean": ("cleanup", "清理选中项"),
    "/api/cleanup/sample": ("cleanup", "上传并学习垃圾样本"),
    "/api/nas/learn-samples": ("cleanup", "学习垃圾样本"),
    "/api/cleanup/library/learn-samples": ("cleanup", "学习垃圾样本"),
    "/api/cleanup/library/remove": ("cleanup", "移除垃圾特征"),
    "/api/cleanup/quarantine/restore": ("cleanup", "恢复垃圾文件"),
    "/api/cleanup/quarantine/delete": ("cleanup", "删除垃圾文件"),
    "/api/cleanup/quarantine/purge": ("cleanup", "清理过期垃圾"),
    "/api/folder-tools/scan": ("tools", "扫描可提取文件夹"),
    "/api/folder-tools/apply": ("tools", "提取文件夹内容"),
    "/api/local-tools/scan": ("tools", "扫描整理候选"),
    "/api/local-tools/apply": ("tools", "执行文件整理"),
    "/api/local-tools/undo": ("tools", "撤销文件整理"),
    "/api/file-analysis/scan": ("tools", "分析目录空间"),
    "/api/file-analysis/hash": ("tools", "校验文件"),
    "/api/extract/preview": ("extract", "预览待解压文件"),
    "/api/monitor/scan": ("monitor", "检查监控目录"),
    "monitor:auto": ("monitor", "自动发现监控文件"),
    "/api/monitor/process": ("monitor", "提交监控项目"),
    "/api/monitor/ignore": ("monitor", "忽略监控项目"),
    "/api/netdisk/scan": ("netdisk", "提取网页链接"),
    "/api/netdisk/transfer": ("netdisk", "网盘转存"),
    "/api/backups/create": ("tools", "创建备份"),
    "/api/backups/restore": ("tools", "安排恢复备份"),
}


def run_record_scope(action: str, category: str) -> str:
    if action.startswith("/api/folder-tools/"):
        return "flatten"
    if action.startswith("/api/file-analysis/"):
        return "analysis"
    return "batch" if category == "tools" else category


def safe_web_location(value: object) -> str:
    """运行摘要显示网页位置，省略查询参数和账号信息。"""

    try:
        url = urlsplit(str(value or ""))
        return f"{url.scheme}://{url.hostname}{url.path}"[:500] if url.scheme in ("http", "https") and url.hostname else ""
    except ValueError:
        return ""


def run_targets(action: str, data: Mapping) -> list[str]:
    if action.startswith("/api/netdisk/"):
        location = safe_web_location(data.get("url", data.get("source_url", "")))
        return [location] if location else []
    paths = data.get("target_paths", data.get("paths"))
    if not isinstance(paths, (list, tuple)):
        paths = [data.get("target_path")]
    return [value[:700] for value in paths[:20] if isinstance(value, str) and value]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _outcome(action: str, status: int, result: Mapping) -> tuple[str, dict, str]:
    counts = {}
    source = result.get("scan_result", result)
    if not isinstance(source, Mapping):
        source = result
    for key, label in (
        ("total", "总计"), ("total_count", "候选"), ("requested", "请求"),
        ("succeeded", "成功"), ("moved", "已移动"), ("failed", "失败"),
        ("restored", "已恢复"), ("deleted", "已删除"), ("added", "新增"), ("learned", "已学习"),
        ("file_count", "文件"), ("directory_count", "目录"), ("mismatched", "校验不符"),
        ("changed_count", "变化"), ("pending_count", "待处理"), ("pending", "待核验"), ("cancelled", "已停止"),
    ):
        value = source.get(key)
        if type(value) is int and value >= 0:
            counts[label] = value
    for key, label in (("candidates", "候选"), ("groups", "重复组"), ("links", "链接")):
        value = source.get(key)
        if isinstance(value, (list, tuple)) and label not in counts:
            counts[label] = len(value)
    if status >= 400:
        state = "failed"
    elif source.get("cancelled"):
        state = "cancelled"
    elif source.get("failed") or source.get("warning_count") or source.get("mismatched") or source.get("pending") or source.get("truncated"):
        state = "warning"
    else:
        state = "completed"
    # 网页解析返回的数据带有提取码和解压密码，只记数量和状态。
    message = "" if action.startswith("/api/netdisk/") else str(result.get("error") or result.get("message") or "")[:750]
    if not message and result.get("cached"):
        message = "目录无变更，已复用上次扫描结果（跳过重复扫描）"
    if status >= 400 and not message:
        message = "操作未完成，请查看详细记录。"
    return state, counts, message


class RunRecords:
    """跨刷新和重启保留摘要，运行中进度沿用现有进度通道。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._active: dict[str, str] = {}
        self._lock = Lock()
        self._ready = False

    def managed_paths(self) -> tuple[Path, ...]:
        return tuple(Path(str(self.path) + suffix) for suffix in ("", "-wal", "-shm", "-journal"))

    def _connect(self):
        connection = sqlite3.connect(str(self.path), timeout=2)
        connection.row_factory = sqlite3.Row
        if self._ready:
            return connection
        try:
            connection.execute("""CREATE TABLE IF NOT EXISTS run_records (
                id TEXT PRIMARY KEY, action TEXT NOT NULL, state TEXT NOT NULL,
                started_at TEXT NOT NULL, finished_at TEXT NOT NULL DEFAULT '',
                targets TEXT NOT NULL, counts TEXT NOT NULL DEFAULT '{}', message TEXT NOT NULL DEFAULT '')""")
            connection.execute("CREATE INDEX IF NOT EXISTS ix_run_records_started ON run_records(started_at DESC)")
            self._ready = True
            return connection
        except sqlite3.Error:
            connection.close()
            raise

    def start(self, action: str, *, run_id: str = "", progress_id: str = "", targets: Sequence[str] = ()) -> str:
        if action not in RUN_ACTIONS:
            return ""
        run_id = run_id or uuid.uuid4().hex
        with self._lock:
            try:
                with closing(self._connect()) as connection, connection:
                    cursor = connection.execute(
                        "INSERT OR IGNORE INTO run_records (id, action, state, started_at, targets) VALUES (?, ?, 'running', ?, ?)",
                        (run_id, action, _now(), json.dumps(targets, ensure_ascii=False)),
                    )
                    if not cursor.rowcount:
                        return ""
                self._active[run_id] = progress_id
                return run_id
            except sqlite3.Error:
                return ""

    def finish(self, run_id: str, action: str, status: int, result: object) -> None:
        if not run_id:
            return
        state, counts, message = _outcome(action, status, result if isinstance(result, Mapping) else {})
        with self._lock:
            try:
                with closing(self._connect()) as connection, connection:
                    connection.execute(
                        "UPDATE run_records SET state=?, finished_at=?, counts=?, message=? WHERE id=? AND state='running'",
                        (state, _now(), json.dumps(counts, ensure_ascii=False), message, run_id),
                    )
            except sqlite3.Error:
                # 摘要写入失败不改变原操作的结果。
                pass
            finally:
                self._active.pop(run_id, None)

    def recent(self, limit: int, scope: str = "") -> list[dict]:
        actions = tuple(
            action for action, (category, _) in RUN_ACTIONS.items()
            if scope in (category, run_record_scope(action, category))
            or (scope == "extract" and category == "monitor")
        ) if scope else ()
        with self._lock, closing(self._connect()) as connection:
            query = "SELECT * FROM run_records"
            if scope:
                query += " WHERE action IN (" + ",".join("?" for _ in actions) + ")"
            rows = connection.execute(query + " ORDER BY started_at DESC, rowid DESC LIMIT ?", (*actions, limit)).fetchall()
            records = []
            for row in rows:
                category, label = RUN_ACTIONS.get(row["action"], ("tools", "其他操作"))
                records.append({
                    "id": row["id"], "category": category, "scope": run_record_scope(row["action"], category),
                    "label": label, "started_at": row["started_at"],
                    "finished_at": row["finished_at"], "targets": json.loads(row["targets"]),
                    "counts": json.loads(row["counts"]), "message": row["message"],
                    "state": "interrupted" if row["state"] == "running" and row["id"] not in self._active else row["state"],
                    "progress_id": self._active.get(row["id"], ""),
                })
            return records

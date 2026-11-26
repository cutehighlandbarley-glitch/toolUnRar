"""持久化密码命中统计，并用可配置权重计算下一次尝试顺序。"""

from __future__ import annotations

import math
import sqlite3
import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, Mapping, Sequence, Tuple

from .models import PasswordCandidate
from .settings_file import SettingsFile


RECENT_SUCCESS_WINDOW = 50
RECENCY_HALF_GAP = 8


class PasswordStatisticsError(RuntimeError):
    """密码统计数据库不可用时抛出的异常。"""


@dataclass(frozen=True)
class PasswordWeights:
    """三个分量的相对权重；计算时统一归一化。"""

    total: float = 35
    recency: float = 45
    recent: float = 20

    def __post_init__(self) -> None:
        values = (self.total, self.recency, self.recent)
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0 <= value <= 100
            for value in values
        ):
            raise ValueError("密码排序权重必须是 0 到 100 的有限数字")
        if sum(values) <= 0:
            raise ValueError("密码排序权重不能全部为 0")

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> "PasswordWeights":
        """严格校验完整权重，避免缺失字段被意外重置。"""

        if not isinstance(data, Mapping) or set(data) != {"total", "recency", "recent"}:
            raise ValueError("请同时提供累计成功、最近间隔和近期命中三项权重")
        return cls(total=data["total"], recency=data["recency"], recent=data["recent"])

    def to_mapping(self) -> Dict[str, float]:
        return {"total": self.total, "recency": self.recency, "recent": self.recent}


@dataclass(frozen=True)
class PasswordRecord:
    """按密码原文识别统计项，编辑行号或去重不会丢失历史。"""

    success_count: int = 0
    last_success_sequence: int = 0
    last_success_at: str = ""


@dataclass(frozen=True)
class PasswordRanking:
    """一次统计快照；排序仅处理内存数据，不调用解压后端。"""

    total_successes: int = 0
    records: Mapping[str, PasswordRecord] = field(default_factory=dict, repr=False)
    recent_passwords: Tuple[str, ...] = field(default=(), repr=False)
    weights: PasswordWeights = field(default_factory=PasswordWeights)

    def entries(
        self, candidates: Sequence[PasswordCandidate]
    ) -> Tuple[Dict[str, object], ...]:
        """返回稳定排序后的明文密码、统计和分数，供本机界面展示。"""

        recent_counts = Counter(self.recent_passwords)
        max_total = max(
            (self.records.get(item.value, PasswordRecord()).success_count for item in candidates),
            default=0,
        )
        max_recent = max((recent_counts[item.value] for item in candidates), default=0)
        weight_sum = self.weights.total + self.weights.recency + self.weights.recent
        entries = []
        for position, candidate in enumerate(candidates):
            record = self.records.get(candidate.value, PasswordRecord())
            gap = (
                max(0, self.total_successes - record.last_success_sequence)
                if record.success_count else None
            )
            # 累计次数使用对数，避免早期热门密码永久压过新近有效的密码。
            total_component = (
                math.log1p(record.success_count) / math.log1p(max_total)
                if max_total else 0
            )
            recency_component = (
                1 / (1 + gap / RECENCY_HALF_GAP) if gap is not None else 0
            )
            recent_component = (
                recent_counts[candidate.value] / max_recent if max_recent else 0
            )
            score = 100 * (
                self.weights.total * total_component
                + self.weights.recency * recency_component
                + self.weights.recent * recent_component
            ) / weight_sum
            entries.append({
                "password": candidate.value,
                "source_line": candidate.source_line,
                "is_empty": candidate.value == "",
                "success_count": record.success_count,
                "last_success_at": record.last_success_at,
                "success_gap": gap,
                "recent_success_count": recent_counts[candidate.value],
                "score": score,
                "position": position,
            })
        entries.sort(key=lambda item: (-item["score"], item["position"]))
        for rank, item in enumerate(entries, start=1):
            item["rank"] = rank
            item.pop("position")
            item["score"] = round(item["score"], 2)
        return tuple(entries)

    def ordered(
        self, candidates: Sequence[PasswordCandidate]
    ) -> Tuple[PasswordCandidate, ...]:
        """保留所有候选密码；同分时保持密码本原始顺序。"""

        by_value = {item.value: item for item in candidates}
        return tuple(by_value[item["password"]] for item in self.entries(candidates))

    def learned(self, password: str, occurred_at: str = "") -> "PasswordRanking":
        """数据库暂时不可用时，继续在内存中学习当前任务的成功结果。"""

        records = dict(self.records)
        previous = records.get(password, PasswordRecord())
        records[password] = PasswordRecord(
            previous.success_count + 1, self.total_successes + 1, occurred_at,
        )
        return PasswordRanking(
            self.total_successes + 1,
            records,
            (self.recent_passwords + (password,))[-RECENT_SUCCESS_WINDOW:],
            self.weights,
        )

    def to_mapping(self, candidates: Sequence[PasswordCandidate]) -> Dict[str, object]:
        return {
            "total_successes": self.total_successes,
            "recent_window": RECENT_SUCCESS_WINDOW,
            "weights": self.weights.to_mapping(),
            "entries": list(self.entries(candidates)),
        }


class PasswordStatistics:
    """用短事务保存累计命中、成功序号、最近窗口和排序设置。"""

    def __init__(self, database_path: Path, config_path: Path | None = None) -> None:
        self.database_path = Path(database_path).expanduser().resolve()
        self._weights = SettingsFile(config_path or self.database_path.parent / "config.json").section("password_weights")
        self._lock = threading.RLock()
        try:
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            with self._session(initialize=True) as connection:
                connection.executescript("""
                    CREATE TABLE IF NOT EXISTS password_records (
                        password TEXT PRIMARY KEY,
                        success_count INTEGER NOT NULL,
                        last_success_sequence INTEGER NOT NULL,
                        last_success_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS password_recent_successes (
                        sequence INTEGER PRIMARY KEY,
                        password TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS password_ranking_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        total_successes INTEGER NOT NULL DEFAULT 0,
                        weight_total REAL NOT NULL DEFAULT 35,
                        weight_recency REAL NOT NULL DEFAULT 45,
                        weight_recent REAL NOT NULL DEFAULT 20
                    );
                    INSERT OR IGNORE INTO password_ranking_state (id) VALUES (1);
                    CREATE TABLE IF NOT EXISTS password_contexts (
                        kind TEXT NOT NULL, context TEXT NOT NULL, password TEXT NOT NULL,
                        updated_at TEXT NOT NULL, last_sequence INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (kind, context, password)
                    );
                """)
                if "last_sequence" not in {row[1] for row in connection.execute("PRAGMA table_info(password_contexts)")}:
                    connection.execute("ALTER TABLE password_contexts ADD COLUMN last_sequence INTEGER NOT NULL DEFAULT 0")
        except OSError as error:
            raise PasswordStatisticsError("无法创建密码统计数据库目录") from error

    @classmethod
    def for_password_file(cls, path: Path, config_path: Path | None = None) -> "PasswordStatistics":
        """网页、桌面、监控和命令行共用密码本旁的数据库。"""

        return cls(Path(path).expanduser().resolve().parent / "password_stats.sqlite3", config_path)

    def managed_paths(self) -> Tuple[Path, ...]:
        """排除数据库、事务日志和共享内存，防止垃圾清理误移。"""

        return tuple(
            Path(str(self.database_path) + suffix)
            for suffix in ("", "-wal", "-shm", "-journal")
        )

    @contextmanager
    def _session(
        self, write: bool = False, initialize: bool = False
    ) -> Iterator[sqlite3.Connection]:
        connection = None
        try:
            connection = sqlite3.connect(str(self.database_path), timeout=10)
            connection.row_factory = sqlite3.Row
            if initialize:
                connection.execute("PRAGMA journal_mode = WAL")
            # 多个进程同时解压时，成功序号和次数也只能在同一事务中递增。
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except (sqlite3.Error, ValueError) as error:
            if connection is not None:
                connection.rollback()
            raise PasswordStatisticsError("密码统计数据库读写失败：{0}".format(error)) from error
        finally:
            if connection is not None:
                connection.close()

    def use_configured_weights(self) -> None:
        if self._weights.read_optional() is None:
            with self._session() as connection:
                row = connection.execute("SELECT weight_total, weight_recency, weight_recent FROM password_ranking_state WHERE id = 1").fetchone()
            self._weights.initialize(PasswordWeights(*row).to_mapping())

    def _read_ranking(self, connection: sqlite3.Connection) -> PasswordRanking:
        state = connection.execute(
            "SELECT * FROM password_ranking_state WHERE id = 1"
        ).fetchone()
        if state is None:
            raise ValueError("密码统计状态缺失")
        records = {
            row["password"]: PasswordRecord(
                row["success_count"], row["last_success_sequence"], row["last_success_at"],
            )
            for row in connection.execute("SELECT * FROM password_records")
        }
        if not isinstance(state["total_successes"], int) or state["total_successes"] < 0:
            raise ValueError("密码累计成功次数无效")
        for record in records.values():
            if (
                not isinstance(record.success_count, int)
                or record.success_count < 1
                or not isinstance(record.last_success_sequence, int)
                or not 1 <= record.last_success_sequence <= state["total_successes"]
            ):
                raise ValueError("密码命中记录中的次数或成功序号无效")
        recent = tuple(row["password"] for row in connection.execute(
            "SELECT password FROM password_recent_successes ORDER BY sequence"
        ))
        try:
            weights = self._weights.read_optional()
        except (OSError, ValueError) as error:
            raise PasswordStatisticsError("无法读取密码排序权重") from error
        return PasswordRanking(
            total_successes=state["total_successes"],
            records=records,
            recent_passwords=recent,
            weights=PasswordWeights.from_mapping(weights) if weights else PasswordWeights(
                state["weight_total"], state["weight_recency"], state["weight_recent"],
            ),
        )

    def snapshot(self) -> PasswordRanking:
        with self._lock, self._session() as connection:
            return self._read_ranking(connection)

    def record_success(self, password: str, directory: str = "") -> PasswordRanking:
        """只由实际解压成功路径调用；失败、取消和仅测试通过均不计数。"""

        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with self._lock, self._session(write=True) as connection:
            connection.execute(
                "UPDATE password_ranking_state SET total_successes = total_successes + 1 WHERE id = 1"
            )
            sequence = connection.execute(
                "SELECT total_successes FROM password_ranking_state WHERE id = 1"
            ).fetchone()[0]
            connection.execute("""
                INSERT INTO password_records (password, success_count, last_success_sequence, last_success_at)
                VALUES (?, 1, ?, ?)
                ON CONFLICT(password) DO UPDATE SET
                    success_count = success_count + 1,
                    last_success_sequence = excluded.last_success_sequence,
                    last_success_at = excluded.last_success_at
            """, (password, sequence, now))
            connection.execute(
                "INSERT INTO password_recent_successes (sequence, password) VALUES (?, ?)",
                (sequence, password),
            )
            connection.execute(
                "DELETE FROM password_recent_successes WHERE sequence <= ?",
                (sequence - RECENT_SUCCESS_WINDOW,),
            )
            if directory:
                connection.execute("INSERT INTO password_contexts (kind, context, password, updated_at, last_sequence) VALUES ('directory', ?, ?, ?, ?) ON CONFLICT(kind, context, password) DO UPDATE SET updated_at=excluded.updated_at, last_sequence=excluded.last_sequence", (self._directory_context(directory), password, now, sequence))
            return self._read_ranking(connection)

    def remember_website(self, url: str, passwords: Sequence[str]) -> None:
        """记录明确来源网页的解压密码，不推测其他网站或目录的关联。"""

        from urllib.parse import urldefrag
        context = urldefrag(url.strip())[0]
        with self._lock, self._session(write=True) as connection:
            for password in dict.fromkeys(passwords):
                connection.execute("INSERT INTO password_contexts (kind, context, password, updated_at) VALUES ('website', ?, ?, ?) ON CONFLICT(kind, context, password) DO UPDATE SET updated_at=excluded.updated_at", (context, password, datetime.now(timezone.utc).isoformat()))

    @staticmethod
    def _directory_context(directory) -> str:
        """远端目录带服务器身份，不能按本机路径解析或跨服务器混用。"""

        value = str(directory)
        return value if value.startswith("ssh://") else str(Path(directory).resolve())

    def context_order(self, directory: Path, url: str, candidates: Sequence[PasswordCandidate]) -> Tuple[PasswordCandidate, ...]:
        """同目录最近成功、明确网页来源、全局加权依次尝试，保留全部候选。"""

        from urllib.parse import urldefrag
        with self._lock, self._session() as connection:
            directory_rows = connection.execute("SELECT password FROM password_contexts WHERE kind='directory' AND context=? ORDER BY last_sequence DESC, updated_at DESC, rowid DESC LIMIT 1", (self._directory_context(directory),)).fetchall()
            website_rows = connection.execute("SELECT password FROM password_contexts WHERE kind='website' AND context=? ORDER BY updated_at DESC, rowid DESC", (urldefrag(url.strip())[0],)).fetchall() if url else []
        by_password = {candidate.value: candidate for candidate in candidates}
        ordered = []
        seen = set()
        for value in [row[0] for row in (*directory_rows, *website_rows)] + [item.value for item in candidates]:
            if value in by_password and value not in seen:
                ordered.append(by_password[value])
                seen.add(value)
        return tuple(ordered)

    def save_weights(self, weights: PasswordWeights) -> None:
        try:
            self._weights.write(weights.to_mapping())
        except (OSError, ValueError) as error:
            raise PasswordStatisticsError("无法保存密码排序权重") from error

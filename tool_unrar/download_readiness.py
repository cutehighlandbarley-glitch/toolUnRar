"""下载文件稳定性判断；整组分卷与下载标记共同参与指纹。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from .service import BatchExtractionService


@dataclass(frozen=True)
class DownloadReadiness:
    fingerprint: str
    blocked: str = ""


def inspect_download(archive: Path, directory_entries: Optional[Sequence[Path]] = None) -> DownloadReadiness:
    """只读元数据，不用文件暂时不变替代压缩包的最终完整性测试。"""

    sources = BatchExtractionService._volume_sources(archive, directory_entries)
    names = {path.name for path in directory_entries} if directory_entries is not None else None
    records = []
    blocked = ""
    numbers = []
    for source in sources:
        file_stat = source.stat()
        records.append((source.name, file_stat.st_size, file_stat.st_mtime_ns))
        if file_stat.st_size <= 0:
            blocked = "分卷或源文件为空，等待下载完成"
        for suffix in (".aria2", ".!qB", ".part", ".xltd", ".td", ".download", ".crdownload"):
            marker = Path(str(source) + suffix)
            if (names is None or marker.name in names) and marker.exists():
                marker_stat = marker.stat()
                records.append((marker.name, marker_stat.st_size, marker_stat.st_mtime_ns))
                blocked = "检测到下载标记，等待下载器完成：" + marker.name
        match = re.search(r"(?i)\.part(\d+)\.rar$|\.(\d{3})$", source.name)
        if match:
            numbers.append(int(next(value for value in match.groups() if value is not None)))
        else:
            old_volume = re.search(r"(?i)\.([rz])(\d{2,})$", source.name)
            if old_volume:
                numbers.append(int(old_volume[2]) + (1 if old_volume[1].casefold() == "r" else 0))
    if numbers:
        maximum = max(numbers)
        if maximum > 10000:
            blocked = "分卷序号异常，请核对文件"
        elif set(numbers) != set(range(1, maximum + 1)):
            missing = sorted(set(range(1, maximum + 1)) - set(numbers))
            blocked = "缺少中间分卷：" + "、".join(str(number) for number in missing[:8])
    fingerprint = hashlib.sha256(json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    return DownloadReadiness(fingerprint, blocked)

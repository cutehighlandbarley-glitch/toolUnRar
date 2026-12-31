"""本机、NAS 和远端共用的解压核对规则。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional, Tuple


@dataclass(frozen=True)
class ArchiveTotals:
    """7-Zip 测试和解压末尾的汇总，单文件时常省略文件数。"""

    files: int
    size: int
    volumes: int = 1


def seven_zip_totals(output: str) -> Optional[ArchiveTotals]:
    """仅解析成功标记之后的统计，文件名和注释不能充当条目计数。"""

    header, marker, footer = output.replace("\r", "").rpartition("\nEverything is Ok\n")
    if not marker:
        return None
    fields = {}
    for line in footer.splitlines():
        match = re.fullmatch(r"(Files|Size|Compressed):\s*(\d{1,20})\s*", line)
        if match:
            fields[match[1]] = int(match[2])
    if "Size" not in fields or "Compressed" not in fields:
        return None
    volumes = re.findall(r"^Volumes = (\d{1,10})$", header, re.MULTILINE)
    return ArchiveTotals(fields.get("Files", 1), fields["Size"], int(volumes[0]) if volumes else 1)


def compare_totals(expected: Optional[ArchiveTotals], actual: Optional[ArchiveTotals]) -> str:
    """退出码为零时仍可能跳过同名文件，必须同时核对数量和字节数。"""

    if expected is None or actual is None:
        return "无法确认 7-Zip 的完整输出，已保留源压缩包"
    if expected != actual:
        return (
            f"解压不完整，预计 {expected.files} 个文件（{expected.size} 字节），"
            f"实际 {actual.files} 个（{actual.size} 字节）。请检查同名冲突或分卷，已保留源压缩包"
        )
    return ""


def volume_pattern(name: str) -> Optional[re.Pattern]:
    """只匹配首卷对应的后续编号，保留文件名前缀的大小写。"""

    part = re.fullmatch(r"(.+)(?i:\.part)(0*1)(?i:\.rar)", name)
    if part:
        return re.compile(re.escape(part[1]) + rf"(?i:\.part)(\d{{{len(part[2])},}})(?i:\.rar)")
    if name.endswith(".001"):
        return re.compile(re.escape(name[:-4]) + r"\.(\d{3})")
    if name.lower().endswith((".zip", ".rar")):
        letter = "z" if name.lower().endswith(".zip") else "r"
        return re.compile(re.escape(name[:-4]) + rf"(?i:\.{letter})(\d{{2,}})")
    return None


def volume_names(name: str, names: Iterable[str]) -> Tuple[str, ...]:
    """识别可能属于同组的文件，删源时还需要用实际卷数核实。"""

    pattern = volume_pattern(name)
    if pattern is None:
        return (name,)
    others = sorted(other for other in names if other != name and pattern.fullmatch(other))
    return (name, *others)


def volumes_confirmed(names: Tuple[str, ...], totals: Optional[ArchiveTotals]) -> bool:
    """不能只凭同名推断分卷，避免把旁边的无关文件一起删掉。"""

    if not names or (totals is not None and totals.volumes != len(names)):
        return False
    if len(names) == 1:
        return True
    pattern = volume_pattern(names[0])
    if pattern is None:
        return False
    first = names[0].lower()
    start = 0 if first.endswith(".rar") and not re.search(r"\.part\d+\.rar$", first) else (
        1 if first.endswith(".zip") else 2
    )
    numbers = []
    for name in names[1:]:
        match = pattern.fullmatch(name)
        if not match:
            return False
        numbers.append(int(match[1]))
    return sorted(numbers) == list(range(start, start + len(numbers)))

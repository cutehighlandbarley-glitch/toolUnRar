"""按本机复核清单隔离普通文件，按清理回执核销隔离副本。"""

from __future__ import annotations

import csv
import json
import re
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from .cleanup import CleanupCandidate, CleanupScan, CleanupService, LocalQuarantineMover
from .cleanup_index import checked_directory, checked_path, media_kind
from .download_junk import DownloadFile, identity, stable_sha256
from .quarantine import QuarantineManager

CANDIDATE = ("编号", "文件路径", "大小（字节）", "类别", "规则", "判定依据", "文件指纹", "SHA-256")
RECEIPT = ("原位置", "隔离位置", "大小（字节）", "类别", "判定依据", "操作", "SHA-256")
PURGED = ("文件路径", "大小（字节）", "SHA-256", "处理结果")
SIGNATURES = ("大小（字节）", "SHA-256")
ACTIONS = {"moved": "已隔离", "renamed": "已改名隔离", "duplicate_deleted": "保留相同副本"}


@contextmanager
def report_writer(output: Path, columns):
    """避免覆盖旧报告。即时保存每一行，便于中断后核对。"""
    checked_directory(output.absolute().parent)
    with output.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)

        def append(*values):
            writer.writerow(values)
            stream.flush()

        yield append


def read_rows(path: Path, columns):
    with checked_path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != list(columns):
            raise ValueError("报告列名不符合要求")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("报告行不完整")
            yield row


def candidate_row(number, item: DownloadFile, rule, reason, digest=""):
    return (number, str(item.path), item.size, media_kind(item.path), rule, reason,
            json.dumps(item.fingerprint), digest)


def read_receipts(paths):
    """同一副本只处理一次。任何两行对同一位置的描述都必须一致。"""
    targets = {}
    for path in paths:
        for row in read_rows(path, RECEIPT):
            if row["操作"] not in (*ACTIONS.values(), "已保留相同副本"):
                raise ValueError("只接受已成功隔离的回执")
            target = Path(row["隔离位置"])
            value = int(row["大小（字节）"]), row["SHA-256"].lower()
            if value[0] < 0 or not re.fullmatch("[a-f0-9]{64}", value[1]):
                raise ValueError("回执中的文件大小或摘要无效")
            if targets.setdefault(target, value) != value:
                raise ValueError("同一隔离文件的回执存在冲突")
    return targets


def export_signatures(receipts, output):
    """给另一台设备复用，只导出大小和摘要。"""
    values = set(read_receipts(receipts).values())
    with report_writer(output, SIGNATURES) as append:
        for size, digest in sorted(values):
            append(size, digest)
    return {"特征数": len(values)}


def read_signatures(paths):
    for path in paths:
        for row in read_rows(path, SIGNATURES):
            size, digest = int(row["大小（字节）"]), row["SHA-256"].lower()
            if size < 0 or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("特征表中的大小或摘要无效")
            yield size, digest


def verify_receipts(library, roots, receipts, output=None, notify=print):
    """核对原位置已清空且隔离副本完整。全部通过后可合并同一轮的回执。"""
    allowed = tuple(checked_directory(p) for p in roots)
    directory = checked_directory(library.get_quarantine_directory())
    targets = read_receipts(receipts)
    rows = {}
    stats = Counter()
    for report in receipts:
        for row in read_rows(report, RECEIPT):
            path = Path(row["原位置"])
            target = Path(row["隔离位置"])
            if (not any(root in path.parents for root in allowed) or ".." in path.parts or
                    target.parent != directory or targets.get(target) !=
                    (int(row["大小（字节）"]), row["SHA-256"].lower())):
                raise ValueError("回执越界或内容不一致")
            if path in rows:
                if rows[path] != row:
                    raise ValueError("同一原位置对应多份不同回执")
                continue
            checked_directory(path.parent)
            try:
                path.lstat()
            except FileNotFoundError:
                pass
            else:
                raise ValueError("原位置仍有文件，请核对是否已重新下载")
            rows[path] = row
            stats[row["操作"]] += 1
            stats[row["类别"]] += 1
            stats["原文件字节数"] += int(row["大小（字节）"])
            if len(rows) % 1000 == 0:
                notify(f"已核对 {len(rows)} 个原位置")
    for path, (size, digest) in targets.items():
        fingerprint = identity(checked_path(path))
        if fingerprint[3] != size or stable_sha256(path, fingerprint) != digest:
            raise ValueError("隔离副本与回执不符")
    if output:
        with report_writer(output, RECEIPT) as append:
            for row in rows.values():
                append(*(row[key] for key in RECEIPT))
    return dict(stats, 原位置=len(rows), 隔离副本=len(targets), 隔离字节数=sum(v[0] for v in targets.values()))


def purge(library, receipts, output=None):
    targets = read_receipts(receipts)
    directory = checked_directory(library.get_quarantine_directory())
    if not targets:
        raise ValueError("没有可核销的项目")
    for path, (size, _) in targets.items():
        if path.parent != directory or checked_path(path) != path or identity(path)[3] != size:
            raise ValueError("隔离项目超出范围或已变化")
    if output is None:
        return {"待校验副本": len(targets), "字节数": sum(size for size, _ in targets.values())}
    with report_writer(output, PURGED) as append:
        result = QuarantineManager(library).delete_reviewed(targets, lambda p, msg: append(str(p), *targets[p], msg))
    return {"已删除": result["succeeded"], "失败": result["failed"], "字节数": result["deleted_size"]}


class _ReceiptMover(LocalQuarantineMover):
    """复用隔离移动策略，留下最终改名或合并后的实际位置。"""

    def move(self, source, directory, **checks):
        self.last = super().move(source, directory, **checks)
        return self.last


def _batches(selected):
    """小文件合并提交日志，大文件独立处理，限制待提交的项目数和字节数。"""
    group = []
    size = 0
    for path, data in selected.items():
        length = data[1][3]
        if group and (len(group) >= 64 or size + length > 8 * 1024 * 1024):
            yield group
            group = []
            size = 0
        group.append((path, data))
        size += length
    if group:
        yield group


def isolate(library, roots, report, ids, output=None):
    """只接收指定根目录和明确选中的行。重新比对文件身份，保留原文件夹。"""
    allowed = tuple(checked_directory(p) for p in roots)
    directory = library.get_quarantine_directory()
    blocked = library.managed_paths() + library.get_cleanup_disabled_paths()
    selected = {}
    pending = set(ids)
    for row in read_rows(report, CANDIDATE):
        number = int(row["编号"])
        if number not in ids:
            continue
        path = Path(row["文件路径"])
        if number not in pending or path in selected or not any(p in path.parents for p in allowed):
            raise ValueError("清单中有重复编号、重复路径或越界文件")
        if any(p == path or p in path.parents for p in blocked) or checked_path(path) != path:
            raise ValueError("清单位置无效")
        fp = tuple(json.loads(row["文件指纹"]))
        if identity(path) != fp or fp[3] != int(row["大小（字节）"]):
            raise ValueError("扫描后文件已变化，请重新扫描")
        selected[path] = (number, fp, row)
        pending.remove(number)
    if pending or not selected:
        raise ValueError("未找到选中项目，请核对清单编号")
    if output is None:
        return {"待隔离": len(selected), "字节数": sum(fp[3] for _, fp, _ in selected.values())}
    mover = _ReceiptMover()
    service = CleanupService(quarantine_mover=mover)
    total = 0
    with report_writer(output, RECEIPT) as append:
        for group in _batches(selected):
            entries = [(path, directory / path.name, fp[3], row["判定依据"], None)
                       for path, (_, fp, row) in group]
            with library.review_journal(entries) as journal:
                for path, (number, fp, row) in group:
                    digest = stable_sha256(checked_path(path), fp)
                    if row["SHA-256"] and row["SHA-256"] != digest:
                        raise ValueError(f"第 {number} 项内容已变化，停止处理")
                    candidate = CleanupCandidate(str(number), path, path.name, "file", fp[3], row["判定依据"], fp, "download")
                    scan = CleanupScan(str(number), path.parent, (candidate,), fp[3], (), False, time.monotonic())
                    result = service.clean(scan, [str(number)], directory, journal)
                    if result.failed:
                        raise ValueError(f"第 {number} 项隔离失败，请查看清理日志")
                    dest = mover.last.destination
                    if (dest.parent != directory or path.exists() or
                            stable_sha256(checked_path(dest), identity(dest)) != digest):
                        raise ValueError(f"第 {number} 项隔离后校验失败，停止处理")
                    append(str(path), str(dest), fp[3], media_kind(path), row["判定依据"], ACTIONS[mover.last.action], digest)
                    total += fp[3]
    return {"已隔离": len(selected), "字节数": total}

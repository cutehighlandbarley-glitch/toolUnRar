"""根据现有分类做整组归位。清单只指定父目录，保留文件名及合集内部结构。"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from .cleanup_index import checked_directory
from .local_tools import MAX_ACTIONS, OperationJournal, check_wrapper, group_snapshot, plain_path
from .path_selection import PathExclusions, disabled_paths_from_data
from .review_reports import read_rows, report_writer

ROUTES = ("来源", "归入目录", "依据")
PLAN = ROUTES + ("文件数", "字节数", "结构指纹")
RESULT = PLAN + ("操作编号", "结果")


def _inside(root, name, excluded):
    relative = Path(name)
    if (not relative.parts or relative.anchor or ".." in relative.parts
            or any(ord(c) < 32 for c in name) or (os.name == "nt" and ":" in name)):
        raise ValueError("请填写扫描根目录下的相对路径")
    path = plain_path(root / relative)
    if root not in path.parents or excluded.contains(path):
        raise ValueError("归位路径越界或已关闭")
    return path


def _routes(root, report, columns, excluded, output, collapse_same):
    items = []
    sources = set()
    targets = set()
    for row in read_rows(report, columns):
        source = _inside(root, row["来源"], excluded)
        parent = _inside(root, row["归入目录"], excluded)
        target = plain_path(parent / source.name)
        collapse = collapse_same and source.parent == target
        if collapse:
            check_wrapper(source)
        if (source in sources or target in targets or excluded.protects_descendant(source)
                or excluded.contains(target) or excluded.protects_descendant(target)
                or (not collapse and os.path.lexists(target)) or source == output or source in output.parents):
            raise ValueError("来源重复、路径受保护或目标存在冲突")
        existing = next(p for p in (parent, *parent.parents) if p.exists())
        if not existing.is_dir() or source.lstat().st_dev != existing.stat().st_dev:
            raise ValueError("目标父目录无效或不在同一设备")
        sources.add(source)
        targets.add(target)
        items.append((source, target, row))
        if len(items) > MAX_ACTIONS:
            raise ValueError("请分批整理，每批最多 5000 项")
    if not items:
        raise ValueError("归位清单为空")
    boundaries = sources | targets
    for source, target, _ in items:
        ancestors = boundaries.intersection(source.parents)
        if collapse_same and source.parent == target:
            ancestors.discard(target)
        if ancestors or boundaries.intersection(target.parents):
            raise ValueError("来源或目标互相嵌套，请拆分清单")
    return items


def organize(library, config, root, report, output, execute=False, notify=print, *, collapse_same=False):
    """先预览、再用预览生成的清单执行。默认不修改目录，不以创建成功代替移动成功。"""
    root = checked_directory(root)
    output = output.absolute()
    disabled = disabled_paths_from_data(config.read().get("disabled_target_paths", []), config.path.parent)
    excluded = PathExclusions((*disabled, *library.managed_paths(), *library.get_cleanup_disabled_paths(),
                               config.path.parent, report.absolute(), output))
    items = _routes(root, report, PLAN if execute else ROUTES, excluded, output, collapse_same)
    journal = OperationJournal(config.path.parent / "file_operations.sqlite3") if execute else None
    batch = uuid.uuid4().hex
    completed = files = size = 0
    with report_writer(output, RESULT if execute else PLAN) as write:
        for index, (source, target, row) in enumerate(items, 1):
            notify(f"核对整组项目 {index} / {len(items)}")
            if execute:
                snapshot = json.loads(row["结构指纹"])
                if (not isinstance(snapshot, dict) or snapshot.get("type") != "group"
                        or snapshot.get("files") != int(row["文件数"]) or snapshot.get("size") != int(row["字节数"])):
                    raise ValueError("预览记录无效")
                try:
                    operation = journal.move(source, target, snapshot, "organize", batch)
                except (OSError, ValueError) as exc:
                    write(*(row[key] for key in PLAN), "", str(exc))
                    raise
                write(*(row[key] for key in PLAN), operation, "已归位")
            else:
                snapshot = group_snapshot(source)
                if not snapshot["files"]:
                    raise ValueError("不移动空目录")
                write(*(row[key] for key in ROUTES), snapshot["files"], snapshot["size"], json.dumps(snapshot))
            completed += 1
            files += snapshot["files"]
            size += snapshot["size"]
    return {"已归位" if execute else "预览": completed, "文件数": files, "字节数": size}

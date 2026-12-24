"""分批盘点大目录。索引只记录文件位置和身份，不缓存文件内容。"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .download_junk import (
    DOMAIN_NAME, IMAGE_EXTENSIONS, MIB, PROMOTIONAL_NAME, VIDEO_EXTENSIONS, VIDEO_PROMOTION,
    DownloadAnalysis, DownloadFile, DownloadJunkAnalyzer, folded,
)
from .media_junk import CONTEXT, PROMOTION

SKIP_FOLDERS = (".*", "@eadir", "@recycle", "#recycle", "$recycle.bin", "system volume information")


def checked_path(path: Path) -> Path:
    """按用户指定的绝对路径校验，不将链接转换为实际目标。"""
    path = path.absolute()
    if ".." in path.parts or path.resolve(strict=True) != path:
        raise ValueError("路径经过链接或包含上级目录")
    if os.name == "nt" and any(p.lstat().st_file_attributes & 0x400 for p in (path, *path.parents)):
        raise ValueError("不允许经过重解析点")
    return path


def checked_directory(path: Path) -> Path:
    directory = checked_path(path)
    if not directory.is_dir() or directory == directory.parent:
        raise ValueError("请指定一个存在的非根目录")
    return directory


def priority(item: DownloadFile, kind: str) -> int:
    """只决定媒体复查次序，不作为隔离理由。"""
    name = folded(item.path.stem)
    score = 100 if PROMOTIONAL_NAME.search(name) or VIDEO_PROMOTION.search(name) else 0
    score += 65 if PROMOTION.search(name) or DOMAIN_NAME.search(name) else 0
    score += 25 if CONTEXT.search(name) else 0
    if kind == "视频":
        score += 20 if item.size <= 50 * MIB else 0
    elif kind == "图片":
        score += 12 if item.path.suffix.casefold() in {".png", ".gif"} else 0
        score += 10 if item.size <= 100 * 1024 else 0
    return score


def media_kind(path: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix in VIDEO_EXTENSIONS:
        return "视频"
    return "图片" if suffix in IMAGE_EXTENSIONS else "其他"


def index_files(root: Path, index: Path, excluded=(), notify=print) -> dict:
    """一次盘点写入独立索引，已存在的索引不覆盖。"""
    root = checked_directory(root)
    index = index.absolute()
    checked_directory(index.parent)
    if root in index.parents or any(root == p or p in root.parents for p in excluded):
        raise ValueError("扫描目录与工作目录重叠")
    index.touch(mode=0o600, exist_ok=False)
    result = DownloadAnalysis()
    analyzer = DownloadJunkAnalyzer(max_files=10_000_000)
    with closing(sqlite3.connect(index)) as db:
        # 单根目录只会枚举每条路径一次。顺序写入，避免在机械盘上维护长路径索引。
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE inventory (path TEXT NOT NULL, parent TEXT, kind TEXT, size INTEGER, "
                   "fingerprint TEXT, priority INTEGER)")
        db.execute("CREATE TABLE metadata (root TEXT, count INTEGER, warnings TEXT)")
        for item in analyzer.iter_inventory([root], True, excluded, SKIP_FOLDERS, result):
            kind = media_kind(item.path)
            db.execute("INSERT INTO inventory VALUES (?,?,?,?,?,?)", (
                str(item.path), str(item.path.parent), kind, item.size,
                json.dumps(item.fingerprint), priority(item, kind) if kind != "其他" else 0,
            ))
            if result.observed_files % 10000 == 0:
                db.commit()
                notify(f"已盘点 {result.observed_files} 个文件，当前目录 {item.path.parent}")
        if result.truncated:
            raise ValueError("盘点超过一千万个文件，请分目录处理")
        db.execute("CREATE INDEX sizes ON inventory(kind,size)")
        db.execute("INSERT INTO metadata VALUES (?,?,?)",
                   (str(root), result.observed_files, json.dumps(result.warnings, ensure_ascii=False)))
        db.commit()
        return dict(db.execute("SELECT kind, count(*) FROM inventory GROUP BY kind"),
                    访问异常=len(result.warnings), 总数=result.observed_files)

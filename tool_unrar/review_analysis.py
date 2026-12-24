"""从大目录索引中筛查历史样本、下载附带文件和重点媒体。"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from .cleanup_index import checked_directory, checked_path
from .download_junk import (
    DownloadAnalysis, DownloadFile, DownloadJunkAnalyzer, MIB, identity, stable_sha256,
)
from .media_junk import MAX_IMAGE_BYTES, inspect_poster, inspect_video
from .media_ocr import open_reader
from .junk_library import MAX_LIBRARY_ITEMS
from .review_reports import CANDIDATE, candidate_row, read_receipts, report_writer

SIDECARS = frozenset(".url .website .webloc .desktop .txt .nfo .md .htm .html .apk .apks .xapk "
                     ".exe .msi .bat .cmd .scr .vbs .ps1".split())


def _media_rows(db, kind, limit, offset):
    """同大小且分散在多个目录的文件优先复查，实际判定仍用内容。"""
    return db.execute("""
        WITH groups_by_size AS (
            SELECT size, min(rowid) AS example FROM inventory NOT INDEXED
            WHERE kind=? AND size<=? GROUP BY size HAVING count(DISTINCT parent)>=3
        )
        SELECT path, fingerprint, kind FROM inventory AS f NOT INDEXED
        LEFT JOIN groups_by_size AS g ON g.size=f.size
        WHERE kind=? AND f.size>0 AND (kind='视频' OR f.size<=?)
        ORDER BY priority + CASE WHEN g.example=f.rowid THEN 35
                                 WHEN g.example IS NOT NULL THEN -30 ELSE 0 END DESC,
                 path LIMIT ? OFFSET ?
    """, (kind, 128 * MIB, kind, MAX_IMAGE_BYTES, limit, offset))


def _entries(db, options, limit, offset, known, media_only):
    if not media_only:
        for path, fp, kind, size in db.execute("SELECT path,fingerprint,kind,size FROM inventory"):
            if size in known or kind == "其他" and options.active and Path(path).suffix.casefold() in SIDECARS:
                yield path, fp, kind, False
    if limit and options.media_active:
        for kind, active in (("视频", options.video_ads or options.video_watermarks), ("图片", options.poster_ads)):
            if active:
                for path, fp, category in _media_rows(db, kind, limit, offset):
                    yield path, fp, category, True


def analyze_index(library, index, root, output, options, receipts=(), limit=0, offset=0,
                  notify=print, extra_signatures=(), *, media_only=False):
    """各轮复用同一份盘点，导出可按编号复核的候选及无法解析项。"""
    root = checked_directory(root)
    if limit < -1 or offset < 0:
        raise ValueError("抽查数量或起始偏移无效")
    if media_only and (not limit or not options.media_active):
        raise ValueError("仅复查媒体时需要启用识别并指定非零的复查数量")
    known = defaultdict(set)
    for size, digest in (*read_receipts(receipts).values(), *extra_signatures):
        known[size].add(digest)
    for sample in library.list_signatures(MAX_LIBRARY_ITEMS):
        known[sample.file_size].add(sample.sha256)
    blocked = library.managed_paths() + library.get_cleanup_disabled_paths()
    analyzer = DownloadJunkAnalyzer()
    stats = Counter()
    reported = set()
    reader = open_reader() if limit and options.media_active else None
    if limit and options.media_active and not reader:
        raise ValueError("缺少离线文字识别组件，请先安装依赖")
    with closing(sqlite3.connect(checked_path(index).as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        row = db.execute("SELECT root,count,warnings FROM metadata").fetchone()
        if not row or Path(row[0]) != root or row[1] != db.execute("SELECT count(*) FROM inventory").fetchone()[0]:
            raise ValueError("索引未完成或扫描目录不符")
        stats.update({"盘点": row[1], "访问异常": len(json.loads(row[2]))})
        with report_writer(output, CANDIDATE) as append:
            for count, (raw, fp, kind, media) in enumerate(_entries(db, options, limit, offset, known, media_only), 1):
                if count % 100 == 0:
                    notify(f"已检查 {count} 项，已记录 {len(reported)} 项")
                path = Path(raw)
                if path in reported or root not in path.parents or ".." in path.parts:
                    continue
                if any(p == path or p in path.parents for p in blocked):
                    stats["排除"] += 1
                    continue
                item = DownloadFile(root, path, tuple(json.loads(fp)))
                digest = ""
                try:
                    if identity(checked_path(path)) != item.fingerprint:
                        raise ValueError("文件已变化")
                    if media:
                        hits = (inspect_video(item, reader, options) if kind == "视频"
                                else inspect_poster(item, reader))
                        stats[kind + "复查"] += 1
                    else:
                        hits = []
                        if item.size in known:
                            digest = stable_sha256(path, item.fingerprint)
                            if digest in known[item.size]:
                                hits = [("known", "与已复核清单或本地样本的完整内容相同", ())]
                        if not hits and kind == "其他" and options.active:
                            result = DownloadAnalysis()
                            analyzer.inspect_sidecar(item, None, options, result)
                            stats["附带检查异常"] += len(result.warnings)
                            if path in result.matches:
                                evidence = result.matches[path]
                                hits = [(c, r, ()) for c, r in zip(evidence.categories, evidence.reasons)]
                    if identity(path) != item.fingerprint:
                        raise ValueError("文件已变化")
                except (OSError, ValueError, RuntimeError, ImportError, StopIteration, TypeError, OverflowError) as error:
                    if not media:
                        stats["读取失败"] += 1
                        continue
                    hits = [("unreadable", "本次未能可靠读取，需人工核对", (type(error).__name__,))]
                if hits:
                    codes = ",".join(c for c, _, _ in hits)
                    reason = " / ".join(" ".join((r, *details)) for _, r, details in hits)
                    reported.add(path)
                    stats[codes] += 1
                    append(*candidate_row(len(reported), item, codes, reason, digest))
    return dict(stats, 记录数=len(reported))

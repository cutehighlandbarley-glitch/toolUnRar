"""使用可重复的临时样本测量扫描、逻辑读写量和提取，不访问用户配置或目录。"""

from __future__ import annotations

import cProfile
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tool_unrar.folder_tools as folder_tools
import tool_unrar.local_tools as local_tools
from tool_unrar.models import AppSettings
from tool_unrar.web_app import create_web_server


class StreamCounter:
    """只统计本次测试的逻辑读写量，不把它误称为物理磁盘读写量。"""

    def __init__(self, stream, counts):
        self.stream = stream
        self.counts = counts

    def read(self, size=-1):
        value = self.stream.read(size)
        self.counts["read_bytes"] += len(value)
        return value

    def write(self, value):
        result = self.stream.write(value)
        self.counts["written_bytes"] += result
        return result

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def __enter__(self):
        self.stream.__enter__()
        return self

    def __exit__(self, *arguments):
        return self.stream.__exit__(*arguments)


def measured(action):
    started = time.perf_counter()
    result = action()
    return time.perf_counter() - started, result


def large_file(path, size):
    """创建固定内容的临时测试文件，构造时间不计入提取耗时。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    chunk = b"toolUnRar-performance-fixture\n" * 32768
    remaining = size
    with path.open("wb") as stream:
        while remaining:
            part = chunk[:min(len(chunk), remaining)]
            stream.write(part)
            remaining -= len(part)


def extraction(root, directory):
    sample = root / ("目录提取" if directory else "文件提取")
    source = sample / "外层" / "中层" / "内层" / ("内容" if directory else "内容.bin")
    size = 128 * 1024 * 1024
    if directory:
        large_file(source / "一.bin", size // 2)
        large_file(source / "二.bin", size // 2)
    else:
        large_file(source, size)
    journal = local_tools.OperationJournal(root / ("目录记录.sqlite3" if directory else "文件记录.sqlite3"))
    service = folder_tools.FolderToolService(journal=journal)
    scan_seconds, scan = measured(lambda: service.scan({"target_paths": [str(sample)]}))
    assert len(scan["candidates"]) == 1 and scan["candidates"][0]["levels"] == 3
    counts = {"read_bytes": 0, "written_bytes": 0, "full_hash_calls": 0}
    original_open = Path.open
    original_hash = local_tools.file_snapshot

    def counted_open(path, *arguments, **options):
        stream = original_open(path, *arguments, **options)
        mode = arguments[0] if arguments else options.get("mode", "r")
        return StreamCounter(stream, counts) if "b" in mode else stream

    def counted_hash(path):
        counts["full_hash_calls"] += 1
        return original_hash(path)

    with patch.object(Path, "open", counted_open), patch.object(local_tools, "file_snapshot", counted_hash), patch.object(folder_tools, "file_snapshot", counted_hash, create=True):
        seconds, result = measured(lambda: service.apply({"scan_id": scan["scan_id"], "selected_ids": [scan["candidates"][0]["id"]]}))
    assert result["moved"] == 1 and result["failed"] == 0
    destination = Path(result["results"][0]["destination"])
    rename_target = sample / ("仅比较重命名目录" if directory else "仅比较重命名文件.bin")
    rename_seconds, _ = measured(lambda: destination.rename(rename_target))
    return {"kind": "directory" if directory else "file", "size_mib": size / 1024 ** 2,
            "scan_seconds": round(scan_seconds, 6), "apply_seconds": round(seconds, 6),
            "logical_read_mib": counts["read_bytes"] / 1024 ** 2,
            "logical_written_mib": counts["written_bytes"] / 1024 ** 2,
            "full_hash_calls": counts["full_hash_calls"],
            "raw_rename_seconds": round(rename_seconds, 6)}


def scan_benchmark(root):
    target = root / "目录扫描"
    for number in range(200):
        path = target / f"外层-{number:04d}" / "中层" / "内层"
        path.mkdir(parents=True)
        (path / "内容.txt").write_bytes(b"temporary benchmark file")
    settings = AppSettings(None, (".7z",), root / "应用数据" / "passwords.txt")
    settings.password_file.parent.mkdir()
    server = create_web_server(settings, settings.password_file.parent / "config.json", port=0, folder_monitor_start_worker=False)
    try:
        bare = folder_tools.FolderToolService()
        protected = server.folder_tools
        payload = {"target_paths": [str(target)]}
        def raw_walk():
            return sum(1 for _ in os.walk(target, followlinks=False))
        rows = {}
        for name, action in (("raw_walk", raw_walk), ("bare_scan", lambda: bare.scan(payload)), ("configured_scan", lambda: protected.scan(payload))):
            samples = [measured(action)[0] for _ in range(3)]
            rows[name] = {"median_seconds": round(statistics.median(samples), 6), "samples": [round(item, 6) for item in samples]}
        profile = cProfile.Profile()
        result = profile.runcall(protected.scan, payload)
        assert len(result["candidates"]) == 200
        names = {"plain_path", "_variants", "contains", "protects_descendant", "resolve", "stat", "lstat", "iterdir", "is_symlink", "is_junction"}
        calls = []
        for entry in profile.getstats():
            code = entry.code
            if hasattr(code, "co_name") and code.co_name in names:
                calls.append({"function": code.co_name, "calls": entry.callcount, "cumulative_seconds": round(entry.totaltime, 6)})
        return {"groups": 200, "directories": raw_walk(), "files": 200,
                "managed_path_count": len(protected.excluded_paths), "timings": rows,
                "profile": sorted(calls, key=lambda item: item["cumulative_seconds"], reverse=True)}
    finally:
        server.server_close()


def main():
    with tempfile.TemporaryDirectory(prefix="toolUnRar-performance-") as temporary:
        root = Path(temporary).resolve()
        print(json.dumps({"scan": scan_benchmark(root)}, ensure_ascii=False), flush=True)
        print(json.dumps({"extraction": extraction(root, False)}, ensure_ascii=False), flush=True)
        print(json.dumps({"extraction": extraction(root, True)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

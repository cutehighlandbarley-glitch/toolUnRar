"""将现有密码本、密码统计和垃圾特征导出到新目录，供首次部署 NAS 使用。"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from .config import load_settings
from .junk_library import JunkLibrary
from .passwords import PasswordBook


def export_seed(source: Path, destination: Path):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not source.is_dir():
        raise ValueError("源数据目录不存在")
    if destination.exists():
        raise ValueError("导出目录已经存在；请使用新的空目录，避免覆盖任何数据")
    config = source / "config.json"
    password_file = load_settings(config).password_file if config.is_file() else source / "passwords.txt"
    destination.mkdir(parents=True)
    password_count = 0
    if password_file.is_file():
        shutil.copyfile(password_file, destination / "passwords.txt")
        password_count = len(PasswordBook.from_file(destination / "passwords.txt", include_no_password=False))
    statistics = password_file.parent / "password_stats.sqlite3"
    if statistics.is_file():
        with closing(sqlite3.connect(statistics.as_uri() + "?mode=ro", uri=True)) as reader:
            with closing(sqlite3.connect(destination / "password_stats.sqlite3")) as writer:
                reader.backup(writer)
                writer.execute("PRAGMA journal_mode=DELETE")
    source_library = source / "junk_library.sqlite3"
    signature_count = 0
    if source_library.is_file():
        target = destination / "junk_library.sqlite3"
        JunkLibrary(target, destination / "junk-placeholder")
        columns = "id,sha256,file_size,sample_name,extension,mime_type,created_at,updated_at,last_matched_at,match_count,upload_count"
        with closing(sqlite3.connect(source_library.as_uri() + "?mode=ro", uri=True)) as reader:
            rows = reader.execute("SELECT " + columns + " FROM junk_signatures").fetchall()
        with closing(sqlite3.connect(target)) as writer:
            writer.executemany("INSERT INTO junk_signatures (" + columns + ") VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
            writer.commit()
            writer.execute("PRAGMA journal_mode=DELETE")
        signature_count = len(rows)
    files = {path.name: {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
             for path in destination.iterdir() if path.is_file() and path.suffix in (".txt", ".sqlite3")}
    manifest = {"password_count": password_count, "signature_count": signature_count, "files": files,
                "message": "仅导出密码本、密码统计与垃圾特征，不复制旧目录、任务队列、账号或文件操作记录。"}
    (destination / "seed-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description="导出 NAS 首次部署使用的数据")
    parser.add_argument("--source", required=True, type=Path, help="本机数据目录，例如 dist")
    parser.add_argument("--destination", required=True, type=Path, help="新的导出目录")
    args = parser.parse_args()
    result = export_seed(args.source, args.destination)
    print(json.dumps({"password_count": result["password_count"], "signature_count": result["signature_count"], "message": result["message"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()

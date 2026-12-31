"""便携版和 SSH 更新共用的程序清单。只收集明确列出的文件，杜绝夹带运行数据。"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator


# 新增模块、资源或上游许可时同步更新。发布测试会核对仓库与清单。
MODULES = (
    "__init__.py", "__main__.py", "archive_checks.py", "archive_index.py", "archive_preview.py",
    "archive_sources.py", "backend.py", "backups.py", "cleanup.py", "cleanup_index.py", "cleanup_review.py",
    "cli.py", "config.py", "desktop.py", "download_junk.py", "download_readiness.py", "download_text.py",
    "extraction_history.py", "extraction_output.py", "failure_reasons.py", "file_analysis.py",
    "file_moves.py", "folder_monitor.py", "folder_tools.py", "guarded_transfer.py", "image_junk.py",
    "image_preview.py", "junk_library.py", "local_tools.py", "managed_paths.py", "media_junk.py",
    "media_ocr.py", "models.py", "nas.py", "nas_seed.py", "native_assets.py", "native_workspace_rpc.py",
    "native_workspace_runtime.py", "netdisk.py", "organize.py", "password_stats.py", "passwords.py",
    "path_selection.py", "process_output.py", "process_utils.py", "progress.py", "quarantine.py",
    "release_files.py", "remote.py", "remote_batch.py", "review_analysis.py", "review_groups.py",
    "review_reports.py", "run_records.py", "scan_cache.py", "scanner.py", "self_check.py", "service.py",
    "github_releases.py", "software_updates.py", "update_download.py", "windows_update.py",
    "settings_file.py", "ssh_native.py", "ssh_workspace.py", "task_queue.py", "web_app.py",
    "website_auth.py", "workflows.py", "workspace_instance.py",
)
WEB_FILES = (
    "web/app-icon.ico", "web/app-icon.png", "web/app-icon.svg", "web/app.css", "web/app.js",
    "web/archive-preview.js", "web/cleanup-results.js", "web/extension-lists.js",
    "web/extraction-history.js", "web/file-analysis.js", "web/folder-lists.js", "web/index.html",
    "web/nas.js", "web/remote.js", "web/report-export.js", "web/run-records.js", "web/ssh-workspace.js",
    "web/ui-theme.css", "web/software-updates.js", "web/workbench.js", "web/workspace-activity.js", "web/workspace-layout.js",
)
NOTICES = (
    "licenses/7-Zip-linux.txt", "licenses/7-Zip-windows.txt", "licenses/7-Zip.md", "licenses/7-Zip.sha256",
    "licenses/LGPL-2.1.txt", "licenses/tessdata-fast.txt",
)

RUNTIME_FILES = (*MODULES, *WEB_FILES, *NOTICES)


def runtime_files(source: Path) -> Iterator[tuple[str, Path]]:
    """从已安装的程序或源码目录读取完整清单，缺文件、软链接和联接目录均不发布。"""

    root = source.resolve(strict=True)
    for name in RUNTIME_FILES:
        item = root / name
        if not item.is_file() or item.is_symlink() or item.resolve() != item:
            raise ValueError(f"程序资源不完整或指向其他位置，请重新安装，缺少 {name}")
        yield name, item

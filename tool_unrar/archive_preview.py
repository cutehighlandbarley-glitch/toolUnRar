"""批量解压前的只读预览。复用正式扫描规则，不加载密码、不调用解压器。"""

from __future__ import annotations

import stat
from pathlib import Path

from .config import validate_scan_targets
from .models import AppSettings, ArchiveScanUpdate, CancellationToken
from .path_selection import PathExclusions, is_link_info, plain_path
from .progress import report_progress
from .scanner import ArchiveScanner, ArchiveScanProgress
from .service import BatchExtractionService, scan_configured_targets


PREVIEW_LIMIT = 200
WARNING_LIMIT = 12


def _destination_state(path: Path, excluded: PathExclusions) -> str:
    """只检查预计的目录位置，不尝试创建或试写文件。"""

    try:
        if excluded.contains(plain_path(path)):
            return "blocked"
        meta = path.lstat()
        return "existing" if stat.S_ISDIR(meta.st_mode) and not is_link_info(meta) else "blocked"
    except FileNotFoundError:
        return "new"
    except (OSError, ValueError):
        return "blocked"


def preview_archives(settings: AppSettings, cancellation: CancellationToken,
                     managed_paths: tuple[Path, ...] = (), scanner: ArchiveScanner | None = None) -> dict[str, object]:
    """统计当前可见的首卷和独立压缩包，列表和诊断数量有界。"""

    validate_scan_targets(settings)

    def publish(update: ArchiveScanUpdate) -> None:
        report_progress(update.stage, update.files, path=update.path,
                        detail=f"已发现 {update.archives} 个压缩包", unit="个文件")

    progress = ArchiveScanProgress(publish, "扫描待解压文件")
    protected = (*managed_paths, settings.password_file)
    result = scan_configured_targets(
        settings, scanner=scanner, cancellation=cancellation, progress=progress, managed_paths=protected,
    )
    progress.finish()
    excluded = PathExclusions((*settings.disabled_target_paths, *protected))
    items = []
    for archive in result.archives[:PREVIEW_LIMIT]:
        if cancellation.is_cancelled:
            break
        output = BatchExtractionService.destination_for(archive, settings)
        items.append({"path": str(archive), "output_directory": str(output),
                      "status": _destination_state(output, excluded)})
    cancelled = result.cancelled or cancellation.is_cancelled
    total = len(result.archives)
    message = "已停止预览，未解压或删除文件" if cancelled else f"发现 {total} 个压缩包，未解压或删除文件"
    return {
        "message": message, "total_count": total, "file_count": progress.files,
        "items": items, "limited": not cancelled and total > len(items), "cancelled": cancelled,
        "warnings": list(result.warnings[:WARNING_LIMIT]), "warning_count": len(result.warnings),
        "delete_after_success": settings.delete_after_success,
        "extract_generated_archives": settings.extract_generated_archives,
        "overwrite_mode": settings.overwrite_mode.value,
    }

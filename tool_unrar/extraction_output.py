"""先解压到同盘临时目录，核对无误后才把普通文件交付到用户目录。"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, Sequence, Tuple

from .archive_checks import ArchiveTotals
from .file_moves import rename_no_replace
from .models import CancellationToken, OverwriteMode
from .progress import report_archive
from .path_selection import PathExclusions, STAGE_PREFIX, input_path, plain_path


def _check_cancel(token: CancellationToken) -> None:
    if token.is_cancelled:
        raise InterruptedError("已停止写入，保留源压缩包")


@contextmanager
def output_stage(destination: Path, totals: Optional[ArchiveTotals]) -> Iterator[Path]:
    """在目标所在文件系统暂存，避免复制大文件或把半成品当作已解压文件。"""

    destination = plain_path(destination)
    parent = destination if destination.is_dir() else destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    plain_path(parent)
    if totals and totals.size:
        free = shutil.disk_usage(parent).free
        if totals.size > free:
            raise ValueError(
                f"输出磁盘空间不足，需 {totals.size / 1024**2:,.1f} MiB，"
                f"可用 {free / 1024**2:,.1f} MiB。请更换输出目录或释放空间"
            )
    with tempfile.TemporaryDirectory(dir=parent, prefix=STAGE_PREFIX) as directory:
        yield Path(directory) / "output"


def _validate_tree(root: Path, destination: Path, expected: Optional[ArchiveTotals],
                   excluded: PathExclusions, token: CancellationToken) -> None:
    """完整核对暂存树后再开始写入。不允许链接、特殊文件和已关闭子目录。"""

    plain_path(root)
    if not root.is_dir():
        raise ValueError("解压工具未生成输出目录")
    check_disabled = excluded.protects_descendant(destination)
    count = size = 0
    pending = [root]
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                _check_cancel(token)
                info = entry.stat(follow_symlinks=False)
                if check_disabled:
                    target = destination / Path(entry.path).relative_to(root)
                    # 单独关闭尚未生成的嵌套包表示不继续解压，仍允许首次生成该文件。
                    if excluded.contains(target) and (
                        stat.S_ISDIR(info.st_mode) or excluded.contains(target.parent) or os.path.lexists(target)
                    ):
                        raise ValueError("压缩包包含将写入已关闭目录的文件")
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise ValueError("解压结果含有链接或目录联接，未写入目标目录")
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))
                elif stat.S_ISREG(info.st_mode) and info.st_nlink <= 1:
                    count += 1
                    size += info.st_size
                    if count % 64 == 1:
                        percent = count * 100 // expected.files if expected and expected.files else None
                        report_archive("正在核对解压结果", percent)
                else:
                    raise ValueError("解压结果含有硬链接或特殊文件，未写入目标目录")
    if expected is not None and (count, size) != (expected.files, expected.size):
        raise ValueError(
            f"解压核对未通过，预计 {expected.files} 个文件、{expected.size} 字节，"
            f"暂存目录实际有 {count} 个文件、{size} 字节。请检查包内重名或分卷"
        )


def _move_new_file(source: Path, target: Path, token: CancellationToken) -> None:
    """挂载盘不支持独占改名时，优先链接已校验的暂存文件，最后才独占复制。"""

    try:
        rename_no_replace(source, target)
        return
    except NotImplementedError:
        pass
    try:
        os.link(source, target)
        return
    except FileExistsError:
        raise
    except (NotImplementedError, OSError):
        pass
    size = source.stat().st_size
    created = None
    try:
        with source.open("rb") as src, target.open("xb") as dst:
            created = os.fstat(dst.fileno())
            while True:
                _check_cancel(token)
                block = src.read(1024 * 1024)
                if not block:
                    break
                dst.write(block)
                report_archive("正在写入目标文件", dst.tell() * 100 // max(size, 1))
            dst.flush()
            os.fsync(dst.fileno())
            if dst.tell() != size:
                raise ValueError("写入长度不符，源包已保留")
        if not os.path.samestat(created, target.lstat()):
            raise ValueError("写入期间目标文件已变化，源包已保留")
        shutil.copystat(source, target)
    except BaseException:
        # 只回收本次创建的半成品。目标被替换时保留现场，绝不删除其他文件。
        if created is not None and created.st_ino:
            try:
                if os.path.samestat(created, target.lstat()):
                    target.unlink()
            except OSError:
                pass
        raise
    source.unlink()


def _place_file(source: Path, target: Path, mode: OverwriteMode, protected: set[Path],
                pending_keys: set[str], token: CancellationToken) -> Optional[Path]:
    """同名改名时每次尝试都不得覆盖并发创建的文件。"""

    index = 0
    while True:
        _check_cancel(token)
        candidate = target if not index else target.with_name(f"{target.stem}_{index}{target.suffix}")
        if candidate in protected or os.path.normcase(str(candidate)) in pending_keys:
            if mode is OverwriteMode.RENAME:
                index += 1
                continue
            if mode is OverwriteMode.SKIP:
                return None
            raise ValueError(f"不能覆盖源压缩包、排队中的压缩包或受保护文件 {candidate.name}")
        try:
            _move_new_file(source, candidate, token)
            return candidate
        except FileExistsError:
            if mode is OverwriteMode.RENAME:
                index += 1
                continue
            if mode is OverwriteMode.SKIP:
                return None
            plain_path(candidate)
            if not candidate.is_file():
                raise ValueError(f"不能覆盖源压缩包、受保护文件或目录 {candidate.name}")
            os.replace(source, candidate)
            return candidate


def publish_output(stage: Path, destination: Path, mode: OverwriteMode, expected: Optional[ArchiveTotals],
                   excluded: PathExclusions, protected_paths: Sequence[Path], pending_keys: set[str],
                   token: CancellationToken,
                   ) -> Tuple[Tuple[Path, ...], bool]:
    """返回本次实际交付的目录或文件，后续嵌套解压只从这些位置查找。"""

    destination = plain_path(destination)
    _validate_tree(stage, destination, expected, excluded, token)
    _check_cancel(token)
    report_archive("正在写入目标目录")
    protected = {input_path(path) for path in protected_paths}
    if destination in protected or any(parent in protected for parent in destination.parents):
        raise ValueError("解压目标位于程序管理目录，请更换输出目录")
    protected_parents = {parent for item in protected if destination in item.parents for parent in item.parents}
    written = []
    created_root = False
    skipped = 0
    pending = [(stage, destination)]
    while pending:
        _check_cancel(token)
        source, target = pending.pop()
        plain_path(target)
        if target in protected:
            raise ValueError(f"不允许写入受保护的目录 {target.name}")
        if target not in protected_parents and not os.path.lexists(target):
            try:
                rename_no_replace(source, target)
            except (NotImplementedError, FileExistsError):
                pass
            else:
                written.append(target)
                if target == destination:
                    created_root = True
                continue
        try:
            target.mkdir()
        except FileExistsError:
            if not target.is_dir():
                raise ValueError(f"预期的输出文件夹已被文件占用，{target.name}")
        else:
            # 独占建目录成功才取得归属。预先检查不存在，不能代表别的任务没有抢先建好。
            if target == destination and target not in protected_parents:
                created_root = True
        plain_path(target)
        for child in source.iterdir():
            _check_cancel(token)
            path = target / child.name
            if child.is_dir():
                pending.append((child, path))
                continue
            placed = _place_file(child, path, mode, protected, pending_keys, token)
            if placed is None:
                skipped += 1
            else:
                written.append(placed)
    if skipped:
        raise ValueError(f"有 {skipped} 个同名文件已跳过，其余文件已写入。请核对后选择「自动重命名新文件」重试")
    return tuple(written), created_root

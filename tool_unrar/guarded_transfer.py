"""供隔离、恢复和样本入库共用的无覆盖移动。"""

from __future__ import annotations

import errno
import os
import shutil
import stat
from pathlib import Path
from typing import Mapping, Optional, Tuple

from .file_moves import rename_no_replace
from .local_tools import directory_snapshot, file_identity_expected, file_snapshot, move_exclusive, tree_identity
from .path_selection import plain_path


FileFingerprint = Tuple[int, int, int, int, int]


def fingerprint(path: Path) -> FileFingerprint:
    """记录条目本身的设备、索引、类型、长度和时间，不跟随链接。"""

    info = path.lstat()
    return (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns)


def _check_entry(path: Path, entry: Mapping[str, object]) -> None:
    """目录只核对身份，移走已知子项会改变其大小和修改时间。"""

    device, inode, mode, size, mtime = fingerprint(plain_path(path))
    if (device, inode) != (entry["device"], entry["inode"]):
        raise ValueError("项目已被替换，操作已停止")
    if entry["kind"] == "directory":
        if mode != stat.S_IFDIR:
            raise ValueError("文件夹类型变化，已保留")
    elif (mode, size, mtime) != (stat.S_IFREG, entry["size"], entry["mtime_ns"]):
        raise ValueError("文件信息变化，已保留")


def remove_manifest(root: Path, manifest: Mapping[str, object], *, copied_to: Optional[Path] = None) -> None:
    """只移除已核对清单内的项目。新建文件会让目录保留，不使用递归删除。"""

    for entry in reversed(manifest["entries"]):
        path = root / entry["path"]
        _check_entry(path, entry)
        if entry["kind"] == "directory":
            path.rmdir()
            continue
        if copied_to is not None:
            target = copied_to / entry["path"]
            if file_snapshot(target)["sha256"] != entry["sha256"]:
                raise ValueError("目标文件在迁移期间发生变化，已保留来源")
            if file_snapshot(path)["sha256"] != entry["sha256"]:
                raise ValueError("来源文件在迁移期间发生变化，已保留来源")
            _check_entry(path, entry)
        path.unlink()


def _transfer_directory(source: Path, target: Path, manifest_hash: str) -> None:
    """无原子重命名支持时先独占复制完整目录，校验通过后再逐项移除来源。"""

    manifest = directory_snapshot(source)
    if tree_identity(source)[0]["manifest"] != manifest_hash:
        raise ValueError("目录内容发生变化，已保留来源")
    target.mkdir()
    try:
        for entry in manifest["entries"][1:]:
            current = source / entry["path"]
            dest = target / entry["path"]
            _check_entry(current, entry)
            plain_path(dest)
            if entry["kind"] == "directory":
                dest.mkdir()
            else:
                with current.open("rb") as reader, dest.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, 1024 * 1024)
                    writer.flush()
                    os.fsync(writer.fileno())
                shutil.copystat(current, dest, follow_symlinks=False)
                if file_snapshot(dest)["sha256"] != entry["sha256"]:
                    raise ValueError("目录复制校验失败")
        if tree_identity(source)[0]["manifest"] != manifest_hash:
            raise ValueError("复制期间源目录发生变化")
        remove_manifest(source, manifest, copied_to=target)
    except (OSError, ValueError) as error:
        raise ValueError(f"目录迁移未完成，请核对来源与已保留的目标 {target}（{error}）") from error


def transfer_exclusive(source: Path, target: Path, *, expected: Optional[FileFingerprint] = None,
                       manifest_hash: str = "") -> None:
    """优先原子改名。同名冲突直接保留双方，只有跨卷或不支持改名才复制。"""

    source, target = plain_path(source), plain_path(target)
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("来源和目标相同或相互嵌套")
    if os.path.lexists(target):
        raise FileExistsError("目标位置已被占用，未覆盖")
    expected = expected or fingerprint(source)
    device, inode, mode, size, mtime = expected
    if mode == stat.S_IFDIR:
        current = tree_identity(source)[0]["manifest"]
        if manifest_hash and current != manifest_hash:
            raise ValueError("文件夹内容已变化，请重新扫描")
        manifest_hash = str(current)
    elif mode != stat.S_IFREG:
        raise ValueError("只支持普通文件或目录")
    if fingerprint(source) != expected:
        raise ValueError("来源在操作前已变化，请重新扫描")
    try:
        rename_no_replace(source, target)
    except NotImplementedError:
        pass
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", None) != 17:
            raise
    else:
        if fingerprint(target) != expected:
            raise ValueError(f"移动后身份变化，请核对目标 {target}")
        return
    if mode == stat.S_IFDIR:
        _transfer_directory(source, target, manifest_hash)
    else:
        move_exclusive(source, target, file_identity_expected((device, inode, size, mtime)))

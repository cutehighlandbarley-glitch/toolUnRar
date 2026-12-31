"""管理 SSH 原生工作台的可选离线组件，仅允许随版本核验过的文件。"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path


# 文件与摘要来自对应 PyPI 发行版和 Tesseract 官方 tessdata_fast 模型。
ASSET_DIGESTS = {
    "av-18.1.1-cp311-abi3-manylinux_2_28_x86_64.whl":
        "99c8f12ad952f86376b80e3d3dbb792d76036018d3e25233c34d5f225faf55e1",
    "pillow-12.3.0-cp311-cp311-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl":
        "23d27a3e0307ec2244cc51e7287b919aa68d097504ebe19df4e76a98a3eea5bd",
    "tesserocr-2.13.0-cp311-cp311-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl":
        "f56150f5a9eded87a942a13eea358a4339690e968959c40e67b5c40c5a487323",
    "zxing_cpp-3.2.0.post1-cp311-cp311-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl":
        "501d5e378bc74f8ba30488eb29538e53d11569385008e9cc3fcb03ebe7fca35c",
    "chi_sim.traineddata":
        "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730",
    "eng.traineddata":
        "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}


def matches_asset(path: Path) -> bool:
    """按块读取，避免同时加载整个视频解码组件和压缩后的上传包。"""

    expected = ASSET_DIGESTS.get(path.name)
    if not expected or path.is_symlink() or not path.is_file():
        return False
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == expected


def verified_assets(directory: Path) -> tuple[Path, ...]:
    return tuple(directory / name for name in ASSET_DIGESTS if matches_asset(directory / name))

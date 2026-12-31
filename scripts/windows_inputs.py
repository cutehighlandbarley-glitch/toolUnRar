"""桌面端与网页启动器共用的构建清单，不扫描用户的 dist 目录。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys

from tool_unrar import __version__
from tool_unrar.release_files import runtime_files
from tool_unrar.native_assets import ASSET_DIGESTS, verified_assets


def verify_tools(root: Path) -> None:
    manifest = root / "tool_unrar/licenses/7-Zip.sha256"
    for line in manifest.read_text(encoding="ascii").splitlines():
        expected, name = line.split("  ")
        path = root / name
        if not path.is_file() or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"发布用 7-Zip 文件缺失或校验不符，请恢复原版文件 {name}")


def inputs(root: Path, *, desktop: bool) -> dict:
    from PyInstaller.utils.hooks import (
        collect_data_files, collect_delvewheel_libs_directory, collect_submodules, copy_metadata,
    )

    verify_tools(root)
    if not os.environ.get("TOOL_UNRAR_RELEASE_TOOLS"):
        raise ValueError("请通过 scripts/build_release.py 构建，确保包含同版更新助手和分发说明")
    tools = Path(os.environ["TOOL_UNRAR_RELEASE_TOOLS"])
    data, binaries = collect_delvewheel_libs_directory("av")
    data += [(str(tools / "toolUnRar-Update.exe"), "."), (str(tools / "notices"), "notices")]
    data += copy_metadata("pillow") + copy_metadata("zxing-cpp")
    data += [(str(root / "config.example.json"), "launcher_defaults"),
             (str(root / "7zzs"), ".")]
    binaries += [(str(root / name), ".") for name in ("7z.exe", "7z.dll")]
    sources = root / "tool_unrar"
    for name, source in runtime_files(sources):
        folder = (Path("tool_unrar") / name).parent.as_posix()
        data.append((str(source), "workspace_sources/" + folder))
        if name.startswith("web/"):
            data.append((str(source), folder))
    resources = verified_assets(root / "build/native-python311-wheels")
    if resources and len(resources) != len(ASSET_DIGESTS):
        raise ValueError("原生工作台组件不完整，请先运行 python scripts/prepare_native_assets.py")
    data += [(str(path), "workspace_wheels") for path in resources]

    # 兼容在 conda 环境上建立的 venv，同时支持标准 CPython。
    dlls = ("ffi.dll", "sqlite3.dll", "tcl86t.dll", "tk86t.dll", "libexpat.dll",
            "LIBBZ2.dll", "liblzma.dll", "libcrypto-3-x64.dll", "libssl-3-x64.dll")
    for library in (Path(sys.prefix) / "Library/bin", Path(sys.base_prefix) / "Library/bin"):
        if library.is_dir():
            binaries += [(str(library / name), ".") for name in dlls if (library / name).is_file()]
            break
    imports = ["PIL.JpegImagePlugin", "PIL.PngImagePlugin", "PIL.GifImagePlugin",
               "PIL.WebPImagePlugin", "PIL.BmpImagePlugin", "zxingcpp.zxingcpp"]
    imports += collect_submodules("av")
    if desktop:
        imports += ["webview.platforms.winforms", "webview.platforms.edgechromium", "clr_loader"]
        data += collect_data_files("webview")
    return dict(
        pathex=[str(root)], datas=data, binaries=binaries, hiddenimports=imports,
        excludes=["PyQt5", "PyQt6", "PySide2", "PySide6", "cefpython3", "numpy"],
    )


def product_version(name: str):
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )

    numbers = (*map(int, __version__.split(".")), 0)
    label = "桌面版" if name.endswith("Desktop") else "网页启动器"
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3f, flags=0,
                          OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
        kids=[
            StringFileInfo([StringTable("080404B0", [
                StringStruct("FileDescription", "toolUnRar " + label),
                StringStruct("FileVersion", __version__),
                StringStruct("ProductName", "toolUnRar"),
                StringStruct("ProductVersion", __version__),
                StringStruct("OriginalFilename", name + ".exe"),
            ])]),
            VarFileInfo([VarStruct("Translation", [0x804, 1200])]),
        ],
    )

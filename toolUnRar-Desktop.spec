"""使用目录便携包避免每次启动自解压，桌面主程序不显示终端。"""

from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_delvewheel_libs_directory, collect_submodules, collect_data_files, copy_metadata


project_directory = Path(SPECPATH)
video_datas, video_binaries = collect_delvewheel_libs_directory("av")
native_wheels = [(str(wheel), "workspace_wheels") for pattern in ("*.whl", "chi_sim.traineddata", "eng.traineddata")
                 for wheel in sorted((project_directory / "build" / "native-python311-wheels").glob(pattern))]
runtime_directory = Path(sys.prefix) / "Library" / "bin"
# conda 把 expat、bz2、lzma、OpenSSL 的 DLL 放在 Library\bin，默认不在 PATH 中；
# 在这里显式列出，避免 PyInstaller 依赖分析漏收后运行时报 DLL 加载失败。
runtime_binary_names = (
    "ffi.dll",
    "sqlite3.dll",
    "tcl86t.dll",
    "tk86t.dll",
    "libexpat.dll",
    "LIBBZ2.dll",
    "liblzma.dll",
    "libcrypto-3-x64.dll",
    "libssl-3-x64.dll",
)
runtime_binaries = [
    (str(runtime_directory / name), ".")
    for name in runtime_binary_names
    if (runtime_directory / name).is_file()
]

analysis = Analysis(
    [str(project_directory / "toolUnRarDesktop.py")],
    pathex=[str(project_directory)],
    binaries=[
        (str(project_directory / "7z.exe"), "."),
        (str(project_directory / "7z.dll"), "."),
    ] + runtime_binaries + video_binaries,
    datas=[
        (str(project_directory / "tool_unrar" / "web"), "tool_unrar/web"),
        (str(project_directory / "config.example.json"), "launcher_defaults"),
        (str(project_directory / "tool_unrar" / "*.py"), "workspace_sources/tool_unrar"),
        (str(project_directory / "tool_unrar" / "web"), "workspace_sources/tool_unrar/web"),
        (str(project_directory / "tool_unrar" / "licenses"), "workspace_sources/tool_unrar/licenses"),
        # 远端缺少 7-Zip 时上传这个 Linux x64 静态版本，路径由 sys._MEIPASS 解析。
        (str(project_directory / "7zzs"), "."),
    ] + native_wheels + collect_data_files("webview") + video_datas + copy_metadata("pillow") + copy_metadata("zxing-cpp"),
    hiddenimports=[
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "clr_loader",
        "PIL.JpegImagePlugin", "PIL.PngImagePlugin", "PIL.GifImagePlugin",
        "PIL.WebPImagePlugin", "PIL.BmpImagePlugin", "zxingcpp.zxingcpp",
    ] + collect_submodules("av"),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 图片通过 Pillow 缓冲区识别，不需要数值计算库及其庞大的数学运行时。
    excludes=["PyQt5", "PyQt6", "PySide2", "PySide6", "cefpython3", "numpy"],
    noarchive=False,
    optimize=0,
)
python_archive = PYZ(analysis.pure)
executable = EXE(
    python_archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="toolUnRar-Desktop",
    icon=str(project_directory / "tool_unrar" / "web" / "app-icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    contents_directory="_desktop_runtime",
)
portable_package = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="toolUnRar-Desktop",
)

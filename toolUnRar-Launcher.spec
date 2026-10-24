from pathlib import Path
import sys

from PyInstaller.utils.hooks import copy_metadata


project_directory = Path(SPECPATH)
runtime_binary_directory = Path(sys.prefix) / "Library" / "bin"
runtime_binary_names = (
    "ffi.dll",
    "sqlite3.dll",
    "tcl86t.dll",
    "tk86t.dll",
    # conda 的 expat、bz2、lzma、OpenSSL DLL 位于 Library\bin，默认不在 PATH 中，
    # 显式列出以免单文件 EXE 漏收后在导入 pyexpat、bz2、lzma 或 ssl 时报错。
    "libexpat.dll",
    "LIBBZ2.dll",
    "liblzma.dll",
    "libcrypto-3-x64.dll",
    "libssl-3-x64.dll",
)
runtime_binaries = [
    (str(runtime_binary_directory / name), ".")
    for name in runtime_binary_names
    if (runtime_binary_directory / name).is_file()
]

analysis = Analysis(
    [str(project_directory / "toolUnRarLauncher.py")],
    pathex=[str(project_directory)],
    binaries=[
        (str(project_directory / "7z.exe"), "."),
        (str(project_directory / "7z.dll"), "."),
    ] + runtime_binaries,
    datas=[
        (str(project_directory / "tool_unrar" / "web"), "tool_unrar/web"),
        (str(project_directory / "config.json"), "launcher_defaults"),
        (str(project_directory / "passwords.txt"), "launcher_defaults"),
        (str(project_directory / "cleanup_rules.json"), "launcher_defaults"),
        # 远端缺少 7-Zip 时上传这个 Linux x64 静态版本。
        (str(project_directory / "7zzs"), "."),
    ] + copy_metadata("pillow") + copy_metadata("zxing-cpp"),
    hiddenimports=["PIL.JpegImagePlugin", "PIL.PngImagePlugin", "PIL.GifImagePlugin",
                   "PIL.WebPImagePlugin", "PIL.BmpImagePlugin", "zxingcpp.zxingcpp"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 不把图片库可选的数值计算依赖带入启动器。
    excludes=["numpy"],
    noarchive=False,
    optimize=0,
)
python_archive = PYZ(analysis.pure)

executable = EXE(
    python_archive,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="toolUnRar-Launcher",
    icon=str(project_directory / "tool_unrar" / "web" / "app-icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

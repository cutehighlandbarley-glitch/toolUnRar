"""在干净目录构建、验收和打包 Windows 便携版。绝不从用户数据目录收集发布内容。"""

from __future__ import annotations

import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.windows_inputs import verify_tools
from tool_unrar import __version__
from tool_unrar.native_assets import ASSET_DIGESTS, verified_assets
from tool_unrar.settings_file import atomic_text
from tool_unrar.release_files import NOTICES, WEB_FILES, runtime_files

BUILD = ROOT / "build"
RELEASES = BUILD / "releases" / __version__
VARIANTS = ("Desktop", "Launcher")
RUNTIME = "_desktop_runtime"
# 修改公开默认值后须先审查示例，防止把本机路径或登录信息作为默认配置发出。
DEFAULTS_HASH = "a12c3cda1b4f283205b4019185c0f4d75ccca0e90cf3e047adda4cfd48aae904"
PRIVATE_NAMES = frozenset({
    "config.json", "passwords.txt", "remote_hosts.json", "website_accounts.json", "website_credentials.json",
    "cleanup_rules.json", "netdisk_settings.json", "nas_download_key.txt", ".session_token", "desktop.instance",
    ".workbench.instance", "toolunrar-updates", "backup_settings.json", "pending_restore.json", "desktop_state.json", "desktop-check.json", "desktop_profile", ".env", "junk_files", "backups", "cleanup_reports",
})


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(data)
    return digest.hexdigest()


def check_defaults(data: bytes) -> None:
    config = json.loads(data.decode("utf-8-sig"))
    if hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest() != DEFAULTS_HASH:
        raise ValueError("默认配置与已审查的公开示例不一致，已停止打包")


def check_entry(name: str) -> str:
    path = PurePosixPath(name.replace("\\", "/"))
    if not path.parts or path.is_absolute() or ".." in path.parts or ":" in name:
        raise ValueError(f"发布包内的路径不合法，{name}")
    if (PRIVATE_NAMES.intersection(part.lower() for part in path.parts)
            or any(part.lower().startswith((".config.json", ".env.", ".toolunrar-stage-")) for part in path.parts)
            or path.name.lower().endswith((".sqlite3", ".db", ".log", ".tmp", ".sqlite3-shm", ".sqlite3-wal", ".sqlite3-journal"))):
        raise ValueError(f"发布包含有运行数据，{name}")
    return path.as_posix()


def verify_workspace(files, read) -> None:
    """不仅检查工作台版本号，还要核对每个模块、许可与两份网页资源的实际内容。"""

    required = {}
    for name, source in runtime_files(ROOT / "tool_unrar"):
        required["workspace_sources/tool_unrar/" + name] = source
        if name in WEB_FILES:
            required["tool_unrar/" + name] = source
    actual = {name for name in files if name.startswith(("workspace_sources/", "tool_unrar/web/"))}
    if actual != required.keys():
        difference = sorted(actual.symmetric_difference(required))
        raise ValueError("程序与发布清单不一致，请检查 " + "、".join(difference[:5]))
    for name, source in required.items():
        if read(name) != source.read_bytes():
            raise ValueError(f"程序文件与源码不一致，{name}")


def inspect_program(program: Path, variant: str) -> None:
    from PyInstaller.archive.readers import CArchiveReader

    binary = program / f"toolUnRar-{variant}.exe"
    archive = CArchiveReader(str(binary))
    files = {check_entry(name): name for name in archive.toc}
    for item in program.rglob("*"):
        relative = check_entry(item.relative_to(program).as_posix())
        if item.is_symlink() or item.resolve() != item.absolute():
            raise ValueError(f"构建目录内有重定向路径，{relative}")
        if item != binary and (variant != "Desktop" or PurePosixPath(relative).parts[0] != RUNTIME):
            raise ValueError(f"构建目录内有非程序文件，{relative}")
    directory = variant == "Desktop" and (program / RUNTIME).is_dir()
    if directory:
        runtime = program / RUNTIME
        files = {path.relative_to(runtime).as_posix(): path for path in runtime.rglob("*") if path.is_file()}

    def read(relative):
        if relative not in files:
            raise ValueError(f"程序缺少必备资源，{relative}")
        return files[relative].read_bytes() if directory else archive.extract(files[relative])

    check_defaults(read("launcher_defaults/config.example.json"))
    if not read("toolUnRar-Update.exe").startswith(b"MZ"):
        raise ValueError("更新助手缺失")
    for name, source in (("LICENSE.txt", "LICENSE"), ("使用说明.md", "docs/便携版使用说明.md")):
        if read("notices/" + name) != (ROOT / source).read_bytes():
            raise ValueError(f"内嵌说明与源码不一致，{name}")
    if read("notices/第三方许可/构建依赖.txt").decode("utf-8-sig").splitlines()[0] != f"toolUnRar {__version__}":
        raise ValueError("内嵌分发说明版本不正确")
    for name in ("7z.exe", "7z.dll", "7zzs"):
        if hashlib.sha256(read(name)).hexdigest() != sha256(ROOT / name):
            raise ValueError(f"内置工具与原件不一致，{name}")
    verify_workspace(files, read)
    if __version__.encode() not in read("workspace_sources/tool_unrar/__init__.py"):
        raise ValueError("远程工作台版本与本机不一致")
    expected_assets = verified_assets(BUILD / "native-python311-wheels")
    included = {key.split("/", 1)[1] for key in files if key.startswith("workspace_wheels/")}
    if included != {asset.name for asset in expected_assets}:
        raise ValueError("远程工作台离线组件清单不一致")
    for name in included:
        if hashlib.sha256(read("workspace_wheels/" + name)).hexdigest() != ASSET_DIGESTS[name]:
            raise ValueError(f"远程工作台组件损坏，{name}")


def smoke_test(program: Path, variant: str, work: Path) -> None:
    """使用外部用户常见的中文及空格路径，不借用开发环境的 Python 和 7-Zip。"""

    data = work / "独立自检 目录"
    data.mkdir()
    binary = program / f"toolUnRar-{variant}.exe"
    args = [str(binary), "--self-test"]
    if variant == "Desktop":
        args += ["--data-dir", str(data)]
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("PYTHON", "CONDA", "_PYI_", "VIRTUAL_ENV"))}
    windows = os.environ["SystemRoot"]
    env["PATH"] = os.pathsep.join([os.path.join(windows, "System32"), windows])
    result = subprocess.run(
        args, cwd=data, env=env, timeout=180, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    report = {}
    if variant == "Desktop" and (data / "desktop-check.json").is_file():
        report = json.loads((data / "desktop-check.json").read_text(encoding="utf-8"))
    if result.returncode or (variant == "Desktop" and not (report.get("passed") and report.get("extraction_test"))):
        detail = report.get("error") or (result.stdout + result.stderr).decode("utf-8", errors="replace")[-500:]
        if not detail and (data / "desktop.log").is_file():
            detail = (data / "desktop.log").read_text(encoding="utf-8")[-500:]
        raise RuntimeError(f"{variant} 自检失败，退出码 {result.returncode}。{detail}")
    print(f"{variant} 独立运行测试通过")


def write_notices(destination: Path) -> None:
    """收集明确依赖的版本与上游许可，不枚举开发环境内其他私有包。"""

    shutil.copy2(ROOT / "LICENSE", destination / "LICENSE.txt")
    shutil.copy2(ROOT / "docs/便携版使用说明.md", destination / "使用说明.md")
    notices = destination / "第三方许可"
    for name in NOTICES:
        source = ROOT / "tool_unrar" / name
        target = notices / ("Tesseract" if source.name == "tessdata-fast.txt" else "7-Zip") / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, notices / "Python.txt")
    versions = [f"toolUnRar {__version__}", f"Python {platform.python_version()}"]
    requirements = (ROOT / "requirements-windows-py312.txt").read_text(encoding="utf-8")
    for line in requirements.splitlines():
        if not line or line.startswith("#"):
            continue
        name = line.split("==")[0]
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        versions.append(f"{name} {dist.version}  https://pypi.org/project/{name}/{dist.version}/")
        for entry in dist.files or ():
            if not (entry.parts[0].endswith(".dist-info") and
                    (entry.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "COPYRIGHT"))
                     or "licenses" in entry.parts)):
                continue
            filename = check_entry(entry.as_posix())
            target = notices / name / Path(*PurePosixPath(filename).parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(entry), target)
    for asset in verified_assets(BUILD / "native-python311-wheels"):
        if asset.suffix == ".traineddata":
            versions.append(f"{asset.name}  https://github.com/tesseract-ocr/tessdata_fast")
            continue
        library, version = asset.name.split("-")[:2]
        versions.append(f"SSH 离线组件 {library} {version}  https://pypi.org/project/{library}/{version}/")
        with zipfile.ZipFile(asset) as wheel:
            for item in wheel.infolist():
                name = PurePosixPath(check_entry(item.filename))
                if (not item.is_dir() and name.parts[0].endswith(".dist-info")
                        and name.name.upper().startswith(("LICENSE", "COPYING", "NOTICE", "COPYRIGHT"))):
                    target = notices / "SSH" / library / Path(*name.parts[1:])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(wheel.read(item))
    (notices / "构建依赖.txt").write_text("\n".join(versions) + "\n", encoding="utf-8-sig")


def pack(program: Path, variant: str, work: Path) -> Path:
    name = f"toolUnRar-{__version__}-Windows-x64-{variant}"
    output = work / (name + ".zip")
    docs = work / "notices"
    docs.mkdir()
    write_notices(docs)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as package:
        for directory in (program, docs):
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    entry = check_entry(path.relative_to(directory).as_posix())
                    package.write(path, f"{name}/{entry}")
    with zipfile.ZipFile(output) as package:
        if package.testzip() or len(set(package.namelist())) != len(package.namelist()):
            raise ValueError("发布包内容校验未通过")
    RELEASES.mkdir(parents=True, exist_ok=True)
    destination = RELEASES / output.name
    os.replace(output, destination)
    atomic_text(destination.with_suffix(".zip.sha256"), f"{sha256(destination)}  {destination.name}\n")
    return destination


def install_program(program: Path, variant: str, destination: Path, backups: Path) -> None:
    """仅替换程序文件，保留既有数据。替换失败时回滚运行目录。"""

    destination.mkdir(parents=True, exist_ok=True)
    binary = f"toolUnRar-{variant}.exe"
    runtime = destination / RUNTIME
    if destination.resolve() != destination.absolute() or (destination / binary).is_symlink():
        raise ValueError("安装目录或程序文件是链接，请使用普通目录")
    old = None
    if variant == "Desktop":
        if runtime.exists():
            if runtime.resolve() != runtime.absolute() or not (runtime / "7z.exe").is_file():
                raise ValueError("旧运行目录无法识别，已保留，请使用新目录")
            backups.mkdir(parents=True, exist_ok=True)
            old = backups / ("runtime-" + uuid.uuid4().hex)
            runtime.rename(old)
        try:
            (program / RUNTIME).rename(runtime)
        except BaseException:
            if old:
                old.rename(runtime)
            raise
    try:
        os.replace(program / binary, destination / binary)
    except BaseException:
        if variant == "Desktop":
            runtime.rename(program / RUNTIME)
            if old:
                old.rename(runtime)
        raise
    if old:
        print(f"旧运行目录已保留在 {old}")


def build_helper(tools: Path) -> None:
    """在同一干净目录构建可独立等待主进程退出的更新助手。"""

    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--noupx",
         "--onefile", "--console", "--paths", str(ROOT), "--name", "toolUnRar-Update",
         "--distpath", str(tools), "--specpath", str(tools), "--workpath", str(tools / "compiler"),
         "--icon", str(ROOT / "tool_unrar/web/app-icon.ico"), str(ROOT / "scripts/windows_update_worker.py")],
        cwd=ROOT, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(tools / "cache")}, check=True,
    )
    notices = tools / "notices"
    notices.mkdir()
    write_notices(notices)


def publish_executable(binary: Path) -> None:
    RELEASES.mkdir(parents=True, exist_ok=True)
    target = RELEASES / binary.name
    with tempfile.TemporaryDirectory(dir=RELEASES) as folder:
        temporary = Path(folder) / binary.name
        shutil.copy2(binary, temporary)
        if sha256(temporary) != sha256(binary):
            raise ValueError("单文件版复制校验失败")
        os.replace(temporary, target)
    atomic_text(target.with_suffix(".exe.sha256"), f"{sha256(target)}  {target.name}\n")
    print("独立 EXE 已生成 ", target)


def build(variant: str, install: bool, tools: Path) -> None:
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="package-", dir=BUILD) as temporary:
        work = Path(temporary).resolve()
        program = work / "program"
        subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
             "--distpath", str(program), "--workpath", str(work / "compiler"),
             str(ROOT / f"toolUnRar-{variant}.spec")],
            cwd=ROOT, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache"),
                           "TOOL_UNRAR_RELEASE_TOOLS": str(tools)}, check=True,
        )
        if variant == "Desktop":
            program /= "toolUnRar-Desktop"
        inspect_program(program, variant)
        smoke_test(program, variant, work)
        inspect_program(program, variant)
        if variant == "Desktop":
            standalone = work / "single"
            standalone.mkdir()
            exe = (program.parent / "toolUnRar-Desktop-Single.exe").rename(standalone / "toolUnRar-Desktop.exe")
            inspect_program(standalone, variant)
            smoke_test(standalone, variant, standalone)
            publish_executable(exe)
        else:
            publish_executable(program / "toolUnRar-Launcher.exe")
        result = pack(program, variant, work)
        print(f"发布包已生成  {result}")
        if install:
            install_program(program, variant, ROOT / "dist", BUILD / "previous-runtime")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=(*VARIANTS, "all"), default="all", help="选择桌面端、网页端或两者")
    parser.add_argument("--install", action="store_true", help="成功打包后更新项目内 dist 的程序文件")
    parser.add_argument("--with-native", action="store_true", help="下载并校验 Linux x64 Python 3.11 离线组件")
    args = parser.parse_args()
    if os.name != "nt" or platform.machine().lower() not in {"amd64", "x86_64"} or sys.maxsize <= 2**32:
        parser.error("Windows 便携包需要在 Windows x64 和 64 位 Python 上构建")
    verify_tools(ROOT)
    check_defaults((ROOT / "config.example.json").read_bytes())
    if args.with_native:
        from scripts.prepare_native_assets import prepare
        prepare(BUILD / "native-python311-wheels")
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="update-tools-", dir=BUILD) as temporary:
        tools = Path(temporary).resolve()
        build_helper(tools)
        for variant in VARIANTS if args.target == "all" else (args.target,):
            build(variant, args.install, tools)


if __name__ == "__main__":
    main()

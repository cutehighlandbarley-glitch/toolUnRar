"""从已提交源码和验收过的本地镜像生成源码包、NAS 离线包及统一校验清单。"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_release import RELEASES, ROOT, check_defaults, check_entry, inspect_program, sha256
from tool_unrar import __version__
from tool_unrar.github_releases import EXECUTABLES, MAX_PACKAGE_SIZE, PACKAGES, package_name
from tool_unrar.release_files import RUNTIME_FILES
from tool_unrar.settings_file import atomic_text


TAG = f"v{__version__}"
IMAGE = f"toolunrar-fnos:{__version__}"
TAR_NAME = f"toolunrar-fnos-{__version__}-linux-amd64.tar"
SOURCE = package_name(__version__, "source")
NAS = package_name(__version__, "NAS-linux-amd64")
FILES = tuple(package_name(__version__, variant) for variant in (*PACKAGES, *EXECUTABLES))
SUMS = "SHA256SUMS.txt"


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf-8").strip()


def revision() -> str:
    if git("status", "--porcelain"):
        raise ValueError("请先审查并提交工作区变更，再准备正式发行包")
    return git("rev-parse", "HEAD")


def stream_hash(stream) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def check_archive(archive: zipfile.ZipFile, name: str) -> set[str]:
    """只接受规范的单层根目录，拒绝重复文件、链接、使用中的配置和临时数据。"""

    root = Path(name).stem + "/"
    result = set()
    seen = set()
    for item in archive.infolist():
        path = item.filename
        if (not path.startswith(root) or "\\" in path or path.casefold() in seen
                or stat.S_ISLNK(item.external_attr >> 16)):
            raise ValueError(f"发布包存在异常路径，{path}")
        seen.add(path.casefold())
        if path == root:
            continue
        relative = path[len(root):].rstrip("/")
        if not ((name == SOURCE and relative == "deploy/fnos/.env.example")
                or (name == NAS and relative == ".env.example")):
            if check_entry(relative) != relative:
                raise ValueError(f"发布包路径未规范化，{path}")
        if not item.is_dir():
            result.add(relative)
    if not result or archive.testzip():
        raise ValueError(f"压缩包内容不完整，{name}")
    return result


def make_source(output: Path, commit: str) -> None:
    prefix = output.stem + "/"
    git("archive", "--format=zip", "--prefix=" + prefix, "-o", str(output), commit)
    with zipfile.ZipFile(output) as archive:
        files = check_archive(archive, SOURCE)
        expected = set(git("ls-files", "-z").split("\0")) - {"", ".idea/.gitignore", "AGENTS.md", "UnRAR.exe"}
        if files != expected or archive.comment.decode() != commit:
            raise ValueError("源码清单与提交不一致，请核对导出规则")
        check_defaults(archive.read(prefix + "config.example.json"))
        for name in ("7zz", "7zzs"):
            if not archive.getinfo(prefix + name).external_attr >> 16 & 0o111:
                raise ValueError(f"源码包内 {name} 缺少执行权限")


def verify_image(path: Path, identity: str) -> None:
    """复核导出的镜像元数据和所有层，不在宿主机解包镜像文件系统。"""

    with tarfile.open(path) as archive:
        manifest = json.load(archive.extractfile("manifest.json"))
        if len(manifest) != 1 or manifest[0]["RepoTags"] != [IMAGE]:
            raise ValueError("离线镜像标签与当前程序版本不一致")
        config = archive.extractfile(manifest[0]["Config"]).read()
        if "sha256:" + hashlib.sha256(config).hexdigest() != identity:
            raise ValueError("导出镜像与已验收镜像标识不一致")
        metadata = json.loads(config)
        if metadata["os"] != "linux" or metadata["architecture"] != "amd64":
            raise ValueError("NAS 离线包要求 Linux x86-64 镜像")
        layers = manifest[0]["Layers"]
        hashes = metadata["rootfs"]["diff_ids"]
        if not layers or len(hashes) != len(layers):
            raise ValueError("镜像层清单不完整")
        for layer, expected in zip(layers, hashes):
            with archive.extractfile(layer) as stream:
                source = gzip.GzipFile(fileobj=stream) if stream.peek(2)[:2] == b"\x1f\x8b" else stream
                if "sha256:" + stream_hash(source) != expected:
                    raise ValueError("离线镜像层校验失败")


def export_image(destination: Path) -> str:
    identity = subprocess.check_output(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"],
                                       text=True).strip()
    # 以镜像标识锁定核对对象。检查容器只读、断网，不挂载任何用户目录。
    code = (
        'import json,hashlib,pathlib; print(json.dumps({str(p): hashlib.sha256(p.read_bytes()).hexdigest() '
        'for p in pathlib.Path("tool_unrar").rglob("*") if p.is_file()}))'
    )
    files = json.loads(subprocess.check_output([
        "docker", "run", "--rm", "--network", "none", "--read-only", "--entrypoint", "python", identity, "-c", code,
    ]))
    expected = {"tool_unrar/" + name: sha256(ROOT / "tool_unrar" / name) for name in RUNTIME_FILES}
    if files != expected:
        raise ValueError("镜像程序与当前源码不一致，请重新构建并验收")
    subprocess.run(["docker", "image", "save", "--output", str(destination), IMAGE], check=True)
    verify_image(destination, identity)
    return identity


def offline_files(identity: str) -> dict[str, bytes]:
    deploy = ROOT / "deploy/fnos"
    compose = (deploy / "compose.yaml").read_text(encoding="utf-8")
    compose = compose[:compose.index("    build:")] + compose[compose.index("    user:"):]
    example = (deploy / ".env.example").read_text(encoding="utf-8")
    example, count = re.subn(r"^(DATA_DIR|DOWNLOADS_DIR|OUTPUT_DIR|JUNK_DIR|DOWNLOAD_SOURCE_PREFIX)=.*",
                             r"\1=", example, flags=re.MULTILINE)
    if count != 5 or "/vol" in example or "build:" in compose or f"image: {IMAGE}\n" not in compose:
        raise ValueError("请核对离线包的目录模板和镜像版本")
    readme = (deploy / "离线包说明.md").read_text(encoding="utf-8")
    readme = readme.replace("@VERSION@", __version__).replace("@IMAGE_ID@", identity.removeprefix("sha256:"))
    return {"compose.yaml": compose.encode(), ".env.example": example.encode(),
            "先读我.md": readme.encode(), "LICENSE.txt": (ROOT / "LICENSE").read_bytes()}


def make_nas(output: Path, source: Path) -> None:
    image = output.parent / TAR_NAME
    entries = offline_files(export_image(image))
    prefix = output.stem + "/"
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
        for path in (image, source):
            archive.write(path, prefix + path.name)
        for name, payload in entries.items():
            archive.writestr(prefix + name, payload)
    with zipfile.ZipFile(output) as archive:
        if check_archive(archive, NAS) != set(entries) | {SOURCE, TAR_NAME}:
            raise ValueError("NAS 离线包清单不一致")
        for path in (image, source):
            with archive.open(prefix + path.name) as stream:
                if stream_hash(stream) != sha256(path):
                    raise ValueError(f"NAS 包内文件校验不通过，{path.name}")


def checksums(directory: Path) -> str:
    lines = []
    for name in FILES:
        path = directory / name
        if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= MAX_PACKAGE_SIZE:
            raise ValueError(f"发布文件不存在或大小不符合要求，{name}")
        line = f"{sha256(path)}  {name}\n"
        if path.with_name(name + ".sha256").read_text(encoding="utf-8") != line:
            raise ValueError(f"发布包与构建摘要不一致，{name}")
        lines.append(line)
    return "".join(lines)


def verify_windows(path: Path) -> None:
    """复查最终 EXE 及 ZIP 内的程序和版本，避免同名旧包混入新版本。"""

    if path.name in EXECUTABLES.values():
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            shutil.copy2(path, Path(work) / path.name)
            inspect_program(Path(work), "Desktop" if "Desktop" in path.name else "Launcher")
        return

    with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory(dir=path.parent) as work:
        files = check_archive(archive, path.name)
        variant = path.stem.split("-")[-1]
        binary = f"toolUnRar-{variant}.exe"
        required = {binary, "使用说明.md", "LICENSE.txt", "第三方许可/构建依赖.txt"}
        if not required <= files:
            raise ValueError(f"缺少程序或分发说明，{path.name}")
        for relative in files:
            if relative in {"使用说明.md", "LICENSE.txt"} or relative.startswith("第三方许可/"):
                continue
            archive.extract(f"{path.stem}/{relative}", work)
        inspect_program(Path(work) / path.stem, variant)


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    commit = revision()
    for name in FILES:
        if "Windows" in name or name in EXECUTABLES.values():
            verify_windows(RELEASES / name)
    with tempfile.TemporaryDirectory(dir=RELEASES) as folder:
        source = Path(folder) / SOURCE
        nas = Path(folder) / NAS
        make_source(source, commit)
        make_nas(nas, source)
        if revision() != commit:
            raise ValueError("准备期间源码发生变化，请重新开始")
        for path in (source, nas):
            final = path.replace(RELEASES / path.name)
            atomic_text(final.with_suffix(".zip.sha256"), f"{sha256(final)}  {final.name}\n")
    atomic_text(RELEASES / SUMS, checksums(RELEASES))
    print(f"已生成 {TAG} 的 {len(FILES)} 个发行文件校验清单，提交 {commit}，目录 {RELEASES}")


if __name__ == "__main__":
    main()

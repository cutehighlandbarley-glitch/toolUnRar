"""手动发布 GitHub 正式版。默认只核验本地文件，草稿与公开发布分别显式执行。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_release import ROOT, RELEASES, sha256
from scripts.package_release import NAS, SOURCE, SUMS, TAG, checksums, git, revision, stream_hash
from tool_unrar import __version__
from tool_unrar.github_releases import REPOSITORY, version_key


@dataclass(frozen=True)
class Asset:
    size: int
    digest: str


def local_assets(directory: Path, commit: str) -> dict[str, Asset]:
    """只允许上传两个单文件程序、四个压缩包和校验清单。目录里即使有其他文件也不会纳入。"""

    listing = checksums(directory)
    manifest = directory / SUMS
    if manifest.is_symlink() or manifest.read_bytes() != listing.encode("ascii"):
        raise ValueError("发布清单与当前文件不一致，请重新打包")
    assets = {}
    for line in listing.splitlines():
        digest, name = line.split("  ")
        assets[name] = Asset((directory / name).stat().st_size, "sha256:" + digest)
    assets[SUMS] = Asset(manifest.stat().st_size, "sha256:" + sha256(manifest))
    with zipfile.ZipFile(directory / SOURCE) as source:
        if source.comment != commit.encode("ascii"):
            raise ValueError("源码包对应的提交已变化，请重新打包")
    with zipfile.ZipFile(directory / NAS) as package:
        with package.open(Path(NAS).stem + "/" + SOURCE) as nested:
            if "sha256:" + stream_hash(nested) != assets[SOURCE].digest:
                raise ValueError("NAS 包中的源码版本与发布清单不一致")
    return assets


def notes() -> str:
    section = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split("\n## ", 2)
    if len(section) < 2 or not section[1].startswith(__version__ + "\n"):
        raise ValueError("请在变更记录顶部填写本版更新内容")
    changes = section[1].partition("\n")[2].strip()
    if not changes:
        raise ValueError("本版更新说明不能为空")
    return f"""## 本次更新

{changes}

## 选择一个下载包

- [Windows 桌面版 EXE](https://github.com/{REPOSITORY}/releases/download/{TAG}/toolUnRar-Desktop.exe) · 双击打开独立窗口，需要 WebView2。
- [Windows 网页启动器 EXE](https://github.com/{REPOSITORY}/releases/download/{TAG}/toolUnRar-Launcher.exe) · 双击在默认浏览器中使用。
- 两个 EXE 均为 Windows x64 单文件版，只需下载一个。需要启动更快的桌面版可选 Desktop.zip，完整解压并保留 _desktop_runtime 目录。请将不同版本放在各自的文件夹中。
- 飞牛等 Linux x86-64 NAS · 选择 NAS-linux-amd64，按「先读我.md」导入离线镜像。
- Python 3.10 及以上 · 选择文件名以 -source.zip 结尾的项目源码包，参阅 README.md。

默认完整解压成功后会删除源包。首次试用建议关闭「成功后删除源包」，先点「仅扫描预览」。

从 5.29.0 起，Windows 用户可在工作台点击版本号，选择「检查更新」「下载并校验」「安装并重启」。5.28.0 可下载 ZIP 后手动替换程序，更旧版本请从这里下载。升级前请备份配置和数据库。Windows 程序未签名，下载后可对照 SHA256SUMS.txt 校验完整性。
"""


def gh(*args: str, body: str | None = None) -> str:
    data = None if body is None else body.encode("utf-8")
    result = subprocess.run(["gh", *args], input=data, stdout=subprocess.PIPE, check=True, cwd=ROOT)
    return result.stdout.decode("utf-8").strip()


def api(route: str, *args: str) -> dict | list:
    return json.loads(gh("api", "--hostname", "github.com", f"repos/{REPOSITORY}/{route}", *args))


def find_draft(commit: str) -> dict | None:
    remote = api("commits/master")
    if remote["sha"] != commit:
        raise ValueError("本地提交与 GitHub master 不一致，请先同步主干")
    if git("ls-remote", "origin", f"refs/tags/{TAG}"):
        raise ValueError("此标签已存在，请使用新版本号，不覆盖已发行版本")
    # 最新正式版之外仍检查其他草稿，防止误用同名草稿。
    draft = None
    for item in api("releases?per_page=100"):
        if item["tag_name"] == TAG:
            if not item["draft"] or draft is not None:
                raise ValueError("该版本已经发布或存在重复草稿")
            draft = item
        if not item["draft"] and not item["prerelease"]:
            if version_key(item["tag_name"].removeprefix("v")) >= version_key(__version__):
                raise ValueError("正式版版本号必须递增")
    return draft


def missing_assets(draft: dict, commit: str, expected: dict[str, Asset]) -> list[str]:
    """只允许续传同一提交中缺少的文件，任何不一致都保留现场。"""

    if (draft.get("draft") is not True or draft.get("prerelease") is not False
            or draft.get("tag_name") != TAG or draft.get("target_commitish") != commit
            or not isinstance(draft.get("assets"), list)):
        raise ValueError("草稿版本、目标提交或状态不一致，未继续")
    missing = dict(expected)
    for item in draft["assets"]:
        name = item["name"]
        if (name not in missing or item["state"] != "uploaded"
                or Asset(item["size"], item.get("digest", "")) != missing.pop(name)):
            raise ValueError(f"草稿包含异常文件或摘要不一致，请先核对 {name}")
    return list(missing)


def publish(commit: str, assets: dict[str, Asset], *, upload: bool) -> None:
    repo = "github.com/" + REPOSITORY
    draft = find_draft(commit)
    if draft is None and upload:
        gh("release", "create", TAG, "--repo", repo, "--draft", "--target", commit,
           "--title", f"toolUnRar {TAG}", "--notes-file", "-", body=notes())
        draft = find_draft(commit)
    if draft is None:
        raise ValueError("未找到对应草稿，请先使用 --draft")
    route = f"releases/{int(draft['id'])}"
    if upload:
        for name in missing_assets(draft, commit, assets):
            print(f"正在上传 {name}", flush=True)
            gh("release", "upload", TAG, str(RELEASES / name), "--repo", repo)
    current = api(route)
    if missing_assets(current, commit, assets):
        raise ValueError("草稿中缺少文件，请用 --draft 续传")
    if upload:
        print(f"草稿文件与摘要全部通过，请核对说明后执行 --publish\n{current['html_url']}")
        return
    if not (current.get("body") or "").strip() or revision() != commit:
        raise ValueError("缺少发行说明或工作区已变化，暂不发布")
    result = api(route, "--method", "PATCH", "-F", "draft=false", "-f", "make_latest=true")
    if result["draft"] or result["prerelease"] or result["tag_name"] != TAG:
        raise ValueError("请检查远端实际发布状态")
    print("正式版已发布", result["html_url"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--draft", action="store_true", help="创建或继续补齐本版草稿，保留已上传文件")
    action.add_argument("--publish", action="store_true", help="将已核对的完整草稿发布为最新正式版")
    args = parser.parse_args()
    commit = revision()
    assets = local_assets(RELEASES, commit)
    print(f"本地 {TAG} 验收通过，共 {len(assets)} 个文件，提交 {commit}", flush=True)
    if args.draft or args.publish:
        publish(commit, assets, upload=args.draft)


if __name__ == "__main__":
    main()

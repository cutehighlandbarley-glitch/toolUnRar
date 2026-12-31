"""按固定摘要准备飞牛原生工作台的离线组件。用户运行软件时不需要联网下载。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tool_unrar.native_assets import ASSET_DIGESTS, matches_asset


DESTINATION = ROOT / "build" / "native-python311-wheels"


def download_url(name: str) -> str:
    if name.endswith(".traineddata"):
        return "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/" + name
    library, version, *_ = name.split("-")
    with urllib.request.urlopen(f"https://pypi.org/pypi/{library}/{version}/json", timeout=30) as response:
        files = json.load(response)["urls"]
    for item in files:
        if (item["filename"] == name and not item.get("yanked")
                and item["digests"]["sha256"] == ASSET_DIGESTS[name]
                and item["url"].startswith("https://files.pythonhosted.org/")):
            return item["url"]
    raise ValueError(f"发布源不再提供已核验的 {name}")


def prepare(directory: Path, *, check_only: bool = False) -> None:
    for name in ASSET_DIGESTS:
        target = directory / name
        if not matches_asset(target):
            if check_only:
                raise ValueError(f"离线组件缺失或摘要不符，{name}")
            if target.is_symlink() or target.exists():
                raise ValueError(f"现有文件校验失败，已保留，请先检查 {target}")
            directory.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=directory) as staging:
                pending = Path(staging) / name
                with urllib.request.urlopen(download_url(name), timeout=90) as source, pending.open("xb") as output:
                    for block in iter(lambda: source.read(1024 * 1024), b""):
                        output.write(block)
                        if output.tell() > 64 * 1024 * 1024:
                            raise ValueError(f"组件超过大小上限，{name}")
                if not matches_asset(pending):
                    raise ValueError(f"下载校验失败，{name}")
                os.replace(pending, target)
        print(f"校验通过  {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只验证已有资源，不联网")
    options = parser.parse_args()
    prepare(DESTINATION, check_only=options.check)

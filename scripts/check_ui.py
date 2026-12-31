"""统一运行隔离网页交互测试，使用当前 Python 环境、Node.js 和 Playwright。"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tool_unrar import __version__
from tool_unrar.process_utils import background_process_options


def run_environment() -> dict[str, str]:
    """子测试通过 python 启动临时服务，优先使用当前虚拟环境。"""

    env = dict(os.environ, PYTHONUTF8="1", PYTHONNOUSERSITE="1", TOOL_UNRAR_NO_UPDATE_CHECK="1")
    env["PATH"] = os.pathsep.join((str(Path(sys.executable).parent), env.get("PATH", "")))
    modules = ROOT / "build/ui-deps/node_modules"
    if modules.is_dir():
        env["NODE_PATH"] = os.pathsep.join(filter(None, (str(modules), env.get("NODE_PATH"))))
    return env


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="要运行的检查名，例如 archive_preview，留空时运行全部")
    parser.add_argument("--list", action="store_true", help="列出检查名后退出")
    parser.add_argument("--timeout", type=int, default=180, help="每个检查允许的秒数")
    args = parser.parse_args()
    checks = {file.stem[6:]: file for file in sorted((ROOT / "tests").glob("check_*.cjs"))}
    if not checks:
        parser.error("找不到网页交互测试，请检查源码目录是否完整")
    if args.list:
        print("\n".join(checks))
        return 0
    names = list(dict.fromkeys(args.names)) or list(checks)
    unknown = [name for name in names if name not in checks]
    if unknown:
        parser.error("找不到检查项 " + "、".join(unknown) + "，可用 --list 查看有效名称")
    if args.timeout < 1:
        parser.error("超时秒数必须大于零")
    env = run_environment()
    node = shutil.which("node", path=env["PATH"])
    if not node or not shutil.which("python", path=env["PATH"]):
        parser.error("需要可以执行 node 和 python 的环境，请先安装 Node.js 并启用 Python 虚拟环境")
    probe = subprocess.run(
        [node, "-e", "const p = require('playwright'); require('node:fs').accessSync(p.chromium.executablePath())"],
        cwd=ROOT, env=env, capture_output=True, timeout=30, **background_process_options(),
    )
    if probe.returncode:
        parser.error("未找到 Playwright 或 Chromium，请按测试说明安装网页检查依赖")

    output = ROOT / "build/ui-check" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output.mkdir(parents=True)
    results = []
    print(f"本轮网页检查记录位于 {output}", flush=True)
    for index, name in enumerate(names, 1):
        began = time.monotonic()
        log = output / (name + ".log")
        with log.open("wb") as stream:
            try:
                job = subprocess.run(
                    [node, str(checks[name])], cwd=ROOT, env=env, timeout=args.timeout,
                    stdout=stream, stderr=subprocess.STDOUT, **background_process_options(),
                )
                status = "通过" if job.returncode == 0 else "失败"
            except subprocess.TimeoutExpired:
                status = "超时"
        elapsed = round(time.monotonic() - began, 2)
        results.append({"name": name, "status": status, "seconds": elapsed})
        print(f"[{index}/{len(names)}] {name}　{status}，用时 {elapsed} 秒", flush=True)
        if status != "通过":
            print(log.read_text(encoding="utf-8", errors="replace")[-1200:], file=sys.stderr)
        report = {"version": __version__, "expected": len(names), "results": results}
        (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    failures = [item["name"] for item in results if item["status"] != "通过"]
    if failures:
        print("未通过的检查包括 " + "、".join(failures), file=sys.stderr)
        return 1
    print(f"全部 {len(names)} 项网页检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())

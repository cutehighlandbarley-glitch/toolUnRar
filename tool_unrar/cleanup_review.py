"""在本机或飞牛工作台分批复核下载目录，数据目录沿用现有配置。"""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from pathlib import Path

from .cleanup import CleanupError, CleanupRuleStore
from .cleanup_index import checked_directory, index_files
from .junk_library import JunkLibrary
from .review_analysis import analyze_index
from .review_groups import group_candidates
from .review_reports import export_signatures, isolate, purge, read_signatures, verify_receipts
from .settings_file import SettingsFile


def parse_ids(text: str) -> set[int]:
    """支持逗号分隔的编号和闭区间，拒绝空值或倒序范围。"""
    result = set()
    for part in text.replace("，", ",").split(","):
        first, _, last = part.partition("-")
        if not first.isdecimal() or not (last or part).isdecimal():
            raise ValueError("编号请输入正整数或连续范围")
        start, end = int(first), int(last or first)
        if not 1 <= start <= end or len(result) + end - start + 1 > 100000:
            raise ValueError("编号范围有误或超过十万项")
        result.update(range(start, end + 1))
    return result


def build_parser():
    parser = argparse.ArgumentParser(prog="toolUnRar.py --cleanup-review",
                                     description="盘点目录、生成复核清单、隔离选中项或按回执删除隔离副本")
    parser.add_argument("--data-dir", type=Path, required=True, help="已有的工具数据目录")
    commands = parser.add_subparsers(dest="action", required=True)
    signatures = commands.add_parser("signatures", help="跨设备复用已核实的文件特征，不传文件或路径")
    signatures.add_argument("--report", type=Path, action="append", required=True, help="隔离回执，可重复")
    signatures.add_argument("--output", type=Path, required=True, help="新建特征表")
    inventory = commands.add_parser("index", help="只读盘点，创建新索引")
    inventory.add_argument("--exclude", type=Path, action="append", default=[], help="排除目录，可重复")
    inventory.add_argument("--resume", action="store_true", help="从同一份未完成索引的最近保存位置继续")
    scan = commands.add_parser("scan", help="按历史内容、附带文件及媒体线索导出复核清单")
    for command in (inventory, scan):
        command.add_argument("--root", type=Path, required=True, help="扫描目录")
        command.add_argument("--index", type=Path, required=True, help="索引文件路径")
    scan.add_argument("--history", type=Path, action="append", default=[], help="已核实的清理回执，可重复")
    scan.add_argument("--signatures", type=Path, action="append", default=[], help="已核实的特征表，可重复")
    scan.add_argument("--media-only", action="store_true", help="仅按批次查媒体，不再检查其他文件")
    scan.add_argument("--media-limit", type=int, default=0, help="每类媒体的复核数量，0 跳过，-1 不限")
    scan.add_argument("--offset", type=int, default=0, help="每类媒体跳过前几项")
    group = commands.add_parser("group", help="将复核清单按依据分组并重新编号，不移动文件")
    group.add_argument("--root", type=Path, required=True, help="原扫描目录")
    group.add_argument("--report", type=Path, required=True, help="待复核清单")
    group.add_argument("--done", type=Path, action="append", default=[], help="跳过本轮已处理的回执路径，可重复")
    group.add_argument("--offset", type=int, default=0, help="跳过前几行数据")
    group.add_argument("--limit", type=int, default=0, help="最多检查多少行，默认不限")
    group.add_argument("--output", type=Path, required=True, help="新建分组清单")
    verify = commands.add_parser("verify", help="逐项核对原位置和隔离副本，可合并回执")
    verify.add_argument("--root", type=Path, required=True, action="append", help="原扫描目录，可重复")
    verify.add_argument("--report", type=Path, required=True, action="append", help="本轮隔离回执，可重复")
    verify.add_argument("--output", type=Path, help="核对成功后新建汇总回执")
    organize = commands.add_parser("organize", help="按自定义分类清单整组归位，保留合集内部结构")
    organize.add_argument("--root", type=Path, required=True, help="来源和目标共同的根目录")
    organize.add_argument("--report", type=Path, required=True, help="分类清单，执行时改用预览清单")
    organize.add_argument("--output", type=Path, required=True, help="新建预览清单或执行回执")
    organize.add_argument("--execute", action="store_true", help="按预览清单执行同盘无覆盖移动")
    organize.add_argument("--collapse-same", action="store_true", help="允许收缩清单中只有一个同名子目录的外层")
    move = commands.add_parser("isolate", help="按复核编号隔离，保留原目录")
    move.add_argument("--root", type=Path, required=True, action="append", help="允许处理的目录，可重复")
    move.add_argument("--report", type=Path, required=True, help="待复核清单")
    move.add_argument("--ids", required=True, help="选择编号，例如 1,3-5")
    remove = commands.add_parser("purge", help="永久删除清理回执中内容一致的隔离副本")
    remove.add_argument("--report", type=Path, required=True, action="append", help="隔离回执，可重复")
    for command in (scan, move, remove):
        command.add_argument("--output", type=Path, required=command is scan, help="新建结果清单，执行时必填")
    for command in (move, remove):
        command.add_argument("--execute", action="store_true", help="执行操作，默认仅预览数量和大小")
    return parser


def run(args):
    data = checked_directory(args.data_dir)
    if args.action == "signatures":
        return export_signatures(args.report, args.output)
    config = SettingsFile(data / "config.json")
    library = JunkLibrary(data / "junk_library.sqlite3", data / "junk_files", config.section("junk"))
    if args.action == "index":
        blocked = library.managed_paths() + library.get_cleanup_disabled_paths()
        excluded = tuple(p.resolve() for p in args.exclude)
        return index_files(args.root, args.index, (*blocked, *excluded), lambda s: print(s, flush=True),
                           resume=args.resume)
    if args.action == "scan":
        rules = CleanupRuleStore(config.section("cleanup")).load()
        return analyze_index(library, args.index, args.root, args.output, rules.download, args.history,
                             args.media_limit, args.offset, lambda s: print(s, flush=True),
                             read_signatures(args.signatures), media_only=args.media_only)
    if args.action == "group":
        return group_candidates(library, args.root, args.report, args.output, args.done, args.offset, args.limit,
                                lambda s: print(s, flush=True))
    if args.action == "verify":
        return verify_receipts(library, args.root, args.report, args.output, lambda s: print(s, flush=True))
    if args.action == "organize":
        from .organize import organize
        return organize(library, config, args.root, args.report, args.output, args.execute,
                        lambda s: print(s, flush=True), collapse_same=args.collapse_same)
    if args.execute and not args.output:
        raise ValueError("执行操作需要指定新的回执路径")
    output = args.output if args.execute else None
    if args.action == "isolate":
        return isolate(library, args.root, args.report, parse_ids(args.ids), output)
    return purge(library, args.report, output)


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        result = run(args)
    except (OSError, ValueError, TypeError, CleanupError, sqlite3.Error, csv.Error) as exc:
        print(f"处理未完成，{exc}", file=sys.stderr)
        return 2
    print("，".join(f"{key} {value}" for key, value in result.items()))
    return int(bool(result.get("失败")))


if __name__ == "__main__":
    raise SystemExit(main())

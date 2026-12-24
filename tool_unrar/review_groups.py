"""对已扫描的清单进行只读分组，保留需要人工判断的项目。"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from itertools import islice
from pathlib import Path

from .cleanup_index import checked_directory, checked_path
from .download_junk import (
    PROTECTED_DOCUMENT, STRONG_PROMOTIONAL_BODY, DownloadFile, DownloadJunkAnalyzer,
    decode_wrapped_html, folded, identity,
)
from .review_reports import CANDIDATE, RECEIPT, read_rows, report_writer

USEFUL = re.compile(
    r"密码|密碼|提取[碼码]|解压|解壓|教程|校验|教学|授权|密钥|许可证|收据|账单|备份|网盘|"
    r"magnet:|ed2k:|pan\.baidu|aliyundrive|alipan\.com|pan\.quark|drive\.google|github\.com|"
    r"[a-z0-9]\.lanzou|passwo?r?d|licen[cs]e|readme|localhost|127\.0\.0\.1|192\.168\.|https?://10\.", re.I
)
AD_NAME = re.compile(
    r"送礼|推广|发布|导航|充值|网址|最新.{0,12}地址|永久.{0,12}地址|扫码|直播|防失联|广告|游戏|"
    r"博彩|福利|防迷路|会员|首页|资源更新|邀请码|礼包|视频下载|更多资源|看片|更多视频"
)
GROUPS = ("已确认特征", "网址发布器", "跨目录重复推广", "正文宣传", "明确推广名称",
          "正文含推广词", "其他网址", "可能含有用信息", "其他安装包", "待人工复核", "无法核实")


def _classify(item, row):
    """重复仅用于已命中链接规则的文档。保护信号优先，遇到不可读的内容不推断。"""
    rule = row["规则"]
    path = item.path
    name = folded(path.stem)
    if rule == "known" and re.fullmatch("[a-f0-9]{64}", row["SHA-256"]):
        return "已确认特征", None
    if rule == "bundled_program":
        if path.suffix.casefold() == ".apk" and re.search("网址发布器|地址发布器|福利.*发布器", name):
            return "网址发布器", None
        return "其他安装包", None
    if rule not in {"website_shortcut", "promotional_link"}:
        return "待人工复核", None
    text = DownloadJunkAnalyzer._text(item)
    if not text:
        return "无法核实", None
    if path.suffix.casefold() in {".htm", ".html"}:
        text = decode_wrapped_html(text)[0]
    text = folded(text)
    if not text.strip() or PROTECTED_DOCUMENT.search(name) or USEFUL.search(name + "\n" + text):
        return "可能含有用信息", None
    if rule == "promotional_link" and STRONG_PROMOTIONAL_BODY.search(text):
        group = "正文宣传"
    elif AD_NAME.search(name):
        group = "明确推广名称"
    elif rule == "promotional_link" and AD_NAME.search(text):
        group = "正文含推广词"
    else:
        group = "其他网址"
    return group, hashlib.sha256(text.encode()).digest()


def group_candidates(library, root, report, output, receipts=(), offset=0, limit=0, notify=print):
    """复用标准清单格式，按组重新编号。偏移与上限按输入行数计算。"""
    root = checked_directory(root)
    if offset < 0 or limit < 0:
        raise ValueError("分组的起始偏移和数量不能为负数")
    blocked = library.managed_paths() + library.get_cleanup_disabled_paths()
    done = {Path(r["原位置"]) for receipt in receipts for r in read_rows(receipt, RECEIPT)}
    groups = {name: [] for name in GROUPS}
    seen = set()
    copies = defaultdict(set)
    checked = []
    count = skipped = 0
    rows = islice(read_rows(report, CANDIDATE), offset, offset + limit if limit else None)
    for count, row in enumerate(rows, 1):
        path = Path(row["文件路径"])
        if root not in path.parents or ".." in path.parts or path in seen:
            raise ValueError("清单中存在越界或重复路径")
        seen.add(path)
        if path in done or any(p == path or p in path.parents for p in blocked):
            skipped += 1
            continue
        item = DownloadFile(root, path, tuple(json.loads(row["文件指纹"])))
        try:
            if identity(checked_path(path)) != item.fingerprint or item.size != int(row["大小（字节）"]):
                raise ValueError("文件已变化")
            group, digest = _classify(item, row)
        except (OSError, ValueError):
            group, digest = "无法核实", None
        if digest:
            copies[digest].add(path.parent)
        checked.append((row, group, digest))
        if count % 500 == 0:
            notify(f"已分组检查 {count} 项")
    for row, group, digest in checked:
        if digest and len(copies[digest]) >= 3:
            group = "跨目录重复推广"
        groups[group].append(row)
    stats = {"输入": count, "已跳过": skipped, "输出": len(checked)}
    with report_writer(output, CANDIDATE) as append:
        number = 0
        for group, items in groups.items():
            if not items:
                continue
            stats[group] = f"{len(items)} 项（编号 {number + 1}–{number + len(items)}）"
            for row in items:
                number += 1
                row["判定依据"] = f"【{group}】" + row["判定依据"]
                row["编号"] = number
                append(*(row[key] for key in CANDIDATE))
    return stats

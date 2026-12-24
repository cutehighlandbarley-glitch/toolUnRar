"""只读分析下载目录中的附带文件，为人工预览提供可解释的候选依据。"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import plistlib
import re
import stat
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple
from xml.parsers.expat import ExpatError

from .download_text import decode_wrapped_html, extract_download_links
from .progress import report_progress, report_bytes, report_candidate

MIB = 1024 * 1024
MAX_OBSERVED_FILES = 100000
SAMPLE_BLOCK_BYTES = 16 * 1024
MAX_TEXT_BYTES = 128 * 1024
VIDEO_EXTENSIONS = frozenset(".mp4 .mkv .avi .wmv .mov .flv .webm .m4v .mpg .mpeg .ts .m2ts .rmvb .3gp .vob".split())
SAMPLE_DIRECTORIES = frozenset(("sample", "samples", "preview", "预告", "预览", "样片"))
IMAGE_EXTENSIONS = frozenset((".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"))
INCOMPLETE_SUFFIXES = frozenset((".xltd", ".part", ".partial", ".crdownload", ".aria2", ".!qb", ".downloading"))
ENTRY_SUFFIXES = frozenset((".torrent", ".magnet", ".ed2k"))
PACKAGING_METADATA = frozenset((".packing_date", ".packing_time", ".packaging_date"))
FOLDED_CHARACTERS = str.maketrans({
    "廣": "广", "網": "网", "頁": "页", "發": "发", "佈": "布", "鏈": "链", "結": "结",
    "軟": "软", "載": "载", "壇": "坛", "傳": "传", "碼": "码", "臺": "台", "遊": "游",
    "戲": "戏", "禮": "礼", "兌": "兑", "換": "换", "獨": "独", "專": "专", "業": "业",
    "費": "费", "體": "体", "驗": "验", "國": "国", "機": "机", "資": "资", "門": "门",
    "獲": "获", "壓": "压", "裝": "装", "線": "线", "場": "场", "區": "区", "訊": "讯",
    "報": "报", "譽": "誉", "證": "证", "視": "视", "頻": "频", "現": "现", "詢": "询",
})
PROMOTIONAL_NAME = re.compile(r"广告|推广|最新网址|最新地址|备用网址|发布地址|发布页|合集发布|地址收藏|点击下载|资源下载|网站|网址|防屏蔽|防封|礼包|兑换码|回家|找路|防迷路|防失联", re.I)
PROMOTIONAL_DIRECTORY = re.compile(r"宣传|论坛文宣|广告|推广|网址发布|地址发布|发布器|防屏蔽|礼包|(?:^| / )(?:__|_【).*(?:专业版|破解|白嫖|暗网|app|下载)", re.I)
PROGRAM_NAME = re.compile(r"播放器|高速下载|专用下载|下载器|推广|广告|推荐安装|发布器|网址|地址|手游|网游|色游|游戏|18game|game18", re.I)
PROTECTED_DOCUMENT = re.compile(r"解压密码|提取码|password|readme|licen[cs]e|使用说明|安装说明|下载说明|校验", re.I)
STRONG_PROMOTIONAL_BODY = re.compile(r"永久.{0,6}(?:域名|地址)|防屏蔽|防封|地址发布|网址发布|论坛文宣|收藏本页|防迷路|防失联|找路方式|回家的路|(?:游戏|手游).{0,12}(?:礼包|兑换码)|喜欢玩游戏.{0,12}支持下|玩游戏.{0,12}关注下", re.I)
DOMAIN_NAME = re.compile(r"(?:[a-z0-9][a-z0-9.-]{1,70})\.(?:com|net|cc|org|tv|su|xyz|top|club|app|me|pw)(?:\b|_)", re.I)
VIDEO_PROMOTION = re.compile(r"广告|推广|网址|社区最新情报|最新情报|直播.*(?:信誉|保证|全球|线上|现场)|游戏大全|手游礼包", re.I)
LINK = re.compile(r"(?:https?://|ftp://|magnet:\?|ed2k://|www\.)[^\s<>\"']+", re.I)
FileIdentity = Tuple[int, int, int, int, int]


def folded(value: str) -> str:
    """只统一识别所需的繁简体字符，不改动文件名或显示内容。"""

    return value.translate(FOLDED_CHARACTERS).casefold()


@dataclass(frozen=True)
class DownloadJunkOptions:
    """识别与防护默认全部开启；只生成待核对候选，不自动清理。"""

    enabled: bool = True
    repeated_files: bool = True
    small_videos: bool = True
    website_shortcuts: bool = True
    promotional_links: bool = True
    bundled_programs: bool = True
    promotional_images: bool = True
    qr_images: bool = True
    image_outliers: bool = True
    download_entries: bool = True
    protect_collections: bool = True
    repeat_min_folders: int = 3
    repeat_max_mb: int = 128
    large_video_mb: int = 500
    small_video_mb: int = 50
    small_video_percent: int = 5
    video_ads: bool = True
    video_watermarks: bool = True
    poster_ads: bool = True

    @property
    def media_active(self) -> bool:
        return self.enabled and (self.video_ads or self.video_watermarks or self.poster_ads)

    @property
    def active(self) -> bool:
        return self.enabled and any(getattr(self, key) for key in self.switches())

    @staticmethod
    def switches() -> Tuple[str, ...]:
        return ("repeated_files", "small_videos", "website_shortcuts", "promotional_links", "bundled_programs", "promotional_images", "qr_images", "image_outliers", "download_entries")

    @classmethod
    def from_mapping(cls, value: Any) -> "DownloadJunkOptions":
        if not isinstance(value, Mapping):
            raise ValueError("下载附带垃圾识别设置必须是对象")
        values = asdict(cls())
        switch_labels = {
            "enabled": "下载附带垃圾识别", "repeated_files": "跨文件夹重复文件",
            "small_videos": "主视频旁的小视频", "website_shortcuts": "网站快捷方式",
            "promotional_links": "推广说明与网址文件", "bundled_programs": "附带安装包与网址发布器",
            "promotional_images": "宣传图片名称与目录",
            "qr_images": "图片二维码内容识别",
            "image_outliers": "图集异常图片识别",
            "download_entries": "种子与磁力入口文件",
            "protect_collections": "正常视频合集保护",
            "video_ads": "视频广告", "video_watermarks": "密集水印", "poster_ads": "推广图片文字",
        }
        # 缺失的选项默认开启；用户后续明确关闭的选项仍按原值保存。
        for key, label in switch_labels.items():
            supplied = value.get(key, values[key])
            if not isinstance(supplied, bool):
                raise ValueError("{0}选项必须是布尔值".format(label))
            values[key] = supplied
        limits = {
            "repeat_min_folders": (2, 50, "重复目录数"),
            "repeat_max_mb": (1, 1024, "重复文件最大大小"),
            "large_video_mb": (100, 102400, "主视频最小大小"),
            "small_video_mb": (1, 1024, "小视频最大大小"),
            "small_video_percent": (1, 25, "小视频大小比例"),
        }
        for key, (lower, upper, label) in limits.items():
            supplied = value.get(key, values[key])
            if type(supplied) is not int or not lower <= supplied <= upper:
                raise ValueError("{0}必须是 {1}～{2} 的整数".format(label, lower, upper))
            values[key] = supplied
        if values["small_video_mb"] >= values["large_video_mb"]:
            raise ValueError("小视频大小上限必须小于主视频大小下限")
        return cls(**values)

    def to_mapping(self) -> Dict[str, Any]:
        return asdict(self)


def identity(path: Path) -> FileIdentity:
    """只读取文件本身，不跟随符号链接。"""

    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("不分析链接、重解析点或非普通文件")
    return (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns)


def stable_sha256(path: Path, expected: FileIdentity) -> str:
    """限制读取长度并前后核对身份，不把变化中的文件判定为相同内容。"""

    if path.resolve(strict=True) != path or identity(path) != expected:
        raise ValueError("文件在内容校验前发生变化")
    digest = hashlib.sha256()
    remaining = expected[3]
    report_bytes(0, expected[3], path)
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        opened = (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns)
        if opened != expected:
            raise ValueError("打开的文件与扫描记录不一致")
        while remaining:
            block = stream.read(min(MIB, remaining))
            if not block:
                raise ValueError("文件在内容校验时变短")
            digest.update(block)
            remaining -= len(block)
            report_bytes(expected[3] - remaining, expected[3], path)
        if stream.read(1) or identity(path) != expected:
            raise ValueError("文件在内容校验期间发生变化")
    return digest.hexdigest()


def sample_signature(item: "DownloadFile") -> str:
    """分段指纹只用于排除不同内容，绝不将抽样相同当成完整内容相同。"""

    if item.path.resolve(strict=True) != item.path or identity(item.path) != item.fingerprint:
        raise ValueError("文件在分段校验前发生变化")
    digest = hashlib.sha256()
    offsets = sorted({0, max(0, item.size // 2 - SAMPLE_BLOCK_BYTES // 2), max(0, item.size - SAMPLE_BLOCK_BYTES)})
    with item.path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns) != item.fingerprint:
            raise ValueError("分段校验打开的文件与快照不一致")
        for offset in offsets:
            stream.seek(offset)
            block = stream.read(min(SAMPLE_BLOCK_BYTES, item.size - offset))
            if len(block) != min(SAMPLE_BLOCK_BYTES, item.size - offset):
                raise ValueError("文件在分段校验期间变短")
            digest.update(offset.to_bytes(8, "little"))
            digest.update(block)
    if identity(item.path) != item.fingerprint:
        raise ValueError("文件在分段校验期间发生变化")
    return digest.hexdigest()


@dataclass(frozen=True)
class DownloadFile:
    """固定本次只读目录盘点中的文件身份。"""

    root: Path
    path: Path
    fingerprint: FileIdentity

    @property
    def size(self) -> int:
        return self.fingerprint[3]


@dataclass
class DownloadEvidence:
    """候选依据只用于本次快照，不自动添加为永久垃圾样本。"""

    file: DownloadFile
    categories: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    details: List[str] = field(default_factory=list)
    sha256: str = ""

    def to_mapping(self) -> Dict[str, Any]:
        return {"categories": list(self.categories), "reasons": list(self.reasons), "details": list(self.details), "sha256": self.sha256, "requires_review": True}


@dataclass
class DownloadAnalysis:
    matches: Dict[Path, DownloadEvidence] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    observed_files: int = 0
    truncated: bool = False
    protected_files: Set[Path] = field(default_factory=set)
    media_stats: Dict[str, Any] = field(default_factory=dict)

    def record(self, item: DownloadFile, category: str, reason: str, details: Sequence[str] = (), sha256: str = "") -> None:
        evidence = self.matches.setdefault(item.path, DownloadEvidence(item))
        evidence.categories.append(category)
        evidence.reasons.append(reason)
        evidence.details.extend(details)
        if sha256:
            evidence.sha256 = sha256
        report_candidate(item.root, item.path, item.fingerprint, "file", item.size,
                         "；".join(evidence.reasons), "download", evidence.to_mapping())


class DownloadJunkAnalyzer:
    """将内容重复、大小关系和文件类型策略组合为可解释的只读分析。"""

    def __init__(self, max_files: int = MAX_OBSERVED_FILES, max_hash_bytes: Optional[int] = None) -> None:
        if max_files <= 0 or (max_hash_bytes is not None and max_hash_bytes < 0):
            raise ValueError("盘点上限必须为正整数，内容校验预算不能为负数")
        self.max_files = max_files
        self.max_hash_bytes = max_hash_bytes

    def analyze(self, roots: Sequence[Path], options: DownloadJunkOptions, recursive: bool = True,
                excluded_paths: Sequence[Path] = (), directory_patterns: Sequence[str] = (),
                *, media_only: bool = False) -> DownloadAnalysis:
        result = DownloadAnalysis()
        if not (options.media_active if media_only else options.active):
            return result
        files = self._inventory(roots, recursive, excluded_paths, directory_patterns, result)
        if media_only:
            from .media_junk import analyze_media

            analyze_media(files, options, result)
            return result
        report_progress("检查合集防护", 0, len(files), unit="个文件")
        packaging_files = {item.path for item in files if item.path.name.casefold() in PACKAGING_METADATA}
        collection_files = self._collection_files(files) if options.protect_collections else set()
        result.protected_files.update(packaging_files | collection_files)
        if options.repeated_files:
            self._repeated([item for item in files if item.path not in result.protected_files], options, result)
        main_videos: Dict[Path, DownloadFile] = {}
        for item in files:
            if item.path.suffix.casefold() in VIDEO_EXTENSIONS and item.size >= options.large_video_mb * MIB:
                if item.path.parent not in main_videos or main_videos[item.path.parent].size < item.size:
                    main_videos[item.path.parent] = item
        image_name_folders: Dict[str, set] = defaultdict(set)
        if options.promotional_images:
            for item in files:
                if item.path.suffix.casefold() in IMAGE_EXTENSIONS:
                    image_name_folders[folded(item.path.name)].add(item.path.parent)
        for index, item in enumerate(files):
            report_progress("识别下载附带文件", index, len(files), item.path, "检查网址、安装包、小视频及宣传线索", "个文件")
            if item.path.suffix.casefold() in INCOMPLETE_SUFFIXES or item.path in packaging_files:
                continue
            main = self._main_video(item, main_videos)
            if options.small_videos and main and item.path.suffix.casefold() in VIDEO_EXTENSIONS:
                if item.path not in collection_files and 0 < item.size <= options.small_video_mb * MIB and item.size * 100 <= main.size * options.small_video_percent:
                    result.record(item, "small_video", "大视频旁的小视频：{0:.2f} MB，不超过主视频的 {1}%".format(item.size / MIB, options.small_video_percent),
                                  ("主视频：{0}（{1:.1f} MB）".format(main.path, main.size / MIB), "可能是样片、预告或正常片段，请预览后决定。"))
            if options.small_videos and item.path.suffix.casefold() in VIDEO_EXTENSIONS and 0 < item.size <= options.small_video_mb * MIB:
                name = folded(item.path.stem)
                compact_name = re.sub(r"\s+", "", name)
                if VIDEO_PROMOTION.search(compact_name) or DOMAIN_NAME.search(compact_name):
                    result.record(item, "promotional_video", "小视频名称含推广、网址或直播宣传提示", ("不依赖同目录必须存在大视频；可能是正常带站点名称的短片，需人工核对。",))
            self.inspect_sidecar(item, main, options, result, len(image_name_folders.get(folded(item.path.name), ())))
        report_progress("识别下载附带文件", len(files), len(files), detail="已完成下载类型识别", unit="个文件")
        if options.qr_images or options.image_outliers:
            from .image_junk import ImageJunkAnalyzer

            images = ImageJunkAnalyzer().analyze(files, options.qr_images, options.image_outliers)
            by_path = {item.path: item for item in files}
            for path, findings in images.matches.items():
                for finding in findings:
                    result.record(by_path[path], finding.category, finding.reason, finding.details)
            result.warnings.extend(images.warnings)
            result.truncated = result.truncated or images.truncated
        return result

    @staticmethod
    def _collection_files(files: Sequence[DownloadFile]) -> Set[Path]:
        """仅保护有成组命名证据的合集；明确广告名称不因混入合集而免检。"""

        by_parent: Dict[Path, List[DownloadFile]] = defaultdict(list)
        for item in files:
            if item.path.suffix.casefold() in VIDEO_EXTENSIONS:
                by_parent[item.path.parent].append(item)
        protected = set()
        camera = re.compile(r"^(?:vid|img|mov|mvimg|pxl)[_-]?\d{8}[_-]\d{4,}", re.I)
        numbered = re.compile(r"^(?P<family>video|vid|v|clip|mv|movie|短视频|视频|片段|日常)?[ _-]*(?:\((?P<bracket>\d{1,4})\)|(?P<number>\d{1,4}))(?:[ _-]*[「\[(].*)?$", re.I)
        for folder, items in by_parent.items():
            context = DownloadJunkAnalyzer._context(items[0])
            if len(items) < 5 or PROMOTIONAL_DIRECTORY.search(context + " / " + folded(folder.name)) or folder.name.casefold() in SAMPLE_DIRECTORIES:
                continue
            families: Dict[str, set] = defaultdict(set)
            members: Dict[str, Set[Path]] = defaultdict(set)
            for item in items:
                name = re.sub(r"\s+", "", folded(item.path.stem))
                if VIDEO_PROMOTION.search(name) or DOMAIN_NAME.search(name):
                    continue
                if camera.match(name):
                    families["camera"].add(name)
                    members["camera"].add(item.path)
                else:
                    match = numbered.fullmatch(name)
                    if match:
                        family = match.group("family") or "numbered"
                        families[family].add(int(match.group("bracket") or match.group("number")))
                        members[family].add(item.path)
            for family, names in families.items():
                if len(names) >= 5 and len(names) * 5 >= len(items) * 3:
                    # 只保护成组命名的成员，不能顺便隐藏混在合集中的未编号样片。
                    protected.update(members[family])
        return protected

    @staticmethod
    def _context(item: DownloadFile) -> str:
        """只使用本次扫描根目录内的近邻目录，不借用盘符或无关祖先名称。"""

        return " / ".join(folded(part) for part in item.path.parent.relative_to(item.root).parts[-4:])

    @staticmethod
    def _main_video(item: DownloadFile, main_videos: Mapping[Path, DownloadFile]) -> Optional[DownloadFile]:
        parent = item.path.parent
        main = main_videos.get(parent)
        if main:
            return main
        for _ in range(4):
            if parent == item.root or not (parent.name.casefold() in SAMPLE_DIRECTORIES or PROMOTIONAL_DIRECTORY.search(folded(parent.name))):
                break
            parent = parent.parent
            if parent in main_videos:
                return main_videos[parent]
        return None

    def _inventory(self, roots: Sequence[Path], recursive: bool, excluded_paths: Sequence[Path],
                   directory_patterns: Sequence[str], result: DownloadAnalysis) -> List[DownloadFile]:
        return list(self.iter_inventory(roots, recursive, excluded_paths, directory_patterns, result))

    def iter_inventory(self, roots: Sequence[Path], recursive: bool, excluded_paths: Sequence[Path],
                       directory_patterns: Sequence[str], result: DownloadAnalysis, *,
                       resume_after: Optional[Path] = None) -> Iterator[DownloadFile]:
        """逐项盘点，单根目录可直接写入磁盘索引，无需在内存保留所有路径。"""
        excluded = tuple(path.resolve() for path in excluded_paths)
        seen = set()
        report_progress("盘点下载目录", unit="个文件")

        def omitted(path: Path) -> bool:
            return any(path == blocked or blocked in path.parents for blocked in excluded)

        def walk_error(error: OSError) -> None:
            result.warnings.append("下载识别无法访问：{0}".format(error.filename))

        for root in roots:
            if omitted(root):
                continue
            for current, directories, names in os.walk(root, topdown=True, followlinks=False, onerror=walk_error):
                parent = Path(current)
                report_progress("盘点下载目录", result.observed_files, path=parent, detail="目录总量尚未确定，正在逐层发现文件", unit="个文件")
                kept = []
                for name in sorted(directories, key=str.casefold):
                    path = parent / name
                    try:
                        info = path.lstat()
                        if omitted(path) or path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                            continue
                        if any(fnmatch.fnmatchcase(name.casefold(), pattern.casefold()) for pattern in directory_patterns):
                            continue
                        kept.append(name)
                    except OSError as error:
                        walk_error(error)
                directories[:] = kept if recursive else []
                ordered = sorted(names, key=str.casefold)
                if resume_after is not None:
                    # 只沿已提交位置的祖先目录向下走，不重新枚举已完成的兄弟目录。
                    if parent == resume_after.parent:
                        ordered = ordered[ordered.index(resume_after.name) + 1:]
                        resume_after = None
                    else:
                        child = resume_after.relative_to(parent).parts[0]
                        directories[:] = directories[directories.index(child):]
                        continue
                for name in ordered:
                    path = parent / name
                    if omitted(path) or path in seen:
                        continue
                    if result.observed_files >= self.max_files:
                        result.truncated = True
                        result.warnings.append("下载识别文件盘点已达到上限，请缩小扫描目录；当前结果不是完整目录清单。")
                        return
                    try:
                        # Linux 中可能存在原始字节文件名，不能替换为乱码后继续操作。
                        str(path).encode("utf-8")
                        # 盘点只读取元数据；大视频不会因大小识别而被完整读取。
                        item = DownloadFile(root, path, identity(path))
                        result.observed_files += 1
                        report_progress("盘点下载目录", result.observed_files, path=path, unit="个文件")
                        if len(roots) > 1:
                            seen.add(path)
                        yield item
                    except UnicodeEncodeError:
                        result.warnings.append("文件名无法编码为 UTF-8，已保留原件")
                    except ValueError:
                        continue
                    except OSError as error:
                        walk_error(error)
        if resume_after is not None:
            raise ValueError("未找到上次盘点位置，请重新建立索引")

    def _repeated(self, files: Sequence[DownloadFile], options: DownloadJunkOptions, result: DownloadAnalysis) -> None:
        by_size: Dict[int, List[DownloadFile]] = defaultdict(list)
        for item in files:
            if item.path.suffix.casefold() in INCOMPLETE_SUFFIXES or (item.path.suffix.casefold() in ENTRY_SUFFIXES and not options.download_entries):
                continue
            if item.path.suffix.casefold() in (".txt", ".nfo", ".md") and PROTECTED_DOCUMENT.search(folded(item.path.stem)):
                continue
            if 0 < item.size <= options.repeat_max_mb * MIB:
                by_size[item.size].append(item)
        budget = self.max_hash_bytes
        budget_exhausted = False
        checked = 0
        report_progress("比对跨目录重复内容", unit="个文件")
        # 小文件先处理；默认完整覆盖，调用方显式限制预算时也不直接丢掉后续小文件。
        for size, items in sorted(by_size.items()):
            if len({item.path.parent for item in items}) < options.repeat_min_folders:
                continue
            by_hash: Dict[str, List[DownloadFile]] = defaultdict(list)
            by_sample: Dict[str, List[DownloadFile]] = defaultdict(list)
            identities = set()
            for item in items:
                report_progress("比对跨目录重复内容", checked, path=item.path, detail="先用分段指纹排除不同内容", unit="个文件")
                checked += 1
                inode = item.fingerprint[:2]
                if inode[1] and inode in identities:
                    continue
                identities.add(inode)
                try:
                    by_sample[sample_signature(item)].append(item)
                except (OSError, ValueError) as error:
                    result.warnings.append("下载识别跳过变化或无法读取的文件：{0}（{1}）".format(item.path, error))
            for sample_group in by_sample.values():
                if len({item.path.parent for item in sample_group}) < options.repeat_min_folders:
                    continue
                for item in sample_group:
                    if budget is not None:
                        if size > budget:
                            budget_exhausted = True
                            continue
                        budget -= size
                    try:
                        report_progress("比对跨目录重复内容", checked, path=item.path, detail="正在完整读取并校验 SHA-256", unit="个文件")
                        by_hash[stable_sha256(item.path, item.fingerprint)].append(item)
                    except (OSError, ValueError) as error:
                        result.warnings.append("下载识别跳过变化或无法读取的文件：{0}（{1}）".format(item.path, error))
            for digest, group in by_hash.items():
                folder_count = len({item.path.parent for item in group})
                if folder_count < options.repeat_min_folders:
                    continue
                details = ["相同内容：{0}".format(item.path) for item in group[:5]]
                if len(group) > 5:
                    details.append("另有 {0} 个相同内容文件".format(len(group) - 5))
                details.append("重复内容也可能是正常公共文件。请核对后取消勾选要保留的项目。")
                for item in group:
                    result.record(item, "repeated_file", "相同内容出现在 {0} 个文件夹，共 {1} 份；已核对 SHA-256".format(folder_count, len(group)), details, digest)
        if budget_exhausted:
            result.truncated = True
            result.warnings.append("内容校验达到调用方指定的读取预算，未完整校验的文件不会推测为相同内容；正常预览默认不限制总读取量。")

    @staticmethod
    def _text(item: DownloadFile) -> str:
        if item.size > MAX_TEXT_BYTES or identity(item.path) != item.fingerprint:
            return ""
        with item.path.open("rb") as stream:
            raw = stream.read(MAX_TEXT_BYTES + 1)
        if len(raw) > MAX_TEXT_BYTES or identity(item.path) != item.fingerprint:
            return ""
        # 无 BOM 的 GBK 文本不能优先按 UTF-16 解码，否则偶数字节可能被误读为乱码。
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            encodings = ("utf-16",)
        elif b"\x00" in raw:
            if raw.count(b"\x00") > len(raw) // 5:
                encodings = ("utf-16-le",) if raw[1::2].count(b"\x00") > raw[::2].count(b"\x00") else ("utf-16-be",)
            else:
                encodings = ()
        else:
            encodings = ("utf-8-sig", "gb18030")
        for encoding in encodings:
            try:
                return raw.decode(encoding)
            except UnicodeError:
                continue
        return ""

    def inspect_sidecar(self, item: DownloadFile, main: Optional[DownloadFile], options: DownloadJunkOptions,
                        result: DownloadAnalysis, image_name_folders: int = 0) -> None:
        suffix = item.path.suffix.casefold()
        try:
            if options.website_shortcuts and suffix in (".url", ".website", ".webloc", ".desktop"):
                text = self._text(item)
                links: List[str] = []
                if suffix == ".webloc" and item.size <= MAX_TEXT_BYTES:
                    with item.path.open("rb") as stream:
                        raw = stream.read(MAX_TEXT_BYTES + 1)
                    if len(raw) <= MAX_TEXT_BYTES and identity(item.path) == item.fingerprint:
                        value = plistlib.loads(raw)
                        if isinstance(value, dict) and isinstance(value.get("URL"), str):
                            links = LINK.findall(value["URL"])
                elif suffix != ".desktop" or re.search(r"(?im)^Type\s*=\s*Link\s*$", text):
                    links = [link for line in text.splitlines() if re.match(r"(?i)^\s*URL\s*=", line) for link in LINK.findall(line)]
                if links:
                    result.record(item, "website_shortcut", "网站快捷方式，包含外部下载或网站地址", tuple("链接内容（不会访问）：" + link[:500] for link in links[:3]))
            name = folded(item.path.stem)
            context = self._context(item)
            promotional_context = bool(PROMOTIONAL_DIRECTORY.search(context))
            if options.promotional_links and suffix in (".txt", ".nfo", ".md", ".htm", ".html") and not PROTECTED_DOCUMENT.search(name):
                text = self._text(item)
                decoded = False
                if suffix in (".html", ".htm"):
                    text, decoded = decode_wrapped_html(text)
                links = extract_download_links(text)
                named = bool(PROMOTIONAL_NAME.search(name))
                body = bool(STRONG_PROMOTIONAL_BODY.search(folded(text)))
                software_guide = bool(main and len(set(links)) >= 2
                                      and re.search(r"国际版|international|game|player|游戏|软件|下载器|播放器", name)
                                      and re.search(r"下载地址|游戏本体|软件|download link|direct download|install", folded(text)))
                if links and (named or body or promotional_context or software_guide):
                    signals = [label for enabled, label in ((named, "推广名称"), (body, "正文宣传提示"), (promotional_context, "宣传目录"), (software_guide, "视频旁的软件导流说明")) if enabled]
                    details = ["内容片段（纯文本）：" + text[:600]]
                    if decoded:
                        details.append("已有限静态解码网页字符串；未执行脚本、未访问链接。")
                    result.record(item, "promotional_link", "、".join(signals) + "与正文外部链接同时命中", details)
            if options.bundled_programs and suffix in (".apk", ".xapk", ".apks", ".exe", ".msi", ".bat", ".cmd", ".scr", ".vbs", ".ps1"):
                named = bool(PROGRAM_NAME.search(name))
                publisher = bool(re.search(r"发布器|网址|地址", name))
                if promotional_context or publisher or (named and (main is not None or suffix in (".apk", ".xapk", ".apks"))):
                    details = ["仅根据名称和所在目录识别；不读取安装包内容、不执行程序，也不据此断言含有病毒。"]
                    if main:
                        details.append("附近主视频：" + str(main.path))
                    result.record(item, "bundled_program", "附带的推广安装包、下载器或网址发布器", details)
            if options.promotional_images and suffix in IMAGE_EXTENSIONS and item.size <= options.repeat_max_mb * MIB:
                named = bool(re.search(r"二维码|二[维維]码|网址|地址发布|宣传|广告|推广|扫码", name))
                recurring_notice = image_name_folders >= options.repeat_min_folders and bool(re.fullmatch(r"说明|介绍|必读|readme|下载说明|安装说明", name))
                if named or promotional_context or recurring_notice:
                    reason = "多个目录中同名的说明图片（内容未确认）" if recurring_notice and not (named or promotional_context) else "二维码名称或宣传目录中的图片（待核对）"
                    result.record(item, "promotional_image", reason, ("仅根据文件名及目录判断，尚未识别图片内容；不将同名图片认定为内容相同，也不自动选中清理。",))
            if options.download_entries and suffix in (".torrent", ".magnet", ".ed2k"):
                if suffix == ".torrent" or LINK.search(self._text(item)):
                    result.record(item, "download_entry", "种子或磁力下载入口文件", ("可能是需要保留的原始下载凭据，请确认不再需要后再选择清理。",))
        except (OSError, ValueError, ExpatError, plistlib.InvalidFileException) as error:
            result.warnings.append("下载附带文件无法读取：{0}（{1}）".format(item.path, error))

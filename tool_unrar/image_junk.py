"""有界、本地的图片只读分析，不把二维码或尺寸异常直接认定为垃圾。"""

from __future__ import annotations

import io
import os
import re
import stat
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Dict, Iterator, List, Sequence, Tuple

from .download_junk import DownloadFile, FileIdentity, IMAGE_EXTENSIONS, MIB, identity
from .progress import report_progress, report_candidate

MAX_HEADER_BYTES = 128 * 1024
MAX_HEADER_TOTAL = 128 * MIB
MAX_HEADER_FILES = 20000
MAX_IMAGE_PIXELS = 80_000_000
MAX_DECODE_PIXELS = 24_000_000
MAX_QR_FILE_BYTES = 8 * MIB
MAX_QR_TOTAL_BYTES = 64 * MIB
MAX_QR_IMAGES = 300
QR_SMALL_FILE_BYTES = 2 * MIB
QR_THUMBNAIL_EDGE = 1200
MIN_COLLECTION_SIZE = 8
IMAGE_FORMATS = ("JPEG", "PNG", "GIF", "WEBP", "BMP")
PRESERVED_IMAGE_NAME = re.compile(r"^(?:cover|folder|front|back|poster|thumb(?:nail)?|preview|contact[-_ ]?sheet|封面|封底|缩略图|预览|目录)(?:[ _-]?\d+)?$", re.I)
PROMOTIONAL_IMAGE_NAME = re.compile(r"二维码|二維码|网址|宣传|宣傳|广告|廣告|推广|扫码", re.I)


@dataclass(frozen=True)
class ImageMetadata:
    """只保存图片头和扫描身份，不缓存图片内容或跨扫描复用结果。"""

    file: DownloadFile
    width: int
    height: int
    format: str

    @property
    def pixels(self) -> int:
        return self.width * self.height

    @property
    def aspect(self) -> float:
        return self.width / self.height


@dataclass(frozen=True)
class ImageFinding:
    category: str
    reason: str
    details: Tuple[str, ...]


@dataclass
class ImageAnalysis:
    matches: Dict[Path, List[ImageFinding]] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    truncated: bool = False

    def record(self, item: DownloadFile, finding: ImageFinding) -> None:
        self.matches.setdefault(item.path, []).append(finding)
        findings = self.matches[item.path]
        report_candidate(item.root, item.path, item.fingerprint, "file", item.size,
                         "；".join(value.reason for value in findings), "download",
                         {"categories": [value.category for value in findings],
                          "reasons": [value.reason for value in findings],
                          "details": [detail for value in findings for detail in value.details],
                          "sha256": "", "requires_review": True})


@contextmanager
def stable_image_stream(item: DownloadFile) -> Iterator[Any]:
    """打开前后复核普通文件及其身份，不跟随被替换的链接。"""

    def opened_identity(info: os.stat_result) -> FileIdentity:
        return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns

    if item.path.resolve(strict=True) != item.path or identity(item.path) != item.fingerprint:
        raise ValueError("图片在读取前发生变化")
    with item.path.open("rb") as stream:
        if opened_identity(os.fstat(stream.fileno())) != item.fingerprint:
            raise ValueError("打开的图片与扫描记录不一致")
        yield stream
        if opened_identity(os.fstat(stream.fileno())) != item.fingerprint or identity(item.path) != item.fingerprint:
            raise ValueError("图片在读取期间发生变化")


class ImageJunkAnalyzer:
    """先比较有界图片头，再对小图及可疑图解码；不引入大型视觉模型。"""

    def __init__(self, max_header_files: int = MAX_HEADER_FILES, max_qr_images: int = MAX_QR_IMAGES,
                 max_qr_bytes: int = MAX_QR_TOTAL_BYTES) -> None:
        if min(max_header_files, max_qr_images, max_qr_bytes) < 0:
            raise ValueError("图片分析预算不能为负数")
        self.max_header_files = max_header_files
        self.max_qr_images = max_qr_images
        self.max_qr_bytes = max_qr_bytes

    def analyze(self, files: Sequence[DownloadFile], qr_images: bool, image_outliers: bool) -> ImageAnalysis:
        result = ImageAnalysis()
        if not (qr_images or image_outliers):
            return result
        candidates = [item for item in files if item.path.suffix.casefold() in IMAGE_EXTENSIONS and item.size > 0]
        if not candidates:
            return result
        try:
            from PIL import Image, UnidentifiedImageError
        except ImportError:
            result.warnings.append("图片内容识别不可用：请安装 requirements.txt 中的图片依赖；其他垃圾规则仍可使用。")
            result.truncated = True
            return result

        metadata: List[ImageMetadata] = []
        header_total = 0
        unreadable = 0
        for index, item in enumerate(candidates[:self.max_header_files]):
            report_progress("比较图片尺寸与格式", index, min(len(candidates), self.max_header_files), item.path, unit="张图片")
            if header_total + min(item.size, MAX_HEADER_BYTES) > MAX_HEADER_TOTAL:
                self._limited(result, "图片头读取达到本轮预算，后续图片未比较。")
                break
            try:
                # Image.open 是惰性读取，不能使用会预先分配整张像素内存的增量解码器。
                with stable_image_stream(item) as stream:
                    remaining = MAX_HEADER_BYTES
                    header = bytearray()
                    dimensions = None
                    while remaining:
                        block = stream.read(min(4096, remaining))
                        if not block:
                            break
                        header_total += len(block)
                        remaining -= len(block)
                        header.extend(block)
                        try:
                            with Image.open(io.BytesIO(header), formats=IMAGE_FORMATS) as image:
                                dimensions = image.size
                                image_format = image.format or "未知"
                            break
                        except OSError:
                            continue
                    if dimensions is None:
                        raise ValueError("在图片头上限内未读到有效尺寸")
                    width, height = dimensions
                    if min(width, height) <= 0 or width * height > MAX_IMAGE_PIXELS:
                        raise ValueError("图片像素超出本地分析范围")
                metadata.append(ImageMetadata(item, width, height, image_format))
            except (OSError, ValueError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
                unreadable += 1
        if len(candidates) > self.max_header_files:
            self._limited(result, "图片数量超过本轮图片头分析上限，后续图片未比较。")
        if unreadable:
            result.warnings.append("有 {0} 张图片损坏、变化、像素过大或无法读取图片头，已跳过内容分析；名称规则仍可提示。".format(unreadable))
            result.truncated = True

        # 即使仅启用二维码，也借助本轮尺寸差异为可疑图安排优先级。
        outliers = self._outliers(metadata)
        report_progress("比较图片尺寸与格式", len(metadata), len(candidates), detail="发现 {0} 张图集异常候选".format(len(outliers)), unit="张图片")
        if image_outliers:
            for item, finding in outliers.values():
                result.record(item.file, finding)
        if not qr_images:
            return result
        try:
            import zxingcpp
        except ImportError:
            self._limited(result, "二维码识别不可用：请安装 requirements.txt 中的 zxing-cpp；尺寸比较和其他垃圾规则仍可使用。")
            return result

        eligible = [item for item in metadata if item.file.size <= MAX_QR_FILE_BYTES and item.pixels <= MAX_DECODE_PIXELS
                    and (item.file.size <= QR_SMALL_FILE_BYTES or max(item.width, item.height) <= 1800
                         or item.file.path in outliers or PROMOTIONAL_IMAGE_NAME.search(str(item.file.path.relative_to(item.file.root))))]
        eligible.sort(key=lambda item: (item.file.path not in outliers, item.file.size, str(item.file.path)))
        used_bytes = 0
        for index, item in enumerate(eligible):
            report_progress("本地二维码识别", index, len(eligible), item.file.path, "只分析小图与可疑图片，不访问二维码地址", "张图片")
            if index >= self.max_qr_images or used_bytes + item.file.size > self.max_qr_bytes:
                self._limited(result, "二维码分析达到本轮数量或读取预算；未分析的图片不会被当作已检查。请缩小扫描范围。")
                break
            used_bytes += item.file.size
            try:
                finding = self._qr_finding(item, Image, zxingcpp)
                if finding:
                    result.record(item.file, finding)
            except (OSError, ValueError, RuntimeError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
                self._limited(result, "二维码图片无法完整读取或已变化，已跳过：{0}".format(item.file.path.name))
        report_progress("整理图片识别结果", len(result.matches), path="", detail="图片候选仅供预览，不自动清理", unit="张候选")
        return result

    @staticmethod
    def _limited(result: ImageAnalysis, message: str) -> None:
        result.truncated = True
        result.warnings.append(message)

    @staticmethod
    def _outliers(items: Sequence[ImageMetadata]) -> Dict[Path, Tuple[ImageMetadata, ImageFinding]]:
        """仅在足够稳定的同目录图集中比较，多种差异同时成立才提示。"""

        folders: Dict[Path, List[ImageMetadata]] = defaultdict(list)
        for item in items:
            folders[item.file.path.parent].append(item)
        outliers = {}
        for group in folders.values():
            if len(group) < MIN_COLLECTION_SIZE:
                continue
            main_format, count = Counter(item.format for item in group).most_common(1)[0]
            if count / len(group) < 0.7:
                continue
            pixels = median(item.pixels for item in group)
            size = median(item.file.size for item in group)
            aspect = median(item.aspect for item in group)
            peers = [item for item in group if pixels / 2 <= item.pixels <= pixels * 2
                     and aspect / 1.5 <= item.aspect <= aspect * 1.5 and item.format == main_format]
            if len(peers) < MIN_COLLECTION_SIZE or len(peers) / len(group) < 0.7:
                continue
            for item in group:
                if PRESERVED_IMAGE_NAME.fullmatch(item.file.path.stem):
                    continue
                much_smaller = item.pixels * 16 <= pixels and item.file.size * 16 <= size
                much_larger = item.pixels >= pixels * 16 and item.file.size >= size * 8
                if not (much_smaller or much_larger):
                    continue
                finding = ImageFinding("image_outlier", "图片尺寸与体积明显偏离同目录图集（待核对）", (
                    "本图：{0}×{1}，{2}，{3:,} 字节；同目录有效图片 {4} 张，主流格式 {5}。".format(item.width, item.height, item.format, item.file.size, len(group), main_format),
                    "目录中位像素 {0:,.0f}、中位体积 {1:,.0f} 字节；本图像素为中位数的 {2:.2%}，体积为 {3:.2%}。".format(pixels, size, item.pixels / pixels, item.file.size / size),
                    "只比较尺寸、格式、比例和体积，不判断照片题材；正常封面、缩略图也可能不同，请人工核对。常见封面名称不按差异规则提示。",
                ))
                outliers[item.file.path] = item, finding
        return outliers

    @staticmethod
    def _qr_finding(item: ImageMetadata, image_module: Any, decoder: Any) -> ImageFinding | None:
        """只识别首帧的缩略图；二维码文本仅展示，绝不访问或执行。"""

        with stable_image_stream(item.file) as stream:
            raw = stream.read(item.file.size + 1)
            if len(raw) != item.file.size:
                raise ValueError("图片长度与扫描记录不符")
        with image_module.open(io.BytesIO(raw), formats=IMAGE_FORMATS) as image:
            if image.size != (item.width, item.height):
                raise ValueError("图片尺寸在读取后发生变化")
            image.thumbnail((QR_THUMBNAIL_EDGE, QR_THUMBNAIL_EDGE))
            with image.convert("RGB") as rgb:
                results = decoder.read_barcodes(rgb, formats=decoder.BarcodeFormat.QRCode, return_errors=True)
        if identity(item.file.path) != item.file.fingerprint:
            raise ValueError("二维码识别期间图片发生变化")
        if not results:
            return None
        details = ["本地读取图片识别二维码；二维码可能是正常凭据、联系方式或照片内容，并不等同于垃圾。"]
        valid = [barcode for barcode in results if barcode.valid]
        for barcode in valid[:3]:
            # 作为纯文本返回，前端使用 textContent，不解释网页标签、命令或链接。
            text = "".join(character for character in barcode.text[:500] if character.isprintable())
            details.append("二维码内容（不会访问或执行）：" + (text or "二进制内容"))
        if not valid:
            details.append("检测到二维码结构，但未能成功解码或校验；不能据此声称已读取二维码网址。")
        reason = "图片内容含二维码（已解码，待核对）" if valid else "图片内容含疑似二维码结构（未解码，待核对）"
        return ImageFinding("qr_image", reason, tuple(details))

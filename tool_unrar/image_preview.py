"""只为当前扫描候选生成有界缩略图，不直接对外提供原始文件。"""

from __future__ import annotations

import io
import threading
from collections import OrderedDict
from typing import Any

from .download_junk import DownloadFile, IMAGE_EXTENSIONS, identity
from .image_junk import IMAGE_FORMATS, stable_image_stream

MAX_PREVIEW_FILE_BYTES = 32 * 1024 * 1024
MAX_PREVIEW_PIXELS = 32_000_000
PREVIEW_SIZES = (160, 640)


class ImagePreviewError(ValueError):
    """图片变化、损坏、过大或无法解码时停止生成预览。"""


class ThumbnailRenderer:
    """限制并行解码和缓存体积，列表懒加载不会把大图全部读入内存。"""

    def __init__(self, max_cache_bytes: int = 8 * 1024 * 1024, max_items: int = 128) -> None:
        self._cache: OrderedDict[Any, bytes] = OrderedDict()
        self._cache_bytes = 0
        self._max_cache_bytes = max_cache_bytes
        self._max_items = max_items
        self._lock = threading.Lock()
        self._decoders = threading.BoundedSemaphore(2)

    @staticmethod
    def _validate(candidate, edge: int) -> None:
        if edge not in PREVIEW_SIZES:
            raise ImagePreviewError("预览尺寸无效")
        if candidate.kind != "file" or candidate.path.suffix.casefold() not in IMAGE_EXTENSIONS:
            raise ImagePreviewError("该候选不是支持预览的图片")
        if not 0 < candidate.size <= MAX_PREVIEW_FILE_BYTES:
            raise ImagePreviewError("图片为空或超过 32 MB，已跳过预览")
        if candidate.path.resolve(strict=True) != candidate.path or identity(candidate.path) != candidate.fingerprint:
            raise ImagePreviewError("图片在扫描后发生变化，请重新扫描")

    def render(self, candidate, edge: int) -> bytes:
        self._validate(candidate, edge)
        key = (candidate.candidate_id, candidate.path, candidate.fingerprint, edge)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached
        try:
            from PIL import Image, ImageOps, UnidentifiedImageError
        except ImportError as error:
            raise ImagePreviewError("缺少图片预览依赖，请安装 requirements.txt") from error
        try:
            with self._decoders:
                # 排队时文件也可能变化，真正打开前再次核验。
                self._validate(candidate, edge)
                item = DownloadFile(candidate.path.parent, candidate.path, candidate.fingerprint)
                with stable_image_stream(item) as stream, Image.open(stream, formats=IMAGE_FORMATS) as image:
                    if min(image.size) <= 0 or image.width * image.height > MAX_PREVIEW_PIXELS:
                        raise ImagePreviewError("图片像素超过 3200 万，已跳过预览")
                    # 先缩小再处理方向与透明度，避免额外创建整张大图副本。
                    image.thumbnail((edge, edge))
                    with ImageOps.exif_transpose(image) as oriented, oriented.convert("RGBA") as rgba:
                        with Image.new("RGB", rgba.size, "white") as preview:
                            preview.paste(rgba, mask=rgba.getchannel("A"))
                            output = io.BytesIO()
                            preview.save(output, format="JPEG", quality=85)
                            content = output.getvalue()
                self._validate(candidate, edge)
        except (OSError, ValueError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError) as error:
            raise ImagePreviewError("无法预览：图片已变化、损坏、过大或格式不受支持") from error
        with self._lock:
            # 并行请求同一图片时只计入一次缓存体积。
            if key not in self._cache:
                self._cache[key] = content
                self._cache_bytes += len(content)
            while self._cache and (len(self._cache) > self._max_items or self._cache_bytes > self._max_cache_bytes):
                _, removed = self._cache.popitem(last=False)
                self._cache_bytes -= len(removed)
        return content

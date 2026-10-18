"""在临时目录验证缩略图尺寸、方向、缓存及文件变化防护。"""

from __future__ import annotations

import io
import os
import struct
import tempfile
import unittest
import zlib
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageFile

from tool_unrar.cleanup import CleanupRules, CleanupService
from tool_unrar.download_junk import DownloadJunkOptions
from tool_unrar.image_preview import ThumbnailRenderer, ImagePreviewError


class ImagePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="toolUnRar-preview-")
        self.root = Path(self.temporary.name).resolve()
        self.renderer = ThumbnailRenderer()

    def tearDown(self):
        self.temporary.cleanup()

    def image(self, name="图片.png", size=(800, 400), mode="RGB", color="steelblue", **save_options):
        path = self.root / name
        with Image.new(mode, size, color) as image:
            image.save(path, **save_options)
        rules = CleanupRules((name,), (), False, DownloadJunkOptions(enabled=False))
        return CleanupService().scan(self.root, rules).candidates[0]

    def test_preview_dimensions_preserve_aspect_and_source_content(self):
        candidate = self.image()
        before = candidate.path.read_bytes()
        for edge in (160, 640):
            result = self.renderer.render(candidate, edge)
            with Image.open(io.BytesIO(result)) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.size, (edge, edge // 2))
        self.assertEqual(candidate.path.read_bytes(), before)

    def test_exif_orientation_is_applied_and_metadata_is_removed(self):
        exif = Image.Exif()
        exif[274] = 6
        exif[270] = "不应进入预览的原图说明"
        candidate = self.image("方向.jpg", exif=exif)
        with Image.open(io.BytesIO(self.renderer.render(candidate, 160))) as preview:
            self.assertEqual(preview.size, (80, 160))
            self.assertEqual(dict(preview.getexif()), {})

    def test_transparency_is_composited_on_white(self):
        candidate = self.image(mode="RGBA", color=(0, 0, 0, 0))
        with Image.open(io.BytesIO(self.renderer.render(candidate, 160))) as preview:
            self.assertTrue(all(channel >= 250 for channel in preview.getpixel((10, 10))))

    def test_gif_uses_only_first_frame(self):
        path = self.root / "动态图.gif"
        with Image.new("RGB", (60, 40), "red") as first, Image.new("RGB", (60, 40), "blue") as second:
            first.save(path, save_all=True, append_images=[second], duration=100, loop=0)
        rules = CleanupRules(("*.gif",), (), False, DownloadJunkOptions(enabled=False))
        candidate = CleanupService().scan(self.root, rules).candidates[0]
        with Image.open(io.BytesIO(self.renderer.render(candidate, 160))) as preview:
            red, _, blue = preview.getpixel((10, 10))
            self.assertGreater(red, 200)
            self.assertLess(blue, 50)

    def test_small_images_are_not_upscaled(self):
        candidate = self.image(size=(30, 20))
        with Image.open(io.BytesIO(self.renderer.render(candidate, 640))) as preview:
            self.assertEqual(preview.size, (30, 20))

    def test_invalid_kind_size_extension_and_corrupt_content_are_rejected(self):
        candidate = self.image()
        for item, size in ((candidate, 9000), (replace(candidate, kind="directory"), 160),
                           (replace(candidate, size=33 * 1024 * 1024), 160),
                           (replace(candidate, path=self.root / "图片.svg"), 160)):
            with self.assertRaises(ImagePreviewError):
                self.renderer.render(item, size)
        candidate.path.write_bytes(b"not an image")
        rules = CleanupRules(("*.png",), (), False, DownloadJunkOptions(enabled=False))
        invalid = CleanupService().scan(self.root, rules).candidates[0]
        with self.assertRaises(ImagePreviewError):
            self.renderer.render(invalid, 160)

    def test_cache_hit_does_not_decode_again_but_still_checks_identity(self):
        candidate = self.image()
        original = self.renderer.render(candidate, 160)
        with patch("PIL.Image.open", side_effect=AssertionError("缓存命中不应再次解码")):
            self.assertEqual(self.renderer.render(candidate, 160), original)
        metadata = candidate.path.stat()
        os.utime(candidate.path, ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1_000_000_000))
        with self.assertRaises(ImagePreviewError):
            self.renderer.render(candidate, 160)

    def test_cached_preview_is_not_served_after_source_disappears(self):
        candidate = self.image()
        self.renderer.render(candidate, 160)
        candidate.path.rename(self.root / "已移动.png")
        with self.assertRaises((OSError, ImagePreviewError)):
            self.renderer.render(candidate, 160)

    def test_cache_count_and_byte_budgets(self):
        renderer = ThumbnailRenderer(max_items=1)
        renderer.render(self.image("一.png"), 160)
        renderer.render(self.image("二.png"), 160)
        self.assertEqual(len(renderer._cache), 1)
        self.assertEqual(renderer._cache_bytes, sum(len(value) for value in renderer._cache.values()))
        renderer = ThumbnailRenderer(max_cache_bytes=1)
        self.assertTrue(renderer.render(self.image("三.png"), 160))
        self.assertEqual(renderer._cache_bytes, 0)

    def test_oversized_pixels_are_rejected_before_decoding(self):
        def chunk(kind, payload):
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
        path = self.root / "巨图.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 6000, 6000, 8, 2, 0, 0, 0)) + chunk(b"IDAT", b""))
        rules = CleanupRules(("*.png",), (), False, DownloadJunkOptions(enabled=False))
        candidate = CleanupService().scan(self.root, rules).candidates[0]
        with patch.object(ImageFile.ImageFile, "load", side_effect=AssertionError("不应解码巨图")):
            with self.assertRaises(ImagePreviewError):
                self.renderer.render(candidate, 160)

"""用程序生成的普通图与二维码验证识别范围、预算和只读边界。"""

from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFile
import zxingcpp

from tool_unrar.cleanup import CleanupRules, CleanupService
from tool_unrar.download_junk import DownloadFile, DownloadJunkOptions, identity
from tool_unrar.image_junk import ImageJunkAnalyzer, MAX_HEADER_BYTES, stable_image_stream


def make_qr_image(content: str = "https://example.invalid/二维码", damaged: bool = False) -> Image.Image:
    """只生成虚构网址，不从用户图库复制任何图片。"""

    buffer = memoryview(zxingcpp.create_barcode(content, zxingcpp.BarcodeFormat.QRCode).to_image(scale=8))
    image = Image.frombytes("L", (buffer.shape[1], buffer.shape[0]), buffer.tobytes())
    if damaged:
        width, height = image.size
        ImageDraw.Draw(image).rectangle((width * .34, height * .32, width * .66, height * .80), fill=255)
    return image


class ImageJunkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="toolUnRar-image-tests-")
        self.root = Path(self.temporary.name).resolve()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def save(self, image: Image.Image, name: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path)
        return path

    def files(self) -> list[DownloadFile]:
        return [DownloadFile(self.root, path, identity(path)) for path in sorted(self.root.rglob("*")) if path.is_file()]

    def collection(self, folder: str = "图集", count: int = 9) -> None:
        for index in range(count):
            with Image.new("RGB", (1200, 800), (index * 15, 80, 100)) as image:
                self.save(image, f"{folder}/{index:04}.jpg")

    def scan(self, **switches: bool):
        options = replace(DownloadJunkOptions(enabled=True, repeated_files=False), **switches)
        return CleanupService().scan(self.root, CleanupRules((), (), True, options))

    def test_numbered_qr_is_recognized_by_content_not_name(self) -> None:
        with make_qr_image("https://example.invalid/<script>不执行</script>") as image:
            path = self.save(image, "252.png")
        before = path.read_bytes()
        result = self.scan(image_outliers=False, promotional_images=False)
        self.assertEqual(len(result.candidates), 1)
        evidence = result.candidates[0].download_evidence.to_mapping()
        self.assertEqual(evidence["categories"], ["qr_image"])
        self.assertTrue(evidence["requires_review"])
        self.assertIn("已解码", evidence["reasons"][0])
        self.assertIn("<script>不执行</script>", " ".join(evidence["details"]))
        self.assertEqual(path.read_bytes(), before)

    def test_damaged_qr_reports_structure_without_invented_content(self) -> None:
        with make_qr_image("https://example.invalid/qr", damaged=True) as image:
            self.save(image, "009.png")
        evidence = self.scan().candidates[0].download_evidence
        self.assertEqual(evidence.categories, ["qr_image"])
        self.assertIn("未解码", evidence.reasons[0])
        self.assertNotIn("https://", " ".join(evidence.details))

    def test_outlier_and_qr_merge_and_shortcut_remains_detected(self) -> None:
        self.collection()
        with make_qr_image() as image:
            self.save(image.resize((160, 160), Image.Resampling.NEAREST), "图集/252.png")
        (self.root / "图集/艾萌网.url").write_text("[InternetShortcut]\nURL=https://example.invalid/", encoding="utf-8")
        result = self.scan()
        self.assertEqual({item.path.name for item in result.candidates}, {"252.png", "艾萌网.url"})
        evidence = next(item.download_evidence for item in result.candidates if item.path.name == "252.png")
        self.assertEqual(evidence.categories, ["image_outlier", "qr_image"])
        self.assertTrue(any("中位" in detail for detail in evidence.details))

    def test_non_qr_outlier_but_not_regular_numbered_photos(self) -> None:
        self.collection()
        with Image.new("RGB", (64, 64), "white") as image:
            self.save(image, "图集/999.png")
        result = self.scan(qr_images=False)
        self.assertEqual([item.path.name for item in result.candidates], ["999.png"])
        self.assertEqual(result.candidates[0].download_evidence.categories, ["image_outlier"])

    def test_common_cover_preserved_by_comparison_but_qr_still_detected(self) -> None:
        self.collection()
        with Image.new("RGB", (64, 64), "white") as image:
            self.save(image, "图集/cover.png")
        self.assertEqual(self.scan().candidates, ())
        with make_qr_image() as image:
            self.save(image, "图集/封面.png")
        result = self.scan()
        self.assertEqual([item.path.name for item in result.candidates], ["封面.png"])
        self.assertEqual(result.candidates[0].download_evidence.categories, ["qr_image"])

    def test_small_or_mixed_collection_has_no_comparison_guess(self) -> None:
        self.collection(count=5)
        with Image.new("RGB", (64, 64), "white") as image:
            self.save(image, "图集/999.png")
        self.assertEqual(self.scan(qr_images=False).candidates, ())
        self.collection("混合", count=8)
        for index in range(8):
            with Image.new("RGB", (64, 64), "white") as image:
                self.save(image, f"混合/{index}.png")
        self.assertEqual(self.scan(qr_images=False).candidates, ())

    def test_different_format_alone_does_not_make_junk(self) -> None:
        self.collection()
        with Image.new("RGB", (1200, 800), "white") as image:
            self.save(image, "图集/999.png")
        self.assertEqual(self.scan(qr_images=False).candidates, ())

    def test_extreme_size_difference_is_not_hidden_by_same_extension(self) -> None:
        self.collection()
        with Image.new("RGB", (64, 64), "white") as image:
            self.save(image, "图集/999.jpg")
        result = self.scan(qr_images=False)
        self.assertEqual([item.path.name for item in result.candidates], ["999.jpg"])

    def test_independent_switches_and_old_disabled_setting(self) -> None:
        self.collection()
        with make_qr_image() as image:
            self.save(image.resize((160, 160), Image.Resampling.NEAREST), "图集/252.png")
        self.assertEqual(self.scan(qr_images=False, image_outliers=False).candidates, ())
        self.assertEqual(self.scan(qr_images=False).candidates[0].download_evidence.categories, ["image_outlier"])
        self.assertEqual(self.scan(image_outliers=False).candidates[0].download_evidence.categories, ["qr_image"])
        old = DownloadJunkOptions.from_mapping({"enabled": True, "promotional_images": False})
        self.assertTrue(old.qr_images)
        self.assertTrue(old.image_outliers)
        self.assertFalse(DownloadJunkOptions.from_mapping({"qr_images": False}).qr_images)
        self.assertTrue(DownloadJunkOptions.from_mapping({**old.to_mapping(), "qr_images": True}).qr_images)
        for field in ("qr_images", "image_outliers"):
            with self.assertRaises(ValueError):
                DownloadJunkOptions.from_mapping({field: "开启"})

    def test_disabled_and_missing_dependencies_do_not_change_files(self) -> None:
        with make_qr_image() as image:
            self.save(image, "000.png")
        files = self.files()
        self.assertEqual(ImageJunkAnalyzer().analyze(files, False, False).matches, {})
        with patch.dict("sys.modules", {"PIL": None}):
            missing = ImageJunkAnalyzer().analyze(files, True, True)
        self.assertTrue(missing.truncated)
        self.assertIn("requirements.txt", missing.warnings[0])
        with patch.dict("sys.modules", {"zxingcpp": None}):
            missing = ImageJunkAnalyzer().analyze(files, True, True)
        self.assertIn("zxing-cpp", missing.warnings[0])

    def test_header_comparison_never_decodes_pixels(self) -> None:
        self.collection()
        with patch.object(ImageFile.ImageFile, "load", side_effect=AssertionError("只比较头部不能解码")):
            result = ImageJunkAnalyzer().analyze(self.files(), False, True)
        self.assertFalse(result.warnings)
        self.assertEqual(result.matches, {})

    def test_normal_large_photos_are_not_sent_for_qr_decode(self) -> None:
        with Image.new("RGB", (2000, 2000), "white") as image:
            path = self.save(image, "普通相片.jpg")
        # 尾部填充只用于模拟文件体积，不更改有效图片头。
        with path.open("ab") as stream:
            stream.write(b"x" * (2 * 1024 * 1024))
        with patch.object(ImageJunkAnalyzer, "_qr_finding", side_effect=AssertionError("普通大照片不应完整解码")):
            result = ImageJunkAnalyzer().analyze(self.files(), True, True)
        self.assertEqual(result.matches, {})

    def test_header_and_qr_budgets_are_explicit(self) -> None:
        with make_qr_image() as image:
            self.save(image, "one.png")
            self.save(image, "two.png")
        for analyzer in (ImageJunkAnalyzer(max_header_files=0), ImageJunkAnalyzer(max_qr_images=0), ImageJunkAnalyzer(max_qr_bytes=1)):
            result = analyzer.analyze(self.files(), True, True)
            self.assertTrue(result.truncated)
            self.assertTrue(result.warnings)
            self.assertEqual(result.matches, {})
        result = ImageJunkAnalyzer(max_qr_images=1).analyze(self.files(), True, True)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.matches), 1)

    def test_oversized_pixels_and_invalid_header_skip_without_pixel_load(self) -> None:
        import struct
        import zlib

        def chunk(kind: bytes, payload: bytes) -> bytes:
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 9000, 9000, 8, 2, 0, 0, 0)) + chunk(b"IDAT", b"")
        (self.root / "giant.png").write_bytes(png)
        (self.root / "bad.png").write_bytes(b"x" * (MAX_HEADER_BYTES * 2))
        with patch.object(ImageFile.ImageFile, "load", side_effect=AssertionError("不能分配像素")):
            result = ImageJunkAnalyzer().analyze(self.files(), True, True)
        self.assertTrue(result.truncated)
        self.assertEqual(result.matches, {})
        self.assertIn("2 张", " ".join(result.warnings))

    def test_changed_identity_is_not_used(self) -> None:
        with make_qr_image() as image:
            path = self.save(image, "000.png")
        files = self.files()
        path.write_bytes(b"changed")
        result = ImageJunkAnalyzer().analyze(files, True, True)
        self.assertTrue(result.truncated)
        self.assertEqual(result.matches, {})

    def test_stream_detects_changes_and_links(self) -> None:
        with make_qr_image() as image:
            path = self.save(image, "000.png")
        item = self.files()[0]
        with self.assertRaises(ValueError), stable_image_stream(item) as stream:
            stream.read(10)
            os.utime(path, ns=(item.fingerprint[4], item.fingerprint[4] + 10_000_000))
        linked = self.root / "link.png"
        try:
            linked.symlink_to(path)
        except OSError:
            return
        with self.assertRaises(ValueError), stable_image_stream(DownloadFile(self.root, linked, item.fingerprint)):
            pass

    def test_exclusions_and_nonrecursive_folders_stay_out(self) -> None:
        with make_qr_image() as image:
            path = self.save(image, "关闭/000.png")
        rules = CleanupRules((), (), True, DownloadJunkOptions(enabled=True))
        self.assertEqual(CleanupService().scan(self.root, rules, excluded_paths=(path.parent,)).candidates, ())
        self.assertEqual(CleanupService().scan(self.root, replace(rules, recursive=False)).candidates, ())

    def test_photo_without_qr_is_not_reported(self) -> None:
        with Image.new("RGB", (500, 400), "steelblue") as image:
            self.save(image, "normal.png")
        self.assertEqual(self.scan().candidates, ())

    def test_decoder_error_does_not_abort_other_categories(self) -> None:
        with make_qr_image() as image:
            self.save(image, "000.png")
        (self.root / "网址.url").write_text("[InternetShortcut]\nURL=https://example.invalid/", encoding="utf-8")
        with patch.object(ImageJunkAnalyzer, "_qr_finding", side_effect=RuntimeError("解码失败")):
            result = self.scan()
        self.assertEqual([item.path.name for item in result.candidates], ["网址.url"])
        self.assertTrue(result.truncated)
        self.assertTrue(result.warnings)

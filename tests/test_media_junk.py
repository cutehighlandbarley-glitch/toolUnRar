"""验证媒体预览的识别阈值、隔离边界和缺少组件时的提示。"""

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from tool_unrar.cleanup import CleanupRuleError, CleanupRules, CleanupService
from tool_unrar.download_junk import DownloadJunkOptions
from tool_unrar.junk_library import JunkLibrary
from tool_unrar.media_junk import _fixed_marks, assess_text, classify_video
from tool_unrar.media_ocr import NativeReader, TextLine
from tool_unrar.web_app import CleanupWebController


class MediaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.target = self.root / "下载"
        self.target.mkdir()
        self.movie = self.target / "正片.mp4"
        self.movie.write_bytes(b"test")
        self.options = DownloadJunkOptions()
        self.library = JunkLibrary(self.root / "junk.db", self.root / "隔离")
        self.controller = CleanupWebController(self.root / "rules.json", self.library)
        self.payload = {"target_paths": [str(self.target)], "media_only": True}
        self.promotion = TextLine("注册送彩金 官网 example.com", 300, 200, 380, 35)

    def test_offline_recognizer_keeps_line_coordinates(self):
        api = Mock()
        api.GetTSVText.return_value = (
            "level\tpage_num\n"
            "5\t1\t1\t1\t1\t1\t30\t10\t50\t12\t98\t首存\n"
            "5\t1\t1\t1\t1\t2\t80\t11\t60\t14\t98\t优惠\n"
        )
        with patch.dict(sys.modules, tesserocr=Mock(PyTessBaseAPI=Mock(return_value=api))):
            reader = NativeReader(self.root)
            self.assertEqual(reader.read(Image.new("RGB", (300, 150))), [TextLine("首存优惠", 30, 10, 110, 15)])
        api.Clear.assert_called_once()

    def test_corners_subtitles_and_single_splash(self):
        corner = TextLine("example.com", 8, 8, 120, 14)
        subtitle = TextLine("请看下一个镜头", 240, 460, 450, 30)
        quiet = assess_text([corner, subtitle], 896, 504)
        self.assertFalse(quiet.heavy_mark)
        branding = assess_text([corner, replace(corner, x=700, y=420)], 896, 504)
        ad = assess_text([self.promotion], 896, 504)
        self.assertTrue(branding.heavy_mark)
        self.assertTrue(ad.promotion)
        self.assertEqual(classify_video([quiet] * 7 + [ad], False, self.options), [])
        self.assertEqual(classify_video([ad, ad], True, self.options), [])
        hits = classify_video([ad] * 4 + [quiet] * 4, False, self.options)
        self.assertEqual([h[0] for h in hits], ["video_ad", "video_watermark"])
        self.assertIn("4/8", hits[0][1])
        self.assertEqual(classify_video([branding] * 4, False, replace(self.options, video_watermarks=False)), [])

    def test_fixed_marks_need_motion_and_two_corners(self):
        images = [Image.new("L", (896, 504), color) for color in (5, 60, 120)]
        for x in (20, 700):
            for frame in images:
                for offset in range(0, 140, 4):
                    ImageDraw.Draw(frame).rectangle((x + offset, 10, x + offset + 1, 28), fill=255)
            self.assertEqual(_fixed_marks(images), x == 700)
        self.assertFalse(_fixed_marks([images[0]] * 3))

    def test_disabled_and_incompatible_modes(self):
        for extra in ({"download": {"video_ads": "yes"}}, {"download_only": True},
                      {"media_only": "on"}, {"download": {"enabled": False}},
                      {"download": {"video_ads": False, "video_watermarks": False, "poster_ads": False}}):
            with self.assertRaises(CleanupRuleError):
                self.controller.scan({**self.payload, **extra})

    def test_media_separate_from_fast_scan(self):
        (self.target / "保留.tmp").touch()
        (self.target / "保留.torrent").touch()
        disabled = self.target / "忽略"
        disabled.mkdir()
        (disabled / "忽略.mp4").touch()
        with patch("tool_unrar.media_junk.open_reader") as reader:
            CleanupService().scan(self.target, CleanupRules())
            reader.assert_not_called()
        reader = Mock()
        reader.read.return_value = [self.promotion]
        images = [Image.new("RGB", (896, 504))] * 5
        with patch.dict(sys.modules, av=Mock()), patch("tool_unrar.media_junk.open_reader", return_value=reader), \
                patch("tool_unrar.media_junk._extract_frames", return_value=images) as decode:
            scan = self.controller.scan({**self.payload, "disabled_target_paths": [str(disabled)]})
        self.assertEqual(decode.call_count, 2)
        self.assertEqual(scan["media_stats"]["videos"], 1)
        self.assertEqual(scan["total_count"], 1)
        self.assertEqual(scan["candidates"][0]["download"]["categories"], ["video_ad", "video_watermark"])
        self.assertNotIn("example.com", str(scan))
        self.assertTrue(self.movie.exists())
        self.assertEqual(self.library.signature_count(), 0)

    def test_changed_files_and_corrupt_videos(self):
        def change(item, reader, options):
            item.path.write_bytes(b"changed content")
            return [("video_ad", "测试", ())]

        for effect in (change, ValueError("损坏")):
            with patch.dict(sys.modules, av=Mock()), patch("tool_unrar.media_junk.open_reader", return_value=Mock()), \
                    patch("tool_unrar.media_junk.inspect_video", side_effect=effect):
                result = self.controller.scan(self.payload)
            self.assertEqual(result["media_stats"]["errors"], 1)
            self.assertFalse(result["candidates"])
            self.assertTrue(result["warnings"])

    def test_poster_and_missing_components(self):
        Image.new("RGB", (896, 504)).save(self.target / "海报.png")
        with patch.dict(sys.modules, av=None), patch("tool_unrar.media_junk.open_reader", return_value=None):
            scan = self.controller.scan(self.payload)
        self.assertEqual(scan["media_stats"]["skipped"], 2)
        self.assertFalse(scan["media_stats"]["ocr"])
        self.assertFalse(scan["media_stats"]["decoder"])
        self.assertTrue(scan["warnings"])
        reader = Mock()
        reader.read.return_value = [self.promotion]
        with patch("tool_unrar.media_junk.open_reader", return_value=reader):
            scan = self.controller.scan({**self.payload, "download": {"video_ads": False, "video_watermarks": False}})
        self.assertEqual(scan["media_stats"]["images"], 1)
        self.assertEqual(scan["candidates"][0]["download"]["categories"], ["poster_ad"])

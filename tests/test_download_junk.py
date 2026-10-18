"""使用临时目录验证下载附带垃圾识别、人工预览和清理边界。"""

from __future__ import annotations

import os
import plistlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tool_unrar.cleanup import CleanupRules, CleanupRuleError, CleanupRuleStore, CleanupScanner, CleanupService
from tool_unrar.download_junk import DownloadJunkAnalyzer, DownloadJunkOptions, MIB
from tool_unrar.junk_library import JunkLibrary
from tests.test_cleanup import TemporaryRecycleBin


class DownloadJunkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.options = DownloadJunkOptions(enabled=True, download_entries=False, large_video_mb=100, small_video_mb=5)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write(self, name: str, content: bytes = b"test") -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def sized(self, name: str, size: int) -> Path:
        path = self.write(name)
        with path.open("r+b") as stream:
            stream.truncate(size)
        return path

    def rules(self, **options: object) -> CleanupRules:
        return CleanupRules((), (), True, replace(self.options, **options))

    def test_default_rules_enable_all_detection_and_respect_explicit_switches(self) -> None:
        self.write("广告.url", b"[InternetShortcut]\nURL=https://example.invalid/")
        rules = CleanupRules.from_mapping({"file_patterns": [], "directory_patterns": []})
        self.assertTrue(rules.download.active)
        self.assertTrue(rules.download.protect_collections)
        self.assertTrue(all(getattr(rules.download, key) for key in DownloadJunkOptions.switches()))
        self.assertEqual([item.path.name for item in CleanupService().scan(self.root, rules).candidates], ["广告.url"])
        closed = replace(rules, download=DownloadJunkOptions.from_mapping({"enabled": False, "qr_images": False}))
        self.assertEqual(CleanupService().scan(self.root, closed).candidates, ())
        with tempfile.TemporaryDirectory() as directory:
            store = CleanupRuleStore(Path(directory) / "rules.json")
            self.assertTrue(store.load().download.active)
            store.save(closed)
            self.assertFalse(store.load().download.enabled)
            self.assertFalse(store.load().download.qr_images)

    def test_options_round_trip_and_invalid_values(self) -> None:
        store = CleanupRuleStore(self.root / "rules.json")
        expected = self.rules(repeat_min_folders=4, download_entries=True)
        store.save(expected)
        self.assertEqual(store.load(), expected)
        for supplied in (None, [], {"enabled": 1}, {"protect_collections": "true"}, {"repeat_min_folders": True},
                         {"repeat_min_folders": 1}, {"repeat_max_mb": 2048},
                         {"small_video_percent": 26}, {"small_video_mb": 500, "large_video_mb": 100}):
            with self.subTest(value=supplied), self.assertRaises(CleanupRuleError):
                CleanupRules.from_mapping({"download": supplied})

    def test_repeated_content_across_roots_and_different_names(self) -> None:
        roots = [self.root / str(index) for index in range(3)]
        for index in range(3):
            self.write(f"{index}/附带{index}.bin", b"same content")
            self.write(f"{index}/同名.txt", bytes([index]) * 12)
        scans = CleanupService().scan_many(roots, self.rules())
        candidates = [item for scan in scans for item in scan.candidates]
        self.assertEqual(len(candidates), 3)
        self.assertTrue(all(item.match_source == "download" for item in candidates))
        self.assertEqual(len({item.download_evidence.sha256 for item in candidates}), 1)
        self.assertTrue(all("3 个文件夹" in item.matched_rule for item in candidates))

    def test_same_folder_and_empty_files_not_repeated_junk(self) -> None:
        for index in range(4):
            self.write(f"single/{index}.txt", b"same")
            self.write(f"{index}/empty.txt", b"")
        self.assertEqual(CleanupService().scan(self.root, self.rules()).candidates, ())

    def test_duplicate_threshold_size_and_switches(self) -> None:
        for index in range(3):
            self.sized(f"{index}/big.bin", 2 * MIB)
        self.assertEqual(CleanupService().scan(self.root, self.rules(repeat_max_mb=1)).candidates, ())
        self.assertEqual(CleanupService().scan(self.root, self.rules(repeat_min_folders=4)).candidates, ())
        self.assertEqual(CleanupService().scan(self.root, self.rules(repeated_files=False)).candidates, ())

    def test_small_videos_with_main_and_sample_subfolder(self) -> None:
        self.sized("movie/main.MKV", 100 * MIB)
        self.sized("movie/广告.mp4", MIB)
        self.sized("movie/Sample/preview.mp4", MIB)
        self.sized("movie/正常片段.mp4", 6 * MIB)
        self.sized("movie/another/独立短片.mp4", MIB)
        self.write("movie/字幕.srt")
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual({item.path.name for item in scan.candidates}, {"广告.mp4", "preview.mp4"})
        self.assertTrue(all("主视频" in "".join(item.download_evidence.details) for item in scan.candidates))

    def test_small_videos_need_main_and_both_thresholds(self) -> None:
        self.sized("episodes/第一集.mp4", 2 * MIB)
        self.sized("episodes/第二集.mp4", 3 * MIB)
        self.assertEqual(CleanupService().scan(self.root, self.rules()).candidates, ())
        self.sized("episodes/main.mp4", 100 * MIB)
        scan = CleanupService().scan(self.root, self.rules(small_video_percent=1))
        self.assertEqual(scan.candidates, ())

    def test_camera_and_numbered_collections_are_protected_by_default(self) -> None:
        for folder in ("相机合集", "编号合集"):
            for index in range(6):
                name = f"VID_20261016_12{index:04d}.mp4" if folder == "相机合集" else f"V ({index + 1}).mp4"
                self.sized(f"{folder}/{name}", (100 if index == 0 else 1) * MIB)
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual(scan.candidates, ())
        self.assertEqual(scan.download_protected_count, 12)
        self.assertEqual(scan.to_mapping()["download_protected_count"], 12)
        unprotected = CleanupService().scan(self.root, self.rules(repeated_files=False, protect_collections=False))
        self.assertEqual(len(unprotected.candidates), 10)
        self.assertEqual(unprotected.download_protected_count, 0)

    def test_collection_protection_does_not_hide_ads_or_unrelated_samples(self) -> None:
        for index in range(6):
            self.sized(f"合集/V({index + 1}).mp4", (100 if index == 0 else 1) * MIB)
        self.sized("合集/广告.mp4", MIB)
        self.sized("合集/preview.mp4", MIB)
        self.sized("合集/example.com.mp4", MIB)
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual({item.path.name for item in scan.candidates}, {"广告.mp4", "preview.mp4", "example.com.mp4"})
        self.assertEqual(scan.download_protected_count, 6)

    def test_collection_protection_requires_group_size_and_majority(self) -> None:
        for index in range(4):
            self.sized(f"少量/V({index}).mp4", (100 if index == 0 else 1) * MIB)
        for index in range(5):
            self.sized(f"混合/V({index}).mp4", (100 if index == 0 else 1) * MIB)
            self.sized(f"混合/独立片段-{index}.mp4", MIB)
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual(scan.download_protected_count, 0)
        self.assertEqual(len(scan.candidates), 12)

    def test_promotional_and_sample_folders_are_not_protected_collections(self) -> None:
        for folder in ("Sample", "宣傳文件/视频合集"):
            for index in range(6):
                self.sized(f"{folder}/V({index}).mp4", (100 if index == 0 else 1) * MIB)
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual(scan.download_protected_count, 0)
        self.assertEqual(len(scan.candidates), 10)
        direct = CleanupService().scan(self.root / "Sample", self.rules(repeated_files=False))
        self.assertEqual(direct.download_protected_count, 0)
        self.assertEqual(len(direct.candidates), 5)

    def test_collection_protection_skips_repetition_but_preserves_explicit_rules(self) -> None:
        roots = []
        for folder in range(3):
            roots.append(self.root / str(folder))
            for index in range(5):
                self.write(f"{folder}/V({index}).mp4", bytes([index]))
        service = CleanupService()
        scans = service.scan_many(roots, self.rules())
        self.assertEqual([scan.download_protected_count for scan in scans], [5, 5, 5])
        self.assertFalse(any(scan.candidates for scan in scans))
        self.assertEqual(len(service.scan(self.root, self.rules(protect_collections=False)).candidates), 15)
        explicit = service.scan(self.root, replace(self.rules(), file_patterns=("V(1).mp4",)))
        self.assertEqual(len(explicit.candidates), 3)
        self.assertTrue(all(item.match_source == "rule" for item in explicit.candidates))

    def test_protected_collection_members_still_match_learned_samples(self) -> None:
        for index in range(5):
            self.write(f"合集/V({index}).mp4", bytes([index]))
        library = JunkLibrary(self.root / "samples.sqlite3", self.root / "junk_files")
        library.register_local_file(self.root / "合集/V(2).mp4")
        scan = CleanupService().scan(self.root / "合集", self.rules(), signature_matcher=library.build_catalog())
        self.assertEqual(len(scan.candidates), 1)
        self.assertEqual(scan.candidates[0].match_source, "sample")
        self.assertEqual(scan.candidates[0].path.name, "V(2).mp4")

    def test_packaging_markers_are_not_guessed_but_explicit_rules_still_apply(self) -> None:
        for index in range(3):
            for name in (".packing_date", ".packing_time", ".packaging_date"):
                self.write(f"{index}/{name}", b"same packaging metadata")
        scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual(scan.candidates, ())
        self.assertEqual(scan.download_protected_count, 9)
        explicit = CleanupService().scan(self.root, replace(self.rules(), file_patterns=(".packing_date",)))
        self.assertEqual(len(explicit.candidates), 3)
        self.assertTrue(all(item.match_source == "rule" for item in explicit.candidates))

    def test_protection_alone_is_not_an_active_detection_category(self) -> None:
        options = DownloadJunkOptions.from_mapping({"enabled": True, **dict.fromkeys(DownloadJunkOptions.switches(), False)})
        self.assertTrue(options.protect_collections)
        self.assertFalse(options.active)

    def test_website_shortcuts_are_read_but_never_opened(self) -> None:
        self.write("推广.url", "[InternetShortcut]\nURL=https://example.invalid/广告".encode("utf-16"))
        self.write("site.webloc", plistlib.dumps({"URL": "https://example.invalid/"}, fmt=plistlib.FMT_BINARY))
        self.write("site.desktop", b"[Desktop Entry]\nType=Link\nURL=https://example.invalid/")
        self.write("app.desktop", b"[Desktop Entry]\nType=Application\nURL=https://example.invalid/\nExec=danger")
        self.write("local.url", b"[InternetShortcut]\nURL=file:///somewhere")
        self.write("fake.url", b"not a link")
        scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual({item.path.name for item in scan.candidates}, {"推广.url", "site.webloc", "site.desktop"})
        self.assertTrue(all("website_shortcut" in item.download_evidence.categories for item in scan.candidates))

    def test_promotional_documents_need_name_and_link(self) -> None:
        self.write("最新网站.txt", "<script>不会运行</script> https://example.invalid/".encode())
        self.write("README.txt", b"https://example.invalid/")
        self.write("广告说明.txt", "没有任何链接".encode())
        self.write("解压密码.txt", "密码与说明 https://example.invalid/".encode())
        scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual([item.path.name for item in scan.candidates], ["最新网站.txt"])
        self.assertIn("<script>", scan.candidates[0].download_evidence.details[0])

    def test_bare_domains_require_promotional_evidence(self) -> None:
        self.write("找回家的路笔记本.txt", "找路方式1: example.com\n找路方式2: fabu2023.xyz".encode())
        self.write("支持下.txt", "有喜欢玩游戏的兄弟支持下 https://example.invalid/".encode())
        self.write("普通笔记.txt", b"example.com\nordinary notes")
        self.write("广告说明.txt", b"mail@example.com v1.2.3 manual.pdf")
        self.write("README.txt", b"example.com")
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual({item.path.name for item in scan.candidates}, {"找回家的路笔记本.txt", "支持下.txt"})

    def test_encoded_promotional_html_is_statically_decoded(self) -> None:
        from urllib.parse import quote

        content = '<p>收藏本页，防迷路</p><a href="https://example.invalid/">入口</a>'
        self.write("encoded.html", ('<script>document.write(unescape("' + quote(content) + '"));</script>').encode())
        self.write("normal.html", '<a href="https://example.invalid/">普通项目</a>'.encode())
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual([item.path.name for item in scan.candidates], ["encoded.html"])
        self.assertIn("静态解码", " ".join(scan.candidates[0].download_evidence.details))

    def test_malformed_or_oversized_shortcut_does_not_abort_scan(self) -> None:
        self.write("bad.webloc", b'<?xml version="1.0"?><plist><dict><broken>')
        self.write("big.url", b"URL=https://example.invalid/" + b"x" * (129 * 1024))
        self.write("valid.url", b"[InternetShortcut]\nURL=https://example.invalid/")
        scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual([item.path.name for item in scan.candidates], ["valid.url"])
        self.assertTrue(scan.warnings)

    def test_candidate_limit_is_global_and_results_marked_incomplete(self) -> None:
        roots = []
        for index in range(3):
            roots.append(self.root / str(index))
            self.write(f"{index}/site.url", b"[InternetShortcut]\nURL=https://example.invalid/")
        scans = CleanupService(scanner=CleanupScanner(max_candidates=2)).scan_many(roots, self.rules())
        self.assertEqual(sum(len(scan.candidates) for scan in scans), 2)
        self.assertTrue(any(scan.truncated for scan in scans))

    def test_program_and_download_entry_switches_can_disable_independently(self) -> None:
        self.sized("main.mp4", 100 * MIB)
        self.write("高速下载器.exe")
        self.write("main.torrent")
        self.write("来源.magnet", b"magnet:?xt=urn:btih:123456")
        self.write("ordinary.exe")
        self.assertEqual(CleanupService().scan(self.root, self.rules(bundled_programs=False)).candidates, ())
        self.assertEqual([item.path.name for item in CleanupService().scan(self.root, self.rules()).candidates], ["高速下载器.exe"])
        scan = CleanupService().scan(self.root, self.rules(bundled_programs=True, download_entries=True))
        self.assertEqual({item.path.name for item in scan.candidates}, {"高速下载器.exe", "main.torrent", "来源.magnet"})

    def test_default_complete_hashing_and_small_files_first_under_explicit_budget(self) -> None:
        self.assertIsNone(DownloadJunkAnalyzer().max_hash_bytes)
        for index in range(3):
            self.write(f"{index}/larger.bin", b"same larger")
            self.write(f"{index}/tiny.bin", b"x")
        complete = DownloadJunkAnalyzer().analyze((self.root,), self.options)
        self.assertFalse(complete.truncated)
        self.assertEqual(len(complete.matches), 6)
        bounded = DownloadJunkAnalyzer(max_hash_bytes=3).analyze((self.root,), self.options)
        self.assertTrue(bounded.truncated)
        self.assertEqual({item.file.path.name for item in bounded.matches.values()}, {"tiny.bin"})

    def test_sample_collisions_still_require_full_hash(self) -> None:
        for index in range(3):
            content = bytearray(256 * 1024)
            content[64 * 1024] = index
            self.write(f"{index}/different.bin", content)
        scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual(scan.candidates, ())

    def test_different_samples_avoid_unnecessary_full_reads(self) -> None:
        for index in range(3):
            self.write(f"{index}/different.bin", bytes([index]) * 1024)
        with patch("tool_unrar.download_junk.stable_sha256", side_effect=AssertionError("不应完整读取")):
            scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual(scan.candidates, ())

    def test_apk_publishers_in_separate_folders_and_program_switch(self) -> None:
        self.write("宣传文件/安卓发布器.apk")
        self.write("tools/2048地址发布器手机版.apk")
        self.write("resource/18game.apk")
        self.write("tools/普通工具.apk")
        self.write("tools/普通程序.exe")
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual({item.path.name for item in scan.candidates}, {"安卓发布器.apk", "2048地址发布器手机版.apk", "18game.apk"})
        self.assertEqual(CleanupService().scan(self.root, self.rules(bundled_programs=False, repeated_files=False)).candidates, ())

    def test_traditional_gbk_html_and_body_signals(self) -> None:
        self.write("發布/收藏頁.htm", '<html><title>收藏本頁</title><a href="https://example.invalid/">入口</a>防屏蔽</html>'.encode("gb18030"))
        self.write("論壇文宣/聯繫人.txt", "永久主域名：https://example.invalid/\nIP發布頁".encode("gb18030"))
        self.write("address.txt", "永久主域名：https://example.invalid/".encode("utf-16"))
        self.write("手游礼包.txt", "遊戲鏈接：https://example.invalid/\n兌換碼：ABC".encode())
        self.write("游戏国际版.txt", b"Download instructions https://example.invalid/")
        self.write("reference.htm", '<!DOCTYPE html PUBLIC "-//W3C//DTD" "http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd">'.encode())
        scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual({item.path.name for item in scan.candidates}, {"收藏頁.htm", "聯繫人.txt", "address.txt", "手游礼包.txt"})

    def test_password_license_and_incomplete_downloads_are_not_guessed_as_junk(self) -> None:
        for index in range(3):
            self.write(f"{index}/解压密码.txt", b"https://example.invalid/ password")
            self.write(f"{index}/README.md", b"shared docs https://example.invalid/")
            self.write(f"{index}/shared.mp4.xltd", b"same temporary")
            self.write(f"{index}/source.torrent", b"same original torrent")
        self.assertEqual(CleanupService().scan(self.root, self.rules()).candidates, ())

    def test_software_download_guide_requires_video_context_and_multiple_links(self) -> None:
        self.sized("video/main.mp4", 100 * MIB)
        content = "下载地址 Download Link:\nhttps://example.invalid/tool.zip\nhttps://other.invalid/tool.zip".encode()
        self.write("video/game international.txt", content)
        self.write("software/game international.txt", content)
        self.write("video/README.txt", content)
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual([item.relative_path for item in scan.candidates], [str(Path("video") / "game international.txt")])

    def test_images_are_review_hints_not_content_duplicate_claims(self) -> None:
        for index in range(3):
            self.write(f"{index}/说明.jpg", bytes([index]) * 10)
        self.write("安卓二维码.png")
        self.write("宣傳文件/banner.jpg")
        self.write("相册/普通照片.jpg")
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual(len(scan.candidates), 5)
        self.assertTrue(all(item.download_evidence.categories == ["promotional_image"] for item in scan.candidates))
        self.assertTrue(all(item.download_evidence.sha256 == "" for item in scan.candidates))
        self.assertEqual(CleanupService().scan(self.root, self.rules(promotional_images=False, repeated_files=False)).candidates, ())

    def test_promotional_subfolders_and_standalone_promotional_videos(self) -> None:
        self.sized("movie/main.mp4", 100 * MIB)
        self.sized("movie/宣傳文件/sample/preview.mp4", MIB)
        self.write("another/社 區 最 新 情 報.mp4")
        self.write("standalone/x u u 6 2 . c o m.mp4")
        self.write("private/普通短片.mp4")
        scan = CleanupService().scan(self.root, self.rules(repeated_files=False))
        self.assertEqual({item.path.name for item in scan.candidates}, {"preview.mp4", "社 區 最 新 情 報.mp4", "x u u 6 2 . c o m.mp4"})

    def test_managed_directories_and_named_directory_candidates_are_pruned(self) -> None:
        for name in ("one", "two", "junk_files", "cache"):
            self.write(f"{name}/item.txt", b"same content")
        rules = replace(self.rules(), directory_patterns=("cache",))
        scan = CleanupService().scan(self.root, rules, excluded_paths=(self.root / "junk_files",))
        self.assertEqual([item.path.name for item in scan.candidates], ["cache"])
        self.assertFalse(any(item.download_evidence for item in scan.candidates))

    def test_non_recursive_scan_still_groups_separate_roots(self) -> None:
        roots = []
        for index in range(3):
            roots.append(self.root / str(index))
            self.write(f"{index}/same.bin", b"shared")
            self.write(f"{index}/nested/skip.bin", b"other shared")
        scans = CleanupService().scan_many(roots, replace(self.rules(), recursive=False))
        self.assertEqual(len([item for scan in scans for item in scan.candidates]), 3)

    def test_budgets_are_explicit_and_do_not_guess_equality(self) -> None:
        for index in range(3):
            self.write(f"{index}/same.bin", b"same")
        analysis = DownloadJunkAnalyzer(max_hash_bytes=1).analyze((self.root,), self.options)
        self.assertTrue(analysis.truncated)
        self.assertEqual(analysis.matches, {})
        self.assertTrue(analysis.warnings)
        analysis = DownloadJunkAnalyzer(max_files=1).analyze((self.root,), self.options)
        self.assertTrue(analysis.truncated)
        self.assertEqual(analysis.observed_files, 1)

    def test_changed_files_during_hash_are_not_matched(self) -> None:
        for index in range(3):
            self.write(f"{index}/same.bin", b"same")
        with patch("tool_unrar.download_junk.stable_sha256", side_effect=ValueError("文件变化")):
            scan = CleanupService().scan(self.root, self.rules())
        self.assertEqual(scan.candidates, ())
        self.assertTrue(scan.warnings)

    def test_rule_and_download_evidence_merge_without_duplicate_rows(self) -> None:
        self.write("推广.url", b"[InternetShortcut]\nURL=https://example.invalid/")
        scan = CleanupService().scan(self.root, replace(self.rules(), file_patterns=("*.url",)))
        self.assertEqual(len(scan.candidates), 1)
        self.assertEqual(scan.candidates[0].match_source, "rule")
        self.assertEqual(scan.candidates[0].download_evidence.categories, ["website_shortcut"])

    def test_clean_only_selected_and_preserve_main_video(self) -> None:
        main = self.sized("main.mp4", 100 * MIB)
        first = self.sized("ad.mp4", MIB)
        second = self.sized("sample.mp4", 2 * MIB)
        service = CleanupService(recycle_bin=TemporaryRecycleBin(self.root))
        scan = service.scan(self.root, self.rules())
        chosen = next(item for item in scan.candidates if item.path == first)
        result = service.clean(scan, (chosen.candidate_id,))
        self.assertEqual(result.moved, 1)
        self.assertFalse(first.exists())
        self.assertTrue(main.exists())
        self.assertTrue(second.exists())

    def test_duplicate_content_is_rechecked_even_if_timestamp_restored(self) -> None:
        for index in range(3):
            self.write(f"{index}/same.bin", b"same")
        service = CleanupService(recycle_bin=TemporaryRecycleBin(self.root))
        scan = service.scan(self.root, self.rules())
        chosen = scan.candidates[0]
        before = chosen.path.stat()
        chosen.path.write_bytes(b"edit")
        os.utime(chosen.path, ns=(before.st_atime_ns, before.st_mtime_ns))
        result = service.clean(scan, (chosen.candidate_id,))
        self.assertEqual(result.failed, 1)
        self.assertTrue(chosen.path.exists())

    def test_linked_files_are_not_followed(self) -> None:
        outside = self.write("outside/链接.url", b"[InternetShortcut]\nURL=https://example.invalid/")
        inside = self.root / "inside"
        inside.mkdir()
        try:
            (inside / "link.url").symlink_to(outside)
        except OSError:
            self.skipTest("当前系统不能创建符号链接")
        self.assertEqual(CleanupService().scan(inside, self.rules()).candidates, ())

    def test_hardlinks_do_not_count_as_distinct_content_copies(self) -> None:
        original = self.write("one/item.txt", b"same")
        try:
            for name in ("two", "three"):
                target = self.root / name
                target.mkdir()
                os.link(original, target / "item.txt")
        except OSError:
            self.skipTest("当前系统不支持硬链接")
        self.assertEqual(CleanupService().scan(self.root, self.rules()).candidates, ())

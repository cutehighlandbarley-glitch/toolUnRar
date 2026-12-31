"""仅使用临时包和模拟 GitHub 响应验证发行流程，不接触登录凭据和真实发布页。"""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import package_release as package
from scripts import publish_release as publish
from tool_unrar import __version__
from tool_unrar.github_releases import EXECUTABLES, PACKAGES, RELEASES, Release


COMMIT = "a" * 40


def sample_assets(root: Path):
    with ZipFile(root / package.SOURCE, "w") as archive:
        archive.comment = COMMIT.encode()
        archive.writestr("LICENSE", "测试项目")
    with ZipFile(root / package.NAS, "w") as archive:
        archive.write(root / package.SOURCE, Path(package.NAS).stem + "/" + package.SOURCE)
    for name in package.FILES:
        path = root / name
        if not path.exists():
            path.write_bytes(b"test")
        path.with_name(name + ".sha256").write_text(f"{package.sha256(path)}  {name}\n", encoding="ascii")
    (root / package.SUMS).write_bytes(package.checksums(root).encode())
    return publish.local_assets(root, COMMIT)


def make_draft(files):
    return {"id": 17, "tag_name": package.TAG, "draft": True, "prerelease": False,
            "target_commitish": COMMIT, "body": "供测试", "assets": [
                {"name": name, "size": asset.size, "digest": asset.digest, "state": "uploaded",
                 "browser_download_url": f"{RELEASES}/download/{package.TAG}/{name}"}
                for name, asset in files.items()
            ]}


class PackageReleaseTests(unittest.TestCase):
    def test_archive_rejects_duplicates_private_files_and_traversal(self):
        name = package.NAS
        for path in ["./不同层", "../数据", "子目录/config.json", ".env", ".env.secret",
                     "a\\b", "主机.sqlite3", "a/../b", "Test.txt"]:
            with self.subTest(path=path), ZipFile(BytesIO(), "w") as archive:
                for relative in ("test.txt", path):
                    archive.writestr(Path(name).stem + "/" + relative, "样例")
                with self.assertRaises(ValueError):
                    package.check_archive(archive, name)

    def test_deployment_has_no_active_paths_or_local_build(self):
        content = package.offline_files("sha256:" + "c" * 64)
        for key in ("DATA_DIR", "DOWNLOADS_DIR", "OUTPUT_DIR", "JUNK_DIR", "DOWNLOAD_SOURCE_PREFIX"):
            self.assertIn(key + "=", content[".env.example"].decode().splitlines())
        self.assertNotIn("build:", content["compose.yaml"].decode())
        text = content["先读我.md"].decode()
        self.assertIn("sha256:" + "c" * 64, text)
        self.assertIn(__version__, text)
        self.assertIn("检查", publish.notes())

    def test_only_versioned_public_files_are_included(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "个人数据.txt").write_text("不可上传", encoding="utf-8")
            assets = sample_assets(root)
            self.assertEqual(set(assets), set(package.FILES) | {package.SUMS})
            with self.assertRaisesRegex(ValueError, "提交"):
                publish.local_assets(root, "b" * 40)
            (root / package.FILES[0]).write_bytes(b"oops")
            with self.assertRaisesRegex(ValueError, "摘要"):
                publish.local_assets(root, COMMIT)

    def test_all_platforms_resolve_the_same_uploads(self):
        with TemporaryDirectory() as temp:
            assets = sample_assets(Path(temp))
            draft = make_draft(assets)
            self.assertEqual(publish.missing_assets(draft, COMMIT, assets), [])
            self.assertEqual(len(assets), 7)
            for name in EXECUTABLES.values():
                self.assertIn(f"{RELEASES}/download/{package.TAG}/{name}", publish.notes())
            for variant in (*PACKAGES, *EXECUTABLES):
                parsed = Release.parse({**draft, "draft": False}, variant)
                self.assertEqual("sha256:" + parsed.sha256, assets[parsed.name].digest)
                self.assertGreater(parsed.size, 0)
                self.assertTrue(parsed.download_url)

    def test_changed_target_conflicting_upload_and_unexpected_asset_stop_release(self):
        with TemporaryDirectory() as temp:
            assets = sample_assets(Path(temp))
        draft = make_draft(assets)
        for mutation in ({"draft": False}, {"target_commitish": "master"}, {"prerelease": True}, {"tag_name": "v0.1.0"}):
            with self.assertRaises(ValueError):
                publish.missing_assets({**draft, **mutation}, COMMIT, assets)
        for mutation in ({"state": "starter"}, {"size": 0}, {"digest": ""}, {"name": "个人数据.zip"}):
            other = make_draft(assets)
            other["assets"][0].update(mutation)
            with self.assertRaises(ValueError):
                publish.missing_assets(other, COMMIT, assets)
        draft["assets"].append(draft["assets"][0])
        with self.assertRaises(ValueError):
            publish.missing_assets(draft, COMMIT, assets)

    def test_incomplete_draft_can_be_resumed_but_not_published(self):
        with TemporaryDirectory() as temp:
            assets = sample_assets(Path(temp))
        draft = make_draft(assets)
        missing = draft["assets"].pop()["name"]
        with patch.object(publish, "find_draft", return_value=draft), patch.object(publish, "gh") as gh, \
                patch.object(publish, "api", return_value=draft) as api, patch("builtins.print"):
            with self.assertRaisesRegex(ValueError, "缺少"):
                publish.publish(COMMIT, assets, upload=False)
            api.assert_called_once_with("releases/17")
            gh.assert_not_called()
            api.return_value = dict(make_draft(assets), html_url="测试草稿")
            publish.publish(COMMIT, assets, upload=True)
            self.assertEqual(gh.call_count, 1)
            self.assertEqual(gh.call_args.args[:3], ("release", "upload", package.TAG))
            self.assertEqual(Path(gh.call_args.args[3]).name, missing)
            self.assertNotIn("--clobber", gh.call_args.args)

    def test_release_requires_matching_branch_and_new_version(self):
        with patch.object(publish, "git", return_value=""), patch.object(publish, "api") as api:
            api.return_value = {"sha": "b" * 40}
            with self.assertRaisesRegex(ValueError, "master"):
                publish.find_draft(COMMIT)
            api.side_effect = [{"sha": COMMIT}, [{"draft": False, "prerelease": False, "tag_name": "v99999999.0.0"}]]
            with self.assertRaisesRegex(ValueError, "递增"):
                publish.find_draft(COMMIT)

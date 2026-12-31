"""确保离线工作台只接收清单内的发布原件，不会上传构建目录的其他文件。"""

import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts.prepare_native_assets import prepare
from tool_unrar.native_assets import ASSET_DIGESTS, verified_assets
from tool_unrar.ssh_native import workspace_bundle


class NativeAssetsTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.name = "example-cp311-cp311-x86_64.whl"
        self.content = b"example"
        table = patch.dict(ASSET_DIGESTS, {self.name: hashlib.sha256(self.content).hexdigest()}, clear=True)
        table.start()
        self.addCleanup(table.stop)
        self.asset = self.directory / self.name

    def test_ignore_extra_files_and_reject_modified_asset(self):
        (self.directory / "other-cp311-cp311-x86_64.whl").write_bytes(self.content)
        self.asset.write_bytes(b"old")
        self.assertFalse(verified_assets(self.directory))
        with self.assertRaisesRegex(ValueError, "校验失败"):
            prepare(self.directory)
        self.assertEqual(self.asset.read_bytes(), b"old")
        self.asset.write_bytes(self.content)
        self.assertEqual(verified_assets(self.directory), (self.asset,))

    def test_failed_download_never_replaces_destination(self):
        with patch("scripts.prepare_native_assets.download_url", return_value="https://example.invalid/"), \
             patch("urllib.request.urlopen", return_value=io.BytesIO(b"broken")):
            with self.assertRaisesRegex(ValueError, "下载校验失败"):
                prepare(self.directory)
        self.assertFalse(list(self.directory.iterdir()))

    def test_only_verified_files_are_uploaded(self):
        web = self.directory / "workspace_sources/tool_unrar/web"
        web.mkdir(parents=True)
        (web / "index.html").write_text("<main></main>", encoding="utf-8")
        assets = self.directory / "workspace_wheels"
        assets.mkdir()
        (assets / self.name).write_bytes(self.content)
        (assets / "other-cp311-cp311-x86_64.whl").write_bytes(b"not-allowed")
        workspace_bundle.cache_clear()
        self.addCleanup(workspace_bundle.cache_clear)
        with patch("sys.frozen", True, create=True), patch("sys._MEIPASS", str(self.directory), create=True):
            with zipfile.ZipFile(io.BytesIO(workspace_bundle(False, "cp311-x86_64"))) as bundle:
                self.assertEqual(set(bundle.namelist()), {"tool_unrar/web/index.html", f"wheels/{self.name}"})
                self.assertEqual(bundle.read(f"wheels/{self.name}"), self.content)

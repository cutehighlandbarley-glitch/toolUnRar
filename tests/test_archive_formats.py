"""使用标准库创建真实样本，核对跨格式、特殊文件名、空内容和嵌套解压的最终产物。"""

from __future__ import annotations

import bz2
from dataclasses import replace
import gzip
import io
import lzma
from pathlib import Path
import tarfile
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from tool_unrar.backend import BackendNotFoundError, SevenZipBackend
from tool_unrar.config import DEFAULT_EXTENSIONS
from tool_unrar.models import AppSettings
from tool_unrar.passwords import PasswordBook
from tool_unrar.service import BatchExtractionService


class ArchiveFormatTests(unittest.TestCase):
    def setUp(self):
        try:
            self.service = BatchExtractionService(SevenZipBackend.discover())
        except BackendNotFoundError as error:
            self.skipTest(str(error))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.inbox = self.root / "输入目录"
        self.inbox.mkdir()
        self.output = self.root / "输出目录"
        self.settings = AppSettings(
            self.inbox, (*DEFAULT_EXTENSIONS, ".bz2", ".xz"), self.root / "passwords.txt",
            include_extensionless_files=True, extract_generated_archives=True,
            output_directory=self.output, delete_after_success=True,
        )

    def test_compressed_tar_and_individual_streams_round_trip(self):
        expected = []
        for name, compressor in (("a.tar", ""), ("b.tar.gz", "gz"), ("c.tar.xz", "xz"), ("d.tar.bz2", "bz2")):
            content = ("多层压缩 " + name).encode("utf-8")
            expected.append(content)
            with tarfile.open(self.inbox / name, "w:" + compressor) as package:
                entry = tarfile.TarInfo("子目录/内容.txt")
                entry.size = len(content)
                package.addfile(entry, io.BytesIO(content))
        for name, pack in (("单文件.gz", gzip.compress), ("图档.bz2", bz2.compress), ("文档.xz", lzma.compress)):
            content = ("单个文件 " + name).encode("utf-8")
            expected.append(content)
            (self.inbox / name).write_bytes(pack(content))
        report = self.service.run(self.settings, PasswordBook.from_text(""))
        self.assertEqual((report.total, report.succeeded), (10, 10), report.results)
        self.assertCountEqual([p.read_bytes() for p in self.output.rglob("*") if p.is_file()], expected)
        self.assertFalse(list(self.inbox.iterdir()))

    def test_empty_packages_and_special_names(self):
        for name in ("空包.zip", "只有空目录.zip", "空白文件.zip", "汉字 𠮷😊.zip", "-选项.zip", "@列表.zip", "无后缀"):
            with ZipFile(self.inbox / name, "x", compression=ZIP_DEFLATED) as package:
                if name == "只有空目录.zip":
                    package.writestr("空目录/", b"")
                elif name != "空包.zip":
                    package.writestr("文件.txt", b"" if name == "空白文件.zip" else name.encode("utf-8"))
        settings = replace(self.settings, delete_after_success=False)
        before = {path: path.read_bytes() for path in self.inbox.iterdir()}
        report = self.service.run(settings, PasswordBook.from_text(""))
        self.assertEqual((report.total, report.succeeded), (7, 7), report.results)
        self.assertEqual({path: path.read_bytes() for path in self.inbox.iterdir()}, before)
        self.assertTrue((self.output / "只有空目录/空目录").is_dir())
        self.assertEqual((self.output / "空白文件/文件.txt").read_bytes(), b"")
        for name in ("汉字 𠮷😊.zip", "-选项.zip", "@列表.zip", "无后缀"):
            folder = Path(name).stem if name.endswith(".zip") else name + "_extracted"
            self.assertEqual((self.output / folder / "文件.txt").read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()

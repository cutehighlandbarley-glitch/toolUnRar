"""离线文字识别。只向判定层返回行位置与文字，不缓存画面或调用外部网站。"""

from __future__ import annotations

import asyncio
import io
import os
import shutil
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TextLine:
    text: str
    x: int
    y: int
    width: int
    height: int


def _line(text, rectangles):
    x, y = min(r[0] for r in rectangles), min(r[1] for r in rectangles)
    right = max(r[0] + r[2] for r in rectangles)
    bottom = max(r[1] + r[3] for r in rectangles)
    return TextLine("".join(text.lower().split()), x, y, right - x, bottom - y)


class WindowsReader:
    """单次扫描复用本机中文语言包，同一实例只串行识别。"""

    def __init__(self):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        self.engine = OcrEngine.try_create_from_language(Language("zh-CN"))
        if not self.engine:
            raise RuntimeError("未安装中文识别语言包")

    def read(self, image):
        return asyncio.run(self._read(image))

    async def _read(self, image):
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter

        writer = DataWriter()
        writer.write_bytes(image.convert("RGBA").tobytes("raw", "BGRA"))
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.BGRA8, image.width, image.height, BitmapAlphaMode.IGNORE,
        )
        try:
            result = await self.engine.recognize_async(bitmap)
            lines = []
            for line in result.lines:
                boxes = [w.bounding_rect for w in line.words]
                if boxes:
                    lines.append(_line(line.text, [(b.x, b.y, b.width, b.height) for b in boxes]))
            return lines
        finally:
            bitmap.close()


class TesseractReader:
    """仅向本机子进程传输缩小后的图片，不向命令行传递用户文件路径。"""

    def __init__(self, executable):
        self.executable = executable
        self.env = dict(os.environ, OMP_THREAD_LIMIT="1")
        languages = self._run(["--list-langs"], b"").splitlines()
        if "chi_sim" not in languages:
            raise RuntimeError("未安装简体中文识别数据")
        self.languages = "chi_sim+eng" if "eng" in languages else "chi_sim"

    def _run(self, args, data):
        return subprocess.run(
            [self.executable, *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=12, env=self.env, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.decode("utf-8", "replace")

    def read(self, image):
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        table = self._run(["stdin", "stdout", "-l", self.languages, "--psm", "11", "tsv"], buffer.getvalue())
        return _parse_tsv(table)


def _parse_tsv(table):
    lines = defaultdict(list)
    for row in table.splitlines()[1:]:
        parts = row.split("\t", 11)
        if len(parts) == 12 and parts[0] == "5" and parts[-1].strip():
            lines[tuple(parts[1:5])].append((parts[-1], tuple(map(int, parts[6:10]))))
    return [_line("".join(word for word, _ in cells), [box for _, box in cells]) for cells in lines.values()]


class NativeReader:
    """飞牛原生版复用内存中的语言模型，避免每帧启动一个外部程序。"""

    def __init__(self, directory):
        from tesserocr import PSM, PyTessBaseAPI

        languages = "chi_sim+eng" if (directory / "eng.traineddata").is_file() else "chi_sim"
        self.api = PyTessBaseAPI(path=str(directory), lang=languages, psm=PSM.SPARSE_TEXT)

    def read(self, image):
        try:
            self.api.SetImage(image)
            return _parse_tsv(self.api.GetTSVText(0))
        finally:
            self.api.Clear()


def open_reader():
    if os.name == "nt":
        try:
            return WindowsReader()
        except (ImportError, RuntimeError, OSError):
            pass
    else:
        directory = Path(__file__).resolve().parents[1] / "wheels"
        if (directory / "chi_sim.traineddata").is_file():
            try:
                return NativeReader(directory)
            except (ImportError, RuntimeError, OSError):
                pass
    executable = shutil.which("tesseract")
    if executable:
        try:
            return TesseractReader(executable)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass
    return None

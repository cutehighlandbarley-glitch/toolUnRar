"""按稳定顺序加载密码本，并提供不会泄露密码的元数据。"""

from __future__ import annotations

import locale
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Tuple

from .models import PasswordCandidate
from .settings_file import atomic_text


MAX_PASSWORD_BOOK_BYTES = 512 * 1024


class PasswordBookError(ValueError):
    """密码本无法读取、解析或保存时抛出的异常。"""


def _decode_password_file(data: bytes, path: Path) -> str:
    encodings: List[str] = []
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings.append("utf-16")
    encodings.extend(("utf-8-sig", "gb18030", locale.getpreferredencoding(False)))

    seen = set()
    for encoding in encodings:
        normalized = encoding.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    raise PasswordBookError(
        "无法识别密码本编码，请将文件保存为 UTF-8：{0}".format(path)
    )


def _read_password_data(path: Path) -> bytes:
    """限制单次读取量，避免误选视频或压缩包时读入整个文件。"""

    with path.open("rb") as stream:
        data = stream.read(MAX_PASSWORD_BOOK_BYTES + 1)
    if len(data) > MAX_PASSWORD_BOOK_BYTES:
        raise PasswordBookError("密码本内容不能超过 512 KB")
    return data


def ensure_empty_book(path: Path) -> None:
    """只初始化程序管理的默认密码本，并发启动时不覆盖已有内容。"""

    try:
        if path.is_file():
            return
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError as error:
        if not path.is_file():
            raise PasswordBookError(f"默认密码本位置已被占用，请检查 {path}") from error
    except OSError as error:
        raise PasswordBookError(f"无法创建默认密码本，请检查程序目录的写入权限。{error}") from error


class PasswordBook:
    """保持原始顺序并去重的密码候选集合。

    候选项的实际值不会出现在对象表示、说明文本或常规日志中。空白字符可能属于
    密码，因此读取时会保留；程序只移除换行符并忽略内容为空的行。
    """

    def __init__(self, candidates: Iterable[PasswordCandidate]) -> None:
        self._candidates = tuple(candidates)

    @classmethod
    def from_file(cls, path: Path, include_no_password: bool = True) -> "PasswordBook":
        try:
            data = _read_password_data(Path(path))
        except FileNotFoundError as error:
            raise PasswordBookError("密码本不存在：{0}".format(path)) from error
        except OSError as error:
            raise PasswordBookError("无法读取密码本：{0}".format(error)) from error

        text = _decode_password_file(data, Path(path))
        return cls.from_text(text, include_no_password=include_no_password)

    @classmethod
    def from_text(
        cls, text: str, include_no_password: bool = True
    ) -> "PasswordBook":
        """从网页编辑器文本构造密码候选集合。"""

        if not isinstance(text, str):
            raise PasswordBookError("密码本内容必须是文本")
        if len(text.encode("utf-8")) > MAX_PASSWORD_BOOK_BYTES:
            raise PasswordBookError("密码本内容不能超过 512 KB")
        candidates: List[PasswordCandidate] = []
        seen = set()
        if include_no_password:
            candidates.append(PasswordCandidate(value="", source_line=None))
            seen.add("")

        for line_number, value in enumerate(text.splitlines(), start=1):
            if value == "" or value in seen:
                continue
            if "\x00" in value:
                raise PasswordBookError(
                    "密码本第 {0} 行包含空字符，无法作为命令行参数使用".format(
                        line_number
                    )
                )
            seen.add(value)
            candidates.append(
                PasswordCandidate(value=value, source_line=line_number)
            )
        return cls(candidates)

    def __len__(self) -> int:
        return len(self._candidates)

    def ordered(
        self, preferred: Optional[PasswordCandidate] = None
    ) -> Tuple[PasswordCandidate, ...]:
        if preferred is None or preferred not in self._candidates:
            return self._candidates
        return (preferred,) + tuple(
            candidate for candidate in self._candidates if candidate != preferred
        )

    def __iter__(self) -> Iterator[PasswordCandidate]:
        return iter(self._candidates)


def load_password_text(path: Path) -> str:
    """读取密码本文本，兼容旧编码并统一网页中的换行格式。"""

    password_path = Path(path)
    try:
        data = _read_password_data(password_path)
    except FileNotFoundError:
        return ""
    except OSError as error:
        raise PasswordBookError("无法读取密码本：{0}".format(error)) from error
    text = _decode_password_file(data, password_path)
    PasswordBook.from_text(text, include_no_password=False)
    lines = text.splitlines()
    return "\n".join(lines) + ("\n" if lines else "")


def save_password_text(path: Path, text: str) -> int:
    """校验并以 UTF-8 原子保存网页中编辑的密码本。"""

    if not isinstance(text, str):
        raise PasswordBookError("密码本内容必须是文本")
    lines = text.splitlines()
    normalized_text = "\n".join(lines) + ("\n" if lines else "")
    password_book = PasswordBook.from_text(normalized_text, include_no_password=False)
    password_path = Path(path).expanduser()
    if password_path.is_symlink():
        password_path = password_path.resolve(strict=False)
    try:
        atomic_text(password_path, normalized_text)
    except OSError as error:
        raise PasswordBookError("无法保存密码本：{0}".format(error)) from error
    return len(password_book)

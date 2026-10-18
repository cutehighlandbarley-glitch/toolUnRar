"""对下载附带文档做有界静态解码与链接提取，不执行脚本或访问网络。"""

from __future__ import annotations

import base64
import binascii
import html
import re
from typing import List, Tuple
from urllib.parse import unquote

MAX_STATIC_CHARACTERS = 128 * 1024
MAX_STATIC_LAYERS = 3
MAX_STATIC_BLOCKS = 8
EXPLICIT_LINK = re.compile(r"(?:https?://|ftp://|magnet:\?|ed2k://|(?<![\w@])www\.)[^\s<>\"']+", re.I)
_DOMAIN_ENDINGS = "com|net|org|cc|xyz|top|tv|me|app|su|pw|info|club|site|online|dev|io|co|cn|uk|us|ag|vip|shop|tech"
BARE_DOMAIN = re.compile(
    r"(?<![\w@/\\.-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:" + _DOMAIN_ENDINGS + r")(?![\w.-])(?:/[^\s<>\"']*)?", re.I,
)
_LITERAL = r'''(?P<literal>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')'''
_WRAPPED = re.compile(r"\b(?P<method>unescape|decodeURIComponent|atob)\s*\(\s*" + _LITERAL + r"\s*\)", re.I)
_ESCAPES = re.compile(r'''\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})|([\\/'"nrt]))''')
_PERCENT_UNICODE = re.compile(r"%u([0-9a-fA-F]{4})")
_REFERENCE_HOSTS = frozenset(("w3.org", "www.w3.org", "w3c.org", "www.w3c.org", "schema.org", "www.schema.org"))


def _literal_text(value: str) -> str:
    """只展开固定转义字符，不把字符串当作代码求值。"""

    escapes = {"n": "\n", "r": "\r", "t": "\t"}

    def replace(match: re.Match) -> str:
        if match.group(1) or match.group(2):
            return chr(int(match.group(1) or match.group(2), 16))
        return escapes.get(match.group(3), match.group(3))

    return _ESCAPES.sub(replace, value)


def decode_wrapped_html(value: str) -> Tuple[str, bool]:
    """仅解码字面量包装，限制层数、块数和输出大小，绝不运行 JavaScript。"""

    if len(value) > MAX_STATIC_CHARACTERS:
        return value, False
    current = value
    changed = False
    for _ in range(MAX_STATIC_LAYERS):
        used = 0

        def replace(match: re.Match) -> str:
            nonlocal used
            used += 1
            if used > MAX_STATIC_BLOCKS:
                return match.group(0)
            literal = _literal_text(match.group("literal")[1:-1])
            try:
                if match.group("method").casefold() == "atob":
                    raw = base64.b64decode(literal, validate=True)
                    decoded = raw.decode("utf-8")
                else:
                    decoded = _PERCENT_UNICODE.sub(lambda item: chr(int(item.group(1), 16)), literal)
                    decoded = unquote(decoded, encoding="utf-8", errors="replace")
            except (ValueError, UnicodeError, binascii.Error):
                return match.group(0)
            # 不让恶意孤立代理字符破坏后续 JSON 或报告的 UTF-8 编码。
            decoded = decoded.encode("utf-8", errors="replace").decode("utf-8")
            return decoded if len(decoded) <= MAX_STATIC_CHARACTERS else match.group(0)

        expanded = _WRAPPED.sub(replace, current)
        if len(expanded) > MAX_STATIC_CHARACTERS or expanded == current:
            break
        current = expanded
        changed = True
    return current, changed


def extract_download_links(value: str) -> List[str]:
    """兼容有协议网址和裸域名，排除邮箱、版本号、扩展名及网页标准引用。"""

    text = html.unescape(value)
    result: List[str] = []
    seen = set()
    for pattern in (EXPLICIT_LINK, BARE_DOMAIN):
        for match in pattern.finditer(text):
            link = match.group(0).rstrip(".,;:!?)，。；！）】")
            host = re.sub(r"^(?:https?|ftp)://", "", link, flags=re.I).split("/", 1)[0].casefold()
            if host in _REFERENCE_HOSTS:
                continue
            key = re.sub(r"^(?:https?|ftp)://", "", link, flags=re.I).rstrip("/").casefold()
            if key not in seen:
                seen.add(key)
                result.append(link)
    return result

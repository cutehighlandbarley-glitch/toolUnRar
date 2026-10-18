"""验证附带文档的静态解码、域名边界及资源限制。"""

from __future__ import annotations

import base64
import unittest
from urllib.parse import quote

from tool_unrar.download_text import MAX_STATIC_CHARACTERS, decode_wrapped_html, extract_download_links


class DownloadTextTests(unittest.TestCase):
    def test_domains_explicit_links_and_deduplication(self) -> None:
        links = extract_download_links("https://example.com/ example.com www.other.xyz/help magnet:?xt=urn:btih:123")
        self.assertEqual(links, ["https://example.com/", "www.other.xyz/help", "magnet:?xt=urn:btih:123"])
        self.assertEqual(extract_download_links("找路方式1: example.com，找路方式2: fabu2023.xyz"), ["example.com", "fabu2023.xyz"])

    def test_emails_versions_extensions_and_standard_references_are_not_links(self) -> None:
        self.assertEqual(extract_download_links("mail@example.com mail@www.example.com 1.2.3 v1.0.1 manual.pdf archive.tar.gz \n"
                                               'http://www.w3.org/TR/xhtml1/ https://schema.org/ https://w3c.org/'), [])

    def test_percent_unicode_and_base64_wrappers(self) -> None:
        content = '<p>防迷路</p><a href="https://example.com/">回家</a>'
        for method, literal in (("decodeURIComponent", quote(content)),
                                ("unescape", quote(content).replace("%E9%98%B2", "%u9632")),
                                ("atob", base64.b64encode(content.encode()).decode())):
            with self.subTest(method=method):
                text, changed = decode_wrapped_html(f"document.write({method}('{literal}'))")
                self.assertTrue(changed)
                self.assertIn(content, text)
                self.assertIn("https://example.com/", extract_download_links(text))

    def test_nested_wrappers_are_bounded(self) -> None:
        content = "防迷路 example.com"
        for _ in range(4):
            content = "unescape('" + quote(content, safe="") + "')"
        text, changed = decode_wrapped_html(content)
        self.assertTrue(changed)
        self.assertIn("unescape(", text)
        self.assertNotIn("防迷路", text)

    def test_only_literal_arguments_are_decoded_and_never_executed(self) -> None:
        expression = "atob(fetch('https://example.com/')) + unescape(secret) + document.location='https://example.com/'"
        self.assertEqual(decode_wrapped_html(expression), (expression, False))
        value = r"decodeURIComponent('\x25\u0034\x31')"
        self.assertEqual(decode_wrapped_html(value), ("A", True))

    def test_invalid_encodings_and_long_input_do_not_abort(self) -> None:
        for invalid in ("atob('@@invalid@@')", "atob('/w==')", "unescape(variable)"):
            self.assertEqual(decode_wrapped_html(invalid), (invalid, False))
        too_long = "unescape('%41')" + "x" * MAX_STATIC_CHARACTERS
        self.assertEqual(decode_wrapped_html(too_long), (too_long, False))
        value, changed = decode_wrapped_html("unescape('%uD800')")
        self.assertTrue(changed)
        value.encode("utf-8")

    def test_block_limit_prevents_unbounded_expansion(self) -> None:
        text = " ".join("unescape('%41')" for _ in range(30))
        value, changed = decode_wrapped_html(text)
        self.assertTrue(changed)
        self.assertEqual(value.count("unescape("), 6)
        self.assertLessEqual(len(value), MAX_STATIC_CHARACTERS)

"""网站账号元数据、来源绑定和系统密码保险库测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from tool_unrar.website_auth import (
    WebsiteAccountStore,
    WebsiteAuthError,
    WebsiteCredentialVault,
    normalize_website_origin,
)


class MemoryCredentialVault:
    """在单元测试中模拟不回显密码的系统保险库。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.values = {}

    def status(self) -> dict:
        return {
            "available": True,
            "backend": "memory",
            "label": "测试保险库",
        }

    def save(self, origin: str, password: str) -> None:
        self.values[origin] = password

    def load(self, origin: str) -> str:
        if origin not in self.values:
            raise WebsiteAuthError("该网站尚未保存密码")
        return self.values[origin]

    def has(self, origin: str) -> bool:
        return origin in self.values

    def delete(self, origin: str) -> None:
        self.values.pop(origin, None)


class WebsiteAccountTests(unittest.TestCase):
    def test_origin_is_https_and_drops_paths(self) -> None:
        self.assertEqual(
            normalize_website_origin("https://Example.COM:443/path?q=1"),
            "https://example.com",
        )
        with self.assertRaisesRegex(WebsiteAuthError, "HTTPS"):
            normalize_website_origin("http://example.com/login")
        with self.assertRaisesRegex(WebsiteAuthError, "用户名或密码"):
            normalize_website_origin("https://name:secret@example.com/")
        with self.assertRaisesRegex(WebsiteAuthError, "443"):
            normalize_website_origin("https://example.com:8443/")

    def test_account_metadata_never_contains_password(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            vault = MemoryCredentialVault(root / "cipher.json")
            store = WebsiteAccountStore(root / "accounts.json", vault)

            saved = store.save_account(
                {
                    "origin": "https://example.com/private/page",
                    "username": "reader@example.com",
                    "password": "very-secret-password",
                    "adapter": "b2_jwt",
                }
            )
            overview = store.overview()
            account, password = store.credentials_for_url(
                "https://example.com/article"
            )
            metadata = (root / "accounts.json").read_text(encoding="utf-8")

            self.assertEqual(saved["account"]["origin"], "https://example.com")
            self.assertNotIn("password", saved["account"])
            self.assertNotIn("very-secret-password", metadata)
            self.assertNotIn("very-secret-password", str(overview))
            self.assertTrue(overview["accounts"][0]["has_password"])
            self.assertEqual(account.username, "reader@example.com")
            self.assertEqual(password, "very-secret-password")

            store.save_account(
                {
                    "origin": "https://example.com",
                    "username": "renamed-user",
                    "password": "",
                    "adapter": "http_basic",
                }
            )
            updated, unchanged_password = store.credentials_for_url(
                "https://example.com/next"
            )
            self.assertEqual(updated.username, "renamed-user")
            self.assertEqual(updated.adapter, "http_basic")
            self.assertEqual(unchanged_password, "very-secret-password")

            store.delete_account("https://example.com")
            self.assertIsNone(store.credentials_for_url("https://example.com"))

    @unittest.skipUnless(sys.platform == "win32", "只在 Windows 验证 DPAPI")
    def test_windows_dpapi_persists_only_ciphertext(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "website_credentials.json"
            vault = WebsiteCredentialVault(path)
            password = "中文-password-123"

            vault.save("https://example.com", password)

            self.assertEqual(vault.load("https://example.com"), password)
            content = path.read_text(encoding="utf-8")
            self.assertNotIn(password, content)
            self.assertNotIn("example.com", content)
            vault.delete("https://example.com")
            self.assertFalse(vault.has("https://example.com"))


if __name__ == "__main__":
    unittest.main()

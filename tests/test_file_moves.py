"""验证不覆盖重命名的系统分支、错误传播和不支持时的回退信号。"""

import ctypes
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import tool_unrar.file_moves as file_moves


class FileMovePlatformTests(unittest.TestCase):
    def test_linux_rename_uses_encoded_paths_and_no_replace_flag(self):
        function = Mock(return_value=0)
        source, destination = Path("中文源文件"), Path("中文目标文件")
        with patch.object(file_moves, "_PLATFORM", "linux"), patch.object(file_moves, "_linux_rename_function", return_value=function):
            file_moves.rename_no_replace(source, destination)
        function.assert_called_once_with(-100, os.fsencode(source), -100, os.fsencode(destination), 1)

    def test_linux_existing_target_error_is_not_treated_as_unsupported(self):
        function = Mock(return_value=-1)
        with patch.object(file_moves, "_PLATFORM", "linux"), \
                patch.object(file_moves, "_linux_rename_function", return_value=function), \
                patch.object(ctypes, "get_errno", return_value=errno.EEXIST), self.assertRaises(FileExistsError):
            file_moves.rename_no_replace(Path("源"), Path("目标"))

    def test_linux_unsupported_filesystem_requests_copy_fallback(self):
        for error in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            with self.subTest(error=error), patch.object(file_moves, "_PLATFORM", "linux"), \
                    patch.object(file_moves, "_linux_rename_function", return_value=Mock(return_value=-1)), \
                    patch.object(ctypes, "get_errno", return_value=error), self.assertRaises(NotImplementedError):
                file_moves.rename_no_replace(Path("源"), Path("目标"))

    def test_linux_missing_native_function_requests_copy_fallback(self):
        with patch.object(file_moves, "_PLATFORM", "linux"), \
                patch.object(file_moves, "_linux_rename_function", return_value=None), self.assertRaises(NotImplementedError):
            file_moves.rename_no_replace(Path("源"), Path("目标"))

    def test_native_move_preserves_existing_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, destination = Path(temporary) / "源.txt", Path(temporary) / "目标.txt"
            source.write_bytes(b"source")
            destination.write_bytes(b"keep")
            try:
                with self.assertRaises(FileExistsError):
                    file_moves.rename_no_replace(source, destination)
            except NotImplementedError as error:
                self.skipTest(str(error))
            self.assertEqual(source.read_bytes(), b"source")
            self.assertEqual(destination.read_bytes(), b"keep")

    def test_other_platforms_request_verified_copy(self):
        with patch.object(file_moves, "_PLATFORM", "other"), self.assertRaises(NotImplementedError):
            file_moves.rename_no_replace(Path("源"), Path("目标"))

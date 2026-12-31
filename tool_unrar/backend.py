"""定义解压后端抽象，并提供跨平台的 7-Zip 实现。"""

from __future__ import annotations

import locale
import os
import platform
import shutil
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import List, Optional

from .archive_checks import seven_zip_totals
from .models import (
    CancellationToken,
    CommandResult,
    OverwriteMode,
    PasswordCandidate,
    PasswordCheck,
    PasswordCheckStatus,
)
from .process_utils import background_process_options
from .process_output import read_tool_output
from .progress import report_archive


class BackendNotFoundError(RuntimeError):
    pass


class ArchiveBackend(ABC):
    """压缩工具的策略接口。"""

    requires_totals = False

    @abstractmethod
    def test_password(
        self,
        archive: Path,
        candidate: PasswordCandidate,
        cancellation: CancellationToken,
    ) -> PasswordCheck:
        raise NotImplementedError

    @abstractmethod
    def extract(
        self,
        archive: Path,
        destination: Path,
        candidate: PasswordCandidate,
        overwrite_mode: OverwriteMode,
        cancellation: CancellationToken,
    ) -> CommandResult:
        raise NotImplementedError


class SevenZipBackend(ArchiveBackend):
    """供 Windows、Linux 和 macOS 共用的 7-Zip 后端。"""

    requires_totals = True

    _WRONG_PASSWORD_MARKERS = (
        "wrong password",
        "password is incorrect",
        "incorrect password",
        "can not open encrypted archive",
        "cannot open encrypted archive",
        "data error in encrypted file",
    )
    _FATAL_MARKERS = (
        "is not archive",
        "can not open file as archive",
        "cannot open file as archive",
        "unexpected end of data",
        "the system cannot find the file",
        "no such file or directory",
        "无法启动 7-zip",
    )

    def __init__(self, executable: Path) -> None:
        self.executable = Path(executable).resolve()

    @staticmethod
    def _compatible_executable(path: Path, system: str) -> bool:
        """跳过跨平台仓库中不适用的二进制，保留系统包装脚本和原生版本。"""

        if system == "Windows":
            return True
        try:
            with path.open("rb") as stream:
                header = stream.read(20)
        except OSError:
            # 仅有执行权限时交由操作系统决定能否运行。
            return True
        if not header.startswith(b"\x7fELF"):
            return True
        if system == "Darwin" or len(header) < 20:
            return False
        machine = int.from_bytes(header[18:20], "little" if header[5] == 1 else "big")
        architectures = {
            62: {"x86_64", "amd64"},
            183: {"aarch64", "arm64"},
        }
        return machine not in architectures or platform.machine().lower() in architectures[machine]

    @classmethod
    def discover(
        cls,
        explicit_path: Optional[Path] = None,
        application_directory: Optional[Path] = None,
    ) -> "SevenZipBackend":
        """依次从显式配置、程序目录和 ``PATH`` 中查找 7-Zip。"""

        app_directory = application_directory or Path(__file__).resolve().parent.parent
        candidates: List[Path] = []

        if explicit_path is not None:
            explicit = Path(explicit_path).expanduser()
            candidates.append(explicit)
            located = shutil.which(str(explicit_path))
            if located:
                candidates.append(Path(located))

        system_name = platform.system()
        local_names = {
            "Windows": ("7z.exe", "7zz.exe"),
            "Linux": ("7zzs", "7zz", "7z"),
            "Darwin": ("7zz", "7z"),
        }.get(system_name, ("7zz", "7z"))
        candidates.extend(app_directory / name for name in local_names)

        if system_name == "Windows":
            for environment_name in ("ProgramFiles", "ProgramFiles(x86)"):
                program_files = os.environ.get(environment_name)
                if program_files:
                    candidates.append(Path(program_files) / "7-Zip" / "7z.exe")

        for command_name in ("7zz", "7z", "7za"):
            located = shutil.which(command_name)
            if located:
                candidates.append(Path(located))

        seen = set()
        unusable: List[str] = []
        incompatible: List[str] = []
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except (OSError, RuntimeError):
                continue
            key = str(resolved).casefold() if system_name == 'Windows' else str(resolved)
            if key in seen:
                continue
            seen.add(key)
            if not resolved.is_file():
                continue
            if system_name != "Windows" and not os.access(str(resolved), os.X_OK):
                unusable.append(str(resolved))
                continue
            if not cls._compatible_executable(resolved, system_name):
                incompatible.append(str(resolved))
                continue
            return cls(resolved)

        if explicit_path is not None:
            detail = "配置的路径不可用：{0}".format(explicit_path)
        else:
            detail = "未在程序目录或 PATH 中找到 7z/7zz"
        if unusable:
            detail += "；以下文件缺少执行权限：{0}".format(", ".join(unusable))
        if incompatible:
            detail += "；以下文件与本机架构不匹配：" + ", ".join(incompatible)
        help_text = "请安装适配本机的 7-Zip 或指定可执行文件路径。"
        if system_name == "Linux" and unusable and not incompatible:
            help_text = "请检查执行权限，或安装适配本机的 7-Zip。"
        raise BackendNotFoundError(f"找不到可用的 7-Zip。{detail}。{help_text}")

    def test_password(
        self,
        archive: Path,
        candidate: PasswordCandidate,
        cancellation: CancellationToken,
    ) -> PasswordCheck:
        result = self._run(
            command="t",
            archive=archive,
            candidate=candidate,
            cancellation=cancellation,
        )
        message = self._diagnostic(result.output)
        if result.cancelled:
            return PasswordCheck(PasswordCheckStatus.CANCELLED, "操作已取消")

        if result.return_code == 0:
            return PasswordCheck(PasswordCheckStatus.MATCH, totals=result.totals)
        if result.return_code == 1:
            return PasswordCheck(PasswordCheckStatus.FATAL, "7-Zip 测试存在警告，已保留源压缩包。" + message)
        lowered = result.output.casefold()
        if any(marker in lowered for marker in self._WRONG_PASSWORD_MARKERS):
            return PasswordCheck(PasswordCheckStatus.MISMATCH, message)
        if any(marker in lowered for marker in self._FATAL_MARKERS):
            return PasswordCheck(
                PasswordCheckStatus.FATAL,
                message or "压缩包无法打开或不是有效的压缩文件",
            )
        # 某些压缩格式遇到错误密码时只报告笼统的数据错误，因此继续遍历密码本。
        return PasswordCheck(PasswordCheckStatus.MISMATCH, message)

    def extract(
        self,
        archive: Path,
        destination: Path,
        candidate: PasswordCandidate,
        overwrite_mode: OverwriteMode,
        cancellation: CancellationToken,
    ) -> CommandResult:
        try:
            destination.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            return CommandResult(
                return_code=7,
                output="无法创建输出目录：{0}".format(error),
            )
        return self._run(
            command="x",
            archive=archive,
            candidate=candidate,
            cancellation=cancellation,
            destination=destination,
            overwrite_mode=overwrite_mode,
        )

    def _run(
        self,
        command: str,
        archive: Path,
        candidate: PasswordCandidate,
        cancellation: CancellationToken,
        destination: Optional[Path] = None,
        overwrite_mode: OverwriteMode = OverwriteMode.SKIP,
    ) -> CommandResult:
        arguments = [
            str(self.executable),
            command,
            "-y",
            "-bb0",
            "-sccUTF-8",
            "-spd",
            "-bsp2",
            "-bse1",
        ]
        if candidate.value:
            arguments.append("-p" + candidate.value)
        if destination is not None:
            arguments.extend(
                ("-o" + str(destination), overwrite_mode.seven_zip_switch)
            )
        arguments.extend(("--", str(archive)))

        try:
            process = subprocess.Popen(
                arguments,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **background_process_options(),
            )
        except OSError as error:
            return CommandResult(
                return_code=7,
                output="无法启动 7-Zip：{0}".format(error),
            )

        stage = "正在测试压缩包" if command == "t" else "正在解压文件"
        try:
            output, cancelled = read_tool_output(
                process, cancellation, lambda percent: report_archive(stage, percent),
            )
        except OSError as error:
            return CommandResult(return_code=7, output=str(error))
        decoded = self._decode_output(output)
        return CommandResult(
            return_code=process.returncode if process.returncode is not None else 255,
            output=self._redact(decoded, candidate),
            cancelled=cancelled,
            totals=None if cancelled else seven_zip_totals(decoded),
        )

    @staticmethod
    def _decode_output(output: bytes) -> str:
        for encoding in ("utf-8", locale.getpreferredencoding(False), "gb18030"):
            try:
                return output.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
        return output.decode("utf-8", errors="replace")

    @staticmethod
    def _redact(output: str, candidate: PasswordCandidate) -> str:
        if candidate.value and candidate.value in output:
            return output.replace(candidate.value, "******")
        return output

    @staticmethod
    def _diagnostic(output: str) -> str:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if not lines:
            return ""
        message = " | ".join(lines[-3:])
        if len(message) > 500:
            return message[:497] + "..."
        return message

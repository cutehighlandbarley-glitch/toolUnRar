"""命令行入口，并负责按平台决定是否启动本机网页。"""

from __future__ import annotations

import argparse
import platform
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Optional, Sequence, Tuple

from . import __version__
from .backend import BackendNotFoundError, SevenZipBackend
from .config import (
    DEFAULT_CONFIG_PATH,
    ConfigError,
    load_settings,
    normalize_excluded_extensions,
    normalize_extensions,
    settings_from_mapping,
    validate_for_run,
    with_overrides,
)
from .models import (
    AppSettings,
    CancellationToken,
    EventKind,
    ExtractionEvent,
    OverwriteMode,
    ResultStatus,
)
from .passwords import PasswordBook, PasswordBookError, ensure_empty_book
from .path_selection import absolute_path
from .scanner import ArchiveScanner
from .managed_paths import cli_paths
from .service import BatchExtractionService, scan_configured_targets
from .web_app import WebAppError


def build_parser() -> argparse.ArgumentParser:
    """创建命令行参数解析器。"""

    parser = argparse.ArgumentParser(
        prog="toolUnRar.py",
        description="递归扫描压缩包，并按历史成功统计智能排序后尝试密码本。",
        epilog="大目录盘点和清单清理请运行 toolUnRar.py --cleanup-review --help。",
    )
    parser.add_argument(
        "target",
        nargs="*",
        help="一个或多个待扫描文件夹或压缩文件",
    )
    parser.add_argument(
        "--config",
        metavar="FILE",
        help="JSON 配置文件，默认读取程序目录下的 config.json",
    )
    parser.add_argument(
        "--extensions",
        metavar="LIST",
        help="后缀列表，使用逗号、分号或空格分隔，例如 .rar,.zip,.7z",
    )
    parser.add_argument(
        "--exclude-extensions",
        metavar="LIST",
        help="不解压的后缀列表；优先于 --extensions，例如 .zip,.tar.gz",
    )
    extensionless_group = parser.add_mutually_exclusive_group()
    extensionless_group.add_argument(
        "--include-extensionless",
        "--extensionless",
        dest="include_extensionless_files",
        action="store_true",
        default=None,
        help="识别并解压没有文件后缀的压缩包",
    )
    extensionless_group.add_argument(
        "--no-include-extensionless",
        dest="include_extensionless_files",
        action="store_false",
        help="忽略没有文件后缀的文件",
    )
    parser.add_argument("--password-file", metavar="FILE", help="密码本路径")
    parser.add_argument("--seven-zip", metavar="FILE", help="7z/7zz 可执行文件路径")
    parser.add_argument("--output-dir", metavar="DIR", help="统一输出根目录")
    parser.add_argument("--password-origin-url", metavar="URL", help="关联已解析网页，优先尝试该网页的解压密码")
    for field, help_text in (
        ("workflow_cleanup", "解压后按本地样本库精确清理垃圾"),
        ("workflow_flatten", "解压后提取单文件夹内容到上一级"),
        ("workflow_empty", "解压后逐层清理空子目录"),
    ):
        group = parser.add_mutually_exclusive_group()
        option = field.replace("_", "-")
        group.add_argument("--" + option, dest=field, action="store_true", default=None, help=help_text)
        group.add_argument("--no-" + option, dest=field, action="store_false", help="关闭：" + help_text)
    parser.add_argument(
        "--overwrite",
        choices=tuple(mode.value for mode in OverwriteMode),
        help="同名文件处理方式：skip、rename 或 overwrite",
    )

    recursive_group = parser.add_mutually_exclusive_group()
    recursive_group.add_argument(
        "--recursive", dest="recursive", action="store_true", default=None
    )
    recursive_group.add_argument(
        "--no-recursive", dest="recursive", action="store_false"
    )

    generated_group = parser.add_mutually_exclusive_group()
    generated_group.add_argument(
        "--extract-generated-archives",
        "--extract-nested",
        dest="extract_generated_archives",
        action="store_true",
        default=None,
        help="继续解压本轮解压产生的新压缩包",
    )
    generated_group.add_argument(
        "--no-extract-generated-archives",
        dest="extract_generated_archives",
        action="store_false",
        help="不继续处理解压产生的新压缩包",
    )

    folder_group = parser.add_mutually_exclusive_group()
    folder_group.add_argument(
        "--archive-dir",
        dest="extract_to_subdirectory",
        action="store_true",
        default=None,
        help="每个压缩包解压到同名文件夹",
    )
    folder_group.add_argument(
        "--same-dir",
        dest="extract_to_subdirectory",
        action="store_false",
        help="直接解压到压缩包所在目录或对应输出目录",
    )

    empty_group = parser.add_mutually_exclusive_group()
    empty_group.add_argument(
        "--try-no-password",
        dest="try_empty_password",
        action="store_true",
        default=None,
        help="将无密码加入候选并参与智能排序",
    )
    empty_group.add_argument(
        "--no-empty-password",
        dest="try_empty_password",
        action="store_false",
        help="不尝试无密码解压",
    )

    delete_group = parser.add_mutually_exclusive_group()
    delete_group.add_argument(
        "--delete-after-success",
        dest="delete_after_success",
        action="store_true",
        default=None,
        help="成功后删除源压缩包；分卷包会删除整组分卷",
    )
    delete_group.add_argument(
        "--keep-archives",
        dest="delete_after_success",
        action="store_false",
        help="保留源压缩包",
    )

    links_group = parser.add_mutually_exclusive_group()
    links_group.add_argument(
        "--follow-symlinks",
        dest="follow_symlinks",
        action="store_true",
        default=None,
        help="扫描符号链接指向的目录",
    )
    links_group.add_argument(
        "--no-follow-symlinks",
        dest="follow_symlinks",
        action="store_false",
    )

    interface_group = parser.add_mutually_exclusive_group()
    interface_group.add_argument(
        "--web",
        "--gui",
        dest="web",
        action="store_true",
        help="启动本机网页；--gui 作为兼容别名保留",
    )
    interface_group.add_argument(
        "--cli", action="store_true", help="在 Windows 上也强制使用命令行"
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="启动网页服务但不自动打开浏览器",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="本机网页端口；0 表示自动选择可用端口",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="只扫描并列出压缩包，不执行解压"
    )
    parser.add_argument(
        "--verbose", action="store_true", help="显示每次密码尝试的进度，不显示密码内容"
    )
    maintenance = parser.add_mutually_exclusive_group()
    maintenance.add_argument("--check-update", action="store_true", help="检查 GitHub 最新正式版，不处理文件")
    maintenance.add_argument("--download-update", action="store_true", help="检查更新并下载、核验匹配的 EXE 或 ZIP，不自动安装")
    maintenance.add_argument(
        "--self-test", action="store_true", help="用临时文件验证本机服务、解压与历史，不读取已有配置"
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + __version__
    )
    return parser


def _resolved_path(value: Optional[str]) -> Optional[Path]:
    if value is None:
        return None
    return absolute_path(Path(value))


def _resolved_paths(values: Sequence[str]) -> Optional[Tuple[Path, ...]]:
    if not values:
        return None
    return tuple(absolute_path(Path(value)) for value in values)


def _load_merged_settings(args: argparse.Namespace) -> Tuple[AppSettings, Path]:
    config_path = (
        Path(args.config).expanduser().resolve()
        if args.config
        else DEFAULT_CONFIG_PATH
    )
    if args.config or config_path.exists():
        settings = load_settings(config_path)
    else:
        settings = settings_from_mapping({}, config_path.parent)
    extensions = (
        normalize_extensions(args.extensions) if args.extensions is not None else None
    )
    excluded_extensions = (
        normalize_excluded_extensions(args.exclude_extensions)
        if args.exclude_extensions is not None
        else None
    )
    seven_zip = Path(args.seven_zip).expanduser() if args.seven_zip else None
    settings = with_overrides(
        settings,
        target_paths=_resolved_paths(args.target),
        extensions=extensions,
        excluded_extensions=excluded_extensions,
        include_extensionless_files=args.include_extensionless_files,
        password_file=_resolved_path(args.password_file),
        seven_zip_path=seven_zip,
        output_directory=_resolved_path(args.output_dir),
        extract_to_subdirectory=args.extract_to_subdirectory,
        recursive=args.recursive,
        extract_generated_archives=args.extract_generated_archives,
        try_empty_password=args.try_empty_password,
        overwrite_mode=args.overwrite,
        delete_after_success=args.delete_after_success,
        follow_symlinks=args.follow_symlinks,
        password_origin_url=args.password_origin_url,
        workflow_cleanup=args.workflow_cleanup,
        workflow_flatten=args.workflow_flatten,
        workflow_empty=args.workflow_empty,
    )
    return settings, config_path


def _print_event(event: ExtractionEvent, verbose: bool) -> None:
    """把服务层事件转换为简洁且不会泄露密码的终端输出。"""

    if event.kind is EventKind.SCAN_STARTED:
        print("正在扫描压缩包……")
    elif event.kind is EventKind.SCAN_WARNING:
        print("[警告] {0}".format(event.message), file=sys.stderr)
    elif event.kind is EventKind.SCAN_COMPLETED:
        print(event.message)
    elif event.kind is EventKind.ARCHIVES_DISCOVERED:
        print("  {0}".format(event.message))
    elif event.kind is EventKind.ARCHIVE_STARTED:
        print("[{0}/{1}] {2}".format(event.current, event.total, event.message))
    elif event.kind is EventKind.ARCHIVE_PROGRESS and verbose and event.phase is not None:
        percent = "" if event.phase.percent is None else f" {event.phase.percent}%"
        print(f"  {event.message}{percent}，已用 {event.phase.elapsed:g} 秒", flush=True)
    elif event.kind is EventKind.PASSWORD_ATTEMPT and verbose:
        print("  尝试 {0}：{1}".format(event.attempt, event.message))
    elif event.kind is EventKind.ARCHIVE_COMPLETED and event.result is not None:
        marker = {
            ResultStatus.SUCCESS: "成功",
            ResultStatus.FAILED: "失败",
            ResultStatus.CANCELLED: "取消",
        }[event.result.status]
        print("  [{0}] {1}".format(marker, event.result.message))
        if (
            event.result.status is ResultStatus.SUCCESS
            and event.result.output_directory is not None
        ):
            print("  输出：{0}".format(event.result.output_directory))


def _run_dry_scan(settings: AppSettings, managed: tuple[Path, ...] = ()) -> int:
    targets = settings.scan_targets
    if not targets:
        raise ConfigError("请至少添加并启用一个待扫描路径")
    for target in targets:
        if not target.exists():
            raise ConfigError("目标路径不存在：{0}".format(target))
    result = scan_configured_targets(settings, scanner=ArchiveScanner(), managed_paths=managed)
    for warning in result.warnings:
        print("[警告] {0}".format(warning), file=sys.stderr)
    print("找到 {0} 个压缩包：".format(len(result.archives)))
    for archive in result.archives:
        print(archive)
    return 0


def _run_output_workflow(settings: AppSettings, summary, cancellation: CancellationToken, directory: Path, config_path: Path) -> None:
    """命令行复用同一套整理步骤，不启动服务或依赖桌面环境。"""

    from .folder_tools import FolderToolService
    from .junk_library import JunkLibrary
    from .local_tools import LocalFileTools, OperationJournal
    from .web_app import CleanupWebController
    from .workflows import OutputWorkflow
    from .settings_file import SettingsFile

    if summary.interrupted or not any((settings.workflow_cleanup, settings.workflow_flatten, settings.workflow_empty)):
        return
    journal = OperationJournal(directory / "file_operations.sqlite3")
    config = SettingsFile(config_path)
    config.migrate_legacy()
    library = JunkLibrary(directory / "junk_library.sqlite3", directory / "junk_files", config.section("junk"))
    protected = (*cli_paths(config_path, settings.password_file), *library.managed_paths())
    cleanup = CleanupWebController(config.section("cleanup"), library, managed_paths=protected)
    tools = LocalFileTools(journal, library.get_quarantine_directory, protected)
    folder_tools = FolderToolService(journal=journal, excluded_paths=protected)
    task = SimpleNamespace(cancellation=cancellation, append_event=lambda event: print("  [自动处理] " + event["message"]))
    OutputWorkflow(cleanup, folder_tools, tools).run(task, settings, summary)


def _run_cli(settings: AppSettings, verbose: bool, dry_run: bool, config_path: Optional[Path] = None) -> int:
    active_config = config_path or DEFAULT_CONFIG_PATH
    managed = cli_paths(active_config, settings.password_file)
    if dry_run:
        return _run_dry_scan(settings, managed)
    validate_for_run(settings)
    backend = SevenZipBackend.discover(settings.seven_zip_path)
    password_book = PasswordBook.from_file(
        settings.password_file,
        include_no_password=settings.try_empty_password,
    )
    cancellation = CancellationToken()
    summary = BatchExtractionService(backend, config_path=active_config, protected_output_paths=managed).run(
        settings=settings,
        password_book=password_book,
        cancellation=cancellation,
        callback=lambda event: _print_event(event, verbose),
    )
    _run_output_workflow(settings, summary, cancellation, active_config.parent, active_config)
    print(
        "完成：共处理 {0} 个，成功 {1} 个，失败 {2} 个，取消 {3} 个。".format(
            summary.total, summary.succeeded, summary.failed, summary.cancelled
        )
    )
    return summary.exit_code


def _run_web(
    settings: AppSettings,
    config_path: Path,
    port: int,
    open_browser: bool,
    *,
    fallback_if_port_in_use: bool,
) -> int:
    from .web_app import launch_web_ui

    launch_web_ui(
        settings=settings,
        config_path=config_path,
        port=port,
        open_browser=open_browser,
        fallback_if_port_in_use=fallback_if_port_in_use,
    )
    return 0


def _check_update(config_path: Path, download: bool) -> int:
    from .github_releases import ReleaseError
    from .software_updates import SoftwareUpdates

    updates = SoftwareUpdates(config_path)
    try:
        state = updates.check()
        if state["error"]:
            print(state["error"], file=sys.stderr)
            return 2
        print(f"当前版本 v{__version__}，最新正式版 v{state['latest']}")
        print(state["release_url"])
        if not state["available"]:
            print("当前无需更新")
        elif download:
            path = updates.download_latest(state["latest"])
            print(f"SHA-256 核验通过，更新包已保存到 {path}")
        else:
            print("有新版本可用，可使用 --download-update 下载并核验")
        return 0
    except ReleaseError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError):
        print("更新未完成，请检查网络与目录权限，当前程序保持不变", file=sys.stderr)
        return 2
    finally:
        updates.close()


def main(argv: Optional[Sequence[str]] = None, *, fallback_if_port_in_use: bool = False) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["--cleanup-review"]:
        from .cleanup_review import main as review_main
        return review_main(arguments[1:])
    parser = build_parser()
    args = parser.parse_args(arguments)
    if args.self_test:
        from .self_check import run_self_check
        return run_self_check()
    if args.check_update or args.download_update:
        return _check_update(Path(args.config).expanduser() if args.config else DEFAULT_CONFIG_PATH,
                             args.download_update)
    try:
        settings, config_path = _load_merged_settings(args)
        should_open_web = args.web or (
            platform.system() == "Windows"
            and not args.cli
            and not args.target
            and not args.dry_run
        )
        if (should_open_web or (not args.dry_run and settings.scan_targets)) and (
            args.password_file is None and settings.password_file == config_path.parent / "passwords.txt"
        ):
            ensure_empty_book(settings.password_file)
        if should_open_web:
            return _run_web(
                settings,
                config_path,
                port=args.port,
                open_browser=not args.no_browser,
                fallback_if_port_in_use=fallback_if_port_in_use,
            )
        return _run_cli(settings, args.verbose, args.dry_run, config_path)
    except (
        ConfigError,
        PasswordBookError,
        BackendNotFoundError,
        WebAppError,
    ) as error:
        print("错误：{0}".format(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n操作已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

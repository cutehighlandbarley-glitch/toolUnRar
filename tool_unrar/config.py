"""负责 JSON 配置的加载、校验与保存。"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple, Union

from .settings_file import SETTINGS_SECTIONS, SettingsFile
from .models import AppSettings, OverwriteMode
from .path_selection import disabled_paths_from_data, input_path


def application_directory() -> Path:
    """返回源码目录或打包后 EXE 所在目录。"""

    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


PROJECT_DIRECTORY = application_directory()
DEFAULT_CONFIG_PATH = PROJECT_DIRECTORY / "config.json"
DEFAULT_PASSWORD_PATH = PROJECT_DIRECTORY / "passwords.txt"
MAX_TARGET_PATHS = 50
DEFAULT_EXTENSIONS = (
    ".rar",
    ".zip",
    ".7z",
    ".001",
    ".tar",
    ".gz",
    ".tar.gz",
)
DEFAULT_EXCLUDED_EXTENSIONS: Tuple[str, ...] = (
    ".crdownload",
    ".download",
    ".torrent",
    ".aria2",
    ".part",
    ".!ut",
    ".apk",
    ".exe",
    ".img",
    ".iso",
    ".jar",
    ".msi",
    ".tmp",
    ".whl",
)

_KNOWN_FIELDS = {
    "target_path",
    "target_paths",
    "disabled_target_paths",
    "extensions",
    "excluded_extensions",
    "include_extensionless_files",
    "password_file",
    "seven_zip_path",
    "output_directory",
    "extract_to_subdirectory",
    "recursive",
    "extract_generated_archives",
    "try_empty_password",
    "overwrite_mode",
    "delete_after_success",
    "follow_symlinks",
    "password_origin_url",
    "workflow_cleanup",
    "workflow_flatten",
    "workflow_empty",
}


class ConfigError(ValueError):
    """配置无法解析或未通过校验时抛出的异常。"""


def default_settings() -> AppSettings:
    return AppSettings(
        target_path=None,
        extensions=DEFAULT_EXTENSIONS,
        password_file=DEFAULT_PASSWORD_PATH,
        target_paths=(),
        excluded_extensions=DEFAULT_EXCLUDED_EXTENSIONS,
    )


def _normalize_extension_list(
    value: Union[str, Iterable[str]],
    field_name: str,
    required: bool,
) -> Tuple[str, ...]:
    """规范化一个后缀字段，并按需要允许空列表。"""

    if isinstance(value, str):
        raw_items = re.split(r"[,;\s]+", value)
    else:
        try:
            raw_items = list(value)
        except TypeError as error:
            raise ConfigError(
                "{0} 必须是后缀文本或文本列表".format(field_name)
            ) from error

    normalized = []
    seen = set()
    for raw_item in raw_items:
        if not isinstance(raw_item, str):
            raise ConfigError(
                "{0} 中的每个后缀都必须是字符串".format(field_name)
            )
        item = raw_item.strip().lower()
        if not item:
            continue
        if any(character in item for character in ("/", "\\", "*", "?")):
            raise ConfigError("无效后缀：{0}".format(raw_item))
        if not item.startswith("."):
            item = "." + item
        if item not in seen:
            seen.add(item)
            normalized.append(item)

    if required and not normalized:
        raise ConfigError("至少需要配置一个文件后缀")
    # 优先匹配较长后缀，确保生成输出名称时 .tar.gz 不会被 .gz 抢先匹配。
    return tuple(sorted(normalized, key=lambda suffix: (-len(suffix), suffix)))


def normalize_extensions(value: Union[str, Iterable[str]]) -> Tuple[str, ...]:
    """规范化需要解压的后缀列表。"""

    return _normalize_extension_list(value, "extensions", required=True)


def normalize_excluded_extensions(
    value: Union[str, Iterable[str]],
) -> Tuple[str, ...]:
    """规范化允许为空的不解压后缀列表。"""

    return _normalize_extension_list(
        value,
        "excluded_extensions",
        required=False,
    )


def _optional_path(value: Any, base_directory: Path, field_name: str) -> Optional[Path]:
    if value is None or value == "":
        return None
    if not isinstance(value, (str, os.PathLike)):
        raise ConfigError("{0} 必须是路径字符串".format(field_name))
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base_directory / path
    # 保存用户选择的路径，扫描时再按链接开关处理，避免意外改写链接目标。
    return input_path(path)


def _required_path(value: Any, base_directory: Path, field_name: str) -> Path:
    result = _optional_path(value, base_directory, field_name)
    if result is None:
        raise ConfigError("{0} 不能为空".format(field_name))
    return result


def normalize_target_paths(
    value: Any,
    base_directory: Path,
    field_name: str = "target_paths",
) -> Tuple[Path, ...]:
    """解析、去重并限制待扫描路径列表。"""

    if value is None:
        return ()
    if isinstance(value, str):
        raw_items = value.splitlines()
    elif isinstance(value, os.PathLike):
        raw_items = [value]
    else:
        try:
            raw_items = list(value)
        except TypeError as error:
            raise ConfigError(
                "{0} 必须是路径文本或路径文本列表".format(field_name)
            ) from error

    normalized = []
    seen = set()
    for raw_item in raw_items:
        if not isinstance(raw_item, (str, os.PathLike)):
            raise ConfigError(
                "{0} 中的每一项都必须是路径字符串".format(field_name)
            )
        item = raw_item.strip() if isinstance(raw_item, str) else raw_item
        path = _optional_path(item, base_directory, field_name)
        if path is None:
            continue
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        if len(normalized) >= MAX_TARGET_PATHS:
            raise ConfigError(
                "待扫描路径最多允许配置 {0} 个".format(MAX_TARGET_PATHS)
            )
        seen.add(key)
        normalized.append(path)
    return tuple(normalized)


def _boolean(data: Mapping[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError("{0} 必须是 true 或 false".format(key))
    return value


def settings_from_mapping(
    data: Mapping[str, Any],
    base_directory: Path,
    defaults: Optional[AppSettings] = None,
) -> AppSettings:
    unknown = sorted(set(data) - _KNOWN_FIELDS)
    if unknown:
        raise ConfigError("未知配置项：{0}".format(", ".join(unknown)))

    # 自定义配置目录独立保存密码本，避免空配置意外读取另一份安装中的内容。
    base = defaults or replace(default_settings(), password_file=base_directory / DEFAULT_PASSWORD_PATH.name)
    extensions_value = data.get("extensions", base.extensions)
    excluded_extensions_value = data.get(
        "excluded_extensions", base.excluded_extensions
    )
    overwrite_value = data.get("overwrite_mode", base.overwrite_mode.value)
    try:
        overwrite_mode = OverwriteMode(overwrite_value)
    except (TypeError, ValueError) as error:
        raise ConfigError("overwrite_mode 必须是 skip、rename 或 overwrite") from error

    if "target_paths" in data:
        targets = normalize_target_paths(data["target_paths"], base_directory)
    elif "target_path" in data:
        target = _optional_path(data["target_path"], base_directory, "target_path")
        targets = (target,) if target is not None else ()
    else:
        targets = base.configured_targets
    try:
        disabled_targets = disabled_paths_from_data(data.get("disabled_target_paths", base.disabled_target_paths), base_directory)
    except ValueError as error:
        raise ConfigError(str(error)) from error
    target = targets[0] if targets else None
    origin_url = data.get("password_origin_url", base.password_origin_url)
    if not isinstance(origin_url, str) or len(origin_url) > 4096:
        raise ConfigError("密码来源网页必须是网址文本，最长 4096 字符")
    password_file = (
        _required_path(data["password_file"], base_directory, "password_file")
        if "password_file" in data
        else base.password_file
    )
    seven_zip_path = (
        _optional_path(data["seven_zip_path"], base_directory, "seven_zip_path")
        if "seven_zip_path" in data
        else base.seven_zip_path
    )
    output_directory = (
        _optional_path(data["output_directory"], base_directory, "output_directory")
        if "output_directory" in data
        else base.output_directory
    )

    return AppSettings(
        target_path=target,
        extensions=normalize_extensions(extensions_value),
        password_file=password_file,
        target_paths=targets,
        disabled_target_paths=disabled_targets,
        excluded_extensions=normalize_excluded_extensions(
            excluded_extensions_value
        ),
        include_extensionless_files=_boolean(
            data,
            "include_extensionless_files",
            base.include_extensionless_files,
        ),
        seven_zip_path=seven_zip_path,
        output_directory=output_directory,
        extract_to_subdirectory=_boolean(
            data, "extract_to_subdirectory", base.extract_to_subdirectory
        ),
        recursive=_boolean(data, "recursive", base.recursive),
        extract_generated_archives=_boolean(
            data,
            "extract_generated_archives",
            base.extract_generated_archives,
        ),
        try_empty_password=_boolean(
            data, "try_empty_password", base.try_empty_password
        ),
        overwrite_mode=overwrite_mode,
        delete_after_success=_boolean(
            data, "delete_after_success", base.delete_after_success
        ),
        follow_symlinks=_boolean(data, "follow_symlinks", base.follow_symlinks),
        password_origin_url=origin_url.strip(),
        workflow_cleanup=_boolean(data, "workflow_cleanup", base.workflow_cleanup),
        workflow_flatten=_boolean(data, "workflow_flatten", base.workflow_flatten),
        workflow_empty=_boolean(data, "workflow_empty", base.workflow_empty),
    )


def load_settings(config_path: Optional[Path] = None) -> AppSettings:
    """从 JSON 加载配置；未传入路径时返回默认配置。"""

    if config_path is None:
        return default_settings()
    path = Path(config_path).expanduser().resolve()
    try:
        raw_data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as error:
        raise ConfigError("配置文件不存在：{0}".format(path)) from error
    except UnicodeDecodeError as error:
        raise ConfigError(f"配置文件需要使用 UTF-8 编码，请检查 {path}") from error
    except json.JSONDecodeError as error:
        raise ConfigError(
            "配置文件 JSON 格式错误（第 {0} 行，第 {1} 列）：{2}".format(
                error.lineno, error.colno, error.msg
            )
        ) from error
    except OSError as error:
        raise ConfigError("无法读取配置文件：{0}".format(error)) from error

    if not isinstance(raw_data, dict):
        raise ConfigError("配置文件最外层必须是 JSON 对象")
    for name in SETTINGS_SECTIONS & raw_data.keys():
        if not isinstance(raw_data[name], dict):
            raise ConfigError(f"配置区段 {name} 必须是 JSON 对象")
    return settings_from_mapping({key: value for key, value in raw_data.items()
                                  if key not in SETTINGS_SECTIONS}, path.parent)


def with_overrides(settings: AppSettings, **overrides: Any) -> AppSettings:
    """用命令行或界面的非空参数覆盖不可变配置对象。"""

    values = {key: value for key, value in overrides.items() if value is not None}
    if "extensions" in values:
        values["extensions"] = normalize_extensions(values["extensions"])
    if "excluded_extensions" in values:
        values["excluded_extensions"] = normalize_excluded_extensions(
            values["excluded_extensions"]
        )
    if "target_paths" in values:
        targets = normalize_target_paths(values["target_paths"], Path.cwd())
        values["target_paths"] = targets
        values["target_path"] = targets[0] if targets else None
    elif "target_path" in values:
        target = _optional_path(values["target_path"], Path.cwd(), "target_path")
        values["target_path"] = target
        values["target_paths"] = (target,) if target is not None else ()
    if "disabled_target_paths" in values:
        values["disabled_target_paths"] = disabled_paths_from_data(values["disabled_target_paths"], Path.cwd())
    if "overwrite_mode" in values and not isinstance(
        values["overwrite_mode"], OverwriteMode
    ):
        values["overwrite_mode"] = OverwriteMode(values["overwrite_mode"])
    return replace(settings, **values)


def validate_scan_targets(settings: AppSettings) -> None:
    """正式运行和只读预览共用相同的输入、输出范围检查。"""

    targets = settings.scan_targets
    if not targets:
        raise ConfigError("请至少添加并启用一个待扫描路径")
    if len(settings.configured_targets) > MAX_TARGET_PATHS:
        raise ConfigError("待扫描路径最多允许配置 {0} 个".format(MAX_TARGET_PATHS))
    for target in targets:
        if not target.exists():
            raise ConfigError("目标路径不存在：{0}".format(target))
        if not target.is_dir() and not target.is_file():
            raise ConfigError("目标路径不是文件或文件夹：{0}".format(target))
    if settings.output_directory is not None and settings.output_directory.exists():
        if not settings.output_directory.is_dir():
            raise ConfigError(
                "输出路径存在但不是文件夹：{0}".format(settings.output_directory)
            )


def validate_for_run(settings: AppSettings) -> None:
    validate_scan_targets(settings)
    if not settings.password_file.is_file():
        raise ConfigError("密码本不存在：{0}".format(settings.password_file))


def _portable_path(path: Optional[Path], config_directory: Path) -> str:
    if path is None:
        return ""
    try:
        return str(input_path(path).relative_to(input_path(config_directory)))
    except ValueError:
        return str(path)


def settings_to_mapping(settings: AppSettings, config_directory: Path) -> Dict[str, Any]:
    targets = settings.configured_targets
    return {
        "target_path": _portable_path(
            targets[0] if targets else None,
            config_directory,
        ),
        "target_paths": [
            _portable_path(target, config_directory) for target in targets
        ],
        "disabled_target_paths": [_portable_path(path, config_directory) for path in settings.disabled_target_paths],
        "extensions": list(settings.extensions),
        "excluded_extensions": list(settings.excluded_extensions),
        "include_extensionless_files": settings.include_extensionless_files,
        "password_file": _portable_path(settings.password_file, config_directory),
        "seven_zip_path": _portable_path(settings.seven_zip_path, config_directory),
        "output_directory": _portable_path(
            settings.output_directory, config_directory
        ),
        "extract_to_subdirectory": settings.extract_to_subdirectory,
        "recursive": settings.recursive,
        "extract_generated_archives": settings.extract_generated_archives,
        "try_empty_password": settings.try_empty_password,
        "overwrite_mode": settings.overwrite_mode.value,
        "delete_after_success": settings.delete_after_success,
        "follow_symlinks": settings.follow_symlinks,
        "password_origin_url": settings.password_origin_url,
        "workflow_cleanup": settings.workflow_cleanup,
        "workflow_flatten": settings.workflow_flatten,
        "workflow_empty": settings.workflow_empty,
    }


def save_settings(settings: AppSettings, config_path: Path) -> None:
    file = SettingsFile(config_path)
    try:
        with file.edit() as document:
            document.update(settings_to_mapping(settings, file.path.parent))
    except (OSError, ValueError) as error:
        raise ConfigError("无法保存配置文件：{0}".format(error)) from error

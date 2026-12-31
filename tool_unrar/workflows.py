"""把成功输出目录的样本清理、单文件提取和空目录整理串联起来。"""

from pathlib import Path

from .models import ResultStatus
from .local_tools import plain_path
from .path_selection import PathExclusions


class OutputWorkflow:
    """各步骤独立启用，失败只记录步骤错误，不改写真实解压结果。"""

    def __init__(self, cleanup, folder_tools, local_tools) -> None:
        self.cleanup = cleanup
        self.folder_tools = folder_tools
        self.local_tools = local_tools

    def run(self, task, settings, summary) -> None:
        if not any((settings.workflow_cleanup, settings.workflow_flatten, settings.workflow_empty)):
            return
        def emit(message, failed=False):
            event = {"kind": "workflow_failed" if failed else "workflow_step", "message": message}
            task.append_event(event)
            recorder = getattr(task, "record_workflow_event", None)
            if recorder is not None:
                try:
                    recorder(event)
                except Exception as error:
                    task.append_event({"kind": "workflow_failed", "message": "无法保存自动整理步骤记录：{0}".format(error)})
        roots = tuple(dict.fromkeys(item.output_directory for item in summary.results
                                    if item.status is ResultStatus.SUCCESS and item.output_is_new and item.output_directory is not None and item.output_directory.is_dir()))
        roots = tuple(dict.fromkeys((*roots, *(Path(value) for value in getattr(task, "workflow_outputs", []) if Path(value).is_dir()))))
        allowed = []
        excluded = PathExclusions(settings.disabled_target_paths)
        for path in roots:
            if excluded.contains(path):
                continue
            try:
                path = plain_path(path)
                if path.parent == path:
                    raise ValueError("不自动整理磁盘根目录")
                allowed.append(path)
            except ValueError as error:
                emit("跳过输出目录：{0}".format(error), True)
        roots = tuple(allowed)
        roots = tuple(path for path in roots if not any(parent != path and parent in path.parents for parent in roots))
        failed_archives = {str(item.archive) for item in summary.results if item.status is not ResultStatus.SUCCESS}
        failed_archives.update(getattr(task, "workflow_failures", []))
        def execute(label, action):
            if task.cancellation.is_cancelled:
                emit("已停止后续自动处理")
                return
            try:
                result = action()
                emit("{0}：完成 {1} 项，失败 {2} 项".format(label, result.get("succeeded", result.get("moved", 0)), result.get("failed", 0)), bool(result.get("failed", 0)))
            except Exception as error:
                emit("{0}未完成：{1}".format(label, error), True)
        if roots and settings.workflow_cleanup:
            execute("精确垃圾样本清理", lambda: self.cleanup.clean_learned_outputs(roots, excluded_paths=settings.disabled_target_paths))
        def empty():
            total = failed = 0
            for _ in range(32):
                targets = [str(path) for path in roots if path.is_dir()]
                if not targets or task.cancellation.is_cancelled:
                    break
                scan = self.local_tools.scan({"mode": "empty", "target_paths": targets, "disabled_target_paths": [str(path) for path in settings.disabled_target_paths]})
                ids = [item["id"] for item in scan["candidates"]]
                if not ids:
                    break
                result = self.local_tools.apply({"scan_id": scan["scan_id"], "selected_ids": ids})
                total += result["succeeded"]
                failed += result["failed"]
                if not result["succeeded"]:
                    break
            return {"succeeded": total, "failed": failed}
        if roots and settings.workflow_flatten and settings.workflow_empty:
            execute("整理前清理空子目录", empty)
        if roots and settings.workflow_flatten:
            def flatten():
                total = failed = 0
                for _ in range(32):
                    targets = [str(path) for path in roots if path.is_dir()]
                    if not targets or task.cancellation.is_cancelled:
                        break
                    scan = self.folder_tools.scan({"target_paths": targets, "disabled_target_paths": [str(path) for path in settings.disabled_target_paths], "recursive": True, "include_roots": settings.extract_to_subdirectory, "naming_mode": "file", "conflict_mode": "rename"})
                    # 保留失败压缩包的位置，历史中的精准重试仍可找到原文件。
                    ids = [item["id"] for item in scan["candidates"]
                           if not any(Path(item["source"]) == Path(failed)
                                      or Path(item["source"]) in Path(failed).parents
                                      for failed in failed_archives)]
                    if not ids:
                        break
                    result = self.folder_tools.apply({"scan_id": scan["scan_id"], "selected_ids": ids})
                    total += result["moved"]
                    failed += result["failed"]
                    if not result["moved"]:
                        break
                return {"moved": total, "failed": failed}
            execute("单文件夹提取", flatten)
        if settings.workflow_empty:
            execute("空目录清理", empty)

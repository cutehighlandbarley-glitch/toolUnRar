// 各种任务共用任务栏。接回时只读取原任务，仍由原功能渲染具体结果。
window.WorkspaceActivity = (() => {
  const strip = document.getElementById("workspace-activity");
  const recordMode = document.getElementById("workspace-records-mode");
  const recordViews = [...document.querySelectorAll("[data-workspace-records]")];
  const entries = new Map();
  const modes = {
    "/api/cleanup/scan": ["cleanup", "cleanup-progress", "扫描垃圾文件", (id) => scanCleanup(false, id)],
    "/api/cleanup/clean": ["cleanup", "cleanup-progress", "清理选中项", (id) => cleanSelected(id)],
    "/api/folder-tools/scan": ["tools", "folder-tool-progress", "扫描可提取文件夹", (id) => scanFolderTool(id)],
    "/api/folder-tools/apply": ["tools", "folder-tool-progress", "提取文件夹内容", (id) => applyFolderTool(id)],
    "/api/local-tools/scan": ["tools", "local-tools-progress", "扫描整理候选", (id) => scanLocalTools(id)],
    "/api/local-tools/apply": ["tools", "local-tools-progress", "执行文件整理", (id) => applyLocalTools(id)],
    "/api/file-analysis/scan": ["tools", "file-analysis-progress", "分析目录空间", (id) => scanFileAnalysis(id)],
    "/api/file-analysis/hash": ["tools", "file-analysis-progress", "校验文件", (id) => hashFileAnalysis(id)],
    "/api/monitor/scan": ["extract", "monitor-progress", "检查监控目录", (id) => scanMonitor(id)],
    "/api/netdisk/scan": ["netdisk", "netdisk-scan-progress", "读取网页链接", (id) => scanNetdisk(id)],
  };
  let supported = true;

  function showRecords(feature = "") {
    recordMode.value = feature;
    const current = activeFeatureName();
    for (const view of recordViews) {
      const name = view.dataset.workspaceRecords;
      view.hidden = name !== (recordMode.value || current);
      view.toggleAttribute("data-other-task", name !== current);
    }
    WorkspaceLayout.refreshViewport();
  }

  function readRecords(feature) {
    showRecords(feature);
    if (feature && applicationStarted) ensureFeatureLoaded(feature).catch((error) => toast(error.message, "error"));
  }

  recordMode.addEventListener("change", () => readRecords(recordMode.value));

  function setEntry(panelId, feature, label, detail) {
    let button = entries.get(panelId);
    if (!detail) {
      button?.remove();
      entries.delete(panelId);
    } else {
      if (!button) {
        button = document.createElement("button");
        button.type = "button";
        button.className = "workspace-activity-item";
        button.append(document.createElement("strong"), document.createElement("small"));
        button.addEventListener("click", () => {
          readRecords(feature === activeFeatureName() ? "" : feature);
          WorkspaceLayout.reveal(document.getElementById(panelId));
        });
        entries.set(panelId, button);
        strip.append(button);
      }
      const [title, status] = button.children;
      if (title.textContent !== label) title.textContent = label;
      if (status.textContent !== detail) status.textContent = detail;
    }
    strip.hidden = entries.size === 0;
  }

  function updateOperation(panel, snapshot) {
    const mode = modes[panel.dataset.operationKind];
    if (!mode) return;
    const [feature, panelId, label] = mode;
    setEntry(panelId, feature, label, snapshot.state === "running" ? panel._progressNodes.count.textContent : "");
  }

  function updateExtraction() {
    const count = elements.progressValue.textContent;
    setEntry("task-title", "extract", "批量解压", extractionRunning
      ? `${elements.taskState.textContent} · ${count}` : "");
  }

  function updateTransfer(detail = "") {
    setEntry("netdisk-task-log", "netdisk", "网盘转存", detail);
  }

  async function restore() {
    let data;
    try { data = await api("/api/workspace-activity"); }
    catch (error) { if (error.status === 404) supported = false; return; }

    const seen = new Set();
    let active = null;
    if (data.transfer_task_id) {
      seen.add("netdisk-scan-progress");
      followNetdiskTask(data.transfer_task_id);
      active = ["netdisk", "netdisk-task-log"];
    }
    for (const item of data.operations || []) {
      const mode = modes[item.kind];
      if (!mode) continue;
      const [feature, panelId, , follow] = mode;
      if (seen.has(panelId)) continue;
      seen.add(panelId);
      if (document.getElementById(panelId).dataset.operationId) continue;
      follow(item.id);
      if (item.state === "running") active = [feature, panelId];
    }
    if (active && !extractionRunning) {
      switchFeature(active[0]);
      WorkspaceLayout.reveal(document.getElementById(active[1]), { behavior: "instant", block: "nearest" });
    }
  }

  return { showRecords, updateOperation, updateExtraction, updateTransfer, restore, get supported() { return supported; } };
})();

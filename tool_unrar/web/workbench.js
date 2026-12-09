// 队列、文件工具和备份独立组织，复用本机请求、提示和任务展示。
const workbench = {
  queueTimer: null, queueRequest: null, queue: null,
  scan: null, visible: 100, selected: new Map(), keepers: new Map(),
  busy: false, backupBusy: false, backups: null,
};
const workbenchNode = (id) => document.getElementById(id);

function setLocalToolState(message, state = "idle") {
  const status = workbenchNode("local-tools-state");
  status.textContent = message;
  status.dataset.state = state;
}

function workbenchElement(tag, text, className = "") {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function workbenchPost(url, data = {}) {
  return api(url, { method: "POST", body: JSON.stringify(data) });
}

function workbenchButton(text, action, disabled = false) {
  const button = workbenchElement("button", text, "button button-secondary");
  button.type = "button";
  button.disabled = disabled;
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await action(); } catch (error) { toast(error.message, "error"); }
    finally { if (button.isConnected) button.disabled = disabled; }
  });
  return button;
}

function workbenchPath(parent, label, path) {
  const field = workbenchElement("div", undefined, "workbench-path");
  field.append(workbenchElement("small", label), workbenchElement("code", path || "无"));
  parent.append(field);
}

function adoptQueueTask(taskId, showActive = false) {
  if (!taskId || extractionRunning) return;
  if (pollTimer !== null) window.clearTimeout(pollTimer);
  window.RemoteExtraction?.showLocalTask();
  currentTaskId = taskId;
  lastSequence = 0;
  localPollFailures = 0;
  taskCurrent = 0;
  taskTotal = 0;
  clearLog();
  resetSummary();
  setRunning(true);
  setTaskState("正在读取任务进度", "running");
  setLiveLogActivity("正在读取任务进度", "running");
  setProgress(0, 0, "正在读取任务进度");
  if (showActive && activeFeatureName() !== "extract") switchFeature("extract");
  if (showActive) WorkspaceLayout.showPane("results");
  return pollTask();
}

async function loadQueueOverview(showActive = false) {
  if (workbench.queueRequest) return workbench.queueRequest;
  workbench.queueRequest = (async () => {
    const data = await api("/api/queue");
    workbench.queue = data;
    const labels = { queued: "排队中", preparing: "准备中", running: "运行中", pausing: "准备暂停", paused: "已暂停", interrupted: "上次运行中断", completed: "已完成", cancelled: "已停止，可续跑", error: "任务异常", removed: "已移出队列" };
    const list = workbenchNode("queue-list");
    list.replaceChildren();
    const unfinished = data.tasks.filter((task) => ["queued", "interrupted", "paused", "pausing", "running", "preparing", "cancelled"].includes(task.state));
    workbenchNode("queue-count").textContent = unfinished.length ? `${unfinished.length} 项待完成 · 文件级进度保存在本机` : "运行中也可以追加目录";
    const entryCount = workbenchNode("queue-entry-count");
    entryCount.hidden = unfinished.length === 0;
    entryCount.textContent = `${unfinished.length} 项`;
    for (const task of data.tasks) {
      const row = workbenchElement("article", undefined, "workbench-item");
      const heading = workbenchElement("div", undefined, "workbench-item-heading");
      heading.append(workbenchElement("strong", labels[task.state] || task.state), workbenchElement("small", formatTimestamp(task.updated_at)));
      row.append(heading);
      const activePaths = new Set(task.active_target_paths || task.target_paths);
      for (const path of task.target_paths) workbenchPath(row, activePaths.has(path) ? "扫描位置" : "已关闭 · 不扫描", path);
      row.append(workbenchElement("p", task.initialized ? `已记录 ${task.completed} 项 · 成功 ${task.succeeded} · 失败 ${task.failed} · 待处理 ${task.remaining}` : "尚未开始扫描，将在执行时读取文件和最新密码本"));
      for (const event of task.workflow_events || []) row.append(workbenchElement("p", event.message, event.kind === "workflow_failed" ? "workbench-error" : ""));
      if (task.error) row.append(workbenchElement("p", task.error, "workbench-error"));
      if (["queued", "interrupted", "cancelled", "error", "paused", "pausing"].includes(task.state)) {
        row.append(workbenchButton("继续此任务", async () => {
          const result = await workbenchPost("/api/queue/resume", { task_id: task.id });
          await loadQueueOverview();
          adoptQueueTask(result.task_id);
          toast(result.message);
        }));
      }
      if (["queued", "interrupted", "cancelled", "error"].includes(task.state)) row.append(workbenchButton("移出队列", async () => {
        const result = await workbenchPost("/api/queue/remove", { task_id: task.id });
        await loadQueueOverview();
        toast(result.message);
      }));
      list.append(row);
    }
    if (!data.tasks.length) list.append(workbenchElement("p", "暂无队列任务，开始解压或在上方追加目录。", "workbench-empty"));
    const active = data.tasks.find((task) => ["preparing", "running", "pausing", "paused"].includes(task.state));
    workbenchNode("queue-pause").disabled = !active || ["paused", "pausing"].includes(active.state);
    await adoptQueueTask(data.active_task_id, showActive);
    updateWorkbenchTools();
    return data;
  })();
  try { return await workbench.queueRequest; } finally { workbench.queueRequest = null; }
}
window.loadQueueOverview = loadQueueOverview;

async function pollWorkbenchQueue(showActive = false) {
  try { await loadQueueOverview(showActive); } catch { /* 服务中断由统一连接条显示，不重复弹出提示。 */ }
  const busy = workbench.queue?.active_task_id || workbench.queue?.tasks?.some((task) => task.state === "queued");
  workbench.queueTimer = window.setTimeout(pollWorkbenchQueue, busy ? 1800 : 8000);
}

workbenchNode("queue-add").addEventListener("click", async () => {
  const button = workbenchNode("queue-add");
  button.disabled = true;
  try {
    folderEditors.queue.commitDraft();
    const paths = folderEditors.queue.values;
    folderEditors.queue.requireActive();
    queuePathsBusy = true;
    updateFolderEditorControls();
    if (passwordBookAddRequest) await passwordBookAddRequest;
    await workbenchPost("/api/queue/enqueue", { ...readSettings(), target_paths: paths, disabled_target_paths: folderEditors.queue.disabledValues });
    folderEditors.queue.setValues([]);
    saveQueuePathDraft();
    await loadQueueOverview();
    toast("已加入队列，将按顺序处理");
  } catch (error) { toast(error.message, "error"); }
  finally { button.disabled = false; queuePathsBusy = false; updateFolderEditorControls(); }
});

workbenchNode("queue-pause").addEventListener("click", async () => {
  try {
    if (!workbench.queue?.active_task_id) throw new Error("当前没有正在运行的任务");
    await workbenchPost("/api/queue/pause", { task_id: workbench.queue.active_task_id });
    await loadQueueOverview();
    toast("当前压缩包完成后暂停");
  } catch (error) { toast(error.message, "error"); }
});
workbenchNode("queue-resume").addEventListener("click", async () => {
  try {
    const result = await workbenchPost("/api/queue/resume");
    await loadQueueOverview();
    adoptQueueTask(result.task_id);
    toast(result.message);
  } catch (error) { toast(error.message, "error"); }
});
workbenchNode("queue-refresh").addEventListener("click", () => loadQueueOverview().catch((error) => toast(error.message, "error")));

const fileToolSelector = workbenchNode("local-tools-mode");
const fileToolTabButtons = [...document.querySelectorAll("[data-file-tool-tab]")];
let batchToolMode = "duplicates";

function syncFileToolTabs() {
  const value = fileToolSelector.value;
  for (const tab of fileToolTabButtons) {
    const active = tab.dataset.fileToolTab === value;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
  }
}

fileToolTabButtons.forEach((tab, index) => {
  tab.addEventListener("click", () => {
    if (fileToolSelector.disabled || fileToolSelector.value === tab.dataset.fileToolTab) return;
    fileToolSelector.value = tab.dataset.fileToolTab;
    fileToolSelector.dispatchEvent(new Event("change"));
  });
  tab.addEventListener("keydown", (event) => {
    let next = -1;
    if (event.key === "ArrowRight") next = (index + 1) % fileToolTabButtons.length;
    else if (event.key === "ArrowLeft") next = (index - 1 + fileToolTabButtons.length) % fileToolTabButtons.length;
    if (next < 0) return;
    event.preventDefault();
    fileToolTabButtons[next].focus();
    fileToolTabButtons[next].click();
  });
});

function fileToolGroup(mode = fileToolSelector.value) {
  return ["flatten", "analysis"].includes(mode) ? mode : "batch";
}

function renderFileToolMode() {
  const feature = activeFeatureName();
  const group = fileToolGroup();
  syncFileToolTabs();
  document.querySelectorAll("[data-file-tool-input], [data-file-tool-result]").forEach((panel) => {
    panel.hidden = (panel.dataset.fileToolInput || panel.dataset.fileToolResult) !== group;
  });
  document.getElementById("workspace-more-button").hidden = feature === "tools" && group !== "flatten";
  const resultContent = document.querySelector("#workspace-records .workspace-result-content");
  if (resultContent) resultContent.scrollTop = 0;
  WorkspaceLayout.showResults(feature, feature === "tools" ? group : feature);
  WorkspaceLayout.refreshViewport();
}

function selectFileToolForResult(panel) {
  const section = panel?.closest("[data-file-tool-result]");
  if (!section) return;
  fileToolSelector.value = section.dataset.fileToolResult === "batch" ? batchToolMode : section.dataset.fileToolResult;
  fileToolSelector.dispatchEvent(new Event("change"));
}

function fileToolPrimaryAction() {
  return workbenchNode({ flatten: "folder-tool-scan", batch: "local-tools-scan", analysis: "file-analysis-scan" }[fileToolGroup()]);
}

function readLocalToolSettings() {
  return {
    target_paths: folderEditors.tools.values, mode: batchToolMode,
    disabled_target_paths: folderEditors.tools.disabledValues,
    find: workbenchNode("local-rename-find").value, replacement: workbenchNode("local-rename-replacement").value,
    prefix: workbenchNode("local-rename-prefix").value, numbering: workbenchNode("local-rename-numbering").checked,
  };
}

function invalidateLocalToolPreview(message = "目录或开关已更改，请重新扫描。") {
  workbench.scan = null;
  workbench.selected.clear();
  workbench.keepers.clear();
  workbenchNode("local-tools-more").hidden = true;
  workbenchNode("local-tools-progress").hidden = true;
  workbenchNode("local-tools-preview").replaceChildren();
  workbenchNode("local-tools-summary").textContent = message;
  setLocalToolState("等待扫描");
  updateWorkbenchTools();
}

function selectedLocalTools() {
  const ids = [], keepers = {};
  for (const checkbox of workbenchNode("local-tools-preview").querySelectorAll(".local-item-selected:checked")) {
    if (workbench.scan?.mode === "duplicates") {
      const group = workbench.scan.groups.find((item) => item.id === checkbox.value);
      const keeper = workbenchNode("local-tools-preview").querySelector(`input[name="keeper-${group.id}"]:checked`)?.value;
      keepers[group.id] = keeper;
      ids.push(...group.files.filter((file) => file.id !== keeper).map((file) => file.id));
    } else ids.push(checkbox.value);
  }
  return { selected_ids: ids, keepers };
}

function updateWorkbenchTools() {
  localToolsBusy = workbench.busy;
  updateFolderEditorControls();
  workbenchNode("local-rename-fields").hidden = fileToolSelector.value !== "rename";
  workbenchNode("local-tools-scan").disabled = workbench.busy || analysisBusy || folderToolBusy || extractionRunning || cleanupBusy;
  const count = selectedLocalTools().selected_ids.length;
  workbenchNode("local-tools-apply").disabled = workbench.busy || extractionRunning || cleanupBusy || analysisBusy || !workbench.scan || !count;
  elements.folderToolScan.disabled = folderToolBusy || workbench.busy || analysisBusy || extractionRunning || cleanupBusy;
  workbenchNode("local-tools-apply").textContent = workbench.scan?.mode === "duplicates" ? `隔离选中副本 (${count})` : `执行选中项目 (${count})`;
  workbenchNode("local-tools-select-all").disabled = workbench.busy || !workbench.scan;
  workbenchNode("local-tools-preview").querySelectorAll("input").forEach((input) => { input.disabled = workbench.busy; });
  workbenchNode("local-tools-more").disabled = workbench.busy;
  fileToolSelector.disabled = workbench.busy || folderToolBusy || analysisBusy;
  for (const tab of fileToolTabButtons) tab.disabled = fileToolSelector.disabled;
  workbenchNode("local-history-list").querySelectorAll(".local-undo-button").forEach((button) => { button.disabled = workbench.busy || extractionRunning; });
  if (typeof updateFileAnalysisControls === "function") updateFileAnalysisControls();
  const backupOpen = workbenchNode("backup-open");
  if (backupOpen) backupOpen.hidden = Boolean(window.SshWorkspace?.active);
}

function renderLocalToolPreview() {
  const list = workbenchNode("local-tools-preview");
  list.replaceChildren();
  const scan = workbench.scan;
  if (!scan) return;
  const duplicate = scan.mode === "duplicates";
  const items = duplicate ? scan.groups : scan.candidates;
  for (const item of items.slice(0, workbench.visible)) {
    const row = workbenchElement("article", undefined, "workbench-item");
    const label = workbenchElement("label", undefined, "workbench-item-heading");
    const checkbox = workbenchElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "local-item-selected";
    checkbox.value = item.id;
    checkbox.checked = workbench.selected.get(item.id) === true;
    checkbox.addEventListener("change", () => {
      workbench.selected.set(item.id, checkbox.checked);
      updateWorkbenchTools();
    });
    label.append(checkbox, workbenchElement("strong", duplicate ? `${item.files.length} 个内容相同的文件 · 每份 ${formatBytes(item.size)}` : getPathBasename(item.source)));
    row.append(label);
    if (duplicate) {
      row.append(workbenchElement("small", "选择要保留的一份，其余选中副本移入垃圾文件夹。"));
      for (const file of item.files) {
        const choice = workbenchElement("label", undefined, "duplicate-file-choice");
        const radio = workbenchElement("input");
        radio.type = "radio";
        radio.name = `keeper-${item.id}`;
        radio.value = file.id;
        radio.checked = file.id === (workbench.keepers.get(item.id) || item.keeper_id);
        radio.addEventListener("change", () => {
          workbench.keepers.set(item.id, file.id);
          updateWorkbenchTools();
        });
        choice.append(radio, workbenchElement("code", file.source));
        row.append(choice);
      }
    } else {
      workbenchPath(row, "原位置", item.source);
      workbenchPath(row, "目标", item.destination || "删除空目录，可恢复目录结构");
    }
    list.append(row);
  }
  if (!items.length) list.append(workbenchElement("p", "没有符合条件的项目，未修改任何文件。", "workbench-empty"));
  workbenchNode("local-tools-more").hidden = items.length <= workbench.visible;
  workbenchNode("local-tools-summary").textContent = `共 ${items.length} ${duplicate ? "组" : "项"}，显示前 ${Math.min(workbench.visible, items.length)} ${duplicate ? "组" : "项"}。仅执行已展示并选中的项目，展开更多不会自动选中。${scan.truncated ? "扫描达到上限，请缩小范围。" : ""}${(scan.warnings || []).join("；")}`;
  updateWorkbenchTools();
}

fileToolSelector.addEventListener("change", () => {
  if (fileToolGroup() === "batch") {
    if (batchToolMode !== fileToolSelector.value) {
      batchToolMode = fileToolSelector.value;
      invalidateLocalToolPreview("工具已切换，请重新扫描。");
    }
    workbenchNode("local-tools-title").textContent = fileToolSelector.selectedOptions[0].textContent + "结果";
    workbenchNode("local-tools-hint").textContent = batchToolMode === "duplicates"
      ? "核对每组保留的文件，选中的副本会移入垃圾文件夹。"
      : "先扫描，核对并勾选项目后执行。";
  }
  renderFileToolMode();
  updateWorkbenchTools();
});
workbenchNode("local-rename-fields").addEventListener("input", () => {
  if (workbench.scan?.mode === "rename") invalidateLocalToolPreview("命名规则已更改，请重新扫描。");
});
workbenchNode("local-tools-more").addEventListener("click", () => { workbench.visible += 100; renderLocalToolPreview(); });
workbenchNode("local-tools-select-all").addEventListener("click", () => {
  workbenchNode("local-tools-preview").querySelectorAll(".local-item-selected").forEach((checkbox) => {
    checkbox.checked = true;
    workbench.selected.set(checkbox.value, true);
  });
  updateWorkbenchTools();
});
async function scanLocalTools(resumeId = "") {
  if (workbench.busy) return;
  if (!resumeId) {
    try { folderEditors.tools.commitDraft(); folderEditors.tools.requireActive(); } catch (error) { toast(error.message, "error"); return; }
  }
  workbench.busy = true;
  workbench.scan = null;
  workbench.selected.clear();
  workbench.keepers.clear();
  updateWorkbenchTools();
  setLocalToolState("正在扫描", "running");
  try {
    if (!resumeId) await flushSharedFolderSave();
    workbench.scan = await runWorkspaceOperation("/api/local-tools/scan", "local-tools-progress", resumeId,
      resumeId ? null : readLocalToolSettings());
    if (resumeId) {
      batchToolMode = workbench.scan.mode;
      if (fileToolGroup() === "batch") selectFileToolForResult(workbenchNode("batch-tools-panel"));
    }
    workbench.visible = 100;
    const items = workbench.scan.mode === "duplicates" ? workbench.scan.groups : workbench.scan.candidates;
    items.slice(0, workbench.visible).forEach((item) => workbench.selected.set(item.id, true));
    renderLocalToolPreview();
    setLocalToolState("预览已就绪", "success");
  } catch (error) {
    setLocalToolState("扫描失败", "error");
    workbenchNode("local-tools-preview").replaceChildren();
    workbenchNode("local-tools-summary").textContent = error.message;
    toast(error.message, "error");
  } finally { workbench.busy = false; updateWorkbenchTools(); }
}
workbenchNode("local-tools-scan").addEventListener("click", () => scanLocalTools());
async function applyLocalTools(resumeId = "") {
  if (workbench.busy || (!resumeId && !workbench.scan)) return;
  workbench.busy = true;
  setLocalToolState("正在处理", "running");
  updateWorkbenchTools();
  try {
    const data = resumeId ? null : { scan_id: workbench.scan.scan_id, ...selectedLocalTools() };
    const result = await runWorkspaceOperation("/api/local-tools/apply", "local-tools-progress", resumeId, data);
    workbench.scan = null;
    workbenchNode("local-tools-preview").replaceChildren();
    workbenchNode("local-tools-more").hidden = true;
    for (const item of result.results.slice(0, 100)) {
      const row = workbenchElement("article", undefined, "workbench-item");
      row.append(workbenchElement("strong", item.status === "done" ? "已完成" : item.status === "kept" ? "已保留" : "处理失败"));
      workbenchPath(row, "原位置", item.source);
      if (item.destination) workbenchPath(row, "目标", item.destination);
      if (item.message) row.append(workbenchElement("p", item.message));
      workbenchNode("local-tools-preview").append(row);
    }
    workbenchNode("local-tools-summary").textContent = `完成 ${result.succeeded} 项，失败 ${result.failed} 项。移动和命名可在下方记录中撤销。`;
    setLocalToolState("处理已结束", result.failed ? "error" : "success");
    await loadLocalOperationHistory();
  } catch (error) { workbench.scan = null; setLocalToolState("处理失败", "error"); toast(error.message, "error"); }
  finally { workbench.busy = false; updateWorkbenchTools(); }
}
workbenchNode("local-tools-apply").addEventListener("click", () => applyLocalTools());

async function loadLocalOperationHistory() {
  const data = await api("/api/local-tools/history");
  const list = workbenchNode("local-history-list");
  list.replaceChildren();
  const labels = { rename: "重命名", classify: "后缀分类", duplicates: "隔离重复文件", flatten: "单文件提取", flatten_directory: "唯一子文件夹上移", empty: "空目录清理" };
  const states = { done: "已完成", undone: "已撤销", failed: "失败", pending: "操作中断，需核对文件" };
  for (const item of data.operations) {
    const row = workbenchElement("article", undefined, "workbench-item");
    row.append(workbenchElement("strong", `${labels[item.kind] || item.kind} · ${states[item.state] || item.state}`));
    workbenchPath(row, "原位置", item.source);
    if (item.destination) workbenchPath(row, "目标", item.destination);
    row.append(workbenchElement("small", formatTimestamp(item.created_at)));
    if (item.message) row.append(workbenchElement("p", item.message, "workbench-error"));
    if (item.state === "done") {
      const undo = workbenchButton("撤销此操作", async () => {
      const result = await workbenchPost("/api/local-tools/undo", { operation_ids: [item.id] });
      toast(result.failed ? result.results[0].message : "已撤销操作", result.failed ? "error" : "neutral");
      await loadLocalOperationHistory();
      });
      undo.classList.add("local-undo-button");
      row.append(undo);
    }
    list.append(row);
  }
  if (!data.operations.length) list.append(workbenchElement("p", "暂无整理记录；覆盖旧目标的操作不支持撤销。", "workbench-empty"));
  updateWorkbenchTools();
}
workbenchNode("local-history-refresh").addEventListener("click", () => loadLocalOperationHistory().catch((error) => toast(error.message, "error")));

async function loadLocalBackups() {
  const data = await api("/api/backups");
  workbench.backups = data;
  workbenchNode("backup-auto").checked = data.settings.enabled;
  workbenchNode("backup-keep").value = data.settings.keep;
  workbenchNode("backup-open").disabled = !data.backups.length;
  workbenchNode("backup-cancel-restore").disabled = !data.restore_pending;
  workbenchNode("backup-state").textContent = data.restore_pending ? "已安排恢复，请重新启动应用。" : `共 ${data.backups.length} 份备份 · ${data.settings.enabled ? "每天自动备份" : "自动备份未开启"}`;
  const list = workbenchNode("backup-list");
  list.replaceChildren();
  for (const item of data.backups) {
    const row = workbenchElement("article", undefined, "workbench-item");
    row.append(workbenchElement("strong", `${formatTimestamp(item.created_at)} · ${item.file_count} 个数据文件`), workbenchElement("small", `${formatBytes(item.size)} · ${item.reason === "before_restore" ? "恢复前备份" : item.reason === "automatic" ? "自动备份" : "手动备份"}`));
    const download = workbenchElement("a", "下载备份", "button button-secondary");
    download.href = SshWorkspace.apiPath(`/api/backups/download?id=${encodeURIComponent(item.id)}`);
    download.download = item.id;
    row.append(download);
    row.append(workbenchButton("下次启动恢复此备份", async () => {
      const result = await workbenchPost("/api/backups/restore", { id: item.id });
      toast(result.message);
      await loadLocalBackups();
    }));
    list.append(row);
  }
  return data;
}
for (const [id, action] of [
  ["backup-create", async () => { const result = await workbenchPost("/api/backups/create"); toast(result.message); }],
  ["backup-save", async () => { await workbenchPost("/api/backups/settings", { enabled: workbenchNode("backup-auto").checked, keep: Number(workbenchNode("backup-keep").value) }); toast("备份设置已保存"); }],
  ["backup-refresh", async () => {}],
  ["backup-cancel-restore", async () => { const result = await workbenchPost("/api/backups/cancel-restore"); toast(result.message); }],
]) {
  workbenchNode(id).addEventListener("click", async () => {
    if (workbench.backupBusy) return;
    workbench.backupBusy = true;
    workbenchNode(id).disabled = true;
    try { await action(); await loadLocalBackups(); } catch (error) { toast(error.message, "error"); }
    finally {
      workbench.backupBusy = false;
      workbenchNode(id).disabled = id === "backup-cancel-restore" && !workbench.backups?.restore_pending;
    }
  });
}
workbenchNode("backup-open").addEventListener("click", () => openDirectory(workbench.backups?.directory));
window.useWebsiteForExtraction = async (url) => {
  if (extractionRunning) { toast("请在当前任务结束后关联来源网页"); return; }
  workbenchNode("password-origin-url").value = url;
  switchFeature("extract");
  try { await saveConfiguration(false); toast("已关联该网页，下一次解压优先使用其解压密码"); }
  catch (error) { toast(error.message, "error"); }
};

updateWorkbenchTools();
loadLocalBackups().catch(() => {});
loadLocalOperationHistory().catch(() => {});

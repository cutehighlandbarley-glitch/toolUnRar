// 远端模块只负责连接、浏览和请求适配；目录、任务按钮、进度与结果复用公共界面。
(() => {
  const remote = {
    hosts: [], host: null, pendingHost: null, path: "~", parent: "/", entries: [],
    selected: new Set(), editor: null, mode: "local", busy: false, running: false,
    toolName: "", taskId: null, after: 0, timer: null, failures: 0,
    succeeded: 0, failed: 0, total: 0, cancelling: false,
    executionHost: "", activeTasks: [],
    targetsLoading: false, revision: 0, targetsTimer: null, pendingTargets: null,
    saveChain: Promise.resolve(),
  };
  const el = {};

  function cacheElements() {
    for (const [key, id] of Object.entries({
      section: "remote-section", toggle: "remote-toggle", modeHint: "extract-mode-hint",
      modeNote: "remote-mode-note", modeOpen: "remote-mode-open", state: "remote-state",
      executionPlace: "extract-execution-place", watchTask: "remote-watch-task", queueTitle: "queue-title",
      stateText: "remote-state-text", trust: "remote-trust", hostCount: "remote-host-count",
      hostList: "remote-host-list", addHost: "remote-add-host", form: "remote-host-form",
      formState: "remote-form-state", hostId: "remote-host-id", name: "remote-host-name",
      address: "remote-host-address", port: "remote-host-port", username: "remote-host-username",
      password: "remote-host-password", key: "remote-host-key", defaultPath: "remote-host-default-path",
      outputDirectory: "remote-host-output-directory",
      toolPath: "remote-host-tool-path", autoInstall: "remote-host-auto-install",
      workspaceAutostart: "remote-host-workspace-autostart", nativeRoot: "remote-host-native-root",
      toolDirField: "remote-host-tool-dir-field", toolDir: "remote-host-tool-dir",
      cancelHost: "remote-host-cancel", browser: "remote-browser", path: "remote-path",
      up: "remote-up", refresh: "remote-refresh", addFolder: "remote-add-folder",
      toolsState: "remote-tools-state", selectAll: "remote-select-all",
      clearSelection: "remote-clear-selection", selectionCount: "remote-selection-count", entryList: "remote-entry-list",
    })) el[key] = document.getElementById(id);
  }

  const request = (path, payload) => api(path, { method: "POST", body: JSON.stringify(payload || {}) });
  const hostLabel = (host) => host.name || host.address;
  const hostIdentity = (host) => `${host.username}@${host.address}:${host.port}`;
  function setState(text, kind = "idle") { setSaveState(el.state, text, kind); }
  function report(message, kind = "neutral") { setSaveState(el.stateText, message, kind); }
  function button(label, text, onClick) {
    const node = document.createElement("button");
    node.type = "button";
    node.className = "button button-quiet";
    node.textContent = text;
    node.setAttribute("aria-label", label);
    node.addEventListener("click", onClick);
    return node;
  }

  function syncControls() {
    const blocked = remote.busy || extractionRunning || ArchivePreview.running;
    const isRemote = remote.mode === "remote";
    const location = isRemote ? (remote.running ? remote.executionHost : remote.host ? hostIdentity(remote.host) : "待连接的 SSH 服务器")
      : WorkspaceLayout.location;
    el.executionPlace.textContent = `运行位置：${location}`;
    el.queueTitle.textContent = isRemote ? "本地任务队列" : "任务队列";
    el.watchTask.hidden = remote.running || !remote.activeTasks.length;
    el.watchTask.disabled = blocked;
    for (const node of el.hostList.querySelectorAll("button")) node.disabled = blocked;
    el.addHost.disabled = blocked;
    for (const node of el.form.querySelectorAll("input, button")) node.disabled = blocked;
    for (const node of el.browser.querySelectorAll("input, button")) node.disabled = blocked;
    document.getElementById("remote-return").disabled = false;
    el.up.disabled = blocked || remote.path === "/";
    el.trust.disabled = blocked;
    remote.editor?.setDisabled(blocked || !remote.host || remote.targetsLoading);
    for (const radio of document.querySelectorAll('[name="extract-mode"]')) radio.disabled = blocked;
    if (isRemote) {
      const ready = remote.host && remote.toolName && !remote.targetsLoading
        && (remote.selected.size + (remote.editor?.activeValues.length || 0) > 0 || remote.editor?.input.value.trim());
      const disabled = Boolean(blocked || cleanupBusy || passwordBookAdding || !ready);
      if (elements.startButton.disabled !== disabled) elements.startButton.disabled = disabled;
      elements.startButton.textContent = remote.running ? "远端解压中…" : "开始远端解压";
      const stopDisabled = !remote.running || !remote.taskId || remote.cancelling;
      elements.cancelButton.hidden = !remote.running;
      if (elements.cancelButton.disabled !== stopDisabled) elements.cancelButton.disabled = stopDisabled;
      elements.cancelButton.textContent = remote.cancelling ? "正在停止…" : "停止远端解压";
    } else {
      const disabled = localStartBlocked();
      if (elements.startButton.disabled !== disabled) elements.startButton.disabled = disabled;
      elements.startButton.textContent = "开始解压";
      elements.cancelButton.textContent = "停止任务";
      elements.cancelButton.hidden = !extractionRunning;
      if (elements.cancelButton.disabled !== !extractionRunning) elements.cancelButton.disabled = !extractionRunning;
    }
  }

  function setBusy(busy) { remote.busy = busy; syncControls(); }
  function updateSelection() {
    el.selectionCount.textContent = `已选 ${remote.selected.size} 个压缩包 · ${remote.editor?.activeValues.length || 0} 个文件夹`;
    syncControls();
  }

  function setOpen(open) {
    if (open) WorkspaceLayout.reveal(el.section, { block: "nearest" });
    else if (WorkspaceLayout.isToolOpen(el.section)) WorkspaceLayout.closeTools();
  }

  async function loadHosts() {
    try {
      const data = await api("/api/remote/hosts");
      remote.hosts = Array.isArray(data.hosts) ? data.hosts : [];
      el.hostList.replaceChildren();
      el.hostCount.textContent = `${remote.hosts.length} 台服务器`;
      if (!remote.hosts.length) {
        const empty = document.createElement("li");
        empty.className = "remote-empty";
        empty.textContent = "尚未添加服务器，请填写地址、用户名和密码后连接。";
        el.hostList.append(empty);
      }
      for (const host of remote.hosts) {
        const item = document.createElement("li");
        item.className = "remote-host-item";
        const copy = document.createElement("div");
        copy.className = "remote-host-copy";
        const name = document.createElement("strong");
        name.textContent = hostLabel(host);
        const meta = document.createElement("code");
        meta.textContent = hostIdentity(host);
        copy.append(name, meta);
        const actions = document.createElement("div");
        actions.className = "remote-host-actions";
        actions.append(button(`连接 ${hostLabel(host)}`, "连接", () => connectHost(host)),
          button(`编辑 ${hostLabel(host)}`, "编辑", () => openForm(host)),
          button(`删除 ${hostLabel(host)}`, "删除", () => deleteHost(host)));
        item.append(copy, actions);
        el.hostList.append(item);
      }
      syncControls();
    } catch (error) { report(error.message, "error"); }
  }

  function openForm(host = {}) {
    if (remote.busy || extractionRunning) return;
    for (const [key, value] of Object.entries({ hostId: host.id || "", name: host.name || "", address: host.address || "",
      port: host.port || 22, username: host.username || "", password: host.password || "", key: host.key_path || "",
      defaultPath: host.default_path || "~", outputDirectory: host.output_directory || "", toolPath: host.tool_path || "", toolDir: host.tool_directory || "~/.local/bin" })) el[key].value = value;
    el.autoInstall.checked = host.auto_install_tool !== false;
    el.workspaceAutostart.checked = host.workspace_autostart === true;
    el.nativeRoot.value = host.id ? host.workspace_native_root || "" : "~/.toolunrar-workspace";
    el.workspaceAutostart.closest("label").hidden = Boolean(el.nativeRoot.value.trim());
    el.toolDirField.hidden = !el.autoInstall.checked;
    setSaveState(el.formState, "账号密码仅保存在本机，已有内容保持明文显示。", "neutral");
    el.form.hidden = false;
    el.address.focus();
  }

  async function saveHost(event) {
    event.preventDefault();
    if (remote.busy || extractionRunning) return;
    const payload = { id: el.hostId.value, name: el.name.value.trim(), address: el.address.value.trim(),
      port: Number(el.port.value), username: el.username.value.trim(), password: el.password.value,
      key_path: el.key.value.trim(), default_path: el.defaultPath.value.trim() || "~", tool_path: el.toolPath.value.trim(),
      output_directory: el.outputDirectory.value.trim(), output_mode: el.outputDirectory.value.trim() ? "custom" : "subdir",
      auto_install_tool: el.autoInstall.checked, tool_directory: el.toolDir.value.trim() || "~/.local/bin",
      workspace_autostart: el.workspaceAutostart.checked, workspace_native_root: el.nativeRoot.value.trim() };
    setBusy(true);
    try {
      await flushTargets();
      const data = await request("/api/remote/hosts/save", payload);
      if (remote.host?.id === data.host.id) resetBrowser();
      el.form.hidden = true;
      await loadHosts();
      report(`已保存“${hostLabel(data.host)}”，请连接以使用最新配置。`, "success");
    } catch (error) { setSaveState(el.formState, error.message, "error"); }
    finally { setBusy(false); }
  }

  async function deleteHost(host) {
    if (remote.busy || extractionRunning) return;
    setBusy(true);
    try {
      await flushTargets();
      await request("/api/remote/hosts/delete", { id: host.id });
      if (remote.host?.id === host.id || remote.pendingHost?.id === host.id) resetBrowser();
      await loadHosts();
      report(`已删除服务器“${hostLabel(host)}”，远端文件未修改。`, "success");
    } catch (error) { report(error.message, "error"); }
    finally { setBusy(false); }
  }

  function resetBrowser() {
    remote.revision += 1;
    remote.host = null;
    remote.pendingHost = null;
    remote.toolName = "";
    remote.entries = [];
    remote.selected.clear();
    remote.editor.setValues([]);
    el.browser.hidden = true;
    el.entryList.replaceChildren();
    el.trust.hidden = true;
    setState("未连接");
    updateSelection();
  }

  async function connectHost(host) {
    if (remote.busy || extractionRunning) return;
    setBusy(true);
    try {
      // 切换主机前提交原主机的不可变快照，失败时保留原列表供重试。
      await flushTargets();
      resetBrowser();
      setState("连接中", "running");
      report(`正在连接 ${hostIdentity(host)}…`);
      const probe = await request("/api/remote/probe", { host_id: host.id });
      remote.host = host;
      remote.toolName = probe.tool || "";
      setSaveState(el.toolsState, probe.tool
        ? `远端工具：${probe.tool}（${probe.tool_path || probe.tools?.[probe.tool] || ""}） · ${probe.install_message || "已就绪"}`
        : probe.install_message || "未找到可用解压工具，请检查服务器配置。", probe.tool ? "success" : "error");
      el.browser.hidden = false;
      const target = host.default_path && host.default_path !== "~" ? host.default_path : probe.home || "~";
      if (!await listPath(target, true)) return;
      await loadTargets();
      setMode("remote");
      setState("已连接", "success");
      report(`已连接 ${hostIdentity(host)}；目录列表按此服务器独立保存。`, "success");
    } catch (error) {
      report(error.message, "error");
      setState("连接失败", "error");
      if (error.status === 409 || /指纹/.test(error.message)) {
        remote.pendingHost = host;
        el.trust.hidden = false;
      }
    } finally { setBusy(false); }
  }

  async function trustHost() {
    if (!remote.pendingHost || remote.busy || extractionRunning) return;
    const host = remote.pendingHost;
    setBusy(true);
    try { await request("/api/remote/hosts/trust", { host_id: host.id }); el.trust.hidden = true; }
    catch (error) { report(error.message, "error"); return; }
    finally { setBusy(false); }
    await connectHost(host);
  }

  async function listPath(path, connecting = false) {
    if (!remote.host || (!connecting && (remote.busy || extractionRunning))) return false;
    const hostId = remote.host.id, revision = remote.revision;
    if (!connecting) setBusy(true);
    setState("读取目录", "running");
    try {
      const data = await request("/api/remote/list", { host_id: hostId, path: String(path || "~") });
      if (remote.host?.id !== hostId || revision !== remote.revision) return false;
      remote.path = data.path;
      remote.parent = data.parent || "/";
      remote.entries = Array.isArray(data.entries) ? data.entries : [];
      remote.selected.clear();
      el.path.value = remote.path;
      renderEntries();
      updateSelection();
      setState("已连接", "success");
      return true;
    } catch (error) { report(error.message, "error"); setState("目录读取失败", "error"); return false; }
    finally { if (!connecting) setBusy(false); }
  }

  function renderEntries() {
    el.entryList.replaceChildren();
    if (!remote.entries.length) {
      const empty = document.createElement("li");
      empty.className = "remote-empty";
      empty.textContent = "当前目录没有可显示的文件。";
      el.entryList.append(empty);
    }
    for (const entry of remote.entries) {
      const item = document.createElement("li");
      item.className = "candidate-item remote-entry";
      if (entry.is_directory) item.append(button(`进入目录 ${entry.name}`, entry.name, () => listPath(entry.path)));
      else if (entry.is_archive) {
        const label = document.createElement("label"), checkbox = document.createElement("input"), name = document.createElement("span");
        label.className = "remote-entry-check";
        checkbox.type = "checkbox";
        checkbox.checked = remote.selected.has(entry.path);
        checkbox.setAttribute("aria-label", `选择压缩包 ${entry.name}`);
        checkbox.addEventListener("change", () => {
          if (checkbox.checked) remote.selected.add(entry.path); else remote.selected.delete(entry.path);
          updateSelection();
        });
        name.textContent = entry.name;
        label.append(checkbox, name);
        item.append(label);
      } else {
        const name = document.createElement("span");
        name.className = "remote-entry-file";
        name.textContent = entry.name;
        item.append(name);
      }
      item.title = entry.path;
      const meta = document.createElement("span");
      meta.className = "remote-entry-meta";
      meta.textContent = entry.is_directory ? "目录" : formatBytes(entry.size);
      item.append(meta);
      el.entryList.append(item);
    }
  }

  function scheduleSaveTargets() {
    if (!remote.host || remote.targetsLoading) return;
    remote.pendingTargets = { host_id: remote.host.id, paths: remote.editor.values, disabled: remote.editor.disabledValues };
    if (remote.targetsTimer !== null) clearTimeout(remote.targetsTimer);
    remote.targetsTimer = setTimeout(() => { flushTargets().catch(() => {}); }, 400);
    updateSelection();
  }

  async function flushTargets() {
    if (remote.targetsTimer !== null) clearTimeout(remote.targetsTimer);
    remote.targetsTimer = null;
    const payload = remote.pendingTargets;
    if (payload) {
      remote.pendingTargets = null;
      remote.saveChain = remote.saveChain.catch(() => {}).then(() => request("/api/remote/targets", payload));
    }
    try { await remote.saveChain; }
    catch (error) {
      if (payload && !remote.pendingTargets) remote.pendingTargets = payload;
      report(`远端文件夹保存失败：${error.message}`, "error");
      throw error;
    }
  }

  async function loadTargets() {
    const hostId = remote.host.id, revision = remote.revision;
    remote.targetsLoading = true;
    syncControls();
    try {
      const data = await api(`/api/remote/targets?host_id=${encodeURIComponent(hostId)}`);
      if (remote.host?.id === hostId && revision === remote.revision) remote.editor.setValues(data.paths || [], data.disabled || []);
    } finally { remote.targetsLoading = false; updateSelection(); }
  }

  function setMode(mode, scroll = true) {
    if (remote.running || extractionRunning || ArchivePreview.running) return;
    remote.mode = mode === "remote" ? "remote" : "local";
    document.body.classList.toggle("extract-remote-mode", remote.mode === "remote");
    document.getElementById("remote-target-path-editor").hidden = remote.mode !== "remote";
    el.modeNote.hidden = remote.mode !== "remote";
    document.querySelector(`[name="extract-mode"][value="${remote.mode}"]`).checked = true;
    el.modeHint.textContent = remote.mode === "remote" ? "仅处理当前服务器的已启用目录和所选压缩包。" : "";
    if (remote.mode === "remote") ArchivePreview.dismiss();
    ArchivePreview.sync();
    if (remote.mode === "remote" && !remote.host && scroll) setOpen(true);
    if (remote.mode === "local") setOpen(false);
    updateSelection();
    WorkspaceLayout.refreshViewport();
  }

  function updateTaskSummary() {
    if (elements.archiveScanDetail.hidden) elements.summaryTotal.textContent = String(remote.total);
    elements.summarySuccess.textContent = String(remote.succeeded);
    elements.summaryFailed.textContent = String(remote.failed);
  }

  function updateTaskProgress(label = "", completed = remote.succeeded + remote.failed) {
    setProgress(completed, remote.total, label || elements.progressLabel.textContent);
    updateTaskSummary();
  }

  function prepareTask(executionHost, label, total = 0) {
    remote.executionHost = executionHost;
    remote.running = true;
    remote.cancelling = false;
    remote.succeeded = remote.failed = remote.after = remote.failures = 0;
    remote.total = total;
    setBusy(true);
    setRunning(true);
    clearLog();
    resetSummary();
    setTaskState(label, "running");
    setLiveLogActivity(label, "running");
    if (total) updateTaskProgress(label, 0);
    else setScanning(null, label);
  }

  async function watchActiveTask(automatic = false) {
    if (remote.running) return;
    const result = await api("/api/remote/active");
    remote.activeTasks = Array.isArray(result.tasks) ? result.tasks : [];
    syncControls();
    const task = remote.activeTasks.find((item) => item.host_id === remote.host?.id) || remote.activeTasks[0];
    if (!task || remote.busy || extractionRunning || cleanupBusy) return;
    if (!automatic || activeFeatureName() === "extract") {
      if (remote.host && remote.host.id !== task.host_id) resetBrowser();
      setMode("remote", false);
      remote.taskId = task.task_id;
      WorkspaceLayout.showStartedProgress(document.querySelector(".task-status-strip"));
      prepareTask(task.execution_host, "正在接回远端任务");
      pollTask();
    }
  }

  async function startExtract(retryRun = null) {
    if (!remote.host || remote.busy || extractionRunning || cleanupBusy || remote.targetsLoading) return;
    try { remote.editor.commitDraft(); } catch { return; }
    const folders = retryRun ? [] : remote.editor.activeValues, paths = retryRun ? [] : [...remote.selected];
    if (!retryRun && !folders.length && !paths.length) {
      try { remote.editor.requireActive(); } catch { /* 提示由公共目录编辑器显示。 */ }
      return;
    }
    prepareTask(hostIdentity(remote.host), folders.length ? "正在扫描远端文件夹" : "准备远端解压", paths.length);
    try {
      await flushTargets();
      if (passwordBookAddRequest) await passwordBookAddRequest;
      await saveConfiguration(false);
      remote.taskId = createOperationId();
      const task = await request(retryRun ? "/api/remote/retry" : "/api/remote/extract", { host_id: remote.host.id, paths, folders,
        run_id: retryRun?.run_id, disabled_folders: remote.editor.disabledValues, submission_id: remote.taskId });
      remote.taskId = task.task_id;
      setState("解压中", "running");
      setTaskState("远端解压中", "running");
      setLiveLogActivity("正在实时更新", "running");
      showTaskPauseState(task.status);
      syncControls();
      pollTask();
    } catch (error) {
      if (error.network && remote.taskId) {
        report("提交响应中断，正在按原任务编号核对进度；不会重复发送解压请求。", "error");
        syncControls();
        pollTask();
        return;
      }
      report(error.message, "error");
      setTaskState("远端任务启动失败", "error");
      setLiveLogActivity("启动失败", "error");
      appendLog(error.message, "error", { label: "远端启动失败" });
      finishTask();
    }
  }

  function applyEvent(event) {
    if (event.type === "remote_scan_progress") {
      setScanning(event.scan);
    } else if (event.type === "remote_progress") {
      if (!remote.total) setScanning(null, event.stage || "正在扫描远端文件夹");
      else updateTaskProgress(`${event.stage || "远端解压"}${event.path ? `：${event.path.split("/").pop()}` : ""}`);
    } else if (event.type === "remote_scan_done") {
      remote.total = Number(event.total) || 0;
      updateTaskProgress(`找到 ${remote.total} 个压缩包`, 0);
      appendLog(`已扫描到 ${remote.total} 个压缩包`, "info", { label: "远端扫描" });
    } else if (event.type === "remote_result") {
      if (event.status === "success") remote.succeeded += 1;
      else if (event.status === "failed") remote.failed += 1;
      remote.total = Math.max(remote.total, remote.succeeded + remote.failed);
      appendArchiveResult({ ...event, archive_path: event.path, execution_host: remote.executionHost,
        deleted_count: event.deleted_count ?? (event.source_deleted ? 1 : 0), completed_at: event.occurred_at || new Date().toISOString() }, remote.succeeded + remote.failed, remote.total);
      updateTaskProgress(elements.archiveScanDetail.hidden ? "" : event.message || "继续解压");
    } else if (event.type === "remote_discovered") {
      remote.total = Number(event.total) || remote.total;
      appendLog(`发现 ${event.count} 个新生成的远端压缩包，已加入队列`, "info", { label: "继续解压" });
      updateTaskProgress();
    } else if (["remote_pausing", "remote_paused", "remote_resumed"].includes(event.type)) {
      appendLog(event.message, "info", { label: "任务状态" });
    } else if (event.type === "remote_warning") {
      appendLog(event.message, "error", { label: "远端提示" });
    } else if (event.type === "remote_done") {
      remote.succeeded = Number(event.succeeded) || 0;
      remote.failed = Number(event.failed) || 0;
      remote.total = Number(event.total) || 0;
      updateTaskProgress("远端解压完成");
    }
  }

  async function pollTask() {
    const taskId = remote.taskId;
    if (!taskId) return;
    try {
      const snapshot = await api(`/api/remote/task?task_id=${encodeURIComponent(taskId)}&after=${remote.after}`);
      if (remote.taskId !== taskId) return;
      remote.failures = 0;
      batchLiveRows(() => {
        for (const event of snapshot.events || []) {
          if (Number(event.sequence) <= remote.after) continue;
          applyEvent(event);
          remote.after = Math.max(remote.after, Number(event.sequence) || 0);
        }
      });
      if (snapshot.summary) {
        remote.total = Number(snapshot.summary.total) || 0;
        remote.succeeded = Number(snapshot.summary.succeeded) || 0;
        remote.failed = Number(snapshot.summary.failed) || 0;
        updateTaskSummary();
      }
      refreshScanElapsed();
      if (["running", "pausing", "paused"].includes(snapshot.status)) {
        remote.cancelling ||= Boolean(snapshot.cancelling);
        const state = remote.cancelling ? "正在停止远端任务" : { running: "远端解压中", pausing: "当前文件完成后暂停", paused: "已暂停" }[snapshot.status];
        const tone = snapshot.status === "paused" && !remote.cancelling ? "idle" : "running";
        setTaskState(state, tone);
        setLiveLogActivity(snapshot.status === "running" && !remote.cancelling ? "正在实时更新" : state, tone);
        showTaskPauseState(remote.cancelling ? "" : snapshot.status);
        syncControls();
        remote.timer = setTimeout(pollTask, 400);
        return;
      }
      const cancelled = snapshot.status === "cancelled", failed = snapshot.status === "failed" || remote.failed > 0;
      const message = snapshot.status === "failed" ? snapshot.error || "远端任务失败"
        : cancelled ? "已停止远端任务，已完成的文件保持不变。" : `远端解压完成：成功 ${remote.succeeded} 个，失败 ${remote.failed} 个。`;
      setTaskState(cancelled ? "远端任务已停止" : failed ? "远端完成（有失败）" : "远端解压完成", failed ? "error" : cancelled ? "idle" : "success");
      setLiveLogActivity(cancelled ? "已停止" : failed ? "存在失败" : "任务已完成", failed ? "error" : cancelled ? "idle" : "success");
      setState(cancelled ? "已停止" : failed ? "存在失败" : "完成", failed ? "error" : cancelled ? "idle" : "success");
      report(message, failed ? "error" : cancelled ? "neutral" : "success");
      appendLog(message, failed ? "error" : "info", { label: "远端任务结束" });
      if (!elements.archiveScanDetail.hidden) elements.progressLabel.textContent = cancelled ? "扫描已停止" : "扫描未完成";
      finishTask();
      WorkspaceActivity.finish("task-title");
      await Promise.allSettled([loadExtractionHistory(), loadPasswordStatistics()]);
    } catch (error) {
      if (remote.taskId !== taskId) return;
      // 断线只重新读取同一个任务，不放开开始按钮，也不重复提交解压。
      remote.failures += 1;
      if (error.status === 403 || (error.status === 404 && remote.failures >= 4)) {
        const message = error.status === 403 ? "服务会话已失效，请刷新页面后查看运行记录。"
          : "服务中未找到本次任务，无法恢复进度；请核对持久化历史后重新开始。";
        setTaskState("任务状态无法恢复", "error");
        setLiveLogActivity("任务记录不可用", "error");
        setState("任务记录不可用", "error");
        report(message, "error");
        appendLog(message, "error", { label: "远端任务状态" });
        finishTask();
        return;
      }
      report(`暂时无法读取任务进度：${error.message}；正在重连，不会重复执行。`, "error");
      setTaskState("远端进度连接中断", "error");
      setLiveLogActivity("等待重连", "error");
      remote.timer = setTimeout(pollTask, Math.min(4000, remote.failures * 500));
    }
  }

  function finishTask() {
    remote.activeTasks = remote.activeTasks.filter((item) => item.task_id !== remote.taskId);
    remote.taskId = null;
    if (remote.timer !== null) clearTimeout(remote.timer);
    remote.timer = null;
    remote.running = false;
    remote.cancelling = false;
    remote.busy = false;
    setRunning(false);
    syncControls();
  }

  async function cancelExtract() {
    if (!remote.taskId || remote.cancelling) return;
    remote.cancelling = true;
    syncControls();
    try { await request("/api/remote/cancel", { task_id: remote.taskId }); }
    catch (error) { remote.cancelling = false; report(error.message, "error"); syncControls(); }
  }

  function browse() { setOpen(true); el.addFolder.focus({ preventScroll: true }); }
  async function showOutput(executionHost, path) {
    const host = remote.hosts.find((item) => hostIdentity(item) === executionHost);
    if (!host) throw new Error("请先添加运行记录对应的 SSH 服务器");
    return NasIntegration.showDirectory(path, { title: "浏览远端输出目录",
      loadDirectory: (directory) => request("/api/remote/list", { host_id: host.id, path: directory }) });
  }
  async function retry(run) {
    if (remote.busy || extractionRunning || cleanupBusy) throw new Error("请等待当前操作结束后重试");
    const host = remote.hosts.find((item) => hostIdentity(item) === run.execution_host);
    if (!host) throw new Error("请先添加历史记录对应的服务器");
    if (remote.host?.id !== host.id) await connectHost(host);
    if (remote.host?.id !== host.id || !remote.toolName) throw new Error("请先连接对应的服务器");
    switchFeature("extract");
    setMode("remote");
    await startExtract(run);
  }
  function init() {
    if (window.SshWorkspace.active) return;
    cacheElements();
    if (!el.section) return;
    remote.editor = new FolderListEditor(document.getElementById("remote-target-path-editor"), { onChange: scheduleSaveTargets });
    remote.editor.input.addEventListener("input", syncControls);
    remote.editor.setValues([]);
    window.RemoteExtraction = { isRemote: () => remote.mode === "remote", taskId: () => remote.taskId, start: startExtract,
      retry, cancel: cancelExtract, browse, showOutput, sync: syncControls, flush: flushTargets, showLocalTask: () => setMode("local", false),
      manageHosts: () => {
        document.body.classList.add("legacy-ssh-controls");
        switchFeature("extract");
        setOpen(true);
      } };
    el.addHost.addEventListener("click", () => openForm());
    el.cancelHost.addEventListener("click", () => { el.form.hidden = true; });
    el.form.addEventListener("submit", saveHost);
    el.autoInstall.addEventListener("change", () => { el.toolDirField.hidden = !el.autoInstall.checked; });
    el.nativeRoot.addEventListener("input", () => { el.workspaceAutostart.closest("label").hidden = Boolean(el.nativeRoot.value.trim()); });
    el.trust.addEventListener("click", trustHost);
    el.up.addEventListener("click", () => listPath(remote.parent));
    el.refresh.addEventListener("click", () => listPath(el.path.value));
    el.path.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); listPath(el.path.value); } });
    el.selectAll.addEventListener("click", () => { for (const entry of remote.entries) if (entry.is_archive) remote.selected.add(entry.path); renderEntries(); updateSelection(); });
    el.clearSelection.addEventListener("click", () => { remote.selected.clear(); renderEntries(); updateSelection(); });
    el.addFolder.addEventListener("click", () => { if (!remote.host || remote.busy || extractionRunning) return; remote.editor.addPaths([remote.path]); report(`已加入远端目录：${remote.path}`, "success"); });
    el.toggle.removeAttribute("aria-expanded");
    el.toggle.setAttribute("aria-haspopup", "dialog");
    el.toggle.addEventListener("click", () => setOpen(true));
    el.modeOpen.addEventListener("click", () => setOpen(true));
    el.watchTask.addEventListener("click", () => watchActiveTask().catch((error) => toast(error.message, "error")));
    document.getElementById("remote-return").addEventListener("click", () => { setOpen(false); WorkspaceLayout.reveal(elements.startButton); });
    for (const radio of document.querySelectorAll('[name="extract-mode"]')) radio.addEventListener("change", () => { if (radio.checked) setMode(radio.value); });
    const observer = new MutationObserver(syncControls);
    observer.observe(elements.startButton, { attributes: true, attributeFilter: ["disabled"] });
    updateSelection();
    loadHosts();
    watchActiveTask(true).catch(() => {});
  }

  window.addEventListener("DOMContentLoaded", init);
})();

// 远端 SSH/SFTP 解压：主机管理、目录浏览与后台任务进度。
// 只在用户点击“开始远端解压”后才会执行远端命令；浏览和保存配置不触碰任何文件。
(() => {
  const remote = {
    hosts: [],
    host: null,
    path: "~",
    parent: "/",
    entries: [],
    selected: new Set(),
    folders: [],
    mode: "local",
    localHint: "",
    busy: false,
    taskId: null,
    after: 0,
    timer: null,
    tools: null,
    toolName: "",
    fingerprint: "",
    hostKeyMismatch: false,
  };
  const el = {};

  function cacheElements() {
    const ids = {
      section: "remote-section",
      toggle: "remote-toggle",
      close: "remote-close",
      startButton: "start-button",
      cancelButton: "cancel-button",
      modeHint: "extract-mode-hint",
      modeNote: "remote-mode-note",
      modeOpen: "remote-mode-open",
      state: "remote-state",
      stateText: "remote-state-text",
      trust: "remote-trust",
      hostCount: "remote-host-count",
      hostList: "remote-host-list",
      addHost: "remote-add-host",
      form: "remote-host-form",
      formState: "remote-form-state",
      hostId: "remote-host-id",
      name: "remote-host-name",
      address: "remote-host-address",
      port: "remote-host-port",
      username: "remote-host-username",
      password: "remote-host-password",
      key: "remote-host-key",
      defaultPath: "remote-host-default-path",
      toolPath: "remote-host-tool-path",
      autoInstall: "remote-host-auto-install",
      toolDirField: "remote-host-tool-dir-field",
      toolDir: "remote-host-tool-dir",
      outputMode: "remote-host-output-mode",
      outputField: "remote-host-output-field",
      outputDir: "remote-host-output-dir",
      hostDelete: "remote-host-delete",
      cancelHost: "remote-host-cancel",
      browser: "remote-browser",
      path: "remote-path",
      up: "remote-up",
      refresh: "remote-refresh",
      addFolder: "remote-add-folder",
      folderList: "remote-folder-list",
      folderCount: "remote-folder-count",
      recursive: "remote-recursive",
      toolsState: "remote-tools-state",
      selectAll: "remote-select-all",
      clearSelection: "remote-clear-selection",
      selectionCount: "remote-selection-count",
      entryList: "remote-entry-list",
      extractPassword: "remote-password",
      deleteSource: "remote-delete-source",
      start: "remote-start",
      cancel: "remote-cancel",
      progress: "remote-progress",
      progressLabel: "remote-progress-label",
      progressValue: "remote-progress-value",
      progressBar: "remote-progress-bar",
      results: "remote-results",
    };
    for (const [key, id] of Object.entries(ids)) {
      el[key] = document.getElementById(id);
    }
  }

  function setState(text, kind = "idle") {
    el.state.textContent = text;
    el.state.dataset.state = kind;
  }

  function report(message, kind = "neutral") {
    el.stateText.textContent = message;
    el.stateText.dataset.state = kind;
  }

  function setBusy(busy) {
    remote.busy = busy;
    for (const button of el.hostList.querySelectorAll("button")) button.disabled = busy;
    el.addHost.disabled = busy;
    el.refresh.disabled = busy;
    el.up.disabled = busy;
    el.selectAll.disabled = busy;
    el.clearSelection.disabled = busy;
    el.start.disabled = busy || remote.selected.size === 0 || !remote.toolName;
    el.cancel.disabled = false;
    el.cancel.hidden = !busy;
    for (const radio of document.querySelectorAll('input[name="extract-mode"]')) {
      radio.disabled = busy;
    }
    updateMainButtons();
  }

  function createButton(label, text, onClick, className = "inline-action") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = className;
    button.textContent = text;
    button.setAttribute("aria-label", label);
    button.addEventListener("click", onClick);
    return button;
  }

  function hostLabel(host) {
    return host.name || host.address;
  }

  async function request(path, payload) {
    return api(path, {
      method: "POST",
      body: JSON.stringify(payload || {}),
    });
  }

  async function loadHosts() {
    try {
      const data = await api("/api/remote/hosts");
      remote.hosts = Array.isArray(data.hosts) ? data.hosts : [];
      renderHosts();
    } catch (error) {
      report(error.message, "error");
    }
  }

  function renderHosts() {
    el.hostList.replaceChildren();
    el.hostCount.textContent = `${remote.hosts.length} 台服务器`;
    if (!remote.hosts.length) {
      const empty = document.createElement("li");
      empty.className = "remote-empty";
      empty.textContent = "尚未添加服务器。点击“添加服务器”，填写 IP、用户名和密码后即可在远端解压。";
      el.hostList.append(empty);
      return;
    }
    for (const host of remote.hosts) {
      const item = document.createElement("li");
      item.className = "remote-host-item";
      const copy = document.createElement("div");
      copy.className = "remote-host-copy";
      const name = document.createElement("strong");
      name.textContent = hostLabel(host);
      const meta = document.createElement("code");
      meta.textContent = `${host.username}@${host.address}:${host.port}`;
      meta.title = meta.textContent;
      copy.append(name, meta);
      const actions = document.createElement("div");
      actions.className = "remote-host-actions";
      actions.append(
        createButton(`连接 ${hostLabel(host)}`, "连接", () => connectHost(host)),
        createButton(`编辑 ${hostLabel(host)}`, "编辑", () => openForm(host)),
        createButton(`删除 ${hostLabel(host)}`, "删除", () => deleteHost(host)),
      );
      item.append(copy, actions);
      el.hostList.append(item);
    }
    if (remote.busy) setBusy(true);
  }

  function openForm(host = null) {
    const values = host || {
      name: "",
      address: "",
      port: 22,
      username: "",
      password: "",
      key_path: "",
      default_path: "~",
      output_mode: "subdir",
      output_directory: "",
      delete_after_success: false,
      tool_path: "",
      auto_install_tool: true,
      tool_directory: "~/.local/bin",
      id: "",
    };
    el.hostId.value = values.id || "";
    el.name.value = values.name || "";
    el.address.value = values.address || "";
    el.port.value = values.port || 22;
    el.username.value = values.username || "";
    el.password.value = values.password || "";
    el.key.value = values.key_path || "";
    el.defaultPath.value = values.default_path || "~";
    el.toolPath.value = values.tool_path || "";
    el.autoInstall.checked = values.auto_install_tool !== false;
    el.toolDir.value = values.tool_directory || "~/.local/bin";
    el.toolDirField.hidden = !el.autoInstall.checked;
    el.outputMode.value = values.output_mode || "subdir";
    el.outputDir.value = values.output_directory || "";
    el.hostDelete.checked = Boolean(values.delete_after_success);
    el.outputField.hidden = el.outputMode.value !== "custom";
    el.formState.textContent = host ? "修改后点击保存。" : "密码只保存在本机，界面按项目习惯明文显示。";
    el.formState.dataset.state = "neutral";
    el.form.hidden = false;
    el.address.focus();
  }

  function closeForm() {
    el.form.hidden = true;
    el.formState.textContent = "";
  }

  async function saveHost(event) {
    event.preventDefault();
    el.formState.textContent = "正在保存…";
    el.formState.dataset.state = "neutral";
    try {
      const payload = {
        id: el.hostId.value,
        name: el.name.value.trim(),
        address: el.address.value.trim(),
        port: Number(el.port.value) || 22,
        username: el.username.value.trim(),
        password: el.password.value,
        key_path: el.key.value.trim(),
        default_path: el.defaultPath.value.trim() || "~",
        tool_path: el.toolPath.value.trim(),
        auto_install_tool: el.autoInstall.checked,
        tool_directory: el.toolDir.value.trim() || "~/.local/bin",
        output_mode: el.outputMode.value,
        output_directory: el.outputDir.value.trim(),
        delete_after_success: el.hostDelete.checked,
      };
      const data = await request("/api/remote/hosts/save", payload);
      closeForm();
      await loadHosts();
      report(`已保存服务器“${data.host.name || data.host.address}”，点击“连接”开始浏览。`, "success");
    } catch (error) {
      el.formState.textContent = error.message;
      el.formState.dataset.state = "error";
    }
  }

  async function deleteHost(host) {
    if (remote.busy) return;
    try {
      await request("/api/remote/hosts/delete", { id: host.id });
      if (remote.host && remote.host.id === host.id) resetBrowser();
      await loadHosts();
      report(`已删除服务器“${hostLabel(host)}”，不会影响远端文件。`, "success");
    } catch (error) {
      report(error.message, "error");
    }
  }

  async function connectHost(host) {
    if (remote.busy) return;
    setBusy(true);
    setState("连接中", "running");
    report(`正在连接 ${host.username}@${host.address}:${host.port}…`);
    remote.hostKeyMismatch = false;
    el.trust.hidden = true;
    try {
      const probe = await request("/api/remote/probe", { host_id: host.id });
      if (!remote.host || remote.host.id !== host.id) {
        remote.folders = [];
        renderFolders();
      }
      remote.host = host;
      remote.tools = probe.tools || {};
      remote.toolName = probe.tool || "";
      remote.fingerprint = probe.fingerprint || "";
      el.browser.hidden = false;
      if (probe.tool) {
        const toolLocation = probe.tool_path || probe.tools[probe.tool] || "";
        const prefix = probe.installed ? "已安装远端工具" : "远端工具";
        el.toolsState.textContent = probe.install_message
          ? `${prefix}：${probe.tool}（${toolLocation}） · ${probe.install_message}`
          : `${prefix}：${probe.tool}（${toolLocation}）`;
        el.toolsState.dataset.state = "success";
      } else {
        el.toolsState.textContent = probe.install_message
          || "远端未找到 7z / 7zz / 7za / unrar / bsdtar，无法在服务器上解压。";
        el.toolsState.dataset.state = "error";
      }
      const target = host.default_path && host.default_path !== "~"
        ? host.default_path
        : (probe.home || "~");
      const listed = await listPath(target);
      if (!listed) {
        setState("读取目录失败", "error");
        return;
      }
      setState("已连接", "success");
      report(`已连接 ${host.address}；指纹 ${String(probe.fingerprint || "").slice(0, 24)}…`, "success");
      setMode("remote");
    } catch (error) {
      handleError(error);
      if (error.status === 409 || /指纹/.test(error.message)) {
        remote.hostKeyMismatch = true;
        remote.host = host;
        el.trust.hidden = false;
      }
    } finally {
      setBusy(false);
    }
  }

  async function trustHost() {
    if (!remote.host) return;
    try {
      await request("/api/remote/hosts/trust", { host_id: remote.host.id });
      el.trust.hidden = true;
      report("已信任新的主机指纹，正在重新连接…", "success");
      await connectHost(remote.host);
    } catch (error) {
      report(error.message, "error");
    }
  }

  async function listPath(path) {
    if (!remote.host) return false;
    setState("读取目录", "running");
    try {
      const data = await request("/api/remote/list", {
        host_id: remote.host.id,
        path: String(path || "~"),
      });
      remote.path = data.path;
      remote.parent = data.parent || "/";
      remote.entries = Array.isArray(data.entries) ? data.entries : [];
      remote.selected.clear();
      el.path.value = remote.path;
      el.up.disabled = remote.path === "/";
      renderEntries();
      updateSelection();
      setState("已连接", "success");
      return true;
    } catch (error) {
      handleError(error);
      return false;
    }
  }

  function entrySize(bytes) {
    if (window.formatBytes) return formatBytes(bytes);
    return `${bytes} B`;
  }

  function renderEntries() {
    el.entryList.replaceChildren();
    if (!remote.entries.length) {
      const empty = document.createElement("li");
      empty.className = "remote-empty";
      empty.textContent = "这个目录是空的，或当前账号没有读取权限。";
      el.entryList.append(empty);
      return;
    }
    for (const entry of remote.entries) {
      const item = document.createElement("li");
      item.className = "remote-entry";
      item.dataset.kind = entry.is_directory ? "directory" : entry.is_archive ? "archive" : "file";
      if (entry.is_directory) {
        const button = createButton(`进入目录 ${entry.name}`, entry.name, () => listPath(entry.path), "remote-entry-name");
        const size = document.createElement("span");
        size.className = "remote-entry-meta";
        size.textContent = "目录";
        item.append(button, size);
      } else if (entry.is_archive) {
        const label = document.createElement("label");
        label.className = "remote-entry-check";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.value = entry.path;
        checkbox.checked = remote.selected.has(entry.path);
        checkbox.setAttribute("aria-label", `选择压缩包 ${entry.name}`);
        checkbox.addEventListener("change", () => {
          if (checkbox.checked) remote.selected.add(entry.path);
          else remote.selected.delete(entry.path);
          updateSelection();
        });
        const name = document.createElement("span");
        name.textContent = entry.name;
        name.title = entry.path;
        label.append(checkbox, name);
        const size = document.createElement("span");
        size.className = "remote-entry-meta";
        size.textContent = entrySize(entry.size);
        item.append(label, size);
      } else {
        const name = document.createElement("span");
        name.className = "remote-entry-file";
        name.textContent = entry.name;
        const size = document.createElement("span");
        size.className = "remote-entry-meta";
        size.textContent = entrySize(entry.size);
        item.append(name, size);
      }
      el.entryList.append(item);
    }
  }

  function updateSelection() {
    el.selectionCount.textContent = `已选 ${remote.selected.size} 个压缩包 · ${remote.folders.length} 个文件夹`;
    el.start.disabled = remote.busy
      || (remote.selected.size + remote.folders.length) === 0
      || !remote.toolName;
    updateMainButtons();
  }

  function renderFolders() {
    el.folderList.replaceChildren();
    el.folderCount.textContent = `${remote.folders.length} 个`;
    if (!remote.folders.length) {
      const empty = document.createElement("li");
      empty.className = "remote-empty";
      empty.textContent = "尚未添加远端文件夹；连接服务器后点击“添加当前文件夹”，或直接勾选下方压缩包。";
      el.folderList.append(empty);
    } else {
      for (const folder of remote.folders) {
        const item = document.createElement("li");
        item.className = "remote-folder-item";
        const code = document.createElement("code");
        code.textContent = folder;
        code.title = folder;
        const remove = createButton(
          `移除远端文件夹 ${folder}`,
          "移除",
          () => removeFolder(folder),
        );
        item.append(code, remove);
        el.folderList.append(item);
      }
    }
    updateSelection();
  }

  function addCurrentFolder() {
    if (!remote.host) return;
    const folder = remote.path || el.path.value.trim();
    if (!folder) return;
    if (!remote.folders.includes(folder)) remote.folders.push(folder);
    renderFolders();
    report(`已添加远端文件夹 ${folder}；开始解压时会先扫描其中的压缩包。`, "success");
  }

  function removeFolder(folder) {
    remote.folders = remote.folders.filter((item) => item !== folder);
    renderFolders();
    report(`已从远端列表移除 ${folder}，不会删除服务器文件。`, "success");
  }

  async function startExtract() {
    if (!remote.host || remote.busy) return;
    const folders = [...remote.folders];
    let paths = [...remote.selected];
    if (!folders.length && !paths.length) return;
    setBusy(true);
    setState("解压中", "running");
    el.progress.hidden = false;
    el.progressLabel.textContent = folders.length ? "正在扫描远端文件夹" : "准备远端解压";
    el.progressValue.textContent = `0 / ${paths.length}`;
    el.progressBar.style.width = "0%";
    el.results.replaceChildren();
    remote.after = 0;
    try {
      if (folders.length) {
        setState("扫描远端", "running");
        const scan = await request("/api/remote/scan", {
          host_id: remote.host.id,
          folders,
          recursive: el.recursive.checked,
        });
        paths = [...new Set(paths.concat((scan.archives || []).map((item) => item.path)))];
        if (!paths.length) {
          el.progress.hidden = true;
          report("这些远端文件夹里没有找到压缩包；可勾选“包含子文件夹”或改选其他目录。", "error");
          setState("已连接", "success");
          setBusy(false);
          return;
        }
        el.progressLabel.textContent = `已找到 ${paths.length} 个压缩包，准备解压`;
        el.progressValue.textContent = `0 / ${paths.length}`;
      }
      const task = await request("/api/remote/extract", {
        host_id: remote.host.id,
        paths,
        password: el.extractPassword.value,
        delete_after_success: el.deleteSource.checked,
      });
      remote.taskId = task.task_id;
      pollTask();
    } catch (error) {
      handleError(error);
      finishTask();
    }
  }

  async function pollTask() {
    if (!remote.taskId) return;
    try {
      const snapshot = await api(
        `/api/remote/task?task_id=${encodeURIComponent(remote.taskId)}&after=${remote.after}`,
      );
      for (const event of snapshot.events || []) {
        remote.after = Math.max(remote.after, Number(event.sequence) || 0);
        applyEvent(event);
      }
      if (snapshot.status === "running") {
        remote.timer = window.setTimeout(pollTask, 400);
        return;
      }
      if (snapshot.status === "failed") {
        report(snapshot.error || "远端解压失败", "error");
        setState("失败", "error");
      } else if (snapshot.status === "cancelled") {
        report("已取消远端解压；已经完成的压缩包不受影响。", "neutral");
        setState("已取消", "idle");
      } else {
        setState("完成", "success");
      }
      finishTask();
    } catch (error) {
      handleError(error);
      finishTask();
    }
  }

  function applyEvent(event) {
    if (event.type === "remote_progress") {
      el.progressLabel.textContent = `${event.stage}：${(event.path || "").split("/").pop()}`;
      el.progressValue.textContent = `${Number(event.index) + 1} / ${Number(event.total) || 0}`;
      const total = Number(event.total) || 1;
      el.progressBar.style.width = `${Math.round(((Number(event.index) + 1) / total) * 100)}%`;
    } else if (event.type === "remote_result") {
      const item = document.createElement("li");
      item.className = "remote-result";
      item.dataset.state = event.status;
      const header = document.createElement("div");
      header.className = "remote-result-header";
      const name = document.createElement("strong");
      name.textContent = String(event.path || "").split("/").pop();
      name.title = event.path || "";
      const status = document.createElement("span");
      status.className = "remote-result-status";
      status.textContent = event.status === "success" ? "解压成功" : "失败";
      header.append(name, status);
      const meta = document.createElement("div");
      meta.className = "remote-result-meta";
      meta.textContent = event.status === "success"
        ? `输出：${event.output_directory || "已解压"} · ${event.duration || 0}s`
        : `${event.message || "未知错误"} · ${event.duration || 0}s`;
      item.append(header, meta);
      el.results.append(item);
    } else if (event.type === "remote_done") {
      report(`远端解压完成：成功 ${event.succeeded} 个，失败 ${event.failed} 个。`, event.failed ? "error" : "success");
    }
  }

  function finishTask() {
    remote.taskId = null;
    if (remote.timer !== null) {
      window.clearTimeout(remote.timer);
      remote.timer = null;
    }
    setBusy(false);
  }

  function handleError(error) {
    report(error.message || "远端操作失败", "error");
    setState("失败", "error");
  }

  function resetBrowser() {
    remote.host = null;
    remote.tools = null;
    remote.toolName = "";
    remote.entries = [];
    remote.selected.clear();
    remote.folders = [];
    el.browser.hidden = true;
    el.results.replaceChildren();
    el.progress.hidden = true;
    renderFolders();
    setState("未连接", "idle");
    updateMainButtons();
  }

  function selectAllArchives() {
    for (const entry of remote.entries) {
      if (entry.is_archive) remote.selected.add(entry.path);
    }
    renderEntries();
    updateSelection();
  }

  function clearSelection() {
    remote.selected.clear();
    renderEntries();
    updateSelection();
  }

  async function cancelExtract() {
    if (!remote.taskId) return;
    try {
      await request("/api/remote/cancel", { task_id: remote.taskId });
      el.cancel.disabled = true;
    } catch (error) {
      report(error.message, "error");
    }
  }

  function init() {
    cacheElements();
    if (!el.section) return;
    el.addHost.addEventListener("click", () => openForm());
    el.cancelHost.addEventListener("click", closeForm);
    el.form.addEventListener("submit", saveHost);
    el.outputMode.addEventListener("change", () => {
      el.outputField.hidden = el.outputMode.value !== "custom";
    });
    el.autoInstall.addEventListener("change", () => {
      el.toolDirField.hidden = !el.autoInstall.checked;
    });
    el.trust.addEventListener("click", trustHost);
    el.up.addEventListener("click", () => listPath(remote.parent || "/"));
    el.refresh.addEventListener("click", () => listPath(el.path.value || remote.path));
    el.path.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        listPath(el.path.value);
      }
    });
    el.selectAll.addEventListener("click", selectAllArchives);
    el.clearSelection.addEventListener("click", clearSelection);
    el.addFolder.addEventListener("click", addCurrentFolder);
    el.start.addEventListener("click", startExtract);
    el.cancel.addEventListener("click", cancelExtract);
    el.toggle.addEventListener("click", () => setOpen(el.section.hidden));
    el.close.addEventListener("click", () => setOpen(false));
    el.modeOpen.addEventListener("click", () => setOpen(true));
    remote.localHint = el.modeHint.textContent;
    for (const radio of document.querySelectorAll('input[name="extract-mode"]')) {
      radio.addEventListener("change", () => {
        if (radio.checked) setMode(radio.value);
      });
    }
    if (el.startButton) {
      // 本地流程会按本地目录禁用按钮；远端模式下由这里维持正确的可用状态。
      const observer = new MutationObserver(() => updateMainButtons());
      observer.observe(el.startButton, { attributes: true, attributeFilter: ["disabled"] });
    }
    // 远端模式下“浏览添加”只走服务器；本地模式保留系统对话框。
    document.addEventListener(
      "click",
      (event) => {
        const start = event.target.closest?.("#start-button");
        if (start && remote.mode === "remote") {
          event.preventDefault();
          event.stopImmediatePropagation();
          startExtract();
          return;
        }
        const cancel = event.target.closest?.("#cancel-button");
        if (cancel && remote.mode === "remote") {
          event.preventDefault();
          event.stopImmediatePropagation();
          cancelExtract();
          return;
        }
        if (remote.mode !== "remote") return;
        const button = event.target.closest?.(".picker-button");
        if (!button || button.dataset.target !== "target-path") return;
        event.preventDefault();
        event.stopImmediatePropagation();
        setOpen(true);
        if (!remote.host) {
          report("请先连接服务器；本地待扫描路径不会参与远端解压。", "neutral");
          return;
        }
        report(
          "当前为远端解压：请用“添加当前文件夹”把服务器目录加入远端列表；切回本地解压后会恢复本地选择。",
          "neutral",
        );
        el.addFolder.focus();
      },
      true,
    );
    renderFolders();
    loadHosts();
    updateMainButtons();
  }

  function setOpen(open) {
    el.section.hidden = !open;
    el.toggle.setAttribute("aria-expanded", String(Boolean(open)));
    if (open) {
      el.section.scrollIntoView({ block: "nearest" });
      if (!remote.hosts.length) loadHosts();
    }
  }

  function updateMainButtons() {
    if (!el.startButton) return;
    if (remote.mode !== "remote") {
      el.startButton.textContent = "开始解压";
      if (el.cancelButton) el.cancelButton.textContent = "停止任务";
      return;
    }
    const ready = Boolean(
      remote.host
      && remote.toolName
      && remote.selected.size + remote.folders.length > 0
      && !remote.busy
    );
    if (el.startButton.disabled !== !ready) el.startButton.disabled = !ready;
    el.startButton.textContent = remote.busy ? "远端解压中…" : "开始远端解压";
    if (el.cancelButton) {
      el.cancelButton.hidden = false;
      if (el.cancelButton.disabled !== !remote.busy) el.cancelButton.disabled = !remote.busy;
      el.cancelButton.textContent = remote.busy ? "停止远端解压" : "停止任务";
    }
  }

  function setMode(mode) {
    if (mode === remote.mode) {
      updateMainButtons();
      return;
    }
    remote.mode = mode === "remote" ? "remote" : "local";
    document.body.classList.toggle("extract-remote-mode", remote.mode === "remote");
    el.modeNote.hidden = remote.mode !== "remote";
    const radio = document.querySelector(
      `input[name="extract-mode"][value="${remote.mode}"]`,
    );
    if (radio) radio.checked = true;
    if (remote.mode === "remote") {
      remote.localHint = el.modeHint.textContent;
      el.modeHint.textContent = "远端解压：压缩包在服务器上直接解压，本地待扫描路径不参与。";
      setOpen(true);
      if (!remote.host) {
        report("请先连接服务器；本地待扫描路径不会参与远端解压。", "neutral");
      }
    } else {
      el.modeHint.textContent = remote.localHint;
    }
    updateMainButtons();
  }

  window.addEventListener("DOMContentLoaded", init);
})();

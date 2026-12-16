// 一个页面绑定一条 SSH 连接，页面上的文件操作沿用同一套服务接口。
window.SshWorkspace = (() => {
  const url = new URL(window.location.href);
  const active = url.searchParams.has("ssh");
  const id = active ? url.searchParams.get("ssh") : "";
  const routeId = /^[a-f0-9]{32}$/.test(id) ? id : "invalid";
  const byId = (name) => document.getElementById(`ssh-workspace-${name}`);
  const settings = byId("settings");
  const form = byId("form");
  const host = byId("host");
  const port = byId("port");
  const status = byId("state");
  const disconnect = byId("disconnect");
  const connect = byId("connect");
  const manage = byId("manage");
  const remember = byId("remember");
  let current = null;
  let startup = {};
  let lastConnection = {};
  let hosts = [];
  let busy = false;
  let online = true;
  let attemptId = "";
  const preferenceKey = "toolUnRar.lastSshWorkspace";

  function tabConnection() {
    try { return JSON.parse(sessionStorage.getItem(`${preferenceKey}.${id}`)) || {}; }
    catch { return {}; }
  }

  function rememberedConnection() {
    try { return JSON.parse(window.localStorage.getItem(preferenceKey)) || {}; }
    catch { return {}; }
  }

  function syncSharedFolderScope() {
    const editor = document.getElementById("target-path-editor");
    if (!editor) return;
    const label = editor.querySelector(".extension-heading > label");
    const input = editor.querySelector(".extension-add-input");
    const picker = editor.querySelector(".picker-button");
    const stateNode = editor.querySelector(".extension-state");
    if (active) {
      const hostName = current?.name || "SSH 主机";
      editor.dataset.folderScope = "remote";
      editor.dataset.folderNote = `当前为远端主机（${hostName}）上的独立目录列表，与本机目录完全隔离保存。`;
      if (label) label.textContent = `远端任务目录 · ${hostName}`;
      if (input) input.placeholder = "输入或粘贴远端路径（如 /vol1/1000），回车添加";
      if (picker) picker.textContent = "浏览远端目录";
      if (stateNode && !input?.value) stateNode.textContent = editor.dataset.folderNote;
    } else {
      editor.dataset.folderScope = "local";
      editor.dataset.folderNote = "当前为本机目录，批量解压、垃圾清理和文件工具共用；与 SSH 远端目录完全独立。";
      if (label) label.textContent = "任务目录（全局共享）";
      if (input) input.placeholder = "输入或粘贴本机文件夹路径（支持多行），回车添加";
      if (picker) picker.textContent = "浏览本机目录";
      if (stateNode && !input?.value) stateNode.textContent = editor.dataset.folderNote;
    }
  }

  function updateConnectionDisplay() {
    byId("label").textContent = !active ? "SSH 连接" : online && current ? `SSH · ${current.name}` : "重新连接";
    byId("button").dataset.connected = String(Boolean(online && current));
    byId("button").title = current ? `${current.name} · ${current.origin}` : "";
    const runtimeLabel = current?.runtime === "native"
      ? `原生工作台 v${current.version}${current.update_deferred ? "（更新待重连）" : ""}`
      : "常驻工作台";
    const native = current?.runtime === "native"
      ? ` · 原生工作台 ${current.version}${current.update_deferred ? " · 更新待重连" : ""}` : "";
    byId("current").textContent = current && online ? `已连接 ${current.name}${native}` :
      active ? "当前连接暂不可用，可重新连接。" : "当前工作台尚未连接 SSH。";
    connect.textContent = active ? "重新连接 SSH 工作台" : "连接 SSH 工作台";
    const banner = document.getElementById("ssh-mode-banner");
    const bannerHost = document.getElementById("ssh-mode-host");
    const bannerDetail = document.getElementById("ssh-mode-detail");
    if (banner) {
      banner.hidden = !active;
      banner.dataset.state = online && current ? "connected" : "offline";
    }
    if (active && bannerHost && bannerDetail) {
      bannerHost.textContent = current ? `${current.name}${current.address ? ` (${current.address})` : ""}` : "SSH 工作台";
      bannerDetail.textContent = current && online
        ? `${runtimeLabel} · 远端目录、密码本与任务均与本机完全独立`
        : "远端连接暂不可用，可点击重新连接或返回本机模式";
    }
    document.title = active
      ? `[SSH · ${current?.name || "远端"}] toolUnRar`
      : "toolUnRar · 文件处理工作台（本机）";
    syncSharedFolderScope();
  }

  function selectPort() {
    const tab = tabConnection();
    const last = tab.host_id ? tab : lastConnection.host_id ? lastConnection : rememberedConnection();
    if (current?.host_id === host.value) port.value = current.port;
    else if (tab.host_id === host.value && Number.isInteger(tab.port)) port.value = tab.port;
    else if (startup.host_id === host.value) port.value = startup.port;
    else {
      const selected = hosts.find((item) => item.id === host.value);
      port.value = last.host_id === host.value && Number.isInteger(last.port) ? last.port : selected?.workspace_native ? 18765 : 8765;
    }
    remember.checked = startup.host_id === host.value;
  }

  function apiPath(path) {
    return active ? `/api/ssh-workspace/${routeId}${path}` : path;
  }

  function storageKey(key) {
    return active ? `${key}.ssh.${routeId}` : key;
  }

  function view(nextId = "", replace = false) {
    const next = new URL(window.location.href);
    if (nextId) {
      next.searchParams.delete("local");
      next.searchParams.set("ssh", nextId);
    } else {
      next.searchParams.delete("ssh");
      next.searchParams.set("local", "1");
    }
    next.hash = "";
    if (replace) window.location.replace(next);
    else window.location.assign(next);
  }

  function setStatus(message = "", tone = "neutral") {
    status.textContent = message;
    status.dataset.state = tone;
    if (active && !online && message) {
      document.getElementById("connection-banner-detail").textContent = message;
    }
  }

  function setBusy(value) {
    busy = value;
    connect.disabled = busy || !host.value;
    host.disabled = busy;
    port.disabled = busy;
    remember.disabled = busy || !host.value;
    disconnect.disabled = busy;
    manage.disabled = busy;
    document.getElementById("connection-local-button").disabled = busy;
  }

  async function readState(renewLocalSession = false) {
    const read = () => api(`/api/ssh-workspace?id=${encodeURIComponent(id)}`, { localWorkspace: true });
    let data;
    try {
      data = await read();
    } catch (error) {
      if (!renewLocalSession || error.status !== 403) throw error;
      // 本机服务重启后从首页取得新会话，保留现有页面和已选择的主机。
      const page = await fetch("/", { cache: "no-store", credentials: "same-origin" });
      if (!page.ok) throw error;
      await page.body?.cancel();
      data = await read();
    }
    current = data.connection;
    startup = data.startup || {};
    lastConnection = data.last || {};
    hosts = data.hosts;
    updateConnectionDisplay();
    const execution = document.getElementById("extract-execution-place");
    if (active) {
      WorkspaceLayout.setLocation(current ? `SSH · ${current.name}` : "SSH 工作台");
      execution.textContent = `运行位置：${current?.name || "SSH 工作台"}`;
    }
    if (current && !settings.open) return;
    const previous = current?.host_id || host.value || tabConnection().host_id || lastConnection.host_id || startup.host_id || rememberedConnection().host_id;
    const prompt = new Option(hosts.length ? "选择 SSH 主机" : "尚未添加 SSH 主机", "");
    host.replaceChildren(prompt, ...hosts.map((item) => new Option(
      `${item.name} · ${item.username}@${item.address}:${item.port}`, item.id)));
    if (hosts.some((item) => item.id === previous)) host.value = previous;
    else if (hosts.length === 1) host.value = hosts[0].id;
    selectPort();
    if (!hosts.length) setStatus("先在「管理 SSH 主机」中添加连接资料。");
  }

  async function open() {
    if (settings.open) return;
    disconnect.hidden = !active;
    manage.hidden = active;
    setStatus();
    setBusy(true);
    showSettings(true);
    try { await readState(); }
    catch (error) { setStatus(error.message, "error"); }
    finally { setBusy(false); }
  }

  async function observeConnectionAttempt(progressId) {
    let progress;
    try { progress = await api(`/api/ssh-workspace/attempts/${progressId}`, { localWorkspace: true }); }
    catch { /* 主请求负责显示连接失败，进度查询可以稍后重试。 */ }
    if (attemptId !== progressId) return;
    if (progress?.state === "running") setStatus(progress.stage + "…");
    if (!progress || progress.state === "running") window.setTimeout(() => {
      if (attemptId === progressId) observeConnectionAttempt(progressId);
    }, 450);
  }

  async function connectWorkspace(automatic = false) {
    if (busy) return false;
    setBusy(true);
    const progressId = createOperationId();
    attemptId = progressId;
    setStatus("正在登录 SSH…");
    observeConnectionAttempt(progressId);
    try {
      const connection = await api("/api/ssh-workspace/connect", {
        localWorkspace: true, method: "POST",
        body: JSON.stringify({ host_id: host.value, port: port.valueAsNumber, previous_id: id,
          remember: automatic ? undefined : remember.checked, attempt_id: progressId }),
      });
      try { sessionStorage.setItem(`${preferenceKey}.${connection.id}`, JSON.stringify({ host_id: host.value, port: port.valueAsNumber })); }
      catch { /* 保存过的主机仍可从本机设置读取。 */ }
      view(connection.id, automatic);
      return true;
    } catch (error) {
      attemptId = "";
      let phase = status.textContent.replace(/…$/, "");
      try {
        const progress = await api(`/api/ssh-workspace/attempts/${progressId}`, { localWorkspace: true });
        if (progress.stage !== "正在准备") phase = progress.stage;
      } catch { /* 使用已显示的最近阶段。 */ }
      setStatus(phase ? `${phase}时失败。 ${error.message}` : error.message, "error");
      setBusy(false);
      return false;
    } finally {
      attemptId = "";
    }
  }

  async function reconnect() {
    if (busy) return false;
    setBusy(true);
    try {
      await readState(true);
    } catch (error) {
      setStatus(error.message, "error");
      return false;
    } finally {
      setBusy(false);
    }
    if (!host.value) {
      showSettings(true);
      setStatus("请先选择要重连的主机。");
      return false;
    }
    return connectWorkspace(true);
  }

  async function connectOnStartup() {
    if (active || url.searchParams.has("local")) return false;
    try { await readState(); } catch { return false; }
    if (!startup.host_id || settings.open || !hosts.some((item) => item.id === startup.host_id)) return false;
    host.value = startup.host_id;
    selectPort();
    showSettings(true);
    return connectWorkspace(true);
  }

  async function disconnectWorkspace(returnDirectly = false) {
    setBusy(true);
    const controller = returnDirectly ? new AbortController() : null;
    const timeout = controller ? window.setTimeout(() => controller.abort(), 2500) : null;
    try {
      await api("/api/ssh-workspace/disconnect", { localWorkspace: true, method: "POST", body: JSON.stringify({ id }),
        signal: controller?.signal });
      view("", returnDirectly);
    } catch (error) {
      if (returnDirectly) view("", true);
      else { setStatus(error.message, "error"); setBusy(false); }
    } finally {
      if (timeout !== null) window.clearTimeout(timeout);
    }
  }

  document.body.classList.toggle("is-ssh-workspace", active);
  if (active) {
    byId("label").textContent = "SSH 工作台";
    WorkspaceLayout.setLocation("SSH 工作台");
    const banner = document.getElementById("ssh-mode-banner");
    if (banner) banner.hidden = false;
    document.title = "[SSH · 远端] toolUnRar";
  } else {
    document.title = "toolUnRar · 文件处理工作台（本机）";
  }
  window.addEventListener("DOMContentLoaded", syncSharedFolderScope, { once: true });
  requestAnimationFrame(syncSharedFolderScope);
  document.getElementById("ssh-mode-local")?.addEventListener("click", () => disconnectWorkspace(true));
  function showSettings(visible) {
    if (visible) {
      if (!settings.open) settings.showModal();
    } else if (settings.open) {
      settings.close();
    }
    byId("button").setAttribute("aria-expanded", String(Boolean(settings.open)));
  }
  settings.addEventListener("cancel", (event) => {
    event.preventDefault();
    if (!busy) showSettings(false);
  });
  let pressedBackdrop = false;
  const onBackdrop = (event) => {
    const bounds = settings.getBoundingClientRect();
    return event.target === settings && (event.clientX < bounds.left || event.clientX > bounds.right
      || event.clientY < bounds.top || event.clientY > bounds.bottom);
  };
  settings.addEventListener("pointerdown", (event) => { pressedBackdrop = onBackdrop(event); });
  settings.addEventListener("click", (event) => {
    if (!busy && pressedBackdrop && onBackdrop(event)) showSettings(false);
    pressedBackdrop = false;
  });
  byId("button").addEventListener("click", () => {
    if (!settings.open) open();
    else if (!busy) showSettings(false);
  });
  document.getElementById("ssh-mode-manage")?.addEventListener("click", () => {
    if (!settings.open) open();
    else if (!busy) showSettings(false);
  });
  byId("close").addEventListener("click", () => { if (!busy) showSettings(false); });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    connectWorkspace();
  });
  host.addEventListener("change", () => { selectPort(); setBusy(false); });
  disconnect.addEventListener("click", () => disconnectWorkspace());
  document.getElementById("connection-local-button").addEventListener("click", () => disconnectWorkspace(true));
  manage.addEventListener("click", () => {
    showSettings(false);
    window.RemoteExtraction?.manageHosts();
  });

  return { active, apiPath, storageKey, open, reconnect, connectOnStartup,
    setOnline(value) { online = value; if (active) updateConnectionDisplay(); },
    get origin() { return current?.origin || ""; },
    initialize: () => active ? readState() : Promise.resolve() };
})();

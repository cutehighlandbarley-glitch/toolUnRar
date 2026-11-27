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
  const preferenceKey = "toolUnRar.lastSshWorkspace";

  function rememberedConnection() {
    try { return JSON.parse(window.localStorage.getItem(preferenceKey)) || {}; }
    catch { return {}; }
  }

  function updateConnectionDisplay() {
    byId("label").textContent = !active ? "SSH 连接" : online && current ? "管理连接" : "重新连接";
    byId("button").dataset.connected = String(Boolean(online && current));
    byId("button").title = current ? `${current.name} · ${current.origin}` : "";
    const native = current?.runtime === "native"
      ? ` · 原生工作台 ${current.version}${current.update_deferred ? " · 更新待重连" : ""}` : "";
    byId("current").textContent = current && online ? `已连接 ${current.name}${native}` :
      active ? "当前连接暂不可用，可重新连接。" : "当前工作台尚未连接 SSH。";
    connect.textContent = active ? "重新连接 SSH 工作台" : "连接 SSH 工作台";
  }

  function selectPort() {
    const last = lastConnection.host_id ? lastConnection : rememberedConnection();
    if (current?.host_id === host.value) port.value = current.port;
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
      if (startup.host_id) next.searchParams.set("local", "1");
    }
    next.hash = "";
    if (replace) window.location.replace(next);
    else window.location.assign(next);
  }

  function setStatus(message = "", tone = "neutral") {
    status.textContent = message;
    status.dataset.state = tone;
  }

  function setBusy(value) {
    busy = value;
    connect.disabled = busy || !host.value;
    host.disabled = busy;
    port.disabled = busy;
    remember.disabled = busy || !host.value;
    disconnect.disabled = busy;
    manage.disabled = busy;
  }

  async function readState() {
    const data = await api(`/api/ssh-workspace?id=${encodeURIComponent(id)}`, { localWorkspace: true });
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
    if (current && settings.hidden) return;
    const previous = current?.host_id || host.value || startup.host_id || lastConnection.host_id || rememberedConnection().host_id;
    const prompt = new Option(hosts.length ? "选择 SSH 主机" : "尚未添加 SSH 主机", "");
    host.replaceChildren(prompt, ...hosts.map((item) => new Option(
      `${item.name} · ${item.username}@${item.address}:${item.port}`, item.id)));
    if (hosts.some((item) => item.id === previous)) host.value = previous;
    else if (hosts.length === 1) host.value = hosts[0].id;
    selectPort();
    if (!hosts.length) setStatus("先在「管理 SSH 主机」中添加连接资料。");
  }

  async function open() {
    if (!settings.hidden) return;
    disconnect.hidden = !active;
    manage.hidden = active;
    setStatus();
    setBusy(true);
    showSettings(true);
    try { await readState(); }
    catch (error) { setStatus(error.message, "error"); }
    finally { setBusy(false); }
  }

  async function connectWorkspace(automatic = false) {
    if (busy) return false;
    setBusy(true);
    const selection = hosts.find((item) => item.id === host.value);
    setStatus(selection?.workspace_native ? "正在连接 SSH，并检查原生工作台版本…"
      : selection?.workspace_autostart ? "正在连接 SSH，必要时启动已有工作台…"
      : "正在建立 SSH 连接并检查远端工作台…");
    try {
      const connection = await api("/api/ssh-workspace/connect", {
        localWorkspace: true, method: "POST",
        body: JSON.stringify({ host_id: host.value, port: port.valueAsNumber, previous_id: id,
          remember: automatic ? undefined : remember.checked }),
      });
      view(connection.id, automatic);
      return true;
    } catch (error) {
      setStatus(error.message, "error");
      setBusy(false);
      return false;
    }
  }

  async function connectOnStartup() {
    if (active || url.searchParams.has("local")) return false;
    try { await readState(); } catch { return false; }
    if (!startup.host_id || !settings.hidden || !hosts.some((item) => item.id === startup.host_id)) return false;
    host.value = startup.host_id;
    selectPort();
    showSettings(true);
    return connectWorkspace(true);
  }

  async function disconnectWorkspace() {
    setBusy(true);
    try {
      await api("/api/ssh-workspace/disconnect", { localWorkspace: true, method: "POST", body: JSON.stringify({ id }) });
      view();
    } catch (error) {
      setStatus(error.message, "error");
      setBusy(false);
    }
  }

  document.body.classList.toggle("is-ssh-workspace", active);
  if (active) {
    byId("label").textContent = "SSH 工作台";
    WorkspaceLayout.setLocation("SSH 工作台");
  }
  function showSettings(visible) {
    settings.hidden = !visible;
    byId("button").setAttribute("aria-expanded", String(visible));
    if (visible) WorkspaceLayout.reveal(settings, { block: "nearest" });
  }
  byId("button").addEventListener("click", () => {
    if (settings.hidden) open();
    else if (!busy) showSettings(false);
  });
  byId("close").addEventListener("click", () => { if (!busy) showSettings(false); });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    connectWorkspace();
  });
  host.addEventListener("change", () => { selectPort(); setBusy(false); });
  disconnect.addEventListener("click", disconnectWorkspace);
  manage.addEventListener("click", () => {
    showSettings(false);
    window.RemoteExtraction?.manageHosts();
  });

  return { active, apiPath, storageKey, open, connectOnStartup,
    setOnline(value) { online = value; if (active) updateConnectionDisplay(); },
    get origin() { return current?.origin || ""; },
    initialize: () => active ? readState() : Promise.resolve() };
})();

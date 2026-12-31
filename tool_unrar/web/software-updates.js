// 更新属于打开页面的客户端。切换 SSH 工作台后，仍由本机查询和下载。
(() => {
  "use strict";

  const byId = (name) => document.getElementById(`update-${name}`);
  const dialog = byId("dialog");
  const trigger = byId("version");
  const mark = byId("brand");
  const check = byId("check");
  const auto = byId("auto");
  const ignore = byId("ignore");
  const names = {
    "Windows-x64-Desktop": "Windows 桌面版", "Windows-x64-Launcher": "Windows 网页版",
    "NAS-linux-amd64": "NAS 容器版", source: "源码版", native: "SSH 原生工作台",
  };
  let state = null;
  let timer = null;
  let revision = 0;
  let busy = false;

  function message(id, text) {
    const node = byId(id);
    node.textContent = text || "";
    node.hidden = !text;
  }

  function installing(s) {
    return ["testing", "waiting", "restarting"].includes(s?.install?.status);
  }

  function renderPackage(s) {
    const download = s.download;
    const running = download.status === "running";
    const ready = download.status === "ready" && s.latest === download.version;
    const hasPackage = Boolean(s.available && s.download_url);
    byId("package").hidden = !hasPackage && !running && !ready;
    byId("filename").textContent = hasPackage ? `${s.name} · ${formatBytes(s.size)}` : download.name || "";
    byId("download").hidden = !hasPackage || !s.can_download || !s.sha256 || running || ready;
    byId("cancel").hidden = !running;
    const applying = installing(s);
    const installable = ready && s.can_install && s.available;
    byId("install").hidden = !installable || applying;
    byId("install").disabled = busy;
    byId("cancel-install").hidden = !applying || s.install.status === "restarting";
    byId("cancel-install").disabled = busy;
    byId("open").hidden = !ready || applying;
    byId("download").disabled = busy || applying;
    message("install-state", s.install?.message);
    byId("install-state").classList.toggle("is-error", s.install?.status === "failed");
    const browser = byId("browser");
    browser.hidden = !hasPackage || applying || ready || running;
    if (hasPackage) browser.href = s.download_url;
    else browser.removeAttribute("href");
    const progress = byId("progress");
    progress.hidden = !running;
    const percent = running ? Math.min(100, Math.floor(download.received * 100 / download.size)) : 0;
    progress.value = percent;
    const result = running ? `正在下载 · ${percent}% · ${formatBytes(download.received)} / ${formatBytes(download.size)}`
      : ready && !installable ? `${download.message}，文件位于 ${download.path}`
      : download.version === s.latest ? download.message : "";
    message("result", applying ? "" : result);
    byId("open").title = ready ? download.path : "";
    byId("result").classList.toggle("is-error", download.status === "failed");
    byId("digest").hidden = !s.sha256;
    byId("digest").querySelector("code").textContent = s.sha256 || "";
    byId("instructions").hidden = applying;
    byId("instructions").textContent = s.variant === "NAS-linux-amd64"
      ? "在电脑上下载离线包。待任务结束后，按随包说明更新镜像，保留原有挂载目录和配置。"
      : s.can_install ? "点击「安装并重启」后先试运行新版，任务结束后自动重启。保留设置、密码本和记录，并备份旧程序。"
      : "下载不会中断任务。升级前先备份数据，等任务完成并退出旧版，按包内说明更新程序。";
  }

  function render() {
    if (!state) return;
    const s = state;
    const native = s.variant === "native";
    const update = s.available && !s.ignored;
    const running = s.download.status === "running";
    const label = installing(s) ? "更新中" : running ? "下载中" : update ? `新版 v${s.latest}` : `v${s.current}`;
    trigger.textContent = label;
    for (const button of [trigger, mark]) {
      button.classList.toggle("has-update", update || running);
      button.title = `软件更新 · ${label}`;
      button.setAttribute("aria-label", button.title);
    }
    const headline = installing(s) ? `正在更新到 v${s.latest}`
      : native ? "由 SSH 客户端同步版本" : s.checking ? "正在检查更新…"
      : s.available ? (s.ignored ? "已跳过这个版本" : `发现新版本 v${s.latest}`)
      : s.error ? "暂时无法完成检查" : !s.latest ? "尚未检查更新"
      : s.current === s.latest ? "已是最新正式版" : "当前版本高于最新正式版";
    byId("headline").textContent = headline;
    const format = s.single_exe ? " · 单文件" : s.variant === "Windows-x64-Desktop" ? " · 目录版" : "";
    byId("current").textContent = `${names[s.variant] || "工作台"}${format} · v${s.current}`;
    byId("time").textContent = s.checked_at ? `上次检查 ${formatTimestamp(s.checked_at * 1000)}` : "";
    byId("github").href = s.release_url;
    check.disabled = busy || s.checking || installing(s);
    check.hidden = native;
    if (!busy) auto.checked = s.automatic;
    auto.disabled = busy || !s.can_enable;
    byId("auto-row").hidden = !s.can_enable;
    if (!s.can_enable) {
      byId("privacy").textContent = native ? "请在本机更新客户端，重新连接后自动同步。执行中的任务会优先保留。"
        : "当前环境已关闭自动检查，可手动查询 GitHub 正式版。";
    }
    ignore.hidden = !s.available || installing(s);
    ignore.disabled = busy || installing(s);
    ignore.textContent = s.ignored ? "恢复提醒" : "跳过此版本";
    byId("release").hidden = !s.available || installing(s);
    byId("latest").textContent = s.available ? `版本说明${s.published ? " · " + s.published.slice(0, 10) : ""}` : "";
    const notes = (s.notes || "").split(/\r?\n## 选择一个下载包/)[0]
      .replace(/^## 本次更新\s*/, "").replace(/^#+\s+/gm, "").replace(/^- /gm, "• ").replace(/`/g, "");
    byId("notes").textContent = notes.trim() || "请到 GitHub 发布页查看完整说明。";
    message("notice", s.error ? s.error + (s.latest ? "。下方为上次成功检查的结果。" : "")
      : s.available && !s.download_url ? "本次发布未提供匹配的安装包，请查看 GitHub 发布页。" : "");
    renderPackage(s);
  }

  function schedule() {
    clearTimeout(timer);
    if (document.hidden && !dialog.open) return;
    const inProgress = state?.download.status === "running" || state?.checking || installing(state);
    // 多个标签页共用服务端缓存。只有发现到期，才会向 GitHub 发起检查。
    const delay = inProgress ? 700 : (dialog.open ? 15000 : 1800000);
    timer = setTimeout(() => refresh(true), delay);
  }

  async function request(action = "", data) {
    const options = { localWorkspace: true };
    if (data) Object.assign(options, { method: "POST", body: JSON.stringify(data) });
    return api(`/api/updates${action ? "/" + action : ""}`, options);
  }

  async function refresh(automatic = false) {
    if (busy) return;
    const ticket = ++revision;
    try {
      const s = await request();
      if (ticket !== revision) return;
      if (installing(state) && s.current !== state.current) {
        // 网页启动器重启后需要同时刷新页面资源和会话。
        location.reload();
        return;
      }
      state = s;
      render();
      if (automatic && s.due && !installing(s)) await change("check", { automatic: true });
    } catch (error) {
      if (ticket !== revision || !dialog.open) return;
      if (installing(state)) {
        if (error.status === 403) location.reload();
        else message("notice", "正在等待工作台重新连接，请稍候…");
      } else {
        message("notice", "暂时无法读取版本信息，请稍后重试。");
      }
    } finally {
      if (ticket === revision) schedule();
    }
  }

  async function change(action, data) {
    if (busy) return;
    busy = true;
    ++revision;
    if (state && action === "check") {
      state.error = "";
      state.checking = true;
    }
    check.disabled = true;
    render();
    try {
      state = await request(action, data);
    } catch (error) {
      if (state) {
        state.checking = false;
        state.error = error.message;
      }
      else message("notice", error.message);
    } finally {
      busy = false;
      check.disabled = false;
      render();
      schedule();
    }
  }

  function show() {
    dialog.showModal();
    render();
    refresh();
  }
  mark.addEventListener("click", show);
  trigger.addEventListener("click", show);
  byId("close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
  });
  check.addEventListener("click", () => change("check", {}));
  auto.addEventListener("change", async () => {
    await change("preferences", { automatic: auto.checked });
    if (state?.due) refresh(true);
  });
  ignore.addEventListener("click", () => change("preferences", { ignore: state.ignored ? "" : state.latest }));
  byId("download").addEventListener("click", () => change("download", { version: state.latest }));
  byId("cancel").addEventListener("click", () => change("cancel", {}));
  byId("install").addEventListener("click", () => change("install", { version: state.latest }));
  byId("cancel-install").addEventListener("click", () => change("cancel-install", {}));
  byId("open").addEventListener("click", () => change("open", {}));
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) clearTimeout(timer);
    else refresh(true);
  });
  // 不阻塞工作台首屏。网络异常只显示在版本详情里。
  window.addEventListener("load", () => {
    if (!document.hidden) setTimeout(() => refresh(true), 900);
  }, { once: true });
})();

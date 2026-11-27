// 本机、NAS 和 SSH 工作台共用页面内的目录浏览区。
window.NasIntegration = (() => {
  let state = { enabled: false };
  let picker = null;
  const browser = document.getElementById("workspace-browser");
  const cancelled = { cancelled: true, path: "", paths: [] };

  async function initialize() {
    state = await api("/api/nas");
    document.getElementById("nas-runtime-tools").hidden = !state.enabled;
    if (!state.enabled) return;
    if (!SshWorkspace.active) WorkspaceLayout.setLocation("飞牛 NAS");
    document.getElementById("backup-open").hidden = true;
    window.RemoteExtraction?.sync();
    document.getElementById("nas-runtime-state").textContent = state.message;
    const callbackUrl = (SshWorkspace.origin || location.origin) + state.download_hook.path;
    document.getElementById("nas-callback-url").value = callbackUrl;
    document.getElementById("nas-callback-key").value = state.download_hook.key;
    document.getElementById("nas-source-prefix").textContent = state.download_hook.source_prefix;
    document.querySelector(".monitor-safety-note").textContent = "首次启用只建立基线；整组分卷稳定且无下载标记后才会入队。NAS 服务常驻运行，浏览器关闭不影响任务。下载完成回调仍会复核路径和文件稳定性。";
    document.getElementById("nas-copy-hook").onclick = () => {
      const text = JSON.stringify({ url: callbackUrl,
        header: "X-Tool-Download-Key", key: state.download_hook.key,
        body: { path: state.download_hook.source_prefix + "/下载内容", source: "下载器", download_id: "任务编号" } }, null, 2);
      copyText(text, "下载回调配置已复制").catch((error) => toast(error.message, "error"));
    };
  }

  function node(tag, className = "", text = "") {
    const result = document.createElement(tag);
    result.className = className;
    result.textContent = text;
    return result;
  }

  function pick(options = {}) {
    // 只有「浏览添加」使用部署指定的起始目录，其他选择器仍以调用方提供的路径打开。
    const start = options.kind === "target" ? state.browse_start : "";
    options = { ...options, kind: ["target", "output", "quarantine", "directory"].includes(options.kind) ? "directory" : "file" };
    if (picker) closeBrowser();
    const opener = document.activeElement;
    WorkspaceLayout.mountPicker(browser);
    const loadDirectory = options.loadDirectory || ((path, kind) => api(`/api/nas/browse?path=${encodeURIComponent(path)}&kind=${kind}`));
    return new Promise((resolve) => {
      const section = node("section", "workspace-path-browser");
      const title = options.title || (options.multiple ? "选择垃圾样本" : "浏览目录");
      section.setAttribute("aria-label", title);
      const heading = node("div", "section-heading");
      heading.append(node("h3", "", title));
      const close = node("button", "button button-secondary", "收起浏览");
      close.type = "button";
      heading.append(close);
      const navigation = node("form", "nas-path-navigation");
      const up = node("button", "button button-secondary", "上级");
      up.type = "button";
      const mounts = node("button", "button button-secondary", state.enabled ? "挂载目录" : "磁盘根目录");
      mounts.type = "button";
      const input = node("input");
      input.type = "text";
      input.setAttribute("aria-label", "目录路径");
      input.placeholder = "选择或输入完整目录路径";
      const go = node("button", "button button-secondary", "进入");
      go.type = "submit";
      navigation.append(up);
      if (!options.loadDirectory) navigation.append(mounts);
      navigation.append(input, go);
      const filter = node("input", "nas-path-filter");
      filter.type = "search";
      filter.placeholder = "筛选当前目录";
      filter.setAttribute("aria-label", "筛选当前目录");
      const status = node("p", "extension-state");
      status.setAttribute("role", "status");
      const list = node("div", "candidate-list nas-path-list");
      const empty = node("p", "nas-path-empty extension-state", "没有匹配的项目");
      empty.hidden = true;
      const actions = node("div", "nas-path-actions");
      const selectedCount = node("span", "extension-state", "请选择目录");
      const choose = node("button", "button button-primary", options.multiple ? "学习选中文件" : options.kind === "directory" ? "使用当前目录" : "使用选中文件");
      choose.type = "button";
      choose.hidden = Boolean(options.readOnly);
      actions.append(selectedCount, choose);
      section.append(heading, navigation, filter, status, list, actions);
      browser.replaceChildren(section);
      browser.hidden = false;
      const current = { path: "", parent: "", selection: new Set(), revision: 0, ready: false,
        entries: [], truncated: false, finish };
      picker = current;
      function finish(value) {
        if (picker !== current) return;
        picker = null;
        browser.hidden = true;
        browser.replaceChildren();
        WorkspaceLayout.restorePicker(browser);
        if (opener?.getClientRects().length) opener.focus({ preventScroll: true });
        resolve(value);
      }
      function update() {
        selectedCount.textContent = options.multiple ? `已选 ${current.selection.size} 个文件` : current.path || "请选择目录";
        choose.disabled = !current.ready || (options.kind === "directory" ? !current.path : !current.selection.size);
      }
      function filterEntries() {
        if (!current.ready) return;
        const keyword = filter.value.trim().toLocaleLowerCase();
        let matched = 0;
        for (const { row, name } of current.entries) {
          row.hidden = Boolean(keyword) && !name.includes(keyword);
          if (!row.hidden) matched++;
        }
        empty.hidden = !keyword || matched > 0;
        list.scrollTop = 0;
        const count = keyword ? `显示 ${matched} / ${current.entries.length} 项` :
          current.entries.length ? `${current.entries.length} 项` : "当前目录没有可显示的项目";
        const note = current.truncated ? " · 列表未完整加载，可直接输入子目录路径" :
          options.multiple && current.entries.length ? " · 已选文件跨目录保留" : "";
        status.textContent = count + note;
      }
      async function browse(path, fallbackToMounts = false) {
        const revision = ++current.revision;
        current.ready = false;
        choose.disabled = true;
        list.inert = true;
        filter.disabled = true;
        status.textContent = "正在读取目录…";
        try {
          const kind = options.kind === "directory" && !options.readOnly ? "directory" : "file";
          const data = await loadDirectory(path || "", kind);
          if (picker !== current || revision !== current.revision) return;
          current.path = data.path;
          if (!options.multiple) current.selection.clear();
          current.parent = data.parent;
          input.value = data.path;
          up.disabled = !data.path || data.parent === data.path;
          mounts.disabled = !data.path;
          current.truncated = data.truncated;
          current.entries = data.entries.map((entry) => {
            const row = node("div", "candidate-item nas-path-entry");
            if (entry.is_directory) {
              const enter = node("button", "button button-quiet", "▣ " + entry.name);
              enter.type = "button";
              enter.title = entry.path;
              enter.addEventListener("click", () => browse(entry.path));
              row.append(enter);
            } else if (options.readOnly) {
              row.append(node("span", "", entry.name));
            } else {
              const label = node("label", "nas-path-choice");
              const checkbox = node("input");
              checkbox.type = options.multiple ? "checkbox" : "radio";
              checkbox.name = "nas-picker-file";
              checkbox.checked = current.selection.has(entry.path);
              checkbox.addEventListener("change", () => {
                if (!options.multiple) current.selection.clear();
                if (checkbox.checked) current.selection.add(entry.path); else current.selection.delete(entry.path);
                update();
              });
              label.append(checkbox, node("span", "", entry.name));
              row.append(label);
            }
            return { row, name: entry.name.toLocaleLowerCase() };
          });
          list.replaceChildren(...current.entries.map((entry) => entry.row), empty);
          filter.value = "";
          filter.disabled = !current.entries.length;
          list.inert = false;
          current.ready = true;
          filterEntries();
          update();
        } catch (error) {
          if (picker !== current || revision !== current.revision) return;
          if (fallbackToMounts) return browse("");
          status.textContent = error.message;
          mounts.disabled = false;
          choose.disabled = true;
        }
      }
      navigation.addEventListener("submit", (event) => { event.preventDefault(); browse(input.value); });
      up.addEventListener("click", () => browse(current.parent));
      mounts.addEventListener("click", () => browse(""));
      filter.addEventListener("input", filterEntries);
      close.addEventListener("click", () => finish(cancelled));
      section.addEventListener("keydown", (event) => {
        if (event.key === "Escape") { event.preventDefault(); finish(cancelled); }
      });
      choose.addEventListener("click", () => finish({ cancelled: false,
        path: options.kind === "directory" ? current.path : [...current.selection][0], paths: [...current.selection] }));
      WorkspaceLayout.reveal(section, { behavior: "instant", block: "nearest" });
      input.focus({ preventScroll: true });
      const initial = start || options.initial_path || "";
      browse(initial, Boolean(initial) && !options.readOnly && !options.loadDirectory);
    });
  }

  function closeBrowser() { picker?.finish(cancelled); }

  return { initialize, pick, closeBrowser, get enabled() { return Boolean(state.enabled); },
    showDirectory: (path, options = {}) => pick({ ...options, initial_path: path, readOnly: true }) };
})();

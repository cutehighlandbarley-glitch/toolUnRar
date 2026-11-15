// NAS 仅适配常驻状态和网页文件选择，目录列表、任务和垃圾学习继续使用公共组件。
window.NasIntegration = (() => {
  let state = { enabled: false };
  let picker = null;

  async function initialize() {
    state = await api("/api/nas");
    document.getElementById("nas-runtime-tools").hidden = !state.enabled;
    if (!state.enabled) return;
    document.querySelector(".brand-lockup small").textContent = "NAS 文件工作台";
    document.querySelector(".brand-lockup").setAttribute("aria-label", "toolUnRar NAS 文件工作台");
    document.querySelector(".system-status small").textContent = "NAS 常驻服务";
    document.getElementById("nas-runtime-state").textContent = state.message;
    document.getElementById("nas-callback-url").value = location.origin + state.download_hook.path;
    document.getElementById("nas-callback-key").value = state.download_hook.key;
    document.getElementById("nas-source-prefix").textContent = state.download_hook.source_prefix;
    document.querySelector(".monitor-safety-note").textContent = "首次启用只建立基线；整组分卷稳定且无下载标记后才会入队。NAS 服务常驻运行，浏览器关闭不影响任务。下载完成回调仍会复核路径和文件稳定性。";
    document.getElementById("nas-copy-hook").addEventListener("click", () => {
      const text = JSON.stringify({ url: location.origin + state.download_hook.path,
        header: "X-Tool-Download-Key", key: state.download_hook.key,
        body: { path: state.download_hook.source_prefix + "/下载内容", source: "下载器", download_id: "任务编号" } }, null, 2);
      copyText(text, "下载回调配置已复制").catch((error) => toast(error.message, "error"));
    });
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
    if (picker) return Promise.reject(new Error("请先完成当前目录选择"));
    return new Promise((resolve) => {
      const dialog = node("dialog", "nas-path-dialog");
      dialog.setAttribute("aria-label", options.multiple ? "选择 NAS 垃圾样本" : "浏览 NAS 目录");
      const heading = node("div", "section-heading");
      heading.append(node("h3", "", options.multiple ? "选择 NAS 垃圾样本" : "浏览 NAS 文件"));
      const close = node("button", "button button-secondary", "关闭");
      close.type = "button";
      heading.append(close);
      const navigation = node("form", "nas-path-navigation");
      const up = node("button", "button button-secondary", "上级");
      up.type = "button";
      const input = node("input");
      input.type = "text";
      input.setAttribute("aria-label", "NAS 目录路径");
      input.placeholder = "选择挂载目录，或输入目录路径";
      const go = node("button", "button button-secondary", "进入");
      go.type = "submit";
      navigation.append(up, input, go);
      const status = node("p", "extension-state");
      status.setAttribute("role", "status");
      const list = node("div", "candidate-list nas-path-list");
      const actions = node("div", "nas-path-actions");
      const selectedCount = node("span", "extension-state", "请选择目录");
      const choose = node("button", "button button-primary", options.multiple ? "学习选中文件" : options.kind === "directory" ? "使用当前目录" : "使用选中文件");
      choose.type = "button";
      choose.hidden = Boolean(options.readOnly);
      actions.append(selectedCount, choose);
      dialog.append(heading, navigation, status, list, actions);
      document.body.append(dialog);
      const current = { dialog, path: "", parent: "", selection: new Set(), revision: 0 };
      picker = current;
      function finish(value) {
        if (picker !== current) return;
        picker = null;
        dialog.close();
        dialog.remove();
        resolve(value);
      }
      function update() {
        selectedCount.textContent = options.multiple ? `已选 ${current.selection.size} 个文件` : current.path || "请选择挂载目录";
        choose.disabled = options.kind === "directory" ? !current.path : !current.selection.size;
      }
      async function browse(path, fallbackToMounts = false) {
        const revision = ++current.revision;
        choose.disabled = true;
        status.textContent = "正在读取 NAS 目录…";
        try {
          const kind = options.kind === "directory" && !options.readOnly ? "directory" : "file";
          const data = await api(`/api/nas/browse?path=${encodeURIComponent(path || "")}&kind=${kind}`);
          if (picker !== current || revision !== current.revision) return;
          current.path = data.path;
          if (!options.multiple) current.selection.clear();
          current.parent = data.parent;
          input.value = data.path;
          up.disabled = !data.path;
          list.replaceChildren();
          for (const entry of data.entries) {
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
            list.append(row);
          }
          status.textContent = data.truncated ? "当前目录项目较多，仅显示部分项目；可直接输入子目录路径。" : data.entries.length ? "点击目录进入；已选文件跨目录保留。" : "当前目录没有可显示的项目";
          update();
        } catch (error) {
          if (picker !== current || revision !== current.revision) return;
          if (fallbackToMounts) return browse("");
          status.textContent = error.message;
          choose.disabled = true;
        }
      }
      navigation.addEventListener("submit", (event) => { event.preventDefault(); browse(input.value); });
      up.addEventListener("click", () => browse(current.parent));
      close.addEventListener("click", () => finish({ cancelled: true, path: "", paths: [] }));
      dialog.addEventListener("cancel", (event) => { event.preventDefault(); finish({ cancelled: true, path: "", paths: [] }); });
      choose.addEventListener("click", () => finish({ cancelled: false,
        path: options.kind === "directory" ? current.path : [...current.selection][0], paths: [...current.selection] }));
      dialog.showModal();
      browse(start || options.initial_path || "", Boolean(start));
    });
  }

  return { initialize, pick, get enabled() { return Boolean(state.enabled); },
    showDirectory: (path) => pick({ initial_path: path, readOnly: true }) };
})();

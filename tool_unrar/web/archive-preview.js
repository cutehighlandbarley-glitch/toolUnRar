// 预览与实际解压共用目录和配置。只切换右侧结果，保留上一次解压的日志和筛选条件。
window.ArchivePreview = (() => {
  const byId = (id) => document.getElementById(id);
  const button = byId("preview-archives");
  const policy = byId("source-policy");
  const section = byId("archive-preview");
  const progress = byId("archive-preview-progress");
  const control = byId("archive-preview-control");
  const list = byId("archive-preview-list");
  const status = byId("archive-preview-status");
  const notice = byId("archive-preview-notices");
  const description = byId("archive-preview-policy");
  let running = false;
  let draft = "";
  let policyText = "";
  let ready = false;

  function sync(loaded = false) {
    ready ||= loaded;
    const remote = document.body.classList.contains("extract-remote-mode");
    policy.checked = elements.deleteAfterSuccess.checked;
    policy.disabled = !ready || extractionRunning || running;
    button.hidden = remote || extractionRunning;
    button.disabled = !ready || localStartBlocked();
    button.textContent = running ? "扫描中…" : "仅扫描预览";
  }

  function dismiss() {
    if (section.hidden) return;
    section.hidden = true;
    list.replaceChildren();
    notice.replaceChildren();
    draft = "";
    WorkspaceLayout.refreshViewport();
  }

  function changed() {
    sync();
    if (section.hidden || !policyText) return;
    if (!draft) {
      description.textContent = "这是接回的预览，执行前请核对当前目录和源包选项。";
      return;
    }
    const modified = JSON.stringify(readSettings()) !== draft;
    description.textContent = modified ? "目录或选项已更改，请重新预览。开始解压时会按最新设置扫描。" : policyText;
    description.classList.toggle("preview-modified", modified);
  }

  function showResult(result) {
    if (section.hidden) return;
    progress.hidden = true;
    const count = result.total_count;
    status.textContent = result.cancelled ? "扫描已停止，未解压或删除文件" :
      count ? `检查了 ${result.file_count} 个文件，发现 ${count} 个压缩包` :
        `检查了 ${result.file_count} 个文件，未找到匹配的压缩包`;
    const conflict = { skip: "跳过同名文件", rename: "同名文件自动改名", overwrite: "覆盖同名文件" };
    const source = result.delete_after_success ? "成功后删除源包" : "保留源包";
    const note = result.extract_generated_archives ? "新解出的压缩包将在执行时继续识别。" : "";
    policyText = result.cancelled ? "" : count
      ? `执行时会重新扫描，${conflict[result.overwrite_mode] || "按当前冲突设置处理"}，${source}。${note}`
      : "可检查目录开关、子目录和后缀设置。";
    description.textContent = policyText;
    const notices = [...result.warnings];
    if (result.warning_count > notices.length) notices.push(`共 ${result.warning_count} 条提示，仅列出前 ${notices.length} 条。`);
    if (result.limited) notices.unshift(`预览列出前 ${result.items.length} 项，执行时会扫描全部匹配文件。`);
    notice.hidden = !notices.length;
    notice.textContent = notices.join("\n");

    const rows = document.createDocumentFragment();
    for (const item of result.items) {
      const row = document.createElement("li");
      const name = document.createElement("strong");
      name.textContent = getPathBasename(item.path);
      const tag = document.createElement("span");
      tag.dataset.state = item.status;
      tag.textContent = { new: "新目录", existing: "已有目录", blocked: "请检查目录" }[item.status];
      const origin = document.createElement("code");
      origin.textContent = item.path;
      const target = document.createElement("code");
      target.textContent = `预计输出  ${item.output_directory}`;
      row.append(name, tag, origin, target);
      rows.append(row);
    }
    list.replaceChildren(rows);
    list.hidden = !result.items.length;
    list.scrollTop = 0;
    changed();
  }

  async function scan(resumeId = "") {
    if (running || extractionRunning || (!resumeId && button.disabled)) return;
    if (!resumeId) {
      try {
        folderEditors.extract.commitDraft();
        folderEditors.extract.requireActive();
      } catch (error) {
        toast(error.message, "error");
        return;
      }
    }
    const settings = resumeId ? {} : readSettings();
    draft = resumeId ? "" : JSON.stringify(settings);
    policyText = "";
    running = true;
    updatePasswordAddControls();
    section.hidden = false;
    notice.hidden = list.hidden = true;
    description.classList.remove("preview-modified");
    description.textContent = "只读取目录和文件头，不解压、不删除。";
    status.textContent = "";
    control.textContent = "停止扫描";
    control.disabled = false;
    try {
      const result = await runWorkspaceOperation("/api/extract/preview", progress.id, resumeId, settings, (snapshot) => {
        if (snapshot.state === "running") status.textContent = snapshot.detail || "";
      });
      showResult(result);
    } catch (error) {
      progress.hidden = true;
      status.textContent = error.status === 404 ? "当前工作台尚未支持预览，请重新连接或更新服务。" : error.message;
      description.textContent = "预览未完成，没有执行解压。";
    } finally {
      running = false;
      control.textContent = "关闭预览";
      control.disabled = false;
      updatePasswordAddControls();
      WorkspaceLayout.refreshViewport();
    }
  }

  control.addEventListener("click", async () => {
    if (!running) {
      dismiss();
      WorkspaceLayout.showPane("input");
      button.focus({ preventScroll: true });
      return;
    }
    control.disabled = true;
    try {
      const result = await api("/api/extract/preview/stop", {
        method: "POST", body: JSON.stringify({ operation_id: progress.dataset.operationId }),
      });
      if (!running) return;
      if (result.accepted) control.textContent = "正在停止…";
      else control.disabled = false;
    } catch (error) {
      control.disabled = false;
      toast(error.message, "error");
    }
  });
  policy.addEventListener("change", () => {
    elements.deleteAfterSuccess.checked = policy.checked;
    elements.deleteAfterSuccess.dispatchEvent(new Event("change", { bubbles: true }));
  });
  button.addEventListener("click", () => scan());
  return { sync, changed, scan, dismiss, get running() { return running; } };
})();

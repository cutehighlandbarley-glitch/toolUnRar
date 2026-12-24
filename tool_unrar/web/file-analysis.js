// 空间分析和校验独立管理，只复用目录、进度和报告组件，不提交文件修改操作。
const fileAnalysis = { scan: null, hashes: new Map() };
const analysisNode = (id) => document.getElementById(`file-analysis-${id}`);

function analysisSelection() {
  return [...analysisNode("list").querySelectorAll('input[type="checkbox"]:checked')].map((input) => input.value);
}

function updateFileAnalysisControls() {
  const blocked = analysisBusy || extractionRunning || cleanupBusy || folderToolBusy || localToolsBusy;
  const ids = analysisSelection();
  analysisNode("scan").disabled = blocked;
  analysisNode("scan").textContent = analysisBusy && !fileAnalysis.scan ? "正在分析…" : "分析目录空间";
  analysisNode("hash").disabled = blocked || !fileAnalysis.scan || !ids.length;
  analysisNode("hash").textContent = analysisBusy && fileAnalysis.scan ? "正在校验…" : "计算选中文件校验值";
  analysisNode("expected").disabled = blocked;
  analysisNode("selection").textContent = `已选 ${ids.length} 个 · 最多 20 个；大文件校验可能耗时`;
  analysisNode("export-json").disabled = analysisBusy || !fileAnalysis.scan;
  analysisNode("export-csv").disabled = analysisBusy || !fileAnalysis.scan?.largest_files.length;
  for (const input of analysisNode("list").querySelectorAll('input[type="checkbox"]')) input.disabled = blocked || (!input.checked && ids.length >= 20);
}

function setFileAnalysisBusy(busy) {
  analysisBusy = busy;
  updateFolderEditorControls();
  updateWorkbenchTools();
  updateFolderToolSelection();
  elements.scanCleanupButton.disabled = extractionRunning || cleanupBusy || busy;
  updateDownloadControls();
  updateFileAnalysisControls();
}

function invalidateFileAnalysis() {
  fileAnalysis.scan = null;
  fileAnalysis.hashes.clear();
  analysisNode("list").replaceChildren();
  analysisNode("distribution").replaceChildren();
  analysisNode("distribution").hidden = true;
  analysisNode("expected").value = "";
  analysisNode("expected").setAttribute("aria-invalid", "false");
  analysisNode("progress").hidden = true;
  analysisNode("state").textContent = "等待分析";
  analysisNode("state").dataset.state = "idle";
  analysisNode("summary").textContent = "目录或开关变更后请重新分析；原文件不会改变。";
  updateFileAnalysisControls();
}

function renderAnalysisDistribution(scan) {
  const container = analysisNode("distribution");
  container.replaceChildren();
  container.hidden = false;
  for (const [title, groups, count] of [["按后缀占用", scan.extensions, scan.extension_groups], ["一级目录占用", scan.folders, scan.folder_groups]]) {
    const section = workbenchElement("section", undefined, "analysis-group");
    section.append(workbenchElement("h4", `${title} · 前 ${Math.min(10, groups.length)} / ${count} 项`));
    for (const item of groups.slice(0, 10)) {
      const row = workbenchElement("div", undefined, "analysis-group-row");
      row.append(workbenchElement("code", item.name), workbenchElement("span", `${formatBytes(item.size)} · ${item.count} 个`));
      const meter = document.createElement("meter");
      meter.min = 0;
      meter.max = scan.total_size || 1;
      meter.value = item.size;
      meter.setAttribute("aria-label", `${item.name}，${formatBytes(item.size)}`);
      row.append(meter);
      section.append(row);
    }
    container.append(section);
  }
  for (const volume of scan.volumes) container.append(workbenchElement("p", `${volume.path} · 所在磁盘剩余 ${formatBytes(volume.free)} / ${formatBytes(volume.total)}`, "analysis-volume"));
  if (scan.warnings.length) {
    const details = document.createElement("details");
    details.className = "analysis-warnings";
    details.append(workbenchElement("summary", `跳过与读取说明 ${scan.skipped_count} 条（最多展示 50 条）`));
    const list = document.createElement("ul");
    for (const warning of scan.warnings) list.append(workbenchElement("li", warning));
    details.append(list);
    container.append(details);
  }
}

function renderAnalysisFiles(scan) {
  const list = analysisNode("list");
  list.replaceChildren();
  for (const item of scan.largest_files) {
    const row = workbenchElement("article", undefined, "workbench-item analysis-file-row");
    row.dataset.fileId = item.id;
    const label = workbenchElement("label", undefined, "analysis-file-choice");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = item.id;
    input.setAttribute("aria-label", `选择校验 ${item.path}`);
    input.addEventListener("change", updateFileAnalysisControls);
    label.append(input, workbenchElement("code", item.path));
    row.append(label, workbenchElement("p", `${formatBytes(item.size)} · 修改于 ${formatTimestamp(item.modified_at)}`));
    row.append(workbenchElement("span", "未计算校验值", "analysis-hash-state"), workbenchElement("code", "", "analysis-digest"));
    const button = workbenchButton("复制校验值", () => copyText(fileAnalysis.hashes.get(item.id)?.sha256, "SHA-256 已复制"), true);
    button.classList.add("analysis-copy-hash");
    row.append(button);
    list.append(row);
  }
  if (!scan.largest_files.length) list.append(workbenchElement("p", "没有可展示的普通文件。关闭路径、链接和程序管理文件不会参与分析。", "workbench-empty"));
}

function renderHashResults(result) {
  for (const item of result.results) {
    fileAnalysis.hashes.set(item.id, item);
    const row = [...analysisNode("list").children].find((node) => node.dataset.fileId === item.id);
    if (!row) continue;
    const state = row.querySelector(".analysis-hash-state");
    state.textContent = item.error ? "无法校验" : item.matched === false ? "校验不一致" : item.matched ? "校验一致" : "已计算 SHA-256";
    state.dataset.state = item.error ? "error" : item.matched === false ? "warning" : "success";
    row.querySelector(".analysis-digest").textContent = item.error || item.sha256;
    const button = row.querySelector(".analysis-copy-hash");
    button.disabled = !item.sha256;
    // 校验完成后的复制属于只读操作，不能由通用按钮的旧禁用值恢复成不可用。
    button.replaceWith(workbenchButtonForDigest(item));
  }
}

function workbenchButtonForDigest(item) {
  const button = workbenchButton("复制校验值", () => copyText(item.sha256, "SHA-256 已复制"), !item.sha256);
  button.classList.add("analysis-copy-hash");
  return button;
}

function renderRestoredHashResults(result) {
  const list = analysisNode("list");
  list.replaceChildren();
  for (const item of result.results) {
    const row = workbenchElement("article", undefined, "workbench-item");
    workbenchPath(row, "文件", item.path);
    workbenchPath(row, "校验结果", item.error || item.sha256);
    if (item.sha256) row.append(workbenchButtonForDigest(item));
    list.append(row);
  }
  analysisNode("summary").textContent = `已校验 ${result.results.length} 个文件`;
}

async function scanFileAnalysis(resumeId = "", force = false) {
  if (analysisBusy || (!resumeId && analysisNode("scan").disabled)) return;
  if (!resumeId) {
    try { folderEditors.tools.commitDraft(); folderEditors.tools.requireActive(); }
    catch (error) { toast(error.message, "error"); return; }
  }
  invalidateFileAnalysis();
  setFileAnalysisBusy(true);
  analysisNode("state").textContent = "正在分析";
  analysisNode("state").dataset.state = "running";
  try {
    if (!resumeId) await flushSharedFolderSave();
    const scan = await runWorkspaceOperation("/api/file-analysis/scan", "file-analysis-progress", resumeId, {
      target_paths: folderEditors.tools.values, disabled_target_paths: folderEditors.tools.disabledValues,
      force_rescan: force,
    }, null, () => scanFileAnalysis("", true));
    fileAnalysis.scan = scan;
    renderAnalysisDistribution(scan);
    renderAnalysisFiles(scan);
    analysisNode("summary").textContent = `${scan.file_count} 个文件 · ${scan.directory_count} 个目录 · 逻辑大小 ${formatBytes(scan.total_size)}；下方仅展示最大的 ${scan.largest_files.length} 个文件。${scan.truncated ? "已达到盘点上限，统计不完整，请缩小目录后重试。" : ""}`;
    analysisNode("state").textContent = scan.truncated ? "结果不完整" : "分析完成";
    analysisNode("state").dataset.state = scan.truncated ? "warning" : "success";
  } catch (error) {
    invalidateFileAnalysis();
    analysisNode("summary").textContent = error.message;
    analysisNode("state").textContent = "分析失败";
    analysisNode("state").dataset.state = "error";
    toast(error.message, "error");
  } finally { setFileAnalysisBusy(false); }
}
analysisNode("scan").addEventListener("click", () => scanFileAnalysis());

async function hashFileAnalysis(resumeId = "") {
  if (analysisBusy || (!resumeId && (analysisNode("hash").disabled || !fileAnalysis.scan))) return;
  const selected = resumeId ? [] : analysisSelection();
  const expected = analysisNode("expected").value.trim();
  if (!resumeId && expected && (!/^[a-fA-F0-9]{64}$/.test(expected) || selected.length !== 1)) {
    analysisNode("expected").setAttribute("aria-invalid", "true");
    analysisNode("expected").focus();
    toast("对照校验需要选中一个文件，并提供 64 位 SHA-256", "error");
    return;
  }
  setFileAnalysisBusy(true);
  analysisNode("state").textContent = "正在校验";
  analysisNode("state").dataset.state = "running";
  for (const id of selected) {
    fileAnalysis.hashes.delete(id);
    const row = [...analysisNode("list").children].find((node) => node.dataset.fileId === id);
    if (row) {
      row.querySelector(".analysis-hash-state").textContent = "正在校验";
      row.querySelector(".analysis-hash-state").dataset.state = "running";
      row.querySelector(".analysis-digest").textContent = "";
      row.querySelector(".analysis-copy-hash").disabled = true;
    }
  }
  try {
    const data = resumeId ? null : {
      scan_id: fileAnalysis.scan.scan_id, selected_ids: selected, expected_sha256: expected,
      disabled_target_paths: folderEditors.tools.disabledValues,
    };
    const result = await runWorkspaceOperation("/api/file-analysis/hash", "file-analysis-progress", resumeId, data);
    if (!fileAnalysis.scan) renderRestoredHashResults(result);
    renderHashResults(result);
    analysisNode("state").textContent = result.failed ? `无法校验 ${result.failed} 项` : result.mismatched ? `不一致 ${result.mismatched} 项` : "校验完成";
    analysisNode("state").dataset.state = result.failed ? "error" : result.mismatched ? "warning" : "success";
    if (result.mismatched) analysisNode("progress").dataset.state = "warning";
  } catch (error) {
    renderHashResults({ results: selected.map((id) => ({ ...fileAnalysis.scan.largest_files.find((item) => item.id === id),
      sha256: "", matched: null, error: `本次校验未完成：${error.message}` })) });
    analysisNode("state").textContent = "校验未完成";
    analysisNode("state").dataset.state = "error";
    toast(error.message, "error");
  } finally { setFileAnalysisBusy(false); }
}
analysisNode("hash").addEventListener("click", () => hashFileAnalysis());

analysisNode("expected").addEventListener("input", () => analysisNode("expected").setAttribute("aria-invalid", "false"));
analysisNode("expected").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.isComposing && !event.ctrlKey && !event.metaKey) { event.preventDefault(); analysisNode("hash").click(); }
});
for (const format of ["csv", "json"]) analysisNode(`export-${format}`).addEventListener("click", () => {
  const scan = fileAnalysis.scan;
  if (!scan || analysisBusy) return;
  const columns = ["文件路径", "大小（字节）", "修改时间", "SHA-256", "校验结果", "错误", "范围", "分析状态"];
  const rows = scan.largest_files.map((item) => {
    const hash = fileAnalysis.hashes.get(item.id);
    return { "文件路径": item.path, "大小（字节）": item.size, "修改时间": item.modified_at, "SHA-256": hash?.sha256 || "",
      "校验结果": hash?.error ? "无法校验" : hash?.matched === false ? "不一致" : hash?.matched ? "一致" : hash?.sha256 ? "仅计算" : "未计算",
      "错误": hash?.error || "", "范围": `最大文件前 ${scan.largest_limit} 项，不是全部文件明细`, "分析状态": scan.truncated ? "达到预算，不完整" : "完成" };
  });
  ReportExport.download("目录空间分析", format, rows, columns, { ...scan, "说明": "逻辑文件大小，不代表磁盘实占；按后缀与目录各保留前 50 组", "校验记录": [...fileAnalysis.hashes.values()] });
  toast("分析报告已生成，请查看下载位置");
});
updateFileAnalysisControls();

// 运行记录统一在同一个面板，原有文件明细和撤销操作按需展开。
window.WorkspaceRunRecords = (() => {
  const byId = (id) => document.getElementById(id);
  const list = byId("run-record-list");
  const category = byId("run-record-category");
  const state = byId("run-record-state");
  const search = byId("run-record-search");
  const feedback = byId("run-record-feedback");
  const more = byId("run-record-more");
  const details = byId("run-record-details");
  const groups = new Map();
  const statuses = {
    preparing: "准备中", queued: "排队中", running: "运行中", paused: "已暂停", pausing: "即将暂停",
    completed: "已完成", warning: "需查看", failed: "失败", error: "失败", cancelled: "已停止", interrupted: "已中断",
  };
  const categories = { extract: "批量解压", cleanup: "垃圾清理", netdisk: "网盘", tools: "文件工具", monitor: "文件夹监控" };
  const loaders = {
    extract: () => loadExtractionHistory(),
    cleanup: () => ensureFeatureLoaded("cleanup", true),
    netdisk: () => loadNetdiskOverview(),
    tools: () => loadLocalOperationHistory(),
    monitor: () => loadFolderMonitor(),
  };
  let runs = [], limit = 60, timer, visible = false, pending = false, previous = "";

  function node(tag, text, className = "") {
    const element = document.createElement(tag);
    element.textContent = text;
    element.className = className;
    return element;
  }

  function addDetails(name, label, ...content) {
    const group = document.createElement("details");
    group.className = "run-record-detail-group";
    group.dataset.runRecordGroup = name;
    group.append(node("summary", label), ...content);
    byId("run-record-legacy").append(group);
    groups.set(name, group);
    group.addEventListener("toggle", () => {
      if (!group.open) return;
      if (name === "extract") scrollLiveLogToLatest();
      if (name === "netdisk") scrollNetdiskLogToEnd();
      loaders[name]().catch((error) => toast(error.message, "error"));
    });
  }

  function showDetails(name) {
    const group = groups.get(name);
    if (!group) return;
    details.open = true;
    group.open = true;
    group.querySelector("summary").focus({ preventScroll: true });
    group.scrollIntoView({ block: "nearest" });
  }

  function stateMatches(run) {
    if (state.value === "attention") return ["warning", "error", "failed", "interrupted"].includes(run.state);
    if (state.value === "running") return ["preparing", "running", "queued", "paused", "pausing"].includes(run.state);
    return !state.value || run.state === state.value;
  }

  function render() {
    const keyword = search.value.trim().toLocaleLowerCase();
    const shown = runs.filter((run) => (!category.value || run.category === category.value) && stateMatches(run) &&
      (!keyword || [categories[run.category], run.label, run.message, run.execution_host, run.progress?.path, ...(run.targets || [])]
        .some((value) => String(value || "").toLocaleLowerCase().includes(keyword))));
    const opened = new Set([...list.querySelectorAll("details[open]")].map((item) => item.dataset.runId));
    const focused = document.activeElement?.closest("[data-run-id]");
    const focusedSummary = document.activeElement?.tagName === "SUMMARY";
    const fragment = document.createDocumentFragment();
    for (const run of shown) {
      const row = document.createElement("details");
      row.className = "run-record-item";
      row.dataset.runId = run.id;
      row.open = opened.has(run.id);
      const head = node("summary", "", "run-record-summary");
      const title = node("strong", run.label);
      const date = node("time", formatTimestamp(run.started_at));
      const marker = node("span", statuses[run.state] || "状态未知", "run-record-status");
      marker.dataset.state = run.state;
      head.append(title, date, marker);
      const body = node("div", "", "run-record-body");
      const counts = Object.entries(run.counts || {}).map(([label, count]) => `${label} ${count}`);
      if (counts.length) body.append(node("p", counts.join(" · "), "run-record-counts"));
      if (run.progress) {
        const { stage, current, total, unit, path } = run.progress;
        const amount = total == null ? `已处理 ${current} ${unit}` : `${current} / ${total} ${unit}`;
        body.append(node("p", `${stage} · ${amount}`));
        if (path) body.append(node("code", path));
      }
      if (run.execution_host) body.append(node("p", `执行位置 ${run.execution_host}`));
      for (const path of run.targets || []) body.append(node("code", path));
      if (run.message) body.append(node("p", run.message));
      const button = node("button", "查看详细日志", "button button-quiet");
      button.type = "button";
      button.addEventListener("click", () => showDetails(run.category));
      body.append(button);
      row.append(head, body);
      if (focused?.dataset.runId === run.id) row.dataset.restoreFocus = focusedSummary ? "summary" : "button";
      fragment.append(row);
    }
    if (!shown.length) fragment.append(node("p", runs.length ? "没有符合筛选条件的记录。" : "任务运行后会在这里显示。", "run-record-empty"));
    list.replaceChildren(fragment);
    const restore = list.querySelector("[data-restore-focus]");
    restore?.querySelector(restore.dataset.restoreFocus)?.focus({ preventScroll: true });
  }

  async function refresh() {
    if (pending) return;
    pending = true;
    try {
      const data = await api(`/api/run-records?limit=${limit}`);
      if (!visible) return;
      const signature = JSON.stringify(data.runs);
      if (signature !== previous) {
        previous = signature;
        runs = data.runs || [];
        render();
      }
      feedback.textContent = data.partial ? "部分历史暂时无法读取。" : `最近 ${runs.length} 条`;
      more.hidden = !data.has_more || limit >= 200;
    } catch (error) {
      feedback.textContent = error.status === 404 ? "当前工作台可查看下方详细历史。" : error.message;
      details.open = error.status === 404 || details.open;
    } finally {
      pending = false;
    }
  }

  byId("run-record-refresh").addEventListener("click", refresh);
  more.addEventListener("click", () => { limit = Math.min(200, limit + 60); refresh(); });
  search.addEventListener("input", render);
  category.addEventListener("change", render);
  state.addEventListener("change", render);

  function open() {
    visible = true;
    feedback.textContent = "正在读取运行记录…";
    refresh();
    if (!timer) timer = window.setInterval(refresh, 2500);
  }

  function close() {
    visible = false;
    window.clearInterval(timer);
    timer = null;
  }

  return { addDetails, open, close };
})();

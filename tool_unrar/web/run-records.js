// 右侧共用同一张任务列表，按当前任务类型读取相同结构的运行记录。
window.WorkspaceRunRecords = (() => {
  const byId = (id) => document.getElementById(id);
  const panel = byId("workspace-run-records");
  const list = byId("run-record-list");
  const state = byId("run-record-state");
  const search = byId("run-record-search");
  const feedback = byId("run-record-feedback");
  const more = byId("run-record-more");
  const details = byId("run-record-details");
  const tabsBar = byId("run-record-tabs");
  const options = byId("run-record-options");
  const collapseButton = byId("run-record-collapse");
  const groups = new Map();
  const groupTabs = new Map();
  let activeTab = "summary";

  function setCollapsed(collapsed) {
    panel.classList.toggle("is-collapsed", collapsed);
    if (collapseButton) {
      collapseButton.setAttribute("aria-expanded", String(!collapsed));
      collapseButton.textContent = collapsed ? "展开" : "收起";
    }
    WorkspaceLayout.refreshViewport();
  }
  collapseButton?.addEventListener("click", () => setCollapsed(!panel.classList.contains("is-collapsed")));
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
  let runs = [], limit = 30, scope = "", request = 0, activeRequest = "", previous = "", supported = true;

  function node(tag, text, className = "") {
    const element = document.createElement(tag);
    element.textContent = text;
    element.className = className;
    return element;
  }

  function isGroupInScope(name) {
    return name === scope || (scope === "extract" && name === "monitor")
      || (name === "tools" && ["batch", "flatten"].includes(scope));
  }

  function activateTab(tabName) {
    if (panel.classList.contains("is-collapsed")) setCollapsed(false);
    activeTab = tabName;
    const isSummary = tabName === "summary";
    panel.dataset.recordTab = tabName;
    list.hidden = !isSummary;
    if (options) options.hidden = !isSummary;
    more.hidden = !isSummary || !more.dataset.canLoadMore;
    details.hidden = isSummary;
    for (const tab of tabsBar.querySelectorAll("[data-run-record-tab]")) {
      const selected = tab.dataset.runRecordTab === tabName;
      tab.classList.toggle("is-active", selected);
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
    }
    for (const [name, group] of groups) {
      group.hidden = isSummary || name !== tabName;
    }
    if (!isSummary && groups.has(tabName)) {
      if (tabName === "extract") scrollLiveLogToLatest();
      if (tabName === "netdisk") scrollNetdiskLogToEnd();
      loaders[tabName]().catch((error) => toast(error.message, "error"));
    }
  }

  tabsBar.querySelector('[data-run-record-tab="summary"]')?.addEventListener("click", () => activateTab("summary"));

  function addDetails(name, label, ...content) {
    const group = document.createElement("section");
    group.className = "run-record-detail-group";
    group.dataset.runRecordGroup = name;
    group.hidden = true;
    group.append(...content);
    byId("run-record-legacy").append(group);
    groups.set(name, group);

    const tab = document.createElement("button");
    tab.type = "button";
    tab.className = "run-record-tab";
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", "false");
    tab.tabIndex = -1;
    tab.dataset.runRecordTab = name;
    tab.textContent = label;
    tab.hidden = true;
    tab.addEventListener("click", () => activateTab(name));
    tabsBar.append(tab);
    groupTabs.set(name, tab);
  }

  function showDetails(name) {
    if (!groups.has(name)) return;
    activateTab(name);
    groupTabs.get(name)?.focus({ preventScroll: true });
  }

  function includesScope(run) {
    const runScope = run.scope || run.category;
    return scope === runScope || (scope === "extract" && run.category === "monitor");
  }

  function stateMatches(run) {
    if (state.value === "attention") return ["warning", "error", "failed", "interrupted"].includes(run.state);
    if (state.value === "running") return ["preparing", "running", "queued", "paused", "pausing"].includes(run.state);
    return !state.value || run.state === state.value;
  }

  function render() {
    panel.toggleAttribute("data-has-records", runs.length > 0);
    const keyword = search.value.trim().toLocaleLowerCase();
    const shown = runs.filter((run) => stateMatches(run) &&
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
      date.dateTime = run.started_at;
      const marker = node("span", statuses[run.state] || "状态未知", "run-record-status");
      marker.dataset.state = run.state;
      const counts = Object.entries(run.counts || {}).map(([label, count]) => `${label} ${count}`);
      let summary = counts.join(" · ");
      let progressPath = "";
      if (run.progress) {
        const { stage, current, total, unit, path } = run.progress;
        const amount = total == null ? `已处理 ${current} ${unit}` : `${current} / ${total} ${unit}`;
        summary = `${stage} · ${amount}`;
        progressPath = path;
      }
      const preview = node("small", summary, "run-record-counts");
      preview.title = summary;
      head.append(title, date, marker, preview);
      const body = node("div", "", "run-record-body");
      if (counts.length) body.append(node("p", counts.join(" · ")));
      if (progressPath) body.append(node("code", progressPath));
      if (run.execution_host) body.append(node("p", `执行位置 ${run.execution_host}`));
      for (const path of run.targets || []) body.append(node("code", path));
      if (run.message) body.append(node("p", run.message));
      if (groups.has(run.category) && isGroupInScope(run.category)) {
        const button = node("button", "查看详细日志", "button button-quiet");
        button.type = "button";
        button.addEventListener("click", () => showDetails(run.category));
        body.append(button);
      }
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
    if (!applicationStarted || !scope || !supported || document.hidden || !list.getClientRects().length) return;
    const key = `${scope}&limit=${limit}`;
    if (activeRequest === key) return;
    activeRequest = key;
    const id = ++request;
    try {
      const data = await api(`/api/run-records?scope=${key}`);
      if (id !== request) return;
      const currentRuns = (data.runs || []).filter(includesScope);
      const signature = JSON.stringify(currentRuns);
      if (signature !== previous) {
        previous = signature;
        runs = currentRuns;
        render();
      }
      feedback.textContent = data.partial ? "部分历史暂时无法读取。" : runs.length ? `最近 ${runs.length} 条` : "";
      more.dataset.canLoadMore = !data.has_more || limit >= 200 ? "" : "1";
      more.hidden = activeTab !== "summary" || !more.dataset.canLoadMore;
    } catch (error) {
      if (id !== request) return;
      if (error.status === 404) {
        supported = false;
        feedback.textContent = "远端版本暂未提供任务摘要，已切换至详细日志";
        const firstGroup = [...groups.keys()].find(isGroupInScope);
        if (firstGroup) activateTab(firstGroup);
      } else {
        feedback.textContent = error.message;
      }
    } finally {
      if (id === request) activeRequest = "";
    }
  }

  more.addEventListener("click", () => { limit = Math.min(200, limit + 30); refresh(); });
  search.addEventListener("input", render);
  state.addEventListener("change", render);

  function setScope(nextScope) {
    if (scope === nextScope) return;
    scope = nextScope;
    request += 1;
    activeRequest = "";
    runs = [];
    limit = 30;
    previous = "";
    search.value = state.value = "";
    feedback.textContent = "";
    more.dataset.canLoadMore = "";
    more.hidden = true;
    for (const [name, tab] of groupTabs) {
      tab.hidden = !isGroupInScope(name);
    }
    activateTab("summary");
    list.scrollTop = details.scrollTop = 0;
    render();
    refresh();
  }

  window.setInterval(refresh, 2500);
  document.addEventListener("visibilitychange", refresh);
  return { addDetails, setScope, refresh };
})();

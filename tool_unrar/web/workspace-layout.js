// 渐进展开只负责布局，不复制控件、不修改配置，也不触发任何文件任务。
const WorkspaceLayout = (() => {
  let initialized = false;
  let viewportFrame = 0;
  const fittedPanels = [];
  const splitViewport = window.matchMedia("(min-width: 960px)");
  const extractionToolButtons = [...document.querySelectorAll("[data-extraction-tool]")];
  const extractionDetails = document.getElementById("extraction-details");
  const extractionDetailReturn = document.getElementById("extraction-detail-return");

  function visibleChildren(node) {
    return [...node.children].filter((child) => child.getClientRects().length);
  }

  function numeric(style, name) {
    return parseFloat(style[name]) || 0;
  }

  function measureControls(panel, list) {
    let height = 0;
    for (let current = list; current !== panel; current = current.parentElement) {
      const parent = current.parentElement;
      const style = getComputedStyle(parent);
      const children = visibleChildren(parent);
      height += children.reduce((total, child) => {
        const childStyle = getComputedStyle(child);
        return total + (child === current ? 0 : child.getBoundingClientRect().height)
          + numeric(childStyle, "marginTop") + numeric(childStyle, "marginBottom");
      }, 0) + numeric(style, "paddingTop") + numeric(style, "paddingBottom")
        + numeric(style, "borderTopWidth") + numeric(style, "borderBottomWidth")
        + numeric(style, "rowGap") * Math.max(0, children.length - 1);
    }
    return height;
  }

  function registerPanel(workspaceSelector, panelSelector, listSelector) {
    const workspace = document.querySelector(workspaceSelector);
    const panel = workspace?.querySelector(panelSelector);
    const list = panel?.querySelector(listSelector);
    if (!list) return;
    panel.classList.add("viewport-fit-panel");
    list.classList.add("viewport-list");
    if (!list.hasAttribute("tabindex")) list.tabIndex = 0;
    for (let parent = list.parentElement; parent !== panel; parent = parent.parentElement) parent.classList.add("viewport-list-host");
    fittedPanels.push({ workspace, panel, list });
  }

  function refreshViewport() {
    if (!initialized || viewportFrame) return;
    viewportFrame = requestAnimationFrame(() => {
      viewportFrame = 0;
      for (const { workspace, panel, list } of fittedPanels) {
        if (!workspace.getClientRects().length) continue;
        if (!splitViewport.matches) {
          panel.removeAttribute("data-viewport-fit");
          panel.style.removeProperty("--workspace-panel-height");
          continue;
        }
        panel.dataset.viewportFit = "true";
        // 使用文档坐标，不随页面滚动改变高度；只测量控件，不遍历结果列表。
        const available = innerHeight - (panel.getBoundingClientRect().top + scrollY) - 16;
        // 过矮窗口或主动展开详情时允许整页滚动，绝不把结果和按钮裁掉。
        const height = `${Math.ceil(Math.max(available, measureControls(panel, list) + 220))}px`;
        if (panel.style.getPropertyValue("--workspace-panel-height") !== height) {
          panel.style.setProperty("--workspace-panel-height", height);
          list.dispatchEvent(new Event("workspace:resize"));
        }
      }
    });
  }

  function observeViewport() {
    window.addEventListener("resize", refreshViewport);
    document.addEventListener("toggle", refreshViewport, true);
    const observer = new ResizeObserver(refreshViewport);
    for (const node of document.querySelectorAll(".hero, .workspace-entry, #workspace-browser, #ssh-workspace-settings, #connection-banner, #toast-region")) observer.observe(node);
    for (const { panel, list } of fittedPanels) {
      for (let current = list; current !== panel; current = current.parentElement) {
        for (const sibling of current.parentElement.children) if (sibling !== current) observer.observe(sibling);
      }
    }
  }

  function indicator() {
    const label = document.createElement("span");
    label.className = "disclosure-indicator";
    const closed = document.createElement("span");
    closed.className = "disclosure-closed";
    closed.textContent = "展开";
    const opened = document.createElement("span");
    opened.className = "disclosure-open";
    opened.textContent = "收起";
    label.append(closed, opened);
    return label;
  }

  function arrangeRecords() {
    // 同一侧栏接管现有节点，保留每个列表的筛选、选择和滚动状态。
    const records = (name) => document.querySelector(`[data-workspace-records="${name}"]`);
    const cleanup = document.querySelector(".cleanup-results-panel");
    const extract = document.querySelector(".extraction-workspace > .task-panel");
    const tools = document.querySelector(".folder-tool-results");
    const netdisk = document.querySelector(".netdisk-task-panel");

    records("extract").append(extract, document.getElementById("extraction-history-panel"));
    extract.querySelector(".live-log-section").before(document.getElementById("monitor-progress"));
    records("extract").append(document.querySelector(".monitor-events:has(#monitor-event-list)"));

    records("cleanup").append(cleanup);
    const logPanel = document.getElementById("library-logs-panel");
    const cleanupLog = document.createElement("details");
    cleanupLog.className = "workspace-record-disclosure";
    const summary = document.createElement("summary");
    const count = document.createElement("span");
    count.id = "library-log-tab-count";
    summary.append("清理记录 ", count);
    cleanupLog.append(summary, logPanel);
    records("cleanup").append(cleanupLog, document.querySelector(".quarantine-management-logs"));

    records("tools").append(tools);
    const preview = document.getElementById("folder-tool-list");
    preview.before(document.getElementById("local-tools-progress"), document.getElementById("file-analysis-progress"));
    records("tools").append(document.getElementById("local-history-list").closest("details"));

    records("netdisk").append(netdisk);
    netdisk.querySelector(".netdisk-record-heading").before(document.getElementById("netdisk-scan-progress"));
    records("netdisk").append(...netdisk.querySelectorAll(":scope > .netdisk-history"));

    for (const [container, id] of [
      [".cleanup-workspace > .configuration-panel", "junk-library-panel"],
      [".folder-tools-workspace > .configuration-panel", "batch-tools-panel"],
      [".netdisk-scan-panel", "netdisk-connection-panel"],
    ]) {
      const disclosure = document.getElementById(id);
      disclosure.classList.add("workspace-inline-tool");
      document.querySelector(container).append(disclosure);
    }
    document.querySelector(".netdisk-side-column").remove();
  }

  function collapsePanel(selector, id, headingSelector = ":scope > .section-heading") {
    const panel = document.querySelector(selector);
    const heading = panel?.querySelector(headingSelector);
    if (!panel || !heading) return;
    const details = document.createElement("details");
    for (const attribute of panel.attributes) details.setAttribute(attribute.name, attribute.value);
    details.id = id;
    details.classList.add("secondary-panel");
    details.dataset.secondaryPanel = "true";
    const summary = document.createElement("summary");
    summary.className = heading.className;
    const body = document.createElement("div");
    body.className = "secondary-panel-body";
    const actions = heading.querySelector(".heading-actions") || heading.querySelector("#refresh-history-button");
    if (actions) {
      const toolbar = document.createElement("div");
      toolbar.className = "secondary-settings-actions";
      toolbar.append(actions);
      body.append(toolbar);
    }
    summary.append(...heading.childNodes, indicator());
    heading.remove();
    // 移动原节点以保留表单值、输入草稿和已经绑定的事件。
    body.append(...panel.childNodes);
    details.append(summary, body);
    panel.replaceWith(details);
  }

  function collapseGroup(containerSelector, firstSelector, lastSelector, id, title, description) {
    const container = document.querySelector(containerSelector);
    const first = container?.querySelector(firstSelector);
    const last = container?.querySelector(lastSelector);
    if (!first || !last) return;
    const details = document.createElement("details");
    details.id = id;
    details.className = "settings-section secondary-group";
    details.dataset.secondaryPanel = "true";
    const summary = document.createElement("summary");
    summary.className = "section-heading";
    const copy = document.createElement("span");
    copy.className = "disclosure-copy";
    const name = document.createElement("strong");
    name.textContent = title;
    const help = document.createElement("small");
    help.textContent = description;
    copy.append(name, help);
    summary.append(copy, indicator());
    const body = document.createElement("div");
    body.className = "settings-section-body secondary-panel-body";
    container.insertBefore(details, first);
    let current = first;
    while (current) {
      const next = current.nextSibling;
      body.append(current);
      if (current === last) break;
      current = next;
    }
    details.append(summary, body);
    if (id === "cleanup-detection-settings") {
      const preview = document.getElementById("preview-download-junk");
      if (preview) {
        const toolbar = document.createElement("div");
        toolbar.className = "panel-primary-toolbar";
        const actions = document.createElement("div");
        actions.className = "primary-action-buttons";
        actions.append(preview);
        const save = document.getElementById("save-cleanup-rules-button");
        if (save) actions.append(save);
        toolbar.append(actions);
        body.prepend(toolbar);
      }
    }
  }

  function refresh() {
    const description = document.querySelector("#folder-processing-settings > summary small");
    if (description) {
      const naming = document.getElementById("folder-tool-naming");
      const conflict = document.getElementById("folder-tool-conflict");
      const recursive = document.getElementById("folder-tool-recursive").checked;
      description.textContent = `${naming.selectedOptions[0].textContent} · 同名${conflict.selectedOptions[0].textContent} · ${recursive ? "递归" : "仅当前层"}`;
    }
  }

  function reveal(element, options = {}) {
    if (!element) return;
    const records = element.closest("[data-workspace-records]");
    if (records?.hidden) WorkspaceActivity.showRecords(records.dataset.workspaceRecords);
    for (let parent = element; parent; parent = parent.parentElement) {
      if (parent.tagName === "DETAILS") parent.open = true;
      if (parent.hasAttribute("data-extraction-tool-panel")) selectExtractionTool(parent.id);
    }
    element.scrollIntoView({ behavior: "smooth", block: "start", ...options });
  }

  function selectExtractionTool(panelId) {
    for (const button of extractionToolButtons) {
      const panel = document.getElementById(button.getAttribute("aria-controls"));
      const active = panel.id === panelId;
      button.setAttribute("aria-expanded", String(active));
      panel.hidden = !active;
    }
    extractionDetailReturn.hidden = !document.getElementById(panelId)?.closest("#extraction-details");
  }

  function closeExtractionTool() {
    const trigger = extractionToolButtons.find((button) => button.getAttribute("aria-expanded") === "true");
    selectExtractionTool("");
    if (trigger) {
      trigger.focus({ preventScroll: true });
      trigger.scrollIntoView({ block: "nearest" });
    }
  }

  function bindExtractionTools() {
    // 展开原表单和记录，收起后回到触发位置。
    for (const button of extractionToolButtons) {
      const panelId = button.getAttribute("aria-controls");
      const panel = document.getElementById(panelId);
      const heading = panel.firstElementChild;
      const title = document.getElementById(panel.getAttribute("aria-labelledby"));
      title.tabIndex = -1;
      const close = document.createElement("button");
      close.type = "button";
      close.className = "extraction-tool-link extraction-tool-close";
      close.textContent = "收起";
      close.addEventListener("click", closeExtractionTool);
      (heading.querySelector(".heading-actions, .history-actions") || heading).append(close);
      button.addEventListener("click", () => {
        if (button.getAttribute("aria-expanded") === "true") {
          closeExtractionTool();
        } else {
          reveal(heading, { block: "nearest" });
          title.focus({ preventScroll: true });
        }
      });
    }
    extractionDetailReturn.addEventListener("click", closeExtractionTool);
    document.getElementById("file-workspace").addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !event.defaultPrevented && event.target.closest("[data-extraction-tool-panel], #extraction-detail-return")) {
        event.preventDefault();
        closeExtractionTool();
      }
    });
    extractionDetails.append(document.getElementById("remote-section"));
  }

  function setLocation(label) {
    const badge = document.getElementById("workspace-location");
    badge.textContent = label;
    badge.title = label;
  }

  function initialize() {
    if (initialized) return;
    initialized = true;
    // 状态使用只读语义与独立样式，避免和可点击按钮混淆。
    for (const status of document.querySelectorAll(".state-pill, .status-badge, .save-state, .directory-state")) {
      status.setAttribute("role", "status");
      status.setAttribute("aria-live", "polite");
      status.setAttribute("aria-atomic", "true");
      if (status.id === "folder-tool-count") continue;
      status.classList.add("workspace-status");
      status.title = "当前状态，仅作提示，不是操作按钮";
    }
    collapsePanel(".cleanup-library-panel", "junk-library-panel");
    collapsePanel(".netdisk-connector-panel", "netdisk-connection-panel");
    collapsePanel(".local-tools-panel", "batch-tools-panel");
    collapsePanel(".remote-section", "remote-section");
    collapseGroup("#cleanup-form", ".local-sample-picker-card", ".cleanup-settings-section",
      "cleanup-detection-settings", "识别设置", "样本、下载识别与名称规则，按需展开");
    collapseGroup("#folder-tool-form", ":scope > .field-grid", ":scope > .workbench-actions",
      "folder-processing-settings", "命名与冲突设置", "使用已保存的命名、同名处理和递归选项");
    const fetchOption = document.querySelector(".netdisk-cache-option");
    const websiteOptions = document.getElementById("website-account-panel");
    if (fetchOption && websiteOptions) websiteOptions.insertBefore(fetchOption, websiteOptions.querySelector("form"));
    const navigation = document.querySelector("#quick-navigation");
    if (navigation) {
      const details = document.createElement("details");
      details.id = "workspace-navigation";
      details.className = "secondary-navigation";
      details.dataset.secondaryPanel = "true";
      const summary = document.createElement("summary");
      summary.setAttribute("aria-label", "使用提示与快捷定位");
      summary.title = "使用提示与快捷定位";
      const name = document.createElement("strong");
      name.textContent = "!";
      name.setAttribute("aria-hidden", "true");
      summary.append(name);
      details.append(summary, navigation);
      document.querySelector(".brand-lockup")?.append(details);
      navigation.addEventListener("click", (event) => {
        if (event.target.closest("button")) details.open = false;
      }, true);
      details.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && details.open) {
          event.preventDefault();
          details.open = false;
          summary.focus();
        }
      });
    }
    bindExtractionTools();
    document.addEventListener("change", refresh);
    arrangeRecords();
    registerPanel('[data-workspace-records="cleanup"]', ".cleanup-results-panel", "#cleanup-candidate-list");
    registerPanel('[data-workspace-records="extract"]', ".task-panel", "#event-log");
    registerPanel('[data-workspace-records="tools"]', ".folder-tool-results", "#folder-tool-list");
    registerPanel(".netdisk-workspace", ".netdisk-scan-panel", "#netdisk-link-list");
    registerPanel('[data-workspace-records="netdisk"]', ".netdisk-task-panel", "#netdisk-task-log");
    observeViewport();
    refreshViewport();
    refresh();
  }

  return { initialize, reveal, refresh, refreshViewport, setLocation,
    get location() { return document.getElementById("workspace-location").textContent; } };
})();

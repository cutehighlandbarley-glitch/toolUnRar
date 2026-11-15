// 渐进展开只负责布局，不复制控件、不修改配置，也不触发任何文件任务。
const WorkspaceLayout = (() => {
  let initialized = false;
  let viewportFrame = 0;
  const fittedPanels = [];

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

  function registerPanel(workspaceSelector, panelSelector, listSelector, auxiliarySelector = "") {
    const workspace = document.querySelector(workspaceSelector);
    const panel = workspace?.querySelector(panelSelector);
    const list = panel?.querySelector(listSelector);
    if (!list) return;
    panel.classList.add("viewport-fit-panel");
    list.classList.add("viewport-list");
    if (!list.hasAttribute("tabindex")) list.tabIndex = 0;
    for (let parent = list.parentElement; parent !== panel; parent = parent.parentElement) parent.classList.add("viewport-list-host");
    fittedPanels.push({ workspace, panel, list, auxiliary: auxiliarySelector ? workspace.querySelector(auxiliarySelector) : null });
  }

  function refreshViewport() {
    if (!initialized || viewportFrame) return;
    viewportFrame = requestAnimationFrame(() => {
      viewportFrame = 0;
      for (const { workspace, panel, list, auxiliary } of fittedPanels) {
        if (!workspace.getClientRects().length) continue;
        if (innerWidth <= 1100) {
          panel.removeAttribute("data-viewport-fit");
          panel.style.removeProperty("--workspace-panel-height");
          continue;
        }
        panel.dataset.viewportFit = "true";
        // 使用文档坐标，不随页面滚动改变高度；只测量控件，不遍历结果列表。
        const reserve = auxiliary && !auxiliary.querySelector(":scope > details[open]")
          ? auxiliary.getBoundingClientRect().height + numeric(getComputedStyle(workspace), "rowGap") : 0;
        const available = innerHeight - (workspace.getBoundingClientRect().top + scrollY) - 16 - reserve;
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
    for (const node of document.querySelectorAll(".hero, .mode-selector, #connection-banner, #toast-region")) observer.observe(node);
    for (const { panel, list, auxiliary } of fittedPanels) {
      for (let current = list; current !== panel; current = current.parentElement) {
        for (const sibling of current.parentElement.children) if (sibling !== current) observer.observe(sibling);
      }
      if (auxiliary) observer.observe(auxiliary);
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

  function arrangeAuxiliaryTools() {
    const netdisk = document.querySelector(".netdisk-workspace");
    const side = netdisk?.querySelector(".netdisk-side-column");
    const task = side?.querySelector(".netdisk-task-panel");
    const connector = document.getElementById("netdisk-connection-panel");
    if (netdisk && task && connector) {
      const tools = document.createElement("section");
      tools.className = "workspace-secondary-tools netdisk-secondary-tools";
      tools.setAttribute("aria-label", "网盘连接与历史，按需展开");
      tools.append(connector, ...task.querySelectorAll(":scope > .netdisk-history"));
      netdisk.append(task, tools);
      side.remove();
      task.querySelector(".step-number").textContent = "02";
      connector.querySelector(".step-number").textContent = "03";
    }
    for (const [workspaceSelector, panelId, className] of [
      [".folder-tools-workspace", "batch-tools-panel", "folder-secondary-tools"],
      [".cleanup-workspace", "junk-library-panel", "cleanup-secondary-tools"],
    ]) {
      const workspace = document.querySelector(workspaceSelector);
      const panel = document.getElementById(panelId);
      if (!workspace || !panel) continue;
      const tools = document.createElement("section");
      tools.className = `workspace-secondary-tools ${className}`;
      tools.setAttribute("aria-label", "辅助功能，按需展开");
      if (className === "folder-secondary-tools") {
        const settings = document.getElementById("folder-processing-settings");
        if (settings) {
          // 设置移到整行入口后仍属于原表单，已有值和事件不变。
          for (const control of settings.querySelectorAll("input, select, textarea, button")) control.setAttribute("form", "folder-tool-form");
          tools.append(settings);
        }
      }
      tools.append(panel);
      workspace.append(tools);
    }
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
    for (let parent = element; parent; parent = parent.parentElement) {
      if (parent.tagName === "DETAILS") parent.open = true;
    }
    element.scrollIntoView({ behavior: "smooth", block: "start", ...options });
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
    collapsePanel(".extraction-workspace .configuration-panel", "extraction-settings-panel");
    collapsePanel(".extraction-history", "extraction-history-panel", ":scope > .history-heading");
    collapsePanel(".monitor-panel", "monitor-settings-panel");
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
    // 主操作并排展示；队列、历史、密码和监控汇成一排入口，展开时才占用整行。
    const queue = document.querySelector(".task-queue-section");
    const workspace = document.querySelector(".extraction-workspace");
    const history = document.getElementById("extraction-history-panel");
    const settings = document.getElementById("extraction-settings-panel");
    const monitor = document.getElementById("monitor-settings-panel");
    if (workspace && history && settings && monitor && queue) {
      const tools = document.createElement("section");
      tools.className = "extraction-secondary-tools";
      tools.setAttribute("aria-label", "解压辅助功能，按需展开");
      history.classList.add("panel");
      tools.append(queue, history, settings, monitor, document.getElementById("remote-section"));
      workspace.append(tools);
    }
    document.addEventListener("change", refresh);
    arrangeAuxiliaryTools();
    registerPanel(".cleanup-workspace", ".cleanup-results-panel", "#cleanup-candidate-list");
    registerPanel(".extraction-workspace", ":scope > .task-panel", "#event-log", ".extraction-secondary-tools");
    registerPanel(".folder-tools-workspace", ".folder-tool-results", "#folder-tool-list", ".folder-secondary-tools");
    registerPanel(".netdisk-workspace", ".netdisk-scan-panel", "#netdisk-link-list", ".netdisk-secondary-tools");
    registerPanel(".netdisk-workspace", ".netdisk-task-panel", "#netdisk-task-log", ".netdisk-secondary-tools");
    observeViewport();
    refreshViewport();
    refresh();
  }

  return { initialize, reveal, refresh, refreshViewport };
})();

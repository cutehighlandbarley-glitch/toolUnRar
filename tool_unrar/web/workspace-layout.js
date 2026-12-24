// 工作台各组页签共享键盘、焦点和选中规则，动态增加的日志页签同样适用。
const WorkspaceTabs = (() => {
  function select(tabs, current) {
    for (const tab of tabs) {
      const selected = tab === current;
      tab.classList.toggle("is-active", selected);
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
    }
  }

  function link(tab, panel) {
    tab.id ||= panel.id + "-tab";
    tab.setAttribute("aria-controls", panel.id);
    panel.setAttribute("aria-labelledby", tab.id);
    panel.setAttribute("role", "tabpanel");
  }

  document.addEventListener("keydown", (event) => {
    const current = event.target.closest?.('[role="tab"]');
    if (!current || event.altKey || event.ctrlKey || event.metaKey || event.defaultPrevented) return;
    const group = current.closest('[role="tablist"]');
    if (!group) return;
    const tabs = [...group.querySelectorAll('[role="tab"]')].filter(tab => !tab.disabled && tab.getClientRects().length);
    const index = tabs.indexOf(current);
    if (index < 0) return;
    const targets = { ArrowRight: (index + 1) % tabs.length, ArrowLeft: (index + tabs.length - 1) % tabs.length,
      Home: 0, End: tabs.length - 1 };
    const next = tabs[targets[event.key]];
    if (!next) return;
    event.preventDefault();
    next.focus({ preventScroll: true });
    next.click();
  });
  return { select, link };
})();

// 工作台复用原表单和进度节点，弹窗只改变展示位置。
const WorkspaceLayout = (() => {
  let initialized = false;
  let viewportFrame = 0;
  const fittedPanels = [];
  const splitViewport = window.matchMedia("(min-width: 960px)");
  const byId = (id) => document.getElementById(id);
  const toolsTrigger = byId("workspace-more-button");
  const toolsDialog = byId("workspace-tool-dialog");
  const toolsMenu = byId("workspace-tool-menu");
  const toolsContent = byId("workspace-tool-content");
  const toolsTitle = byId("workspace-tool-dialog-title");
  const toolsBack = byId("workspace-tool-back");
  const toolsFeedback = byId("workspace-tool-feedback");
  const toolsPicker = byId("workspace-tool-picker");
  const workspace = byId("file-workspace");
  const workspaceEntry = workspace.querySelector(".workspace-entry");
  const resultContent = byId("workspace-records").querySelector(".workspace-result-content");
  const recordViews = [...resultContent.querySelectorAll("[data-workspace-records]")];
  const paneButtons = [...workspace.querySelectorAll("[data-workspace-pane-target]")];
  const tools = new Map();
  const pickerAnchor = document.createComment("目录浏览区原位置");
  let focusBeforeTools = null;
  let activeTool = null;
  const settingsTabs = [...document.querySelectorAll("[data-settings-tab]")];
  const settingsPanes = [...document.querySelectorAll("[data-settings-pane]")];

  function activateSettingsTab(name) {
    WorkspaceTabs.select(settingsTabs, settingsTabs.find(tab => tab.dataset.settingsTab === name));
    for (const pane of settingsPanes) {
      pane.hidden = pane.dataset.settingsPane !== name;
      if (!pane.hidden && pane.tagName === "DETAILS") pane.open = true;
    }
    toolsDialog.querySelector(".workspace-tool-dialog-scroll").scrollTop = 0;
  }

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
      const availableBelowHeader = innerHeight - workspaceEntry.getBoundingClientRect().bottom - scrollY - 16;
      workspace.style.setProperty("--workspace-pane-height", `${Math.max(200, Math.floor(availableBelowHeader))}px`);
      for (const { workspace, panel, list } of fittedPanels) {
        if (!workspace.getClientRects().length || panel.hidden) continue;
        if (!splitViewport.matches) {
          panel.removeAttribute("data-viewport-fit");
          panel.style.removeProperty("--workspace-panel-height");
          continue;
        }
        panel.dataset.viewportFit = "true";
        // 使用文档坐标，不随页面滚动改变高度；只测量控件，不遍历结果列表。
        const pane = panel.closest(".workspace-result-content, .feature-view");
        const top = panel.getBoundingClientRect().top + (pane?.scrollTop || 0);
        const available = pane === resultContent ? pane.getBoundingClientRect().bottom - top : innerHeight - top - scrollY - 16;
        // 过矮窗口或主动展开详情时允许整页滚动，绝不把结果和按钮裁掉。
        const minimumList = numeric(getComputedStyle(list), "minHeight") || 160;
        const height = `${Math.ceil(Math.max(available, measureControls(panel, list) + minimumList))}px`;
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
    for (const node of document.querySelectorAll(".hero, .workspace-entry, #workspace-browser, #ssh-workspace-settings, #connection-banner, #toast-region, .workspace-result-content")) observer.observe(node);
    for (const { panel, list } of fittedPanels) {
      for (let current = list; current !== panel; current = current.parentElement) {
        for (const sibling of current.parentElement.children) if (sibling !== current) observer.observe(sibling);
      }
    }
  }

  function arrangeRecords() {
    // 同一侧栏接管现有节点，保留每个列表的筛选、选择和滚动状态。
    const records = (name) => document.querySelector(`[data-workspace-records="${name}"]`);
    const cleanup = document.querySelector(".cleanup-results-panel");
    const extract = document.querySelector(".extraction-workspace > .task-panel");
    const tools = document.querySelector(".folder-tool-results");
    const netdisk = document.querySelector(".netdisk-task-panel");

    records("extract").append(extract);
    extract.append(byId("monitor-progress"));

    records("cleanup").append(cleanup);
    const logPanel = document.getElementById("library-logs-panel");
    const count = document.createElement("span");
    count.id = "library-log-tab-count";
    logPanel.querySelector("h3").append(" ", count);

    records("tools").append(tools, byId("batch-tools-panel"), byId("file-analysis-panel"));

    records("netdisk").append(netdisk);
    netdisk.querySelector(".netdisk-task-summary").before(byId("netdisk-scan-progress"));
    const history = byId("extraction-history-panel");
    history.hidden = false;
    WorkspaceRunRecords.addDetails("extract", "解压明细", extract.querySelector(".live-log-section"), history);
    WorkspaceRunRecords.addDetails("cleanup", "清理与恢复", logPanel, document.querySelector(".quarantine-management-logs"));
    WorkspaceRunRecords.addDetails("netdisk", "转存与解析",
      netdisk.querySelector(".netdisk-record-heading"), byId("netdisk-refresh-history-button"), byId("netdisk-task-log"),
      ...netdisk.querySelectorAll(":scope > .netdisk-history"));
    WorkspaceRunRecords.addDetails("tools", "整理与撤销", byId("local-history-list").closest("details"));
    WorkspaceRunRecords.addDetails("monitor", "监控事件", document.querySelector(".monitor-events:has(#monitor-event-list)"));

    document.querySelector(".netdisk-side-column").remove();
  }

  function groupToolFields(containerSelector, firstSelector, lastSelector, id, title) {
    const container = document.querySelector(containerSelector);
    const first = container.querySelector(firstSelector);
    const last = container.querySelector(lastSelector);
    const panel = document.createElement("section");
    panel.id = id;
    panel.className = "panel workspace-field-tool";
    const heading = document.createElement("div");
    heading.className = "section-heading";
    const name = document.createElement("h2");
    name.id = `${id}-title`;
    name.textContent = title;
    heading.append(name);
    panel.setAttribute("aria-labelledby", name.id);
    panel.append(heading);
    container.insertBefore(panel, first);
    let current = first;
    while (current) {
      const next = current.nextSibling;
      panel.append(current);
      if (current === last) break;
      current = next;
    }
    return panel;
  }

  function registerTool(feature, panel, label, description, badgeId = "") {
    // 只移动节点。跨出原表单时显式保留控件归属，输入草稿和校验状态也随节点保留。
    const form = panel.closest("form");
    if (form) {
      for (const control of panel.querySelectorAll("button, input, select, textarea")) {
        if (control.form === form) control.setAttribute("form", form.id);
      }
    }
    panel.hidden = true;
    panel.dataset.workspaceTool = feature;
    toolsContent.append(panel);
    const title = byId(panel.getAttribute("aria-labelledby"));
    title.tabIndex = -1;

    let button = null;
    if (label) {
      button = document.createElement("button");
      button.type = "button";
      button.className = "workspace-tool-option";
      button.dataset.workspaceToolOption = panel.id;
      button.setAttribute("aria-controls", panel.id);
      const name = document.createElement("strong");
      const copy = document.createElement("span");
      const detail = document.createElement("small");
      name.textContent = label;
      detail.textContent = description;
      copy.append(name, detail);
      button.append(copy);
      if (badgeId) {
        const badge = document.createElement("span");
        badge.id = badgeId;
        badge.className = "workspace-tool-option-meta";
        badge.hidden = true;
        button.append(badge);
      }
      button.addEventListener("click", () => showTool(panel));
      toolsMenu.append(button);
    }
    tools.set(panel, { feature, title, button, label });
  }

  function toolsForFeature(feature) {
    return [...tools.entries()].filter(([, meta]) => meta.feature === feature && meta.button);
  }

  function updateToolsTrigger(feature = document.body.dataset.activeFeature || "extract") {
    const items = toolsForFeature(feature);
    const labelNode = byId("workspace-more-label");
    const iconNode = toolsTrigger.querySelector(".workspace-more-icon");
    if (items.length === 1) {
      const text = items[0][1].label;
      if (labelNode) labelNode.textContent = text;
      if (iconNode) iconNode.textContent = "⚙";
      toolsTrigger.setAttribute("aria-label", text);
    } else {
      if (labelNode) labelNode.textContent = "更多";
      if (iconNode) iconNode.textContent = "···";
      toolsTrigger.setAttribute("aria-label", "更多操作");
    }
  }

  function prepareTools() {
    const cleanup = groupToolFields("#cleanup-form", ".local-sample-picker-card", ".cleanup-settings-section",
      "cleanup-detection-settings", "识别设置");
    const actions = document.createElement("div");
    actions.className = "panel-primary-toolbar workspace-tool-actions";
    actions.append(byId("preview-download-junk"), byId("save-cleanup-rules-button"));
    cleanup.firstElementChild.after(actions);

    const folder = groupToolFields("#folder-tool-form", ":scope > .field-grid", ":scope > .workbench-actions",
      "folder-processing-settings", "命名与冲突设置");
    const library = document.querySelector(".cleanup-library-panel");
    const netdisk = document.querySelector(".netdisk-connector-panel");
    library.id = "junk-library-panel";
    netdisk.id = "netdisk-connection-panel";

    registerTool("extract", byId("extraction-settings-panel"), "密码与解压设置", "密码本、后缀和输出选项");
    registerTool("extract", byId("extraction-queue-panel"), "任务队列", "追加目录或继续未完成任务", "queue-entry-count");
    registerTool("extract", byId("monitor-settings-panel"), "文件夹监控", "检查新压缩包并设置自动处理", "monitor-entry-state");
    registerTool("extract", byId("remote-section"));
    registerTool("cleanup", cleanup, "识别设置", "样本、下载识别和名称规则");
    registerTool("cleanup", library, "垃圾样本库", "学习样本和设置垃圾文件夹");
    registerTool("netdisk", netdisk, "百度网盘连接", "OAuth 授权和连接设置");
    registerTool("tools", folder, "命名与冲突设置", "设置上移命名和同名处理");

    byId("workspace-browser").before(pickerAnchor);
    toolsTrigger.addEventListener("click", () => {
      const feature = document.body.dataset.activeFeature || "extract";
      const items = toolsForFeature(feature);
      if (items.length === 1) showTool(items[0][0], { direct: true });
      else showTools(feature);
    });
    toolsBack.addEventListener("click", () => showTools(toolsDialog.dataset.feature));
    byId("workspace-tool-close").addEventListener("click", closeTools);
    toolsDialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      if (toolsPicker.firstElementChild && !toolsPicker.firstElementChild.hidden) NasIntegration.closeBrowser();
      else closeTools();
    });

    // 只在按下和松开都位于背景时关闭，拖动选择文字不会误关。
    const onBackdrop = (event) => {
      const bounds = toolsDialog.getBoundingClientRect();
      return event.target === toolsDialog && (event.clientX < bounds.left || event.clientX > bounds.right
        || event.clientY < bounds.top || event.clientY > bounds.bottom);
    };
    let pressedBackdrop = false;
    toolsDialog.addEventListener("pointerdown", (event) => { pressedBackdrop = onBackdrop(event); });
    toolsDialog.addEventListener("click", (event) => {
      if (pressedBackdrop && onBackdrop(event)) closeTools();
      pressedBackdrop = false;
    });
    byId("preview-download-junk").addEventListener("click", closeTools, { capture: true });
  }

  function openTools(feature) {
    toolsDialog.dataset.feature = feature;
    toolsTrigger.setAttribute("aria-expanded", "true");
    if (toolsDialog.open) return;
    focusBeforeTools = document.activeElement;
    NasIntegration.closeBrowser();
    toolsDialog.showModal();
  }

  function showTools(feature) {
    const previous = activeTool && tools.get(activeTool).button;
    NasIntegration.closeBrowser();
    if (activeTool) activeTool.hidden = true;
    activeTool = null;
    toolsContent.hidden = true;
    toolsMenu.hidden = false;
    toolsBack.hidden = true;
    toolsTitle.hidden = false;
    toolsDialog.dataset.view = "menu";
    toolsDialog.dataset.direct = "false";
    toolsTitle.textContent = "更多操作";
    toolsDialog.setAttribute("aria-labelledby", toolsTitle.id);
    for (const { feature: owner, button } of tools.values()) if (button) button.hidden = owner !== feature;
    openTools(feature);
    toolsDialog.querySelector(".workspace-tool-dialog-scroll").scrollTop = 0;
    if (previous && !previous.hidden) previous.focus({ preventScroll: true });
    else toolsTitle.focus({ preventScroll: true });
  }

  function showTool(panel, { direct = false } = {}) {
    const { feature, title, label } = tools.get(panel);
    const isDirect = direct || toolsForFeature(feature).length <= 1;
    if (activeTool !== panel) {
      NasIntegration.closeBrowser();
      if (activeTool) activeTool.hidden = true;
      activeTool = panel;
      panel.hidden = false;
      toolsContent.hidden = false;
      toolsMenu.hidden = true;
      toolsTitle.hidden = !isDirect;
      if (isDirect) toolsTitle.textContent = label || title.textContent;
      toolsBack.hidden = isDirect;
      toolsDialog.dataset.view = "detail";
      toolsDialog.dataset.direct = String(isDirect);
      toolsDialog.setAttribute("aria-labelledby", isDirect ? toolsTitle.id : title.id);
      openTools(feature);
      toolsDialog.querySelector(".workspace-tool-dialog-scroll").scrollTop = 0;
      (isDirect ? toolsTitle : title).focus({ preventScroll: true });
    }
  }

  function closeTools() {
    if (!toolsDialog.open) return;
    NasIntegration.closeBrowser();
    toolsDialog.close();
    if (activeTool) activeTool.hidden = true;
    activeTool = null;
    toolsTrigger.setAttribute("aria-expanded", "false");
    if (toolsFeedback.firstElementChild) byId("toast-region").replaceChildren(...toolsFeedback.children);
    const original = focusBeforeTools;
    focusBeforeTools = null;
    (original?.getClientRects().length ? original : toolsTrigger).focus({ preventScroll: true });
  }

  function mountPicker(browser) {
    if (toolsDialog.open) toolsPicker.append(browser);
  }

  function restorePicker(browser) {
    pickerAnchor.after(browser);
  }

  function reveal(element, options = {}) {
    if (!element) return;
    const records = element.closest("[data-workspace-records]");
    const detailGroup = element.closest("[data-run-record-group]");
    if (detailGroup) {
      const name = detailGroup.dataset.runRecordGroup;
      const feature = name === "monitor" ? "extract" : name;
      if (activeFeatureName() !== feature) switchFeature(feature);
      WorkspaceRunRecords.showDetails(name, { reload: false });
    } else if (records?.hidden) switchFeature(records.dataset.workspaceRecords);
    if (records) {
      selectFileToolForResult(element);
      showPane("results");
    } else if (element.closest("#workspace-records")) {
      showPane("results");
    } else if (element.closest(".feature-view")) showPane("input");
    const panel = element.closest("[data-workspace-tool]");
    if (panel) {
      showTool(panel);
      const pane = element.closest("[data-settings-pane]");
      if (pane) activateSettingsTab(pane.dataset.settingsPane);
    }
    else if (!toolsDialog.contains(element)) closeTools();
    for (let parent = element; parent; parent = parent.parentElement) {
      if (parent.tagName === "DETAILS") parent.open = true;
    }
    element.scrollIntoView({ behavior: scrollBehavior(), block: "start", ...options });
  }

  function scrollBehavior() {
    return matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth";
  }

  function showPane(pane) {
    workspace.dataset.workspacePane = pane;
    for (const button of paneButtons) button.setAttribute("aria-pressed", String(button.dataset.workspacePaneTarget === pane));
    if (pane === "results") WorkspaceRunRecords.resumeVisible();
    refreshViewport();
  }

  function showResults(feature, scope) {
    updateToolsTrigger(feature);
    if (resultContent.dataset.scope === scope) return;
    resultContent.dataset.scope = scope;
    for (const view of recordViews) view.hidden = view.dataset.workspaceRecords !== feature;
    resultContent.scrollTop = 0;
    WorkspaceRunRecords.setScope(scope);
    refreshViewport();
  }

  function showStartedProgress(element) {
    // 提交时先显示结果顶部，窄屏再切到结果区域。
    if (!element) return;
    requestAnimationFrame(() => {
      const records = element.closest("[data-workspace-records]");
      if (toolsDialog.open || records?.dataset.workspaceRecords !== activeFeatureName() || element.closest("[hidden]")) return;
      resultContent.scrollTop = 0;
      if (splitViewport.matches) return;
      const moveFocus = Boolean(document.activeElement?.closest(".feature-view"));
      showPane("results");
      if (moveFocus) paneButtons[1].focus({ preventScroll: true });
      const box = element.getBoundingClientRect();
      if (box.top < 0 || box.bottom > innerHeight) {
        if (workspaceEntry.getBoundingClientRect().bottom < 0) {
          element.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
        }
      }
    });
  }

  function placeCompactActions() {
    for (const home of workspace.querySelectorAll("[data-workspace-action-home]")) {
      const id = home.dataset.workspaceActionHome;
      const target = splitViewport.matches ? home : workspace.querySelector(`[data-workspace-action-compact="${id}"]`);
      const button = byId(id);
      if (button.parentElement !== target) target.append(button);
    }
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
      name.textContent = "?";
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
    prepareTools();
    for (const tab of settingsTabs) {
      const pane = settingsPanes.find(item => item.dataset.settingsPane === tab.dataset.settingsTab);
      pane.id ||= "settings-" + tab.dataset.settingsTab;
      WorkspaceTabs.link(tab, pane);
      tab.addEventListener("click", () => activateSettingsTab(tab.dataset.settingsTab));
    }
    updateToolsTrigger(document.body.dataset.activeFeature || "extract");
    arrangeRecords();
    placeCompactActions();
    splitViewport.addEventListener("change", placeCompactActions);
    paneButtons.forEach((button) => button.addEventListener("click", () => showPane(button.dataset.workspacePaneTarget)));
    registerPanel('[data-workspace-records="cleanup"]', ".cleanup-results-panel", "#cleanup-candidate-list");
    registerPanel('[data-workspace-records="tools"]', ".folder-tool-results", "#folder-tool-list");
    registerPanel('[data-workspace-records="tools"]', "#batch-tools-panel", "#local-tools-preview");
    registerPanel(".netdisk-workspace", ".netdisk-scan-panel", "#netdisk-link-list");
    observeViewport();
    refreshViewport();
  }

  return { initialize, reveal, showPane, showResults, showStartedProgress, refreshViewport, setLocation, closeTools, mountPicker, restorePicker,
    get toolsOpen() { return toolsDialog.open; },
    get toolFeedback() { return toolsFeedback; },
    isToolOpen(panel) { return activeTool === panel; },
    get location() { return document.getElementById("workspace-location").textContent; } };
})();

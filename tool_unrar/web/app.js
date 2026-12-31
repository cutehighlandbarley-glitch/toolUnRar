const desktopMode = new URLSearchParams(window.location.search).get("desktop") === "1";
document.body.classList.toggle("is-desktop", desktopMode);

const elements = {
  workspaceTabs: Array.from(document.querySelectorAll("[data-workspace-tab]")),
  featureViews: Array.from(document.querySelectorAll(".feature-view")),
  connectionBanner: document.querySelector("#connection-banner"),
  connectionBannerTitle: document.querySelector("#connection-banner-title"),
  connectionBannerDetail: document.querySelector("#connection-banner-detail"),
  connectionRetryButton: document.querySelector("#connection-retry-button"),
  connectionLocalButton: document.querySelector("#connection-local-button"),
  compactModeButton: document.querySelector("#compact-mode-button"),
  quickNavigation: document.querySelector("#quick-navigation"),
  quickNavigationButtons: Array.from(document.querySelectorAll("[data-scroll-target]")),
  scrollTopButton: document.querySelector("[data-scroll-top]"),
  globalFileDropOverlay: document.querySelector("#global-file-drop-overlay"),
  globalFileDropState: document.querySelector("#global-file-drop-state"),
  settingsForm: document.querySelector("#settings-form"),
  settingsSaveState: document.querySelector("#settings-save-state"),
  targetPath: document.querySelector("#target-path"),
  passwordQuickAddInput: document.querySelector("#password-quick-add-input"),
  passwordQuickAddButton: document.querySelector("#password-quick-add-button"),
  passwordBookCount: document.querySelector("#password-book-count"),
  passwordBookState: document.querySelector("#password-book-state"),
  passwordStatisticsSummary: document.querySelector("#password-statistics-summary"),
  passwordStatisticsList: document.querySelector("#password-statistics-list"),
  passwordListFilterState: document.querySelector("#password-list-filter-state"),
  passwordStatisticsSearch: document.querySelector("#password-statistics-search"),
  refreshPasswordStatistics: document.querySelector("#refresh-password-statistics"),
  passwordWeightSettings: document.querySelector("#password-weight-settings"),
  passwordWeightTotal: document.querySelector("#password-weight-total"),
  passwordWeightRecency: document.querySelector("#password-weight-recency"),
  passwordWeightRecent: document.querySelector("#password-weight-recent"),
  savePasswordWeights: document.querySelector("#save-password-weights"),
  sevenZipPath: document.querySelector("#seven-zip-path"),
  checkSevenZipButton: document.querySelector("#check-seven-zip-button"),
  sevenZipStatus: document.querySelector("#seven-zip-status"),
  outputDirectory: document.querySelector("#output-directory"),
  overwriteMode: document.querySelector("#overwrite-mode"),
  recursive: document.querySelector("#recursive"),
  extractGeneratedArchives: document.querySelector("#extract-generated-archives"),
  includeExtensionlessFiles: document.querySelector("#include-extensionless-files"),
  extractToSubdirectory: document.querySelector("#extract-to-subdirectory"),
  tryEmptyPassword: document.querySelector("#try-empty-password"),
  deleteAfterSuccess: document.querySelector("#delete-after-success"),
  followSymlinks: document.querySelector("#follow-symlinks"),
  saveButton: document.querySelector("#save-button"),
  startButton: document.querySelector("#start-button"),
  cancelButton: document.querySelector("#cancel-button"),
  clearLogButton: document.querySelector("#clear-log-button"),
  logAutoFollow: document.querySelector("#log-auto-follow"),
  logFilterButtons: Array.from(document.querySelectorAll(".log-filter")),
  logCountAll: document.querySelector("#log-count-all"),
  logCountSuccess: document.querySelector("#log-count-success"),
  logCountFailed: document.querySelector("#log-count-failed"),
  logCountProcess: document.querySelector("#log-count-process"),
  liveLogActivity: document.querySelector("#live-log-activity"),
  taskState: document.querySelector("#task-state"),
  progressLabel: document.querySelector("#progress-label"),
  progressTrack: document.querySelector("#progress-track"),
  archiveScanDetail: document.querySelector("#archive-scan-detail"),
  archiveScanFound: document.querySelector("#archive-scan-found"),
  archiveScanElapsed: document.querySelector("#archive-scan-elapsed"),
  archiveScanPath: document.querySelector("#archive-scan-path"),
  progressValue: document.querySelector("#progress-value"),
  progressBar: document.querySelector("#progress-bar"),
  summaryTotal: document.querySelector("#summary-total"),
  summarySuccess: document.querySelector("#summary-success"),
  summaryFailed: document.querySelector("#summary-failed"),
  eventLog: document.querySelector("#event-log"),
  historyCount: document.querySelector("#history-count"),
  refreshHistoryButton: document.querySelector("#refresh-history-button"),
  historySearch: document.querySelector("#history-search"),
  historyStatusFilter: document.querySelector("#history-status-filter"),
  historyDateFilter: document.querySelector("#history-date-filter"),
  historyFilterState: document.querySelector("#history-filter-state"),
  extractionHistoryList: document.querySelector("#extraction-history-list"),
  monitorState: document.querySelector("#monitor-state"),
  monitorEnabled: document.querySelector("#monitor-enabled"),
  monitorAutoExtract: document.querySelector("#monitor-auto-extract"),
  monitorInterval: document.querySelector("#monitor-interval"),
  saveMonitorButton: document.querySelector("#save-monitor-button"),
  scanMonitorButton: document.querySelector("#scan-monitor-button"),
  monitorTargetCount: document.querySelector("#monitor-target-count"),
  monitorObservingCount: document.querySelector("#monitor-observing-count"),
  monitorPendingCount: document.querySelector("#monitor-pending-count"),
  monitorQueuedCount: document.querySelector("#monitor-queued-count"),
  monitorLastScan: document.querySelector("#monitor-last-scan"),
  monitorDatabase: document.querySelector("#monitor-database"),
  monitorSelectAll: document.querySelector("#monitor-select-all"),
  monitorSearch: document.querySelector("#monitor-search"),
  monitorStatusFilter: document.querySelector("#monitor-status-filter"),
  monitorFilterState: document.querySelector("#monitor-filter-state"),
  monitorCandidateList: document.querySelector("#monitor-candidate-list"),
  processMonitorButton: document.querySelector("#process-monitor-button"),
  ignoreMonitorButton: document.querySelector("#ignore-monitor-button"),
  monitorEventCount: document.querySelector("#monitor-event-count"),
  monitorEventList: document.querySelector("#monitor-event-list"),
  cleanupTargetPaths: document.querySelector("#cleanup-target-paths"),
  cleanupForm: document.querySelector("#cleanup-form"),
  cleanupSaveState: document.querySelector("#cleanup-save-state"),
  cleanupRecursive: document.querySelector("#cleanup-recursive"),
  downloadInputs: Array.from(document.querySelectorAll("[data-download-option]")),
  previewDownloadJunk: document.querySelector("#preview-download-junk"),
  cleanupScanNotices: document.querySelector("#cleanup-scan-notices"),
  cleanupReviewCsv: document.querySelector("#cleanup-review-csv"),
  cleanupNoticePanel: document.querySelector("#cleanup-scan-notice-panel"),
  cleanupNoticeSummary: document.querySelector("#cleanup-notice-summary"),
  useExtractTargetButton: document.querySelector("#use-extract-target-button"),
  pickLocalJunkSamplesButton: document.querySelector("#pick-local-junk-samples-button"),
  localJunkLearnState: document.querySelector("#local-junk-learn-state"),
  saveCleanupRulesButton: document.querySelector("#save-cleanup-rules-button"),
  scanMediaButton: document.querySelector("#scan-media-button"),
  scanCleanupButton: document.querySelector("#scan-cleanup-button"),
  cleanupState: document.querySelector("#cleanup-state"),
  cleanupTotalCount: document.querySelector("#cleanup-total-count"),
  cleanupSelectedCount: document.querySelector("#cleanup-selected-count"),
  cleanupTotalSize: document.querySelector("#cleanup-total-size"),
  cleanupSelectAll: document.querySelector("#cleanup-select-all"),
  clearCleanupSelectionButton: document.querySelector("#clear-cleanup-selection-button"),
  cleanupCandidateList: document.querySelector("#cleanup-candidate-list"),
  cleanupResultsPanel: document.querySelector(".cleanup-results-panel"),
  cleanSelectedButton: document.querySelector("#clean-selected-button"),
  cleanupQuarantinePath: document.querySelector("#cleanup-quarantine-path"),
  saveQuarantineButton: document.querySelector("#save-quarantine-button"),
  junkSampleDropzone: document.querySelector("#junk-sample-dropzone"),
  junkSampleInput: document.querySelector("#junk-sample-input"),
  uploadJunkSampleButton: document.querySelector("#upload-junk-sample-button"),
  junkUploadState: document.querySelector("#junk-upload-state"),
  cleanupLibraryCount: document.querySelector("#cleanup-library-count"),
  junkOverviewSignatures: document.querySelector("#junk-overview-signatures"),
  junkOverviewMatches: document.querySelector("#junk-overview-matches"),
  junkOverviewLogs: document.querySelector("#junk-overview-logs"),
  junkOverviewQuarantine: document.querySelector("#junk-overview-quarantine"),
  junkQuarantineState: document.querySelector("#junk-quarantine-state"),
  libraryViewTabs: Array.from(document.querySelectorAll(".library-view-tab")),
  libraryViewPanels: Array.from(document.querySelectorAll(".library-view-panel")),
  librarySampleTabCount: document.querySelector("#library-sample-tab-count"),
  junkSignatureListCount: document.querySelector("#junk-signature-list-count"),
  junkSignatureSearch: document.querySelector("#junk-signature-search"),
  junkSignatureList: document.querySelector("#junk-signature-list"),
  refreshJunkLogButton: document.querySelector("#refresh-junk-log-button"),
  junkLogList: document.querySelector("#junk-log-list"),
  libraryQuarantineTabCount: document.querySelector("#library-quarantine-tab-count"),
  quarantineDirectoryDisplay: document.querySelector("#quarantine-directory-display"),
  openQuarantineButton: document.querySelector("#open-quarantine-button"),
  refreshQuarantineButton: document.querySelector("#refresh-quarantine-button"),
  quarantineTotalCount: document.querySelector("#quarantine-total-count"),
  quarantineTotalSize: document.querySelector("#quarantine-total-size"),
  quarantineRestorableCount: document.querySelector("#quarantine-restorable-count"),
  quarantineOldestAt: document.querySelector("#quarantine-oldest-at"),
  quarantineRetentionDays: document.querySelector("#quarantine-retention-days"),
  saveRetentionButton: document.querySelector("#save-retention-button"),
  purgeQuarantineButton: document.querySelector("#purge-quarantine-button"),
  quarantineSelectAll: document.querySelector("#quarantine-select-all"),
  quarantineSearch: document.querySelector("#quarantine-search"),
  quarantineStatusFilter: document.querySelector("#quarantine-status-filter"),
  quarantineFilterState: document.querySelector("#quarantine-filter-state"),
  quarantineSelectionState: document.querySelector("#quarantine-selection-state"),
  quarantineItemList: document.querySelector("#quarantine-item-list"),
  restoreQuarantineButton: document.querySelector("#restore-quarantine-button"),
  deleteQuarantineButton: document.querySelector("#delete-quarantine-button"),
  quarantineManagementLogCount: document.querySelector("#quarantine-management-log-count"),
  quarantineManagementLogList: document.querySelector("#quarantine-management-log-list"),
  netdiskScanForm: document.querySelector("#netdisk-scan-form"),
  netdiskSourceUrl: document.querySelector("#netdisk-source-url"),
  netdiskScanButton: document.querySelector("#netdisk-scan-button"),
  netdiskScanState: document.querySelector("#netdisk-scan-state"),
  netdiskForceRefresh: document.querySelector("#netdisk-force-refresh"),
  websiteAccountPanel: document.querySelector("#website-account-panel"),
  websiteAccountForm: document.querySelector("#website-account-form"),
  websiteAccountState: document.querySelector("#website-account-state"),
  websiteAccountOrigin: document.querySelector("#website-account-origin"),
  websiteAccountAdapter: document.querySelector("#website-account-adapter"),
  websiteAccountUsername: document.querySelector("#website-account-username"),
  websiteAccountPassword: document.querySelector("#website-account-password"),
  websiteAccountSaveButton: document.querySelector("#website-account-save-button"),
  websiteAccountDeleteButton: document.querySelector("#website-account-delete-button"),
  websiteAccountVaultState: document.querySelector("#website-account-vault-state"),
  netdiskPageTitle: document.querySelector("#netdisk-page-title"),
  netdiskPageMeta: document.querySelector("#netdisk-page-meta"),
  netdiskLinkCount: document.querySelector("#netdisk-link-count"),
  netdiskSelectAll: document.querySelector("#netdisk-select-all"),
  netdiskSelectionState: document.querySelector("#netdisk-selection-state"),
  netdiskLinkList: document.querySelector("#netdisk-link-list"),
  netdiskTransferButton: document.querySelector("#netdisk-transfer-button"),
  netdiskSettingsForm: document.querySelector("#netdisk-settings-form"),
  netdiskConnectorMode: document.querySelector("#netdisk-connector-mode"),
  netdiskExecutable: document.querySelector("#netdisk-executable"),
  netdiskWslDistribution: document.querySelector("#netdisk-wsl-distribution"),
  netdiskLoginScript: document.querySelector("#netdisk-login-script"),
  netdiskDestination: document.querySelector("#netdisk-destination"),
  netdiskSaveSettingsButton: document.querySelector("#netdisk-save-settings-button"),
  netdiskCheckStatusButton: document.querySelector("#netdisk-check-status-button"),
  netdiskLoginButton: document.querySelector("#netdisk-login-button"),
  netdiskOauthPanel: document.querySelector("#netdisk-oauth-panel"),
  netdiskOauthLink: document.querySelector("#netdisk-oauth-link"),
  netdiskOauthCodeForm: document.querySelector("#netdisk-oauth-code-form"),
  netdiskOauthCode: document.querySelector("#netdisk-oauth-code"),
  netdiskOauthCodeCount: document.querySelector("#netdisk-oauth-code-count"),
  netdiskOauthCompleteButton: document.querySelector("#netdisk-oauth-complete-button"),
  netdiskConnectorState: document.querySelector("#netdisk-connector-state"),
  netdiskAccountName: document.querySelector("#netdisk-account-name"),
  netdiskAccountMeta: document.querySelector("#netdisk-account-meta"),
  netdiskTaskTotal: document.querySelector("#netdisk-task-total"),
  netdiskTaskSuccess: document.querySelector("#netdisk-task-success"),
  netdiskTaskFailed: document.querySelector("#netdisk-task-failed"),
  netdiskTaskPending: document.querySelector("#netdisk-task-pending"),
  netdiskCancelButton: document.querySelector("#netdisk-cancel-button"),
  netdiskTaskLog: document.querySelector("#netdisk-task-log"),
  netdiskLogJump: document.querySelector("#netdisk-log-jump"),
  netdiskRefreshHistoryButton: document.querySelector("#netdisk-refresh-history-button"),
  netdiskHistoryCount: document.querySelector("#netdisk-history-count"),
  netdiskHistoryList: document.querySelector("#netdisk-history-list"),
  netdiskScanHistoryCount: document.querySelector("#netdisk-scan-history-count"),
  netdiskScanHistoryList: document.querySelector("#netdisk-scan-history-list"),
  folderToolForm: document.querySelector("#folder-tool-form"),
  folderToolTargets: document.querySelector("#folder-tool-targets"),
  folderToolNaming: document.querySelector("#folder-tool-naming"),
  folderToolConflict: document.querySelector("#folder-tool-conflict"),
  folderToolRecursive: document.querySelector("#folder-tool-recursive"),
  folderToolImportSavedTargets: document.querySelector("#folder-tool-import-saved-targets"),
  folderToolScan: document.querySelector("#folder-tool-scan"),
  folderToolSaveSettings: document.querySelector("#folder-tool-save-settings"),
  folderToolState: document.querySelector("#folder-tool-state"),
  folderToolCount: document.querySelector("#folder-tool-count"),
  folderToolSelectAll: document.querySelector("#folder-tool-select-all"),
  folderToolSelection: document.querySelector("#folder-tool-selection"),
  folderToolList: document.querySelector("#folder-tool-list"),
  folderToolApply: document.querySelector("#folder-tool-apply"),
  folderToolSummary: document.querySelector("#folder-tool-summary"),
  toastRegion: document.querySelector("#toast-region"),
};

let currentTaskId = "";
let lastSequence = 0;
let pollTimer = null;
let taskTotal = 0;
let taskCurrent = 0;
let scanTime = null;
let extractionRunning = false;
let taskPauseState = "";
let taskPauseRequest = false;
let localPollFailures = 0;
const extensionEditors = {
  included: new ExtensionListEditor(document.querySelector("#extensions-editor"), { required: true, onChange: () => scheduleSettingsAutoSave(250) }),
  excluded: new ExtensionListEditor(document.querySelector("#excluded-extensions-editor"), { onChange: () => scheduleSettingsAutoSave(250) }),
};
const cleanupRuleEditors = Object.fromEntries([
  ["file_patterns", "#cleanup-file-rules-editor"],
  ["directory_patterns", "#cleanup-directory-rules-editor"],
].map(([field, selector]) => [field, new PatternListEditor(document.querySelector(selector), {
  onChange: () => scheduleCleanupAutoSave(250),
  validate: async (patterns) => {
    const result = await api("/api/cleanup/rules/normalize", {
      method: "POST", body: JSON.stringify({ field, patterns }),
    });
    return result.patterns;
  },
})]));
let cleanupBusy = false;
let historyBusy = false;
let cleanupScanId = "";
let cleanupCandidates = [];
const cleanupCandidateRows = new Map();
const cleanupResults = new CleanupResultsView({
  rows: cleanupCandidateRows, list: elements.cleanupCandidateList,
  onSelection: () => updateCleanupSelection(),
  onCopy: (text, message) => copyText(text, message).catch((error) => toast(error.message, "error")),
});
let junkSignaturesData = [];
let passwordBookEntries = [];
let passwordBookAdding = false;
let passwordBookAddRequest = null;
let passwordBookRevision = 0;
let passwordStatisticsData = null;
let passwordStatisticsRequest = null;
let passwordStatisticsTimer = null;
let toastTimer = null;
let settingsAutoSaveTimer = null;
let settingsSaveRequest = null;
let cleanupAutoSaveTimer = null;
let cleanupSaveRequest = null;
let cleanupQuarantineDirectory = "";
let maxJunkSampleBytes = 128 * 1024 * 1024;
let maxJunkSampleFiles = 50;
let activeLogFilter = "all";
let monitorBusy = false;
let monitorPollTimer = null;
let monitorCandidates = [];
let quarantineSnapshotId = "";
let quarantineItems = [];
let fileDragDepth = 0;
let netdiskScanId = "";
let netdiskLinks = [];
let netdiskTaskId = "";
let netdiskLastSequence = 0;
let netdiskPollTimer = null;
let netdiskLogFollowing = true;
let netdiskBusy = false;
let netdiskStatusRequest = null;
let netdiskStatusRevision = 0;
let websiteAccounts = [];
let websiteVaultAvailable = false;
let folderToolScanId = "";
let folderToolCandidates = [];
let folderToolBusy = false;
let connectionRetryTimer = null;
let connectionRetryDelay = 3000;
let connectionCheckRunning = false;
let workspaceSettingsLoaded = false;
let serviceOnline = true;
let applicationStarted = false;
let extractionHistoryData = null;
let checkedSevenZipPath = null;
const loadedFeatures = new Set();
const loadingFeatures = new Map();
const sharedFolderEditor = new FolderListEditor(document.querySelector("#target-path-editor"), { onChange: () => syncSharedFolderTargets() });
const folderEditors = {
  extract: sharedFolderEditor,
  cleanup: sharedFolderEditor,
  tools: sharedFolderEditor,
  queue: new FolderListEditor(document.querySelector("#queue-targets-editor"), { onChange: () => saveQueuePathDraft() }),
};
let legacyCleanupPaths = { target_paths: [], disabled_target_paths: [] };
let localToolsBusy = false;
let analysisBusy = false;
let queuePathsBusy = false;

function folderEditorFor(control) {
  return Object.values(folderEditors).find((editor) => editor.list === control);
}

function mountSharedFolderEditor(viewName = activeFeatureName()) {
  const slot = document.querySelector(`[data-shared-folder-slot="${viewName}"]`);
  if (slot && sharedFolderEditor.root.parentElement !== slot) {
    slot.append(sharedFolderEditor.root);
  }
}

function updateFolderEditorControls() {
  const sharedBusy = extractionRunning || cleanupBusy || folderToolBusy || localToolsBusy || analysisBusy;
  sharedFolderEditor.setDisabled(sharedBusy);
  folderEditors.queue.setDisabled(cleanupBusy || queuePathsBusy);
}

function updateCleanupImport() {
  if (!elements.useExtractTargetButton) return;
  const shared = new Set(sharedFolderEditor.values.map(FolderListEditor.key));
  elements.useExtractTargetButton.hidden = legacyCleanupPaths.target_paths.every((path) => shared.has(FolderListEditor.key(path)));
}

function syncSharedFolderTargets() {
  updateFolderToolImport();
  updateCleanupImport();
  invalidateFolderPreviews();
  invalidateCleanupPreview();
  scheduleSettingsAutoSave(250);
  if (loadedFeatures.has("cleanup")) scheduleCleanupAutoSave(250);
}

function saveQueuePathDraft() {
  try {
    window.localStorage.setItem(SshWorkspace.storageKey("toolUnRar.queueDraftPaths"), JSON.stringify({ target_paths: folderEditors.queue.values, disabled_target_paths: folderEditors.queue.disabledValues }));
  } catch {
    folderEditors.queue.report("浏览器无法记住队列草稿，当前列表仍可提交。", "error");
  }
}

function loadQueuePathDraft() {
  try {
    const saved = JSON.parse(window.localStorage.getItem(SshWorkspace.storageKey("toolUnRar.queueDraftPaths")) || "[]");
    folderEditors.queue.setValues(Array.isArray(saved) ? saved : saved.target_paths || [], Array.isArray(saved) ? [] : saved.disabled_target_paths || []);
  } catch {
    folderEditors.queue.setValues([]);
    folderEditors.queue.report("队列草稿无法读取，可重新添加路径。", "error");
  }
}

class LocalServiceError extends Error {
  constructor(message, options = {}) {
    super(message);
    this.name = "LocalServiceError";
    this.status = Number(options.status) || 0;
    this.network = Boolean(options.network);
  }
}

function setConnectionState(online, detail = "", retry = true) {
  const changed = serviceOnline !== online;
  serviceOnline = online;
  elements.connectionBanner.hidden = online;
  elements.connectionLocalButton.hidden = online || !SshWorkspace.active;
  document.body.classList.toggle("is-service-offline", !online);
  SshWorkspace.setOnline(online);
  if (online || !retry) {
    window.clearTimeout(connectionRetryTimer);
    connectionRetryTimer = null;
    connectionRetryDelay = 3000;
  }
  const systemLabel = document.querySelector(".system-status strong");
  if (systemLabel) systemLabel.textContent = online ? "连接正常" : "连接中断";
  if (!online) {
    elements.connectionRetryButton.textContent = SshWorkspace.active ? "重连 SSH" : "立即重连";
    elements.connectionBannerTitle.textContent = SshWorkspace.active ? "SSH 工作台连接中断" : "本机服务连接中断";
    elements.connectionBannerDetail.textContent = detail || "正在自动重连，当前页面内容不会丢失。";
    if (retry) scheduleConnectionCheck();
  } else if (changed && applicationStarted) {
    toast(SshWorkspace.active ? "SSH 工作台已恢复连接" : "本机服务已重新连接");
  }
}

function scheduleConnectionCheck() {
  if (connectionCheckRunning || connectionRetryTimer !== null) return;
  connectionRetryTimer = window.setTimeout(async () => {
    connectionRetryTimer = null;
    await checkServiceHealth(false);
  }, connectionRetryDelay);
}

async function checkServiceHealth(refreshFeature = true) {
  if (connectionCheckRunning) return;
  connectionCheckRunning = true;
  elements.connectionRetryButton.disabled = true;
  elements.connectionRetryButton.textContent = "连接中…";
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), SshWorkspace.active ? 15000 : 4000);
  let retry = true;
  try {
    const response = await fetch(SshWorkspace.apiPath("/api/health"), {
      cache: "no-store",
      credentials: "same-origin",
      signal: controller.signal,
    });
    if (!response.ok) {
      const missingSession = SshWorkspace.active && [403, 404, 410].includes(response.status);
      if (missingSession) {
        retry = false;
        setConnectionState(false, "当前 SSH 会话已结束，请重新连接已保存的主机。", false);
        if (refreshFeature) await SshWorkspace.reconnect();
        return;
      }
      let detail = "";
      try { detail = (await response.json()).error || ""; } catch { /* 响应可能来自代理。 */ }
      throw new Error(detail);
    }
    const loadSettings = !workspaceSettingsLoaded;
    if (loadSettings) {
      await loadWorkspaceSettings();
      if (elements.taskState.textContent === "配置加载失败") setTaskState("等待开始", "idle");
    }
    setConnectionState(true);
    if ((refreshFeature || loadSettings) && applicationStarted) {
      await ensureFeatureLoaded(activeFeatureName(), true);
    }
    if (currentTaskId && extractionRunning && pollTimer === null) pollTask();
  } catch (error) {
    setConnectionState(false, SshWorkspace.active
      ? error.message || "正在尝试恢复 SSH 连接。已提交的操作可在远端记录中查看。"
      : "仍无法连接本机服务；请确认启动窗口没有关闭。系统会继续自动重试。");
  } finally {
    window.clearTimeout(timeout);
    connectionCheckRunning = false;
    elements.connectionRetryButton.disabled = false;
    elements.connectionRetryButton.textContent = SshWorkspace.active ? "重连 SSH" : "立即重连";
    if (!serviceOnline && retry) {
      connectionRetryDelay = Math.min(connectionRetryDelay * 1.6, 15000);
      scheduleConnectionCheck();
    }
  }
}

// 只读面板首次加载时允许一次短暂的网络抖动。固定原请求地址，避免重连后读到另一台主机。
async function requestWorkspaceData(path, localWorkspace, options) {
  const url = localWorkspace ? path : SshWorkspace.apiPath(path);
  try {
    return await fetch(url, options);
  } catch (error) {
    const readOnly = (options.method || "GET") === "GET" && !path.startsWith("/api/desktop/");
    if (!readOnly || options.signal?.aborted || error.name === "AbortError") throw error;
    await new Promise(resolve => setTimeout(resolve, 180));
    if (options.signal?.aborted) throw error;
    return fetch(url, options);
  }
}

async function api(path, { localWorkspace = false, ...options } = {}) {
  let response;
  try {
    response = await requestWorkspaceData(path, localWorkspace, {
      ...options,
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
  } catch (error) {
    const message = SshWorkspace.active && !localWorkspace ? "无法读取 SSH 工作台响应，请在顶部检查连接"
      : navigator.onLine === false
      ? "电脑当前处于离线状态，无法连接本机服务"
      : "无法连接本机服务，可能是服务已关闭或正在重启";
    if (!localWorkspace) setConnectionState(false, message);
    throw new LocalServiceError(message, { network: true });
  }
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    if (response.ok) {
      const message = "服务响应未完整返回，请查看运行记录确认处理结果";
      if (!localWorkspace) setConnectionState(false, message);
      throw new LocalServiceError(message, { network: true });
    }
  }
  // SSH 的并行请求可能返回旧会话的响应，由健康检查确认新会话已经就绪。
  if (!localWorkspace && SshWorkspace.active && payload.ssh_workspace_error) {
    setConnectionState(false, response.status === 410 ? "当前 SSH 会话已结束，可重连或返回本机。" : payload.error, response.status !== 410);
  } else if (!localWorkspace && SshWorkspace.active && response.status === 403 && payload.error?.startsWith("本机会话无效")) {
    setConnectionState(false, "本机服务会话已更新，可重连 SSH 或返回本机。", false);
  } else if (!localWorkspace && !serviceOnline && response.ok) {
    setConnectionState(true);
  }
  if (!response.ok) {
    throw new LocalServiceError(
      payload.error || `工作台请求失败（${response.status}）`,
      { status: response.status, network: response.status === 502 && Boolean(payload.ssh_workspace_error) },
    );
  }
  return payload;
}

function renderOperationProgress(panel, snapshot) {
  if (!panel._progressNodes) {
    const make = (tag, className) => { const node = document.createElement(tag); node.className = className; return node; };
    const head = make("summary", "operation-progress-heading");
    const stage = make("strong", "operation-progress-stage");
    const elapsed = make("span", "operation-progress-time");
    head.append(stage, elapsed);
    const track = make("div", "operation-progress-track");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", "当前阶段进度");
    const bar = make("span", "operation-progress-bar");
    track.append(bar);
    const count = make("span", "operation-progress-count");
    const path = make("code", "operation-progress-path");
    const detail = make("span", "operation-progress-detail");
    const disclosure = make("details", "operation-progress-details");
    const toggle = make("span", "operation-progress-toggle");
    toggle.textContent = "详情";
    head.replaceChildren(stage, count, elapsed, toggle);
    disclosure.append(head, detail);
    const reuse = make("div", "scan-reuse");
    const stamp = make("span", "scan-reuse-time");
    const rescan = make("button", "text-button");
    rescan.type = "button";
    rescan.textContent = "重新扫描";
    rescan.addEventListener("click", () => panel._progressNodes.rescanAction?.());
    reuse.append(stamp, rescan);
    panel.append(disclosure, track, path, reuse);
    panel._progressNodes = { stage, elapsed, track, bar, count, path, detail, reuse, stamp };
  }
  panel.hidden = false;
  panel.dataset.state = snapshot.state;
  const nodes = panel._progressNodes;
  const done = snapshot.state === "completed";
  const failed = snapshot.state === "failed";
  const unknown = snapshot.state === "unknown";
  const failures = Number(snapshot.result?.failed) || 0;
  if (done && failures) panel.dataset.state = "warning";
  nodes.stage.textContent = done ? failures ? `处理完成 · ${failures} 项失败` : "处理完成"
    : unknown ? "连接中断，结果待确认" : failed ? "处理未完成" : snapshot.stage || "正在准备";
  nodes.elapsed.textContent = `已用时 ${Math.floor(snapshot.elapsed || 0)} 秒`;
  const known = Number.isFinite(snapshot.total) && snapshot.total > 0;
  const percentage = done ? 100 : known ? Math.min(100, Math.round(snapshot.current / snapshot.total * 100)) : 0;
  nodes.track.classList.toggle("is-indeterminate", !known && !done && !failed && !unknown);
  nodes.bar.style.width = `${!known && !done && !failed && !unknown ? 35 : percentage}%`;
  if (known || done) nodes.track.setAttribute("aria-valuenow", String(percentage));
  else nodes.track.removeAttribute("aria-valuenow");
  nodes.track.setAttribute("aria-valuemin", "0");
  nodes.track.setAttribute("aria-valuemax", "100");
  const result = snapshot.result || {};
  nodes.reuse.hidden = !done || !result.cached || !nodes.rescanAction;
  if (!nodes.reuse.hidden) {
    nodes.stamp.textContent = result.cached_at ? "已复用 " + formatTimestamp(result.cached_at) + " 的结果" : "已复用上次扫描结果";
  }
  const completedText = Number.isFinite(result.file_count) ? "共 " + result.file_count + " 个文件"
    : Number.isFinite(result.total_count) ? `共发现 ${result.total_count} 个候选项`
    : Number.isFinite(result.requested) ? `已处理 ${result.requested} 项 · 成功 ${result.moved || 0} · 失败 ${failures}`
    : Number.isFinite(result.succeeded) ? `成功 ${result.succeeded} 项 · 失败 ${failures}` : "本次操作已返回结果";
  nodes.count.textContent = unknown ? "请先核对记录，不要重复执行" : done ? completedText : known
    ? `${snapshot.current} / ${snapshot.total} ${snapshot.unit || "项"} · 本阶段 ${percentage}%`
    : `已处理 ${snapshot.current || 0} ${snapshot.unit || "项"} · 总量待确定`;
  nodes.path.textContent = snapshot.path || "";
  nodes.path.title = snapshot.path || "";
  nodes.path.hidden = !snapshot.path;
  const bytes = Number.isFinite(snapshot.bytes_total) ? `当前文件读取 ${formatBytes(snapshot.bytes_current || 0)} / ${formatBytes(snapshot.bytes_total)}` : "";
  nodes.detail.textContent = [snapshot.detail, bytes].filter(Boolean).join(" · ");
  nodes.detail.title = nodes.detail.textContent;
  nodes.detail.hidden = !nodes.detail.textContent;
  WorkspaceActivity.updateOperation(panel, snapshot);
}

function createOperationId() {
  // 局域网 HTTP 页面可以使用随机字节生成 UUID，保持与服务端约定的格式。
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function runWorkspaceOperation(path, panelId, resumeId, data, onProgress = null, rescanAction = null) {
  if (!WorkspaceActivity.supported && ["/api/monitor/scan", "/api/netdisk/scan"].includes(path)) {
    return api(path, { method: "POST", body: JSON.stringify(data) });
  }
  const panel = document.getElementById(panelId);
  if (!resumeId) panel.removeAttribute("data-silent-restore");
  const operationId = resumeId || createOperationId();
  panel.dataset.operationId = operationId;
  panel.dataset.operationKind = path;
  const started = performance.now();
  let settled = false, outcome, postError, snapshot, unavailable = 0, candidateCursor = 0;
  renderOperationProgress(panel, { state: "running", stage: "正在准备", current: 0, total: null, elapsed: 0 });
  panel._progressNodes.rescanAction = rescanAction;
  // 文件请求只发送一次；进度读取失败时也不自动重放扫描或清理。
  if (!resumeId) {
    WorkspaceLayout.showStartedProgress(panel);
    api(path, { method: "POST", body: JSON.stringify({ ...data, _progress_id: operationId }) })
      .then((result) => { outcome = result; settled = true; }, (error) => { postError = error; settled = true; });
  }
  try {
    while (true) {
      if (settled && !postError) {
        renderOperationProgress(panel, { ...snapshot, result: outcome, state: "completed", elapsed: (performance.now() - started) / 1000 });
        return outcome;
      }
      if (settled && postError && !postError.network) throw postError;
      try {
        snapshot = await api(`/api/operation-progress/${operationId}?after=${candidateCursor}`);
        unavailable = 0;
        renderOperationProgress(panel, snapshot);
        if (onProgress) onProgress(snapshot);
        candidateCursor = snapshot.candidate_cursor ?? candidateCursor;
        if (snapshot.state === "completed") return snapshot.result;
        if (snapshot.state === "failed") throw new LocalServiceError(snapshot.result?.error || "本次操作失败", { status: snapshot.status });
      } catch (error) {
        if (snapshot?.state === "failed") throw error;
        unavailable += 1;
        if (resumeId && error.status === 404) throw error;
        if ((resumeId || (settled && postError)) && unavailable >= 8) {
          throw new LocalServiceError("连接中断，操作结果暂无法确认。请先核对运行记录，不要重复执行", { network: true });
        }
        renderOperationProgress(panel, { ...snapshot, state: "running", stage: snapshot?.stage || "等待服务开始处理",
          elapsed: (performance.now() - started) / 1000, detail: error.status === 404 ? "正在建立操作进度" : "进度暂时无法读取，正在重新连接；不会重复提交操作" });
      }
      await new Promise((resolve) => window.setTimeout(resolve, snapshot?.candidate_has_more ? 20 : 400));
    }
  } catch (error) {
    renderOperationProgress(panel, { ...snapshot, state: error.network ? "unknown" : "failed", elapsed: (performance.now() - started) / 1000, detail: error.message });
    throw error;
  }
}

async function uploadJunkSample(file) {
  return api("/api/cleanup/sample", {
    method: "POST",
    headers: {
      "X-File-Name": encodeURIComponent(file.name),
      "Content-Type": file.type || "application/octet-stream",
    },
    body: file,
  });
}

function switchFeature(viewName) {
  const changed = activeFeatureName() !== viewName;
  if (changed) {
    WorkspaceLayout.closeTools();
    NasIntegration.closeBrowser();
    WorkspaceLayout.showPane("input");
  }
  document.body.dataset.activeFeature = viewName;
  mountSharedFolderEditor(viewName);
  WorkspaceTabs.select(elements.workspaceTabs, elements.workspaceTabs.find(tab => tab.dataset.workspaceTab === viewName));
  elements.featureViews.forEach((view) => {
    const active = view.id === `${viewName}-view`;
    view.classList.toggle("is-active", active);
    view.hidden = !active;
  });
  renderFileToolMode();
  updateQuickNavigation(viewName);
  WorkspaceLayout.refreshViewport();
  if (viewName === "netdisk") {
    if (netdiskLogFollowing) scrollNetdiskLogToEnd();
    else updateNetdiskLogPosition();
  }
  if (applicationStarted && changed) saveInterfaceSettings({ active_feature: viewName });
  if (applicationStarted) {
    ensureFeatureLoaded(viewName).catch((error) => {
      toast(error.message, "error");
    });
  }
}

function activeFeatureName() {
  return document.body.dataset.activeFeature || "extract";
}

function updateQuickNavigation(viewName = activeFeatureName()) {
  document.getElementById("workspace-navigation")?.removeAttribute("open");
  elements.quickNavigationButtons.forEach((button) => {
    button.hidden = button.dataset.feature !== viewName;
  });
}

function setCompactMode(enabled) {
  const changed = document.body.classList.contains("is-compact") !== enabled;
  document.body.classList.toggle("is-compact", enabled);
  elements.compactModeButton.setAttribute("aria-pressed", String(enabled));
  elements.compactModeButton.textContent = "紧凑模式";
  elements.compactModeButton.title = enabled ? "当前为紧凑模式，点击切换为标准视图" : "当前为标准视图，点击切换为紧凑模式";
  WorkspaceLayout.refreshViewport();
  if (applicationStarted && changed) saveInterfaceSettings({ compact: enabled });
}

function saveInterfaceSettings(interfaceSettings) {
  if (!workspacePreferencesAvailable) {
    if (interfaceSettings.active_feature) writeBrowserPreference("toolUnRar.activeFeature", interfaceSettings.active_feature);
    if ("compact" in interfaceSettings) writeBrowserPreference("toolUnRar.compactMode", String(interfaceSettings.compact));
    return;
  }
  // 按界面操作顺序保存，快速切换功能时保留最后一次选择。
  interfaceSettingsWrite = interfaceSettingsWrite.catch(() => {}).then(() => api("/api/workspace-settings", {
    method: "POST", keepalive: true, body: JSON.stringify({ interface: interfaceSettings }),
  }));
  interfaceSettingsWrite.catch((error) => toast(error.message, "error"));
}

function switchLibraryView(viewName) {
  WorkspaceTabs.select(elements.libraryViewTabs, elements.libraryViewTabs.find(tab => tab.dataset.libraryView === viewName));
  elements.libraryViewPanels.forEach((panel) => {
    panel.classList.toggle("is-active", panel.dataset.libraryPanel === viewName);
  });
}

function readSettings() {
  return {
    target_paths: folderEditors.extract.values,
    disabled_target_paths: folderEditors.extract.disabledValues,
    extensions: extensionEditors.included.values,
    excluded_extensions: extensionEditors.excluded.values,
    seven_zip_path: elements.sevenZipPath.value.trim(),
    output_directory: elements.outputDirectory.value.trim(),
    overwrite_mode: elements.overwriteMode.value,
    recursive: elements.recursive.checked,
    extract_generated_archives: elements.extractGeneratedArchives.checked,
    include_extensionless_files: elements.includeExtensionlessFiles.checked,
    extract_to_subdirectory: elements.extractToSubdirectory.checked,
    try_empty_password: elements.tryEmptyPassword.checked,
    delete_after_success: elements.deleteAfterSuccess.checked,
    follow_symlinks: elements.followSymlinks.checked,
    password_origin_url: document.querySelector("#password-origin-url").value.trim(),
    workflow_cleanup: document.querySelector("#workflow-cleanup").checked,
    workflow_flatten: document.querySelector("#workflow-flatten").checked,
    workflow_empty: document.querySelector("#workflow-empty").checked,
  };
}

function fillSettings(settings) {
  const targetPaths = Array.isArray(settings.target_paths)
    ? settings.target_paths
    : parsePathLines(settings.target_path || "");
  sharedFolderEditor.setValues(targetPaths, settings.disabled_target_paths || []);
  updateFolderToolImport();
  updateCleanupImport();
  extensionEditors.included.setValues(settings.extensions);
  extensionEditors.excluded.setValues(settings.excluded_extensions);
  elements.sevenZipPath.value = settings.seven_zip_path || "";
  elements.outputDirectory.value = settings.output_directory || "";
  elements.overwriteMode.value = settings.overwrite_mode || "skip";
  elements.recursive.checked = Boolean(settings.recursive);
  elements.extractGeneratedArchives.checked = Boolean(settings.extract_generated_archives);
  elements.includeExtensionlessFiles.checked = Boolean(settings.include_extensionless_files);
  elements.extractToSubdirectory.checked = Boolean(settings.extract_to_subdirectory);
  elements.tryEmptyPassword.checked = Boolean(settings.try_empty_password);
  elements.deleteAfterSuccess.checked = Boolean(settings.delete_after_success);
  const toolbarHint = elements.startButton.closest(".panel-primary-toolbar").querySelector(".primary-action-hint");
  const modeHint = toolbarHint.querySelector("#extract-mode-hint");
  (modeHint || toolbarHint).textContent =
    settings.delete_after_success ? "沿用已保存设置 · 成功后删除源包" : "沿用已保存设置 · 成功后保留源包";
  elements.followSymlinks.checked = Boolean(settings.follow_symlinks);
  document.querySelector("#password-origin-url").value = settings.password_origin_url || "";
  for (const key of ["cleanup", "flatten", "empty"]) document.querySelector(`#workflow-${key}`).checked = Boolean(settings[`workflow_${key}`]);
}

function parsePathLines(value) {
  return FolderListEditor.normalize(value);
}

function appendPathLine(element, value) {
  const editor = folderEditorFor(element);
  if (!editor) throw new Error("未找到对应的路径列表");
  return editor.addPaths([value]) > 0;
}

function fillPasswordBook(data, fillWeights = true) {
  const seen = new Set();
  const entries = Array.isArray(data.passwords) ? data.passwords :
    String(data.content || "").split(/\r\n|\r|\n/).map((password, index) => ({ password, source_line: index + 1 }));
  passwordBookEntries = entries.filter((entry) => {
    if (typeof entry.password !== "string" || entry.password === "" || seen.has(entry.password)) return false;
    seen.add(entry.password);
    return true;
  });
  passwordBookRevision += 1;
  elements.passwordBookCount.textContent = `已保存 ${passwordBookEntries.length} 个密码`;
  if (!passwordBookAdding) {
    elements.passwordBookState.dataset.state = "saved";
    elements.passwordBookState.textContent = "添加后立即保存在本机，已有密码不可编辑或删除";
  }
  renderPasswordStatistics(data.statistics, fillWeights);
}

function renderPasswordStatistics(data, fillWeights = false) {
  passwordStatisticsData = data || { entries: [] };
  if (data?.error) {
    elements.passwordStatisticsSummary.textContent = `${data.error}；密码列表仍可查看和添加，解压时会自动回退`;
  } else {
    elements.passwordStatisticsSummary.textContent = `累计成功 ${Number(data?.total_successes) || 0} 个压缩包 · 最近 ${Number(data?.recent_window) || 50} 次成功 · 按已保存密码本计算`;
  }
  if (data?.weights) {
    const weights = data.weights;
    elements.passwordWeightSettings.querySelector("summary span").textContent =
      `累计 ${weights.total} · 间隔 ${weights.recency} · 近期 ${weights.recent}`;
    if (fillWeights) {
      elements.passwordWeightTotal.value = weights.total;
      elements.passwordWeightRecency.value = weights.recency;
      elements.passwordWeightRecent.value = weights.recent;
    }
  }
  renderPasswordStatisticsList();
}

function createPasswordSuccessSummary(entry) {
  const summary = document.createElement("dl");
  summary.className = "password-success-summary";
  const hasStatistics = Number.isInteger(entry.success_count) && entry.success_count >= 0;
  const date = entry.last_success_at ? new Date(entry.last_success_at) : null;
  const hasValidDate = date !== null && !Number.isNaN(date.getTime());
  const count = hasStatistics ? `${entry.success_count.toLocaleString("zh-CN")} 次` : "统计暂不可用";
  let lastSuccess = "统计暂不可用";
  if (hasStatistics) {
    if (entry.success_count === 0) lastSuccess = "暂无成功记录";
    else if (!date) lastSuccess = "时间未记录";
    else if (!hasValidDate) lastSuccess = "时间记录无效";
    else {
      // 按本机时区显示到秒，保留原始时间用于语义标记。
      lastSuccess = new Intl.DateTimeFormat("zh-CN", {
        year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
      }).format(date);
    }
  }
  for (const [key, label, text] of [
    ["count", "累计成功解压次数", count],
    ["time", "上次成功解压时间", lastSuccess],
  ]) {
    const field = document.createElement("div");
    field.className = "password-success-field";
    field.dataset.metric = key;
    field.dataset.state = !hasStatistics ? "unavailable" : entry.success_count > 0 ? "success" : "empty";
    const title = document.createElement("dt");
    title.textContent = label;
    const value = document.createElement("dd");
    if (key === "time" && hasStatistics && entry.success_count > 0 && hasValidDate) {
      const time = document.createElement("time");
      time.dateTime = entry.last_success_at;
      time.textContent = text;
      value.append(time);
    } else {
      value.textContent = text;
    }
    field.append(title, value);
    summary.append(field);
  }
  return summary;
}

function renderPasswordStatisticsList() {
  const keyword = elements.passwordStatisticsSearch.value.toLocaleLowerCase();
  const statistics = new Map((passwordStatisticsData?.entries || []).map((entry) => [entry.password, entry]));
  const ordered = passwordBookEntries.map((entry) => ({ ...entry, ...statistics.get(entry.password) }))
    .sort((left, right) => (left.rank ?? Number.MAX_SAFE_INTEGER) - (right.rank ?? Number.MAX_SAFE_INTEGER) || left.source_line - right.source_line)
    .map((entry, index) => ({ ...entry, listRank: index + 1 }));
  const entries = ordered.filter((entry) => entry.password.toLocaleLowerCase().includes(keyword));
  elements.passwordListFilterState.textContent = `显示 ${entries.length} / ${ordered.length}`;
  const fragment = document.createDocumentFragment();
  for (const entry of entries) {
    const row = document.createElement("li");
    row.className = "password-statistics-row";
    const rank = document.createElement("span");
    rank.className = "password-statistics-rank";
    rank.textContent = String(entry.listRank);
    const copy = document.createElement("div");
    copy.className = "password-statistics-copy";
    const value = document.createElement("code");
    value.className = "password-statistics-value";
    value.textContent = entry.password;
    const metrics = document.createElement("div");
    metrics.className = "password-statistics-metrics";
    const descriptions = entry.success_count === undefined ? [] : [
      entry.success_gap === null ? "从未命中" : `距上次成功 ${entry.success_gap} 个`,
      `近 50 次命中 ${entry.recent_success_count} 次`,
    ];
    if (entry.source_line !== null) descriptions.push(`密码本第 ${entry.source_line} 行`);
    for (const description of descriptions) {
      const metric = document.createElement("span");
      metric.textContent = description;
      metrics.append(metric);
    }
    copy.append(value, createPasswordSuccessSummary(entry), metrics);
    const actions = document.createElement("div");
    actions.className = "password-statistics-actions";
    const score = document.createElement("span");
    score.className = "password-statistics-score";
    score.textContent = entry.score === undefined ? "未评分" : `${Number(entry.score).toFixed(1)} 分`;
    const copyButton = document.createElement("button");
    copyButton.type = "button";
    copyButton.className = "password-copy-button";
    copyButton.textContent = "复制";
    copyButton.setAttribute("aria-label", `复制第 ${entry.listRank} 个密码`);
    copyButton.addEventListener("click", async () => {
      try { await copyText(entry.password, "密码已复制"); }
      catch (error) { toast(error.message, "error"); }
    });
    actions.append(score, copyButton);
    row.append(rank, copy, actions);
    fragment.append(row);
  }
  if (!entries.length) {
    const empty = document.createElement("li");
    empty.className = "password-statistics-empty";
    empty.textContent = keyword ? "没有匹配的密码，已有密码保持不变。" : "密码本暂无条目，在上方添加后会立即保存并显示在这里。";
    fragment.append(empty);
  }
  elements.passwordStatisticsList.replaceChildren(fragment);
}

async function loadPasswordStatistics(showToast = false) {
  if (passwordStatisticsRequest) return passwordStatisticsRequest;
  elements.refreshPasswordStatistics.disabled = true;
  passwordStatisticsRequest = (async () => {
    try {
      await loadPasswordBook(false);
      if (showToast) toast("密码列表与命中统计已刷新");
    } finally {
      elements.refreshPasswordStatistics.disabled = false;
      passwordStatisticsRequest = null;
    }
  })();
  return passwordStatisticsRequest;
}

function schedulePasswordStatisticsRefresh() {
  // 连续解压时合并刷新，不覆盖用户正在输入的新密码和权重。
  if (passwordStatisticsTimer !== null) return;
  passwordStatisticsTimer = window.setTimeout(() => {
    passwordStatisticsTimer = null;
    loadPasswordStatistics().catch((error) => {
      elements.passwordStatisticsSummary.textContent = `统计刷新失败：${error.message}`;
    });
  }, 1500);
}

function updatePasswordAddControls() {
  const disabled = extractionRunning || passwordBookAdding;
  elements.passwordQuickAddInput.disabled = disabled;
  elements.passwordQuickAddButton.disabled = disabled;
  elements.passwordQuickAddButton.textContent = passwordBookAdding ? "正在添加…" : "添加密码";
  elements.startButton.disabled = extractionRunning || cleanupBusy || passwordBookAdding;
}

function readCleanupRules() {
  return {
    target_paths: folderEditors.cleanup.values,
    disabled_target_paths: folderEditors.cleanup.disabledValues,
    file_patterns: cleanupRuleEditors.file_patterns.values,
    directory_patterns: cleanupRuleEditors.directory_patterns.values,
    recursive: elements.cleanupRecursive.checked,
    download: Object.fromEntries(elements.downloadInputs.map((input) => [input.dataset.downloadOption,
      input.type === "checkbox" ? input.checked : Number(input.value)])),
  };
}

function fillCleanupRules(rules) {
  const configuredPaths = Array.isArray(rules.target_paths)
    ? rules.target_paths
    : parsePathLines(rules.target_path || "");
  if (!sharedFolderEditor.loaded) {
    sharedFolderEditor.setValues(configuredPaths, rules.disabled_target_paths || []);
  } else if (!sharedFolderEditor.values.length && configuredPaths.length) {
    sharedFolderEditor.setValues(configuredPaths, rules.disabled_target_paths || []);
  }
  const sharedKeys = new Set(sharedFolderEditor.values.map(FolderListEditor.key));
  const importable = configuredPaths.filter((path) => !sharedKeys.has(FolderListEditor.key(path)));
  const importableKeys = new Set(importable.map(FolderListEditor.key));
  legacyCleanupPaths = {
    target_paths: importable,
    disabled_target_paths: (rules.disabled_target_paths || []).filter((path) => importableKeys.has(FolderListEditor.key(path))),
  };
  updateCleanupImport();
  cleanupRuleEditors.file_patterns.setValues(rules.file_patterns || []);
  cleanupRuleEditors.directory_patterns.setValues(rules.directory_patterns || []);
  elements.cleanupRecursive.checked = Boolean(rules.recursive);
  for (const input of elements.downloadInputs) {
    const value = rules.download?.[input.dataset.downloadOption];
    if (input.type === "checkbox") input.checked = value ?? input.defaultChecked;
    else input.value = value ?? input.defaultValue;
  }
  updateDownloadControls();
}

async function saveCleanupRules(showToast = true) {
  if (cleanupAutoSaveTimer !== null) {
    window.clearTimeout(cleanupAutoSaveTimer);
    cleanupAutoSaveTimer = null;
  }
  const previous = cleanupSaveRequest;
  // 按提交顺序保存；真正发送时读取最新列表，旧响应不会覆盖较新的编辑。
  const request = (previous ? previous.catch(() => {}) : Promise.resolve()).then(async () => {
    await waitForCleanupRules();
    return performCleanupRulesSave(showToast);
  });
  cleanupSaveRequest = request;
  try {
    return await request;
  } catch (error) {
    setSaveState(elements.cleanupSaveState, "保存失败", "error");
    throw error;
  } finally {
    if (cleanupSaveRequest === request) cleanupSaveRequest = null;
  }
}

async function waitForCleanupRules() {
  const editors = Object.values(cleanupRuleEditors);
  // 加载失败不等于空列表，不能将尚未读到的规则保存成空配置。
  if (editors.some((editor) => !editor.loaded)) throw new Error("识别规则尚未加载，请刷新后重试");
  await Promise.all(editors.map((editor) => editor.waitForPending()));
}

async function performCleanupRulesSave(showToast) {
  const payload = readCleanupRules();
  const payloadSnapshot = JSON.stringify(payload);
  setSaveState(elements.cleanupSaveState, "正在保存…", "saving");
  try {
    const result = await api("/api/cleanup/rules", {
      method: "POST",
      body: payloadSnapshot,
    });
    if (JSON.stringify(readCleanupRules()) === payloadSnapshot) {
      fillCleanupRules(result.rules);
    }
    setSaveState(elements.cleanupSaveState, "已保存", "saved");
    if (showToast) toast(result.message);
    return result;
  } catch (error) {
    setSaveState(elements.cleanupSaveState, "保存失败", "error");
    throw error;
  }
}

function scheduleCleanupAutoSave(delay = 850) {
  if (cleanupAutoSaveTimer !== null) {
    window.clearTimeout(cleanupAutoSaveTimer);
  }
  setSaveState(elements.cleanupSaveState, "等待保存", "pending");
  cleanupAutoSaveTimer = window.setTimeout(async () => {
    cleanupAutoSaveTimer = null;
    if (cleanupBusy || extractionRunning) {
      scheduleCleanupAutoSave(1000);
      return;
    }
    try {
      await saveCleanupRules(false);
    } catch {
      setSaveState(elements.cleanupSaveState, "请检查规则", "error");
    }
  }, delay);
}

function setTaskState(label, state) {
  elements.taskState.textContent = label;
  elements.taskState.dataset.state = state;
  WorkspaceActivity.updateExtraction();
}

function setCleanupState(label, state) {
  elements.cleanupState.textContent = label;
  elements.cleanupState.dataset.state = state;
}

function showTaskPauseState(status = "") {
  taskPauseState = status;
  const button = document.getElementById("task-pause-button");
  button.hidden = !["running", "preparing", "pausing", "paused"].includes(status);
  button.parentElement.classList.toggle("has-pause", !button.hidden);
  button.textContent = status === "paused" || status === "pausing" ? "继续任务" : "暂停任务";
  button.title = status === "pausing" ? "撤销暂停请求" : status === "paused" ? "继续处理剩余压缩包" : "当前压缩包完成后暂停";
  button.disabled = button.hidden || taskPauseRequest;
}

async function toggleTaskPause() {
  const remote = window.RemoteExtraction;
  const isRemote = remote?.isRemote();
  const taskId = isRemote ? remote.taskId() : currentTaskId;
  if (!taskId || !extractionRunning || !taskPauseState || taskPauseRequest) return;
  const paused = taskPauseState === "paused" || taskPauseState === "pausing";
  taskPauseRequest = true;
  showTaskPauseState(taskPauseState);
  try {
    const result = await api(`/api/${isRemote ? "remote" : "queue"}/${paused ? "resume" : "pause"}`, {
      method: "POST", body: JSON.stringify({ task_id: taskId }),
    });
    if (extractionRunning && (isRemote ? remote.taskId() : currentTaskId) === taskId) {
      showTaskPauseState(result.status || (paused ? "running" : "pausing"));
    }
  } catch (error) {
    toast(error.message, "error");
  } finally {
    taskPauseRequest = false;
    showTaskPauseState(taskPauseState);
  }
}

document.getElementById("task-pause-button").addEventListener("click", toggleTaskPause);

function setRunning(running) {
  extractionRunning = running;
  WorkspaceActivity.updateExtraction();
  if (!running) {
    showTaskPauseState();
    if (scanTime !== null) refreshScanElapsed();
    scanTime = null;
    if (elements.progressBar.classList.contains("is-scanning")) {
      elements.progressBar.classList.remove("is-scanning");
      elements.progressBar.style.width = "0%";
    }
  }
  updateDownloadControls();
  document.querySelector('[data-workspace-records="extract"] .task-panel')
    ?.classList.toggle("is-running", running);
  elements.startButton.disabled = running || cleanupBusy || passwordBookAdding;
  elements.cancelButton.hidden = !running;
  elements.cancelButton.disabled = !running;
  elements.saveButton.disabled = running;
  updatePasswordAddControls();
  elements.scanCleanupButton.disabled = running || cleanupBusy || analysisBusy;
  elements.cleanSelectedButton.disabled = running || cleanupBusy || !cleanupScanId || selectedCleanupIds().length === 0;
  elements.saveQuarantineButton.disabled = running || cleanupBusy;
  elements.openQuarantineButton.disabled = running || cleanupBusy;
  elements.pickLocalJunkSamplesButton.disabled = running || cleanupBusy;
  elements.uploadJunkSampleButton.disabled = running || cleanupBusy;
  elements.junkSampleInput.disabled = running || cleanupBusy;
  elements.saveMonitorButton.disabled = running || monitorBusy;
  elements.scanMonitorButton.disabled = running || monitorBusy;
  elements.monitorEnabled.disabled = running || monitorBusy;
  elements.monitorAutoExtract.disabled = running || monitorBusy;
  elements.monitorInterval.disabled = running || monitorBusy;
  elements.processMonitorButton.disabled = running || monitorBusy || selectedMonitorIds().length === 0;
  elements.ignoreMonitorButton.disabled = monitorBusy || selectedMonitorIds().length === 0;
  elements.restoreQuarantineButton.disabled = running || cleanupBusy || selectedQuarantineIds(true).length === 0;
  elements.deleteQuarantineButton.disabled = running || cleanupBusy || selectedQuarantineIds().length === 0;
  elements.purgeQuarantineButton.disabled = running || cleanupBusy || quarantineItems.length === 0;
  elements.junkSignatureList.querySelectorAll(".signature-remove").forEach((button) => {
    button.disabled = running || cleanupBusy;
  });
  document.querySelectorAll(".picker-button").forEach((button) => {
    button.disabled = button.dataset.target === "queue-targets" ? cleanupBusy : running || cleanupBusy;
  });
  updateWorkbenchTools();
}

function setCleanupBusy(busy) {
  cleanupBusy = busy;
  updateDownloadControls();
  elements.scanCleanupButton.disabled = busy || extractionRunning || analysisBusy;
  elements.saveCleanupRulesButton.disabled = busy;
  elements.useExtractTargetButton.disabled = busy;
  elements.pickLocalJunkSamplesButton.disabled = busy;
  elements.saveQuarantineButton.disabled = busy;
  elements.uploadJunkSampleButton.disabled = busy;
  elements.junkSampleInput.disabled = busy;
  elements.refreshJunkLogButton.disabled = busy;
  elements.refreshQuarantineButton.disabled = busy;
  elements.openQuarantineButton.disabled = busy || extractionRunning;
  elements.saveRetentionButton.disabled = busy;
  elements.purgeQuarantineButton.disabled = busy || extractionRunning || quarantineItems.length === 0;
  elements.startButton.disabled = busy || extractionRunning || passwordBookAdding;
  elements.cleanSelectedButton.disabled = busy || extractionRunning || !cleanupScanId || selectedCleanupIds().length === 0;
  elements.junkSignatureList.querySelectorAll(".signature-remove").forEach((button) => {
    button.disabled = busy;
  });
  document.querySelectorAll(".picker-button").forEach((button) => {
    button.disabled = busy || extractionRunning;
  });
  updateQuarantineSelection();
  updateWorkbenchTools();
}

function updateDownloadControls() {
  const enabled = elements.downloadInputs.find((input) => input.dataset.downloadOption === "enabled").checked;
  const blocked = cleanupBusy || extractionRunning || analysisBusy;
  for (const input of elements.downloadInputs) input.disabled = blocked || (!enabled && input.dataset.downloadOption !== "enabled");
  const media = ["video_ads", "video_watermarks", "poster_ads"];
  const selected = elements.downloadInputs.filter((input) => input.type === "checkbox" && input.checked)
    .map((input) => input.dataset.downloadOption);
  const chosen = selected.some((key) => !["enabled", "protect_collections", ...media].includes(key));
  elements.scanMediaButton.disabled = blocked || !enabled || !selected.some((key) => media.includes(key));
  elements.scanMediaButton.title = elements.scanMediaButton.disabled && !blocked
    ? "请在更多操作的识别设置中启用下载识别和广告或水印选项"
    : "本机抽帧检查视频与图片，耗时较长。只生成预览，请核对后勾选。";
  elements.previewDownloadJunk.disabled = blocked || !enabled || !chosen;
  elements.previewDownloadJunk.title = !enabled ? "下载识别已关闭，请在识别设置中打开总开关"
    : !chosen ? "请至少勾选一种识别方式" : "按当前启用的下载识别规则生成预览，不移动文件";
}

function setMonitorBusy(busy) {
  monitorBusy = busy;
  elements.saveMonitorButton.disabled = busy || extractionRunning;
  elements.scanMonitorButton.disabled = busy || extractionRunning;
  elements.monitorEnabled.disabled = busy || extractionRunning;
  elements.monitorAutoExtract.disabled = busy || extractionRunning;
  elements.monitorInterval.disabled = busy || extractionRunning;
  updateMonitorSelection();
}

function setProgress(current, total, label) {
  taskCurrent = current;
  taskTotal = total;
  const percentage = total > 0 ? Math.min(100, (current / total) * 100) : 0;
  elements.progressBar.classList.remove("is-scanning");
  elements.archiveScanDetail.hidden = true;
  scanTime = null;
  elements.progressBar.style.width = `${percentage}%`;
  if (total > 0) elements.progressTrack.setAttribute("aria-valuenow", String(Math.round(percentage)));
  else elements.progressTrack.removeAttribute("aria-valuenow");
  elements.progressTrack.removeAttribute("aria-valuetext");
  elements.progressValue.textContent = `${current} / ${total}`;
  elements.progressLabel.textContent = label;
  WorkspaceActivity.updateExtraction();
}

function setScanning(scan = null, label = "正在扫描压缩包") {
  elements.progressLabel.textContent = scan?.stage || label;
  const checking = scan?.stage === "正在检查目录变化" || Boolean(scan?.check_total);
  const reading = scan?.stage === "正在读取远端目录";
  elements.progressValue.textContent = scan ? `${reading ? "已读取" : "已检查"} ${scan.files} ${checking ? "项" : "个文件"}` : "准备中";
  if (scan?.check_total) elements.progressValue.textContent = `已核对 ${scan.files} / ${scan.check_total} 项`;
  elements.progressTrack.removeAttribute("aria-valuenow");
  elements.progressTrack.setAttribute("aria-valuetext", elements.progressValue.textContent);
  elements.progressBar.style.width = "36%";
  elements.progressBar.classList.add("is-scanning");
  elements.archiveScanDetail.hidden = !scan;
  scanTime = scan ? { elapsed: scan.elapsed, received: performance.now() } : null;
  if (scan) {
    if (scan.initial) elements.summaryTotal.textContent = String(scan.archives);
    elements.archiveScanFound.textContent = reading || checking ? "" : `已发现 ${scan.archives} 个压缩包`;
    elements.archiveScanFound.hidden = !elements.archiveScanFound.textContent;
    elements.archiveScanPath.textContent = scan.path;
    elements.archiveScanPath.title = scan.path;
    elements.archiveScanPath.hidden = !scan.path;
    refreshScanElapsed();
  }
  WorkspaceActivity.updateExtraction();
}

function refreshScanElapsed() {
  if (scanTime === null) return;
  const seconds = Math.floor(scanTime.elapsed + (performance.now() - scanTime.received) / 1000);
  elements.archiveScanElapsed.textContent = `已用时 ${seconds} 秒`;
}

// 同一次轮询只更新一次筛选、统计和滚动。完整逐包结果保留在历史库。
const LIVE_LOG_LIMIT = 300;
const logCaption = document.querySelector(".log-heading-copy small");
const defaultLogCaption = logCaption.textContent;
const liveLogClock = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});
let logFragment = null;

function markLimitedLog() {
  logCaption.textContent = `实时区最多显示最近 ${LIVE_LOG_LIMIT} 条，已完成的文件可在解压历史查看`;
}

function insertLiveRow(row) {
  if (logFragment) logFragment.append(row);
  else batchLiveRows(() => logFragment.append(row));
}

function batchLiveRows(append) {
  if (logFragment) return append();
  const fragment = document.createDocumentFragment();
  logFragment = fragment;
  try {
    append();
  } finally {
    logFragment = null;
    if (fragment.childElementCount) {
      const log = elements.eventLog;
      log.querySelectorAll(".empty-log, .filtered-log-empty").forEach((item) => item.remove());
      if (fragment.childElementCount + log.childElementCount > LIVE_LOG_LIMIT) markLimitedLog();
      while (fragment.childElementCount > LIVE_LOG_LIMIT) fragment.firstElementChild.remove();
      while (log.childElementCount + fragment.childElementCount > LIVE_LOG_LIMIT) log.firstElementChild.remove();
      log.append(fragment);
      updateLiveLogSummary();
      scrollLiveLogToLatest();
    }
  }
}

function clearLog() {
  logCaption.textContent = defaultLogCaption;
  elements.eventLog.replaceChildren();
  selectLiveLogFilter("all");
  updateLiveLogSummary();
}

function setLiveLogActivity(label, state = "idle") {
  elements.liveLogActivity.dataset.state = state;
  elements.liveLogActivity.querySelector("span").textContent = label;
}

function formatLiveLogTime(value) {
  const date = new Date(value || Date.now());
  if (Number.isNaN(date.getTime())) return "--:--:--";
  return liveLogClock.format(date);
}

function liveLogToneMeta(tone) {
  return {
    success: { icon: "✓", label: "完成", kind: "success" },
    error: { icon: "!", label: "异常", kind: "failed" },
    info: { icon: "↗", label: "进度", kind: "process" },
    neutral: { icon: "·", label: "处理", kind: "process" },
  }[tone] || { icon: "·", label: "记录", kind: "process" };
}

function showEmptyLog(title, detail, icon = "↗") {
  const empty = document.createElement("div");
  empty.className = "empty-log";
  const marker = document.createElement("span");
  marker.className = "empty-log-icon";
  marker.setAttribute("aria-hidden", "true");
  marker.textContent = icon;
  const heading = document.createElement("strong");
  heading.textContent = title;
  const copy = document.createElement("span");
  copy.textContent = detail;
  empty.append(marker, heading, copy);
  elements.eventLog.replaceChildren(empty);
}

function selectLiveLogFilter(filter) {
  activeLogFilter = ["all", "success", "failed", "process"].includes(filter)
    ? filter
    : "all";
  elements.logFilterButtons.forEach((button) => {
    const selected = button.dataset.logFilter === activeLogFilter;
    button.classList.toggle("is-active", selected);
    button.setAttribute("aria-pressed", String(selected));
  });
  applyLiveLogFilter();
  scrollLiveLogToLatest();
}

function applyLiveLogFilter() {
  const entries = Array.from(elements.eventLog.querySelectorAll("[data-log-kind]"));
  let visibleCount = 0;
  entries.forEach((entry) => {
    const visible = activeLogFilter === "all" || entry.dataset.logKind === activeLogFilter;
    entry.hidden = !visible;
    if (visible) visibleCount += 1;
  });

  elements.eventLog.querySelector(".filtered-log-empty")?.remove();
  if (entries.length > 0 && visibleCount === 0) {
    const empty = document.createElement("div");
    empty.className = "filtered-log-empty";
    empty.textContent = "当前筛选条件下暂无记录。";
    elements.eventLog.append(empty);
  }
}

function updateLiveLogSummary() {
  const counts = { all: 0, success: 0, failed: 0, process: 0 };
  elements.eventLog.querySelectorAll("[data-log-kind]").forEach((entry) => {
    counts.all += 1;
    if (Object.hasOwn(counts, entry.dataset.logKind)) {
      counts[entry.dataset.logKind] += 1;
    }
  });
  elements.logCountAll.textContent = String(counts.all);
  elements.logCountSuccess.textContent = String(counts.success);
  elements.logCountFailed.textContent = String(counts.failed);
  elements.logCountProcess.textContent = String(counts.process);
  applyLiveLogFilter();
}

function scrollLiveLogToLatest() {
  if (!elements.logAutoFollow.checked) return;
  elements.eventLog.scrollTop = elements.eventLog.scrollHeight;
}

function appendLog(message, tone = "neutral", metadata = {}) {
  if (!message) return;
  const toneMeta = liveLogToneMeta(tone);
  const entry = document.createElement("article");
  entry.className = `log-entry ${tone}`;
  entry.dataset.logKind = metadata.kind || toneMeta.kind;
  if (metadata.sequence) entry.dataset.sequence = String(metadata.sequence);

  const marker = document.createElement("span");
  marker.className = "log-entry-marker";
  marker.setAttribute("aria-hidden", "true");
  marker.textContent = toneMeta.icon;

  const body = document.createElement("span");
  body.className = "log-entry-body";
  const header = document.createElement("span");
  header.className = "log-entry-header";
  const label = document.createElement("strong");
  label.textContent = metadata.label || toneMeta.label;
  const timestamp = metadata.timestamp || new Date().toISOString();
  const time = document.createElement("time");
  time.dateTime = timestamp;
  time.textContent = formatLiveLogTime(timestamp);
  header.append(label, time);

  const text = document.createElement("span");
  text.className = "log-entry-message";
  text.textContent = message;
  body.append(header, text);
  entry.append(marker, body);
  insertLiveRow(entry);
}

function toast(message, tone = "neutral") {
  if (!message) return;
  if (toastTimer) window.clearTimeout(toastTimer);
  const region = WorkspaceLayout.toolsOpen ? WorkspaceLayout.toolFeedback : elements.toastRegion;
  const item = document.createElement("div");
  item.returnFocus = region.contains(document.activeElement)
    ? region.firstElementChild?.returnFocus : document.activeElement;
  item.className = `toast ${tone}`;
  const text = document.createElement("span");
  text.textContent = message;
  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast-close";
  close.textContent = "×";
  close.setAttribute("aria-label", "关闭提示");
  item.append(text, close);
  (region === elements.toastRegion ? WorkspaceLayout.toolFeedback : elements.toastRegion).replaceChildren();
  region.replaceChildren(item);
  const dismiss = () => {
    if (!item.isConnected) return;
    const restoreFocus = item.contains(document.activeElement);
    item.remove();
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = null;
    if (restoreFocus && item.returnFocus?.isConnected) item.returnFocus.focus({ preventScroll: true });
  };
  const pause = () => { if (toastTimer) window.clearTimeout(toastTimer); toastTimer = null; };
  const resume = () => {
    if (!item.isConnected) return;
    pause();
    if (item.matches(":hover") || item.contains(document.activeElement)) return;
    toastTimer = window.setTimeout(dismiss, tone === "error" ? 9000 : 4200);
  };
  close.addEventListener("click", dismiss);
  item.addEventListener("mouseenter", pause);
  item.addEventListener("mouseleave", resume);
  item.addEventListener("focusin", pause);
  item.addEventListener("focusout", () => window.queueMicrotask(resume));
  item.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.preventDefault(); dismiss(); } });
  resume();
}

function setSaveState(element, label, state) {
  element.textContent = label;
  element.dataset.state = state;
}

function resetSummary() {
  elements.summaryTotal.textContent = "0";
  elements.summarySuccess.textContent = "0";
  elements.summaryFailed.textContent = "0";
}

function formatBytes(value) {
  const size = Number(value) || 0;
  if (size < 1024) return `${size} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let display = size / 1024;
  let unitIndex = 0;
  while (display >= 1024 && unitIndex < units.length - 1) {
    display /= 1024;
    unitIndex += 1;
  }
  return `${display >= 10 ? display.toFixed(1) : display.toFixed(2)} ${units[unitIndex]}`;
}

function formatTimestamp(value) {
  const date = new Date(value || "");
  if (Number.isNaN(date.getTime())) return "时间未知";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function getPathBasename(value) {
  const normalized = String(value || "").replace(/[\\/]+$/, "");
  const parts = normalized.split(/[\\/]/);
  return parts[parts.length - 1] || normalized || "未知文件";
}

async function copyText(value, successMessage = "已复制") {
  const text = String(value || "");
  if (!text) return false;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const temporary = document.createElement("textarea");
    temporary.value = text;
    temporary.className = "sr-only";
    document.body.append(temporary);
    temporary.select();
    const copied = document.execCommand("copy");
    temporary.remove();
    if (!copied) throw new Error("浏览器拒绝访问剪贴板");
  }
  toast(successMessage);
  return true;
}

async function openDirectory(path) {
  if (!path) return;
  return NasIntegration.showDirectory(path);
}

function parentDirectory(path) {
  const value = String(path || "").replace(/[\\/]+$/, "");
  const index = Math.max(value.lastIndexOf("\\"), value.lastIndexOf("/"));
  return index > 0 ? value.slice(0, index) : "";
}

function resultStatusMeta(status) {
  return {
    success: { label: "解压成功", icon: "✓", tone: "success" },
    failed: { label: "解压失败", icon: "!", tone: "failed" },
    cancelled: { label: "已取消", icon: "·", tone: "cancelled" },
  }[status] || { label: "状态未知", icon: "?", tone: "unknown" };
}

function createResultMeta(text, tone = "") {
  const item = document.createElement("span");
  item.className = tone ? `result-meta-chip ${tone}` : "result-meta-chip";
  item.textContent = text;
  return item;
}

function createResultPath(labelText, value) {
  const row = document.createElement("div");
  row.className = "result-path-row";
  const label = document.createElement("small");
  label.textContent = labelText;
  const path = document.createElement("code");
  path.textContent = value || "未提供";
  path.title = value || "";
  row.append(label, path);
  return row;
}

function createArchiveResultCard(result, position = 0, total = 0, context = "live") {
  const archivePath = result.archive_path || result.archive || "";
  const status = resultStatusMeta(result.status);
  const card = document.createElement("article");
  card.className = `archive-result-card is-${context}`;
  card.dataset.state = status.tone;
  if (context === "live") {
    card.dataset.logKind = status.tone === "success" ? "success" : "failed";
  }

  const header = document.createElement("div");
  header.className = "archive-result-header";
  const marker = document.createElement("span");
  marker.className = "archive-result-marker";
  marker.textContent = status.icon;
  marker.setAttribute("aria-hidden", "true");

  const title = document.createElement("span");
  title.className = "archive-result-title";
  const name = document.createElement("strong");
  name.textContent = getPathBasename(archivePath);
  name.title = archivePath;
  const statusLabel = document.createElement("span");
  statusLabel.className = "archive-result-status";
  statusLabel.textContent = status.label;
  title.append(name, statusLabel);
  header.append(marker, title);

  const meta = document.createElement("div");
  meta.className = "archive-result-meta";
  if (result.status === "failed" && result.failure_reason?.label) meta.append(createResultMeta(result.failure_reason.label, "warning"));
  if (position > 0) {
    meta.append(createResultMeta(total > 0 ? `第 ${position} / ${total} 个` : `第 ${position} 个`));
  }
  meta.append(createResultMeta(`尝试 ${Number(result.attempts) || 0} 次`));
  if (Number(result.deleted_count) > 0) {
    meta.append(createResultMeta(`已删除 ${Number(result.deleted_count)} 个源包`, "deleted"));
  }
  if (result.completed_at) {
    meta.append(createResultMeta(formatTimestamp(result.completed_at)));
  }
  if (result.execution_host) meta.append(createResultMeta(`远端 · ${result.execution_host}`));

  card.append(header, createResultPath("压缩包", archivePath), meta);
  if (result.output_directory) {
    card.append(createResultPath("输出目录", result.output_directory));
  }
  if (result.message) {
    const message = document.createElement("p");
    message.className = "archive-result-message";
    message.textContent = result.message;
    card.append(message);
  }
  const actions = document.createElement("div");
  actions.className = "archive-result-actions";
  if (archivePath) {
    const copyButton = document.createElement("button");
    copyButton.type = "button";
    copyButton.textContent = "复制路径";
    copyButton.addEventListener("click", () => {
      copyText(archivePath, "压缩包路径已复制").catch((error) => toast(error.message, "error"));
    });
    actions.append(copyButton);
  }
  if (result.output_directory) {
    const openButton = document.createElement("button");
    openButton.type = "button";
    openButton.textContent = result.execution_host ? "查看远端目录" : "打开输出目录";
    openButton.addEventListener("click", () => {
      if (result.execution_host) window.RemoteExtraction?.showOutput(result.execution_host, result.output_directory).catch((error) => toast(error.message, "error"));
      else openDirectory(result.output_directory);
    });
    actions.append(openButton);
    if (result.execution_host) {
      const copyOutput = document.createElement("button");
      copyOutput.type = "button";
      copyOutput.textContent = "复制输出目录";
      copyOutput.addEventListener("click", () => copyText(result.output_directory, "远端输出路径已复制").catch((error) => toast(error.message, "error")));
      actions.append(copyOutput);
    }
  }
  if (result.status === "failed" && result.message) {
    const copyErrorButton = document.createElement("button");
    copyErrorButton.type = "button";
    copyErrorButton.textContent = "复制失败信息";
    copyErrorButton.addEventListener("click", () => {
      copyText(`${archivePath}\n${result.message}`, "失败信息已复制")
        .catch((error) => toast(error.message, "error"));
    });
    actions.append(copyErrorButton);
  }
  if (actions.childElementCount) card.append(actions);
  return card;
}

function appendArchiveResult(result, position, total) {
  insertLiveRow(createArchiveResultCard(result, position, total, "live"));
}

function runStatusMeta(run) {
  if (run.status === "running" || run.status === "preparing") {
    return { label: "正在运行", tone: "running", icon: "↻" };
  }
  if (run.status === "cancelled") {
    return { label: "任务已取消", tone: "cancelled", icon: "·" };
  }
  if (run.status === "interrupted") {
    return { label: "异常中断", tone: "failed", icon: "!" };
  }
  if (run.status === "error") {
    return { label: "任务失败", tone: "failed", icon: "!" };
  }
  if (Number(run.total) === 0) {
    return { label: "未发现压缩包", tone: "empty", icon: "0" };
  }
  if (Number(run.failed) > 0) {
    return { label: "完成但有失败", tone: "partial", icon: "!" };
  }
  return { label: "全部成功", tone: "success", icon: "✓" };
}

function createHistoryEmpty(titleText, detailText) {
  const empty = document.createElement("div");
  empty.className = "history-empty";
  const title = document.createElement("strong");
  title.textContent = titleText;
  const detail = document.createElement("span");
  detail.textContent = detailText;
  empty.append(title, detail);
  return empty;
}

function createRunMetric(labelText, value, tone = "") {
  const metric = document.createElement("span");
  metric.className = tone ? `history-run-metric ${tone}` : "history-run-metric";
  const label = document.createElement("small");
  label.textContent = labelText;
  const count = document.createElement("strong");
  count.textContent = String(Number(value) || 0);
  metric.append(label, count);
  return metric;
}

function appendHistoryResultGroup(container, titleText, results, tone) {
  if (!results.length) return;
  const group = document.createElement("section");
  group.className = "history-result-group";
  group.dataset.state = tone;
  const heading = document.createElement("h5");
  heading.textContent = `${titleText} ${results.length}`;
  group.append(heading);
  results.forEach((result) => {
    group.append(
      createArchiveResultCard(result, result.position, 0, "history"),
    );
  });
  container.append(group);
}

function historyDateValue(value) {
  const date = new Date(value || "");
  if (Number.isNaN(date.getTime())) return "";
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function historyRunMatches(run) {
  const query = normalizeSearchText(elements.historySearch.value);
  const statusFilter = elements.historyStatusFilter.value;
  const dateFilter = elements.historyDateFilter.value;
  const results = Array.isArray(run.results) ? run.results : [];
  const searchable = normalizeSearchText([
    ...(Array.isArray(run.target_paths) ? run.target_paths : []),
    run.error || "",
    ...(Array.isArray(run.scan_warnings) ? run.scan_warnings : []),
    ...results.flatMap((item) => [
      item.archive_path || "",
      item.output_directory || "",
      item.message || "",
    ]),
  ].join(" "));
  if (query && !searchable.includes(query)) return false;
  if (dateFilter && historyDateValue(run.started_at) < dateFilter) return false;
  if (statusFilter === "success") {
    return run.status === "completed" && Number(run.failed) === 0;
  }
  if (statusFilter === "failed") {
    return Number(run.failed) > 0 || ["error", "interrupted"].includes(run.status);
  }
  if (statusFilter === "cancelled") {
    return ["cancelled", "interrupted"].includes(run.status);
  }
  if (statusFilter === "running") {
    return ["running", "preparing"].includes(run.status);
  }
  return true;
}

async function retryFailedRun(run) {
  try {
    if (passwordBookAddRequest) await passwordBookAddRequest;
    if (!extractionRunning) await saveConfiguration(false);
    const result = await api("/api/queue/retry", { method: "POST", body: JSON.stringify({ run_id: run.run_id }) });
    switchFeature("extract");
    WorkspaceLayout.reveal(document.getElementById("queue-title"));
    await window.loadQueueOverview?.();
    toast(result.message);
  } catch (error) { toast(error.message, "error"); }
}

function renderExtractionHistory(data) {
  extractionHistoryData = data;
  const allRuns = Array.isArray(data.runs) ? data.runs : [];
  const runs = allRuns.filter(historyRunMatches);
  const totalRuns = Number(data.run_count) || allRuns.length;
  elements.historyCount.textContent = totalRuns > allRuns.length
    ? `最近 ${allRuns.length} / ${totalRuns} 次`
    : `${totalRuns} 次任务`;
  elements.historyFilterState.textContent = `显示 ${runs.length} / ${allRuns.length}`;
  elements.extractionHistoryList.replaceChildren();
  if (!runs.length) {
    elements.extractionHistoryList.append(
      createHistoryEmpty(
        allRuns.length ? "没有匹配的历史记录" : "暂无解压历史",
        allRuns.length
          ? "可以清空搜索条件或切换任务状态。"
          : "开始任务后，每个压缩包的最终状态都会保存在这里。",
      ),
    );
    return;
  }

  const fragment = document.createDocumentFragment();
  runs.forEach((run, index) => {
    const status = runStatusMeta(run);
    const card = document.createElement("details");
    card.className = "history-run-card";
    card.dataset.state = status.tone;
    card.open = index === 0 && (
      Number(run.failed) > 0 || Number(run.total) <= 12
    );

    const summary = document.createElement("summary");
    summary.className = "history-run-summary";
    const marker = document.createElement("span");
    marker.className = "history-run-marker";
    marker.textContent = status.icon;
    marker.setAttribute("aria-hidden", "true");
    const copy = document.createElement("span");
    copy.className = "history-run-copy";
    const title = document.createElement("strong");
    title.textContent = run.execution_host ? `${status.label} · 远端 ${run.execution_host}` : status.label;
    const time = document.createElement("small");
    time.textContent = formatTimestamp(run.started_at);
    copy.append(title, time);
    const metrics = document.createElement("span");
    metrics.className = "history-run-metrics";
    metrics.append(
      createRunMetric("成功", run.succeeded, "success"),
      createRunMetric("失败", run.failed, "failed"),
      createRunMetric("总计", run.total),
    );
    summary.append(marker, copy, metrics);

    const body = document.createElement("div");
    body.className = "history-run-body";
    const targets = Array.isArray(run.target_paths) ? run.target_paths : [];
    if (targets.length) {
      const targetBlock = document.createElement("div");
      targetBlock.className = "history-run-targets";
      const targetLabel = document.createElement("small");
      targetLabel.textContent = `扫描位置 ${targets.length} 个`;
      targetBlock.append(targetLabel);
      targets.forEach((target) => {
        const path = document.createElement("code");
        path.textContent = target;
        path.title = target;
        targetBlock.append(path);
      });
      body.append(targetBlock);
    }

    if (run.error) {
      const error = document.createElement("p");
      error.className = "history-run-error";
      error.textContent = run.error;
      body.append(error);
    }
    const warnings = Array.isArray(run.scan_warnings) ? run.scan_warnings : [];
    warnings.forEach((warning) => {
      const item = document.createElement("p");
      item.className = "history-run-warning";
      item.textContent = `扫描警告：${warning}`;
      body.append(item);
    });

    const results = Array.isArray(run.results) ? run.results : [];
    const failedResults = results.filter((item) => item.status === "failed");
    if (failedResults.length || run.error) {
      const tools = document.createElement("div");
      tools.className = "history-run-tools";
      if (failedResults.length) {
        const retryButton = document.createElement("button");
        retryButton.type = "button";
        retryButton.textContent = "仅重试失败压缩包";
        retryButton.addEventListener("click", () => {
          if (run.execution_host) RemoteExtraction.retry(run).catch((error) => toast(error.message, "error"));
          else retryFailedRun(run);
        });
        tools.append(retryButton);
      }
      const errorText = [
        run.error || "",
        ...failedResults.map((item) => `${item.archive_path}\n${item.message || "解压失败"}`),
      ].filter(Boolean).join("\n\n");
      if (errorText) {
        const copyButton = document.createElement("button");
        copyButton.type = "button";
        copyButton.textContent = "复制本次失败信息";
        copyButton.addEventListener("click", () => {
          copyText(errorText, "本次失败信息已复制")
            .catch((error) => toast(error.message, "error"));
        });
        tools.append(copyButton);
      }
      body.append(tools);
    }
    if (!results.length) {
      body.append(
        createHistoryEmpty(
          run.status === "running" ? "任务正在扫描" : "没有压缩包明细",
          run.status === "running"
            ? "发现并处理压缩包后，文件结果会自动出现。"
            : "本次任务没有生成可记录的压缩包结果。",
        ),
      );
    } else {
      const resultList = document.createElement("div");
      resultList.className = "history-result-list";
      appendHistoryResultGroup(
        resultList,
        "失败文件",
        results.filter((item) => item.status === "failed"),
        "failed",
      );
      appendHistoryResultGroup(
        resultList,
        "成功文件",
        results.filter((item) => item.status === "success"),
        "success",
      );
      appendHistoryResultGroup(
        resultList,
        "取消文件",
        results.filter((item) => item.status === "cancelled"),
        "cancelled",
      );
      body.append(resultList);
    }
    if (run.results_truncated) {
      const note = document.createElement("p");
      note.className = "history-truncated-note";
      note.textContent = `本次任务共记录 ${run.result_count} 个文件，界面仅显示前 ${data.max_results_per_run} 个；数据库保留完整记录。`;
      body.append(note);
    }

    card.append(summary, body);
    fragment.append(card);
  });
  elements.extractionHistoryList.append(fragment);
}

function formatHash(value) {
  const hash = String(value || "");
  if (!hash) return "SHA-256 未知";
  if (hash.length <= 28) return `SHA-256 ${hash}`;
  return `SHA-256 ${hash.slice(0, 16)}…${hash.slice(-8)}`;
}

function createMetaChip(text, className = "") {
  const chip = document.createElement("span");
  chip.className = className ? `library-meta-chip ${className}` : "library-meta-chip";
  chip.textContent = text;
  return chip;
}

function renderLibraryEmpty(container, titleText, detailText, kind = "default") {
  container.replaceChildren();
  const empty = document.createElement("div");
  empty.className = "library-empty";
  empty.dataset.kind = kind;
  const title = document.createElement("strong");
  title.textContent = titleText;
  const detail = document.createElement("span");
  detail.textContent = detailText;
  empty.append(title, detail);
  container.append(empty);
}

function renderJunkSignatures(signatures) {
  elements.junkSignatureList.replaceChildren();
  if (!signatures.length) {
    renderLibraryEmpty(
      elements.junkSignatureList,
      "样本库还是空的",
      "上传一个确认无用的文件后，相同内容即使改名也能被识别。",
      "samples",
    );
    return;
  }

  const fragment = document.createDocumentFragment();
  signatures.forEach((signature) => {
    const row = document.createElement("div");
    row.className = "signature-item";

    const rawExtension = String(signature.extension || "").replace(/^\./, "");
    const typeBadge = document.createElement("span");
    typeBadge.className = "signature-type";
    typeBadge.dataset.kind = rawExtension ? "extension" : "extensionless";
    typeBadge.textContent = rawExtension ? rawExtension.slice(0, 4).toUpperCase() : "无";
    typeBadge.title = rawExtension ? `${rawExtension} 文件` : "无后缀文件";

    const copy = document.createElement("div");
    copy.className = "signature-copy";
    const titleRow = document.createElement("div");
    titleRow.className = "signature-title-row";
    const name = document.createElement("strong");
    name.textContent = signature.sample_name || "未命名样本";
    name.title = signature.sample_name || "";

    const removeButton = document.createElement("button");
    removeButton.className = "signature-remove";
    removeButton.type = "button";
    removeButton.title = "从样本库移除这条特征";
    removeButton.setAttribute(
      "aria-label",
      `移除“${signature.sample_name || "该样本"}”的垃圾特征`,
    );
    const removeIcon = document.createElement("span");
    removeIcon.setAttribute("aria-hidden", "true");
    removeIcon.textContent = "×";
    removeButton.append(removeIcon, " 移除");
    removeButton.addEventListener("click", () => {
      removeJunkSignature(
        signature.id,
        signature.sample_name || "该样本",
        removeButton,
      );
    });
    titleRow.append(name, removeButton);

    const meta = document.createElement("div");
    meta.className = "signature-meta";
    meta.append(
      createMetaChip(formatBytes(signature.file_size)),
      createMetaChip(signature.extension || "无后缀"),
      createMetaChip(`学习 ${Number(signature.upload_count) || 1} 次`),
      createMetaChip(`命中 ${Number(signature.match_count) || 0} 次`, "is-success"),
    );

    const hash = document.createElement("code");
    hash.className = "signature-hash";
    hash.textContent = formatHash(signature.sha256);
    hash.title = String(signature.sha256 || "");
    copy.append(titleRow, meta, hash);

    row.append(typeBadge, copy);
    fragment.append(row);
  });
  elements.junkSignatureList.append(fragment);
}

function applyJunkSignatureFilter() {
  const query = normalizeSearchText(elements.junkSignatureSearch.value);
  const visible = junkSignaturesData.filter((signature) => {
    if (!query) return true;
    return [signature.sample_name, signature.extension, signature.sha256]
      .some((value) => normalizeSearchText(value).includes(query));
  });
  renderJunkSignatures(visible);
  elements.junkSignatureListCount.textContent = query
    ? `显示 ${visible.length} / ${junkSignaturesData.length}`
    : `${junkSignaturesData.length} 条`;
}

function renderJunkLogs(logs) {
  elements.junkLogList.replaceChildren();
  if (!logs.length) {
    renderLibraryEmpty(
      elements.junkLogList,
      "暂无清理记录",
      "从扫描结果执行清理后，日志会显示在这里。",
      "logs",
    );
    return;
  }

  const fragment = document.createDocumentFragment();
  logs.forEach((log) => {
    const row = document.createElement("div");
    row.className = "junk-log-item";
    row.dataset.state = log.status || "pending";

    const header = document.createElement("div");
    header.className = "junk-log-header";
    const source = document.createElement("strong");
    source.textContent = getPathBasename(log.source_path);
    source.title = log.source_path || "";
    const successStatus = {
      moved: "移动成功",
      duplicate_deleted: "重复项已删除",
      renamed: "同名项目已改名",
      directory_removed: "空目录已删除",
      legacy_overwritten: "旧版记录：曾覆盖同名项目",
    }[log.action] || (log.overwritten ? "旧版记录：曾覆盖同名项目" : "移动成功");
    const statusText = {
      success: successStatus,
      failed: "清理失败",
      pending: "操作中断或尚未完成",
    }[log.status] || "状态未知";
    const status = document.createElement("span");
    status.className = "junk-log-status";
    status.dataset.state = log.status || "pending";
    status.textContent = statusText;
    header.append(source, status);

    const meta = document.createElement("div");
    meta.className = "junk-log-meta";
    meta.append(
      createMetaChip(formatBytes(log.file_size)),
      createMetaChip(formatTimestamp(log.completed_at || log.created_at)),
      createMetaChip(`匹配 ${log.matched_rule || "未知规则"}`),
    );

    const route = document.createElement("div");
    route.className = "junk-log-route";
    const createPath = (labelText, pathValue) => {
      const path = document.createElement("span");
      path.className = "junk-log-path";
      const label = document.createElement("small");
      label.textContent = labelText;
      const code = document.createElement("code");
      code.textContent = pathValue || "未知路径";
      code.title = pathValue || "";
      path.append(label, code);
      return path;
    };
    const arrow = document.createElement("span");
    arrow.className = "junk-log-arrow";
    arrow.setAttribute("aria-hidden", "true");
    arrow.textContent = "→";
    if (log.action === "directory_removed") {
      const removed = document.createElement("span");
      removed.className = "junk-log-path";
      const label = document.createElement("small");
      label.textContent = "结果";
      const code = document.createElement("code");
      code.textContent = "空目录已删除（清理后为空）";
      removed.append(label, code);
      route.append(createPath("目录", log.source_path), arrow, removed);
    } else {
      route.append(
        createPath("来源", log.source_path),
        arrow,
        createPath("目标", log.destination_path),
      );
    }

    row.append(header, meta, route);
    if (log.message) {
      const message = document.createElement("p");
      message.className = "junk-log-message";
      message.textContent = log.message;
      row.append(message);
    }
    fragment.append(row);
  });
  elements.junkLogList.append(fragment);
}

function updateQuarantineIndicators(pathValue) {
  const configured = Boolean(String(pathValue || "").trim());
  const stateText = configured ? "已设置" : "待设置";
  elements.junkOverviewQuarantine.textContent = stateText;
  elements.junkOverviewQuarantine.dataset.state = configured ? "ready" : "empty";
  elements.junkQuarantineState.textContent = configured ? "已保存" : "未设置";
  elements.junkQuarantineState.dataset.state = configured ? "ready" : "empty";
}

function fillJunkLibrary(data, preserveDirectory = false) {
  cleanupQuarantineDirectory = data.quarantine_directory || cleanupQuarantineDirectory;
  if (!preserveDirectory) {
    elements.cleanupQuarantinePath.value = cleanupQuarantineDirectory;
  }
  maxJunkSampleBytes = Number(data.max_sample_bytes) || maxJunkSampleBytes;
  maxJunkSampleFiles = Number(data.max_sample_files) || maxJunkSampleFiles;
  const signatures = Array.isArray(data.signatures) ? data.signatures : [];
  const logs = Array.isArray(data.logs) ? data.logs : [];
  const signatureCount = Number(data.signature_count) || signatures.length;
  const matchCount = signatures.reduce(
    (total, signature) => total + (Number(signature.match_count) || 0),
    0,
  );
  elements.cleanupLibraryCount.textContent = `${signatureCount} 条特征`;
  elements.junkOverviewSignatures.textContent = String(signatureCount);
  elements.junkOverviewMatches.textContent = String(matchCount);
  elements.junkOverviewLogs.textContent = String(logs.length);
  elements.librarySampleTabCount.textContent = String(signatureCount);
  document.getElementById("library-log-tab-count").textContent = String(logs.length);
  junkSignaturesData = signatures;
  updateQuarantineIndicators(cleanupQuarantineDirectory);
  applyJunkSignatureFilter();
  renderJunkLogs(logs);
}

function normalizeSearchText(value) {
  return String(value || "").trim().toLocaleLowerCase();
}

function isVisibleRow(checkbox) {
  const row = checkbox.closest(".monitor-candidate-item, .quarantine-item");
  return Boolean(row && !row.hidden);
}

function selectedMonitorIds() {
  return Array.from(
    elements.monitorCandidateList.querySelectorAll(".monitor-candidate-checkbox:checked"),
  )
    .filter(isVisibleRow)
    .map((checkbox) => Number(checkbox.value));
}

function updateMonitorSelection() {
  const checkboxes = Array.from(
    elements.monitorCandidateList.querySelectorAll(".monitor-candidate-checkbox:not(:disabled)"),
  ).filter(isVisibleRow);
  const selected = checkboxes.filter((checkbox) => checkbox.checked);
  elements.monitorSelectAll.checked = checkboxes.length > 0 && selected.length === checkboxes.length;
  elements.monitorSelectAll.indeterminate = selected.length > 0 && selected.length < checkboxes.length;
  elements.monitorSelectAll.disabled = monitorBusy || checkboxes.length === 0;
  elements.processMonitorButton.disabled = monitorBusy || extractionRunning || selected.length === 0;
  elements.ignoreMonitorButton.disabled = monitorBusy || selected.length === 0;
}

function applyMonitorFilters() {
  const search = normalizeSearchText(elements.monitorSearch.value);
  const stateFilter = elements.monitorStatusFilter.value;
  const rows = Array.from(
    elements.monitorCandidateList.querySelectorAll(".monitor-candidate-item"),
  );
  let visibleCount = 0;
  rows.forEach((row) => {
    const matchesSearch = !search || row.dataset.searchText.includes(search);
    let matchesState = stateFilter === "all";
    if (stateFilter === "actionable") {
      matchesState = row.dataset.actionable === "true";
    } else if (stateFilter === "inactive") {
      matchesState = ["ignored", "missing", "inactive"].includes(row.dataset.state);
    } else if (stateFilter !== "all") {
      matchesState = row.dataset.state === stateFilter;
    }
    row.hidden = !(matchesSearch && matchesState);
    if (row.hidden) {
      const checkbox = row.querySelector(".monitor-candidate-checkbox");
      if (checkbox) checkbox.checked = false;
    } else {
      visibleCount += 1;
    }
  });
  const empty = elements.monitorCandidateList.querySelector("#monitor-filter-empty");
  if (empty) empty.hidden = visibleCount > 0;
  elements.monitorFilterState.textContent = `显示 ${visibleCount} / ${rows.length}`;
  updateMonitorSelection();
}

function renderMonitorCandidates(candidates) {
  elements.monitorCandidateList.replaceChildren();
  if (!candidates.length) {
    const empty = document.createElement("div");
    empty.className = "monitor-empty";
    const title = document.createElement("strong");
    title.textContent = "暂无新压缩包";
    const detail = document.createElement("span");
    detail.textContent = "启用监控后，新发现和发生变化的压缩包会显示在这里。";
    empty.append(title, detail);
    elements.monitorCandidateList.append(empty);
    elements.monitorFilterState.textContent = "显示 0 / 0";
    updateMonitorSelection();
    return;
  }

  const stateLabels = {
    observing: "等待稳定",
    pending: "待处理",
    queued: "已提交",
    ignored: "已忽略",
    missing: "已移除",
    inactive: "已停用",
  };
  const fragment = document.createDocumentFragment();
  candidates.forEach((candidate) => {
    const row = document.createElement("label");
    row.className = "monitor-candidate-item";
    row.dataset.state = candidate.state || "observing";
    row.dataset.actionable = String(Boolean(candidate.actionable));
    row.dataset.searchText = normalizeSearchText(
      `${candidate.archive_path || ""} ${candidate.message || ""}`,
    );
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "monitor-candidate-checkbox";
    checkbox.value = String(candidate.id);
    checkbox.disabled = !candidate.actionable;
    checkbox.addEventListener("change", updateMonitorSelection);

    const copy = document.createElement("span");
    copy.className = "monitor-candidate-copy";
    const title = document.createElement("span");
    title.className = "monitor-candidate-title";
    const name = document.createElement("strong");
    name.textContent = getPathBasename(candidate.archive_path) || "未命名压缩包";
    name.title = candidate.archive_path || "";
    const status = document.createElement("span");
    status.className = "monitor-status-badge";
    status.dataset.state = candidate.state || "observing";
    status.textContent = stateLabels[candidate.state] || "状态未知";
    title.append(name, status);

    const path = document.createElement("code");
    path.textContent = candidate.archive_path || "未知路径";
    path.title = candidate.archive_path || "";
    const meta = document.createElement("span");
    meta.className = "monitor-candidate-meta";
    const detected = document.createElement("span");
    detected.textContent = `发现 ${formatTimestamp(candidate.detected_at)}`;
    const message = document.createElement("span");
    message.textContent = candidate.message || "等待下一次检查";
    meta.append(detected, message);
    if (candidate.task_id) {
      const task = document.createElement("span");
      task.textContent = `任务 ${String(candidate.task_id).slice(0, 8)}`;
      meta.append(task);
    }
    copy.append(title, path, meta);

    const size = document.createElement("span");
    size.className = "monitor-candidate-size";
    size.textContent = formatBytes(candidate.file_size);
    row.append(checkbox, copy, size);
    fragment.append(row);
  });
  elements.monitorCandidateList.append(fragment);
  const filterEmpty = document.createElement("div");
  filterEmpty.id = "monitor-filter-empty";
  filterEmpty.className = "list-filter-empty";
  filterEmpty.textContent = "没有符合当前搜索或状态筛选的记录";
  filterEmpty.hidden = true;
  elements.monitorCandidateList.append(filterEmpty);
  applyMonitorFilters();
}

function renderMonitorEvents(events) {
  elements.monitorEventList.replaceChildren();
  elements.monitorEventCount.textContent = String(events.length);
  if (!events.length) {
    const empty = document.createElement("div");
    empty.className = "monitor-event-empty";
    empty.textContent = "暂无监控事件";
    elements.monitorEventList.append(empty);
    return;
  }
  const labels = {
    detected: "发现",
    changed: "变化",
    ready: "稳定",
    queued: "提交",
    ignored: "忽略",
    deferred: "暂缓",
    error: "异常",
  };
  const fragment = document.createDocumentFragment();
  events.forEach((event) => {
    const row = document.createElement("div");
    row.className = "monitor-event-item";
    const kind = document.createElement("b");
    kind.textContent = labels[event.event_type] || "记录";
    const message = document.createElement("span");
    const fileName = event.archive_path && event.archive_path !== "."
      ? `${getPathBasename(event.archive_path)} · `
      : "";
    message.textContent = `${fileName}${event.message || ""}`;
    message.title = event.archive_path || "";
    const time = document.createElement("time");
    time.textContent = formatTimestamp(event.created_at);
    row.append(kind, message, time);
    fragment.append(row);
  });
  elements.monitorEventList.append(fragment);
}

function fillFolderMonitor(data, preserveControls = false) {
  if (!preserveControls) {
    elements.monitorEnabled.checked = Boolean(data.enabled);
    elements.monitorAutoExtract.checked = Boolean(data.auto_extract);
    elements.monitorInterval.value = String(Number(data.interval_seconds) || 30);
  }
  const enabled = Boolean(data.enabled);
  const hasError = Boolean(data.last_error);
  elements.monitorState.textContent = hasError
    ? "最近检查有警告"
    : enabled ? "监控运行中" : "监控未开启";
  elements.monitorState.dataset.state = hasError ? "error" : enabled ? "success" : "idle";
  const monitorEntry = document.getElementById("monitor-entry-state");
  monitorEntry.hidden = !enabled && !hasError;
  monitorEntry.textContent = hasError ? "有警告" : "已开启";
  monitorEntry.dataset.state = hasError ? "error" : "success";
  elements.monitorTargetCount.textContent = String(Number(data.target_count) || 0);
  elements.monitorObservingCount.textContent = String(Number(data.observing_count) || 0);
  elements.monitorPendingCount.textContent = String(Number(data.pending_count) || 0);
  elements.monitorQueuedCount.textContent = String(Number(data.queued_count) || 0);
  elements.monitorLastScan.textContent = data.last_scan_at
    ? formatTimestamp(data.last_scan_at)
    : "尚未检查";
  elements.monitorLastScan.title = data.last_error || "";
  elements.monitorDatabase.textContent = `${data.database_file || "folder_monitor.sqlite3"} · 稳定等待 ${Number(data.stable_seconds) || 10} 秒`;
  monitorCandidates = Array.isArray(data.candidates) ? data.candidates : [];
  renderMonitorCandidates(monitorCandidates);
  renderMonitorEvents(Array.isArray(data.events) ? data.events : []);
  scheduleMonitorPoll(enabled);
}

function scheduleMonitorPoll(enabled) {
  if (monitorPollTimer !== null) window.clearTimeout(monitorPollTimer);
  monitorPollTimer = window.setTimeout(async () => {
    monitorPollTimer = null;
    if (monitorBusy) {
      scheduleMonitorPoll(enabled);
      return;
    }
    try {
      await loadFolderMonitor(true);
    } catch {
      scheduleMonitorPoll(enabled);
    }
  }, enabled ? 10000 : 30000);
}

function selectedQuarantineIds(restorableOnly = false) {
  return Array.from(
    elements.quarantineItemList.querySelectorAll(".quarantine-item-checkbox:checked"),
  )
    .filter(isVisibleRow)
    .filter((checkbox) => !restorableOnly || checkbox.dataset.restorable === "true")
    .map((checkbox) => checkbox.value);
}

function updateQuarantineSelection() {
  const checkboxes = Array.from(
    elements.quarantineItemList.querySelectorAll(".quarantine-item-checkbox"),
  ).filter(isVisibleRow);
  const selected = checkboxes.filter((checkbox) => checkbox.checked);
  const restorableSelected = selected.filter((checkbox) => checkbox.dataset.restorable === "true");
  elements.quarantineSelectAll.checked = checkboxes.length > 0 && selected.length === checkboxes.length;
  elements.quarantineSelectAll.indeterminate = selected.length > 0 && selected.length < checkboxes.length;
  elements.quarantineSelectAll.disabled = cleanupBusy || checkboxes.length === 0;
  elements.quarantineSelectionState.textContent = `已选择 ${selected.length} 项`;
  elements.restoreQuarantineButton.disabled = cleanupBusy || extractionRunning || restorableSelected.length === 0;
  elements.deleteQuarantineButton.disabled = cleanupBusy || extractionRunning || selected.length === 0;
  elements.purgeQuarantineButton.disabled = cleanupBusy || extractionRunning || quarantineItems.length === 0;
}

function applyQuarantineFilters() {
  const search = normalizeSearchText(elements.quarantineSearch.value);
  const statusFilter = elements.quarantineStatusFilter.value;
  const rows = Array.from(
    elements.quarantineItemList.querySelectorAll(".quarantine-item"),
  );
  let visibleCount = 0;
  rows.forEach((row) => {
    const matchesSearch = !search || row.dataset.searchText.includes(search);
    const matchesStatus = statusFilter === "all"
      || (statusFilter === "restorable" && row.dataset.restorable === "true")
      || (statusFilter === "untracked" && row.dataset.restorable !== "true");
    row.hidden = !(matchesSearch && matchesStatus);
    if (row.hidden) {
      const checkbox = row.querySelector(".quarantine-item-checkbox");
      if (checkbox) checkbox.checked = false;
    } else {
      visibleCount += 1;
    }
  });
  const empty = elements.quarantineItemList.querySelector("#quarantine-filter-empty");
  if (empty) empty.hidden = visibleCount > 0;
  elements.quarantineFilterState.textContent = `显示 ${visibleCount} / ${rows.length}`;
  updateQuarantineSelection();
}

function renderQuarantineItems(items) {
  elements.quarantineItemList.replaceChildren();
  if (!items.length) {
    renderLibraryEmpty(
      elements.quarantineItemList,
      "垃圾文件夹为空",
      "垃圾清理移动的项目会出现在这里。",
      "quarantine",
    );
    elements.quarantineFilterState.textContent = "显示 0 / 0";
    updateQuarantineSelection();
    return;
  }
  const kindLabels = { file: "文件", directory: "目录", symlink: "链接" };
  const fragment = document.createDocumentFragment();
  items.forEach((item) => {
    const row = document.createElement("label");
    row.className = "quarantine-item";
    row.dataset.restorable = String(Boolean(item.restorable));
    row.dataset.searchText = normalizeSearchText(
      `${item.name || ""} ${item.original_path || ""} ${item.destination_path || ""}`,
    );
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "quarantine-item-checkbox";
    checkbox.value = item.id;
    checkbox.dataset.restorable = String(Boolean(item.restorable));
    checkbox.addEventListener("change", updateQuarantineSelection);

    const kind = document.createElement("span");
    kind.className = "quarantine-kind";
    kind.textContent = kindLabels[item.kind] || "项目";
    const copy = document.createElement("span");
    copy.className = "quarantine-item-copy";
    const title = document.createElement("span");
    title.className = "quarantine-item-title";
    const name = document.createElement("strong");
    name.textContent = item.name || "未命名项目";
    name.title = item.destination_path || "";
    const badge = document.createElement("span");
    badge.className = "quarantine-restorable-badge";
    badge.dataset.state = item.restorable ? "restorable" : "untracked";
    badge.textContent = item.restorable ? "可恢复" : "无来源记录";
    title.append(name, badge);
    const route = document.createElement("code");
    route.textContent = item.restorable
      ? `原位置：${item.original_path}`
      : `隔离位置：${item.destination_path}`;
    route.title = route.textContent;
    const meta = document.createElement("span");
    meta.className = "quarantine-item-meta";
    const modified = document.createElement("span");
    modified.textContent = `更新 ${formatTimestamp(item.modified_at)}`;
    const children = document.createElement("span");
    children.textContent = item.kind === "directory"
      ? `${Number(item.child_count) || 0} 个子项目`
      : kindLabels[item.kind] || "项目";
    meta.append(modified, children);
    copy.append(title, route, meta);
    const size = document.createElement("span");
    size.className = "quarantine-item-size";
    size.textContent = formatBytes(item.size);
    row.append(checkbox, kind, copy, size);
    fragment.append(row);
  });
  elements.quarantineItemList.append(fragment);
  const filterEmpty = document.createElement("div");
  filterEmpty.id = "quarantine-filter-empty";
  filterEmpty.className = "list-filter-empty";
  filterEmpty.textContent = "没有符合当前搜索或恢复状态筛选的项目";
  filterEmpty.hidden = true;
  elements.quarantineItemList.append(filterEmpty);
  applyQuarantineFilters();
}

function renderQuarantineManagementLogs(logs) {
  elements.quarantineManagementLogList.replaceChildren();
  elements.quarantineManagementLogCount.textContent = String(logs.length);
  if (!logs.length) {
    const empty = document.createElement("div");
    empty.className = "monitor-event-empty";
    empty.textContent = "暂无恢复或删除记录";
    elements.quarantineManagementLogList.append(empty);
    return;
  }
  const labels = { restore: "恢复", delete: "删除", expired_delete: "过期" };
  const fragment = document.createDocumentFragment();
  logs.forEach((log) => {
    const row = document.createElement("div");
    row.className = "quarantine-management-log-item";
    const action = document.createElement("b");
    action.textContent = labels[log.action] || "管理";
    const message = document.createElement("span");
    message.textContent = `${getPathBasename(log.item_path)} · ${log.message || log.status}`;
    message.title = log.item_path || "";
    const time = document.createElement("time");
    time.textContent = formatTimestamp(log.created_at);
    row.append(action, message, time);
    fragment.append(row);
  });
  elements.quarantineManagementLogList.append(fragment);
}

function fillQuarantineOverview(data) {
  quarantineSnapshotId = data.snapshot_id || "";
  quarantineItems = Array.isArray(data.items) ? data.items : [];
  elements.libraryQuarantineTabCount.textContent = String(Number(data.total_count) || 0);
  elements.quarantineTotalCount.textContent = String(Number(data.total_count) || 0);
  elements.quarantineTotalSize.textContent = formatBytes(data.total_size);
  elements.quarantineRestorableCount.textContent = String(Number(data.restorable_count) || 0);
  elements.quarantineOldestAt.textContent = data.oldest_at
    ? formatTimestamp(data.oldest_at)
    : "—";
  elements.quarantineOldestAt.title = data.oldest_at || "";
  elements.quarantineRetentionDays.value = String(Number(data.retention_days) || 30);
  elements.quarantineDirectoryDisplay.textContent = data.directory
    ? `当前目录：${data.directory}`
    : "统计顶层项目，可恢复有来源记录的项目，并安全清理过期内容。";
  elements.quarantineDirectoryDisplay.title = data.directory || "";
  renderQuarantineItems(quarantineItems);
  renderQuarantineManagementLogs(
    Array.isArray(data.management_logs) ? data.management_logs : [],
  );
}

function liveEventMetadata(event, label, kind = "") {
  return {
    label,
    kind,
    timestamp: event.occurred_at,
    sequence: event.sequence,
  };
}

function handleEvent(event) {
  switch (event.kind) {
    case "scan_started":
      setScanning();
      setLiveLogActivity("正在实时更新", "running");
      appendLog(
        "开始递归扫描目标路径。",
        "info",
        liveEventMetadata(event, "开始扫描"),
      );
      break;
    case "scan_progress":
      setScanning(event.scan);
      break;
    case "scan_warning":
      appendLog(
        event.message,
        "error",
        liveEventMetadata(event, "扫描警告"),
      );
      break;
    case "scan_completed":
      taskTotal = event.total;
      elements.summaryTotal.textContent = String(event.total);
      setProgress(0, event.total, event.message);
      appendLog(
        event.message,
        "info",
        liveEventMetadata(event, "扫描完成"),
      );
      break;
    case "archive_started":
      setProgress(event.current - 1, event.total, `正在处理第 ${event.current} 个压缩包`);
      appendLog(
        event.message,
        "neutral",
        liveEventMetadata(event, `开始处理 · ${event.current}/${event.total}`),
      );
      break;
    case "archives_discovered":
      taskTotal = event.total;
      elements.summaryTotal.textContent = String(event.total);
      setProgress(event.current, event.total, event.message);
      appendLog(
        event.message,
        "info",
        liveEventMetadata(event, "发现新压缩包"),
      );
      break;
    case "password_attempt":
      elements.progressLabel.textContent = `正在尝试 ${event.message}`;
      break;
    case "archive_completed": {
      setProgress(event.current, event.total, event.result?.message || event.message);
      const status = event.result?.status;
      if (event.result) {
        appendArchiveResult(
          { ...event.result, completed_at: event.occurred_at },
          event.current,
          event.total,
        );
      }
      if (status === "success") {
        elements.summarySuccess.textContent = String(
          (Number(elements.summarySuccess.textContent) || 0) + 1,
        );
        schedulePasswordStatisticsRefresh();
      } else if (status === "failed") {
        elements.summaryFailed.textContent = String(
          (Number(elements.summaryFailed.textContent) || 0) + 1,
        );
      }
      break;
    }
    case "cancel_requested":
      appendLog(
        event.message,
        "info",
        liveEventMetadata(event, "停止请求"),
      );
      break;
    case "task_error":
      appendLog(
        event.message,
        "error",
        liveEventMetadata(event, "任务异常"),
      );
      break;
    case "pause_requested":
    case "task_paused":
    case "task_resumed":
    case "workflow_step":
    case "workflow_failed":
    case "backup_warning":
      appendLog(event.message, ["workflow_failed", "backup_warning"].includes(event.kind) ? "error" : "info", liveEventMetadata(event, "队列与后续处理"));
      break;
    case "history_warning":
      appendLog(
        event.message,
        "error",
        liveEventMetadata(event, "记录失败"),
      );
      break;
    default:
      break;
  }
}

function finishTask(snapshot) {
  window.clearTimeout(pollTimer);
  pollTimer = null;
  currentTaskId = "";
  localPollFailures = 0;
  setRunning(false);
  schedulePasswordStatisticsRefresh();
  if (snapshot.summary) {
    if (snapshot.status !== "cancelled") elements.summaryTotal.textContent = String(snapshot.summary.total);
    elements.summarySuccess.textContent = String(snapshot.summary.succeeded);
    elements.summaryFailed.textContent = String(snapshot.summary.failed);
    if (snapshot.status === "cancelled") {
      if (!elements.archiveScanDetail.hidden) elements.progressLabel.textContent = "扫描已停止";
      setTaskState("任务已取消", "idle");
      setLiveLogActivity("任务已停止", "idle");
      toast("任务已停止");
    } else if (snapshot.summary.failed > 0) {
      setTaskState("部分失败", "error");
      setLiveLogActivity("完成但存在失败", "error");
      toast("处理完成，但存在失败项目", "error");
    } else {
      setTaskState("全部完成", "success");
      setLiveLogActivity("任务已完成", "success");
      toast("全部处理完成");
    }
  } else {
    if (!elements.archiveScanDetail.hidden) elements.progressLabel.textContent = "扫描未完成";
    setTaskState("处理失败", "error");
    setLiveLogActivity("任务异常结束", "error");
    toast(snapshot.error || "任务失败", "error");
  }
  WorkspaceActivity.finish("task-title");
  loadExtractionHistory().catch((error) => {
    toast(`历史记录刷新失败：${error.message}`, "error");
  });
}

async function pollTask() {
  if (!currentTaskId) return;
  const polledTaskId = currentTaskId;
  try {
    const snapshot = await api(
      `/api/task?task_id=${encodeURIComponent(polledTaskId)}&after=${lastSequence}`,
    );
    if (polledTaskId !== currentTaskId) return;
    if (localPollFailures) setLiveLogActivity("正在实时更新", "running");
    localPollFailures = 0;
    if (snapshot.events_truncated) markLimitedLog();
    batchLiveRows(() => snapshot.events.forEach(handleEvent));
    if (snapshot.counts?.total) {
      taskTotal = snapshot.counts.total;
      elements.summaryTotal.textContent = String(taskTotal);
      elements.summarySuccess.textContent = String(snapshot.counts.succeeded);
      elements.summaryFailed.textContent = String(snapshot.counts.failed);
    }
    lastSequence = snapshot.last_sequence;
    refreshScanElapsed();
    showTaskPauseState(snapshot.status);
    if (snapshot.status === "paused") {
      setTaskState("已暂停", "idle");
      setLiveLogActivity("已暂停，等待继续", "idle");
    } else if (snapshot.status === "pausing") setTaskState("当前文件完成后暂停", "running");
    else if (snapshot.status === "running") setTaskState("正在运行", "running");
    if (["completed", "cancelled", "error"].includes(snapshot.status)) {
      finishTask(snapshot);
      return;
    }
    pollTimer = window.setTimeout(pollTask, 420);
  } catch (error) {
    if (polledTaskId !== currentTaskId) return;
    localPollFailures += 1;
    if (error.status === 410 || error.status === 403 || (error.status === 404 && localPollFailures >= 4)) {
      const message = error.status === 410 ? error.message : error.status === 403
        ? "服务会话已失效，请刷新页面后查看任务队列。" : "运行任务已结束或服务已重启，请查看任务队列。";
      finishTask({ error: message });
      return;
    }
    setTaskState("正在重连任务进度", "running");
    setLiveLogActivity("等待重连", "running");
    pollTimer = window.setTimeout(pollTask, Math.min(4000, localPollFailures * 500));
  }
}

function candidateCheckboxes() {
  return Array.from(
    elements.cleanupCandidateList.querySelectorAll(".cleanup-candidate-checkbox"),
  );
}

function selectedCleanupIds() {
  return candidateCheckboxes()
    .filter((checkbox) => checkbox.checked)
    .map((checkbox) => checkbox.value);
}

function updateCleanupSelection() {
  elements.cleanupResultsPanel.toggleAttribute("data-has-candidates", cleanupCandidateRows.size > 0);
  const { hiddenSelected } = cleanupResults.refresh();
  const checkboxes = candidateCheckboxes();
  const selected = checkboxes.filter((checkbox) => checkbox.checked);
  const visible = checkboxes.filter((checkbox) => !checkbox.closest(".candidate-item").hidden);
  const visibleSelected = visible.filter((checkbox) => checkbox.checked);
  elements.cleanupSelectedCount.textContent = String(selected.length);
  elements.cleanupSelectAll.checked = visible.length > 0 && visibleSelected.length === visible.length;
  elements.cleanupSelectAll.indeterminate = visibleSelected.length > 0 && visibleSelected.length < visible.length;
  elements.cleanupSelectAll.disabled = visible.length === 0;
  elements.clearCleanupSelectionButton.disabled = selected.length === 0;
  elements.cleanSelectedButton.disabled = selected.length === 0 || cleanupBusy || extractionRunning || !cleanupScanId;
  elements.cleanSelectedButton.title = cleanupBusy ? "扫描或清理尚未完成，请稍候" : selected.length
    ? `处理全部 ${selected.length} 个已选项目，包含被筛选隐藏的已选项；可用“仅看已选”核对` : "请先扫描并勾选需要清理的项目";
  elements.cleanSelectedButton.closest(".panel-primary-toolbar").querySelector(".primary-action-hint").textContent = selected.length
    ? `将处理全部 ${selected.length} 个已选项目${hiddenSelected ? `，包含被筛选隐藏的 ${hiddenSelected} 项；可用“仅看已选”核对` : "；未选中的文件保持不变"}。`
    : "只处理下方已勾选的项目，未选中的文件保持不变。";
  checkboxes.forEach((checkbox) => {
    checkbox.closest(".candidate-item")?.classList.toggle("is-selected", checkbox.checked);
  });
}

function renderCleanupNotice(titleText, detailText) {
  cleanupCandidateRows.clear();
  elements.cleanupCandidateList.replaceChildren();
  cleanupResults.reset();
  const empty = document.createElement("div");
  empty.className = "candidate-empty";
  const title = document.createElement("strong");
  title.textContent = titleText;
  const detail = document.createElement("span");
  detail.textContent = detailText;
  empty.append(title, detail);
  elements.cleanupCandidateList.append(empty);
}

function appendCleanupImagePreview(copy, candidate) {
  const previewId = candidate.preview_scan_id || cleanupScanId;
  if (!candidate.image_preview || !previewId) return;
  copy.classList.add("has-image-preview");
  const url = (size) => SshWorkspace.apiPath(`/api/cleanup/thumbnail?${new URLSearchParams({ scan_id: previewId, candidate_id: candidate.id, size: String(size) })}`);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "candidate-thumbnail-button";
  button.title = "展开图片预览，不改变清理选择";
  button.setAttribute("aria-expanded", "false");
  const thumbnail = document.createElement("img");
  thumbnail.className = "candidate-thumbnail";
  thumbnail.alt = `图片缩略图：${candidate.relative_path}`;
  thumbnail.loading = "lazy";
  thumbnail.decoding = "async";
  thumbnail.width = 80;
  thumbnail.height = 80;
  const caption = document.createElement("span");
  caption.textContent = "放大预览";
  thumbnail.addEventListener("error", () => {
    thumbnail.hidden = true;
    caption.textContent = "无法预览";
    button.title = "图片损坏、过大、已变化或扫描已失效，请重新扫描后重试";
    button.disabled = true;
    button.classList.add("is-unavailable");
  });
  thumbnail.src = url(160);
  button.append(thumbnail, caption);
  const expanded = document.createElement("figure");
  expanded.className = "candidate-image-expanded";
  expanded.id = `candidate-image-${candidate.id}`;
  expanded.hidden = true;
  button.setAttribute("aria-controls", expanded.id);
  const image = document.createElement("img");
  image.alt = `图片预览：${candidate.relative_path}`;
  image.decoding = "async";
  const note = document.createElement("figcaption");
  note.textContent = "仅预览首帧缩略图，原文件未修改；点击上方缩略图可收起。";
  image.addEventListener("error", () => {
    image.hidden = true;
    note.textContent = "无法加载预览：图片可能已变化或扫描已失效，请重新扫描。";
  });
  expanded.append(image, note);
  button.addEventListener("click", () => {
    expanded.hidden = !expanded.hidden;
    button.setAttribute("aria-expanded", String(!expanded.hidden));
    caption.textContent = expanded.hidden ? "放大预览" : "收起预览";
    if (!expanded.hidden && !image.getAttribute("src")) image.src = url(640);
  });
  copy.append(button, expanded);
}

function renderCleanupCandidates(candidates, incremental = false) {
  if (!candidates.length) {
    if (incremental) return;
    renderCleanupNotice(
      "没有发现匹配项目",
      "可以调整文件或文件夹特征后重新扫描。",
    );
    updateCleanupSelection();
    return;
  }

  const kindNames = {
    file: "文件",
    directory: "文件夹",
    symlink: "符号链接",
  };
  const fragment = document.createDocumentFragment();
  elements.cleanupCandidateList.querySelector(".candidate-empty")?.remove();
  candidates.forEach((candidate) => {
    const existing = cleanupCandidateRows.get(candidate.id);
    const contentKey = JSON.stringify({ ...candidate, preview_scan_id: undefined });
    if (existing?.dataset.contentKey === contentKey) { cleanupResults.register(candidate, existing); return; }
    const row = document.createElement("div");
    row.className = "candidate-item";

    const select = document.createElement("span");
    select.className = "candidate-select";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "cleanup-candidate-checkbox";
    checkbox.value = candidate.id;
    const labels = CleanupResultsView.mediaLabels(candidate);
    checkbox.checked = labels.length === 0;
    checkbox.addEventListener("change", () => { checkbox.dataset.userChoice = "true"; updateCleanupSelection(); });
    select.append(checkbox);

    const copy = document.createElement("div");
    copy.className = "candidate-copy";
    const path = document.createElement("label");
    checkbox.id = `cleanup-item-${candidate.id}`;
    path.htmlFor = checkbox.id;
    path.textContent = candidate.relative_path;
    const meta = document.createElement("span");
    meta.className = "candidate-meta";
    const kind = document.createElement("span");
    kind.textContent = kindNames[candidate.kind] || "项目";
    const rule = document.createElement("span");
    rule.textContent = `匹配 ${candidate.matched_rule}`;
    if (candidate.match_source === "sample") {
      rule.className = "sample-match-tag";
    }
    if (candidate.root_path) {
      const root = document.createElement("span");
      root.className = "candidate-root-tag";
      root.textContent = `来源 ${candidate.root_path}`;
      meta.append(root);
    }
    meta.append(kind, rule);
    copy.append(path, meta);
    if (existing?.querySelector(".candidate-thumbnail-button")) {
      copy.classList.add("has-image-preview");
      copy.append(existing.querySelector(".candidate-thumbnail-button"), existing.querySelector(".candidate-image-expanded"));
    } else {
      appendCleanupImagePreview(copy, candidate);
    }
    if (candidate.download) {
      row.classList.add("download-candidate");
      const review = document.createElement("span");
      review.className = "download-review-tag";
      review.textContent = (labels.join("、") || "下载附带") + " · 待核对";
      meta.append(review);
      const details = document.createElement("details");
      details.className = "download-candidate-details";
      details.open = existing?.querySelector(".download-candidate-details")?.open || false;
      const summary = document.createElement("summary");
      summary.textContent = "预览识别依据";
      const reasons = document.createElement("ul");
      for (const reason of [...(candidate.download.reasons || []), ...(candidate.download.details || [])]) {
        const line = document.createElement("li");
        line.textContent = reason;
        reasons.append(line);
      }
      details.append(summary, reasons);
      if (candidate.download.sha256) {
        const digest = document.createElement("code");
        digest.textContent = `SHA-256 ${candidate.download.sha256}`;
        details.append(digest);
      }
      copy.append(details);
    }

    const size = document.createElement("span");
    size.className = "candidate-size";
    size.textContent = formatBytes(candidate.size);
    row.append(select, copy, size);
    if (existing) {
      // 更新依据时保留原复选框、焦点、缩略图和展开状态，不重建整个列表。
      const previousCheckbox = existing.querySelector(".cleanup-candidate-checkbox");
      if (!previousCheckbox.dataset.userChoice && candidate.match_source === "sample") previousCheckbox.checked = true;
      existing.replaceChild(copy, existing.querySelector(".candidate-copy"));
      existing.querySelector(".candidate-size").textContent = size.textContent;
      existing.classList.toggle("download-candidate", Boolean(candidate.download));
      existing.dataset.contentKey = contentKey;
    } else {
      row.dataset.contentKey = contentKey;
      cleanupCandidateRows.set(candidate.id, row);
      fragment.append(row);
    }
    cleanupResults.register(candidate, existing || row);
  });
  elements.cleanupCandidateList.append(fragment);
  if (!incremental) {
    const valid = new Set(candidates.map((candidate) => candidate.id));
    for (const [id, row] of cleanupCandidateRows) {
      if (!valid.has(id)) { row.remove(); cleanupCandidateRows.delete(id); }
    }
    let position = elements.cleanupCandidateList.firstElementChild;
    for (const [index, candidate] of candidates.entries()) {
      const row = cleanupCandidateRows.get(candidate.id);
      row.cleanupResultOrder = index;
      if (row !== position) elements.cleanupCandidateList.insertBefore(row, position);
      position = row.nextElementSibling;
    }
    cleanupResults.sorted = false;
  }
  updateCleanupSelection();
}

function renderCleanupScanProgress(snapshot) {
  const updates = snapshot.candidate_updates || [];
  if (updates.length) renderCleanupCandidates(updates, true);
  const count = snapshot.candidate_count || 0;
  elements.cleanupTotalCount.textContent = String(count);
  elements.cleanupTotalSize.textContent = formatBytes(snapshot.candidate_total_size || 0);
  if (count) setCleanupState(`扫描中 · 已发现 ${count} 项`, "running");
}

function renderCleanupResult(summary) {
  cleanupCandidateRows.clear();
  elements.cleanupCandidateList.replaceChildren();
  cleanupResults.reset();
  const duplicatesDeleted = Number(summary.duplicates_deleted) || 0;
  const renamed = Number(summary.renamed) || 0;
  const removedDirectories = Array.isArray(summary.removed_empty_directories)
    ? summary.removed_empty_directories.length
    : 0;
  const emptyDirectoryNote = removedDirectories
    ? `同时删除空目录 ${removedDirectories} 个。`
    : "";
  const result = document.createElement("div");
  result.className = "candidate-empty";
  const title = document.createElement("strong");
  title.textContent = `已成功清理 ${summary.moved} 项`;
  const detail = document.createElement("span");
  detail.textContent = summary.failed > 0
    ? `有 ${summary.failed} 项未处理；删除重复来源 ${duplicatesDeleted} 项，同名改名 ${renamed} 项。${emptyDirectoryNote}`
    : `已释放原位置 ${formatBytes(summary.moved_size)}；删除重复来源 ${duplicatesDeleted} 项，同名改名 ${renamed} 项。${emptyDirectoryNote}`;
  result.append(title, detail);
  if (summary.destination_directory) {
    const destination = document.createElement("span");
    destination.textContent = `位置：${summary.destination_directory}`;
    result.append(destination);
  }
  if (Array.isArray(summary.errors) && summary.errors.length) {
    const errors = document.createElement("span");
    errors.textContent = summary.errors.slice(0, 5).join("；");
    result.append(errors);
  }
  elements.cleanupCandidateList.append(result);
}

function setCleanupNotices(notices = [], options = {}) {
  const panel = elements.cleanupNoticePanel;
  const review = options.review || [];
  const button = elements.cleanupReviewCsv;
  button.hidden = !review.length;
  button.textContent = `导出待复查清单（${review.length} 项）`;
  button.onclick = review.length ? () => {
    const rows = review.map((item, i) => ({
      "编号": i + 1, "文件路径": item.path, "大小（字节）": item.size, "类别": item.kind,
      "规则": "unreadable", "判定依据": item.reason, "文件指纹": item.fingerprint, "SHA-256": ""
    }));
    ReportExport.download("媒体待复查", "csv", rows, Object.keys(rows[0]));
  } : null;
  panel.hidden = notices.length === 0;
  panel.dataset.warning = String(Boolean(options.truncated || options.warningCount));
  elements.cleanupScanNotices.textContent = notices.join("\n");
  const summary = [];
  if (options.media) summary.push(options.media);
  if (options.truncated) summary.push("结果不完整");
  if (options.running) summary.push("扫描中 · 结果持续更新");
  if (options.protectedCount) summary.push(`已保护 ${options.protectedCount} 项`);
  if (options.downloadCount) summary.push(`疑似 ${options.downloadCount} 项，需核对`);
  if (options.warningCount) summary.push(`${options.warningCount} 条扫描提醒`);
  elements.cleanupNoticeSummary.textContent = summary.join(" · ") || "扫描说明";
  if (!notices.length) panel.open = false;
}

function resetCleanupSnapshot() {
  elements.cleanupResultsPanel.removeAttribute("data-has-candidates");
  cleanupCandidateRows.clear();
  cleanupResults.reset();
  setCleanupNotices();
  cleanupScanId = "";
  cleanupCandidates = [];
  elements.cleanupTotalCount.textContent = "0";
  elements.cleanupSelectedCount.textContent = "0";
  elements.cleanupTotalSize.textContent = "0 B";
  elements.cleanupSelectAll.checked = false;
  elements.cleanupSelectAll.indeterminate = false;
  elements.cleanupSelectAll.disabled = true;
  elements.clearCleanupSelectionButton.disabled = true;
  elements.cleanSelectedButton.disabled = true;
}

function invalidateCleanupPreview() {
  const hadResults = Boolean(cleanupScanId || cleanupCandidateRows.size || candidateCheckboxes().length);
  resetCleanupSnapshot();
  if (hadResults) {
    renderCleanupNotice("目录或开关已更改", "旧扫描结果已失效。请按上方“扫描垃圾文件”重新生成预览，磁盘中的文件没有改变。");
    setCleanupState("需要重新扫描", "idle");
    document.getElementById("cleanup-progress").hidden = true;
  }
  updateCleanupSelection();
}

async function loadConfiguration() {
  fillSettings(await api("/api/config"));
  setSaveState(elements.settingsSaveState, "已保存", "saved");
}

function fillBackendStatus(status) {
  const available = Boolean(status?.available);
  elements.sevenZipStatus.dataset.state = available ? "success" : "error";
  const title = elements.sevenZipStatus.querySelector("strong");
  const detail = elements.sevenZipStatus.querySelector("small");
  title.textContent = available
    ? status.version || "7-Zip 可用"
    : "没有找到可用的 7-Zip";
  detail.textContent = available
    ? status.path || status.message || "解压后端可以正常使用"
    : status.message || "请安装 7-Zip，或手动选择可执行文件";
  detail.title = detail.textContent;
  checkedSevenZipPath = elements.sevenZipPath.value.trim();
}

async function loadBackendStatus(showToast = false) {
  elements.checkSevenZipButton.disabled = true;
  elements.sevenZipStatus.dataset.state = "checking";
  elements.sevenZipStatus.querySelector("strong").textContent = "正在检测 7-Zip";
  elements.sevenZipStatus.querySelector("small").textContent = "正在读取实际路径和版本";
  try {
    const status = await api(`/api/backend/status${showToast ? "?refresh=1" : ""}`);
    fillBackendStatus(status);
    if (showToast) toast(status.message, status.available ? "neutral" : "error");
    return status;
  } finally {
    elements.checkSevenZipButton.disabled = extractionRunning;
  }
}

async function loadPasswordBook(fillWeights = true) {
  const revision = passwordBookRevision;
  const data = await api("/api/password-book");
  // 较早发出的刷新响应不能盖掉之后已经保存成功的新密码。
  if (revision === passwordBookRevision) fillPasswordBook(data, fillWeights);
}

async function loadCleanupRules() {
  const rules = await api("/api/cleanup/rules");
  fillCleanupRules(rules);
  setSaveState(elements.cleanupSaveState, "已保存", "saved");
  if (rules.warning) toast(rules.warning, "error");
}

async function loadJunkLibrary(preserveDirectory = false) {
  const data = await api("/api/cleanup/library");
  fillJunkLibrary(data, preserveDirectory);
  return data;
}

async function loadFolderMonitor(preserveControls = false) {
  const data = await api("/api/monitor");
  fillFolderMonitor(data, preserveControls);
  return data;
}

async function loadQuarantine() {
  const data = await api("/api/cleanup/quarantine");
  fillQuarantineOverview(data);
  return data;
}

async function loadExtractionHistory(showToast = false) {
  if (historyBusy) return null;
  historyBusy = true;
  elements.refreshHistoryButton.disabled = true;
  try {
    const data = await api("/api/history?limit=12");
    renderExtractionHistory(data);
    if (showToast) toast("解压历史已刷新");
    return data;
  } finally {
    historyBusy = false;
    elements.refreshHistoryButton.disabled = false;
  }
}

async function saveQuarantineSettings(showToast = true) {
  elements.saveQuarantineButton.disabled = true;
  try {
    const result = await api("/api/cleanup/library/settings", {
      method: "POST",
      body: JSON.stringify({
        quarantine_directory: elements.cleanupQuarantinePath.value.trim(),
      }),
    });
    cleanupQuarantineDirectory = result.quarantine_directory || "";
    elements.cleanupQuarantinePath.value = cleanupQuarantineDirectory;
    updateQuarantineIndicators(cleanupQuarantineDirectory);
    if (showToast) toast(result.message);
    return result;
  } catch (error) {
    if (showToast) toast(error.message, "error");
    throw error;
  } finally {
    elements.saveQuarantineButton.disabled = cleanupBusy || extractionRunning;
  }
}

function isFileDrag(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files");
}

function showGlobalFileDropOverlay(event) {
  const count = Array.from(event.dataTransfer?.items || [])
    .filter((item) => item.kind === "file").length;
  const blocked = cleanupBusy || extractionRunning;
  elements.globalFileDropOverlay.hidden = false;
  elements.globalFileDropOverlay.dataset.state = blocked ? "blocked" : "ready";
  elements.globalFileDropState.textContent = blocked
    ? "当前任务正在占用文件处理，请结束后再拖入"
    : count > 0
      ? `检测到 ${count} 个文件，原文件不会移动或删除`
      : "支持一次拖入多个文件，原文件不会移动或删除";
}

function hideGlobalFileDropOverlay() {
  fileDragDepth = 0;
  elements.globalFileDropOverlay.hidden = true;
  elements.globalFileDropOverlay.dataset.state = "idle";
}

function showJunkSampleWorkspace() {
  switchFeature("cleanup");
  switchLibraryView("samples");
  window.setTimeout(() => {
    WorkspaceLayout.reveal(elements.junkSampleDropzone, { block: "center" });
  }, 60);
}

async function uploadJunkSamples(files) {
  const selectedFiles = Array.from(files || []);
  if (!selectedFiles.length) return;
  if (selectedFiles.length > maxJunkSampleFiles) {
    toast(`一次最多添加 ${maxJunkSampleFiles} 个垃圾样本，请分批选择。`, "error");
    elements.junkSampleInput.value = "";
    return;
  }

  const tooLarge = selectedFiles.find((file) => file.size > maxJunkSampleBytes);
  if (tooLarge) {
    toast(`“${tooLarge.name}”超过单文件 128 MB 上限。`, "error");
    elements.junkSampleInput.value = "";
    return;
  }
  const empty = selectedFiles.find((file) => file.size <= 0);
  if (empty) {
    toast(`“${empty.name}”是空文件，无法作为精确垃圾样本。`, "error");
    elements.junkSampleInput.value = "";
    return;
  }

  setCleanupBusy(true);
  let succeeded = 0;
  const errors = [];
  try {
    for (let index = 0; index < selectedFiles.length; index += 1) {
      const file = selectedFiles[index];
      elements.junkUploadState.dataset.state = "working";
      elements.junkUploadState.textContent = `正在学习 ${index + 1} / ${selectedFiles.length}：${file.name}`;
      try {
        await uploadJunkSample(file);
        succeeded += 1;
      } catch (error) {
        errors.push(`${file.name}：${error.message}`);
      }
    }
    await loadJunkLibrary(true);
    if (errors.length) {
      elements.junkUploadState.dataset.state = "error";
      elements.junkUploadState.textContent = `已加入 ${succeeded} 个，失败 ${errors.length} 个：${errors[0]}`;
      toast(`样本处理完成，失败 ${errors.length} 个。`, "error");
    } else {
      elements.junkUploadState.dataset.state = "saved";
      elements.junkUploadState.textContent = `已复制 ${succeeded} 个样本到垃圾文件夹并学习特征，原文件保持不变`;
      toast(`已保存并学习 ${succeeded} 个垃圾样本。`);
    }
  } catch (error) {
    elements.junkUploadState.dataset.state = "error";
    elements.junkUploadState.textContent = `样本处理失败：${error.message}`;
    toast(error.message, "error");
  } finally {
    elements.junkSampleInput.value = "";
    setCleanupBusy(false);
  }
}

async function pickLocalJunkSamples() {
  const targetPaths = folderEditors.cleanup.activeValues;
  if (!targetPaths.length) {
    elements.localJunkLearnState.dataset.state = "error";
    elements.localJunkLearnState.textContent = "请先在上方添加一个待清理文件夹。";
    toast("请先添加待清理文件夹，再选择垃圾文件。", "error");
    return;
  }

  setCleanupBusy(true);
  elements.localJunkLearnState.dataset.state = "working";
  elements.localJunkLearnState.textContent = "在工作台内选择垃圾样本，支持跨目录多选。";
  try {
    const selected = await NasIntegration.pick({ kind: "file", multiple: true, initial_path: targetPaths[0] });
    const endpoint = NasIntegration.enabled ? "/api/nas/learn-samples" : "/api/cleanup/library/learn-samples";
    const result = selected.cancelled ? selected : await api(endpoint, { method: "POST", body: JSON.stringify({ paths: selected.paths }) });
    if (result.cancelled) {
      elements.localJunkLearnState.dataset.state = "idle";
      elements.localJunkLearnState.textContent = "已取消选择，样本库没有变化。";
      return;
    }

    await loadJunkLibrary(true);
    const succeeded = Number(result.succeeded_count) || 0;
    const failed = Number(result.failed_count) || 0;
    const created = Number(result.created_count) || 0;
    const updated = Number(result.updated_count) || 0;
    if (failed) {
      const firstError = Array.isArray(result.errors) && result.errors.length
        ? `：${result.errors[0]}`
        : "";
      elements.localJunkLearnState.dataset.state = "error";
      elements.localJunkLearnState.textContent = `已学习 ${succeeded} 个，失败 ${failed} 个${firstError}`;
      toast(`垃圾特征学习完成，失败 ${failed} 个。`, "error");
    } else {
      elements.localJunkLearnState.dataset.state = "saved";
      elements.localJunkLearnState.textContent = `已学习 ${succeeded} 个文件：新增 ${created} 条，更新 ${updated} 条；重新扫描后自动识别。`;
      toast(`已学习 ${succeeded} 个垃圾文件特征。`);
    }
  } catch (error) {
    elements.localJunkLearnState.dataset.state = "error";
    elements.localJunkLearnState.textContent = error.message;
    toast(error.message, "error");
  } finally {
    setCleanupBusy(false);
  }
}

async function removeJunkSignature(signatureId, sampleName, button) {
  setCleanupBusy(true);
  try {
    const result = await api("/api/cleanup/library/remove", {
      method: "POST",
      body: JSON.stringify({ signature_id: signatureId }),
    });
    await loadJunkLibrary(true);
    toast(result.message);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    setCleanupBusy(false);
  }
}

function readNetdiskSettings() {
  return {
    connector_mode: elements.netdiskConnectorMode.value,
    executable: elements.netdiskExecutable.value.trim(),
    wsl_distribution: elements.netdiskWslDistribution.value.trim(),
    login_script: elements.netdiskLoginScript.value.trim(),
    destination: elements.netdiskDestination.value.trim(),
  };
}

function fillNetdiskSettings(settings) {
  elements.netdiskConnectorMode.value = settings.connector_mode || "auto";
  elements.netdiskExecutable.value = settings.executable || "bdpan";
  elements.netdiskWslDistribution.value = settings.wsl_distribution || "";
  elements.netdiskLoginScript.value = settings.login_script || "";
  elements.netdiskDestination.value = settings.destination ?? "website-imports";
}

function setNetdiskScanState(label, state = "idle") {
  elements.netdiskScanState.textContent = label;
  elements.netdiskScanState.dataset.state = state;
}

function fillNetdiskConnector(connector) {
  const state = connector?.state || "unavailable";
  const labels = {
    connected: "已连接",
    login_required: "待登录",
    unavailable: "未安装",
    error: "检查失败",
    checking: "检查中",
    unchecked: "未检查",
  };
  elements.netdiskConnectorState.textContent = labels[state] || "状态未知";
  elements.netdiskConnectorState.dataset.state = state;
  if (connector?.authenticated) {
    elements.netdiskAccountName.textContent = connector.username
      ? `已连接：${connector.username}`
      : "百度网盘 OAuth 已连接";
    const expiry = connector.expires_at ? ` · 有效期至 ${connector.expires_at}` : "";
    elements.netdiskAccountMeta.textContent = `bdpan 连接器 · ${connector.mode || "自动"}${expiry}`;
  } else {
    elements.netdiskAccountName.textContent = connector?.message || "尚未连接百度网盘";
    const platform = connector?.mode === "wsl" ? "Windows WSL" : "Linux / 当前系统";
    elements.netdiskAccountMeta.textContent = `${platform} · OAuth 令牌由 bdpan 自行保管`;
  }
}

function setNetdiskBusy(busy, operation = "") {
  netdiskBusy = busy;
  elements.netdiskScanButton.disabled = busy;
  elements.netdiskSaveSettingsButton.disabled = busy;
  elements.netdiskCheckStatusButton.disabled = busy || Boolean(netdiskStatusRequest);
  elements.netdiskLoginButton.disabled = busy;
  updateNetdiskOauthCodeState();
  elements.websiteAccountSaveButton.disabled = busy || !websiteVaultAvailable;
  elements.websiteAccountDeleteButton.disabled = busy || !currentWebsiteAccount();
  if (operation === "scan") {
    elements.netdiskScanButton.textContent = busy ? "正在读取…" : "读取并提取";
  }
  updateNetdiskSelection();
}

function normalizedNetdiskOauthCode() {
  return elements.netdiskOauthCode.value.trim();
}

function updateNetdiskOauthCodeState() {
  const code = normalizedNetdiskOauthCode();
  elements.netdiskOauthCodeCount.textContent = `${code.length} / 32`;
  elements.netdiskOauthCodeCount.dataset.state = /^[0-9A-Fa-f]{32}$/.test(code)
    ? "ready"
    : "waiting";
  elements.netdiskOauthCompleteButton.disabled = netdiskBusy
    || !/^[0-9A-Fa-f]{32}$/.test(code);
}

function clearNetdiskOauthCode() {
  elements.netdiskOauthCode.value = "";
  updateNetdiskOauthCodeState();
}

function websiteOrigin(value) {
  try {
    const parsed = new URL(String(value || "").trim());
    return parsed.protocol === "https:" ? parsed.origin : "";
  } catch {
    return "";
  }
}

function currentWebsiteAccount() {
  const origin = websiteOrigin(elements.websiteAccountOrigin.value);
  return websiteAccounts.find((account) => account.origin === origin) || null;
}

function syncWebsiteAccountFromSource() {
  const origin = websiteOrigin(elements.netdiskSourceUrl.value);
  if (!origin) return;
  elements.websiteAccountOrigin.value = origin;
  const account = websiteAccounts.find((item) => item.origin === origin);
  if (account) {
    elements.websiteAccountUsername.value = account.username || "";
    elements.websiteAccountAdapter.value = account.adapter || "b2_jwt";
    elements.websiteAccountState.textContent = "已安全保存";
    elements.websiteAccountState.dataset.state = "saved";
  } else {
    elements.websiteAccountUsername.value = "";
    elements.websiteAccountAdapter.value = "b2_jwt";
    elements.websiteAccountState.textContent = "未配置";
    elements.websiteAccountState.dataset.state = "idle";
  }
  elements.websiteAccountPassword.value = "";
  elements.websiteAccountDeleteButton.disabled = netdiskBusy || !account;
}

function fillWebsiteAccounts(data) {
  websiteAccounts = Array.isArray(data?.accounts) ? data.accounts : [];
  websiteVaultAvailable = Boolean(data?.vault?.available);
  elements.websiteAccountVaultState.textContent = data?.vault?.label
    || "系统密码保险库状态未知";
  elements.websiteAccountVaultState.dataset.state = websiteVaultAvailable
    ? "saved"
    : "error";
  syncWebsiteAccountFromSource();
  elements.websiteAccountSaveButton.disabled = netdiskBusy || !websiteVaultAvailable;
}

async function loadWebsiteAccounts() {
  const data = await api("/api/netdisk/accounts");
  fillWebsiteAccounts(data);
  return data;
}

function selectedNetdiskIds() {
  return Array.from(elements.netdiskLinkList.querySelectorAll(".netdisk-link-select:checked"))
    .map((item) => item.value);
}

function updateNetdiskSelection() {
  const checkboxes = Array.from(
    elements.netdiskLinkList.querySelectorAll(".netdisk-link-select"),
  );
  const selected = checkboxes.filter((item) => item.checked).length;
  elements.netdiskSelectionState.textContent = `已选择 ${selected} 项`;
  elements.netdiskSelectAll.disabled = netdiskBusy || checkboxes.length === 0;
  elements.netdiskSelectAll.checked = checkboxes.length > 0 && selected === checkboxes.length;
  elements.netdiskSelectAll.indeterminate = selected > 0 && selected < checkboxes.length;
  elements.netdiskTransferButton.disabled = netdiskBusy || selected === 0;
}

function renderNetdiskEmpty(title, message) {
  const empty = document.createElement("div");
  empty.className = "netdisk-empty";
  const icon = document.createElement("span");
  icon.setAttribute("aria-hidden", "true");
  icon.textContent = "⌕";
  const strong = document.createElement("strong");
  strong.textContent = title;
  const small = document.createElement("small");
  small.textContent = message;
  empty.append(icon, strong, small);
  elements.netdiskLinkList.replaceChildren(empty);
}

function renderNetdiskLinks(links) {
  netdiskLinks = Array.isArray(links) ? links : [];
  elements.netdiskLinkList.replaceChildren();
  if (!netdiskLinks.length) {
    renderNetdiskEmpty(
      "没有识别到分享链接",
      "可为当前 HTTPS 域名配置网站账号；B2 会解析有权限项目的站内下载跳转，验证码、二次验证和付费权限仍需人工处理。",
    );
    updateNetdiskSelection();
    return;
  }
  const fragment = document.createDocumentFragment();
  netdiskLinks.forEach((link, index) => {
    const row = document.createElement("article");
    row.className = "netdisk-link-item";
    const checkbox = document.createElement("input");
    checkbox.className = "netdisk-link-select";
    checkbox.type = "checkbox";
    checkbox.value = link.id;
    checkbox.checked = true;
    checkbox.setAttribute("aria-label", `选择第 ${index + 1} 个分享链接`);
    checkbox.addEventListener("change", updateNetdiskSelection);

    const copy = document.createElement("span");
    copy.className = "netdisk-link-copy";
    const anchor = document.createElement("a");
    anchor.href = link.share_url;
    anchor.target = "_blank";
    anchor.rel = "noreferrer";
    anchor.textContent = link.share_url;
    anchor.title = link.share_url;
    const context = document.createElement("small");
    context.textContent = link.context || "网页中未提供更多上下文";
    copy.append(anchor, context);

    const code = document.createElement("span");
    code.className = "netdisk-code";
    code.dataset.empty = String(!link.extraction_code);
    const codeLabel = document.createElement("small");
    codeLabel.textContent = "提取码";
    const codeValue = document.createElement("code");
    codeValue.textContent = link.extraction_code || "无码";
    code.append(codeLabel, codeValue);
    row.append(checkbox, copy, code);
    fragment.append(row);
  });
  elements.netdiskLinkList.append(fragment);
  updateNetdiskSelection();
}

function scrollNetdiskLogToEnd() {
  netdiskLogFollowing = true;
  elements.netdiskLogJump.hidden = true;
  if (elements.netdiskTaskLog.getClientRects().length) {
    elements.netdiskTaskLog.scrollTop = elements.netdiskTaskLog.scrollHeight;
  }
}

function updateNetdiskLogPosition() {
  // 隐藏的工作区无法测量滚动位置，保留用户此前的阅读状态。
  const log = elements.netdiskTaskLog;
  if (!log.getClientRects().length) return;
  netdiskLogFollowing = log.scrollHeight - log.clientHeight - log.scrollTop <= 24;
  elements.netdiskLogJump.hidden = netdiskLogFollowing;
}

function appendNetdiskTaskEvent(event) {
  // 先读取当前滚动位置，避免用户刚上翻、滚动事件尚未触发时仍跳到底部。
  updateNetdiskLogPosition();
  elements.netdiskTaskLog.querySelector(".netdisk-empty")?.remove();
  const entry = document.createElement("article");
  entry.className = "netdisk-task-entry";
  entry.dataset.kind = event.kind || "info";
  const marker = document.createElement("span");
  marker.className = "netdisk-task-marker";
  marker.setAttribute("aria-hidden", "true");
  const copy = document.createElement("span");
  copy.className = "netdisk-task-copy";
  const title = document.createElement("strong");
  title.textContent = event.message || "状态已更新";
  copy.append(title);
  if (event.share_url) {
    const path = document.createElement("code");
    path.textContent = event.share_url;
    path.title = event.share_url;
    copy.append(path);
  }
  const metaParts = [];
  if (event.remote_path) metaParts.push(`保存到 ${event.remote_path}`);
  if (event.total) metaParts.push(`进度 ${event.current || 0}/${event.total}`);
  if (event.occurred_at) metaParts.push(formatTimestamp(event.occurred_at));
  if (metaParts.length) {
    const meta = document.createElement("small");
    meta.textContent = metaParts.join(" · ");
    copy.append(meta);
  }
  entry.append(marker, copy);
  elements.netdiskTaskLog.append(entry);
  // 查看较早记录时不抢走滚动位置，回到底部后继续跟随新事件。
  if (netdiskLogFollowing) scrollNetdiskLogToEnd();
}

function renderNetdiskHistory(history) {
  const scans = Array.isArray(history?.scans) ? history.scans : [];
  const transfers = Array.isArray(history?.transfers) ? history.transfers : [];
  const transferSummary = history?.transfer_summary || {};
  const scanSummary = history?.scan_summary || {};
  elements.netdiskHistoryCount.textContent = `总 ${Number(transferSummary.total) || 0} · 成功 ${Number(transferSummary.succeeded) || 0} · 失败 ${Number(transferSummary.failed) || 0} · 待核验 ${Number(transferSummary.pending) || 0}`;
  elements.netdiskScanHistoryCount.textContent = `总 ${Number(scanSummary.total) || 0} · 缓存 ${Number(scanSummary.active_cache) || 0}`;
  elements.netdiskHistoryList.replaceChildren();
  elements.netdiskScanHistoryList.replaceChildren();

  const appendEmpty = (target, message) => {
    const empty = document.createElement("div");
    empty.className = "netdisk-empty compact-empty";
    const title = document.createElement("strong");
    title.textContent = message;
    empty.append(title);
    target.append(empty);
  };

  const appendSecrets = (copy, labelText, values, kind) => {
    const secrets = [...new Set((values || []).filter(Boolean))];
    if (!secrets.length) return;
    const group = document.createElement("div");
    group.className = "netdisk-history-secrets";
    group.dataset.kind = kind;
    const label = document.createElement("span");
    label.className = "netdisk-secret-label";
    label.textContent = labelText;
    group.append(label);
    secrets.forEach((value) => {
      const secret = document.createElement("span");
      secret.className = "netdisk-secret-chip";
      secret.textContent = value;
      secret.title = "已按设置明文保存在本机 SQLite 历史中";
      group.append(secret);
    });
    copy.append(group);
  };

  if (!transfers.length) {
    appendEmpty(elements.netdiskHistoryList, "暂无实际转存记录");
  } else {
    const transferFragment = document.createDocumentFragment();
    transfers.forEach((item) => {
      const row = document.createElement("article");
      row.className = "netdisk-history-item";
      row.dataset.type = "transfer";
      row.dataset.status = item.status || "unknown";
      const marker = document.createElement("span");
      marker.className = "netdisk-task-marker";
      marker.style.background = ["success", "ok"].includes(item.status)
        ? "var(--success)"
        : (item.status === "submitted" ? "var(--warning)" : "var(--danger)");
      const copy = document.createElement("span");
      copy.className = "netdisk-history-copy";
      const title = document.createElement("strong");
      title.textContent = item.message || item.status || "转存记录";
      const link = document.createElement("code");
      link.textContent = item.share_url;
      link.title = item.share_url;
      const meta = document.createElement("small");
      const destination = item.destination
        ? `我的应用数据/bdpan/${item.destination}`
        : "我的应用数据/bdpan";
      const metaParts = [destination, formatTimestamp(item.created_at)];
      if (item.page_title) metaParts.push(`来源：${item.page_title}`);
      meta.textContent = metaParts.join(" · ");
      copy.append(title, link, meta);
      appendSecrets(
        copy,
        "百度提取码",
        item.extraction_code ? [item.extraction_code] : [],
        "extraction-code",
      );
      row.append(marker, copy);
      transferFragment.append(row);
    });
    elements.netdiskHistoryList.append(transferFragment);
  }

  if (!scans.length) {
    appendEmpty(elements.netdiskScanHistoryList, "暂无网页解析记录");
    return;
  }
  const scanFragment = document.createDocumentFragment();
  scans.forEach((item) => {
    const row = document.createElement("article");
    row.className = "netdisk-history-item";
    row.dataset.type = "scan";
    row.dataset.cache = item.cache_active ? "active" : "history";
    const marker = document.createElement("span");
    marker.className = "netdisk-task-marker";
    marker.style.background = "var(--brand)";
    const copy = document.createElement("span");
    copy.className = "netdisk-history-copy";
    const title = document.createElement("strong");
    title.textContent = `网页解析 · ${Number(item.link_count) || 0} 个链接${item.cache_active ? " · 当前缓存" : ""}`;
    const link = document.createElement("code");
    link.textContent = item.source_url || item.final_url || "";
    link.title = link.textContent;
    const meta = document.createElement("small");
    const extractionCodes = (item.links || []).map(
      (historyLink) => historyLink.extraction_code,
    );
    const passwordCount = Array.isArray(item.archive_passwords)
      ? item.archive_passwords.length
      : 0;
    const cacheState = item.cache_active
      ? "永久缓存"
      : "历史解析结果";
    meta.textContent = `${formatTimestamp(item.created_at)} · ${extractionCodes.filter(Boolean).length} 个提取码 · ${passwordCount} 个解压密码 · ${cacheState}`;
    copy.append(title, link, meta);
    appendSecrets(copy, "百度提取码", extractionCodes, "extraction-code");
    appendSecrets(copy, "解压密码", item.archive_passwords, "archive-password");
    if (passwordCount > 0) {
      const usePasswords = document.createElement("button");
      usePasswords.type = "button";
      usePasswords.className = "button button-secondary";
      usePasswords.textContent = "用于解压";
      usePasswords.addEventListener("click", () => window.useWebsiteForExtraction?.(item.source_url));
      copy.append(usePasswords);
    }
    row.append(marker, copy);
    scanFragment.append(row);
  });
  elements.netdiskScanHistoryList.append(scanFragment);
}

async function loadNetdiskOverview(showToast = false) {
  const [data] = await Promise.all([
    api("/api/netdisk?check_connector=0"),
    loadWebsiteAccounts(),
  ]);
  fillNetdiskSettings(data.settings || {});
  fillNetdiskConnector(data.connector || {});
  renderNetdiskHistory(data.history || {});
  let remembered = "";
  try {
    remembered = window.localStorage.getItem(SshWorkspace.storageKey("toolUnRar.netdiskSourceUrl")) || "";
  } catch {
    // 浏览器禁用本地存储时仍可正常使用，只是不再记住上次网址。
  }
  if (!elements.netdiskSourceUrl.value) elements.netdiskSourceUrl.value = remembered;
  syncWebsiteAccountFromSource();
  if (data.connector?.state === "unchecked") {
    // 配置和历史先显示，WSL 唤醒与联网检查不阻塞页面和其他操作。
    refreshNetdiskConnector().catch(() => {});
  }
  if (showToast) toast("网盘配置和历史记录已刷新");
  return data;
}

async function refreshNetdiskConnector(force = false) {
  const key = JSON.stringify(readNetdiskSettings());
  elements.netdiskCheckStatusButton.disabled = true;
  fillNetdiskConnector({ state: "checking", message: "页面可正常操作，正在后台检查网盘连接" });
  if (netdiskStatusRequest?.key === key) return netdiskStatusRequest.promise;
  const revision = ++netdiskStatusRevision;
  const promise = (async () => {
    try {
      const connector = await api(`/api/netdisk/status${force ? "?refresh=1" : ""}`);
      // 切换连接配置或完成 OAuth 后，不再用旧请求覆盖新的登录状态。
      if (revision === netdiskStatusRevision && key === JSON.stringify(readNetdiskSettings())) {
        fillNetdiskConnector(connector);
      }
      return connector;
    } catch (error) {
      if (revision === netdiskStatusRevision && key === JSON.stringify(readNetdiskSettings())) {
        fillNetdiskConnector({ state: "error", message: error.message });
      }
      throw error;
    } finally {
      if (netdiskStatusRequest?.revision === revision) netdiskStatusRequest = null;
      elements.netdiskCheckStatusButton.disabled = netdiskBusy || Boolean(netdiskStatusRequest);
    }
  })();
  netdiskStatusRequest = { key, revision, promise };
  return promise;
}

async function saveNetdiskSettings(showToast = true) {
  const result = await api("/api/netdisk/settings", {
    method: "POST",
    body: JSON.stringify(readNetdiskSettings()),
  });
  fillNetdiskSettings(result.settings || {});
  fillNetdiskConnector(result.connector || {});
  if (showToast) toast(result.message);
  return result;
}

function stopNetdiskPolling() {
  if (netdiskPollTimer !== null) window.clearTimeout(netdiskPollTimer);
  netdiskPollTimer = null;
}

async function pollNetdiskTask() {
  if (!netdiskTaskId) return;
  try {
    const task = await api(
      `/api/netdisk/task?task_id=${encodeURIComponent(netdiskTaskId)}&after=${netdiskLastSequence}`,
    );
    (task.events || []).forEach(appendNetdiskTaskEvent);
    const latest = [...(task.events || [])].reverse().find((event) => event.total);
    if (latest) WorkspaceActivity.updateTransfer(`${latest.current || 0} / ${latest.total}`);
    netdiskLastSequence = Number(task.last_sequence) || netdiskLastSequence;
    if (task.summary) {
      elements.netdiskTaskTotal.textContent = String(task.summary.total || 0);
      elements.netdiskTaskSuccess.textContent = String(task.summary.succeeded || 0);
      elements.netdiskTaskFailed.textContent = String(task.summary.failed || 0);
      elements.netdiskTaskPending.textContent = String(task.summary.pending || 0);
    }
    if (["completed", "cancelled", "error"].includes(task.status)) {
      stopNetdiskPolling();
      netdiskTaskId = "";
      WorkspaceActivity.finish("netdisk-task-title");
      netdiskBusy = false;
      elements.netdiskCancelButton.disabled = true;
      elements.netdiskTransferButton.textContent = "转存选中链接";
      setNetdiskBusy(false);
      const failed = Number(task.summary?.failed) || 0;
      const pending = Number(task.summary?.pending) || 0;
      toast(
        failed || pending
          ? `转存结束：${failed} 项失败，${pending} 项待核验`
          : "网盘转存任务已结束，目标内容已核验",
        failed ? "error" : "neutral",
      );
      const overview = await api("/api/netdisk?check_connector=0");
      fillNetdiskConnector(overview.connector || {});
      renderNetdiskHistory(overview.history || {});
      return;
    }
  } catch (error) {
    if (netdiskTaskId && (error.network || (error.status === 502 && serviceOnline === false))) {
      WorkspaceActivity.updateTransfer("正在重新连接");
      netdiskPollTimer = window.setTimeout(pollNetdiskTask, 1800);
      return;
    }
    stopNetdiskPolling();
    netdiskTaskId = "";
    WorkspaceActivity.finish("netdisk-task-title");
    netdiskBusy = false;
    elements.netdiskCancelButton.disabled = true;
    elements.netdiskTransferButton.textContent = "转存选中链接";
    setNetdiskBusy(false);
    toast(error.message, "error");
    return;
  }
  netdiskPollTimer = window.setTimeout(pollNetdiskTask, 700);
}

function followNetdiskTask(taskId) {
  if (!taskId || netdiskTaskId) return;
  netdiskTaskId = taskId;
  netdiskLastSequence = 0;
  setNetdiskBusy(true);
  elements.netdiskTransferButton.textContent = "正在转存…";
  elements.netdiskCancelButton.disabled = false;
  WorkspaceActivity.updateTransfer("正在读取进度");
  stopNetdiskPolling();
  pollNetdiskTask();
}

elements.workspaceTabs.forEach((tab) => {
  WorkspaceTabs.link(tab, document.getElementById(tab.getAttribute("aria-controls")));
  tab.addEventListener("click", () => switchFeature(tab.dataset.workspaceTab));
});

elements.connectionRetryButton.addEventListener("click", () => {
  checkServiceHealth(true);
});

document.addEventListener("folder-path-copy", (event) => {
  copyText(event.detail.path, "完整路径已复制").catch((error) => toast(error.message, "error"));
});

elements.compactModeButton.addEventListener("click", () => {
  setCompactMode(!document.body.classList.contains("is-compact"));
});

elements.checkSevenZipButton.addEventListener("click", async () => {
  try {
    if (checkedSevenZipPath !== elements.sevenZipPath.value.trim()) {
      await saveConfiguration(false);
    }
    await loadBackendStatus(true);
  } catch (error) {
    fillBackendStatus({ available: false, message: error.message });
    toast(error.message, "error");
  }
});

[elements.historySearch, elements.historyStatusFilter, elements.historyDateFilter]
  .forEach((control) => {
    control.addEventListener("input", () => {
      if (extractionHistoryData) renderExtractionHistory(extractionHistoryData);
    });
    control.addEventListener("change", () => {
      if (extractionHistoryData) renderExtractionHistory(extractionHistoryData);
    });
  });

window.addEventListener("online", () => checkServiceHealth(true));
window.addEventListener("offline", () => {
  setConnectionState(false, "电脑当前处于离线状态；恢复网络后会自动重连本机服务。");
});

elements.quickNavigationButtons.forEach((button) => {
  button.addEventListener("click", () => {
    const target = document.querySelector(`#${button.dataset.scrollTarget}`);
    WorkspaceLayout.reveal(target);
  });
});

elements.scrollTopButton.addEventListener("click", () => {
  window.scrollTo({ top: 0, behavior: "smooth" });
});

async function scanNetdisk(resumeId = "") {
  if (netdiskBusy) return;
  const sourceUrl = elements.netdiskSourceUrl.value.trim();
  if (!resumeId && !sourceUrl) {
    toast("请输入要读取的网站地址", "error");
    elements.netdiskSourceUrl.focus();
    return;
  }
  setNetdiskBusy(true, "scan");
  setNetdiskScanState("正在读取", "running");
  netdiskScanId = "";
  netdiskLinks = [];
  elements.netdiskLinkCount.textContent = "0 个链接";
  renderNetdiskEmpty("正在安全读取网页", "仅解析 HTML 或纯文本，不执行网页脚本。请稍候…");
  try {
    if (!resumeId && passwordBookAddRequest) await passwordBookAddRequest;
    const result = await runWorkspaceOperation("/api/netdisk/scan", "netdisk-scan-progress", resumeId,
      { url: sourceUrl, force_refresh: elements.netdiskForceRefresh.checked });
    if (Number(result.password_book?.added) > 0) {
      await loadPasswordBook();
    }
    netdiskScanId = result.scan_id || "";
    try {
      window.localStorage.setItem(SshWorkspace.storageKey("toolUnRar.netdiskSourceUrl"), result.source_url || sourceUrl);
    } catch {
      // 浏览器禁用本地存储时忽略记忆失败。
    }
    elements.netdiskPageTitle.textContent = result.title || "网页未提供标题";
    const pageAddress = result.final_url || result.source_url || sourceUrl;
    const accountMeta = result.account_used
      ? `${pageAddress} · 已使用 ${result.account_origin} 的本地账号${result.dynamic_content_loaded ? " · 已读取动态下载数据" : ""}`
      : pageAddress;
    const cacheMeta = result.cache_hit
      ? ` · 来自本机缓存（${formatTimestamp(result.cached_at)}）`
      : (result.link_count ? " · 已写入本机永久缓存" : " · 未缓存无结果页面");
    elements.netdiskPageMeta.textContent = accountMeta + cacheMeta;
    elements.netdiskPageMeta.title = elements.netdiskPageMeta.textContent;
    elements.netdiskLinkCount.textContent = `${Number(result.link_count) || 0} 个链接`;
    renderNetdiskLinks(result.links);
    renderNetdiskHistory(result.history || {});
    elements.netdiskForceRefresh.checked = false;
    setNetdiskScanState(
      result.cache_hit
        ? (result.link_count ? "缓存命中" : "缓存无结果")
        : (result.link_count ? "识别完成" : "没有结果"),
      result.link_count ? "success" : "idle",
    );
    toast(result.message, result.link_count ? "neutral" : "error");
  } catch (error) {
    setNetdiskScanState("读取失败", "error");
    elements.netdiskPageTitle.textContent = "网站读取失败";
    elements.netdiskPageMeta.textContent = "请检查网址是否公开可访问，且不是本机或内网地址。";
    elements.netdiskPageMeta.removeAttribute("title");
    renderNetdiskEmpty("没有生成扫描结果", error.message);
    toast(error.message, "error");
  } finally {
    setNetdiskBusy(false, "scan");
    elements.netdiskScanButton.textContent = "读取并提取";
  }
}
elements.netdiskScanForm.addEventListener("submit", (event) => { event.preventDefault(); scanNetdisk(); });

elements.netdiskSourceUrl.addEventListener("change", syncWebsiteAccountFromSource);

elements.websiteAccountOrigin.addEventListener("change", () => {
  const normalized = websiteOrigin(elements.websiteAccountOrigin.value);
  if (normalized) elements.websiteAccountOrigin.value = normalized;
  const account = websiteAccounts.find((item) => item.origin === normalized);
  if (account) {
    elements.websiteAccountUsername.value = account.username || "";
    elements.websiteAccountAdapter.value = account.adapter || "b2_jwt";
    elements.websiteAccountState.textContent = "已安全保存";
    elements.websiteAccountState.dataset.state = "saved";
  } else {
    elements.websiteAccountState.textContent = "未配置";
    elements.websiteAccountState.dataset.state = "idle";
  }
  elements.websiteAccountPassword.value = "";
  elements.websiteAccountDeleteButton.disabled = netdiskBusy || !account;
});

elements.websiteAccountForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const origin = websiteOrigin(
    elements.websiteAccountOrigin.value || elements.netdiskSourceUrl.value,
  );
  if (!origin) {
    toast("网站账号只能绑定到有效的 HTTPS 地址", "error");
    return;
  }
  setNetdiskBusy(true);
  elements.websiteAccountState.textContent = "正在保存";
  elements.websiteAccountState.dataset.state = "checking";
  try {
    const result = await api("/api/netdisk/account", {
      method: "POST",
      body: JSON.stringify({
        origin,
        username: elements.websiteAccountUsername.value.trim(),
        password: elements.websiteAccountPassword.value,
        adapter: elements.websiteAccountAdapter.value,
      }),
    });
    elements.websiteAccountPassword.value = "";
    await loadWebsiteAccounts();
    elements.websiteAccountPanel.open = false;
    toast(result.message);
  } catch (error) {
    elements.websiteAccountState.textContent = "保存失败";
    elements.websiteAccountState.dataset.state = "error";
    toast(error.message, "error");
  } finally {
    setNetdiskBusy(false);
  }
});

elements.websiteAccountDeleteButton.addEventListener("click", async () => {
  const account = currentWebsiteAccount();
  if (!account) return;
  setNetdiskBusy(true);
  try {
    const result = await api("/api/netdisk/account/delete", {
      method: "POST",
      body: JSON.stringify({ origin: account.origin }),
    });
    await loadWebsiteAccounts();
    toast(result.message);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    setNetdiskBusy(false);
  }
});

elements.netdiskSelectAll.addEventListener("change", () => {
  elements.netdiskLinkList.querySelectorAll(".netdisk-link-select").forEach((item) => {
    item.checked = elements.netdiskSelectAll.checked;
  });
  updateNetdiskSelection();
});

elements.netdiskTaskLog.addEventListener("scroll", updateNetdiskLogPosition, { passive: true });
elements.netdiskTaskLog.addEventListener("workspace:resize", () => {
  // 仅在用户原本跟随最新记录时保持贴底，调整窗口不能抢走旧记录的阅读位置。
  if (netdiskLogFollowing) scrollNetdiskLogToEnd();
});
elements.netdiskLogJump.addEventListener("click", scrollNetdiskLogToEnd);

elements.netdiskSettingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  setNetdiskBusy(true);
  try {
    await saveNetdiskSettings(true);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    setNetdiskBusy(false);
  }
});

elements.netdiskCheckStatusButton.addEventListener("click", async () => {
  elements.netdiskCheckStatusButton.disabled = true;
  try {
    await saveNetdiskSettings(false);
    const connector = await refreshNetdiskConnector(true);
    toast(connector.message || "连接状态已刷新", connector.authenticated ? "neutral" : "error");
  } catch (error) {
    fillNetdiskConnector({ state: "error", message: error.message });
    toast(error.message, "error");
  } finally {
    elements.netdiskCheckStatusButton.disabled = netdiskBusy || Boolean(netdiskStatusRequest);
  }
});

elements.netdiskLoginButton.addEventListener("click", async () => {
  setNetdiskBusy(true);
  elements.netdiskLoginButton.textContent = "正在生成…";
  try {
    await saveNetdiskSettings(false);
    const result = await api("/api/netdisk/oauth/start", {
      method: "POST",
      body: JSON.stringify({}),
    });
    elements.netdiskOauthLink.href = result.auth_url;
    elements.netdiskOauthPanel.hidden = false;
    clearNetdiskOauthCode();
    elements.netdiskOauthLink.focus();
    toast(result.message || "百度 OAuth 授权链接已生成");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.netdiskLoginButton.textContent = "重新获取 OAuth 授权链接";
    setNetdiskBusy(false);
  }
});

elements.netdiskOauthCode.addEventListener("input", () => {
  const sanitized = elements.netdiskOauthCode.value
    .replace(/[^0-9A-Fa-f]/g, "")
    .slice(0, 32);
  if (sanitized !== elements.netdiskOauthCode.value) {
    elements.netdiskOauthCode.value = sanitized;
  }
  updateNetdiskOauthCodeState();
});

elements.netdiskOauthCodeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const authorizationCode = normalizedNetdiskOauthCode();
  if (!/^[0-9A-Fa-f]{32}$/.test(authorizationCode)) {
    toast("请粘贴百度授权页面显示的 32 位授权码", "error");
    return;
  }
  setNetdiskBusy(true);
  elements.netdiskOauthCompleteButton.textContent = "正在登录…";
  try {
    const result = await api("/api/netdisk/oauth/complete", {
      method: "POST",
      body: JSON.stringify({ authorization_code: authorizationCode }),
    });
    clearNetdiskOauthCode();
    elements.netdiskOauthPanel.hidden = true;
    netdiskStatusRevision += 1;
    fillNetdiskConnector(result.connector || {});
    toast(result.message || "百度网盘 OAuth 登录成功");
  } catch (error) {
    clearNetdiskOauthCode();
    elements.netdiskOauthCode.focus();
    toast(error.message, "error");
  } finally {
    elements.netdiskOauthCompleteButton.textContent = "完成 OAuth 登录";
    setNetdiskBusy(false);
  }
});

elements.netdiskTransferButton.addEventListener("click", async () => {
  const itemIds = selectedNetdiskIds();
  if (!netdiskScanId || !itemIds.length) return;
  setNetdiskBusy(true);
  elements.netdiskTransferButton.textContent = "正在转存…";
  elements.netdiskTaskLog.replaceChildren();
  scrollNetdiskLogToEnd();
  elements.netdiskTaskTotal.textContent = String(itemIds.length);
  elements.netdiskTaskSuccess.textContent = "0";
  elements.netdiskTaskFailed.textContent = "0";
  elements.netdiskTaskPending.textContent = "0";
  netdiskLastSequence = 0;
  try {
    await saveNetdiskSettings(false);
    const result = await api("/api/netdisk/transfer", {
      method: "POST",
      body: JSON.stringify({ scan_id: netdiskScanId, item_ids: itemIds }),
    });
    followNetdiskTask(result.task_id);
  } catch (error) {
    netdiskBusy = false;
    elements.netdiskTransferButton.textContent = "转存选中链接";
    setNetdiskBusy(false);
    toast(error.message, "error");
  }
});

elements.netdiskCancelButton.addEventListener("click", async () => {
  if (!netdiskTaskId) return;
  elements.netdiskCancelButton.disabled = true;
  try {
    await api("/api/netdisk/cancel", {
      method: "POST",
      body: JSON.stringify({ task_id: netdiskTaskId }),
    });
    toast("已请求停止后续分享链接，当前正在提交的项目会先结束");
  } catch (error) {
    elements.netdiskCancelButton.disabled = false;
    toast(error.message, "error");
  }
});

elements.netdiskRefreshHistoryButton.addEventListener("click", async () => {
  elements.netdiskRefreshHistoryButton.disabled = true;
  try {
    const overview = await api("/api/netdisk");
    fillNetdiskConnector(overview.connector || {});
    renderNetdiskHistory(overview.history || {});
    toast("网盘转存历史已刷新");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.netdiskRefreshHistoryButton.disabled = false;
  }
});

document.addEventListener("keydown", async (event) => {
  if (event.defaultPrevented || event.isComposing) return;
  const key = event.key.toLocaleLowerCase();
  if (event.altKey && !event.ctrlKey && !event.metaKey && ["1", "2", "3", "4"].includes(key)) {
    event.preventDefault();
    const targetTab = elements.workspaceTabs[Number(key) - 1];
    targetTab?.focus();
    switchFeature(["extract", "cleanup", "netdisk", "tools"][Number(key) - 1]);
    return;
  }

  if ((event.ctrlKey || event.metaKey) && key === "enter") {
    event.preventDefault();
    if (event.repeat || WorkspaceLayout.toolsOpen) return;
    const action = {
      extract: elements.startButton,
      cleanup: elements.scanCleanupButton,
      netdisk: elements.netdiskScanButton,
      tools: fileToolPrimaryAction(),
    }[activeFeatureName()];
    if (!action || action.disabled) {
      toast("当前操作暂不可执行，请先补全输入或等待任务结束");
      return;
    }
    action.click();
    return;
  }

  if (!(event.ctrlKey || event.metaKey) || key !== "s") return;
  event.preventDefault();
  if (event.repeat) return;
  if (extractionRunning || cleanupBusy || monitorBusy || netdiskBusy || folderToolBusy) {
    toast("任务运行期间暂不保存，请在当前操作结束后重试");
    return;
  }
  try {
    if (activeFeatureName() === "extract") {
      await window.RemoteExtraction?.flush();
      folderEditors.extract.commitDraft();
      if (passwordBookAddRequest) await passwordBookAddRequest;
      await saveConfiguration(false);
      toast("批量解压配置已保存；密码列表中的条目已自动保存");
    } else if (activeFeatureName() === "cleanup") {
      folderEditors.cleanup.commitDraft();
      await saveCleanupRules(false);
      const quarantinePath = elements.cleanupQuarantinePath.value.trim();
      if (quarantinePath && quarantinePath !== cleanupQuarantineDirectory) {
        await saveQuarantineSettings(false);
      }
      toast("垃圾清理规则和位置已保存");
    } else if (activeFeatureName() === "tools") {
      folderEditors.tools.commitDraft();
      await saveConfiguration(false);
      await saveFolderToolSettings();
      toast("文件工具配置已保存");
    } else {
      await saveNetdiskSettings(false);
      toast("网盘连接设置已保存");
    }
  } catch (error) {
    toast(error.message, "error");
  }
});

document.querySelectorAll(".picker-button").forEach((button) => {
  button.addEventListener("click", async () => {
    if (button.dataset.target === "remote-target-path") { window.RemoteExtraction?.browse(); return; }
    const target = document.querySelector(`#${button.dataset.target}`);
    const appendLines = button.dataset.appendLines === "true";
    const editor = folderEditorFor(target);
    const existingPaths = appendLines ? editor.activeValues : [];
    button.disabled = true;
    try {
      const pickOptions = {
        kind: button.dataset.kind,
        initial_path: appendLines ? existingPaths[existingPaths.length - 1] || "" : target.value,
      };
      const result = await NasIntegration.pick(pickOptions);
      if (result.path) {
        if (appendLines) {
          appendPathLine(target, result.path);
        } else {
          target.value = result.path;
        }
        if (elements.settingsForm.contains(target) || target === elements.targetPath || target === elements.folderToolTargets) {
          await saveConfiguration(false);
        } else if (target.form === elements.cleanupForm || elements.cleanupForm.contains(target)) {
          await saveCleanupRules(false);
        }
      }
    } catch (error) {
      toast(error.message, "error");
    } finally {
      button.disabled = button.dataset.target === "queue-targets" ? cleanupBusy : extractionRunning || cleanupBusy;
      updateFolderEditorControls();
    }
  });
});

async function saveConfiguration(showToast = true) {
  if (settingsAutoSaveTimer !== null) {
    window.clearTimeout(settingsAutoSaveTimer);
    settingsAutoSaveTimer = null;
  }
  // 同一页面串行提交配置；排队请求在真正发送时读取最新列表，避免旧保存覆盖新删除。
  const previous = settingsSaveRequest;
  const request = (previous ? previous.catch(() => {}) : Promise.resolve()).then(() => performConfigurationSave(showToast));
  settingsSaveRequest = request;
  try {
    return await request;
  } finally {
    if (settingsSaveRequest === request) settingsSaveRequest = null;
  }
}

async function performConfigurationSave(showToast) {
  const payload = readSettings();
  const payloadSnapshot = JSON.stringify(payload);
  setSaveState(elements.settingsSaveState, "正在保存…", "saving");
  try {
    const result = await api("/api/config", {
      method: "POST",
      body: payloadSnapshot,
    });
    if (JSON.stringify(readSettings()) === payloadSnapshot) {
      fillSettings(result.settings);
    }
    setSaveState(elements.settingsSaveState, "已保存", "saved");
    if (checkedSevenZipPath !== elements.sevenZipPath.value.trim()) {
      loadBackendStatus(false).catch(() => {
        // 7-Zip 状态组件会保留检测状态，网络错误由统一连接提示处理。
      });
    }
    if (showToast) toast(result.message);
    return result;
  } catch (error) {
    setSaveState(elements.settingsSaveState, "保存失败", "error");
    throw error;
  }
}

function scheduleSettingsAutoSave(delay = 850) {
  if (settingsAutoSaveTimer !== null) {
    window.clearTimeout(settingsAutoSaveTimer);
  }
  setSaveState(elements.settingsSaveState, "等待保存", "pending");
  settingsAutoSaveTimer = window.setTimeout(async () => {
    settingsAutoSaveTimer = null;
    if (extractionRunning || cleanupBusy) {
      scheduleSettingsAutoSave(1000);
      return;
    }
    try {
      await saveConfiguration(false);
    } catch {
      setSaveState(elements.settingsSaveState, "请检查配置", "error");
    }
  }, delay);
}

async function flushSharedFolderSave() {
  if (settingsAutoSaveTimer !== null || settingsSaveRequest) await saveConfiguration(false);
}

elements.saveButton.addEventListener("click", async () => {
  elements.saveButton.disabled = true;
  try {
    folderEditors.extract.commitDraft();
    await saveConfiguration(true);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.saveButton.disabled = extractionRunning;
  }
});

elements.settingsForm.addEventListener("input", (event) => {
  if (event.target.closest(".password-editor-field, .extension-editor")) return;
  scheduleSettingsAutoSave();
});

elements.settingsForm.addEventListener("change", (event) => {
  if (event.target.closest(".password-editor-field, .extension-editor")) return;
  scheduleSettingsAutoSave(250);
});

elements.junkSignatureSearch.addEventListener("input", applyJunkSignatureFilter);

elements.passwordStatisticsSearch.addEventListener("input", renderPasswordStatisticsList);
elements.refreshPasswordStatistics.addEventListener("click", async () => {
  try {
    await loadPasswordStatistics(true);
  } catch (error) {
    toast(error.message, "error");
  }
});
elements.savePasswordWeights.addEventListener("click", async () => {
  const inputs = [elements.passwordWeightTotal, elements.passwordWeightRecency, elements.passwordWeightRecent];
  if (inputs.some((input) => !input.value || !input.checkValidity())) {
    toast("请为三项权重填写 0 到 100 的数字", "error");
    return;
  }
  elements.savePasswordWeights.disabled = true;
  try {
    const result = await api("/api/password-stats", {
      method: "POST",
      body: JSON.stringify({ weights: {
        total: Number(elements.passwordWeightTotal.value),
        recency: Number(elements.passwordWeightRecency.value),
        recent: Number(elements.passwordWeightRecent.value),
      } }),
    });
    renderPasswordStatistics(result.statistics, true);
    toast(result.message);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.savePasswordWeights.disabled = false;
  }
});

async function addPasswordFromQuickInput() {
  if (passwordBookAdding || passwordBookAddRequest || extractionRunning) return;
  const password = elements.passwordQuickAddInput.value;
  if (password === "") {
    toast("请输入要添加的密码", "error");
    elements.passwordQuickAddInput.focus();
    return;
  }
  passwordBookAdding = true;
  passwordBookRevision += 1;
  updatePasswordAddControls();
  elements.passwordBookState.dataset.state = "dirty";
  elements.passwordBookState.textContent = "正在追加新密码，已有条目保持不变…";
  passwordBookAddRequest = (async () => {
    try {
      const result = await api("/api/password-book", {
        method: "POST",
        body: JSON.stringify({ passwords: [password] }),
      });
      fillPasswordBook(result, false);
      if (elements.passwordQuickAddInput.value === password) elements.passwordQuickAddInput.value = "";
      elements.passwordBookState.dataset.state = "saved";
      elements.passwordBookState.textContent = result.added ? "新密码已保存，下次解压任务会使用；已有密码保持不变" : "密码已存在，未重复添加";
      toast(result.added ? "密码已添加并自动保存" : "该密码已在密码本中，未重复添加");
      return result;
    } catch (error) {
      elements.passwordBookState.dataset.state = "error";
      elements.passwordBookState.textContent = "添加失败，输入已保留，可直接重试；已有密码保持不变";
      toast(error.message, "error");
      throw error;
    } finally {
      passwordBookAdding = false;
      passwordBookAddRequest = null;
      updatePasswordAddControls();
    }
  })();
  try {
    await passwordBookAddRequest;
  } catch {
    // 保留输入并由追加函数显示错误，按钮和回车事件不产生未处理异常。
  }
}

elements.passwordQuickAddButton.addEventListener("click", addPasswordFromQuickInput);
elements.passwordQuickAddInput.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.ctrlKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  addPasswordFromQuickInput();
});

elements.startButton.addEventListener("click", async () => {
  if (window.RemoteExtraction?.isRemote()) { await window.RemoteExtraction.start(); return; }
  elements.startButton.disabled = true;
  try {
    folderEditors.extract.commitDraft();
    folderEditors.extract.requireActive();
    if (passwordBookAddRequest) await passwordBookAddRequest;
    clearLog();
    resetSummary();
    setScanning();
    setRunning(true);
    setTaskState("正在运行", "running");
    setLiveLogActivity("正在准备任务", "running");
    lastSequence = 0;
    taskCurrent = 0;
    taskTotal = 0;
    const response = await api("/api/start", {
      method: "POST",
      body: JSON.stringify(readSettings()),
    });
    currentTaskId = response.task_id;
    WorkspaceLayout.showStartedProgress(document.querySelector(".task-status-strip"));
    loadExtractionHistory().catch(() => {});
    pollTask();
  } catch (error) {
    elements.progressBar.classList.remove("is-scanning");
    elements.progressBar.style.width = "0";
    setRunning(false);
    elements.startButton.disabled = cleanupBusy;
    setTaskState("无法开始", "error");
    setLiveLogActivity("启动失败", "error");
    appendLog(error.message, "error", { label: "启动失败" });
    toast(error.message, "error");
  }
});

elements.cancelButton.addEventListener("click", async () => {
  if (window.RemoteExtraction?.isRemote()) { await window.RemoteExtraction.cancel(); return; }
  if (!currentTaskId) return;
  elements.cancelButton.disabled = true;
  try {
    await api("/api/cancel", {
      method: "POST",
      body: JSON.stringify({ task_id: currentTaskId }),
    });
    setTaskState("正在停止", "running");
  } catch (error) {
    toast(error.message, "error");
    elements.cancelButton.disabled = false;
  }
});

elements.clearLogButton.addEventListener("click", () => {
  clearLog();
  showEmptyLog(
    "当前显示已清空",
    "SQLite 历史记录仍然保留，后续实时事件会继续显示。",
    "✓",
  );
  setLiveLogActivity(
    extractionRunning ? "任务仍在运行" : "显示已清空",
    extractionRunning ? "running" : "idle",
  );
});

elements.logFilterButtons.forEach((button) => {
  button.addEventListener("click", () => {
    selectLiveLogFilter(button.dataset.logFilter || "all");
  });
});

elements.logAutoFollow.addEventListener("change", () => {
  if (elements.logAutoFollow.checked) scrollLiveLogToLatest();
});

elements.refreshHistoryButton.addEventListener("click", async () => {
  try {
    await loadExtractionHistory(true);
  } catch (error) {
    toast(`解压历史加载失败：${error.message}`, "error");
  }
});

elements.monitorSelectAll.addEventListener("change", () => {
  Array.from(
    elements.monitorCandidateList.querySelectorAll(
      ".monitor-candidate-checkbox:not(:disabled)",
    ),
  )
    .filter(isVisibleRow)
    .forEach((checkbox) => {
      checkbox.checked = elements.monitorSelectAll.checked;
    });
  updateMonitorSelection();
});

elements.monitorSearch.addEventListener("input", applyMonitorFilters);
elements.monitorStatusFilter.addEventListener("change", applyMonitorFilters);

elements.saveMonitorButton.addEventListener("click", async () => {
  setMonitorBusy(true);
  try {
    await saveConfiguration(false);
    if (passwordBookAddRequest) await passwordBookAddRequest;
    const result = await api("/api/monitor/settings", {
      method: "POST",
      body: JSON.stringify({
        enabled: elements.monitorEnabled.checked,
        auto_extract: elements.monitorAutoExtract.checked,
        interval_seconds: Number(elements.monitorInterval.value),
      }),
    });
    fillFolderMonitor(result);
    toast(result.message);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    setMonitorBusy(false);
  }
});

async function scanMonitor(resumeId = "") {
  if (monitorBusy) return;
  setMonitorBusy(true);
  elements.monitorState.textContent = "正在检查";
  elements.monitorState.dataset.state = "running";
  try {
    if (!resumeId) {
      await saveConfiguration(false);
      WorkspaceLayout.closeTools();
    }
    const result = await runWorkspaceOperation("/api/monitor/scan", "monitor-progress", resumeId, {});
    fillFolderMonitor(result);
    const newCount = Number(result.scan_result?.changed_count) || 0;
    const readyCount = Number(result.scan_result?.pending_count) || 0;
    toast(`检查完成：新发现或变化 ${newCount} 个，本次稳定 ${readyCount} 个。`);
  } catch (error) {
    elements.monitorState.textContent = "检查失败";
    elements.monitorState.dataset.state = "error";
    toast(error.message, "error");
  } finally {
    setMonitorBusy(false);
  }
}
elements.scanMonitorButton.addEventListener("click", () => scanMonitor());

function attachMonitoredTask(taskId) {
  if (!taskId) return;
  clearLog();
  resetSummary();
  setScanning();
  setRunning(true);
  setTaskState("监控任务运行中", "running");
  setLiveLogActivity("监控任务已提交", "running");
  lastSequence = 0;
  taskCurrent = 0;
  taskTotal = 0;
  currentTaskId = taskId;
  pollTask();
}

elements.processMonitorButton.addEventListener("click", async () => {
  const itemIds = selectedMonitorIds();
  if (!itemIds.length || extractionRunning) return;
  setMonitorBusy(true);
  try {
    if (passwordBookAddRequest) await passwordBookAddRequest;
    const result = await api("/api/monitor/process", {
      method: "POST",
      body: JSON.stringify({ item_ids: itemIds }),
    });
    fillFolderMonitor(result);
    const processResult = result.process_result || {};
    if (processResult.started) {
      attachMonitoredTask(processResult.task_id);
      WorkspaceLayout.closeTools();
      WorkspaceLayout.showStartedProgress(document.querySelector(".task-status-strip"));
      toast(`已把 ${processResult.count} 个稳定压缩包交给解压任务。`);
    } else {
      toast(processResult.message || "暂时无法启动监控任务", "error");
    }
  } catch (error) {
    toast(error.message, "error");
  } finally {
    setMonitorBusy(false);
  }
});

elements.ignoreMonitorButton.addEventListener("click", async () => {
  const itemIds = selectedMonitorIds();
  if (!itemIds.length) return;
  setMonitorBusy(true);
  try {
    const result = await api("/api/monitor/ignore", {
      method: "POST",
      body: JSON.stringify({ item_ids: itemIds }),
    });
    fillFolderMonitor(result);
    toast(result.message);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    setMonitorBusy(false);
  }
});

elements.useExtractTargetButton.addEventListener("click", () => {
  try {
    const added = sharedFolderEditor.importFrom({
      values: legacyCleanupPaths.target_paths,
      disabledValues: legacyCleanupPaths.disabled_target_paths,
    });
    updateCleanupImport();
    toast(added ? `已导入 ${added} 个旧清理目录到全局共享列表` : "旧清理目录已在共享列表中");
  } catch (error) { toast(error.message, "error"); }
});

elements.pickLocalJunkSamplesButton.addEventListener("click", () => {
  pickLocalJunkSamples();
});

elements.saveQuarantineButton.addEventListener("click", async () => {
  try {
    await saveQuarantineSettings(true);
    await loadQuarantine();
  } catch {
    // 错误提示已由保存函数统一展示。
  }
});

switchLibraryView("samples");
elements.libraryViewTabs.forEach((tab) => {
  WorkspaceTabs.link(tab, document.getElementById(tab.getAttribute("aria-controls")));
  tab.addEventListener("click", () => {
    switchLibraryView(tab.dataset.libraryView);
  });
});

elements.refreshQuarantineButton.addEventListener("click", async () => {
  elements.refreshQuarantineButton.disabled = true;
  try {
    await loadQuarantine();
    toast("垃圾文件夹列表已刷新");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.refreshQuarantineButton.disabled = cleanupBusy;
  }
});

elements.openQuarantineButton.addEventListener("click", async () => {
  elements.openQuarantineButton.disabled = true;
  try {
    if (window.NasIntegration?.enabled) {
      await openDirectory(cleanupQuarantineDirectory);
      return;
    }
    const result = await api("/api/cleanup/quarantine/open", {
      method: "POST",
      body: JSON.stringify({}),
    });
    toast(result.message);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.openQuarantineButton.disabled = cleanupBusy || extractionRunning;
  }
});

elements.quarantineSelectAll.addEventListener("change", () => {
  Array.from(
    elements.quarantineItemList.querySelectorAll(".quarantine-item-checkbox"),
  )
    .filter(isVisibleRow)
    .forEach((checkbox) => {
      checkbox.checked = elements.quarantineSelectAll.checked;
    });
  updateQuarantineSelection();
});

elements.quarantineSearch.addEventListener("input", applyQuarantineFilters);
elements.quarantineStatusFilter.addEventListener("change", applyQuarantineFilters);

elements.saveRetentionButton.addEventListener("click", async () => {
  elements.saveRetentionButton.disabled = true;
  try {
    const result = await api("/api/cleanup/quarantine/settings", {
      method: "POST",
      body: JSON.stringify({
        retention_days: Number(elements.quarantineRetentionDays.value),
      }),
    });
    elements.quarantineRetentionDays.value = String(result.retention_days);
    toast(result.message);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.saveRetentionButton.disabled = cleanupBusy;
  }
});

elements.restoreQuarantineButton.addEventListener("click", async () => {
  const itemIds = selectedQuarantineIds(true);
  if (!quarantineSnapshotId || !itemIds.length) return;
  setCleanupBusy(true);
  try {
    const result = await api("/api/cleanup/quarantine/restore", {
      method: "POST",
      body: JSON.stringify({ snapshot_id: quarantineSnapshotId, item_ids: itemIds }),
    });
    fillQuarantineOverview(result.overview);
    if (result.failed) {
      toast(`已恢复 ${result.succeeded} 项，失败 ${result.failed} 项：${result.errors?.[0] || "请查看管理日志"}`, "error");
    } else {
      toast(`已恢复 ${result.succeeded} 项；遇到同名项目时已自动改名。`);
    }
  } catch (error) {
    quarantineSnapshotId = "";
    toast(`${error.message}。请刷新垃圾文件夹列表后重试。`, "error");
  } finally {
    setCleanupBusy(false);
  }
});

elements.deleteQuarantineButton.addEventListener("click", async () => {
  const itemIds = selectedQuarantineIds();
  if (!quarantineSnapshotId || !itemIds.length) return;
  setCleanupBusy(true);
  try {
    const result = await api("/api/cleanup/quarantine/delete", {
      method: "POST",
      body: JSON.stringify({ snapshot_id: quarantineSnapshotId, item_ids: itemIds }),
    });
    fillQuarantineOverview(result.overview);
    if (result.failed) {
      toast(`已删除 ${result.succeeded} 项，失败 ${result.failed} 项：${result.errors?.[0] || "请查看管理日志"}`, "error");
    } else {
      toast(`已永久删除 ${result.succeeded} 项，释放 ${formatBytes(result.deleted_size)}。`);
    }
  } catch (error) {
    quarantineSnapshotId = "";
    toast(`${error.message}。请刷新垃圾文件夹列表后重试。`, "error");
  } finally {
    setCleanupBusy(false);
  }
});

elements.purgeQuarantineButton.addEventListener("click", async () => {
  if (!quarantineSnapshotId || !quarantineItems.length) return;
  const days = Number(elements.quarantineRetentionDays.value) || 30;
  setCleanupBusy(true);
  try {
    const result = await api("/api/cleanup/quarantine/purge", {
      method: "POST",
      body: JSON.stringify({
        snapshot_id: quarantineSnapshotId,
        item_ids: quarantineItems.map((item) => item.id),
      }),
    });
    fillQuarantineOverview(result.overview);
    if (result.failed) {
      toast(`过期清理完成，成功 ${result.succeeded} 项，失败 ${result.failed} 项。`, "error");
    } else if (result.succeeded) {
      toast(`已清理 ${result.succeeded} 个过期项目，释放 ${formatBytes(result.deleted_size)}。`);
    } else {
      toast(`没有超过 ${days} 天的项目。`);
    }
  } catch (error) {
    quarantineSnapshotId = "";
    toast(`${error.message}。请刷新垃圾文件夹列表后重试。`, "error");
  } finally {
    setCleanupBusy(false);
  }
});

elements.uploadJunkSampleButton.addEventListener("click", () => {
  elements.junkSampleInput.click();
});

elements.junkSampleInput.addEventListener("change", () => {
  uploadJunkSamples(elements.junkSampleInput.files);
});

document.addEventListener("dragenter", (event) => {
  if (!isFileDrag(event)) return;
  event.preventDefault();
  fileDragDepth += 1;
  showGlobalFileDropOverlay(event);
});

document.addEventListener("dragover", (event) => {
  if (!isFileDrag(event)) return;
  event.preventDefault();
  if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
  showGlobalFileDropOverlay(event);
});

document.addEventListener("dragleave", (event) => {
  if (elements.globalFileDropOverlay.hidden) return;
  event.preventDefault();
  fileDragDepth = Math.max(0, fileDragDepth - 1);
  if (fileDragDepth === 0) hideGlobalFileDropOverlay();
});

document.addEventListener("drop", (event) => {
  const files = Array.from(event.dataTransfer?.files || []);
  if (!isFileDrag(event) && !files.length) return;
  event.preventDefault();
  hideGlobalFileDropOverlay();
  if (cleanupBusy || extractionRunning) {
    toast("当前任务正在占用文件处理，请结束后再拖入垃圾样本", "error");
    return;
  }
  showJunkSampleWorkspace();
  uploadJunkSamples(files);
});

document.addEventListener("dragend", hideGlobalFileDropOverlay);

elements.refreshJunkLogButton.addEventListener("click", async () => {
  elements.refreshJunkLogButton.disabled = true;
  try {
    await loadJunkLibrary(true);
    toast("样本库和清理日志已刷新");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.refreshJunkLogButton.disabled = cleanupBusy;
  }
});

function onCleanupSettingsInput(event) {
  if (event.target.form !== elements.cleanupForm && !elements.cleanupForm.contains(event.target)) return;
  if (event.target.closest(".pattern-editor, .folder-list-editor")) return;
  if (event.target.matches("[data-download-option]")) updateDownloadControls();
  scheduleCleanupAutoSave(event.type === "change" ? 250 : undefined);
}

document.addEventListener("input", onCleanupSettingsInput);
document.addEventListener("change", onCleanupSettingsInput);

elements.saveCleanupRulesButton.addEventListener("click", async () => {
  elements.saveCleanupRulesButton.disabled = true;
  try {
    folderEditors.cleanup.commitDraft();
    await saveCleanupRules(true);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    elements.saveCleanupRulesButton.disabled = cleanupBusy;
  }
});

async function scanCleanup(downloadOnly = false, resumeId = "", force = false, mediaOnly = false) {
  if (cleanupBusy || (!resumeId && extractionRunning)) return;
  if (!resumeId) {
    try { folderEditors.cleanup.commitDraft(); folderEditors.cleanup.requireActive(); } catch (error) { toast(error.message, "error"); return; }
  }
  setCleanupBusy(true);
  resetCleanupSnapshot();
  renderCleanupNotice("正在扫描目标路径", "发现结果后自动追加，可先预览和勾选；扫描完成后才能清理，不会修改任何文件。");
  setCleanupState("正在扫描", "running");
  elements.scanCleanupButton.textContent = "正在扫描…";
  try {
    // 预览前立即保存设置，避免防抖尚未提交就刷新页面导致开关恢复旧值。
    if (!resumeId) {
      await saveCleanupRules(false);
      await saveQuarantineSettings(false);
    }
    setCleanupNotices(["结果持续更新，可先预览和勾选；扫描完成后会复核列表，再开放清理。"], { running: true });
    const scan = await runWorkspaceOperation("/api/cleanup/scan", "cleanup-progress", resumeId,
      resumeId ? null : { ...readCleanupRules(), download_only: downloadOnly, media_only: mediaOnly, force_rescan: force }, renderCleanupScanProgress,
      () => scanCleanup(downloadOnly, "", true, mediaOnly));
    const media = scan.media_stats;
    if (mediaOnly && !media) throw new Error("当前工作台未支持广告与水印扫描，请更新服务后重新连接。");
    mediaOnly = Boolean(media);
    cleanupScanId = scan.scan_id;
    cleanupCandidates = Array.isArray(scan.candidates) ? scan.candidates : [];
    elements.cleanupTotalCount.textContent = String(scan.total_count || 0);
    elements.cleanupTotalSize.textContent = formatBytes(scan.total_size);
    renderCleanupCandidates(cleanupCandidates);
    const notices = [];
    if (scan.download_protected_count) notices.push(`已保护 ${scan.download_protected_count} 个正常合集成员或打包标记文件，不参与大小或重复推测；明确的名称规则和已学样本仍可命中。`);
    let mediaSummary = "";
    if (media) {
      mediaSummary = `已检查 ${media.videos} 段视频、${media.images} 张图片`;
      if (media.errors || media.skipped) mediaSummary += ` · ${media.errors + media.skipped} 项未检查`;
      notices.push("抽帧结果仅供参考，疑似广告和密集水印均需核对后手动勾选。");
      if (media.review?.length) notices.push("待复查清单只含读取失败且未变化的文件，最多 2,000 项。不会自动勾选或删除。");
    }
    if (!media && scan.download_count) notices.push(`发现 ${scan.download_count} 项下载附带候选，已默认全选；展开“预览识别依据”后可取消勾选需保留的项目。`);
    if (scan.truncated) notices.push("本次结果不完整：已达到盘点或候选数量上限，或调用方显式限制了读取预算；请查看说明并缩小目录后重试。");
    if (Array.isArray(scan.warnings)) notices.push(...scan.warnings.slice(0, 8));
    setCleanupNotices(notices, { media: mediaSummary, review: media?.review, truncated: scan.truncated, protectedCount: scan.download_protected_count,
      downloadCount: scan.download_count, warningCount: Array.isArray(scan.warnings) ? scan.warnings.length : 0 });
    if (scan.truncated) {
      setCleanupState("结果已截断", "error");
      toast("部分识别达到上限，请查看扫描说明并缩小目录后重试。", "error");
    } else if (cleanupCandidates.length) {
      const targetCount = Array.isArray(scan.target_paths)
        ? scan.target_paths.length
        : 1;
      setCleanupState(
        `发现 ${cleanupCandidates.length} 项 · ${targetCount} 个目录`,
        "success",
      );
    } else {
      if (media && scan.warnings?.length) {
        setCleanupState("部分未检查", "error");
        renderCleanupNotice("已检查的文件中没有命中", scan.warnings[0]);
      } else {
        setCleanupState(media ? "未发现明显广告或水印" : "未发现垃圾", "success");
      }
    }
    if (Array.isArray(scan.warnings) && scan.warnings.length) {
      toast(`扫描完成，有 ${scan.warnings.length} 条说明，详见扫描结果。`);
    }
    if (Array.isArray(scan.ignored_target_paths) && scan.ignored_target_paths.length) {
      toast(`已合并 ${scan.ignored_target_paths.length} 个重复覆盖的子目录。`);
    }
  } catch (error) {
    resetCleanupSnapshot();
    setCleanupState("扫描失败", "error");
    renderCleanupNotice("扫描没有完成", "请检查目标路径和垃圾特征后重试。当前没有可清理快照。");
    toast(error.message, "error");
  } finally {
    elements.scanCleanupButton.textContent = "扫描垃圾文件";
    setCleanupBusy(false);
    updateCleanupSelection();
  }
}

elements.scanCleanupButton.addEventListener("click", () => scanCleanup(false));
elements.previewDownloadJunk.addEventListener("click", () => scanCleanup(true));
elements.scanMediaButton.addEventListener("click", () => scanCleanup(false, "", false, true));

elements.cleanupSelectAll.addEventListener("change", () => {
  candidateCheckboxes().filter((checkbox) => !checkbox.closest(".candidate-item").hidden).forEach((checkbox) => {
    checkbox.checked = elements.cleanupSelectAll.checked;
    checkbox.dataset.userChoice = "true";
  });
  updateCleanupSelection();
});

elements.clearCleanupSelectionButton.addEventListener("click", () => {
  candidateCheckboxes().forEach((checkbox) => {
    checkbox.checked = false;
    checkbox.dataset.userChoice = "true";
  });
  updateCleanupSelection();
});

async function cleanSelected(resumeId = "") {
  const selectedIds = selectedCleanupIds();
  if (cleanupBusy || (!resumeId && (extractionRunning || !cleanupScanId || !selectedIds.length))) return;
  setCleanupBusy(true);
  setCleanupState("正在清理", "running");
  elements.cleanSelectedButton.textContent = "正在清理…";
  try {
    const summary = await runWorkspaceOperation("/api/cleanup/clean", "cleanup-progress", resumeId,
      { scan_id: cleanupScanId, selected_ids: selectedIds });
    renderCleanupResult(summary);
    cleanupScanId = "";
    cleanupCandidates = [];
    elements.cleanupSelectedCount.textContent = "0";
    elements.cleanupSelectAll.disabled = true;
    elements.clearCleanupSelectionButton.disabled = true;
    await Promise.all([loadJunkLibrary(true), loadQuarantine()]);
    if (summary.failed > 0) {
      setCleanupState("部分项目失败", "error");
      toast(`已清理 ${summary.moved} 项，失败 ${summary.failed} 项。`, "error");
    } else {
      setCleanupState("清理完成", "success");
      const removedDirectories = Array.isArray(summary.removed_empty_directories)
        ? summary.removed_empty_directories.length
        : 0;
      const emptyDirectoryNote = removedDirectories ? `；删除空目录 ${removedDirectories} 个` : "";
      toast(`已清理 ${summary.moved} 项；删除重复来源 ${Number(summary.duplicates_deleted) || 0} 项，同名改名 ${Number(summary.renamed) || 0} 项${emptyDirectoryNote}。`);
    }
  } catch (error) {
    resetCleanupSnapshot();
    renderCleanupNotice("本次扫描已失效", "为避免误操作，请重新扫描并再次选择待清理项目。");
    setCleanupState("清理失败", "error");
    toast(`${error.message}。请重新扫描后再试。`, "error");
  } finally {
    elements.cleanSelectedButton.textContent = "将选中项移入垃圾文件夹";
    setCleanupBusy(false);
    updateCleanupSelection();
  }
}
elements.cleanSelectedButton.addEventListener("click", () => cleanSelected());

function readFolderToolSettings() {
  return {
    target_paths: folderEditors.tools.values,
    disabled_target_paths: folderEditors.tools.disabledValues,
    ...readFolderToolOptions(),
  };
}

function readFolderToolOptions() {
  return {
    naming_mode: elements.folderToolNaming.value,
    conflict_mode: elements.folderToolConflict.value,
    recursive: elements.folderToolRecursive.checked,
  };
}

let workspacePreferencesAvailable = false;
let interfaceSettingsWrite = Promise.resolve();
let folderSettingsWrite = Promise.resolve();
let legacyFolderToolPaths = { target_paths: [], disabled_target_paths: [] };

function updateFolderToolImport() {
  const shared = new Set(folderEditors.tools.values.map(FolderListEditor.key));
  elements.folderToolImportSavedTargets.hidden = legacyFolderToolPaths.target_paths.every((path) => shared.has(FolderListEditor.key(path)));
}

function readBrowserPreference(key) {
  try { return window.localStorage.getItem(key); }
  catch { return null; }
}

function writeBrowserPreference(key, value) {
  try { window.localStorage.setItem(key, value); }
  catch { /* 旧版工作台仍可在当前页面中使用。 */ }
}

function saveFolderToolSettings(settings = readFolderToolOptions()) {
  if (!workspacePreferencesAvailable) {
    writeBrowserPreference(SshWorkspace.storageKey("toolUnRar.folderToolSettings"), JSON.stringify({ ...legacyFolderToolPaths, ...settings }));
    return Promise.resolve();
  }
  const body = JSON.stringify({ folder_tools: settings });
  folderSettingsWrite = folderSettingsWrite.catch(() => {}).then(() => api("/api/workspace-settings", {
    method: "POST", body, keepalive: body.length < 16000,
  }));
  return folderSettingsWrite;
}

function scheduleFolderToolSave() {
  saveFolderToolSettings().catch((error) => toast(error.message, "error"));
}

function invalidateFolderPreviews(message = "目录已更改，请重新扫描") {
  // 目录或开关变更后必须重新预览，不能执行旧范围中的移动操作。
  folderToolScanId = "";
  folderToolCandidates = [];
  renderFolderToolCandidates([]);
  elements.folderToolCount.textContent = "0 项";
  elements.folderToolCount.dataset.state = "idle";
  elements.folderToolState.textContent = message;
  elements.folderToolState.dataset.state = "idle";
  if (typeof invalidateLocalToolPreview === "function") invalidateLocalToolPreview();
  if (typeof invalidateFileAnalysis === "function") invalidateFileAnalysis();
}

function folderToolCheckboxes() {
  return Array.from(
    elements.folderToolList.querySelectorAll(".folder-tool-checkbox"),
  );
}

function selectedFolderToolIds() {
  return folderToolCheckboxes()
    .filter((checkbox) => checkbox.checked)
    .map((checkbox) => checkbox.value);
}

function updateFolderToolSelection() {
  const checkboxes = folderToolCheckboxes();
  const selected = checkboxes.filter((checkbox) => checkbox.checked).length;
  elements.folderToolSelection.textContent = `已选择 ${selected} 项`;
  elements.folderToolSelectAll.disabled = folderToolBusy || !checkboxes.length;
  elements.folderToolSelectAll.checked = Boolean(checkboxes.length) && selected === checkboxes.length;
  elements.folderToolSelectAll.indeterminate = selected > 0 && selected < checkboxes.length;
  elements.folderToolApply.disabled = folderToolBusy || analysisBusy || !folderToolScanId || selected === 0;
}

function renderFolderToolCandidates(candidates) {
  elements.folderToolList.replaceChildren();
  if (!candidates.length) {
    const empty = document.createElement("div");
    empty.className = "candidate-empty";
    const title = document.createElement("strong");
    title.textContent = "没有发现可提取的单文件夹";
    const detail = document.createElement("span");
    detail.textContent = "目录内只有一个普通文件或一个子文件夹时可提取；关闭目录、链接和程序管理目录不会处理。";
    empty.append(title, detail);
    elements.folderToolList.append(empty);
    updateFolderToolSelection();
    return;
  }
  const fragment = document.createDocumentFragment();
  candidates.forEach((candidate) => {
    const row = document.createElement("label");
    row.className = "candidate-item folder-tool-item";
    const select = document.createElement("span");
    select.className = "candidate-select";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "folder-tool-checkbox";
    checkbox.value = candidate.id;
    checkbox.checked = true;
    checkbox.addEventListener("change", updateFolderToolSelection);
    select.append(checkbox);
    const copy = document.createElement("span");
    copy.className = "candidate-copy folder-tool-copy";
    const title = document.createElement("strong");
    const directory = candidate.type === "directory";
    const levels = Math.max(1, Number(candidate.levels) || 1);
    title.textContent = `${directory ? "子文件夹" : "文件"} · ${candidate.source.split(/[\\/]/).pop() || candidate.source}`;
    const source = document.createElement("code");
    source.textContent = `${directory ? "原文件夹" : "原文件"}：${candidate.source}`;
    source.title = candidate.source;
    const destination = document.createElement("code");
    destination.textContent = `上移 ${levels} 级 → ${candidate.destination}`;
    destination.title = candidate.destination;
    copy.append(title, source, destination);
    const size = document.createElement("span");
    size.className = "candidate-size";
    size.textContent = `${directory ? "整体 " : ""}${formatBytes(candidate.size)}`;
    row.append(select, copy, size);
    fragment.append(row);
  });
  elements.folderToolList.append(fragment);
  updateFolderToolSelection();
}

function setFolderToolBusy(busy) {
  folderToolBusy = busy;
  elements.folderToolSaveSettings.disabled = busy;
  elements.folderToolNaming.disabled = busy;
  elements.folderToolConflict.disabled = busy;
  elements.folderToolRecursive.disabled = busy;
  updateWorkbenchTools();
  updateFolderToolSelection();
}

elements.folderToolSaveSettings.addEventListener("click", async () => {
  try {
    folderEditors.tools.commitDraft();
    await saveConfiguration(false);
    await saveFolderToolSettings();
    toast("文件工具配置已保存");
  } catch (error) {
    toast(error.message, "error");
  }
});

for (const control of [elements.folderToolNaming, elements.folderToolConflict, elements.folderToolRecursive]) {
  control.addEventListener("change", () => {
    invalidateFolderPreviews("整理方式已更改，请重新扫描");
    scheduleFolderToolSave();
  });
}

elements.folderToolImportSavedTargets.addEventListener("click", async () => {
  try {
    const added = folderEditors.tools.importFrom({
      values: legacyFolderToolPaths.target_paths,
      disabledValues: legacyFolderToolPaths.disabled_target_paths,
    });
    await saveConfiguration(false);
    const imported = { target_paths: [], disabled_target_paths: [] };
    await saveFolderToolSettings({ ...readFolderToolOptions(), ...imported });
    legacyFolderToolPaths = imported;
    updateFolderToolImport();
    if (added) toast(`已将 ${added} 个旧整理目录加入共享列表`);
  } catch (error) { toast(error.message, "error"); }
});

elements.folderToolSelectAll.addEventListener("change", () => {
  folderToolCheckboxes().forEach((checkbox) => {
    checkbox.checked = elements.folderToolSelectAll.checked;
  });
  updateFolderToolSelection();
});

async function scanFolderTool(resumeId = "", force = false) {
  if (folderToolBusy) return;
  if (!resumeId) {
    try { folderEditors.tools.commitDraft(); folderEditors.tools.requireActive(); } catch (error) { toast(error.message, "error"); return; }
  }
  setFolderToolBusy(true);
  elements.folderToolState.textContent = "正在扫描";
  elements.folderToolState.dataset.state = "running";
  elements.folderToolScan.textContent = "正在扫描…";
  elements.folderToolSummary.hidden = true;
  try {
    if (!resumeId) await flushSharedFolderSave();
    const payload = resumeId ? null : readFolderToolSettings();
    const result = await runWorkspaceOperation("/api/folder-tools/scan", "folder-tool-progress", resumeId,
      { ...payload, force_rescan: force }, null, () => scanFolderTool("", true));
    folderToolScanId = result.scan_id || "";
    folderToolCandidates = Array.isArray(result.candidates) ? result.candidates : [];
    renderFolderToolCandidates(folderToolCandidates);
    elements.folderToolCount.textContent = `${folderToolCandidates.length} 项`;
    elements.folderToolCount.dataset.state = folderToolCandidates.length ? "success" : "idle";
    elements.folderToolState.textContent = folderToolCandidates.length ? "扫描完成" : "没有结果";
    elements.folderToolState.dataset.state = folderToolCandidates.length ? "success" : "idle";
    if (payload) saveFolderToolSettings().catch((error) => toast(error.message, "error"));
    toast(`扫描完成，发现 ${folderToolCandidates.length} 个可提取文件夹`);
    if (result.warnings?.length) toast(`部分目录未参与预览：${result.warnings[0]}`, "neutral");
  } catch (error) {
    folderToolScanId = "";
    folderToolCandidates = [];
    renderFolderToolCandidates([]);
    elements.folderToolState.textContent = "扫描失败";
    elements.folderToolState.dataset.state = "error";
    toast(error.message, "error");
  } finally {
    elements.folderToolScan.textContent = "扫描可提取文件夹";
    setFolderToolBusy(false);
  }
}
elements.folderToolScan.addEventListener("click", () => scanFolderTool());

async function applyFolderTool(resumeId = "") {
  const selectedIds = selectedFolderToolIds();
  if (folderToolBusy || (!resumeId && (!folderToolScanId || !selectedIds.length))) return;
  setFolderToolBusy(true);
  elements.folderToolApply.textContent = "正在提取…";
  elements.folderToolState.textContent = "正在提取";
  elements.folderToolState.dataset.state = "running";
  if (resumeId) {
    const notice = document.createElement("div");
    notice.className = "candidate-empty";
    notice.textContent = "正在提取选中的文件和文件夹，完成后将在这里显示结果。";
    elements.folderToolList.replaceChildren(notice);
  }
  try {
    const result = await runWorkspaceOperation("/api/folder-tools/apply", "folder-tool-progress", resumeId,
      { scan_id: folderToolScanId, selected_ids: selectedIds });
    folderToolScanId = "";
    folderToolCandidates = [];
    elements.folderToolList.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "candidate-empty";
    const title = document.createElement("strong");
    title.textContent = `已提取 ${result.moved} 个项目`;
    const detail = document.createElement("span");
    detail.textContent = `跳过 ${result.skipped} 项，失败 ${result.failed} 项，自动改名 ${result.renamed} 项，覆盖 ${result.overwritten} 项。`;
    empty.append(title, detail);
    elements.folderToolList.append(empty);
    elements.folderToolCount.textContent = `${result.moved} 项完成`;
    elements.folderToolState.textContent = result.failed ? "部分失败" : "整理完成";
    elements.folderToolState.dataset.state = result.failed ? "error" : "success";
    toast(result.failed ? `整理完成，${result.failed} 项失败` : "单文件夹提取完成", result.failed ? "error" : "neutral");
  } catch (error) {
    folderToolScanId = "";
    elements.folderToolState.textContent = "执行失败";
    elements.folderToolState.dataset.state = "error";
    toast(`${error.message}。请重新扫描后再试。`, "error");
  } finally {
    elements.folderToolApply.textContent = "提取选中项目";
    setFolderToolBusy(false);
  }
}
elements.folderToolApply.addEventListener("click", () => applyFolderTool());

function applyFolderToolSettings(saved) {
  const sharedKeys = new Set(folderEditors.tools.values.map(FolderListEditor.key));
  const importable = parsePathLines(saved.target_paths || []).filter((path) => !sharedKeys.has(FolderListEditor.key(path)));
  const importableKeys = new Set(importable.map(FolderListEditor.key));
  legacyFolderToolPaths = {
    target_paths: importable,
    disabled_target_paths: parsePathLines(saved.disabled_target_paths || []).filter((path) => importableKeys.has(FolderListEditor.key(path))),
  };
  updateFolderToolImport();
  if (["file", "folder", "folder_file"].includes(saved.naming_mode)) elements.folderToolNaming.value = saved.naming_mode;
  if (["skip", "rename", "overwrite"].includes(saved.conflict_mode)) elements.folderToolConflict.value = saved.conflict_mode;
  if (typeof saved.recursive === "boolean") elements.folderToolRecursive.checked = saved.recursive;
  WorkspaceLayout.refreshViewport();
}

async function loadWorkspacePreferences() {
  const folderKey = SshWorkspace.storageKey("toolUnRar.folderToolSettings");
  const compact = readBrowserPreference("toolUnRar.compactMode");
  const feature = readBrowserPreference("toolUnRar.activeFeature");
  const interfaceDefaults = {};
  if (compact !== null) interfaceDefaults.compact = compact === "true";
  if (["extract", "cleanup", "netdisk", "tools"].includes(feature)) interfaceDefaults.active_feature = feature;
  let folderDefaults = {};
  try {
    const old = JSON.parse(readBrowserPreference(folderKey) || "{}");
    if (old && typeof old === "object" && !Array.isArray(old)) folderDefaults = old;
  } catch { /* 无法解析的浏览器设置不影响当前工作台。 */ }

  let preferences;
  try {
    preferences = await api("/api/workspace-settings");
    workspacePreferencesAvailable = true;
  } catch (error) {
    // 老版本远端没有此接口，保留该工作台原有的浏览器设置方式。
    if (error.status !== 404) throw error;
    workspacePreferencesAvailable = false;
    preferences = { folder_tools: folderDefaults, interface: interfaceDefaults };
  }

  const migration = {};
  if (workspacePreferencesAvailable) {
    if (!Object.keys(preferences.folder_tools).length && Object.keys(folderDefaults).length) {
      migration.folder_tools = folderDefaults;
    }
    const interfaceMigration = Object.fromEntries(Object.entries(interfaceDefaults)
      .filter(([key]) => !(key in preferences.interface)));
    if (Object.keys(interfaceMigration).length) migration.interface = interfaceMigration;
    if (Object.keys(migration).length) {
      try {
        preferences = await api("/api/workspace-settings", { method: "POST", body: JSON.stringify(migration) });
      } catch (error) {
        toast(`旧版设置迁移失败：${error.message}`, "error");
      }
    }
  }
  applyFolderToolSettings(preferences.folder_tools);
  setCompactMode(preferences.interface.compact !== false);
  const savedFeature = preferences.interface.active_feature;
  if (["extract", "cleanup", "netdisk", "tools"].includes(savedFeature)) switchFeature(savedFeature);
}

function featureLoaders(viewName) {
  return {
    extract: [
      loadPasswordBook,
      loadExtractionHistory,
      loadFolderMonitor,
      loadBackendStatus,
    ],
    cleanup: [loadCleanupRules, loadJunkLibrary, loadQuarantine],
    netdisk: [loadNetdiskOverview],
    tools: [],
  }[viewName] || [];
}

async function ensureFeatureLoaded(viewName, force = false) {
  if (!force && loadedFeatures.has(viewName)) return;
  if (loadingFeatures.has(viewName)) return loadingFeatures.get(viewName);
  const promise = (async () => {
    const results = await Promise.allSettled(
      featureLoaders(viewName).map((loader) => loader()),
    );
    const failures = results.filter((result) => result.status === "rejected");
    if (failures.length) {
      throw failures[0].reason;
    }
    loadedFeatures.add(viewName);
  })();
  loadingFeatures.set(viewName, promise);
  try {
    await promise;
  } finally {
    loadingFeatures.delete(viewName);
  }
}

async function loadWorkspaceSettings() {
  await SshWorkspace.initialize();
  await NasIntegration.initialize();
  if (!applicationStarted && !NasIntegration.enabled && await SshWorkspace.connectOnStartup()) return false;
  await loadConfiguration();
  await loadWorkspacePreferences();
  workspaceSettingsLoaded = true;
  return true;
}

async function loadApplication() {
  WorkspaceLayout.initialize();
  setCompactMode(true);
  switchFeature(activeFeatureName());
  try {
    if (!await loadWorkspaceSettings()) return;
  } catch (error) {
    setTaskState("配置加载失败", "error");
    setSaveState(elements.settingsSaveState, "加载失败", "error");
    toast(error.message, "error");
  }
  // 连接到最终运行位置后再接回任务，避免把本机任务显示在 SSH 工作台上。
  await pollWorkbenchQueue(true);
  await WorkspaceActivity.restore();
  applicationStarted = true;
  WorkspaceRunRecords.refresh();
  try {
    await ensureFeatureLoaded(activeFeatureName(), true);
  } catch (error) {
    toast(`${activeFeatureName() === "extract" ? "批量解压" : "当前功能"}加载失败：${error.message}`, "error");
  }
}

updateQuickNavigation();
loadQueuePathDraft();
updateFolderEditorControls();
document.addEventListener("DOMContentLoaded", loadApplication, { once: true });

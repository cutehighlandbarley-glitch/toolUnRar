// 在真实浏览器中检查滚动、窄屏、长路径和图标，仅使用隔离服务及模拟记录。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels, openWorkspaceTool, closeWorkspaceTool, openRunRecordDetails } = require("./ui_helpers.cjs");

const root = path.resolve(__dirname, "..");
const output = path.join(root, "build/ui-check");

async function checkLayout(page, label) {
  const problems = await page.evaluate(() => {
    const issues = [];
    if (document.documentElement.scrollWidth > innerWidth + 1) issues.push("页面出现横向溢出");
    document.querySelectorAll(".button, .quick-navigation, input, textarea, select").forEach((element) => {
      if (!element.getClientRects().length) return;
      const rectangle = element.getBoundingClientRect();
      if (rectangle.left < -1 || rectangle.right > innerWidth + 1) {
        issues.push(`${element.id || element.className} 超出窗口边缘`);
      }
    });
    return issues;
  });
  assert.deepEqual(problems, [], `${label}：${problems.join("；")}`);
}

async function checkPanelSpacing(page, label) {
  const problems = await page.evaluate(() => {
    const panels = [...document.querySelectorAll(".feature-view.is-active .panel")]
      .filter((element) => element.getClientRects().length);
    const expected = getComputedStyle(panels[0]);
    return panels.flatMap((panel) => {
      const style = getComputedStyle(panel);
      const name = panel.getAttribute("aria-labelledby") || panel.className;
      const issues = [];
      for (const side of ["Top", "Right", "Bottom", "Left"]) {
        if (Math.abs(parseFloat(style["padding" + side]) - parseFloat(expected["padding" + side])) > 1) {
          issues.push(`${name} 的 ${side} 留白不一致：${style[`padding${side}`]}，预期 ${expected["padding" + side]}`);
        }
      }
      const heading = panel.querySelector(":scope > .section-heading");
      if (heading && heading.getBoundingClientRect().left - panel.getBoundingClientRect().left + 1 < parseFloat(expected.paddingLeft)) {
        issues.push(`${name} 标题贴边`);
      }
      return issues;
    });
  });
  assert.deepEqual(problems, [], `${label}：${problems.join("；")}`);
}

async function checkPrimaryActions(page, feature, label) {
  const anchors = {
    extract: { "start-button": "target-path", "cancel-button": "target-path" },
    cleanup: { "scan-cleanup-button": "target-path", "preview-download-junk": "download-junk-enabled", "clean-selected-button": "cleanup-candidate-list" },
    netdisk: { "netdisk-scan-button": "netdisk-source-url", "netdisk-transfer-button": "netdisk-link-list" },
    tools: { "folder-tool-scan": "target-path", "folder-tool-apply": "folder-tool-list", "local-tools-scan": "target-path", "local-tools-apply": "local-tools-preview" },
  };
  const problems = await page.evaluate((mapping) => {
    const issues = [];
    for (const [id, anchorId] of Object.entries(mapping)) {
      const button = document.getElementById(id);
      const toolbar = button?.closest(".panel-primary-toolbar, [data-workspace-action-compact]");
      if (document.querySelectorAll("#" + id).length !== 1) issues.push(id + " 不唯一");
      if (!toolbar || !toolbar.closest(".panel")?.querySelector(":scope > .section-heading")) {
        issues.push(id + " 未在操作区");
        continue;
      }
      if (getComputedStyle(toolbar).position !== "static") issues.push(id + " 的操作栏悬浮");
      const anchor = toolbar.matches("[data-workspace-action-compact]") && id === "cancel-button"
        ? document.getElementById("progress-bar")
        : document.getElementById(anchorId);
      if (!anchor || !(button.compareDocumentPosition(anchor) & Node.DOCUMENT_POSITION_FOLLOWING)) issues.push(id + " 仍在输入或结果之后");
      const rect = button.getBoundingClientRect();
      if (rect.left < 0 || rect.right > innerWidth + 1 || button.scrollWidth > button.clientWidth + 1) issues.push(`${id} 未完整显示`);
    }
    if (mapping["netdisk-scan-button"] && document.getElementById("netdisk-scan-button").form?.id !== "netdisk-scan-form") issues.push("顶部提取按钮丢失表单绑定");
    return issues;
  }, anchors[feature]);
  assert.deepEqual(problems, [], `${label} 顶部主操作：${problems.join("；")}`);
  if ([1280, 360].includes(page.viewportSize().width)) {
    await page.locator(`#${feature}-view .panel-primary-toolbar`).first().screenshot({ path: path.join(output, `primary-actions-${feature}-${page.viewportSize().width}.png`) });
  }
}

async function checkTopNetdiskSubmit(page) {
  // 只截获表单事件，不提交解析、转存或任何外部网络请求。
  await page.evaluate(() => {
    window.primaryActionSubmitChecks = [];
    window.primaryActionSubmitListener = (event) => {
      event.preventDefault();
      event.stopImmediatePropagation();
      window.primaryActionSubmitChecks.push(event.submitter?.id);
    };
    document.getElementById("netdisk-scan-form").addEventListener("submit", window.primaryActionSubmitListener, true);
  });
  try {
    await page.locator("#netdisk-source-url").fill("https://example.com/ui-test");
    await page.locator("#netdisk-scan-button").click();
    await page.locator("#netdisk-source-url").press("Enter");
    assert.deepEqual(await page.evaluate(() => window.primaryActionSubmitChecks), ["netdisk-scan-button", "netdisk-scan-button"], "顶部提取按钮和网址回车都应提交同一表单");
  } finally {
    await page.evaluate(() => {
      document.getElementById("netdisk-scan-form").removeEventListener("submit", window.primaryActionSubmitListener, true);
      delete window.primaryActionSubmitListener;
      delete window.primaryActionSubmitChecks;
    });
  }
}

async function checkReadableDetails(page, selector, label) {
  const problems = await page.locator(selector).evaluateAll((elements) => elements.flatMap((element) => {
    if (!element.getClientRects().length) return [];
    const style = getComputedStyle(element);
    const issues = [];
    if (Number.parseFloat(style.fontSize) < 12) issues.push("详情字号小于 12 像素");
    if (style.whiteSpace === "nowrap" || style.textOverflow === "ellipsis") issues.push("长内容仍被强制省略");
    if (element.scrollWidth > element.clientWidth + 1) issues.push("详情未在卡片内完整换行");
    return issues;
  }));
  assert.deepEqual(problems, [], `${label}：${problems.join("；")}`);
}

async function checkMonitorWorkspace(page, label) {
  await page.evaluate(() => WorkspaceLayout.reveal(document.getElementById("monitor-title")));
  await page.evaluate(() => {
    // 只渲染监控快照，不启用监控或提交解压。
    const candidates = Array.from({ length: 6 }, (_, index) => ({
      id: `监控-${index}`, archive_path: `D:\\${"较长的待扫描文件夹\\".repeat(7)}${"较长的压缩包名称".repeat(4)}_${index}.7z`,
      state: index === 0 ? "observing" : "pending", actionable: index !== 0,
      file_size: 123456, detected_at: "2026-10-11T12:10:00+08:00", message: "测试文件已稳定，等待手动处理。",
    }));
    monitorCandidates = candidates;
    renderMonitorCandidates(candidates);
    renderMonitorEvents(candidates.map((item) => ({
      event_type: "ready", archive_path: item.archive_path, message: item.message,
      created_at: item.detected_at,
    })));
    document.querySelector(".monitor-events").open = true;
  });
  await checkLayout(page, `${label} 监控候选与事件`);
  await checkReadableDetails(page, ".monitor-candidate-copy code, .monitor-candidate-title strong", `${label} 监控完整路径`);
  await page.locator("#monitor-search").fill("_1.7z");
  assert.equal(await page.locator(".monitor-candidate-item:visible").count(), 1);
  await page.locator("#monitor-search").fill("");
  if ([1280, 360].includes(page.viewportSize().width)) {
    await page.locator(".monitor-panel").screenshot({ path: path.join(output, `monitor-${page.viewportSize().width}.png`) });
  }
}

async function checkNetdiskWorkspace(page, label) {
  await openRunRecordDetails(page, "netdisk");
  await page.evaluate(() => {
    // 分享地址只是用于排版的虚构文本，不请求网页或真实网盘。
    const shareUrl = `https://pan.baidu.com/s/1-${"UiTest".repeat(15)}`;
    renderNetdiskLinks([{ id: "示例链接", share_url: shareUrl, extraction_code: "a1b2", context: "用于验证说明文字和长网址的自动换行。".repeat(6) }]);
    renderNetdiskHistory({
      transfer_summary: { total: 1234, succeeded: 1000, failed: 200, pending: 34 },
      scan_summary: { total: 1000, active_cache: 1000 },
      transfers: [{ share_url: shareUrl, status: "success", message: "示例记录已完成目标内容核验", destination: "较长的网盘目录/".repeat(8),
        extraction_code: "a1b2", created_at: "2026-10-11T12:10:00+08:00", page_title: "测试页面" }],
      scans: [{ source_url: `https://example.com/${"较长的页面路径/".repeat(10)}`, link_count: 1, cache_active: true,
        links: [{ extraction_code: "a1b2" }], archive_passwords: ["较长的示例解压密码".repeat(10)], created_at: "2026-10-11T12:10:00+08:00" }],
    });
    document.querySelectorAll(".netdisk-history").forEach((element) => { element.open = true; });
    elements.netdiskTaskLog.replaceChildren();
    scrollNetdiskLogToEnd();
    for (let index = 1; index <= 18; index += 1) {
      appendNetdiskTaskEvent({ kind: index === 18 ? "failed" : "processing", share_url: shareUrl,
        message: `第 ${index} 条模拟记录`, total: 18, current: index, occurred_at: "2026-10-11T12:10:00+08:00" });
    }
  });
  await checkLayout(page, `${label} 网盘运行记录与历史`);
  await checkReadableDetails(page, ".netdisk-link-copy a, .netdisk-task-copy code, .netdisk-history-copy code", `${label} 网盘长网址`);
  await page.locator("#netdisk-task-log").evaluate((log) => { log.scrollTop = 0; });
  await page.waitForFunction(() => !netdiskLogFollowing);
  await page.evaluate(() => appendNetdiskTaskEvent({ kind: "info", message: "新增记录不能抢走旧记录的阅读位置。" }));
  assert.equal(await page.locator("#netdisk-task-log").evaluate((log) => log.scrollTop), 0);
  assert.equal(await page.locator("#netdisk-log-jump").isVisible(), true);
  await page.evaluate(() => {
    switchFeature("extract");
    appendNetdiskTaskEvent({ kind: "info", message: "后台新增记录也保留阅读状态。" });
    switchFeature("netdisk");
    WorkspaceLayout.showPane("results");
  });
  assert.equal(await page.locator("#netdisk-task-log").evaluate((log) => log.scrollTop), 0);
  await page.locator("#netdisk-log-jump").click();
  await page.evaluate(() => appendNetdiskTaskEvent({ kind: "success", message: "回到最新后继续自动跟随。" }));
  assert.equal(await page.locator("#netdisk-task-log").evaluate((log) => log.scrollHeight - log.clientHeight - log.scrollTop < 2), true);
  assert.equal(await page.locator("#netdisk-log-jump").isVisible(), false);
  await page.evaluate(() => {
    // 滚动事件尚未进入事件循环时，同步到达的新记录也不能抢走阅读位置。
    elements.netdiskTaskLog.scrollTop = 0;
    appendNetdiskTaskEvent({ kind: "info", message: "验证滚动事件与新记录同时到达的情况。" });
  });
  assert.equal(await page.locator("#netdisk-task-log").evaluate((log) => log.scrollTop), 0);
  await page.locator("#netdisk-log-jump").click();
  await page.evaluate(() => {
    switchFeature("extract");
    appendNetdiskTaskEvent({ kind: "info", message: "自动跟随开启时在后台新增记录。" });
    switchFeature("netdisk");
    WorkspaceLayout.showPane("results");
  });
  assert.equal(await page.locator("#netdisk-task-log").evaluate((log) => log.scrollHeight - log.clientHeight - log.scrollTop < 2), true);
  if ([1280, 360].includes(page.viewportSize().width)) {
    await page.locator(".netdisk-task-panel").screenshot({ path: path.join(output, `netdisk-records-${page.viewportSize().width}.png`) });
  }
}

async function checkFolderTools(page, label) {
  await page.evaluate(() => renderFolderToolCandidates([{ id: "预览示例", size: 123456,
    source: `D:\\${"较长的源文件夹\\".repeat(12)}示例.txt`,
    destination: `D:\\${"较长的目标文件夹\\".repeat(12)}示例.txt`,
  }]));
  await checkLayout(page, `${label} 文件工具移动预览`);
  await checkReadableDetails(page, ".folder-tool-copy code", `${label} 整理预览完整路径`);
  const requests = [];
  const listener = (request) => {
    const endpoint = new URL(request.url()).pathname;
    if (request.method() === "POST" && !["/api/config", "/api/workspace-settings", "/api/cleanup/rules"].includes(endpoint)) requests.push(endpoint);
  };
  page.on("request", listener);
  try {
    await page.locator("#target-path-add-input").fill("D:\\界面测试目录\nD:\\界面测试目录");
    await page.locator("#target-path-add-input").press("Enter");
    await openWorkspaceTool(page, "folder-processing-settings");
    await page.locator("#folder-tool-naming").selectOption("folder_file");
    await page.locator("#folder-tool-conflict").selectOption("rename");
    await page.locator("#folder-tool-save-settings").click();
    await page.waitForFunction(async () => (await api("/api/workspace-settings")).folder_tools.conflict_mode === "rename");
    await page.locator("#folder-tool-conflict").selectOption("skip");
    await page.keyboard.press("Control+s");
    await page.waitForFunction(async () => (await api("/api/workspace-settings")).folder_tools.conflict_mode === "skip");
    await page.evaluate(() => flushSharedFolderSave());
    const stored = await page.evaluate(async () => (await api("/api/workspace-settings")).folder_tools);
    assert.equal(stored.naming_mode, "folder_file");
    const saved = await page.evaluate(async () => (await api("/api/config")).target_paths);
    assert.equal(saved.filter(value => value === "D:\\界面测试目录").length, 1);
    assert.deepEqual(await page.evaluate(() => folderEditors.tools.values), saved);
    assert.deepEqual(requests, [], `${label} 文件工具保存不能调用网盘设置或提交文件操作`);
  } finally {
    page.off("request", listener);
  }
}

async function checkJunkLibrary(page, label) {
  await openWorkspaceTool(page, "junk-library-panel");
  await page.evaluate(() => {
    // 只渲染虚构样本和记录，不上传、移动、删除或学习真实文件。
    const signatures = Array.from({ length: 8 }, (_, index) => ({
      id: `示例-${index}`, sample_name: `${index === 0 ? "较长的垃圾文件样本名称".repeat(5) : "说明文档"}_${index}.txt`,
      extension: ".txt", file_size: 12345, sha256: "1a".repeat(32),
      upload_count: 1, match_count: index + 1,
    }));
    const logs = signatures.map((item, index) => ({
      source_path: `D:\\下载目录\\多层文件夹\\${item.sample_name}`,
      destination_path: `D:\\本地工具\\junk_files\\${item.sample_name}`,
      status: index === 2 ? "failed" : "success", action: index === 1 ? "duplicate_deleted" : "moved",
      file_size: item.file_size, matched_rule: "样本库精确特征",
      completed_at: "2026-10-11T00:10:00+08:00",
      message: index === 2 ? "示例失败原因，仅用于验证显示。" : "示例操作已完成。",
    }));
    fillJunkLibrary({ signatures, logs, signature_count: 8, quarantine_directory: "D:\\本地工具\\junk_files" });
    fillQuarantineOverview({ directory: "D:\\本地工具\\junk_files", total_count: 1, total_size: 12345, restorable_count: 1,
      oldest_at: "2026-10-11T12:10:00+08:00", retention_days: 30,
      items: [{ id: "隔离示例", name: "较长的隔离项目名称".repeat(8) + ".txt", kind: "file", size: 12345, restorable: true,
        original_path: `D:\\${"较长的原文件夹\\".repeat(12)}说明.txt`, destination_path: "D:\\本地工具\\junk_files\\说明.txt",
        modified_at: "2026-10-11T12:10:00+08:00" }],
      management_logs: [{ action: "restore", item_path: "D:\\较长的隔离项目名称.txt", message: "仅用于测试的虚构管理日志。", created_at: "2026-10-11T12:10:00+08:00" }],
    });
    elements.junkSignatureList.scrollTop = 0;
    elements.junkLogList.scrollTop = 0;
  });
  await checkPanelSpacing(page, `${label} 样本库主面板`);
  await checkLayout(page, `${label} 样本与长文件名`);
  const tabbed = await page.locator(".library-view-tabs").isVisible();
  if (!tabbed) {
    await checkReadableDetails(page, ".quarantine-item-copy code, .quarantine-item-title strong", `${label} 隔离记录完整路径`);
  }
  if (tabbed) {
    for (const view of ["quarantine", "samples"]) {
      await page.locator(`[data-library-view="${view}"]`).click();
      await checkLayout(page, `${label} 样本库 ${view}`);
      if (view === "quarantine") {
        await checkReadableDetails(page, ".quarantine-item-copy code, .quarantine-item-title strong", `${label} 隔离记录完整路径`);
        if (page.viewportSize().width === 360) {
          await page.locator("#library-quarantine-panel").screenshot({ path: path.join(output, "quarantine-mobile.png") });
        }
      }
    }
  }
  const searchHeading = await page.locator(".signature-list-heading").boundingBox();
  assert.ok(searchHeading.height < 120, `${label} 搜索栏不能因横向弹性尺寸制造大块空白`);
  if (page.viewportSize().width === 1280) {
    await page.locator(".cleanup-library-panel").screenshot({ path: path.join(output, "junk-library-desktop.png") });
  }
  if (page.viewportSize().width === 360) {
    await page.locator(".cleanup-library-panel").screenshot({ path: path.join(output, "junk-library-mobile.png") });
  }
}

async function seedLogs(page) {
  await page.evaluate(() => {
    // 只渲染示例记录，不提交任务，不扫描、移动或删除任何文件。
    elements.eventLog.replaceChildren();
    elements.logAutoFollow.checked = false;
    document.querySelector(".task-panel").classList.add("is-running");
    for (let index = 1; index <= 18; index += 1) {
      const name = `课件_${String(index).padStart(3, "0")}.tar`;
      appendArchiveResult({
        archive_path: `F:\\Downloads\\BaiduNetdiskDownload\\B-127\\${name}`,
        output_directory: `F:\\Downloads\\BaiduNetdiskDownload\\B-127\\课件_${index}`,
        status: index === 18 ? "failed" : "success", attempts: index === 18 ? 3 : 1,
        deleted_count: 0, completed_at: "2026-10-10T22:31:00+08:00",
        message: index === 18 ? "密码本中的密码均未通过校验，请补充正确密码。" : "解压成功（无密码）",
      }, index, 18);
    }
    elements.eventLog.scrollTop = 0;
  });
}

async function checkPasswordStatistics(page, label) {
  // 测试服务只使用临时密码本，以下追加不会改动真实配置。
  await page.evaluate(() => WorkspaceLayout.reveal(document.getElementById("configuration-title")));
  await page.locator("#configuration-title").scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => api("/api/password-book"));
  assert.equal(before.mode, "append_only");
  assert.equal(await page.locator("#password-book-content, #save-password-book-button").count(), 0);
  const first = page.locator(".password-statistics-row").first();
  assert.equal(await first.locator(".password-statistics-value").textContent(), "中文密码");
  assert.equal(await first.locator('[data-metric="count"] dt').textContent(), "累计成功解压次数");
  assert.equal(await first.locator('[data-metric="count"] dd').textContent(), "2 次");
  assert.equal(await first.locator('[data-metric="time"] dt').textContent(), "上次成功解压时间");
  const recorded = before.statistics.entries.find((entry) => entry.password === "中文密码");
  assert.equal(await first.locator("time").getAttribute("datetime"), recorded.last_success_at);
  assert.match(await first.locator("time").textContent(), /^\d{4}\/\d{2}\/\d{2} \d{2}:\d{2}:\d{2}$/);
  assert.ok((await first.textContent()).includes("距上次成功 1 个"));
  assert.equal(await page.locator(".password-statistics-row").count(), before.count);
  assert.equal(await page.locator('.password-statistics-row [data-metric="count"]').count(), before.count);
  assert.equal(await page.locator('.password-statistics-row [data-metric="time"]').count(), before.count);
  const unused = page.locator(".password-statistics-row").filter({ has: page.locator(".password-statistics-value", { hasText: /^普通密码$/ }) });
  assert.equal(await unused.locator('[data-metric="count"] dd').textContent(), "0 次");
  assert.equal(await unused.locator('[data-metric="time"] dd').textContent(), "暂无成功记录");
  assert.equal(await unused.locator("time").count(), 0);
  await checkReadableDetails(page, ".password-success-field dd", `${label} 密码成功次数与时间完整显示`);
  // 只模拟统计快照更新和异常，不触发真实解压或修改统计数据库。
  const updatedTime = "2026-10-11T00:03:04.000Z";
  await page.evaluate(({ snapshot, timestamp }) => {
    renderPasswordStatistics({ ...snapshot, entries: snapshot.entries.map((entry) => entry.password === "中文密码"
      ? { ...entry, success_count: 3, last_success_at: timestamp } : entry) });
  }, { snapshot: before.statistics, timestamp: updatedTime });
  assert.equal(await first.locator('[data-metric="count"] dd').textContent(), "3 次");
  assert.equal(await first.locator("time").getAttribute("datetime"), updatedTime);
  assert.equal(await first.locator("time").textContent(), "2026/10/11 08:03:04");
  for (const [timestamp, expected] of [["", "时间未记录"], ["无效时间", "时间记录无效"]]) {
    await page.evaluate(({ snapshot, timestamp }) => {
      renderPasswordStatistics({ ...snapshot, entries: snapshot.entries.map((entry) => entry.password === "中文密码"
        ? { ...entry, last_success_at: timestamp } : entry) });
    }, { snapshot: before.statistics, timestamp });
    assert.equal(await first.locator('[data-metric="time"] dd').textContent(), expected);
    assert.equal(await first.locator("time").count(), 0);
  }
  await page.evaluate(() => renderPasswordStatistics({ entries: [], error: "模拟统计读取失败" }));
  assert.equal(await page.locator('.password-success-field dd').filter({ hasText: /^统计暂不可用$/ }).count(), before.count * 2);
  assert.equal(await page.locator('.password-success-field dd').filter({ hasText: /^0 次$/ }).count(), 0);
  await page.evaluate((snapshot) => renderPasswordStatistics(snapshot), before.statistics);
  assert.equal(await page.locator("#password-statistics-list").evaluate((element) => element.tagName), "OL");
  assert.equal(await page.locator(".password-statistics-row input, .password-statistics-row textarea, .password-statistics-row [contenteditable=true]").count(), 0);
  assert.equal(await page.locator(".password-statistics-row").first().evaluate((element) => element.tagName), "LI");
  assert.equal(await page.locator("#password-statistics-list script").count(), 0,
    `${label} 密码应按普通文本渲染`);
  await page.locator("#password-statistics-search").fill("带 空格");
  assert.equal(await page.locator(".password-statistics-row").count(), 1);
  await page.locator("#password-statistics-search").fill("");
  await page.evaluate(() => {
    // 只核对传入剪贴板的示例文本，不改动用户剪贴板。
    window.uiOriginalCopyText = copyText;
    copyText = async (value) => { window.uiCopiedPassword = value; return true; };
  });
  await first.locator(".password-copy-button").click();
  assert.equal(await page.evaluate(() => window.uiCopiedPassword), "中文密码");
  await page.evaluate(() => { copyText = window.uiOriginalCopyText; });
  await page.locator("#password-weight-settings summary").click();
  await checkLayout(page, `${label} 密码统计及权重展开`);
  await page.locator("#password-quick-add-input").fill("尚未提交的新密码");
  await page.locator("#password-weight-recency").fill("60");
  await page.locator("#refresh-password-statistics").click();
  await page.waitForFunction(() => passwordStatisticsRequest === null);
  assert.equal(await page.locator("#password-quick-add-input").inputValue(), "尚未提交的新密码",
    `${label} 列表刷新不能覆盖正在输入的新密码`);
  assert.equal(await page.locator("#password-weight-recency").inputValue(), "60",
    `${label} 统计刷新不能覆盖尚未保存的权重`);
  await page.locator("#save-password-weights").click();
  await page.waitForFunction(() => passwordStatisticsData?.weights?.recency === 60);
  const stored = await page.evaluate(() => api("/api/password-stats"));
  assert.equal(stored.weights.recency, 60);
  assert.equal(stored.total_successes, 3);
  assert.equal(await page.locator("#password-quick-add-input").inputValue(), "尚未提交的新密码");
  // 恢复临时测试设置，保证五种尺寸下的检查相互独立。
  await page.locator("#password-weight-recency").fill("45");
  await page.locator("#save-password-weights").click();
  await page.waitForFunction(() => passwordStatisticsData?.weights?.recency === 45);
  await page.locator("#password-quick-add-input").fill(` 首尾空格 ${label} `);
  await page.locator("#password-quick-add-input").press("Enter");
  await page.waitForFunction(() => passwordBookAddRequest === null);
  const added = await page.evaluate(() => api("/api/password-book"));
  assert.equal(added.count, before.count + 1);
  assert.ok(added.content.startsWith(before.content), `${label} 追加不能覆盖已有条目`);
  assert.ok(added.passwords.some((entry) => entry.password === ` 首尾空格 ${label} `));
  assert.equal(await page.locator("#password-quick-add-input").inputValue(), "");
  await page.locator("#password-quick-add-input").fill(` 首尾空格 ${label} `);
  await page.locator("#password-quick-add-button").click();
  await page.waitForFunction(() => passwordBookAddRequest === null);
  assert.equal((await page.evaluate(() => api("/api/password-book"))).count, added.count);
  const failAddition = async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: "模拟保存失败" }) });
  };
  await page.route("**/api/password-book", failAddition);
  try {
    await page.locator("#password-quick-add-input").fill("失败后保留输入");
    await page.locator("#password-quick-add-button").click();
    await page.waitForFunction(() => passwordBookAddRequest === null);
    assert.equal(await page.locator("#password-quick-add-input").inputValue(), "失败后保留输入");
    assert.equal(await page.locator(".password-statistics-row").count(), added.count);
  } finally {
    await page.unroute("**/api/password-book", failAddition);
  }
  let releaseRefresh;
  const release = new Promise((resolve) => { releaseRefresh = resolve; });
  let captureRefresh;
  const captured = new Promise((resolve) => { captureRefresh = resolve; });
  const delayRefresh = async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    const body = await response.text();
    captureRefresh();
    await release;
    await route.fulfill({ response, body });
  };
  await page.route("**/api/password-book", delayRefresh);
  try {
    await page.evaluate(() => { window.uiPendingPasswordRefresh = loadPasswordStatistics(); });
    await captured;
    await page.locator("#password-quick-add-input").fill(`刷新期间新增 ${label}`);
    await page.locator("#password-quick-add-button").click();
    await page.waitForFunction(() => passwordBookAddRequest === null);
    releaseRefresh();
    await page.evaluate(() => window.uiPendingPasswordRefresh);
    assert.equal(await page.locator(".password-statistics-row").count(), added.count + 1,
      `${label} 旧刷新响应不能覆盖已追加的密码`);
  } finally {
    releaseRefresh();
    await page.unroute("**/api/password-book", delayRefresh);
  }
  await page.locator("#password-quick-add-input").fill("");
  await checkLayout(page, `${label} 只读密码列表`);
  if ([1280, 360].includes(page.viewportSize().width)) {
    await page.locator(".password-editor-field").screenshot({
      path: path.join(output, `password-statistics-${page.viewportSize().width}.png`),
    });
  }
  await page.locator("#password-weight-settings summary").click();
  await page.evaluate(() => { document.documentElement.style.scrollBehavior = "auto"; scrollTo(0, 0); });
}

async function main() {
  fs.mkdirSync(output, { recursive: true });
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py"], { cwd: root, windowsHide: true });
  let diagnostics = "";
  fixture.stderr.on("data", (chunk) => { diagnostics += chunk.toString(); });
  const exit = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timeout = setTimeout(() => reject(new Error(`测试服务未就绪：${diagnostics}`)), 15000);
      lines.once("line", (line) => { clearTimeout(timeout); lines.close(); resolve(line.trim()); });
      fixture.once("error", reject);
      fixture.once("exit", () => { clearTimeout(timeout); reject(new Error(`测试服务已退出：${diagnostics}`)); });
    });
    assert.ok(url.startsWith("http://127.0.0.1:"), "只允许本机测试服务");
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce", timezoneId: "Asia/Shanghai" });
    await context.route("**/*", (route) => {
      // 测试不访问外部网站，即使页面出现回归也不触发真实 OAuth 或网盘调用。
      if (route.request().url().startsWith(url)) return route.continue();
      return route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const viewports = [
      { width: 1440, height: 900, desktop: true },
      { width: 1280, height: 800, desktop: true },
      { width: 900, height: 620, desktop: true },
      { width: 640, height: 850, desktop: false },
      { width: 360, height: 780, desktop: false },
    ];
    for (const viewport of viewports) {
      await page.setViewportSize(viewport);
      await page.goto(url + (viewport.desktop ? "?desktop=1" : ""));
      await page.waitForFunction(() => applicationStarted);
      await page.evaluate(() => switchFeature("extract"));
      await page.waitForFunction(() => applicationStarted && loadedFeatures.has("extract"));
      await expandSecondaryPanels(page);
      const label = `${viewport.width}×${viewport.height}`;
      for (const feature of ["extract", "cleanup", "netdisk", "tools"]) {
        await page.evaluate(async (name) => { switchFeature(name); await ensureFeatureLoaded(name); }, feature);
        await checkLayout(page, `${label} ${feature}`);
        await checkPanelSpacing(page, `${label} ${feature}`);
        await checkPrimaryActions(page, feature, `${label} ${feature}`);
        if (feature === "netdisk" && viewport.width === 1280) await checkTopNetdiskSubmit(page);
        if (feature === "extract") await checkMonitorWorkspace(page, label);
        if (feature === "cleanup") await checkJunkLibrary(page, label);
        if (feature === "netdisk") await checkNetdiskWorkspace(page, label);
        if (feature === "tools") await checkFolderTools(page, label);
        await closeWorkspaceTool(page);
      }
      await page.evaluate(() => {
        switchFeature("extract");
        // 首屏检查排除之前保存测试产生的临时提示，不改变真实页面布局。
        elements.toastRegion.replaceChildren();
        document.documentElement.style.scrollBehavior = "auto";
        scrollTo(0, 0);
      });
      const positioned = await page.evaluate(() => [".quick-navigation", ".task-status-strip", ".connection-banner"]
        .filter((selector) => getComputedStyle(document.querySelector(selector)).position !== "static"));
      assert.deepEqual(positioned, [], `${label} 不允许主操作区悬浮`);
      const icon = await page.locator(".brand-mark img").evaluate((image) => image.complete && image.naturalWidth > 0);
      assert.equal(icon, true, `${label} 应正确加载自定义图标`);
      const progress = await page.locator("#start-button").boundingBox();
      if (progress.y < 0 || progress.y + progress.height > viewport.height) {
        await page.screenshot({ path: path.join(output, "first-screen-failure.png") });
      }
      assert.ok(progress.y >= 0 && progress.y + progress.height <= viewport.height,
        `${label} 开始按钮应在首屏内可见，当前纵向位置 ${progress.y}，高度 ${progress.height}`);
      await checkPasswordStatistics(page, label);
      await closeWorkspaceTool(page);
      await openRunRecordDetails(page, "extract");
      await seedLogs(page);
      await checkLayout(page, `${label} 长日志`);
      const before = await page.locator(".task-status-strip").evaluate((element) => ({ top: element.getBoundingClientRect().top, scroll: scrollY }));
      await page.evaluate(() => { document.documentElement.style.scrollBehavior = "auto"; scrollTo(0, 650); });
      const after = await page.locator(".task-status-strip").evaluate((element) => ({ top: element.getBoundingClientRect().top, scroll: scrollY }));
      assert.ok(Math.abs((before.top - after.top) - (after.scroll - before.scroll)) < 2,
        `${label} 执行区应随页面一起滚动`);
      if (viewport.width === 1280) {
        await page.screenshot({ path: path.join(output, "desktop-scroll.png") });
        await page.evaluate(() => scrollTo(0, 0));
        await page.screenshot({ path: path.join(output, "desktop-overview.png") });
      }
      if (viewport.width === 360) {
        await page.evaluate(() => scrollTo(0, 0));
        await page.screenshot({ path: path.join(output, "mobile-overview.png") });
      }
      await page.evaluate(() => {
        elements.eventLog.replaceChildren(createArchiveResultCard({
          status: "failed", archive_path: `D:\\${"较长文件夹名称\\".repeat(30)}压缩包.7z`,
          message: "用于验证很长的路径仍能换行完整显示。",
        }));
      });
      await checkLayout(page, `${label} 超长路径`);
      console.log(`${label}：顶部主操作、面板对齐、长路径、监控、网盘日志跟随、文件工具独立保存及密码统计检查通过`);
    }
    assert.deepEqual(errors, [], "页面不应出现脚本异常");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await exit;
  }
}

main().catch((error) => {
  console.error(`界面回归检查失败：${error.stack}`);
  process.exitCode = 1;
});

// 通过真实网页验证识别开关、只读预览、人工选择与隔离清理流程。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels, openWorkspaceTool, closeWorkspaceTool } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "build/ui-check");
  fs.mkdirSync(output, { recursive: true });
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--download-junk"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("下载识别测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timer); reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 900 } });
    const externalRequests = [];
    await context.route("**/*", (route) => {
      if (route.request().url().startsWith(data.url)) return route.continue();
      externalRequests.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    const requests = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    page.on("request", (request) => { if (request.method() === "POST") requests.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    await expandSecondaryPanels(page);
    await page.evaluate(async () => { switchFeature("cleanup"); await ensureFeatureLoaded("cleanup"); });
    await openWorkspaceTool(page, "cleanup-detection-settings");
    assert.equal(await page.locator("#preview-download-junk").isDisabled(), false);
    assert.equal(await page.locator('[data-download-option][type="checkbox"]:not(:checked)').count(), 0, "首次使用全部识别与防护开关应开启");
    await page.locator("#download-junk-enabled").uncheck();
    assert.equal(await page.locator("#preview-download-junk").isDisabled(), true);
    assert.equal(await page.locator("#scan-media-button").isDisabled(), true);
    await saved();
    await page.reload();
    await page.waitForFunction(() => applicationStarted && cleanupRuleEditors.file_patterns.loaded);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    assert.equal(await page.locator("#download-junk-enabled").isChecked(), false, "用户明确关闭后不能被默认值重新开启");
    await page.locator("#download-junk-enabled").check();
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="download_entries"]').uncheck();
    await closeWorkspaceTool(page);
    await page.locator("#target-path-add-input").fill(data.target);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator("#download-junk-enabled").check();
    await page.locator(".download-thresholds").evaluate((node) => { node.open = true; });
    await page.locator("#download-large-video").fill("100");

    async function saved() {
      await page.waitForFunction(() => cleanupAutoSaveTimer === null && cleanupSaveRequest === null && elements.cleanupSaveState.dataset.state === "saved");
      assert.equal(await page.evaluate(async () => JSON.stringify(Object.entries((await api("/api/cleanup/rules")).download).sort()) === JSON.stringify(Object.entries(readCleanupRules().download).sort())), true);
    }
    async function preview(downloadOnly = true) {
      const previous = await page.evaluate(() => cleanupScanId);
      if (downloadOnly) await openWorkspaceTool(page, "cleanup-detection-settings");
      else await closeWorkspaceTool(page);
      await page.locator(downloadOnly ? "#preview-download-junk" : "#scan-cleanup-button").click();
      await page.waitForFunction((before) => !cleanupBusy && cleanupScanId && cleanupScanId !== before, previous);
      return page.evaluate(() => cleanupCandidates);
    }
    await saved();
    assert.equal(requests.filter((url) => url === "/api/cleanup/scan").length, 0, "修改识别设置不应自动扫描");
    let candidates = await preview();
    assert.deepEqual(await page.evaluate(() => folderEditors.cleanup.values), [data.target], "点击预览应先加入尚未提交的路径草稿");
    assert.equal(candidates.length, 11);
    const qrCandidate = candidates.find((item) => item.relative_path.endsWith("252.png"));
    assert.deepEqual(qrCandidate.download.categories, ["image_outlier", "qr_image"]);
    assert.ok(qrCandidate.download.reasons.some((reason) => reason.includes("已解码")));
    assert.ok(candidates.some((item) => item.relative_path.endsWith("999.png") && item.download.categories.includes("image_outlier")));
    assert.equal(await page.locator('[data-download-option="protect_collections"]').isChecked(), true);
    assert.match(await page.locator("#cleanup-scan-notices").textContent(), /已保护 9 个/);
    assert.ok(!candidates.some((item) => item.relative_path.includes("正常编号合集") || item.relative_path.endsWith(".packing_date")));
    assert.ok(candidates.some((item) => item.relative_path.endsWith("安卓发布器.apk")));
    assert.ok(candidates.some((item) => item.relative_path === "安卓二维码.png" && item.download.categories.includes("promotional_image")));
    assert.ok(candidates.some((item) => item.relative_path.endsWith("地址收藏.txt")));
    assert.ok(candidates.every((item) => item.match_source === "download" && item.download.requires_review));
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), candidates.length);
    await page.locator("#clear-cleanup-selection-button").click();
    assert.equal(await page.locator("#clean-selected-button").isDisabled(), true);
    assert.equal(await page.locator("#cleanup-scan-notice-panel").isVisible(), true);
    assert.equal(await page.locator("#cleanup-scan-notice-panel").evaluate((node) => node.open), false, "扫描说明默认收起，不挤占结果区域");
    await page.locator("#cleanup-scan-notice-panel > summary").click();
    assert.equal(await page.locator("#cleanup-scan-notices").isVisible(), true, "完整扫描说明仍可展开查看");
    await page.locator("#cleanup-scan-notice-panel > summary").click();
    for (const name of ["小广告.mp4", "主要视频.mkv", "原始下载.torrent", "重要字幕.srt", "other.tmp"]) {
      assert.ok(fs.existsSync(path.join(data.target, name)), "预览不得修改文件");
    }
    await page.locator(".download-candidate-details summary").first().click();
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), 0, "展开依据不能顺便选中清理");
    const promotional = page.locator(".candidate-item").filter({ has: page.locator(".candidate-copy > label", { hasText: "推广网站.txt" }) });
    await promotional.locator("details").evaluate((node) => { node.open = true; });
    assert.match(await promotional.locator("details").textContent(), /<script>不会运行<\/script>/);
    assert.equal(await promotional.locator("script").count(), 0);
    assert.equal(await promotional.locator("a").count(), 0, "链接只作为文本预览");
    const qrRow = page.locator(".candidate-item").filter({ has: page.locator(".candidate-copy > label", { hasText: "252.png" }) });
    await qrRow.locator("details").evaluate((node) => { node.open = true; });
    assert.match(await qrRow.locator("details").textContent(), /二维码内容.*<script>不会运行<\/script>/);
    assert.equal(await qrRow.locator("script, a").count(), 0, "二维码文本不得成为脚本或可访问链接");
    await qrRow.scrollIntoViewIfNeeded();
    await qrRow.locator(".candidate-thumbnail").waitFor();
    await qrRow.locator(".candidate-thumbnail").evaluate((image) => image.decode());
    assert.equal(await qrRow.locator(".candidate-thumbnail").getAttribute("loading"), "lazy");
    assert.equal(await qrRow.locator(".candidate-image-expanded").isVisible(), false);
    await qrRow.locator(".candidate-thumbnail-button").click();
    await qrRow.locator(".candidate-image-expanded > img").evaluate((image) => image.decode());
    assert.equal(await qrRow.locator(".candidate-image-expanded").isVisible(), true);
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), 0, "查看图片不能顺便勾选清理");
    await qrRow.locator(".candidate-thumbnail-button").click();
    assert.equal(await qrRow.locator(".candidate-image-expanded").isVisible(), false);

    // 各种识别方式可独立关闭，原始种子必须主动启用才会进入预览。
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="protect_collections"]').uncheck();
    candidates = await preview();
    assert.equal(candidates.length, 16);
    assert.match(await page.locator("#cleanup-scan-notices").textContent(), /已保护 3 个/);
    await saved();
    await page.reload();
    await page.waitForFunction(() => applicationStarted && cleanupRuleEditors.file_patterns.loaded);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    assert.equal(await page.locator('[data-download-option="protect_collections"]').isChecked(), false);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="protect_collections"]').check();
    candidates = await preview();
    assert.equal(candidates.length, 11);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="small_videos"]').uncheck();
    candidates = await preview();
    assert.equal(candidates.length, 10);
    assert.ok(!candidates.some((item) => item.relative_path === "小广告.mp4"));
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="small_videos"]').check();
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="bundled_programs"]').uncheck();
    candidates = await preview();
    assert.equal(candidates.length, 10);
    assert.ok(!candidates.some((item) => item.relative_path.endsWith(".apk")));
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="bundled_programs"]').check();
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="promotional_images"]').uncheck();
    candidates = await preview();
    assert.equal(candidates.length, 10);
    assert.ok(!candidates.some((item) => item.relative_path.endsWith("安卓二维码.png")));
    assert.ok(candidates.some((item) => item.relative_path.endsWith("252.png")));
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="promotional_images"]').check();
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="qr_images"]').uncheck();
    candidates = await preview();
    assert.ok(candidates.some((item) => item.relative_path.endsWith("252.png") && item.download.categories.includes("image_outlier")));
    assert.ok(!candidates.some((item) => item.download.categories.includes("qr_image")));
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="image_outliers"]').uncheck();
    candidates = await preview();
    assert.equal(candidates.length, 9);
    await saved();
    await page.reload();
    await page.waitForFunction(() => applicationStarted && cleanupRuleEditors.file_patterns.loaded);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    assert.equal(await page.locator('[data-download-option="qr_images"]').isChecked(), false);
    assert.equal(await page.locator('[data-download-option="image_outliers"]').isChecked(), false);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="qr_images"]').check();
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="image_outliers"]').check();
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="download_entries"]').check();
    candidates = await preview();
    assert.ok(candidates.some((item) => item.relative_path === "原始下载.torrent"));
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.locator('[data-download-option="download_entries"]').uncheck();
    await saved();
    const persistedEntries = await page.evaluate(async () => ({
      input: document.querySelector('[data-download-option="download_entries"]').checked,
      stored: (await api("/api/cleanup/rules")).download.download_entries,
    }));
    assert.deepEqual(persistedEntries, { input: false, stored: false }, "关闭入口识别后应保存关闭状态");
    await page.reload();
    await page.waitForFunction(() => applicationStarted && cleanupRuleEditors.file_patterns.loaded);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    assert.equal(await page.locator("#download-junk-enabled").isChecked(), true);
    assert.equal(await page.locator("#download-large-video").inputValue(), "100");
    assert.equal(await page.locator('[data-download-option="download_entries"]').isChecked(), false);
    assert.equal(await page.locator('[data-download-option="protect_collections"]').isChecked(), true);
    candidates = await preview(false);
    assert.equal(candidates.length, 12);
    assert.ok(candidates.some((item) => item.relative_path === "other.tmp" && item.match_source === "rule"));
    candidates = await preview();
    assert.equal(candidates.length, 11);

    // 防护不算识别类别，单独勾选防护时不能提交空识别扫描。
    const switches = ["repeated_files", "small_videos", "website_shortcuts", "promotional_links", "bundled_programs", "promotional_images", "qr_images", "image_outliers"];
    await openWorkspaceTool(page, "cleanup-detection-settings");
    for (const key of switches) await page.locator(`[data-download-option="${key}"]`).uncheck();
    assert.equal(await page.locator("#preview-download-junk").isDisabled(), true);
    for (const key of switches) await page.locator(`[data-download-option="${key}"]`).check();
    await saved();

    await closeWorkspaceTool(page);
    await page.locator("#clear-cleanup-selection-button").click();
    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 900 });
      if (width < 960) await page.locator('[data-workspace-pane-target="results"]').click();
      await qrRow.scrollIntoViewIfNeeded();
      await qrRow.locator(".candidate-thumbnail-button").click();
      await qrRow.locator(".candidate-image-expanded > img").evaluate((image) => image.decode());
      assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), 0);
      await page.locator(".download-thresholds").evaluate((node) => { node.open = true; });
      const issues = await page.evaluate(() => {
        const problems = [];
        if (document.documentElement.scrollWidth > innerWidth + 1) problems.push("页面横向溢出");
        for (const node of document.querySelectorAll(".download-junk-card, .download-rule-grid .check-option, [data-download-option], #preview-download-junk, .download-candidate, .download-candidate-details, .candidate-copy > label")) {
          if (!node.getClientRects().length) continue;
          const rect = node.getBoundingClientRect();
          if (rect.left < -1 || rect.right > innerWidth + 1) problems.push(node.id || node.className);
        }
        return problems;
      });
      assert.deepEqual(issues, [], `${width} 像素下识别选项和预览不得溢出`);
      await openWorkspaceTool(page, "cleanup-detection-settings");
      await page.locator(".download-junk-card").screenshot({ path: path.join(output, `download-junk-options-${width}.png`) });
      await closeWorkspaceTool(page);
      await page.locator(".cleanup-results-panel").screenshot({ path: path.join(output, `download-junk-preview-${width}.png`) });
      await qrRow.screenshot({ path: path.join(output, `junk-image-preview-${width}.png`) });
      await qrRow.locator(".candidate-thumbnail-button").click();
    }

    // 只在临时目录选择一个小视频清理，主视频、字幕和下载凭据必须保留。
    await page.getByLabel("小广告.mp4", { exact: true }).check();
    await page.locator("#clean-selected-button").click();
    await page.waitForFunction(() => !cleanupBusy && !cleanupScanId && elements.cleanupState.textContent === "清理完成");
    assert.equal(fs.existsSync(path.join(data.target, "小广告.mp4")), false);
    for (const name of ["主要视频.mkv", "原始下载.torrent", "重要字幕.srt", "other.tmp", "最新网站.url"]) {
      assert.ok(fs.existsSync(path.join(data.target, name)), "未选中的文件必须保留");
    }
    assert.equal((await page.evaluate(() => api("/api/cleanup/library"))).signature_count, 0, "推测式命中不能自动学习为样本");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.locator("#scan-media-button").click();
    await page.waitForFunction(() => !cleanupBusy && cleanupScanId && elements.cleanupNoticeSummary.textContent.includes("已检查"));
    await page.locator("#cleanup-scan-notice-panel > summary").click();
    const [download] = await Promise.all([
      page.waitForEvent("download"), page.locator("#cleanup-review-csv").click(),
    ]);
    const report = fs.readFileSync(await download.path(), "utf8");
    assert.match(report, /文件指纹/);
    assert.match(report, /主要视频\.mkv/);
    assert.doesNotMatch(report, /原始下载\.torrent/);
    await page.locator("#cleanup-scan-notice-panel > summary").click();
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), 0);
    assert.ok(fs.existsSync(path.join(data.target, "主要视频.mkv")));
    await page.evaluate(() => {
      renderCleanupCandidates([{ id: "fake", kind: "file", relative_path: "复核.mp4", size: 1024,
        match_source: "download", matched_rule: "多个角标", download: { categories: ["video_watermark"] } }]);
    });
    assert.equal(await page.locator(".cleanup-candidate-checkbox").isChecked(), false);
    assert.match(await page.locator(".download-review-tag").innerText(), /密集水印/);
    await page.locator("#cleanup-result-source").evaluate((select) => {
      select.value = "video_ad";
      select.dispatchEvent(new Event("change"));
    });
    assert.equal(await page.locator(".download-review-tag").isVisible(), false);
    await page.locator("#cleanup-result-source").evaluate((select) => {
      select.value = "video_watermark";
      select.dispatchEvent(new Event("change"));
    });
    assert.equal(await page.locator(".download-review-tag").isVisible(), true);
    assert.equal(dialogs, 0, "预览和选择清理不增加二次确认");
    assert.deepEqual(externalRequests, [], "识别与预览不得访问附带网址");
    assert.deepEqual(errors, [], "下载识别页面不得出现脚本异常");
    console.log("下载垃圾识别的合集防护、保护统计、分类开关、持久化、只读预览、人工勾选、隔离清理和四种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

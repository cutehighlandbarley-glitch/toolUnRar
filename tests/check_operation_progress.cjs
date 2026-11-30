// 使用隔离服务验证实时计数、未知总量、断线读回结果及只提交一次文件操作。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--download-junk", "--progress"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      reader.once("line", (line) => { reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
    const errors = [], mutations = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST") mutations.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    await page.evaluate(async () => { switchFeature("cleanup"); await ensureFeatureLoaded("cleanup"); });
    await expandSecondaryPanels(page);
    await page.locator("#cleanup-target-paths-add-input").fill(data.target);
    await page.locator("#scan-cleanup-button").click();
    const panel = page.locator("#cleanup-progress");
    await page.waitForFunction(() => document.querySelector("#cleanup-progress .operation-progress-stage")?.textContent === "测试：盘点目录");
    assert.equal(await panel.locator('[role="progressbar"]').getAttribute("aria-valuenow"), null, "未知总量不能伪造百分比");
    assert.match(await panel.textContent(), /总量待确定/);
    assert.equal(await panel.locator("纯文本").count(), 0);
    await page.waitForFunction(() => document.querySelector("#cleanup-progress .operation-progress-stage")?.textContent === "测试：校验内容");
    assert.ok(await panel.locator('[role="progressbar"]').getAttribute("aria-valuenow") !== null);
    assert.match(await panel.textContent(), /本阶段/);
    assert.equal(await page.evaluate(() => cleanupBusy), true, "请求完成前应已看见真实进度");
    await page.waitForFunction(() => !cleanupBusy && cleanupScanId);
    assert.equal(await panel.getAttribute("data-state"), "completed");
    assert.equal(mutations.filter((url) => url === "/api/cleanup/scan").length, 1);
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), 0);

    // 服务已经完成操作后丢弃响应，页面必须只读取原结果，不能再次清理。
    await page.route("**/api/cleanup/clean", async (route) => { await route.fetch(); await route.abort("failed"); });
    await page.getByLabel("小广告.mp4", { exact: true }).check();
    await page.locator("#clean-selected-button").click();
    await page.waitForFunction(() => !cleanupBusy && elements.cleanupState.textContent === "清理完成");
    assert.equal(mutations.filter((url) => url === "/api/cleanup/clean").length, 1);
    assert.equal(fs.existsSync(path.join(data.target, "小广告.mp4")), false);
    assert.equal(fs.existsSync(path.join(data.target, "主要视频.mkv")), true);
    assert.equal(await panel.getAttribute("data-state"), "completed");
    assert.equal(await page.locator("#connection-banner").isVisible(), false);

    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 900 });
      if (width < 960) await page.locator('[data-workspace-pane-target="results"]').click();
      await panel.evaluate((node) => renderOperationProgress(node, { state: "running", stage: "完整校验重复内容", current: 125, total: 321,
        elapsed: 65, unit: "个文件", path: "F:\\下载文件夹\\" + "超长中文目录\\".repeat(25), bytes_current: 1024, bytes_total: 4096 }));
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true, "长路径与进度不能横向溢出");
      const output = path.join(root, "build/ui-check");
      fs.mkdirSync(output, { recursive: true });
      await panel.screenshot({ path: path.join(output, `operation-progress-${width}.png`) });
    }
    // 清理预览、执行记录和文件工具共享入口，刷新后仍能按类型查看。
    await page.evaluate((target) => api("/api/file-analysis/scan", { method: "POST", body: JSON.stringify({ target_paths: [target] }) }), data.target);
    const openRecords = page.locator("#workspace-run-records-button");
    await openRecords.click();
    const recordList = page.locator("#run-record-list");
    await recordList.getByText("分析目录空间", { exact: true }).waitFor();
    await recordList.getByText("扫描垃圾文件", { exact: true }).waitFor();
    await recordList.getByText("清理选中项", { exact: true }).waitFor();
    await page.locator("#run-record-category").selectOption("cleanup");
    assert.equal(await recordList.locator(".run-record-item").count(), 2);
    await page.locator("#run-record-search").fill("清理选中项");
    assert.equal(await recordList.locator(".run-record-item").count(), 1);
    await page.locator("#workspace-tool-close").focus();
    await page.keyboard.press("Escape");
    assert.equal(await openRecords.evaluate((element) => element === document.activeElement), true);
    await page.reload();
    await page.waitForFunction(() => applicationStarted);
    await openRecords.click();
    await recordList.getByText("分析目录空间", { exact: true }).waitFor();
    assert.equal(await page.locator("#workspace-run-records").evaluate((element) => element.scrollWidth <= element.clientWidth + 1), true);
    await page.locator("#workspace-tool-dialog").screenshot({ path: path.join(root, "build/ui-check/run-records-360.png") });
    assert.deepEqual(errors, []);
    console.log("实时进度、未知总量、有界阶段百分比、只读轮询、断线结果恢复、清理只执行一次及四种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

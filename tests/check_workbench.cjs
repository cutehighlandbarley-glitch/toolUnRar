// 在隔离服务中验证新功能的真实网页操作，所有文件均来自临时测试目录。
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels, openWorkspaceTool, openRunRecordDetails, closeWorkspaceTool } = require("./ui_helpers.cjs");

async function layout(page) {
  const problems = await page.evaluate(() => {
    const issues = [];
    if (document.documentElement.scrollWidth > innerWidth + 1) issues.push("页面横向溢出");
    for (const element of document.querySelectorAll(".workbench-item, .workbench-actions .button, .workbench-path code, .duplicate-file-choice code, #local-tools-mode")) {
      if (!element.getClientRects().length) continue;
      const rectangle = element.getBoundingClientRect();
      if (rectangle.left < 0 || rectangle.right > innerWidth + 1 || element.scrollWidth > element.clientWidth + 1) issues.push(element.className || element.id);
    }
    return issues;
  });
  assert.deepEqual(problems, [], "新工作台控件应完整显示并换行");
}

async function main() {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "build/ui-check");
  fs.mkdirSync(output, { recursive: true });
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench"], { cwd: root, windowsHide: true });
  const fixtureClosed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("隔离服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timer); reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce", timezoneId: "Asia/Shanghai" });
    await context.route("**/*", (route) => route.request().url().startsWith(data.url) ? route.continue() : route.abort());
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted && loadedFeatures.has("extract") && workbench.queue !== null);
    await expandSecondaryPanels(page);
    await page.evaluate(() => switchFeature("tools"));
    await page.locator("#folder-tool-targets-add-input").fill(data.tools);
    await page.locator("#folder-tool-targets-add-input").press("Enter");
    await page.locator("#local-tools-mode").selectOption("duplicates");
    await page.locator("#local-tools-scan").click();
    await page.waitForFunction(() => !workbench.busy && workbench.scan !== null);
    assert.equal(await page.locator(".duplicate-file-choice").count(), 2);
    assert.equal(await page.locator("#local-rename-fields").isVisible(), false);
    // 大列表仅验证页面选择状态，不把模拟项目提交到真实文件接口。
    await page.evaluate(() => {
      window.savedWorkbenchScan = workbench.scan;
      const base = workbench.scan.groups[0];
      const groups = Array.from({ length: 101 }, (_, index) => ({ ...base, id: `test-${index}`, files: base.files.map((file, number) => ({ ...file, id: `test-${index}-${number}` })), keeper_id: `test-${index}-0` }));
      workbench.scan = { ...workbench.scan, groups };
      workbench.selected = new Map(groups.slice(0, 100).map((group) => [group.id, true]));
      renderLocalToolPreview();
    });
    await page.locator(".local-item-selected").first().uncheck();
    await page.locator("input[name='keeper-test-0']").nth(1).check();
    await page.locator("#local-tools-more").click();
    assert.equal(await page.locator(".local-item-selected").first().isChecked(), false);
    assert.equal(await page.locator("input[name='keeper-test-0']").nth(1).isChecked(), true);
    assert.equal(await page.locator(".local-item-selected").last().isChecked(), false);
    await page.evaluate(() => {
      workbench.scan = window.savedWorkbenchScan;
      workbench.visible = 100;
      workbench.selected = new Map(workbench.scan.groups.map((group) => [group.id, true]));
      workbench.keepers.clear();
      renderLocalToolPreview();
      delete window.savedWorkbenchScan;
    });
    // 选择第二个副本为保留项，验证界面实际提交用户选定的保留文件。
    await page.locator(".duplicate-file-choice input").nth(1).check();
    for (const width of [1280, 640, 360]) {
      await page.setViewportSize({ width, height: 850 });
      if (width < 960) await page.locator('[data-workspace-pane-target="results"]').click();
      await layout(page);
      await page.locator(".local-tools-panel").screenshot({ path: path.join(output, `workbench-tools-${width}.png`) });
    }
    await page.locator("#local-tools-apply").click();
    await page.waitForFunction(() => !workbench.busy && workbench.scan === null);
    assert.match(await page.locator("#local-tools-summary").textContent(), /完成 1 项，失败 0 项/);
    await openRunRecordDetails(page, "tools");
    await page.locator("#workspace-run-records .workbench-details:has(#local-history-list) > summary").click();
    await page.locator("#local-history-list button").first().click();
    await page.waitForFunction(() => document.querySelector("#local-history-list").textContent.includes("已撤销"));
    await closeWorkspaceTool(page);
    await page.locator('[data-workspace-pane-target="input"]').click();
    await page.locator("#local-tools-mode").selectOption("rename");
    assert.equal(await page.locator("#local-rename-fields").isVisible(), true);
    await page.locator("#local-rename-find").fill("广告_");
    await page.locator("#local-tools-scan").click();
    await page.waitForFunction(() => workbench.scan?.mode === "rename" && !workbench.busy);
    assert.equal(await page.locator(".local-item-selected").count(), 1);
    await page.locator("#local-tools-apply").click();
    await page.waitForFunction(() => !workbench.busy && workbench.scan === null);
    assert.match(await page.locator("#local-tools-summary").textContent(), /完成 1 项/);
    await page.locator('[data-workspace-pane-target="input"]').click();
    await page.locator("#local-tools-mode").selectOption("empty");
    await page.locator("#local-tools-scan").click();
    await page.waitForFunction(() => workbench.scan?.mode === "empty" && !workbench.busy);
    assert.equal(await page.locator(".local-item-selected").count(), 1);
    await page.locator("#local-tools-apply").click();
    await page.waitForFunction(() => !workbench.busy && workbench.scan === null);
    await page.evaluate(() => switchFeature("extract"));
    await openWorkspaceTool(page, "extraction-queue-panel");
    await page.locator("#queue-targets-add-input").fill(data.archives);
    await page.locator("#queue-add").click();
    await page.waitForFunction(() => workbench.queue?.tasks.some((task) => task.state === "completed"));
    assert.ok((await page.locator("#queue-list").textContent()).includes("已完成"));
    assert.equal(await page.locator("#queue-targets .folder-path-item").count(), 0);
    await openWorkspaceTool(page, "extraction-settings-panel");
    await page.locator(".backup-section summary").click();
    await page.locator("#backup-create").click();
    await page.waitForFunction(() => !workbench.backupBusy && workbench.backups?.backups.length === 1);
    const downloading = page.waitForEvent("download");
    await page.locator("#backup-list").getByRole("link", { name: "下载备份" }).click();
    const backup = await downloading;
    assert.match(backup.suggestedFilename(), /^\d{8}-\d{6}-[a-f0-9]{10}\.zip$/);
    assert.equal(await backup.failure(), null);
    await page.locator("#backup-list button").first().click();
    await page.waitForFunction(() => workbench.backups?.restore_pending === true);
    await page.locator("#backup-cancel-restore").click();
    await page.waitForFunction(() => !workbench.backupBusy && workbench.backups?.restore_pending === false);
    assert.equal(await page.locator("#backup-cancel-restore").isDisabled(), true);
    for (const width of [1280, 360]) {
      await page.setViewportSize({ width, height: 850 });
      await layout(page);
      await page.evaluate(() => WorkspaceLayout.reveal(document.getElementById("configuration-title")));
      await page.locator(".backup-section").screenshot({ path: path.join(output, `workbench-backups-${width}.png`) });
      await openWorkspaceTool(page, "extraction-queue-panel");
      await page.locator(".task-queue-section").screenshot({ path: path.join(output, `workbench-queue-${width}.png`) });
    }
    assert.deepEqual(errors, [], "新功能不应出现网页脚本异常");
    console.log("重复文件选择保留与撤销、批量命名、空目录清理、队列执行、备份及三种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await fixtureClosed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

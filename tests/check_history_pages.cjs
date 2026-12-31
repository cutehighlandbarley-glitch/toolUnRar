// 用真实的隔离数据库检查大任务搜索、翻页和实时列表上限。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { chromium } = require("playwright");
const { openRunRecordDetails } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench", "--history-pages"],
    { cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"] });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const line = await new Promise((resolve, reject) => {
      const reader = createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("历史测试服务启动超时")), 15000);
      reader.once("line", (text) => { clearTimeout(timer); reader.close(); resolve(text); });
      fixture.once("error", reject);
    });
    const { url } = JSON.parse(line);
    browser = await chromium.launch();
    const page = await browser.newPage({ reducedMotion: "reduce", viewport: { width: 1280, height: 800 } });
    page.setDefaultTimeout(10000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", (route) => route.request().url().startsWith(url) ? route.continue() : route.abort());
    await page.goto(url);
    await page.waitForFunction(() => applicationStarted);
    await openRunRecordDetails(page, "extract");
    await page.locator("#history-pages").getByText("下一页").click();
    await page.waitForFunction(() => document.querySelectorAll(".history-run-card").length === 2);
    await page.locator("#history-search").fill("样本-0517");
    await page.locator(".history-result-list").getByText("样本-0517.zip", {exact: false}).first().waitFor();
    assert.equal(await page.locator(".history-run-card").count(), 1);
    assert.equal(await page.locator(".history-result-list .archive-result-card").count(), 1);
    await page.getByRole("button", {name: "查看本次全部文件"}).click();
    const list = page.locator(".history-result-list");
    await list.getByText("样本-0001.zip", {exact: false}).first().waitFor();
    await page.locator(".history-file-controls").getByText("下一页").click();
    await list.getByText("样本-0041.zip", {exact: false}).first().waitFor();
    await page.getByRole("combobox", {name: "筛选文件状态"}).selectOption("failed");
    await list.getByText("样本-0517.zip", {exact: false}).first().waitFor();
    assert.equal(await list.locator(".archive-result-card").count(), 1);
    assert.match(await list.textContent(), /测试磁盘/);
    assert.equal(await list.getByText("打开输出目录").count(), 0);
    const shots = path.join(root, "build/ui-check");
    fs.mkdirSync(shots, { recursive: true });
    await page.locator("#extraction-history-panel").screenshot({path: path.join(shots, "history-page.png")});
    await page.setViewportSize({width: 375, height: 780});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    const progress = await page.evaluate(() => {
      handleEvent({kind: "archive_progress", current: 2, total: 4, message: "正在解压文件",
        phase: {path: "样本.7z", percent: 47, elapsed: 9}});
      const details = [elements.progressBar.style.width, elements.progressLabel.textContent,
        elements.progressValue.textContent, elements.archiveScanPath.textContent];
      handleEvent({kind: "archive_progress", current: 2, total: 4, message: "正在写入目标目录",
        phase: {path: "样本.7z", percent: null, elapsed: 10}});
      details.push(elements.progressTrack.hasAttribute("aria-valuenow"));
      return details;
    });
    assert.deepEqual(progress, ["47%", "正在解压文件 · 47%", "2 / 4", "样本.7z", false]);
    const counts = await page.evaluate(() => {
      clearLog();
      batchLiveRows(() => {
        for (let number = 1; number <= 1250; number++) appendLog("测试 " + number, "info");
      });
      return [elements.eventLog.querySelectorAll("[data-log-kind]").length,
        elements.eventLog.lastElementChild.querySelector(".log-entry-message").textContent,
        elements.logCountAll.textContent];
    });
    assert.deepEqual(counts, [300, "测试 1250", "300"]);
    assert.deepEqual(errors, []);
    console.log("跨任务搜索、文件翻页、第 517 项失败、窄屏与日志上限均验证通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

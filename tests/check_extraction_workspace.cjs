// 在隔离服务中验证解压左右分区、首屏可见性、日志交互和实际解压闭环。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { openWorkspaceTool, openRunRecordDetails, closeWorkspaceTool } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench", "--folder-switches", "--extract-progress"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("解压工作区测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timer); reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1280, height: 800 } });
    const external = [];
    await context.route("**/*", (route) => {
      if (route.request().url().startsWith(data.url)) return route.continue();
      external.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    await page.goto(data.url + "?desktop=1");
    await page.waitForFunction(() => applicationStarted);
    await page.waitForFunction(() => getComputedStyle(document.querySelector(".feature-view.is-active")).opacity === "1");
    const disabled = path.join(data.archives, "关闭子目录");
    await page.locator("#target-path-add-input").fill([data.archives, disabled].join("\n"));
    await page.locator("#target-path-add-input").press("Enter");
    await page.getByRole("switch", { name: `启用路径 ${disabled}`, exact: true }).uncheck();
    await page.waitForFunction(() => settingsAutoSaveTimer === null && settingsSaveRequest === null && elements.settingsSaveState.dataset.state === "saved");
    assert.equal(await page.locator("#start-button").evaluate((element) => element.closest(".extraction-input-panel") !== null), true);
    assert.equal(await page.locator("#target-path-editor").evaluate((element) => element.closest(".extraction-input-panel") !== null), true);
    assert.equal(await page.locator(".task-queue-section").evaluate((element) => Boolean(element.closest("#workspace-tool-dialog"))), true);
    assert.equal(await page.locator("#extraction-history-panel").evaluate((element) => Boolean(element.closest("#workspace-tool-dialog"))), true);
    assert.equal(await page.locator("[data-extraction-tool-panel]:visible").count(), 0);
    const settings = await page.evaluate(() => readSettings());
    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });

    for (const viewport of [{ width: 1440, height: 900 }, { width: 1280, height: 800 }, { width: 1200, height: 768 }, { width: 1267, height: 765 }, { width: 900, height: 620 }, { width: 640, height: 850 }, { width: 360, height: 780 }]) {
      await page.setViewportSize(viewport);
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      await page.evaluate(() => { document.documentElement.style.scrollBehavior = "auto"; scrollTo(0, 0); });
      const layout = await page.evaluate(() => {
        const rectangle = (selector) => {
          const bounds = document.querySelector(selector).getBoundingClientRect();
          return { x: bounds.x, y: bounds.y, right: bounds.right, bottom: bounds.bottom, height: bounds.height };
        };
        return {
          left: rectangle(".extraction-input-panel"), right: rectangle("#workspace-records"),
          more: rectangle("#workspace-more-button"),
          controls: Object.fromEntries(["#start-button", "#target-path", "#target-path-add-input", "#target-path-editor .extension-add-button", "#target-path-editor .picker-button", "#progress-label", "#summary-total", "#summary-success", "#summary-failed"].map((selector) => [selector, rectangle(selector)])),
          overflow: document.documentElement.scrollWidth > innerWidth + 1,
        };
      });
      const label = `${viewport.width}×${viewport.height}`;
      assert.equal(layout.overflow, false, `${label} 不能横向溢出`);
      if (viewport.width > 1100) {
        assert.ok(Math.abs(layout.left.y - layout.right.y) < 1, `${label} 左右面板应顶部对齐：${JSON.stringify([layout.left, layout.right])}`);
        assert.ok(layout.left.right <= layout.right.x + 1, `${label} 执行操作在左，进度在右`);
        for (const [selector, bounds] of Object.entries(layout.controls)) {
          assert.ok(bounds.y >= 0 && bounds.bottom <= viewport.height, `${label} 核心功能应同时在首屏：${selector} ${JSON.stringify(bounds)}`);
        }
      } else assert.equal(layout.right.height, 0, `${label} 窄屏默认只显示操作区`);
      assert.ok(layout.more.height > 0 && layout.more.y < layout.left.y, `${label} 更多操作应位于统一任务栏`);
      await page.screenshot({ path: path.join(output, `extraction-workspace-${viewport.width}.png`) });
    }

    // 程序运行时的详细日志在统一入口内独立滚动。
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const more = page.locator("#workspace-more-button");
    assert.equal(await page.locator("#cancel-button").isVisible(), false);
    await more.press("Enter");
    assert.equal(await page.getByRole("dialog", { name: "更多操作" }).isVisible(), true);
    await openWorkspaceTool(page, "extraction-settings-panel");
    await page.locator("#password-quick-add-input").fill("切换工具时保留的草稿");
    const logHeight = await page.locator("#event-log").evaluate((node) => node.clientHeight);
    for (const id of ["extraction-queue-panel", "monitor-settings-panel", "extraction-settings-panel"]) {
      await openWorkspaceTool(page, id);
      assert.equal(await page.locator("[data-extraction-tool-panel]:visible").count(), 1);
      assert.equal(await page.locator(`#workspace-tool-dialog #${id}`).isVisible(), true);
    }
    assert.equal(await page.locator("#event-log").evaluate((node) => node.clientHeight), logHeight);
    assert.equal(await page.locator("#password-quick-add-input").inputValue(), "切换工具时保留的草稿");
    await page.locator("#password-quick-add-input").clear();
    await page.keyboard.press("Escape");
    assert.equal(await more.evaluate((button) => document.activeElement === button), true);
    assert.equal(await more.getAttribute("aria-expanded"), "false");
    assert.equal(await page.locator("[data-extraction-tool-panel]:visible").count(), 0);
    await more.press("Space");
    assert.equal(await page.getByRole("dialog", { name: "更多操作" }).isVisible(), true);
    await page.locator("#workspace-tool-close").click();
    await page.evaluate(() => {
      clearLog();
      elements.logAutoFollow.checked = false;
      for (let index = 1; index <= 15; index += 1) appendArchiveResult({
        archive_path: `D:\\临时目录\\${"较长文件夹名称\\".repeat(8)}课件_${index}.7z`,
        output_directory: `D:\\临时输出\\课件_${index}`,
        status: index === 15 ? "failed" : "success", attempts: 2, deleted_count: 0,
        message: index === 15 ? "测试失败原因：未找到匹配密码" : "测试解压成功",
      }, index, 15);
      setRunning(true);
      setTaskState("正在运行", "running");
      scrollTo(0, 0);
    });
    assert.equal(await page.locator("#start-button").isDisabled(), true);
    assert.equal(await page.locator("#cancel-button").isEnabled(), true);
    await openRunRecordDetails(page, "extract");
    const log = await page.locator("#event-log").evaluate((element) => ({ scroll: element.scrollHeight, height: element.clientHeight }));
    assert.ok(log.height > 0 && log.scroll > log.height, "运行记录在弹窗内独立滚动");
    await page.locator('[data-log-filter="failed"]').click();
    assert.ok((await page.locator("#event-log").textContent()).includes("未找到匹配密码"));
    await page.screenshot({ path: path.join(output, "extraction-workspace-running.png") });
    await closeWorkspaceTool(page);
    await page.evaluate(() => { setRunning(false); setTaskState("等待开始", "idle"); clearLog(); });
    assert.deepEqual(await page.evaluate(() => readSettings()), settings, "切换布局、筛选日志不能修改配置");

    // 新布局直接完成临时压缩包解压，关闭目录仍受保护。
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator("#start-button").click();
    await page.waitForFunction(() => /已检查 [1-9]/.test(elements.progressValue.textContent));
    assert.equal(await page.locator('[data-workspace-pane-target="results"]').getAttribute("aria-pressed"), "true");
    assert.equal(await page.locator(".progress-card").evaluate((node) => node.getBoundingClientRect().bottom <= innerHeight), true);
    assert.equal(await page.evaluate(() => scrollY), 0, "切换到进度时不应滚动整页");
    assert.equal(await page.locator("#progress-track").getAttribute("aria-valuenow"), null);
    assert.match(await page.locator("#archive-scan-path").textContent(), /队列测试/);
    assert.match(await page.locator("#archive-scan-found").textContent(), /已发现 \d+ 个压缩包/);
    assert.match(await page.locator("#archive-scan-elapsed").textContent(), /已用时 \d+ 秒/);
    await page.reload();
    await page.waitForFunction(() => extractionRunning && /已检查 [1-9]/.test(elements.progressValue.textContent));
    await page.locator(".progress-card").screenshot({ path: path.join(output, "extraction-scan-progress.png") });
    await page.waitForFunction(() => !extractionRunning && elements.summarySuccess.textContent === "1" && elements.taskState.textContent === "全部完成");
    assert.equal(fs.existsSync(path.join(data.archives, "test", "extracted.txt")), true);
    assert.equal(fs.existsSync(path.join(disabled, "不应解压.7z")), true);
    assert.equal(await page.locator("#extraction-settings-panel").isVisible(), false);
    await page.reload();
    await page.waitForFunction(() => applicationStarted);
    assert.deepEqual(await page.evaluate(() => readSettings()), settings);
    assert.equal(dialogs, 0);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log("解压左右分区、七种尺寸、首屏核心操作、历史位置、实时记录内部滚动、筛选、真实解压与配置保留检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

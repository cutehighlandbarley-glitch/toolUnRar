// 在隔离服务中验证解压左右分区、首屏可见性、日志交互和实际解压闭环。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench", "--folder-switches"], { cwd: root, windowsHide: true });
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
    assert.equal(await page.locator(".task-queue-section").evaluate((element) => element.parentElement.classList.contains("extraction-secondary-tools")), true);
    assert.equal(await page.locator("#extraction-history-panel").evaluate((element) => Boolean(element.closest("#workspace-records"))), true);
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
          history: rectangle('[data-extraction-tool][aria-controls="extraction-history-panel"]'),
          settings: rectangle('[data-extraction-tool][aria-controls="extraction-settings-panel"]'),
          controls: Object.fromEntries(["#start-button", "#cancel-button", "#target-path", "#target-path-add-input", "#target-path-editor .extension-add-button", "#target-path-editor .picker-button", "#progress-label", "#summary-total", "#summary-success", "#summary-failed", "#event-log"].map((selector) => [selector, rectangle(selector)])),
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
      } else {
        assert.ok(layout.right.y >= layout.left.bottom - 1, `${label} 窄屏应自动上下排列`);
        assert.ok(Math.abs(layout.left.x - layout.right.x) < 1, `${label} 上下区块应左右对齐`);
      }
      assert.ok(layout.settings.y >= layout.left.y && layout.settings.y < layout.left.bottom, `${label} 设置应位于操作区`);
      assert.ok(layout.history.y >= layout.right.y && layout.history.y < layout.right.bottom, `${label} 历史应位于进度区`);
      await page.screenshot({ path: path.join(output, `extraction-workspace-${viewport.width}.png`) });
    }

    // 运行期间仍保持同一布局，长日志只在右侧区域内部滚动。
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const settingsButton = page.locator('[data-extraction-tool][aria-controls="extraction-settings-panel"]');
    await settingsButton.press("Enter");
    await page.locator("#password-quick-add-input").fill("切换面板时保留的草稿");
    const logHeight = await page.locator("#event-log").evaluate((node) => node.clientHeight);
    for (const id of ["extraction-queue-panel", "extraction-history-panel", "monitor-settings-panel", "extraction-settings-panel"]) {
      const button = page.locator(`[data-extraction-tool][aria-controls="${id}"]`);
      await button.click();
      assert.equal(await button.getAttribute("aria-expanded"), "true");
      assert.equal(await page.locator("[data-extraction-tool-panel]:visible").count(), 1);
      const expansion = await page.locator(`#${id}`).evaluate((element) => ({ width: element.getBoundingClientRect().width, parent: element.parentElement.getBoundingClientRect().width, padding: parseFloat(getComputedStyle(element).paddingLeft), expected: parseFloat(getComputedStyle(document.querySelector(".extraction-input-panel")).paddingLeft) }));
      assert.ok(Math.abs(expansion.width - expansion.parent) < 1, `${id} 展开后占满整行`);
      assert.ok(Math.abs(expansion.padding - expansion.expected) < 1, `${id} 展开后保持正常面板留白：${JSON.stringify(expansion)}`);
    }
    assert.equal(await page.locator("#event-log").evaluate((node) => node.clientHeight), logHeight);
    assert.equal(await page.locator("#password-quick-add-input").inputValue(), "切换面板时保留的草稿");
    await page.locator("#password-quick-add-input").clear();
    await page.locator("#extraction-detail-return").press("Enter");
    assert.equal(await settingsButton.evaluate((button) => document.activeElement === button), true);
    assert.equal(await settingsButton.getAttribute("aria-expanded"), "false");
    assert.equal(await page.locator("[data-extraction-tool-panel]:visible").count(), 0);
    await settingsButton.press("Space");
    await page.locator("#password-quick-add-input").focus();
    await page.keyboard.press("Escape");
    assert.equal(await settingsButton.getAttribute("aria-expanded"), "false");
    assert.equal(await settingsButton.evaluate((button) => document.activeElement === button), true);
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
    const log = await page.locator("#event-log").evaluate((element) => ({ bottom: element.getBoundingClientRect().bottom, scroll: element.scrollHeight, height: element.clientHeight }));
    assert.ok(log.bottom <= 800 && log.scroll > log.height, "运行记录在首屏内独立滚动");
    await page.locator('[data-log-filter="failed"]').click();
    assert.ok((await page.locator("#event-log").textContent()).includes("未找到匹配密码"));
    await page.screenshot({ path: path.join(output, "extraction-workspace-running.png") });
    await page.evaluate(() => { setRunning(false); setTaskState("等待开始", "idle"); clearLog(); });
    assert.deepEqual(await page.evaluate(() => readSettings()), settings, "切换布局、筛选日志不能修改配置");

    // 新布局直接完成临时压缩包解压，关闭目录仍受保护。
    await page.locator("#start-button").click();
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

// 在隔离服务中检查四个页面的统一主题、只读状态、按钮层级和展开后的排版。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels, openWorkspaceTool, closeWorkspaceTool } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timeout = setTimeout(() => reject(new Error("统一主题测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timeout); reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce" });
    const external = [];
    await context.route("**/*", (route) => {
      if (route.request().url().startsWith(data.url)) return route.continue();
      external.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    const errors = [], writes = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname !== "/api/workspace-settings") writes.push(new URL(request.url()).pathname); });
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    assert.equal(await page.locator('link[href="/ui-theme.css"]').count(), 1);
    assert.equal(await page.evaluate(() => [...document.styleSheets].some((sheet) => sheet.href?.endsWith("/ui-theme.css"))), true);
    const settingsBefore = await page.evaluate(() => readSettings());
    const primary = { extract: "#start-button", cleanup: "#scan-cleanup-button", netdisk: "#netdisk-scan-button", tools: "#folder-tool-scan" };
    const badges = ["#task-state", "#cleanup-state", "#folder-tool-state", "#netdisk-scan-state", "#netdisk-connector-state", "#local-tools-state", "#settings-save-state", "#cleanup-save-state"];
    for (const selector of badges) {
      const badge = await page.locator(selector).evaluate((element) => {
        const style = getComputedStyle(element);
        return { role: element.getAttribute("role"), live: element.getAttribute("aria-live"), tab: element.tabIndex,
          border: style.borderWidth, radius: style.borderRadius, background: style.backgroundColor, shadow: style.boxShadow,
          cursor: style.cursor, dot: getComputedStyle(element, "::before").width };
      });
      assert.deepEqual(badge, { role: "status", live: "polite", tab: -1, border: "0px", radius: "0px", background: "rgba(0, 0, 0, 0)", shadow: "none", cursor: "default", dot: "6px" }, `${selector} 应为圆点文字状态，不伪装成按钮`);
    }
    await page.locator("#task-state").click();
    assert.equal(writes.length, 0, "点击状态标签不能执行操作");
    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });
    for (const desktop of [false, true]) {
      await page.evaluate((enabled) => document.body.classList.toggle("is-desktop", enabled), desktop);
      for (const width of [1440, 1280, 900, 640, 360]) {
        await page.setViewportSize({ width, height: 850 });
        await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        const buttons = [];
        for (const feature of ["extract", "cleanup", "netdisk", "tools"]) {
          await page.evaluate(async (value) => { switchFeature(value); await ensureFeatureLoaded(value); scrollTo(0, 0); }, feature);
          await page.waitForFunction(() => getComputedStyle(document.querySelector(".feature-view.is-active")).opacity === "1");
          await page.mouse.move(1, 1);
          buttons.push(await page.locator(primary[feature]).evaluate((element) => {
            const style = getComputedStyle(element);
            return { background: style.backgroundColor, radius: style.borderRadius, font: style.fontSize, height: style.minHeight };
          }));
          const issues = await page.evaluate(() => {
            const problems = [];
            if (document.documentElement.scrollWidth > innerWidth + 1) problems.push("页面横向溢出");
            for (const element of document.querySelectorAll(".feature-view.is-active .button, .feature-view.is-active .workspace-status, .feature-view.is-active .folder-path-item")) {
              if (!element.getClientRects().length) continue;
              const bounds = element.getBoundingClientRect();
              if (bounds.left < 0 || bounds.right > innerWidth + 1 || element.scrollWidth > element.clientWidth + 1) problems.push(element.id || element.className);
            }
            return problems;
          });
          assert.deepEqual(issues, [], `${desktop ? "桌面" : "网页"} ${width} ${feature} 主题不能破坏布局`);
          if (desktop && [1280, 360].includes(width)) await page.screenshot({ path: path.join(output, `theme-${feature}-${width}.png`) });
        }
        assert.equal(new Set(buttons.map((item) => JSON.stringify(item))).size, 1, "四个页面的主按钮应共享字号、高度、颜色和圆角");
      }
    }
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.evaluate(() => switchFeature("extract"));
    const colors = await page.evaluate(() => {
      const values = ["idle", "running", "success", "error"].map((state) => {
        setTaskState("状态示例", state);
        return getComputedStyle(elements.taskState).color;
      });
      setTaskState("等待开始", "idle");
      return values;
    });
    assert.equal(new Set(colors).size, 4, "等待、运行、成功和失败不能使用同一状态颜色");
    const disabled = await page.locator("#cancel-button").evaluate((element) => ({ disabled: element.disabled, color: getComputedStyle(element).color, background: getComputedStyle(element).backgroundColor }));
    const enabled = await page.locator("#start-button").evaluate((element) => ({ color: getComputedStyle(element).color, background: getComputedStyle(element).backgroundColor }));
    assert.equal(disabled.disabled, true);
    assert.notEqual(disabled.background, enabled.background);
    await expandSecondaryPanels(page);
    await page.evaluate(() => { switchFeature("tools"); setLocalToolState("预览已就绪", "success"); });
    assert.equal(await page.locator("#local-tools-state").getAttribute("data-state"), "success");
    await openWorkspaceTool(page, "batch-tools-panel");
    await page.locator("#local-tools-mode").selectOption("rename");
    assert.equal(await page.locator("#local-tools-state").getAttribute("data-state"), "idle", "切换工具后不能保留旧成功状态");
    assert.deepEqual(await page.evaluate(() => readSettings()), settingsBefore);
    assert.deepEqual(writes, [], "纯展示和展开操作不能自动修改文件或配置");
    assert.equal(dialogs, 0);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log("统一主题的四页面、桌面与网页、五种尺寸、状态语义、按钮层级、动态颜色及无写入检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

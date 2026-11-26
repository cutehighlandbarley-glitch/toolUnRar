// 验证默认简洁界面；所有解压和样本写入仅使用隔离服务中的测试文件。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "build/ui-check");
  fs.mkdirSync(output, { recursive: true });
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("简洁界面测试服务启动超时")), 15000);
      lines.once("line", (line) => { clearTimeout(timer); lines.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 900 } });
    const external = [];
    await context.route("**/*", (route) => {
      if (route.request().url().startsWith(data.url)) return route.continue();
      external.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    const posts = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname !== "/api/workspace-settings") posts.push(new URL(request.url()).pathname); });
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted && loadedFeatures.has("extract"));
    async function checkDefault() {
      assert.equal(await page.locator("[data-extraction-tool]").count(), 4);
      assert.equal(await page.locator("[data-secondary-panel][open]").count(), 0);
      assert.equal(await page.locator("#start-button").isVisible(), true);
      assert.equal(await page.locator("#target-path-add-input").isVisible(), true);
      assert.equal(await page.locator("#event-log").isVisible(), true);
      assert.equal(await page.locator("#password-statistics-list").isVisible(), false);
      assert.equal(await page.locator("#monitor-enabled").isVisible(), false);
      assert.equal(await page.locator("#history-search").isVisible(), false);
    }
    await checkDefault();
    assert.equal(await page.locator("body").evaluate((node) => node.classList.contains("is-compact")), true);

    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 900 });
      for (const feature of ["extract", "cleanup", "netdisk", "tools"]) {
        await page.evaluate(async (name) => { switchFeature(name); await ensureFeatureLoaded(name); scrollTo(0, 0); }, feature);
        await page.waitForFunction(() => getComputedStyle(document.querySelector(".feature-view.is-active")).opacity === "1");
        const expected = { extract: ["#start-button", "#target-path-add-input"], cleanup: ["#scan-cleanup-button", "#cleanup-target-paths-add-input"], netdisk: ["#netdisk-scan-button", "#netdisk-source-url"], tools: ["#folder-tool-scan", "#folder-tool-targets-add-input"] }[feature];
        for (const selector of expected) {
          assert.equal(await page.locator(selector).isVisible(), true);
          const rect = await page.locator(selector).boundingBox();
          assert.ok(rect.y >= 0 && rect.y + rect.height <= 900, `${width} 像素 ${feature} 核心控件应在首屏内：${selector}`);
        }
        assert.equal(await page.locator("[data-secondary-panel][open]").count(), 0, "切换功能或加载数据不应自动展开低频区域");
        if (feature === "cleanup") {
          assert.equal(await page.locator("#preview-download-junk").isVisible(), false);
          assert.equal(await page.locator("#save-cleanup-rules-button").isVisible(), false);
        }
        if (feature === "netdisk") assert.equal(await page.locator("#netdisk-force-refresh").isVisible(), false);
        const issues = await page.evaluate(() => {
          const found = [];
          if (document.documentElement.scrollWidth > innerWidth + 1) found.push("页面横向溢出");
          for (const node of document.querySelectorAll(".feature-view.is-active button, .feature-view.is-active summary, .feature-view.is-active textarea, .feature-view.is-active input")) {
            if (!node.getClientRects().length) continue;
            const rect = node.getBoundingClientRect();
            if (rect.left < 0 || rect.right > innerWidth + 1) found.push(node.id || node.className);
          }
          return found;
        });
        assert.deepEqual(issues, [], `${width} 像素 ${feature} 默认界面应完整显示`);
        await page.screenshot({ path: path.join(output, `simple-workspace-${feature}-${width}.png`) });
      }
    }

    // 不打开密码、后缀或监控设置，直接添加目录并完成一次临时压缩包解压。
    await page.evaluate(() => { switchFeature("extract"); scrollTo(0, 0); });
    await page.locator("#target-path-add-input").fill(data.archives);
    await page.locator("#start-button").click();
    await page.waitForFunction(() => !extractionRunning && elements.summarySuccess.textContent === "1" && elements.taskState.textContent === "全部完成");
    assert.equal(fs.existsSync(path.join(data.archives, "test", "extracted.txt")), true);
    assert.equal(await page.locator("#extraction-settings-panel").isVisible(), false);
    assert.equal(await page.locator("#monitor-settings-panel").isVisible(), false);
    assert.ok((await page.locator("#event-log").textContent()).includes("test.7z"));
    await page.waitForFunction(() => settingsAutoSaveTimer === null && settingsSaveRequest === null);

    // 快捷定位主动展开目标；展开和收起本身不提交配置或重新执行任务。
    const before = await page.evaluate(() => readSettings());
    const postCount = posts.length;
    await page.locator("#workspace-navigation > summary").click();
    await page.locator('button[data-scroll-target="configuration-title"]').click();
    assert.equal(await page.locator("#extraction-settings-panel").isVisible(), true);
    assert.equal(await page.locator("#password-quick-add-input").isVisible(), true);
    assert.ok((await page.locator("#password-statistics-list").textContent()).includes("普通密码"));
    assert.equal(await page.locator('#password-statistics-list input[type="password"]').count(), 0);
    await page.locator('[data-extraction-tool][aria-controls="extraction-settings-panel"]').press("Enter");
    assert.equal(await page.locator("#extraction-settings-panel").isVisible(), false);
    assert.deepEqual(await page.evaluate(() => readSettings()), before);
    assert.equal(posts.length, postCount);

    // 原生拖入样本应主动展开样本库，避免上传成功信息被折叠区隐藏。
    await page.evaluate(() => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(["用于简洁布局验证的垃圾样本"], "界面测试样本.txt", { type: "text/plain" }));
      document.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: transfer }));
    });
    await page.waitForFunction(() => !cleanupBusy && elements.junkUploadState.dataset.state === "saved" && document.querySelector("#junk-library-panel").open);
    assert.equal(await page.locator("#junk-upload-state").isVisible(), true);
    assert.equal(fs.existsSync(path.join(path.dirname(data.tools), "junk_files", "界面测试样本.txt")), true);
    assert.equal(await page.locator("#cleanup-detection-settings").evaluate((node) => node.open), false);

    await page.reload();
    await page.waitForFunction(() => applicationStarted);
    await page.evaluate(() => switchFeature("extract"));
    await checkDefault();
    assert.deepEqual(await page.evaluate(() => folderEditors.extract.values), [data.archives]);
    assert.equal(dialogs, 0);
    assert.deepEqual(external, []);
    assert.deepEqual(errors, []);
    console.log("默认折叠、四种尺寸首屏、核心解压闭环、明文密码展开、快捷定位、拖入样本自动展开与配置保留检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

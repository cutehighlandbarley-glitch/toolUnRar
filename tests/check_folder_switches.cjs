// 使用隔离服务验证目录开关的真实保存、扫描、队列与页面操作。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench", "--folder-switches"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timeout = setTimeout(() => reject(new Error("目录开关测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timeout); reader.close(); resolve(JSON.parse(line)); });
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
    const errors = [], posts = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    page.on("request", (request) => { if (request.method() === "POST") posts.push({ url: new URL(request.url()).pathname, payload: request.postDataJSON() }); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    const child = path.join(data.archives, "关闭子目录");
    const missing = path.join(path.dirname(data.archives), "离线目录");
    async function add(id, text) {
      await page.locator(`#${id}-add-input`).fill(text);
      await page.locator(`#${id}-add-input`).press("Enter");
    }
    async function toggle(directory, enabled) {
      await page.getByRole("switch", { name: `启用路径 ${directory}`, exact: true }).setChecked(enabled);
    }
    async function settled(kind) {
      await page.waitForFunction((name) => name === "extract"
        ? settingsAutoSaveTimer === null && settingsSaveRequest === null && elements.settingsSaveState.dataset.state === "saved"
        : cleanupAutoSaveTimer === null && cleanupSaveRequest === null && elements.cleanupSaveState.dataset.state === "saved", kind);
    }
    await add("target-path", [data.archives, child, missing].join("\n"));
    await toggle(child, false);
    await toggle(missing, false);
    await settled("extract");
    let config = await page.evaluate(() => api("/api/config"));
    assert.deepEqual(config.target_paths, [data.archives, child, missing]);
    assert.deepEqual(config.disabled_target_paths, [child, missing]);
    assert.match(await page.locator("#target-path-editor .extension-count").textContent(), /启用 1 \/ 3/);
    await page.reload();
    await page.waitForFunction(() => applicationStarted);
    assert.equal(await page.getByRole("switch", { name: `启用路径 ${child}`, exact: true }).isChecked(), false);

    // 关闭上级优先，即使子项自身打开，也不能启动扫描。
    await toggle(data.archives, false);
    await toggle(child, true);
    await settled("extract");
    assert.match(await page.locator("#target-path-editor").textContent(), /上级已关闭/);
    const startedBefore = posts.filter((item) => item.url === "/api/start").length;
    await page.locator("#start-button").click();
    assert.equal(posts.filter((item) => item.url === "/api/start").length, startedBefore);
    await toggle(child, false);
    await toggle(data.archives, true);
    await settled("extract");

    await page.evaluate(async () => { switchFeature("cleanup"); await ensureFeatureLoaded("cleanup"); });
    assert.equal(await page.locator("#cleanup-view #target-path-editor").isVisible(), true);
    assert.deepEqual(await page.evaluate(() => folderEditors.cleanup.disabledValues), [child, missing]);
    await page.locator("#scan-cleanup-button").click();
    await page.waitForFunction(() => !cleanupBusy && Boolean(cleanupScanId));
    assert.equal(await page.evaluate(() => cleanupCandidates.length), 1);
    assert.match(await page.evaluate(() => cleanupCandidates[0].relative_path), /可清理/);
    await toggle(data.archives, false);
    await settled("cleanup");
    assert.equal(await page.evaluate(() => cleanupScanId), "");
    assert.equal(await page.locator("#clean-selected-button").isDisabled(), true);

    await page.evaluate(() => { switchFeature("tools"); });
    await add("target-path", [data.tools, path.join(data.tools, "关闭子目录")].join("\n"));
    await toggle(path.join(data.tools, "关闭子目录"), false);
    await expandSecondaryPanels(page);
    await page.locator('[data-file-tool-tab="rename"]').click();
    await page.locator("#local-rename-prefix").fill("新_");
    await page.locator("#local-tools-scan").click();
    await page.waitForFunction(() => !workbench.busy && workbench.scan !== null);
    assert.equal(await page.evaluate(() => workbench.scan.candidates.some((item) => item.source.includes("不应重命名"))), false);
    await toggle(data.tools, false);
    assert.equal(await page.evaluate(() => workbench.scan), null);
    assert.equal(await page.locator("#local-tools-apply").isDisabled(), true);
    await settled("extract");
    await page.reload();
    await page.waitForFunction(() => applicationStarted);
    const disabled = [data.archives, child, missing, data.tools, path.join(data.tools, "关闭子目录")];
    assert.deepEqual(await page.evaluate(() => folderEditors.tools.disabledValues), disabled);
    assert.deepEqual(await page.evaluate(() => folderEditors.extract.disabledValues), disabled);

    await page.evaluate(() => { switchFeature("extract"); WorkspaceLayout.reveal(document.getElementById("queue-title")); });
    await add("queue-targets", [data.archives, child].join("\n"));
    // 队列开关与主目录独立，刷新后仍保留。
    const queueSwitch = page.locator("#queue-targets").getByRole("switch", { name: `启用路径 ${child}`, exact: true });
    await queueSwitch.uncheck();
    await page.reload();
    await page.waitForFunction(() => applicationStarted);
    assert.deepEqual(await page.evaluate(() => folderEditors.queue.disabledValues), [child]);
    await page.evaluate(() => WorkspaceLayout.reveal(document.getElementById("queue-title")));
    await page.locator("#queue-add").click();
    await page.waitForFunction(() => workbench.queue?.tasks.some((item) => item.state === "completed"));
    const submitted = posts.find((item) => item.url === "/api/queue/enqueue");
    assert.deepEqual(submitted.payload.target_paths, [data.archives, child]);
    assert.deepEqual(submitted.payload.disabled_target_paths, [child]);
    assert.equal(fs.existsSync(path.join(child, "不应解压.7z")), true);
    assert.equal(fs.existsSync(path.join(child, "不应清理.tmp")), true);
    assert.equal(fs.existsSync(path.join(data.tools, "关闭子目录", "不应重命名.txt")), true);
    assert.equal(fs.existsSync(path.join(data.archives, "test", "extracted.txt")), true);
    assert.deepEqual(await page.evaluate(() => folderEditors.queue.values), []);
    assert.deepEqual(await page.evaluate(() => folderEditors.extract.disabledValues), disabled);

    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 900 });
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1 ||
        [...document.querySelectorAll("#target-path .folder-path-item")].some((row) => row.scrollWidth > row.clientWidth + 1));
      assert.equal(overflow, false, `${width} 像素下开关不能造成溢出`);
    }
    fs.mkdirSync(path.join(root, "build/ui-check"), { recursive: true });
    await page.locator("#target-path-editor").screenshot({ path: path.join(root, "build/ui-check/folder-switches-360.png") });
    assert.equal(dialogs, 0);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log("目录开关的保存、刷新、父子排除、全部关闭、真实扫描、旧预览失效、队列快照、实际解压及窄屏检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

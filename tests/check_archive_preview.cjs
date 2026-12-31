// 隔离服务中验证解压预览、停止、跨窗口接回与源包策略。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py",
    "--workbench", "--extract-progress", "--archive-preview"],
    { cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"] });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const line = await new Promise((resolve, reject) => {
      const reader = createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("预览测试服务启动超时")), 20000);
      reader.once("line", (text) => { clearTimeout(timer); reader.close(); resolve(text); });
      fixture.once("error", reject);
    });
    const { url, archives } = JSON.parse(line);
    browser = await chromium.launch();
    const page = await browser.newPage({ reducedMotion: "reduce", viewport: { width: 1280, height: 800 } });
    page.setDefaultTimeout(12000);
    const errors = [];
    const writes = [];
    const shots = path.join(root, "build/ui-check");
    fs.mkdirSync(shots, { recursive: true });
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", (route) => {
      const req = route.request();
      if (!req.url().startsWith(url)) return route.abort();
      if (req.method() === "POST") writes.push(new URL(req.url()).pathname);
      return route.continue();
    });
    await page.goto(url + "?desktop=1");
    const ready = () => page.waitForFunction(() => applicationStarted);
    const saved = () => page.waitForFunction(() => settingsAutoSaveTimer === null
      && settingsSaveRequest === null && elements.settingsSaveState.dataset.state === "saved");
    await ready();
    await page.locator("#target-path-add-input").fill(archives);
    await page.locator("#target-path-add-input").press("Enter");
    await saved();
    assert.equal(await page.locator("#source-policy").isChecked(), true);
    await page.locator("#source-policy").uncheck();
    assert.equal(await page.locator("#delete-after-success").isChecked(), false);
    await saved();
    await page.reload();
    await ready();
    assert.equal(await page.locator("#source-policy").isChecked(), false);
    await page.locator("#preview-archives").click();
    await page.waitForFunction(() => ArchivePreview.running && document.querySelector("#archive-preview-status").textContent.includes("已发现"));
    assert.equal(await page.locator("#start-button").isDisabled(), true);
    await page.reload();
    await ready();
    await page.waitForFunction(() => ArchivePreview.running);
    await page.locator("#archive-preview-control").click();
    await page.waitForFunction(() => !ArchivePreview.running);
    assert.match(await page.locator("#archive-preview-status").innerText(), /已停止/);
    assert.equal(writes.filter(p => p === "/api/extract/preview").length, 1, "重新连接只能读取原操作");
    assert.equal(await page.locator("#start-button").isEnabled(), true);
    await page.locator("#preview-archives").click();
    await page.waitForFunction(() => document.querySelectorAll("#archive-preview-list li").length === 3);
    assert.match(await page.locator("#archive-preview-policy").innerText(), /保留源包/);
    for (const state of ["existing", "new", "blocked"]) {
      assert.equal(await page.locator('#archive-preview-list [data-state="' + state + '"]').count(), 1);
    }
    assert.equal(await page.locator(".task-status-strip").isVisible(), false);
    assert.equal(writes.includes("/api/start"), false);
    assert.equal(fs.existsSync(path.join(archives, "test")), false);
    assert.equal(fs.readFileSync(path.join(archives, "目标被占用"), "utf8"), "keep");
    assert.equal(fs.existsSync(path.join(archives, "test.7z")), true);
    await page.screenshot({ path: path.join(shots, "archive-preview.png") });
    await page.locator("#source-policy").check();
    await saved();
    assert.match(await page.locator("#archive-preview-policy").innerText(), /已更改/);
    await page.evaluate(() => elements.deleteAfterSuccess.click());
    await saved();
    assert.equal(await page.locator("#source-policy").isChecked(), false);
    assert.match(await page.locator("#archive-preview-policy").innerText(), /保留源包/);
    await page.setViewportSize({ width: 375, height: 755 });
    await page.locator('[data-workspace-pane-target="results"]').click();
    await page.screenshot({ path: path.join(shots, "archive-preview-mobile.png") });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.locator("#archive-preview-list li").last().scrollIntoViewIfNeeded();
    assert.equal(await page.locator("#archive-preview-list li").last().evaluate((node) => {
      const box = node.getBoundingClientRect();
      return box.bottom <= innerHeight && box.top >= 0;
    }), true);
    await page.locator("#archive-preview-control").click();
    assert.equal(await page.locator("#preview-archives").isVisible(), true);
    assert.equal(await page.locator("#archive-preview").isVisible(), false);
    assert.deepEqual(errors, []);
    console.log("真实浏览器解压预览、停止、刷新接回、目录判别、双向保存、桌面和手机布局均通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

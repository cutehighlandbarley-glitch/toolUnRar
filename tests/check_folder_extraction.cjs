// 使用临时文件验证唯一子文件夹的预览、上移、同名外壳、关闭路径和网页撤销。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels, openWorkspaceTool, closeWorkspaceTool, openRunRecordDetails } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--folder-extraction"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timeout = setTimeout(() => reject(new Error("文件夹上移测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timeout); reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce" });
    const external = [], errors = [], posts = [];
    await context.route("**/*", (route) => {
      if (route.request().url().startsWith(data.url)) return route.continue();
      external.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST") posts.push(new URL(request.url()).pathname); });
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    await page.evaluate(() => switchFeature("tools"));
    await expandSecondaryPanels(page);
    await page.locator("#folder-tool-targets-add-input").fill([data.target, data.closed].join("\n"));
    await page.locator("#folder-tool-targets-add-input").press("Enter");
    await page.locator("#folder-tool-targets").getByRole("switch", { name: `启用路径 ${data.closed}`, exact: true }).uncheck();

    async function scan() {
      await page.locator("#folder-tool-scan").click();
      await page.waitForFunction(() => !folderToolBusy && Boolean(folderToolScanId));
    }
    await scan();
    const candidates = await page.evaluate(() => folderToolCandidates);
    assert.equal(candidates.length, 5);
    assert.equal(candidates.filter((item) => item.type === "directory").length, 3);
    assert.equal(candidates.find((item) => item.source === data.deep).levels, 3);
    assert.equal(candidates.find((item) => item.source === data.deep_file).levels, 2);
    assert.equal(candidates.some((item) => item.source.includes("关闭")), false);
    assert.match(await page.locator("#folder-tool-list").innerText(), /子文件夹 · 内容.v1/);
    assert.match(await page.locator("#folder-tool-list").innerText(), /原文件夹：/);
    assert.match(await page.locator("#folder-tool-list").innerText(), /上移 3 级/);
    assert.equal(fs.existsSync(data.child), true, "扫描只能预览");
    assert.equal(posts.includes("/api/folder-tools/apply"), false);
    for (const width of [1280, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 850 });
      if (width < 960) await page.locator('[data-workspace-pane-target="results"]').click();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1 ||
        [...document.querySelectorAll(".folder-tool-item, .folder-tool-copy code")].some((element) => element.scrollWidth > element.clientWidth + 1)), false, `${width} 像素下预览不能溢出`);
    }
    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });
    await page.screenshot({ path: path.join(output, "folder-extraction-360.png") });
    await page.setViewportSize({ width: 1280, height: 850 });
    await page.screenshot({ path: path.join(output, "folder-extraction-1280.png") });
    await openWorkspaceTool(page, "folder-processing-settings");
    await page.locator("#folder-tool-naming").selectOption("folder_file");
    assert.equal(await page.locator("#folder-tool-apply").isDisabled(), true);
    assert.equal(await page.evaluate(() => folderToolScanId), "");
    await page.locator("#folder-tool-naming").selectOption("file");
    await closeWorkspaceTool(page);
    await scan();
    await page.locator("#folder-tool-select-all").uncheck();
    await page.locator(".folder-tool-item").filter({ hasText: "子文件夹 · 内容.v1" }).locator("input").check();
    await page.locator("#folder-tool-apply").click();
    await page.waitForFunction(() => !folderToolBusy && elements.folderToolState.textContent === "整理完成");
    const destination = path.join(data.target, "内容.v1");
    assert.equal(fs.existsSync(path.dirname(data.child)), false);
    assert.equal(fs.readFileSync(path.join(destination, "一.txt"), "utf8"), "one");
    assert.equal(fs.existsSync(path.join(destination, "空子目录")), true);
    assert.equal(fs.existsSync(data.single), true, "未选择的文件必须保留");
    assert.equal(fs.existsSync(path.join(data.closed, "关闭内容", "一.txt")), true);
    await openRunRecordDetails(page, "tools");
    await page.locator(".workbench-details:has(#local-history-list) > summary").click();
    await page.locator("#local-history-refresh").click();
    await page.waitForFunction(() => document.querySelector("#local-history-list").textContent.includes("唯一子文件夹上移"));
    await page.locator("#local-history-list .local-undo-button").click();
    await page.waitForFunction(() => document.querySelector("#local-history-list").textContent.includes("已撤销"));
    assert.equal(fs.readFileSync(path.join(data.child, "二.txt"), "utf8"), "two");
    assert.equal(fs.existsSync(destination), false);
    await closeWorkspaceTool(page);

    for (const [label, original, final] of [
      ["子文件夹 · 多文件.v2", data.deep, path.join(data.target, "多文件.v2")],
      ["文件 · 最深文件.txt", data.deep_file, path.join(data.target, "最深文件.txt")],
    ]) {
      await scan();
      await page.locator("#folder-tool-select-all").uncheck();
      await page.locator(".folder-tool-item").filter({ hasText: label }).locator("input").check();
      await page.locator("#folder-tool-apply").click();
      await page.waitForFunction(() => !folderToolBusy && elements.folderToolState.textContent === "整理完成");
      assert.equal(fs.existsSync(original), false);
      assert.equal(fs.existsSync(final), true, "一次执行必须到达最终位置");
      await openRunRecordDetails(page, "tools");
      await page.locator("#local-history-refresh").click();
      await page.waitForFunction(() => document.querySelectorAll("#local-history-list .local-undo-button").length === 1);
      await page.locator("#local-history-list .local-undo-button").click();
      await page.waitForFunction(() => document.querySelectorAll("#local-history-list .local-undo-button").length === 0);
      assert.equal(fs.existsSync(original), true, "一次撤销必须还原所有嵌套层级");
      assert.equal(fs.existsSync(final), false);
      await closeWorkspaceTool(page);
    }

    await scan();
    await page.locator("#folder-tool-select-all").uncheck();
    await page.locator(".folder-tool-item").filter({ hasText: "子文件夹 · 同名" }).locator("input").check();
    await page.locator("#folder-tool-apply").click();
    await page.waitForFunction(() => !folderToolBusy && elements.folderToolState.textContent === "整理完成");
    assert.equal(fs.existsSync(data.same), false);
    assert.equal(fs.readFileSync(path.join(path.dirname(data.same), "一.txt"), "utf8"), "one");
    assert.equal(dialogs, 0);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log("唯一子项的四种尺寸、类型与层数预览、只读扫描、深层优先、多级一次上移及撤销、同名外壳和关闭路径检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

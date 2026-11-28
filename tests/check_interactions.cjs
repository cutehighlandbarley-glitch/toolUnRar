// 所有操作使用隔离服务，剪贴板由测试替身接收，不操作用户文件或真实剪贴板。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { openWorkspaceTool, closeWorkspaceTool } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--download-junk", "--stream-results"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      reader.once("line", (line) => { reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, reducedMotion: "reduce" });
    await page.addInitScript(() => {
      window.testClipboard = [];
      Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (text) => { window.testClipboard.push(text); } } });
    });
    const errors = [], posts = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs++; dialog.dismiss(); });
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname !== "/api/workspace-settings") posts.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    const mode = page.getByRole("combobox", { name: "任务类型" });
    await mode.selectOption("tools");
    assert.equal(await page.evaluate(() => activeFeatureName()), "tools");
    await mode.selectOption("extract");
    assert.equal(await page.evaluate(() => activeFeatureName()), "extract");
    assert.equal(await page.locator("#workspace-mode").count(), 1);
    assert.equal(await page.locator("dialog[open]").count(), 0);

    // 四种目录列表使用同一个只读复制入口，停用路径同样可以复制。
    for (const [key, view] of [["extract", "extract"], ["cleanup", "cleanup"], ["tools", "tools"], ["queue", "extract"]]) {
      await page.evaluate(async ({ key, view, target }) => {
        switchFeature(view);
        await ensureFeatureLoaded(view);
        if (key === "queue") WorkspaceLayout.reveal(document.getElementById("queue-title"));
        folderEditors[key].setValues([target], [target]);
      }, { key, view, target: data.target });
      const editorId = { extract: "target-path-editor", cleanup: "cleanup-target-paths-editor", tools: "folder-tool-targets-editor", queue: "queue-targets-editor" }[key];
      await page.locator(`#${editorId}`).getByRole("button", { name: `复制路径 ${data.target}`, exact: true }).click();
      assert.equal(await page.evaluate(() => testClipboard.at(-1)), data.target);
      assert.equal(await page.evaluate((name) => folderEditors[name].disabledValues.length, key), 1);
    }

    await page.evaluate(() => { switchFeature("cleanup"); folderEditors.cleanup.setValues([]); });
    await page.locator("#scan-cleanup-button").click();
    assert.equal(await page.evaluate(() => document.activeElement.id), "cleanup-target-paths-add-input");
    assert.match(await page.locator("#cleanup-target-paths-state").textContent(), /先输入或浏览/);
    assert.equal(posts.filter((url) => url === "/api/cleanup/scan").length, 0);
    await page.locator("#cleanup-target-paths-add-input").fill(data.target);
    await page.locator("#scan-cleanup-button").click();
    await page.locator(".cleanup-candidate-checkbox").first().waitFor();
    await mode.selectOption("extract");
    const activeCleanup = page.locator("#workspace-activity").getByRole("button", { name: /扫描垃圾文件/ });
    await activeCleanup.click();
    assert.equal(await mode.inputValue(), "extract");
    assert.equal(await page.locator("#workspace-records-mode").inputValue(), "cleanup");
    await page.locator("#workspace-records-mode").selectOption("extract");
    await page.waitForFunction(() => !cleanupBusy && cleanupScanId);
    assert.equal(await page.locator("#workspace-records-mode").inputValue(), "extract");
    await activeCleanup.getByText(/查看结果/).waitFor();
    await activeCleanup.click();
    assert.equal(await page.locator("#workspace-records-mode").inputValue(), "cleanup");
    await mode.selectOption("cleanup");

    const search = page.locator("#cleanup-result-search");
    const visible = page.locator("#cleanup-candidate-list .candidate-item:visible");
    const selected = page.locator(".cleanup-candidate-checkbox:checked");
    await search.fill("252.png");
    assert.equal(await visible.count(), 1);
    await page.locator("#cleanup-select-all").check();
    assert.equal(await selected.count(), 1);
    await search.fill("999.png");
    assert.match(await page.locator("#cleanup-filter-state").textContent(), /1 项已选被筛选隐藏/);
    await page.locator("#cleanup-select-all").check();
    assert.equal(await selected.count(), 2, "筛选全选不能选择隐藏的未选项目");
    assert.match(await page.locator("#cleanup-selection-detail").textContent(), /已选 2 项.*含隐藏的 1 项/);
    await page.locator("#cleanup-reset-filters").click();
    assert.equal(await selected.count(), 2, "清除筛选不得丢失选择");
    await page.locator("#cleanup-selected-only").click();
    assert.equal(await visible.count(), 2);
    await page.locator("#cleanup-selected-only").click();
    await page.locator("#clear-cleanup-selection-button").click();
    await search.fill("重复附带");
    assert.equal(await visible.count(), 3);
    await visible.first().locator("input").click();
    await visible.last().locator("input").click({ modifiers: ["Shift"] });
    assert.equal(await selected.count(), 3, "连续选择只作用于当前显示范围");
    await page.locator("#cleanup-copy-paths").click();
    const copied = await page.evaluate(() => testClipboard.at(-1).split("\n"));
    assert.equal(copied.length, 3);
    assert.ok(copied.every((entry) => entry.includes("重复附带") && fs.existsSync(entry)));
    await search.press("Escape");
    assert.equal(await search.inputValue(), "");

    await page.locator(".result-filter-options > summary").click();
    await page.locator("#cleanup-result-source").selectOption("image");
    assert.ok(await visible.count() >= 2);
    assert.match(await page.locator("#cleanup-filter-state").textContent(), /3 项已选被筛选隐藏/);
    await page.locator("#cleanup-result-source").selectOption("all");
    await page.locator("#cleanup-result-order").selectOption("size");
    const sizes = await visible.evaluateAll((rows) => rows.map((row) => row.cleanupCandidate.size));
    assert.deepEqual(sizes, [...sizes].sort((a, b) => b - a));
    await search.fill("<script>没有匹配的文件</script>");
    assert.equal(await visible.count(), 0);
    assert.equal(await selected.count(), 3);
    assert.equal(await page.locator("[data-filter-empty]").count(), 1);
    assert.equal(await page.locator("#cleanup-select-all").isDisabled(), true);
    assert.equal(await page.locator("#cleanup-candidate-list script").count(), 0);
    await page.locator("#cleanup-reset-filters").click();

    // 不偷焦点，悬停期间不会自动消失；关闭和键盘退出都不产生确认弹窗。
    await search.focus();
    await page.evaluate(() => toast("可暂停阅读的长提示\n第二行信息"));
    assert.equal(await page.evaluate(() => document.activeElement.id), "cleanup-result-search");
    await page.locator("#toast-region .toast").hover();
    await page.waitForTimeout(4500);
    assert.equal(await page.locator("#toast-region .toast").count(), 1);
    await page.getByRole("button", { name: "关闭提示", exact: true }).click();
    assert.equal(await page.locator("#toast-region .toast").count(), 0);
    await page.evaluate(() => toast("错误可手动关闭", "error"));
    await page.getByRole("button", { name: "关闭提示", exact: true }).focus();
    await page.keyboard.press("Escape");
    assert.equal(await page.locator("#toast-region .toast").count(), 0);
    assert.equal(await page.evaluate(() => document.activeElement.id), "cleanup-result-search");
    const scanPosts = posts.filter((url) => url === "/api/cleanup/scan").length;
    await page.evaluate(() => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", ctrlKey: true, isComposing: true, bubbles: true })));
    assert.equal(posts.filter((url) => url === "/api/cleanup/scan").length, scanPosts, "输入法组字期间不能触发文件任务快捷键");

    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });
    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 1000 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true, "新增操作在窄屏不能横向溢出");
      if (width < 960) await page.locator('[data-workspace-pane-target="results"]').click();
      await page.locator(".result-explorer").screenshot({ path: path.join(output, `interaction-results-${width}.png`) });
      if (width < 960) await page.locator('[data-workspace-pane-target="input"]').click();
      await page.locator("#cleanup-target-paths-editor").screenshot({ path: path.join(output, `interaction-folders-${width}.png`) });
    }
    await page.getByRole("switch", { name: `启用路径 ${data.target}`, exact: true }).setChecked(false);
    assert.equal(await page.locator("#cleanup-candidate-list .candidate-item").count(), 0);
    assert.match(await page.locator("#cleanup-candidate-list").textContent(), /旧扫描结果已失效/);
    assert.equal(await page.locator("#clean-selected-button").isDisabled(), true);
    await page.locator("#scan-cleanup-button").click();
    assert.equal(await page.evaluate(() => document.activeElement.getAttribute("role")), "switch");
    assert.equal(posts.filter((url) => url === "/api/cleanup/scan").length, 1);
    assert.equal(posts.filter((url) => /\/(?:cleanup\/clean|start|folder-tools\/apply|local-tools\/apply)$/.test(url)).length, 0);
    assert.equal(dialogs, 0);
    assert.deepEqual(errors, []);
    console.log("搜索筛选、可见范围全选、隐藏选择提示、连续选择、排序、路径复制、错误定位、运行标记、提示阅读及四种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

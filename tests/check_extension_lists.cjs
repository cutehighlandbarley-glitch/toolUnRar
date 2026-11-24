// 在临时服务中验证后缀列表的添加、删除、去重、持久化和窄屏展示。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "build/ui-check");
  fs.mkdirSync(output, { recursive: true });
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("后缀测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timer); reader.close(); resolve(line); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce" });
    await context.route("**/*", (route) => route.request().url().startsWith(url) ? route.continue() : route.abort());
    const page = await context.newPage();
    const errors = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    await page.goto(url);
    await page.waitForFunction(() => applicationStarted && extensionEditors.included.loaded);
    await expandSecondaryPanels(page);
    await page.evaluate(() => { switchFeature("extract"); WorkspaceLayout.reveal(document.querySelector("#extraction-settings-panel .settings-section")); });
    const original = await page.evaluate(() => readSettings());
    assert.deepEqual(original.extensions, [".7z"]);
    assert.equal(await page.locator("#extensions").evaluate((node) => node.tagName), "UL");

    async function saved(key, values) {
      await page.waitForFunction(async ({ key, values }) => JSON.stringify((await api("/api/config"))[key]) === JSON.stringify(values), { key, values });
      await page.waitForFunction(() => settingsAutoSaveTimer === null && elements.settingsSaveState.dataset.state === "saved");
    }
    await page.locator("#extension-add-input").fill("ZIP，rar; .TAR.GZ zip");
    await page.locator("#extension-add-input").press("Enter");
    const included = [".tar.gz", ".rar", ".zip", ".7z"];
    await saved("extensions", included);
    assert.equal(await page.locator("#extensions .extension-item").count(), 4);
    await page.locator("#extension-add-input").fill(".ZIP 7z");
    await page.locator("#extension-add-button").click();
    assert.equal(await page.locator("#extensions .extension-item").count(), 4);
    assert.match(await page.locator("#extensions-state").textContent(), /未重复添加/);

    // 混合有效和无效后缀时整批拒绝，并保留原始输入。
    await page.locator("#extension-add-input").fill("cab, ../bad");
    await page.locator("#extension-add-button").click();
    assert.deepEqual(await page.evaluate(() => extensionEditors.included.values), included);
    assert.equal(await page.locator("#extension-add-input").inputValue(), "cab, ../bad");
    assert.equal(await page.locator("#extension-add-input").getAttribute("aria-invalid"), "true");
    await page.locator("#extension-add-input").fill("下一项尚未添加");
    await page.evaluate(() => saveConfiguration(false));
    assert.equal(await page.locator("#extension-add-input").inputValue(), "下一项尚未添加");
    await page.locator("#extension-add-input").clear();

    await page.locator("#extensions").getByRole("button", { name: "删除 .rar", exact: true }).click();
    const remaining = [".tar.gz", ".zip", ".7z"];
    await saved("extensions", remaining);
    await page.locator("#excluded-extension-add-input").evaluate((input) => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text", "ZIP\r\n.Tar.Gz\nzip");
      input.focus();
      input.dispatchEvent(new ClipboardEvent("paste", { clipboardData, bubbles: true, cancelable: true }));
    });
    await page.locator("#excluded-extension-add-button").click();
    const excluded = await page.evaluate(() => extensionEditors.excluded.values);
    assert.ok(excluded.includes(".zip") && excluded.includes(".tar.gz"));
    await saved("excluded_extensions", excluded);
    assert.deepEqual(await page.evaluate(() => extensionEditors.included.values), remaining, "跳过后缀不应暗中修改解压列表");

    // 多次快速删除仍保存最后状态，重载后不恢复已经删除的条目。
    await page.locator("#excluded-extensions button").evaluateAll((buttons) => buttons.map((button) => button.getAttribute("aria-label"))).then(async (names) => {
      for (const name of names) await page.locator("#excluded-extensions").getByRole("button", { name, exact: true }).click();
    });
    await saved("excluded_extensions", []);
    assert.match(await page.locator("#excluded-extensions").textContent(), /暂无跳过后缀/);

    // 旧请求迟到时仍串行提交最新列表，不撤回新添加的后缀。
    await page.evaluate(() => {
      window.suffixOriginalApi = api;
      let delay = true;
      const gate = new Promise((resolve) => { window.releaseSuffixSave = resolve; });
      api = async (url, options) => {
        if (url === "/api/config" && options?.method === "POST" && delay) {
          delay = false;
          window.suffixSaveEntered = true;
          await gate;
        }
        return window.suffixOriginalApi(url, options);
      };
      window.firstSuffixSave = saveConfiguration(false);
    });
    await page.waitForFunction(() => window.suffixSaveEntered === true);
    await page.locator("#extension-add-input").fill("cab");
    await page.locator("#extension-add-input").press("Enter");
    await page.evaluate(() => {
      window.nextSuffixSave = saveConfiguration(false);
      window.releaseSuffixSave();
    });
    await page.evaluate(async () => {
      try { await Promise.all([window.firstSuffixSave, window.nextSuffixSave]); }
      finally { api = window.suffixOriginalApi; }
    });
    await saved("extensions", [".tar.gz", ".cab", ".zip", ".7z"]);
    assert.deepEqual(await page.evaluate(() => extensionEditors.included.values), [".tar.gz", ".cab", ".zip", ".7z"]);
    await page.locator("#extensions").getByRole("button", { name: "删除 .cab", exact: true }).click();
    await saved("extensions", remaining);
    await page.reload();
    await page.waitForFunction(() => applicationStarted && extensionEditors.included.loaded);
    await expandSecondaryPanels(page);
    assert.deepEqual(await page.evaluate(() => extensionEditors.included.values), remaining);
    assert.deepEqual(await page.evaluate(() => extensionEditors.excluded.values), []);
    await page.evaluate(() => WorkspaceLayout.reveal(document.querySelector("#extraction-settings-panel .settings-section")));

    // 复合后缀、长后缀与大量列表项均在卡片内换行，删除按钮仍能访问。
    await page.locator("#excluded-extension-add-input").fill("tar.gz；" + "很长的测试后缀".repeat(20) + " " + Array.from({ length: 36 }, (_, index) => `test${index}`).join(" "));
    await page.locator("#excluded-extension-add-input").press("Enter");
    await saved("excluded_extensions", await page.evaluate(() => extensionEditors.excluded.values));
    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 850 });
      const issues = await page.evaluate(() => {
        const problems = [];
        if (document.documentElement.scrollWidth > innerWidth + 1) problems.push("页面横向溢出");
        for (const node of document.querySelectorAll(".extension-editor, .extension-item, .extension-item code, .extension-add-action input, .extension-remove")) {
          const rectangle = node.getBoundingClientRect();
          if (rectangle.left < -1 || rectangle.right > innerWidth + 1 || node.scrollWidth > node.clientWidth + 1) problems.push(node.className);
        }
        return problems;
      });
      assert.deepEqual(issues, [], `${width} 像素下后缀列表应完整显示`);
      await page.locator(".extension-grid").screenshot({ path: path.join(output, `extension-lists-${width}.png`) });
    }
    await page.locator("#extensions").getByRole("button", { name: "删除 .tar.gz", exact: true }).click();
    await page.locator("#extensions").getByRole("button", { name: "删除 .zip", exact: true }).click();
    await saved("extensions", [".7z"]);
    assert.equal(await page.locator("#extensions").getByRole("button", { name: "删除 .7z", exact: true }).isDisabled(), true);
    assert.equal(dialogs, 0, "添加和删除不得弹出确认窗口");
    assert.deepEqual(errors, [], "后缀列表不得出现脚本异常");
    console.log("后缀列表的添加、删除、自动去重、整批校验、自动保存、刷新持久化及四种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

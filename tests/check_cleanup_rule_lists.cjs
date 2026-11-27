// 在隔离服务中检查名称规则列表，不对用户目录执行清理。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { expandSecondaryPanels, openWorkspaceTool, closeWorkspaceTool } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "build/ui-check");
  fs.mkdirSync(output, { recursive: true });
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--rules"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("清理规则测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timer); reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce" });
    await context.route("**/*", (route) => route.request().url().startsWith(data.url) ? route.continue() : route.abort());
    const page = await context.newPage();
    const errors = [];
    const requests = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    page.on("request", (request) => { if (request.method() === "POST") requests.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    await expandSecondaryPanels(page);
    await page.evaluate(async () => {
      switchFeature("cleanup");
      await ensureFeatureLoaded("cleanup");
      document.querySelector(".cleanup-settings-section").open = true;
    });
    assert.equal(await page.locator("#cleanup-file-patterns").evaluate((node) => node.tagName), "UL");
    assert.equal(await page.locator("#cleanup-directory-patterns").evaluate((node) => node.tagName), "UL");
    await page.locator("#cleanup-target-paths-add-input").fill(data.target);
    await page.locator("#cleanup-target-paths-add-input").press("Enter");
    await openWorkspaceTool(page, "cleanup-detection-settings");

    async function settled() {
      await page.waitForFunction(() => Object.values(cleanupRuleEditors).every((editor) => !editor.pending));
    }
    async function saved() {
      await page.waitForFunction(async () => {
        if (cleanupAutoSaveTimer !== null || cleanupSaveRequest !== null || elements.cleanupSaveState.dataset.state !== "saved") return false;
        const stored = await api("/api/cleanup/rules");
        const current = readCleanupRules();
        return ["file_patterns", "directory_patterns"].every((key) => JSON.stringify(stored[key]) === JSON.stringify(current[key]));
      });
    }
    async function add(input, value) {
      await page.locator(input).fill(value);
      await page.locator(input).press("Enter");
      await settled();
    }
    await page.evaluate(() => {
      for (const editor of Object.values(cleanupRuleEditors)) for (const value of editor.values) editor.remove(value);
    });
    await saved();
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.file_patterns.values), []);
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.directory_patterns.values), []);
    await add("#cleanup-file-rule-input", "*.TMP，*.tmp;广告 名称.txt;Straße.txt;STRASSE.TXT");
    await saved();
    const files = ["*.TMP", "广告 名称.txt", "Straße.txt"];
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.file_patterns.values), files);
    await add("#cleanup-file-rule-input", "*.tmp;STRASSE.txt");
    assert.match(await page.locator("#cleanup-file-rule-state").textContent(), /未重复添加/);
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.file_patterns.values), files);

    // 粘贴多行不能吞掉换行，也不能把文件夹名称的空格分割成多条规则。
    await page.locator("#cleanup-directory-rule-input").evaluate((input) => {
      const clipboardData = new DataTransfer();
      clipboardData.setData("text", "缓存 文件夹\r\n__MACOSX\n__macosx");
      input.dispatchEvent(new ClipboardEvent("paste", { clipboardData, bubbles: true, cancelable: true }));
    });
    await page.locator("#cleanup-directory-rule-add").click();
    await settled();
    await saved();
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.directory_patterns.values), ["缓存 文件夹", "__MACOSX"]);

    // 无效批次完全拒绝，已有规则和输入草稿均保留。
    for (const invalid of ["*.log;*", "*.log;../bad", "a".repeat(201)]) {
      await add("#cleanup-file-rule-input", invalid);
      assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.file_patterns.values), files);
      assert.equal(await page.locator("#cleanup-file-rule-input").inputValue(), invalid);
      assert.equal(await page.locator("#cleanup-file-rule-input").getAttribute("aria-invalid"), "true");
    }
    await page.locator("#cleanup-file-rule-input").fill("尚未添加的 名称.txt");
    await page.evaluate(() => saveCleanupRules(false));
    assert.equal(await page.locator("#cleanup-file-rule-input").inputValue(), "尚未添加的 名称.txt");
    await page.locator("#cleanup-file-rule-input").clear();

    // 加载失败不能当成用户删空了规则，保存应停止且不发写入请求。
    const saveCount = requests.filter((name) => name === "/api/cleanup/rules").length;
    const blocked = await page.evaluate(async () => {
      cleanupRuleEditors.file_patterns.loaded = false;
      try { await saveCleanupRules(false); return false; }
      catch (error) { return error.message.includes("尚未加载"); }
      finally { cleanupRuleEditors.file_patterns.loaded = true; }
    });
    assert.equal(blocked, true);
    assert.equal(requests.filter((name) => name === "/api/cleanup/rules").length, saveCount);
    await page.evaluate(() => loadCleanupRules());

    // 只把名称作为文本展示，不把标签形状的文件名当成网页代码。
    await add("#cleanup-file-rule-input", "<script>.txt");
    await saved();
    assert.equal(await page.locator("#cleanup-file-patterns script").count(), 0);
    await page.locator("#cleanup-file-patterns").getByRole("button", { name: "删除 <script>.txt", exact: true }).click();
    await saved();
    assert.equal(requests.filter((name) => name === "/api/cleanup/scan" || name === "/api/cleanup/clean").length, 0, "编辑规则不能自动扫描或清理");

    // 保存请求串行执行，较早的响应不会覆盖较新的添加和删除。
    await page.evaluate(() => {
      window.ruleOriginalApi = api;
      let delayed = false;
      const gate = new Promise((resolve) => { window.releaseRuleSave = resolve; });
      api = async (url, options) => {
        if (url === "/api/cleanup/rules" && options?.method === "POST" && !delayed) {
          delayed = true;
          window.ruleSaveEntered = true;
          await gate;
        }
        return window.ruleOriginalApi(url, options);
      };
      window.firstRuleSave = saveCleanupRules(false);
    });
    await page.waitForFunction(() => window.ruleSaveEntered);
    await add("#cleanup-file-rule-input", "temporary.log");
    await page.locator("#cleanup-file-patterns").getByRole("button", { name: "删除 Straße.txt", exact: true }).click();
    await page.evaluate(() => { window.nextRuleSave = saveCleanupRules(false); window.releaseRuleSave(); });
    await page.evaluate(async () => {
      try { await Promise.all([window.firstRuleSave, window.nextRuleSave]); }
      finally { api = window.ruleOriginalApi; }
    });
    await saved();
    const remaining = ["*.TMP", "广告 名称.txt", "temporary.log"];
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.file_patterns.values), remaining);
    await page.reload();
    await page.waitForFunction(() => applicationStarted && cleanupRuleEditors.file_patterns.loaded);
    await expandSecondaryPanels(page);
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.file_patterns.values), remaining);
    assert.deepEqual(await page.evaluate(() => cleanupRuleEditors.directory_patterns.values), ["缓存 文件夹", "__MACOSX"]);
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.evaluate(() => document.querySelector(".cleanup-settings-section").open = true);

    // 刚添加的规则仍在校验时点击扫描，扫描必须等待且使用最新规则。
    await page.evaluate(() => {
      window.ruleOriginalApi = api;
      const gate = new Promise((resolve) => { window.releaseRuleValidation = resolve; });
      api = async (url, options) => {
        if (url === "/api/cleanup/rules/normalize") { window.ruleValidationEntered = true; await gate; }
        return window.ruleOriginalApi(url, options);
      };
    });
    await page.locator("#cleanup-file-rule-input").fill("*.bin");
    await page.locator("#cleanup-file-rule-add").click();
    await page.waitForFunction(() => window.ruleValidationEntered);
    assert.equal(await page.locator("#cleanup-file-patterns button").first().isDisabled(), true);
    await closeWorkspaceTool(page);
    await page.locator("#scan-cleanup-button").click();
    assert.equal(requests.filter((name) => name === "/api/cleanup/scan").length, 0);
    await page.evaluate(() => window.releaseRuleValidation());
    await page.waitForFunction(() => !cleanupBusy && cleanupScanId);
    assert.ok((await page.evaluate(() => cleanupCandidates.map((item) => item.relative_path))).includes("keep.bin"));
    await page.evaluate(() => { api = window.ruleOriginalApi; });
    for (const name of ["download.TMP", "temporary.log", "广告 名称.txt", "keep.bin", "缓存 文件夹/keep.dat"]) {
      assert.ok(fs.existsSync(path.join(data.target, name)), "扫描不得移动或删除临时文件");
    }
    assert.equal(requests.filter((name) => name === "/api/cleanup/clean").length, 0);
    await saved();

    // 已存数组中的逗号是名称内容，加载时不能再次拆分。
    await openWorkspaceTool(page, "cleanup-detection-settings");
    await page.evaluate(async () => {
      await api("/api/cleanup/rules", { method: "POST", body: JSON.stringify({ ...readCleanupRules(), file_patterns: ["a,b.txt", "*.TMP", "很长的名称".repeat(35)] }) });
      await loadCleanupRules();
    });
    assert.equal(await page.locator("#cleanup-file-patterns .extension-item").count(), 3);
    assert.equal((await page.evaluate(() => cleanupRuleEditors.file_patterns.values))[0], "a,b.txt");
    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 850 });
      const issues = await page.evaluate(() => {
        const problems = [];
        if (document.documentElement.scrollWidth > innerWidth + 1) problems.push("页面横向溢出");
        for (const node of document.querySelectorAll(".pattern-editor, .pattern-editor .extension-item, .pattern-editor code, .pattern-editor input, .pattern-editor .extension-remove")) {
          const rectangle = node.getBoundingClientRect();
          if (rectangle.left < -1 || rectangle.right > innerWidth + 1 || node.scrollWidth > node.clientWidth + 1) problems.push(node.className);
        }
        return problems;
      });
      assert.deepEqual(issues, [], `${width} 像素下规则列表应完整显示`);
      await page.locator(".cleanup-settings-section").screenshot({ path: path.join(output, `cleanup-rule-lists-${width}.png`) });
    }
    assert.equal(dialogs, 0, "规则增删不弹出确认窗口");
    assert.deepEqual(errors, [], "规则编辑不得出现脚本异常");
    console.log("清理规则列表的增删、Unicode 去重、通配和空格保留、整批校验、串行保存、刷新持久化、扫描等待及四种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

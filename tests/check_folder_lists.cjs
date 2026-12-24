// 在临时目录验证四种路径列表，不提交扫描、解压、移动、清理或队列任务。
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
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--folder-lists"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("路径列表测试服务启动超时")), 15000);
      lines.once("line", (line) => { clearTimeout(timer); lines.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 900 } });
    await context.addInitScript((paths) => {
      // 模拟旧版本保存在本机浏览器中的整理目录和队列草稿。
      if (!localStorage.getItem("folderListFixtureSeeded")) {
        localStorage.setItem("toolUnRar.folderToolSettings", JSON.stringify({
          target_paths: [paths[0], paths[1], paths[6]], disabled_target_paths: [paths[6]], naming_mode: "folder_file", recursive: true,
        }));
        localStorage.setItem("toolUnRar.queueDraftPaths", JSON.stringify(paths.slice(0, 1)));
        localStorage.setItem("folderListFixtureSeeded", "1");
      }
    }, data.paths);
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
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname !== "/api/workspace-settings") posts.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted && folderEditors.extract.loaded);
    const mounted = await page.locator("[data-folder-list]").evaluateAll((roots) => roots.map((root) => {
      const id = root.dataset.folderList;
      const input = root.querySelector(".extension-add-input");
      const state = root.querySelector(".extension-state");
      return root.querySelector(".folder-path-list")?.id === id
        && root.querySelector("label")?.control === input
        && input.getAttribute("aria-describedby") === state.id
        && root.querySelector(".picker-button")?.dataset.target === id
        && getComputedStyle(root).containerName === "folder-list";
    }));
    assert.deepEqual(mounted, Array(3).fill(true), "本机、SSH、清理、文件工具和队列共享目录组件");
    const values = (key) => page.evaluate((name) => folderEditors[name].values, key);
    async function add(id, text) {
      await page.locator(`#${id}-add-input`).fill(text);
      await page.locator(`#${id}-add-input`).press("Enter");
    }
    async function saved(kind) {
      await page.waitForFunction((name) => name === "extract"
        ? settingsAutoSaveTimer === null && settingsSaveRequest === null && elements.settingsSaveState.dataset.state === "saved"
        : cleanupAutoSaveTimer === null && cleanupSaveRequest === null && elements.cleanupSaveState.dataset.state === "saved", kind);
      const result = await page.evaluate(async (name) => name === "extract" ? (await api("/api/config")).target_paths : (await api("/api/cleanup/rules")).target_paths, kind);
      assert.deepEqual(result, await values(kind));
    }
    assert.deepEqual(await values("extract"), data.paths.slice(0, 2));
    assert.deepEqual(await values("tools"), data.paths.slice(0, 2));
    assert.deepEqual(await values("queue"), data.paths.slice(0, 1));
    assert.deepEqual(await page.evaluate(() => FolderListEditor.normalize(['"D:\\带 空格,目录;一"', 'd:/带 空格,目录;一/', '/tmp/Case', '/tmp/case', '/tmp/Case/'])), ["D:\\带 空格,目录;一", "/tmp/Case", "/tmp/case"]);
    assert.deepEqual(await page.evaluate(() => FolderListEditor.normalize(["C:\\", "c:/", "c:"])), ["C:\\", "c:"]);
    assert.equal(await page.evaluate(() => { try { FolderListEditor.normalize([null]); return false; } catch { return true; } }), true);
    await add("target-path", `${data.paths[0]}\n${data.paths[2]}\n${data.paths[2]}`);
    assert.deepEqual(await values("extract"), data.paths.slice(0, 3));
    assert.deepEqual(await values("tools"), await values("extract"));
    await saved("extract");

    // 输入草稿不会被自动保存；较早保存响应不能覆盖较新的列表或输入。
    let release;
    let captured;
    const held = new Promise((resolve) => { release = resolve; });
    const received = new Promise((resolve) => { captured = resolve; });
    let intercept = true;
    await page.route("**/api/config", async (route) => {
      if (route.request().method() !== "POST" || !intercept) return route.continue();
      intercept = false;
      const response = await route.fetch();
      captured();
      await held;
      await route.fulfill({ response });
    });
    try {
      await add("target-path", data.paths[3]);
      await received;
      await page.getByRole("button", { name: `移除路径 ${data.paths[3]}`, exact: true }).click();
      await add("target-path", data.paths[4]);
      await page.locator("#target-path-add-input").fill("正在输入的新路径");
      release();
      await saved("extract");
      assert.deepEqual(await values("extract"), [...data.paths.slice(0, 3), data.paths[4]]);
      assert.equal(await page.locator("#target-path-add-input").inputValue(), "正在输入的新路径");
      await page.locator("#target-path-add-input").fill("");
    } finally { release(); await page.unroute("**/api/config"); }

    // 浏览只追加，重复选择不会增加条目；不打开系统对话框。
    await page.locator('#target-path-editor .picker-button').click();
    await page.getByRole("button", { name: "使用当前目录", exact: true }).click();
    await saved("extract");
    assert.equal((await values("extract")).length, 4);

    await page.evaluate(async () => { switchFeature("cleanup"); await ensureFeatureLoaded("cleanup"); });
    assert.equal(await page.evaluate(() => folderEditors.extract === folderEditors.cleanup && folderEditors.cleanup === folderEditors.tools), true);
    assert.equal(await page.locator("#cleanup-view #target-path-editor").isVisible(), true);
    assert.deepEqual(await values("cleanup"), await values("extract"));
    // 删空后刷新不能用解压目录重新填满。
    while (await page.locator("#target-path .folder-path-item").count()) {
      await page.locator("#target-path .extension-remove").first().click();
    }
    await saved("cleanup");
    await page.reload();
    await page.waitForFunction(() => applicationStarted && folderEditors.cleanup.loaded);
    assert.deepEqual(await values("cleanup"), []);
    await add("target-path", [...data.paths.slice(0, 3), data.paths[4]].join("\n"));
    await saved("cleanup");

    await page.evaluate(() => switchFeature("tools"));
    await add("target-path", data.paths[5]);
    assert.deepEqual(await values("extract"), [...data.paths.slice(0, 3), data.paths[4], data.paths[5]]);
    await saved("extract");
    await page.getByRole("button", { name: `移除路径 ${data.paths[0]}`, exact: true }).click();
    assert.deepEqual(await values("extract"), [data.paths[1], data.paths[2], data.paths[4], data.paths[5]]);
    await saved("extract");
    const legacyImport = page.locator("#folder-tool-import-saved-targets");
    assert.equal(await legacyImport.isVisible(), true);
    await legacyImport.click();
    await page.waitForFunction(async () => (await api("/api/workspace-settings")).folder_tools.target_paths?.length === 0);
    assert.deepEqual(await page.evaluate(() => folderEditors.extract.disabledValues), [data.paths[6]]);
    assert.equal(await legacyImport.isVisible(), false);
    await page.reload();
    await page.waitForFunction(() => applicationStarted && folderEditors.tools.loaded);
    // 清空并刷新后，旧版保存的第一个目录也属于可选导入项，只有点击导入才会追加。
    assert.deepEqual(await values("tools"), [data.paths[1], data.paths[2], data.paths[4], data.paths[5], data.paths[0], data.paths[6]]);
    assert.deepEqual(await values("tools"), await values("extract"));
    assert.equal(await legacyImport.isVisible(), false);
    await page.evaluate(() => folderEditors.tools.addPaths(["D:\\<script>列表只显示文本</script>\\" + "长文件夹名称".repeat(24)]));
    assert.equal(await page.locator("#target-path script").count(), 0);

    await page.evaluate(() => { switchFeature("extract"); WorkspaceLayout.reveal(document.getElementById("queue-title")); });
    await add("queue-targets", data.paths.slice(0, 50).join("\n"));
    assert.equal((await values("queue")).length, 50);
    await add("queue-targets", data.paths[50]);
    assert.equal((await values("queue")).length, 50);
    assert.equal(await page.locator("#queue-targets-add-input").inputValue(), data.paths[50]);
    assert.match(await page.locator("#queue-targets-state").textContent(), /最多.*50/);
    await page.locator("#queue-targets .extension-remove").first().click();
    await page.locator("#queue-targets-add-input").press("Enter");
    assert.equal((await values("queue")).length, 50);
    assert.equal((await values("queue"))[49], data.paths[50]);
    await page.reload();
    await page.waitForFunction(() => applicationStarted && folderEditors.queue.loaded);
    assert.equal((await values("queue")).length, 50);
    await page.evaluate(() => {
      setRunning(true);
      window.folderBusyCheck = { main: folderEditors.extract.input.disabled, cleanup: folderEditors.cleanup.input.disabled, queue: folderEditors.queue.input.disabled };
      setRunning(false);
      setCleanupBusy(true);
      window.cleanupBusyCheck = Object.values(folderEditors).every((editor) => editor.input.disabled);
      setCleanupBusy(false);
    });
    assert.deepEqual(await page.evaluate(() => window.folderBusyCheck), { main: true, cleanup: true, queue: false });
    assert.equal(await page.evaluate(() => window.cleanupBusyCheck), true);

    while (await page.locator("#target-path .folder-path-item").count()) {
      await page.locator("#target-path .extension-remove").first().click();
    }
    await saved("extract");
    await page.reload();
    await page.waitForFunction(() => applicationStarted && folderEditors.extract.loaded);
    assert.deepEqual(await values("extract"), []);

    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 900 });
      for (const feature of ["extract", "cleanup", "tools"]) {
        await page.evaluate(async (name) => { switchFeature(name); await ensureFeatureLoaded(name); if (name === "extract") WorkspaceLayout.reveal(document.getElementById("queue-title")); }, feature);
        const issues = await page.evaluate(() => {
          const problems = [];
          if (document.documentElement.scrollWidth > innerWidth + 1) problems.push("页面横向溢出");
          for (const node of document.querySelectorAll(".feature-view.is-active .folder-list-editor, .feature-view.is-active .folder-path-item, .feature-view.is-active .folder-path-item code, .feature-view.is-active .folder-path-add-action > *")) {
            if (!node.getClientRects().length) continue;
            const rect = node.getBoundingClientRect();
            if (rect.left < 0 || rect.right > innerWidth + 1 || node.scrollWidth > node.clientWidth + 1) problems.push(node.id || node.className);
          }
          return problems;
        });
        assert.deepEqual(issues, [], `${width} 像素下 ${feature} 路径列表应完整换行`);
        const editor = feature === "extract" ? "#queue-targets-editor" : `#${feature}-view .folder-list-editor:visible`;
        await page.locator(editor).first().screenshot({ path: path.join(output, `folder-list-${feature}-${width}.png`) });
      }
    }
    assert.equal(posts.some((url) => /\/(?:start|cleanup\/(?:scan|clean)|folder-tools\/(?:scan|apply)|local-tools\/(?:scan|apply)|queue\/enqueue)$/.test(url)), false, "列表编辑不能执行文件任务");
    for (const folder of data.paths) assert.equal(fs.existsSync(path.join(folder, "需要保留.txt")), true, "移除列表不能删除文件或目录");
    assert.equal(dialogs, 0);
    assert.deepEqual(external, []);
    assert.deepEqual(errors, []);
    console.log("四种目录列表的旧数据载入、增删、去重、浏览追加、50 项上限、串行保存、刷新记忆、队列草稿、忙碌状态及四种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

// 路径列表的“编辑”按钮：就地修改、拒绝重复、保留开关状态，且不触发任何文件任务。
const assert = require("node:assert/strict");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--folder-lists"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("路径编辑测试服务启动超时")), 15000);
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
    const dialogs = [];
    const posts = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs.push(dialog.message()); dialog.dismiss(); });
    page.on("request", (request) => { if (request.method() === "POST") posts.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted && folderEditors.extract.loaded);

    const values = (key) => page.evaluate((name) => folderEditors[name].values, key);
    const add = async (id, text) => {
      await page.locator(`#${id}-add-input`).fill(text);
      await page.locator(`#${id}-add-input`).press("Enter");
    };
    const saved = () => page.waitForFunction(() => settingsAutoSaveTimer === null && settingsSaveRequest === null && elements.settingsSaveState.dataset.state === "saved");
    const rowFor = (value) => page.locator("#target-path .folder-path-item").filter({ hasText: value });

    // 从空列表开始，避免依赖测试服务的预置顺序。
    while (await page.locator("#target-path .folder-path-item").count()) {
      await page.locator("#target-path .extension-remove").first().click();
    }
    await saved();
    const [first, second, third, fourth] = data.paths;
    await add("target-path", `${first}\n${second}`);
    await saved();
    assert.deepEqual(await values("extract"), [first, second]);

    // 点击“编辑”后出现输入框，回车保存并自动写入配置。
    await page.getByRole("button", { name: `编辑路径 ${first}`, exact: true }).click();
    const input = page.locator("#target-path .folder-path-input");
    await input.waitFor();
    assert.equal(await input.inputValue(), first);
    await input.fill(third);
    await input.press("Enter");
    await saved();
    assert.deepEqual(await values("extract"), [third, second]);
    assert.equal(await page.locator("#target-path .folder-path-input").count(), 0);
    assert.deepEqual(await page.evaluate(async () => (await api("/api/config")).target_paths), [third, second]);

    // 重复路径不能保存，输入保留供继续修改；Esc 取消后列表不变。
    await page.getByRole("button", { name: `编辑路径 ${second}`, exact: true }).click();
    await page.locator("#target-path .folder-path-input").fill(third);
    await page.locator("#target-path .folder-path-input").press("Enter");
    assert.equal(await page.locator("#target-path-state").getAttribute("data-state"), "error");
    assert.deepEqual(await values("extract"), [third, second]);
    await page.locator("#target-path .folder-path-input").press("Escape");
    assert.equal(await page.locator("#target-path .folder-path-input").count(), 0);
    assert.deepEqual(await values("extract"), [third, second]);

    // 已关闭的路径改名后仍保持关闭，开关状态跟随新路径。
    await rowFor(second).getByRole("switch").click();
    await saved();
    await page.getByRole("button", { name: `编辑路径 ${second}`, exact: true }).click();
    await page.locator("#target-path .folder-path-input").fill(fourth);
    await page.locator("#target-path .folder-path-input").press("Enter");
    await saved();
    assert.deepEqual(await values("extract"), [third, fourth]);
    assert.deepEqual(await page.evaluate(() => folderEditors.extract.disabledValues), [fourth]);
    assert.deepEqual(await page.evaluate(async () => (await api("/api/config")).disabled_target_paths), [fourth]);
    assert.equal(await rowFor(fourth).getByRole("switch").isChecked(), false);

    // 任务运行期间不能进入编辑。
    await page.evaluate(() => setRunning(true));
    assert.equal(await page.getByRole("button", { name: `编辑路径 ${third}`, exact: true }).isDisabled(), true);
    await page.evaluate(() => setRunning(false));

    assert.equal(posts.some((url) => /\/(?:start|cleanup\/(?:scan|clean)|folder-tools\/(?:scan|apply)|local-tools\/(?:scan|apply)|queue\/enqueue)$/.test(url)), false, "编辑路径不能执行文件任务");
    assert.deepEqual(dialogs, []);
    assert.deepEqual(external, []);
    assert.deepEqual(errors, []);
    console.log("目录列表编辑：就地改名、重复拦截、取消、开关状态跟随及忙碌禁用通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

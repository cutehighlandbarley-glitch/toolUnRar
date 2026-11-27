// 提示入口只控制页面展开与定位，不读写用户目录或触发外部请求。
const assert = require("node:assert/strict");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("提示入口测试服务启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timer); reader.close(); resolve(JSON.parse(line)); });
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
    const before = await page.evaluate(() => readSettings());
    const icon = page.locator("#workspace-navigation > summary");
    assert.equal(await icon.getAttribute("aria-label"), "使用提示与快捷定位");
    assert.equal((await icon.textContent()).trim(), "!");
    assert.equal(await page.getByText("更多功能与快捷定位", { exact: true }).count(), 0);
    for (const desktop of [false, true]) {
      await page.evaluate((value) => document.body.classList.toggle("is-desktop", value), desktop);
      for (const width of [1440, 900, 640, 360]) {
        await page.setViewportSize({ width, height: 850 });
        for (const feature of ["extract", "cleanup", "netdisk", "tools"]) {
          await page.evaluate(async (value) => { switchFeature(value); await ensureFeatureLoaded(value); scrollTo(0, 0); }, feature);
          assert.equal(await page.locator("#workspace-navigation").evaluate((node) => node.open), false);
          assert.equal(await page.locator("#quick-navigation").isVisible(), false);
          const compact = await icon.evaluate((node) => ({ width: node.getBoundingClientRect().width, height: node.getBoundingClientRect().height, parent: Boolean(node.closest(".brand-lockup")) }));
          assert.ok(compact.width <= 36 && compact.height <= 36 && compact.parent, "关闭时只占标题栏一个小图标");
          await icon.click();
          assert.equal(await page.locator("#quick-navigation").isVisible(), true);
          const flow = await page.evaluate(() => ({
            bottom: document.getElementById("quick-navigation").getBoundingClientRect().bottom,
            top: document.querySelector(".workspace-entry").getBoundingClientRect().top,
            position: getComputedStyle(document.getElementById("quick-navigation")).position,
            overflow: document.documentElement.scrollWidth > innerWidth + 1,
          }));
          assert.equal(flow.position, "static");
          assert.ok(flow.top >= flow.bottom, "展开后按文档流排布，不遮住工作区");
          assert.equal(flow.overflow, false, `${width} 像素下提示内容不能横向溢出`);
          assert.equal(await page.locator(`#quick-navigation button[data-feature="${feature}"]:visible`).count() >= 2, true);
          await icon.focus();
          await page.keyboard.press("Escape");
          assert.equal(await page.locator("#workspace-navigation").evaluate((node) => node.open), false);
          assert.equal(await icon.evaluate((node) => node === document.activeElement), true);
          await page.keyboard.press("Enter");
          assert.equal(await page.locator("#workspace-navigation").evaluate((node) => node.open), true);
          await page.keyboard.press("Space");
          assert.equal(await page.locator("#workspace-navigation").evaluate((node) => node.open), false);
        }
      }
    }
    await page.evaluate(() => { switchFeature("extract"); scrollTo(0, 0); });
    await icon.click();
    await page.locator('button[data-scroll-target="configuration-title"]').click();
    assert.equal(await page.locator("#workspace-navigation").evaluate((node) => node.open), false);
    assert.equal(await page.locator("#extraction-settings-panel").isVisible(), true);
    assert.equal(await page.locator("#password-statistics-list").isVisible(), true);
    await page.locator("#workspace-tool-close").click();
    await icon.click();
    await page.locator("#workspace-mode").selectOption("cleanup");
    assert.equal(await page.locator("#workspace-navigation").evaluate((node) => node.open), false);
    assert.deepEqual(await page.evaluate(() => readSettings()), before);
    assert.deepEqual(writes, [], "打开提示、定位和展开内容不能写配置或启动任务");
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    assert.equal(dialogs, 0);
    console.log("感叹号提示入口的桌面与网页尺寸、按需展开、正常文档流、键盘、定位、切换收起及无写入检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

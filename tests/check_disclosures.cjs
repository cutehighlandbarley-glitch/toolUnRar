// 验证共用弹窗的入口数量、尺寸、焦点返回和文档流，全部使用隔离服务。
const assert = require("node:assert/strict");
const fs = require("node:fs");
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
      const timer = setTimeout(() => reject(new Error("折叠入口测试服务启动超时")), 15000);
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
    const errors = [], posts = [];
    let dialogs = 0;
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs += 1; dialog.dismiss(); });
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname !== "/api/workspace-settings") posts.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });
    const expected = {
      extract: ["extraction-settings-panel", "extraction-queue-panel", "monitor-settings-panel"],
      cleanup: ["cleanup-detection-settings", "junk-library-panel"],
      netdisk: ["netdisk-connection-panel"],
      tools: ["folder-processing-settings"],
    };
    const trigger = page.locator("#workspace-more-button");
    const popup = page.locator("#workspace-tool-dialog");
    for (const desktop of [false, true]) {
      await page.evaluate((value) => document.body.classList.toggle("is-desktop", value), desktop);
      for (const [width, height] of [[1440, 900], [960, 720], [640, 780], [360, 640]]) {
        await page.setViewportSize({ width, height });
        for (const [feature, ids] of Object.entries(expected)) {
          await page.evaluate(async (name) => { switchFeature(name); await ensureFeatureLoaded(name); scrollTo(0, 0); }, feature);
          await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
          assert.equal(await popup.isVisible(), false);
          assert.equal(await page.locator("[data-workspace-tool]:visible").count(), 0);
          const workspace = page.locator("#file-workspace");
          const before = await workspace.boundingBox();
          await trigger.press("Enter");
          if (ids.length === 1) {
            const [id] = ids;
            assert.equal(await popup.locator(`#${id}`).isVisible(), true);
            assert.equal(await page.locator("#workspace-tool-back").isVisible(), false);
            const bounds = await popup.boundingBox();
            assert.ok(bounds.x >= 0 && bounds.y >= 0 && bounds.x + bounds.width <= width + 1
              && bounds.y + bounds.height <= height + 1, `${id} 弹窗应位于视口内`);
            const overflow = await popup.locator(".workspace-tool-dialog-scroll").evaluate((node) => node.scrollWidth > node.clientWidth + 1);
            assert.equal(overflow, false, `${id} 在 ${width} 像素下不能横向溢出`);
          } else {
            assert.deepEqual(await popup.locator("[data-workspace-tool-option]:visible").evaluateAll(
              (buttons) => buttons.map((button) => button.dataset.workspaceToolOption)), ids);
            for (const id of ids) {
              const option = popup.locator(`[data-workspace-tool-option="${id}"]`);
              await option.press("Space");
              assert.equal(await popup.locator(`#${id}`).isVisible(), true);
              const bounds = await popup.boundingBox();
              assert.ok(bounds.x >= 0 && bounds.y >= 0 && bounds.x + bounds.width <= width + 1
                && bounds.y + bounds.height <= height + 1, `${id} 弹窗应位于视口内`);
              const overflow = await popup.locator(".workspace-tool-dialog-scroll").evaluate((node) => node.scrollWidth > node.clientWidth + 1);
              assert.equal(overflow, false, `${id} 在 ${width} 像素下不能横向溢出`);
              if (!desktop && [1440, 360].includes(width) && id === "extraction-queue-panel") {
                await popup.screenshot({ path: path.join(output, `workspace-dialog-queue-${width}.png`) });
              }
              await page.locator("#workspace-tool-back").press("Enter");
              assert.equal(await option.evaluate((node) => node === document.activeElement), true);
            }
          }
          await page.keyboard.press("Escape");
          assert.equal(await popup.isVisible(), false);
          assert.equal(await trigger.evaluate((node) => node === document.activeElement), true);
          const after = await workspace.boundingBox();
          assert.ok(Math.abs(before.height - after.height) <= 1,
            `${feature} ${width}×${height} 关闭弹窗后工作区高度不变 (${before.height} → ${after.height})`);
          assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1), false);
        }
      }
    }
    await trigger.click();
    await page.mouse.click(2, 2);
    assert.equal(await popup.isVisible(), false, "点击遮罩关闭弹窗");
    assert.equal(dialogs, 0);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    assert.deepEqual(posts, [], "打开和关闭工具不能保存配置或执行文件任务");
    console.log("共用工具弹窗在四个工作区、桌面与网页及四种尺寸下的布局、焦点返回和遮罩检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

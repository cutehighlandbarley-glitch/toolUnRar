// 验证折叠入口的文字宽度、箭头排布、缩放和键盘操作，全部使用隔离服务。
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
    for (const desktop of [false, true]) {
      for (const [width, zoom] of [[1440, 1], [900, 1.25], [640, 1.5], [360, 1], [1440, 2]]) {
        // 浏览器缩放会同步缩小布局视口；不能用不改变媒体查询的 CSS 缩放替代。
        await page.setViewportSize({ width: Math.round(width / zoom), height: Math.round(900 / zoom) });
        await page.evaluate(({ desktop }) => {
          document.body.classList.toggle("is-desktop", desktop);
        }, { desktop, zoom });
        for (const feature of ["extract", "cleanup", "netdisk", "tools"]) {
          await page.evaluate(async (name) => { switchFeature(name); await ensureFeatureLoaded(name); }, feature);
          await page.waitForFunction(() => getComputedStyle(document.querySelector(".feature-view.is-active")).opacity === "1");
          for (const group of ["cleanup-detection-settings", "folder-processing-settings"]) {
            const summary = page.locator(`#${group} > summary`);
            if (!await summary.isVisible()) continue;
            for (const opened of [false, true]) {
              await page.locator(`#${group}`).evaluate((element, value) => { element.open = value; }, opened);
              const metrics = await summary.evaluate((element) => {
                const copy = element.firstElementChild;
                const indicator = element.querySelector(".disclosure-indicator");
                const title = copy.querySelector("strong");
                const range = document.createRange();
                range.selectNodeContents(title);
                const style = getComputedStyle(element);
                const usable = element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
                const rangeRect = range.getBoundingClientRect();
                return {
                  copyWidth: copy.getBoundingClientRect().width,
                  usable, titleHeight: rangeRect.height,
                  fontSize: parseFloat(getComputedStyle(title).fontSize),
                  indicatorHeight: indicator.getBoundingClientRect().height,
                  indicatorDisplay: getComputedStyle(indicator).display,
                  summaryHeight: element.getBoundingClientRect().height,
                  contentOverflow: element.scrollWidth > element.clientWidth + 1,
                };
              });
              const label = `${desktop ? "桌面" : "网页"} ${width} 像素 ${zoom} 倍缩放 ${group} ${opened ? "展开" : "折叠"}`;
              assert.ok(metrics.copyWidth >= Math.min(220, metrics.usable * 0.6), `${label} 说明不能被挤进图标列：${JSON.stringify(metrics)}`);
              assert.ok(metrics.titleHeight <= metrics.fontSize * 1.7, `${label} 标题不能竖排`);
              assert.ok(["inline-flex", "flex"].includes(metrics.indicatorDisplay), `${label} 展开文字和箭头应在同一行`);
              assert.ok(metrics.indicatorHeight <= 44, `${label} 展开标记不能分成两行`);
              assert.ok(metrics.summaryHeight <= 160, `${label} 入口高度不能异常拉长`);
              assert.equal(metrics.contentOverflow, false, `${label} 不能横向溢出`);
            }
            await page.locator(`#${group}`).evaluate((element) => { element.open = false; });
            await summary.focus();
            await page.keyboard.press("Enter");
            assert.equal(await page.locator(`#${group}`).evaluate((element) => element.open), true);
            await page.keyboard.press("Space");
            assert.equal(await page.locator(`#${group}`).evaluate((element) => element.open), false);
          }
          const pageOverflow = await page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, viewport: innerWidth }));
          assert.ok(pageOverflow.scroll <= pageOverflow.viewport + 1, `${desktop ? "桌面" : "网页"} ${width} 像素 ${zoom} 倍缩放 ${feature} 页面不能横向溢出：${JSON.stringify(pageOverflow)}`);
          const summaries = page.locator(".feature-view.is-active [data-secondary-panel] > summary");
          for (const summary of await summaries.all()) {
            if (!await summary.isVisible()) continue;
            if (await summary.evaluate((element) => element.parentElement.id === "workspace-navigation")) continue;
            assert.ok(["inline-flex", "flex"].includes(await summary.locator(".disclosure-indicator").evaluate((element) => getComputedStyle(element).display)));
          }
          if (!desktop && zoom === 1 && [1440, 360].includes(width) && feature === "cleanup") {
            await page.locator("#cleanup-detection-settings").screenshot({ path: path.join(output, `disclosure-cleanup-${width}.png`) });
          }
        }
      }
    }
    assert.equal(dialogs, 0);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    assert.deepEqual(posts, [], "展开和收起设置不能保存配置或执行文件任务");
    console.log("折叠入口的桌面与网页布局、五种尺寸与缩放组合、文字宽度、箭头同排、开合状态和键盘操作检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

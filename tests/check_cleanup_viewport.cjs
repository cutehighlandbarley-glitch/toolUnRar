// 使用临时服务和虚构结果验证同屏排版，不扫描或清理用户目录。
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
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("清理排版测试服务启动超时")), 15000);
      lines.once("line", (line) => { clearTimeout(timer); lines.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
    await page.route("**/*", (route) => route.request().url().startsWith(data.url) ? route.continue() : route.abort());
    const errors = [], posts = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST") posts.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    await page.evaluate(async () => { switchFeature("cleanup"); await ensureFeatureLoaded("cleanup"); });
    assert.equal(await page.locator(".result-explorer").isVisible(), false);
    assert.equal(await page.locator("#clean-selected-button").isVisible(), false);
    await page.evaluate(async () => {
      switchFeature("cleanup");
      await ensureFeatureLoaded("cleanup");
      // 只改测试页面中的表单显示，不触发保存、扫描或文件操作。
      folderEditors.cleanup.setValues(["E:\\示例下载目录", "F:\\示例下载目录\\较长的图集名称 [275P 1.11GB]"]);
      cleanupScanId = "仅排版测试";
      cleanupCandidates = Array.from({ length: 111 }, (_, index) => ({
        id: `layout-${index}`, kind: "file", size: 6134, root_path: "F:\\示例下载目录",
        relative_path: `三禾摄影 示例图集 [275P 1.11GB]\\宣传图-${String(index).padStart(3, "0")}.png`,
        match_source: "rule", matched_rule: "宣传图-*.png",
      }));
      renderCleanupCandidates(cleanupCandidates);
      elements.cleanupTotalCount.textContent = "111";
      elements.cleanupTotalSize.textContent = "950.2 KB";
      setCleanupNotices(["已保护 52 个正常合集成员或打包标记文件，不参与大小或重复推测。",
        "发现 111 项下载附带候选，默认不勾选新增的疑似项。",
        "本次结果不完整：部分图片尚未分析，请缩小目录重试。",
        ...Array.from({ length: 8 }, () => "F:\\示例下载目录：二维码分析达到本轮数量或读取预算；未分析的图片不会被当作已检查。".repeat(3))],
        { truncated: true, protectedCount: 52, downloadCount: 111, warningCount: 8 });
    });
    // 进度只渲染到专用容器，不借助真实操作生成数据。
    await page.evaluate(() => {
      renderOperationProgress(document.getElementById("cleanup-progress"), { state: "running", stage: "清理选中项目", current: 52,
        total: 108, elapsed: 16, path: "F:\\示例下载目录\\" + "较长的图集名称\\".repeat(12) + "252.png",
        detail: "已成功 52 项，失败 0 项", bytes_current: 6134, bytes_total: 6134 });
      setCleanupState("正在清理", "running");
      scrollTo(0, 0);
    });
    async function settled() {
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    }
    for (const [width, height] of [[1440, 900], [1280, 800], [1280, 720], [1920, 1080], [1024, 768], [960, 768], [900, 700], [360, 800]]) {
      await page.setViewportSize({ width, height });
      await page.evaluate(() => scrollTo(0, 0));
      await settled();
      const metrics = await page.evaluate(() => {
        const box = (selector) => {
          const rect = document.querySelector(selector).getBoundingClientRect();
          return { top: rect.top, bottom: rect.bottom, height: rect.height, width: rect.width };
        };
        return { list: box("#cleanup-candidate-list"), panel: box(".cleanup-results-panel"),
          input: box(".cleanup-workspace > .configuration-panel"), common: box("#workspace-records"),
          scan: box("#scan-cleanup-button"), clean: box("#clean-selected-button"),
          overflow: document.documentElement.scrollWidth > innerWidth + 1,
          floating: [...document.querySelectorAll(".cleanup-workspace .panel-primary-toolbar")].some((node) => getComputedStyle(node).position !== "static") };
      });
      await page.screenshot({ path: path.join(output, `cleanup-viewport-${width}-${height}.png`) });
      assert.equal(metrics.overflow, false, "清理页面不得横向溢出");
      assert.equal(metrics.floating, false, "主操作不能悬浮遮住结果");
      assert.ok(metrics.list.height >= 218, "结果必须保留可阅读的高度");
      if (width >= 960) {
        assert.ok(Math.abs(metrics.common.top - metrics.input.top) <= 1, "清理操作与结果应并排");
        assert.ok(metrics.list.top < height, "首屏应看到清理结果");
      }
      if (width >= 960 && width <= 1100) {
        const toggleFits = await page.locator(".cleanup-workspace .folder-path-item").first().evaluate((row) => {
          const toggleText = row.querySelector(".folder-path-toggle span").getBoundingClientRect();
          const copy = row.querySelector(".folder-path-copy").getBoundingClientRect();
          return toggleText.right <= copy.left;
        });
        assert.equal(toggleFits, true, "文件夹开关标签应完整显示");
      }
      if (width > 1100 && height >= 800) {
        assert.ok(metrics.panel.bottom <= height, "常用桌面尺寸下操作与结果应在一屏内");
        assert.ok(height - metrics.list.top >= 218, "首屏内应看到至少 220 像素结果区域");
      }
    }
    await page.locator('.workspace-jump[href="#cleanup-results-title"]').press("Enter");
    await page.waitForFunction(() => document.activeElement?.id === "cleanup-results-title");
    await page.locator('.workspace-jump[href="#cleanup-rules-title"]').press("Enter");
    await page.waitForFunction(() => document.activeElement?.id === "cleanup-rules-title");
    assert.equal(await page.locator(".result-explorer").isVisible(), true);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => scrollTo(0, 0));
    await settled();
    const before = await page.locator(".cleanup-results-panel").boundingBox();
    await page.evaluate(() => scrollTo(0, 140));
    await settled();
    assert.equal((await page.locator(".cleanup-results-panel").boundingBox()).height, before.height, "页面滚动不应引起面板高度抖动");
    await page.locator("#cleanup-scan-notice-panel > summary").focus();
    await page.locator("#cleanup-scan-notice-panel > summary").press("Enter");
    assert.equal(await page.locator("#cleanup-scan-notices").isVisible(), true);
    assert.match(await page.locator("#cleanup-scan-notices").textContent(), /未分析的图片不会被当作已检查/);
    assert.ok((await page.locator("#cleanup-scan-notices").boundingBox()).height <= 180);
    await page.locator("#cleanup-scan-notice-panel > summary").press("Enter");
    assert.match(await page.locator("#cleanup-notice-summary").textContent(), /结果不完整/);
    assert.equal(await page.locator("#cleanup-scan-notices").isVisible(), false);
    const progressDetails = page.locator("#cleanup-progress details");
    assert.equal(await progressDetails.evaluate((node) => node.open), false);
    await progressDetails.locator("summary").press("Enter");
    assert.equal(await page.locator("#cleanup-progress .operation-progress-path").isVisible(), true);
    assert.match(await page.locator("#cleanup-progress .operation-progress-detail").textContent(), /已成功 52 项/);
    await progressDetails.locator("summary").press("Enter");
    await page.evaluate(() => { setCompactMode(false); switchFeature("extract"); switchFeature("cleanup"); setCompactMode(true); scrollTo(0, 0); });
    await settled();
    assert.ok((await page.locator(".cleanup-results-panel").boundingBox()).y + (await page.locator(".cleanup-results-panel").boundingBox()).height <= 900);
    await page.evaluate(() => document.body.classList.add("is-desktop"));
    for (const [width, height] of [[1280, 800], [1366, 768], [1280, 720]]) {
      await page.setViewportSize({ width, height });
      await page.evaluate(() => { scrollTo(0, 0); WorkspaceLayout.refreshViewport(); });
      await settled();
      const panel = await page.locator(".cleanup-results-panel").boundingBox();
      const list = await page.locator("#cleanup-candidate-list").boundingBox();
      await page.screenshot({ path: path.join(output, `cleanup-desktop-${width}-${height}.png`) });
      assert.ok(list.height >= 218 && list.y < height - 180, "桌面客户端的首屏应保留足够结果高度");
      if (height >= 768) assert.ok(panel.y + panel.height <= height, `${width}×${height} 桌面窗口应同屏显示操作与结果：${JSON.stringify(panel)}`);
    }
    assert.equal(await page.locator(".cleanup-candidate-checkbox").count(), 111);
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), 0);
    assert.ok(!posts.some((url) => /\/api\/cleanup\/(scan|clean)/.test(url)), "排版与展开不能触发扫描或清理");
    assert.deepEqual(errors, []);
    await page.evaluate(() => resetCleanupSnapshot());
    assert.equal(await page.locator(".result-explorer").isVisible(), false);
    console.log("清理同屏排版、筛选显示时机、折叠提醒、键盘操作和滚动稳定性检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

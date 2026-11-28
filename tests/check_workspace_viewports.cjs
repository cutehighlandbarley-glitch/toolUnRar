// 使用隔离服务和虚构任务验证各工作区同屏显示；不提交文件操作或外部转存。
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
      const reader = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("工作区排版测试启动超时")), 15000);
      reader.once("line", (line) => { clearTimeout(timer); reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
    const errors = [], writes = [], external = [];
    await page.route("**/*", (route) => {
      if (route.request().url().startsWith(data.url)) return route.continue();
      external.push(route.request().url());
      return route.abort();
    });
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST" && new URL(request.url()).pathname !== "/api/workspace-settings") writes.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    assert.equal(await page.locator("#workspace-location").innerText(), "本机");
    const before = await page.evaluate(async () => {
      for (const name of ["netdisk", "tools", "extract"]) { switchFeature(name); await ensureFeatureLoaded(name); }
      const folders = ["E:\\测试下载", "F:\\测试下载\\较长的目录名称 [275P 1.11GB]"];
      folderEditors.extract.setValues(folders);
      folderEditors.tools.setValues(folders);
      clearLog();
      elements.logAutoFollow.checked = false;
      for (let index = 0; index < 30; index += 1) appendArchiveResult({ status: index === 29 ? "failed" : "success",
        archive_path: `${folders[0]}\\压缩包-${index}.7z`, output_directory: `${folders[0]}\\解压结果-${index}`,
        attempts: 2, message: index === 29 ? "未找到匹配的密码，请添加后重试" : "解压成功" }, index + 1, 30);
      elements.summaryTotal.textContent = "30";
      elements.summarySuccess.textContent = "29";
      elements.summaryFailed.textContent = "1";
      setRunning(true);
      setTaskState("正在解压", "running");
      renderFolderToolCandidates(Array.from({ length: 30 }, (_, index) => ({ id: `folder-${index}`, type: "directory", levels: 3,
        source: `${folders[1]}\\外层\\内层\\内容-${index}`, destination: `${folders[1]}\\内容-${index}`, size: 12345 })));
      elements.folderToolCount.textContent = "30 项";
      renderOperationProgress(document.getElementById("folder-tool-progress"), { state: "running", stage: "提取选中项目", current: 12,
        total: 30, elapsed: 18, path: folders[1] + "\\很长的嵌套路径".repeat(20), detail: "已完成 12 项，正在检查下一项" });
      renderNetdiskLinks(Array.from({ length: 25 }, (_, index) => ({ id: `link-${index}`,
        share_url: `https://pan.baidu.com/s/1-UiLayoutTest${index}`, extraction_code: "a1b2", context: "用于排版验证的虚构分享地址" })));
      elements.netdiskPageTitle.textContent = "示例资源页面 · 已发现 25 个分享链接";
      elements.netdiskLinkCount.textContent = "25 个链接";
      elements.netdiskPageMeta.textContent = "本机缓存命中；提取码和解压密码已记录。".repeat(20);
      elements.netdiskTaskLog.replaceChildren();
      for (let index = 0; index < 30; index += 1) appendNetdiskTaskEvent({ kind: index === 29 ? "pending" : "success",
        message: `示例转存记录 ${index + 1}`, share_url: `https://pan.baidu.com/s/1-UiLayoutTest${index}`,
        current: index + 1, total: 30, remote_path: "我的应用数据/bdpan/示例目录" });
      elements.netdiskTaskTotal.textContent = "30";
      elements.netdiskTaskSuccess.textContent = "29";
      elements.netdiskTaskPending.textContent = "1";
      document.documentElement.style.scrollBehavior = "auto";
      return readSettings();
    });
    const specs = {
      extract: { input: ".extraction-input-panel", panels: ["[data-workspace-records=extract] > .task-panel"], lists: ["#event-log"], button: "#start-button" },
      netdisk: { input: ".netdisk-scan-panel", panels: [".netdisk-scan-panel", ".netdisk-task-panel"], lists: ["#netdisk-link-list", "#netdisk-task-log"], button: "#netdisk-scan-button" },
      tools: { input: ".folder-tools-workspace > .configuration-panel", panels: [".folder-tool-results"], lists: ["#folder-tool-list"], button: "#folder-tool-scan" },
    };
    const settle = () => page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve)))));
    for (const desktop of [false, true]) {
      await page.evaluate((value) => document.body.classList.toggle("is-desktop", value), desktop);
      for (const [width, height] of [[1920, 1080], [1440, 900], [1280, 800], [1366, 768], [1024, 768], [960, 768], [900, 700], [640, 850], [360, 800]]) {
        await page.setViewportSize({ width, height });
        for (const [name, spec] of Object.entries(specs)) {
          await page.evaluate((name) => { switchFeature(name); scrollTo(0, 0); }, name);
          await settle();
          const metrics = await page.evaluate((spec) => {
            const rect = (selector) => { const box = document.querySelector(selector).getBoundingClientRect(); return { y: box.y, bottom: box.bottom, height: box.height }; };
            return { panels: spec.panels.map(rect), lists: spec.lists.map(rect), button: rect(spec.button), records: rect("#workspace-records"),
              inputTop: rect(spec.input).y,
              overflow: document.documentElement.scrollWidth > innerWidth + 1,
              floating: [...document.querySelectorAll(".feature-view.is-active .panel-primary-toolbar")].some((node) => getComputedStyle(node).position !== "static") };
          }, spec);
          const label = `${desktop ? "桌面" : "网页"} ${width}×${height} ${name}`;
          await page.screenshot({ path: path.join(output, `workspace-viewport-${desktop ? "desktop" : "web"}-${name}-${width}-${height}.png`) });
          assert.equal(metrics.overflow, false, `${label} 不得横向溢出`);
          assert.equal(metrics.floating, false, `${label} 不得悬浮遮挡`);
          assert.ok(metrics.button.y >= 0 && metrics.button.bottom <= height, `${label} 主按钮应在首屏`);
          if (width >= 960) {
            assert.ok(Math.abs(metrics.records.y - metrics.inputTop) <= 1, `${label} 操作与结果应并排`);
            assert.ok(metrics.lists.every((box) => box.y < height), `${label} 首屏应看到结果列表`);
          }
          if (width > 1100 && (height >= 800 || desktop)) {
            assert.ok(metrics.panels.every((box) => box.bottom <= height + 1), `${label} 操作与结果应同屏：${JSON.stringify(metrics)}`);
            assert.ok(metrics.lists.every((box) => box.height >= (height <= 820 ? 198 : 218) && box.bottom <= height), `${label} 列表必须保留阅读空间`);
            if (desktop && height === 1080 && name === "extract") assert.ok(metrics.lists[0].height > 460, "运行中的日志也应利用大窗口空间，不能被旧固定上限限制");
          }
          if (width > 1100) {
            const panelHeight = await page.locator(spec.panels[0]).evaluate((node) => node.getBoundingClientRect().height);
            await page.evaluate(() => scrollTo(0, 150));
            await settle();
            assert.equal(await page.locator(spec.panels[0]).evaluate((node) => node.getBoundingClientRect().height), panelHeight, `${label} 页面滚动不能使面板抖动`);
          }
        }
      }
    }
    await page.setViewportSize({ width: 390, height: 844 });
    for (const [name, input, result] of [
      ["extract", "extraction-input-title", "task-title"],
      ["netdisk", "netdisk-scan-title", "netdisk-task-title"],
      ["tools", "folder-tool-title", "folder-tool-results-title"],
    ]) {
      await page.evaluate((view) => { switchFeature(view); scrollTo(0, 0); }, name);
      await page.locator('[data-workspace-pane-target="results"]').press("Enter");
      assert.equal(await page.locator(`#${input}`).isVisible(), false);
      assert.equal(await page.locator(`#${result}`).isVisible(), true);
      await page.locator('[data-workspace-pane-target="input"]').press("Enter");
      assert.equal(await page.locator(`#${input}`).isVisible(), true);
      assert.equal(await page.locator(`#${result}`).isVisible(), false);
      assert.equal(await page.evaluate(() => scrollY), 0);
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => { switchFeature("netdisk"); scrollTo(0, 0); });
    await settle();
    assert.equal(await page.locator(".netdisk-side-column").count(), 0);
    assert.equal(await page.locator("[data-workspace-records=netdisk] > details").count(), 2);
    await page.locator(".netdisk-page-details > summary").press("Enter");
    assert.equal(await page.locator("#netdisk-page-meta").isVisible(), true);
    await page.locator(".netdisk-page-details > summary").press("Enter");
    await page.evaluate(() => { switchFeature("tools"); scrollTo(0, 0); });
    const selected = await page.locator(".folder-tool-checkbox:checked").count();
    assert.equal(await page.locator("#folder-processing-settings").evaluate((node) => Boolean(node.closest("#workspace-tool-dialog"))), true);
    assert.equal(await page.locator("#folder-tool-naming").evaluate((node) => node.form.id), "folder-tool-form");
    await page.locator("#folder-tool-progress summary").press("Enter");
    assert.equal(await page.locator("#folder-tool-progress .operation-progress-path").isVisible(), true);
    await page.locator("#folder-tool-progress summary").press("Enter");
    assert.equal(await page.locator(".folder-tool-checkbox:checked").count(), selected);
    await page.locator("#workspace-records-mode").selectOption("netdisk");
    assert.equal(await page.locator("#workspace-mode").inputValue(), "tools");
    assert.equal(await page.locator("#workspace-records #netdisk-task-log").isVisible(), true);
    await page.locator("#workspace-records-mode").selectOption("");
    assert.equal(await page.locator(".folder-tool-checkbox:checked").count(), selected);
    assert.deepEqual(await page.evaluate(() => readSettings()), before);
    assert.deepEqual(writes, [], "切换排版和展开详情不能写入配置或提交操作");
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log("三工作区的桌面与网页、七种尺寸、运行中大屏、同屏结果、详情展开、勾选保留及无任务副作用检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

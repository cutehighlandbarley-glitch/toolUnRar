// 网页 NAS 目录选择、跨平台排版和样本学习仅使用临时目录，不执行解压或清理。
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { openWorkspaceTool, closeWorkspaceTool } = require("./ui_helpers.cjs");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "-m", "tests.serve_nas_fixture"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("NAS 网页测试启动超时")), 15000);
      lines.once("line", (line) => { clearTimeout(timer); lines.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    // 使用普通 HTTP 主机名，复现局域网浏览器缺少 randomUUID 的环境。
    const origin = data.url.replace("127.0.0.1", "nas-fixture.test");
    browser = await chromium.launch({ headless: true, args: ["--no-proxy-server", "--host-resolver-rules=MAP nas-fixture.test 127.0.0.1"] });
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, reducedMotion: "reduce" });
    const errors = [], writes = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST") writes.push(new URL(request.url()).pathname); });
    await page.route("**/*", (route) => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    await page.goto(origin);
    await page.waitForFunction(() => applicationStarted && NasIntegration.enabled);
    assert.equal(await page.locator("#workspace-location").innerText(), "飞牛 NAS");
    assert.equal(await page.locator("#extract-execution-place").textContent(), "运行位置：飞牛 NAS");
    assert.deepEqual(await page.evaluate(() => [window.isSecureContext, typeof crypto.randomUUID]), [false, "undefined"]);
    await page.evaluate(({ organize, organize_share }) => {
      switchFeature("tools");
      const disabledShare = `${organize_share}\\关闭的文件夹`;
      folderEditors.tools.setValues([organize, organize_share, disabledShare], [disabledShare]);
    }, data);
    const scanResponse = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/folder-tools/scan");
    await page.locator("#folder-tool-scan").click();
    const scan = await scanResponse;
    assert.equal(scan.status(), 200);
    assert.match(scan.request().postDataJSON()._progress_id, /^[a-f0-9]{12}4[a-f0-9]{3}[89ab][a-f0-9]{15}$/);
    const scanResult = await scan.json();
    assert.deepEqual(scanResult.target_paths, [data.organize]);
    assert.equal(scanResult.candidates.length, 1);
    await page.waitForFunction(() => elements.folderToolState.textContent === "扫描完成");
    assert.ok(fs.existsSync(path.join(data.organize, "单文件夹", "正文.txt")));
    await page.evaluate(() => switchFeature("extract"));
    await page.evaluate((folder) => folderEditors.extract.setValues([folder]), data.organize);
    await page.locator('.picker-button[data-target="target-path"]').click();
    await page.locator("#workspace-browser").waitFor();
    await page.waitForFunction((start) => document.querySelector('.nas-path-navigation input')?.value === start, data.browse_start);
    const filter = page.getByRole("searchbox", { name: "筛选当前目录" });
    await filter.fill("没有这样的目录");
    await page.locator("#workspace-browser").getByText("没有匹配的项目").waitFor();
    await filter.fill("网页选择");
    assert.equal(await page.locator("#workspace-browser").getByRole("button", { name: /网页选择测试目录/ }).count(), 1);
    assert.equal(await page.locator("#workspace-browser").getByRole("button", { name: /整理测试/ }).count(), 0);
    await page.getByRole("button", { name: "挂载目录", exact: true }).click();
    await page.getByRole("button", { name: /下载目录/ }).click();
    await page.waitForFunction(() => document.querySelector(".nas-path-filter")?.value === "");
    await page.locator("#workspace-browser").getByRole("button", { name: /网页选择测试目录/ }).click();
    await page.getByRole("button", { name: "使用当前目录", exact: true }).click();
    await page.waitForFunction((folder) => folderEditors.extract.values.includes(folder), data.folder);
    assert.ok(!writes.includes("/api/pick"), "NAS 浏览目录不得调用本机选择窗口");
    assert.ok(!writes.includes("/api/start"), "选目录不能自动执行任务");
    // 首次只读请求中断时应自动恢复，写入操作仍然只发送一次。
    let ruleReads = 0;
    await page.route("**/api/cleanup/rules", route => {
      if (route.request().method() === "GET" && ++ruleReads === 1) return route.abort("failed");
      return route.continue();
    });
    await page.evaluate(async () => { switchFeature("cleanup"); await ensureFeatureLoaded("cleanup"); });
    assert.equal(ruleReads, 2, "只读规则请求应在网络中断后重新读取一次");
    await page.unroute("**/api/cleanup/rules");
    await page.evaluate(() => { folderEditors.cleanup.setValues([folderEditors.extract.values.at(-1)]); pickLocalJunkSamples(); });
    await page.locator("#workspace-browser").waitFor();
    await page.locator("#workspace-browser").getByText("垃圾样本.txt", { exact: true }).click();
    await page.getByRole("button", { name: "学习选中文件", exact: true }).click();
    await page.waitForFunction(() => !cleanupBusy);
    assert.ok(writes.includes("/api/nas/learn-samples"));
    assert.ok(!writes.includes("/api/cleanup/library/pick-samples"));
    assert.ok(!writes.includes("/api/cleanup/clean"));
    await openWorkspaceTool(page, "junk-library-panel");
    const quarantineTab = page.locator("#library-quarantine-tab");
    if (await quarantineTab.isVisible()) await quarantineTab.click();
    await page.locator("#open-quarantine-button").click();
    const quarantine = page.locator("#workspace-browser").getByRole("region", { name: "浏览目录" });
    await quarantine.getByText("已隔离样本.txt", { exact: true }).waitFor();
    assert.equal(await quarantine.getByRole("button", { name: "使用选中文件" }).count(), 0);
    assert.ok(!writes.includes("/api/cleanup/quarantine/open"));
    await quarantine.getByRole("button", { name: "收起浏览", exact: true }).click();
    await page.evaluate(() => switchFeature("extract"));
    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });
    for (const width of [1440, 1280, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 800 });
      await page.locator('.picker-button[data-target="target-path"]').click();
      await page.locator("#workspace-browser").waitFor();
      await page.waitForFunction(() => !document.querySelector('.workspace-path-browser [role="status"]').textContent.startsWith("正在读取"));
      const issues = await page.evaluate(() => {
        const dialog = document.querySelector(".workspace-path-browser");
        const box = dialog.getBoundingClientRect();
        return { horizontal: dialog.scrollWidth > dialog.clientWidth + 1, outside: box.left < 0 || box.right > innerWidth + 1 };
      });
      assert.deepEqual(issues, { horizontal: false, outside: false }, `${width} NAS 文件选择器排版`);
      await page.screenshot({ path: path.join(output, `nas-browser-${width}.png`) });
      await page.keyboard.press("Escape");
    }
    assert.deepEqual(errors, []);
    console.log("NAS 普通 HTTP 网页检查通过：文件夹扫描、目录选择、样本学习及五种窗口尺寸");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

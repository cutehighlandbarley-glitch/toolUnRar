// 在真实工作台里核对自动提醒、手动检查、下载和离线状态，外部响应由临时服务提供。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { chromium } = require("playwright");

async function checkUpdates(windows) {
  const root = path.resolve(__dirname, "..");
  const service = spawn("python", [
    "-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--updates", ...(windows ? ["--windows-update"] : []),
  ], {
    cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, TOOL_UNRAR_NO_UPDATE_CHECK: "0" },
  });
  const stopped = new Promise(resolve => service.once("close", resolve));
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      const reader = createInterface({ input: service.stdout });
      const timer = setTimeout(() => reject(new Error("更新测试服务启动超时")), 15000);
      reader.once("line", value => { clearTimeout(timer); reader.close(); resolve(value); });
      service.once("error", reject);
    });
    const shots = path.join(root, "build/ui-check");
    fs.mkdirSync(shots, { recursive: true });
    browser = await chromium.launch();
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, reducedMotion: "reduce" });
    page.setDefaultTimeout(9000);
    const errors = [];
    const checks = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.route("**/*", route => {
      const request = route.request();
      if (!request.url().startsWith(url)) return route.abort();
      if (request.url().endsWith("/updates/check")) checks.push(request.postDataJSON());
      return route.continue();
    });
    await page.goto(url);
    await page.locator("#update-version.has-update").waitFor();
    assert.equal(await page.locator("#update-dialog").isVisible(), false);
    assert.deepEqual(checks, [{automatic: true}]);
    await page.locator("#update-version").click();
    await page.locator("#update-release").waitFor();
    const title = await page.locator("#update-headline").innerText();
    assert(title.startsWith("发现新版本"));
    assert.equal(await page.locator("#update-notes script").count(), 0);
    assert((await page.locator("#update-notes").innerText()).includes("<script>"));
    const href = await page.locator("#update-browser").getAttribute("href");
    if (windows) {
      assert(href.endsWith("/toolUnRar-Launcher.exe"));
      assert((await page.locator("#update-current").innerText()).includes("单文件"));
      assert.equal(await page.locator("#update-install").isVisible(), false);
      await page.locator("#update-download").click();
      await page.locator("#update-install").click();
      await page.getByText(/正在等待任务完成/).waitFor();
      assert.equal(await page.locator("#update-check").isDisabled(), true);
      assert.equal(await page.locator("#update-install").isVisible(), false);
      await page.screenshot({ path: path.join(shots, "release-install-wait.png") });
      await page.locator("#update-cancel-install").click();
      await page.getByText(/已取消安装/).waitFor();
      await page.locator("#update-install").waitFor();
      assert.equal(await page.locator("#update-open").isVisible(), true);
      assert.deepEqual(errors, []);
      console.log("Windows 单文件更新、等待任务与取消安装通过");
      return;
    }
    assert(href.endsWith("-source.zip"));
    await page.screenshot({ path: path.join(shots, "release-update.png") });
    await page.locator("#update-ignore").click();
    await page.getByText("已跳过这个版本", {exact: true}).waitFor();
    await page.locator("#update-auto").uncheck();
    await page.waitForFunction(() => !document.querySelector("#update-auto").disabled);
    await page.reload();
    await page.locator("#update-brand").click();
    await page.getByText("已跳过这个版本", {exact: true}).waitFor();
    assert.equal(await page.locator("#update-auto").isChecked(), false);
    assert.equal(await page.locator("#update-version.has-update").count(), 0);
    await page.locator("#update-check").click();
    await page.locator("#update-version.has-update").waitFor();
    assert.notEqual(await page.locator("#update-headline").innerText(), title);
    await page.locator("#update-download").click();
    await page.waitForFunction(() => document.querySelector("#update-progress").value > 0);
    await page.locator("#update-cancel").click();
    await page.getByText("已取消下载", {exact: true}).waitFor();
    await page.locator("#update-download").click();
    await page.locator("#update-progress").waitFor();
    await page.keyboard.press("Escape");
    await page.locator("#update-dialog").waitFor({ state: "hidden" });
    await page.locator("#update-version").click();
    await page.locator("#update-open").waitFor();
    assert.equal(await page.locator("#update-install").isVisible(), false);
    assert((await page.locator("#update-result").innerText()).includes("SHA-256 已核验"));
    await page.locator("#update-check").click();
    await page.locator("#update-notice").waitFor();
    assert((await page.locator("#update-notice").innerText()).includes("网络暂时不可用"));
    assert.equal(await page.locator("#connection-banner").isVisible(), false);
    await page.locator("#update-close").click();
    await page.setViewportSize({ width: 375, height: 650 });
    await page.locator("#update-brand").click();
    await page.locator("#update-dialog").waitFor();
    await page.screenshot({ path: path.join(shots, "release-update-mobile.png") });
    const fits = await page.evaluate(() => {
      const body = document.querySelector(".update-body");
      const frame = document.querySelector("#update-dialog").getBoundingClientRect();
      return frame.left >= 0 && frame.right <= innerWidth && body.scrollWidth <= body.clientWidth + 1;
    });
    assert(fits, "手机宽度的更新界面不能横向溢出");
    assert.deepEqual(checks, [{automatic: true}, {}, {}]);
    assert.deepEqual(errors, []);
    console.log("更新提示、跳过版本、取消下载、校验、离线回退及小屏检查通过");
  } finally {
    if (browser) await browser.close();
    if (service.exitCode === null) service.stdin.end("停止\n");
    await stopped;
  }
}

checkUpdates(false).then(() => checkUpdates(true)).catch(error => { console.error(error.stack); process.exitCode = 1; });

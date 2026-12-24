// 验证扫描未结束即可看到结果、看图和勾选，结束后保留选择且不重放扫描。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--download-junk", "--stream-results"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      reader.once("line", (line) => { reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [], posts = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST") posts.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    await page.evaluate(async () => { switchFeature("cleanup"); await ensureFeatureLoaded("cleanup"); });
    await page.locator("#target-path-add-input").fill(data.target);
    await page.locator("#scan-cleanup-button").click();
    const checkboxes = page.locator(".cleanup-candidate-checkbox");
    await checkboxes.first().waitFor();
    assert.equal(await page.evaluate(() => cleanupBusy && !cleanupScanId), true);
    assert.match(await page.locator("#cleanup-state").textContent(), /扫描中.*已发现/);
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), await checkboxes.count());
    const firstId = await checkboxes.first().getAttribute("id");
    await checkboxes.first().evaluate((node) => { window.originalStreamCheckbox = node; });
    await checkboxes.first().uncheck();
    await page.waitForFunction(() => document.querySelector("#cleanup-progress .operation-progress-stage")?.textContent === "测试：等待结果复核");
    assert.equal(await page.evaluate(() => cleanupBusy && !cleanupScanId), true);
    assert.equal(await page.locator("#clean-selected-button").isDisabled(), true);
    const imageRow = page.locator(".candidate-item").filter({ has: page.locator('label', { hasText: "252.png" }) });
    const thumbnail = imageRow.locator(".candidate-thumbnail");
    await thumbnail.evaluate((image) => image.decode());
    await imageRow.locator(".candidate-thumbnail-button").click();
    await imageRow.locator(".candidate-image-expanded img").evaluate((image) => image.decode());
    await imageRow.locator(".download-candidate-details").evaluate((node) => { node.open = true; });
    assert.equal(await page.evaluate(() => originalStreamCheckbox.isConnected && !originalStreamCheckbox.checked), true);
    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });
    await page.locator("#cleanup-candidate-list").screenshot({ path: path.join(output, "scan-results-running.png") });
    await page.waitForFunction(() => !cleanupBusy && cleanupScanId);
    assert.equal(await page.locator(`#${firstId}`).isChecked(), false);
    assert.equal(await page.evaluate(() => originalStreamCheckbox === document.getElementById(originalStreamCheckbox.id)), true);
    assert.equal(await imageRow.locator(".candidate-image-expanded").isVisible(), true);
    assert.equal(await imageRow.locator(".download-candidate-details").getAttribute("open"), "");
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), await checkboxes.count() - 1);
    assert.equal(await page.locator("#clean-selected-button").isEnabled(), true);
    const ids = await checkboxes.evaluateAll((nodes) => nodes.map((node) => node.value));
    assert.equal(new Set(ids).size, ids.length);
    assert.equal(ids.length, await page.evaluate(() => cleanupCandidates.length));

    // 最终核对剔除临时条目，不保留失效选择；已有图片节点和展开状态保持不变。
    await page.evaluate(() => {
      renderCleanupScanProgress({ candidate_updates: [{ id: "temporary", relative_path: "待复核.tmp", root_path: "隔离测试", kind: "file", size: 1, match_source: "rule", matched_rule: "临时发现" }], candidate_count: cleanupCandidates.length + 1 });
      const node = document.getElementById("cleanup-item-temporary");
      node.checked = true;
      node.dispatchEvent(new Event("change"));
      renderCleanupCandidates(cleanupCandidates);
    });
    assert.equal(await page.locator("#cleanup-item-temporary").count(), 0);
    assert.equal(await page.locator(`#${firstId}`).isChecked(), false);

    // 丢弃原请求响应后仍能读取相同结果，不重复提交扫描，也不继承上一轮选择。
    await page.route("**/api/cleanup/scan", async (route) => { await route.fetch(); await route.abort("failed"); });
    await page.locator("#scan-cleanup-button").click();
    await page.waitForFunction(() => !cleanupBusy && cleanupScanId);
    assert.equal(posts.filter((url) => url === "/api/cleanup/scan").length, 2);
    assert.equal(await page.locator(".cleanup-candidate-checkbox:checked").count(), await checkboxes.count());
    assert.equal(fs.existsSync(path.join(data.target, "图片测试", "252.png")), true);
    assert.deepEqual(errors, []);
    console.log("扫描动态追加、依据合并、缩略图、勾选和展开保持、禁止提前清理、最终核对及断线不重复扫描检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

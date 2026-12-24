// 端到端验证只读空间分析、校验值对照及报告下载，不访问真实用户目录。
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function downloadedText(download) {
  const stream = await download.createReadStream();
  const chunks = [];
  for await (const chunk of stream) chunks.push(chunk);
  return Buffer.concat(chunks).toString("utf8");
}

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--workbench", "--analysis"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = readline.createInterface({ input: fixture.stdout });
      reader.once("line", (line) => { reader.close(); resolve(JSON.parse(line)); });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, reducedMotion: "reduce", acceptDownloads: true });
    const errors = [], posts = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => { if (request.method() === "POST") posts.push(new URL(request.url()).pathname); });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);
    assert.equal(await page.locator("#file-analysis-panel").isVisible(), false, "默认显示当前工具的结果");
    await page.locator('[data-workspace-tab="tools"]').click();
    await page.locator('[data-file-tool-tab="analysis"]').click();
    assert.equal(await page.locator(".folder-tool-results").isVisible(), false, "切换到空间分析后应隐藏移动预览");
    assert.equal(await page.locator("#file-analysis-panel").isVisible(), true, "切换到空间分析后应显示空间分析面板");
    const closedPath = path.join(data.tools, "关闭分析");
    await page.locator("#target-path-add-input").fill(data.tools + "\n" + closedPath);
    await page.locator("#target-path-add-input").press("Enter");
    await page.getByRole("switch", { name: `启用路径 ${closedPath}`, exact: true }).setChecked(false);
    await page.locator("#file-analysis-scan").click();
    await page.waitForFunction(() => !analysisBusy && fileAnalysis.scan);
    assert.equal(await page.evaluate(() => fileAnalysis.scan.file_count), 3);
    assert.equal(await page.locator(".analysis-file-choice").count(), 3);
    assert.match(await page.locator("#file-analysis-summary").textContent(), /3 个文件/);
    assert.equal(await page.evaluate(() => fileAnalysis.scan.target_paths.length), 1);
    const firstScan = await page.evaluate(() => fileAnalysis.scan.scan_id);
    await page.locator("#file-analysis-scan").click();
    const cache = page.locator("#file-analysis-progress .scan-reuse");
    await cache.waitFor();
    assert.match(await cache.textContent(), /已复用/);
    assert.equal(await page.evaluate(() => fileAnalysis.scan.scan_id), firstScan);
    await cache.getByRole("button", { name: "重新扫描" }).click();
    await page.waitForFunction(old => !analysisBusy && fileAnalysis.scan && fileAnalysis.scan.scan_id !== old, firstScan);
    assert.equal(await cache.isVisible(), false, "重新扫描必须生成新的有效结果");
    const source = path.join(data.tools, "原文件.txt");
    const digest = crypto.createHash("sha256").update(fs.readFileSync(source)).digest("hex");
    await page.getByRole("checkbox", { name: `选择校验 ${source}`, exact: true }).check();
    await page.locator("#file-analysis-expected").fill("0".repeat(64));
    await page.locator("#file-analysis-hash").click();
    await page.waitForFunction(() => !analysisBusy && document.getElementById("file-analysis-state").textContent.includes("不一致"));
    assert.match(await page.locator(".analysis-hash-state[data-state=warning]").textContent(), /校验不一致/);
    await page.locator("#file-analysis-expected").fill(digest.toUpperCase());
    await page.locator("#file-analysis-hash").click();
    await page.waitForFunction(() => !analysisBusy && document.querySelector(".analysis-hash-state[data-state=success]")?.textContent === "校验一致");
    assert.equal(await page.locator(".analysis-digest").filter({ hasText: digest }).count(), 1);

    // 丢弃响应后只读回原结果，不再次读取和校验全部文件。
    await page.route("**/api/file-analysis/hash", async (route) => { await route.fetch(); await route.abort("failed"); });
    await page.locator("#file-analysis-hash").click();
    await page.waitForFunction(() => !analysisBusy && document.getElementById("file-analysis-state").textContent === "校验完成");
    assert.equal(posts.filter((url) => url === "/api/file-analysis/hash").length, 3);
    await page.unroute("**/api/file-analysis/hash");
    for (const format of ["csv", "json"]) {
      const event = page.waitForEvent("download");
      await page.locator(`#file-analysis-export-${format}`).click();
      const download = await event;
      const text = await downloadedText(download);
      assert.ok(download.suggestedFilename().endsWith("." + format));
      if (format === "json") {
        const report = JSON.parse(text);
        assert.equal(report.metadata.file_count, 3);
        assert.equal(report.rows.length, 3);
        assert.equal(report.rows.find((item) => item["文件路径"] === source)["校验结果"], "一致");
      } else {
        assert.ok(text.startsWith("\uFEFF"));
        assert.match(text, /最大文件前 100 项/);
        assert.ok(text.includes(digest));
      }
    }
    const escaped = await page.evaluate(() => ReportExport.content("csv", [{ "列": '=HYPERLINK("example")\n下一行' }], ["列"]));
    assert.match(escaped, /"'=HYPERLINK\(""example""\)\n下一行"/);

    // 同一导出组件用于垃圾清理的当前筛选结果，不额外扫描或执行清理。
    await page.evaluate(async (target) => {
      switchFeature("cleanup"); await ensureFeatureLoaded("cleanup");
      cleanupScanId = "仅用于导出测试";
      renderCleanupCandidates([{ id: "report-fixture", relative_path: "文件,带逗号.tmp", root_path: target, kind: "file", size: 12, matched_rule: "*.tmp", match_source: "rule" }]);
    }, data.tools);
    await page.locator(".result-filter-options > summary").click();
    const cleanupEvent = page.waitForEvent("download");
    await page.locator("#cleanup-export-json").click();
    const cleanupReport = JSON.parse(await downloadedText(await cleanupEvent));
    assert.equal(cleanupReport.rows.length, 1);
    assert.equal(cleanupReport.metadata["范围"], "仅当前显示结果，包含当前筛选条件");
    assert.equal(cleanupReport.rows[0]["识别依据"], "*.tmp");
    await page.evaluate(() => switchFeature("tools"));
    const output = path.join(root, "build/ui-check");
    fs.mkdirSync(output, { recursive: true });
    for (const width of [1440, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 1000 });
      if (width < 960) await page.locator('[data-workspace-pane-target="results"]').click();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
      await page.locator("#file-analysis-panel").screenshot({ path: path.join(output, `file-analysis-${width}.png`) });
    }
    await page.locator('[data-workspace-pane-target="input"]').click();
    await page.getByRole("switch", { name: `启用路径 ${data.tools}`, exact: true }).setChecked(false);
    assert.equal(await page.evaluate(() => fileAnalysis.scan), null);
    assert.equal(await page.locator("#file-analysis-hash").isDisabled(), true);
    assert.equal(posts.filter((url) => /\/(?:cleanup\/clean|folder-tools\/apply|local-tools\/apply|start)$/.test(url)).length, 0);
    assert.ok(fs.existsSync(source));
    assert.deepEqual(errors, []);
    console.log("只读空间分析、关闭与重叠目录、SHA-256 对照、变化检测、断线读回、CSV/JSON 下载及四种尺寸检查通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

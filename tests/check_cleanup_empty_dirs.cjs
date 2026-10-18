// 清理结果与清理记录展示空目录删除，不触发真实扫描或清理。
const assert = require("node:assert/strict");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--rules"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("空目录记录测试服务启动超时")), 15000);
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
    const mutations = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("dialog", (dialog) => { dialogs.push(dialog.message()); dialog.dismiss(); });
    page.on("request", (request) => {
      if (["POST", "PUT", "DELETE"].includes(request.method())) mutations.push(new URL(request.url()).pathname);
    });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);

    await page.evaluate(() => {
      renderCleanupResult({
        moved: 3,
        failed: 0,
        moved_size: 4096,
        duplicates_deleted: 0,
        renamed: 0,
        errors: [],
        destination_directory: "",
        removed_empty_directories: ["nested/deep", "nested"],
      });
    });
    const resultText = await page.locator("#cleanup-candidate-list").innerText();
    assert.match(resultText, /已成功清理 3 项/);
    assert.match(resultText, /同时删除空目录 2 个/);

    await page.evaluate(() => {
      renderJunkLogs([
        {
          id: 2,
          source_path: "C:\\work\\nested",
          destination_path: "",
          file_size: 0,
          matched_rule: "空目录",
          signature_id: null,
          status: "success",
          message: "清理后目录为空，已删除",
          action: "directory_removed",
          overwritten: 0,
          created_at: "2026-10-19T00:00:00+00:00",
          completed_at: "2026-10-19T00:00:01+00:00",
        },
        {
          id: 1,
          source_path: "C:\\work\\nested\\old.tmp",
          destination_path: "C:\\junk\\old.tmp",
          file_size: 12,
          matched_rule: "*.tmp",
          signature_id: null,
          status: "success",
          message: "已移动到垃圾文件夹",
          action: "moved",
          overwritten: 0,
          created_at: "2026-10-19T00:00:00+00:00",
          completed_at: "2026-10-19T00:00:01+00:00",
        },
      ]);
    });
    const logText = await page.locator("#junk-log-list").innerText();
    assert.match(logText, /空目录已删除/);
    assert.match(logText, /空目录已删除（清理后为空）/);
    assert.match(logText, /nested/);

    assert.deepEqual(mutations, []);
    assert.deepEqual(dialogs, []);
    assert.deepEqual(external, []);
    assert.deepEqual(errors, []);
    console.log("清理结果统计与“空目录已删除”清理记录显示通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

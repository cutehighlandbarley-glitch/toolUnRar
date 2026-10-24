// 远程解压界面：主机连接、目录浏览、选择压缩包和任务进度，不连接真实服务器。
const assert = require("node:assert/strict");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const root = path.resolve(__dirname, "..");
  const output = path.join(root, "build/ui-check");
  const fixture = spawn("python", ["-X", "utf8", "-u", "tests/serve_ui_fixture.py", "--rules"], { cwd: root, windowsHide: true });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const lines = readline.createInterface({ input: fixture.stdout });
      const timer = setTimeout(() => reject(new Error("远程解压测试服务启动超时")), 15000);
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

    let hosts = [{
      id: "h1", name: "测试服务器", address: "192.0.2.10", port: 22, username: "root",
      password: "secret", key_path: "", default_path: "~", output_mode: "subdir",
      output_directory: "", delete_after_success: false, fingerprint: "SHA256:abc",
      tool_path: "", auto_install_tool: true, tool_directory: "~/.local/bin",
    }];
    const listRequests = [];
    let extractPayload = null;
    let scanPayload = null;
    let savePayload = null;
    let targets = { paths: [], disabled: [] };
    let targetsPayload = null;
    const waitFor = async (predicate, timeout = 8000) => {
      const start = Date.now();
      while (Date.now() - start < timeout) {
        if (predicate()) return;
        await new Promise((resolve) => setTimeout(resolve, 50));
      }
      throw new Error("等待界面状态超时");
    };
    await context.route("**/api/remote/**", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const name = url.pathname;
      const body = request.postData() ? JSON.parse(request.postData()) : {};
      if (name === "/api/remote/hosts") {
        return route.fulfill({ json: { hosts } });
      }
      if (name === "/api/remote/probe") {
        return route.fulfill({ json: { fingerprint: "SHA256:abc", server: "OpenSSH_9.6", home: "/home/root", tools: { "7z": "/usr/bin/7z" }, tool: "7z", tool_path: "/usr/bin/7z", installed: false, install_message: "使用远端已有工具" } });
      }
      if (name === "/api/remote/list") {
        listRequests.push(body.path);
        const current = body.path === "~" ? "/home/root" : body.path;
        return route.fulfill({
          json: {
            path: current,
            parent: "/home",
            entries: [
              { name: "data", path: `${current}/data`, is_directory: true, size: 0, modified: 0, is_archive: false },
              { name: "a.7z", path: `${current}/a.7z`, is_directory: false, size: 1024, modified: 0, is_archive: true },
              { name: "readme.txt", path: `${current}/readme.txt`, is_directory: false, size: 10, modified: 0, is_archive: false },
            ],
          },
        });
      }
      if (name === "/api/remote/targets") {
        if (request.method() === "GET") {
          return route.fulfill({ json: { host_id: "h1", ...targets } });
        }
        targetsPayload = body;
        targets = { paths: body.paths, disabled: body.disabled };
        return route.fulfill({ json: { host_id: body.host_id, ...targets } });
      }
      if (name === "/api/remote/scan") {
        scanPayload = body;
        return route.fulfill({
          json: {
            total: 1,
            folders: body.folders,
            recursive: body.recursive,
            archives: [
              { path: "/home/root/a.7z", name: "a.7z", folder: "/home/root" },
            ],
          },
        });
      }
      if (name === "/api/remote/extract") {
        extractPayload = body;
        return route.fulfill({ status: 202, json: { task_id: "task-1", status: "running" } });
      }
      if (name === "/api/remote/task") {
        return route.fulfill({
          json: {
            task_id: "task-1",
            status: "completed",
            error: "",
            events: [
              { sequence: 1, type: "remote_progress", index: 0, total: 1, path: "/home/root/a.7z", stage: "正在远端解压" },
              { sequence: 2, type: "remote_result", path: "/home/root/a.7z", status: "success", output_directory: "/home/root/a", message: "远端解压完成", duration: 1.2 },
              { sequence: 3, type: "remote_done", succeeded: 1, failed: 0, total: 1 },
            ],
          },
        });
      }
      if (name === "/api/remote/hosts/save") {
        savePayload = body;
        const host = { ...body, id: body.id || "h2", fingerprint: "SHA256:new" };
        hosts = hosts.filter((item) => item.id !== host.id).concat(host);
        return route.fulfill({ json: { host, hosts } });
      }
      if (name === "/api/remote/hosts/delete") {
        hosts = hosts.filter((item) => item.id !== body.id);
        return route.fulfill({ json: { hosts } });
      }
      return route.fulfill({ status: 404, json: { error: "未模拟的接口" } });
    });

    const page = await context.newPage();
    const errors = [];
    const dialogs = [];
    const localPickCalls = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => {
      if (message.type() === "error") console.error("浏览器错误:", message.text());
    });
    page.on("dialog", (dialog) => { dialogs.push(dialog.message()); dialog.dismiss(); });
    page.on("request", (request) => {
      if (request.url().includes("/api/pick")) localPickCalls.push(request.url());
    });
    await page.goto(data.url);
    await page.waitForFunction(() => applicationStarted);

    await page.locator("#remote-toggle").click();
    await page.locator("#remote-section").waitFor({ state: "visible" });
    await page.getByText("测试服务器", { exact: true }).waitFor();

    await page.getByRole("button", { name: "连接 测试服务器", exact: true }).click();
    await page.locator("#remote-browser").waitFor({ state: "visible" });
    await page.waitForFunction(() => document.querySelectorAll("#remote-entry-list .remote-entry").length === 3);
    assert.match(await page.locator("#remote-tools-state").textContent(), /7z/);
    assert.deepEqual(listRequests.slice(0, 1), ["/home/root"]);

    // 连接成功后自动切到远端模式：本地列表隐藏，远端列表复用同一套编辑器。
    assert.equal(await page.evaluate(() => document.body.classList.contains("extract-remote-mode")), true);
    assert.equal(await page.locator("#target-path-editor").isVisible(), false);
    assert.equal(await page.locator("#remote-target-path-editor").isVisible(), true);
    assert.equal((await page.locator("#start-button").textContent()).trim(), "开始远端解压");
    assert.equal(await page.locator("#remote-mode-note").isVisible(), true);
    assert.deepEqual(localPickCalls, []);

    await page.getByRole("button", { name: "添加当前文件夹", exact: true }).click();
    await waitFor(() => targetsPayload !== null);
    assert.deepEqual(targetsPayload.paths, ["/home/root"]);
    assert.deepEqual(targetsPayload.disabled, []);
    assert.match(await page.locator("#remote-target-path").innerText(), /\/home\/root/);
    assert.match(await page.locator("#remote-selection-count").textContent(), /1 个文件夹/);

    await page.waitForFunction(() => !document.querySelector("#start-button").disabled);
    await page.locator("#start-button").click();
    await page.waitForFunction(() => document.querySelectorAll("#remote-results .remote-result").length === 1);
    await page.waitForFunction(() => document.querySelector("#summary-success").textContent === "1");
    assert.match(await page.locator("#remote-results").innerText(), /解压成功/);
    assert.match(await page.locator("#event-log").innerText(), /解压成功/);
    assert.equal(scanPayload, null);
    assert.deepEqual(extractPayload.folders, ["/home/root"]);
    assert.deepEqual(extractPayload.paths, []);
    assert.equal(extractPayload.host_id, "h1");
    assert.match(await page.locator("#remote-state-text").textContent(), /成功 1 个/);
    await page.screenshot({ path: path.join(output, "remote-mode.png") });

    // 切回本地后，本地列表恢复，远端列表隐藏。
    await page.waitForFunction(() => !document.querySelector('input[name="extract-mode"][value="local"]').disabled);
    await page.check('input[name="extract-mode"][value="local"]');
    assert.equal(await page.locator("#target-path-editor").isVisible(), true);
    assert.equal(await page.locator("#remote-target-path-editor").isVisible(), false);
    assert.equal((await page.locator("#start-button").textContent()).trim(), "开始解压");
    assert.equal(await page.locator("#remote-mode-note").isVisible(), false);

    await page.getByRole("button", { name: "编辑 测试服务器", exact: true }).click();
    await page.locator("#remote-host-default-path").fill("/data/in");
    await page.locator("#remote-host-tool-path").fill("/opt/7z/7zz");
    await page.uncheck("#remote-host-auto-install");
    await page.locator("#remote-host-tool-dir-field").waitFor({ state: "hidden" });
    await page.locator("#remote-host-form").getByRole("button", { name: "保存服务器", exact: true }).click();
    await waitFor(() => savePayload !== null);
    assert.equal(savePayload.default_path, "/data/in");
    assert.equal(savePayload.tool_path, "/opt/7z/7zz");
    assert.equal(savePayload.auto_install_tool, false);
    assert.equal(savePayload.password, "secret");

    await page.getByRole("button", { name: "添加服务器", exact: true }).click();
    await page.locator("#remote-host-address").fill("192.0.2.20");
    await page.locator("#remote-host-username").fill("backup");
    await page.locator("#remote-host-password").fill("p@ss");
    await page.locator("#remote-host-form").getByRole("button", { name: "保存服务器", exact: true }).click();
    await waitFor(() => savePayload && savePayload.address === "192.0.2.20");
    assert.equal(savePayload.password, "p@ss");
    await page.getByText("backup@192.0.2.20:22", { exact: true }).waitFor();

    await page.screenshot({ path: path.join(output, "remote-extract.png"), fullPage: false });
    assert.deepEqual(dialogs, []);
    assert.deepEqual(external, []);
    assert.deepEqual(errors, []);
    console.log("远程解压界面：连接、浏览、选择、解压进度与主机保存通过");
  } finally {
    if (browser) await browser.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

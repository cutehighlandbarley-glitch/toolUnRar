// 远程解压界面：主机连接、目录浏览、选择压缩包和任务进度，不连接真实服务器。
const assert = require("node:assert/strict");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");
const { openWorkspaceTool, closeWorkspaceTool, openRunRecordDetails } = require("./ui_helpers.cjs");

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
    const targetsByHost = new Map();
    let targetsPayload = null;
    let delayedTask = false;
    let remoteTaskStatus = "running";
    let interruptedReads = 0;
    let dropSubmission = false;
    let cancelled = false;
    let submissionCount = 0;
    let rejectFingerprint = false;
    let trustCount = 0;
    let retryPayload = null;
    let missingTask = false;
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
      if (name === "/api/remote/active") {
        const tasks = delayedTask && extractPayload ? [{ task_id: extractPayload.submission_id, host_id: "h1", execution_host: "root@192.0.2.10:22", status: remoteTaskStatus }] : [];
        return route.fulfill({ json: { tasks } });
      }
      if (name === "/api/remote/probe") {
        if (rejectFingerprint) { rejectFingerprint = false; return route.fulfill({ status: 409, json: { error: "主机指纹发生变化，已阻止连接" } }); }
        return route.fulfill({ json: { fingerprint: "SHA256:abc", server: "OpenSSH_9.6", home: "/home/root", tools: { "7z": "/usr/bin/7z" }, tool: "7z", tool_path: "/usr/bin/7z", installed: false, install_message: "使用远端已有工具" } });
      }
      if (name === "/api/remote/hosts/trust") {
        trustCount += 1;
        return route.fulfill({ json: { fingerprint: "SHA256:abc" } });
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
          const hostId = url.searchParams.get("host_id");
          return route.fulfill({ json: { host_id: hostId, ...(targetsByHost.get(hostId) || { paths: [], disabled: [] }) } });
        }
        targetsPayload = body;
        const targets = { paths: body.paths, disabled: body.disabled };
        targetsByHost.set(body.host_id, targets);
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
        submissionCount += 1;
        if (dropSubmission) { dropSubmission = false; return route.abort("failed"); }
        return route.fulfill({ status: 202, json: { task_id: body.submission_id, status: "running" } });
      }
      if (name === "/api/remote/retry") {
        retryPayload = body;
        if (dropSubmission) { dropSubmission = false; return route.abort("failed"); }
        return route.fulfill({ status: 202, json: { task_id: body.submission_id, status: "running" } });
      }
      if (name === "/api/remote/task") {
        if (missingTask) return route.fulfill({ status: 404, json: { error: "远端解压任务不存在或已过期" } });
        if (interruptedReads > 0) { interruptedReads -= 1; return route.abort("failed"); }
        if (delayedTask) return route.fulfill({ json: { status: remoteTaskStatus, events: [{ sequence: 1, type: "remote_progress", index: 0, total: 1, path: "/home/root/a.7z", stage: "正在远端解压" }] } });
        if (cancelled) return route.fulfill({ json: { status: "cancelled", events: [{ sequence: 2, type: "remote_cancelled", message: "已停止" }] } });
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
      if (name === "/api/remote/cancel") {
        delayedTask = false;
        cancelled = true;
        return route.fulfill({ json: { status: "cancelled" } });
      }
      if (name === "/api/remote/pause" || name === "/api/remote/resume") {
        assert.equal(body.task_id, extractPayload.submission_id);
        remoteTaskStatus = name.endsWith("pause") ? "paused" : "running";
        return route.fulfill({ json: { status: remoteTaskStatus } });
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

    await page.locator("#ssh-workspace-button").click();
    await page.locator("#ssh-workspace-manage").click();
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
    await closeWorkspaceTool(page);
    await page.locator("#start-button").click();
    await page.waitForFunction(() => document.querySelectorAll("#event-log .archive-result-card").length === 1);
    await page.waitForFunction(() => document.querySelector("#summary-success").textContent === "1");
    assert.equal(await page.locator("#remote-results, #remote-progress").count(), 0, "远端不再保留重复的结果与进度组件");
    await openRunRecordDetails(page, "extract");
    assert.equal(await page.locator("#event-log button", { hasText: "打开输出目录" }).count(), 0, "远端目录不能交给本机文件管理器打开");
    assert.match(await page.locator("#event-log").innerText(), /解压成功/);
    assert.equal(await page.locator("#log-count-success").innerText(), "1", "远端结果复用公共成功筛选计数");
    assert.equal(scanPayload, null);
    assert.deepEqual(extractPayload.folders, ["/home/root"]);
    assert.deepEqual(extractPayload.paths, []);
    assert.equal(extractPayload.host_id, "h1");
    assert.match(await page.locator("#remote-state-text").textContent(), /成功 1 个/);
    await page.locator("#event-log").getByRole("button", { name: "查看远端目录", exact: true }).click();
    const outputDialog = page.getByRole("region", { name: "浏览远端输出目录" });
    await outputDialog.getByText("readme.txt", { exact: true }).waitFor();
    assert.equal(listRequests.at(-1), "/home/root/a");
    await outputDialog.getByRole("button", { name: "收起浏览", exact: true }).click();
    await page.screenshot({ path: path.join(output, "remote-mode.png") });

    // 任务提交与轮询丢失响应后，只读取同一编号；表单、目录和主按钮共同锁定。
    delayedTask = true;
    dropSubmission = true;
    // 首次只读轮询和一次网络重试都失败后，任务仍应保持锁定并等待重新连接。
    interruptedReads = 2;
    await closeWorkspaceTool(page);
    await page.locator("#remote-target-path-add-input").fill("/home/root/草稿目录");
    await page.locator("#start-button").click();
    await page.waitForFunction(() => document.querySelector("#task-state").textContent.includes("连接中断"));
    assert.equal(extractPayload.folders.includes("/home/root/草稿目录"), true, "开始前自动提交路径草稿");
    assert.equal(submissionCount, 2, "响应丢失不得重复发送解压请求");
    assert.match(extractPayload.submission_id, /^[a-f0-9]{32}$/);
    assert.equal(await page.locator("#start-button").isDisabled(), true);
    assert.equal(await page.locator("#remote-target-path .folder-path-edit").first().isDisabled(), true);
    await page.locator("#workspace-activity").getByRole("button", { name: /批量解压/ }).waitFor();
    const reopened = await context.newPage();
    await reopened.goto(data.url);
    await reopened.reload();
    const pauseButton = reopened.locator("#task-pause-button");
    await reopened.getByRole("button", { name: "暂停任务", exact: true }).waitFor();
    assert.match(await reopened.locator("#extract-execution-place").textContent(), /root@192\.0\.2\.10/);
    await reopened.setViewportSize({ width: 360, height: 800 });
    await reopened.locator('[data-workspace-pane-target="results"]').click();
    await pauseButton.waitFor({ state: "visible" });
    const overflowing = await reopened.locator(".extraction-progress-actions").evaluate((toolbar) => {
      return [...toolbar.querySelectorAll("button")].some((button) => {
        const { left, right } = button.getBoundingClientRect();
        return left < 0 || right > innerWidth + 1 || button.scrollWidth > button.clientWidth + 1;
      });
    });
    assert.equal(overflowing, false, "窄屏进度页的暂停和停止按钮应完整显示");
    await pauseButton.click();
    await reopened.getByRole("button", { name: "继续任务", exact: true }).waitFor();
    await reopened.waitForFunction(() => document.querySelector("#task-state").textContent === "已暂停");
    await pauseButton.click();
    await reopened.getByRole("button", { name: "暂停任务", exact: true }).waitFor();
    await reopened.close();
    await page.locator("#cancel-button").click();
    await page.waitForFunction(() => !extractionRunning);

    assert.match(await page.locator("#task-state").textContent(), /已停止/);
    assert.equal(submissionCount, 2);

    // 主界面与连接编辑区分别检查多种尺寸，不依赖另一套远端任务界面。
    await closeWorkspaceTool(page);
    for (const width of [1440, 1280, 900, 640, 360]) {
      await page.setViewportSize({ width, height: 900 });
      await page.locator("#remote-toggle").click();
      await page.getByRole("button", { name: "编辑 测试服务器", exact: true }).click();
      const issues = await page.evaluate(() => {
        const problems = [];
        if (document.documentElement.scrollWidth > innerWidth + 1) problems.push("页面横向溢出");
        for (const node of document.querySelectorAll("#remote-section input:not([type=hidden]), #remote-section button, #remote-section summary")) {
          if (!node.getClientRects().length) continue;
          const box = node.getBoundingClientRect();
          if (box.left < 0 || box.right > innerWidth + 1) problems.push(node.id || node.className);
        }
        return problems;
      });
      assert.deepEqual(issues, [], `${width} 远端表单与按钮不得溢出`);
      await page.screenshot({ path: path.join(output, `remote-shared-${width}.png`) });
      await page.locator("#remote-host-cancel").click();
      await page.locator("#remote-return").click();
    }
    await page.setViewportSize({ width: 1440, height: 900 });

    // 切回本地后，本地列表恢复，远端列表隐藏。
    await page.waitForFunction(() => !document.querySelector('input[name="extract-mode"][value="local"]').disabled);
    await page.check('input[name="extract-mode"][value="local"]');
    assert.equal(await page.locator("#target-path-editor").isVisible(), true);
    assert.equal(await page.locator("#remote-target-path-editor").isVisible(), false);
    assert.equal((await page.locator("#start-button").textContent()).trim(), "开始解压");
    assert.equal(await page.locator("#remote-mode-note").isVisible(), false);
    assert.ok(!(await page.locator("#extract-mode-hint").innerText()).includes("远端"), "切回本地恢复本地说明与按钮状态");

    await page.locator("#remote-toggle").click();
    await page.getByRole("button", { name: "编辑 测试服务器", exact: true }).click();
    await page.locator("#remote-host-default-path").fill("/data/in");
    await page.locator("#remote-host-tool-path").fill("/opt/7z/7zz");
    await page.uncheck("#remote-host-auto-install");
    await page.locator("#remote-host-tool-dir-field").waitFor({ state: "hidden" });
    await page.locator("#remote-host-form").getByRole("button", { name: "保存服务器", exact: true }).click();
    await waitFor(() => savePayload !== null);
    await page.waitForFunction(() => document.querySelector("#remote-host-form").hidden);
    assert.equal(savePayload.default_path, "/data/in");
    assert.equal(savePayload.tool_path, "/opt/7z/7zz");
    assert.equal(savePayload.auto_install_tool, false);
    assert.equal(savePayload.password, "secret");
    assert.equal(await page.locator("#remote-browser").isVisible(), false, "修改已连接主机后必须重新验证连接");

    await page.getByRole("button", { name: "添加服务器", exact: true }).click();
    await page.locator("#remote-host-address").fill("192.0.2.20");
    await page.locator("#remote-host-username").fill("backup");
    await page.locator("#remote-host-password").fill("p@ss");
    await page.locator("#remote-host-form").getByRole("button", { name: "保存服务器", exact: true }).click();
    await waitFor(() => savePayload && savePayload.address === "192.0.2.20");
    assert.equal(savePayload.password, "p@ss");
    await page.getByText("backup@192.0.2.20:22", { exact: true }).waitFor();

    // 防抖尚未发送时切换服务器，旧目录必须先保存到旧主机，不能串到新主机。
    await page.getByRole("button", { name: "连接 测试服务器", exact: true }).click();
    await page.waitForFunction(() => !document.querySelector("#remote-target-path-add-input").disabled);
    await closeWorkspaceTool(page);
    await page.locator("#remote-target-path-add-input").fill("/host-a/即将保存的目录");
    await page.locator("#remote-target-path-add-input").press("Enter");
    await page.waitForFunction(() => document.querySelector("#remote-target-path").textContent.includes("即将保存的目录"));
    await page.locator("#remote-toggle").click();
    await page.getByRole("button", { name: "连接 192.0.2.20", exact: true }).click();
    await page.waitForFunction(() => !document.querySelector("#remote-target-path-add-input").disabled && document.querySelector("#remote-state-text").textContent.includes("backup@"));
    assert.equal(targetsPayload.host_id, "h1");
    assert.ok(targetsByHost.get("h1").paths.includes("/host-a/即将保存的目录"));
    assert.equal(await page.locator("#remote-target-path .folder-path-item").count(), 0);
    await page.getByRole("button", { name: "连接 测试服务器", exact: true }).click();
    await page.waitForFunction(() => !document.querySelector("#remote-target-path-add-input").disabled && document.querySelector("#remote-target-path").textContent.includes("即将保存的目录"));
    rejectFingerprint = true;
    await page.getByRole("button", { name: "连接 192.0.2.20", exact: true }).click();
    await page.locator("#remote-trust").waitFor({ state: "visible" });
    assert.equal(await page.locator("#remote-browser").isVisible(), false, "指纹失败不能沿用之前的主机浏览结果");
    assert.equal(await page.locator("#start-button").isDisabled(), true);
    assert.equal(trustCount, 0, "主机指纹变化不可自动信任");
    await page.locator("#remote-trust").click();
    await page.waitForFunction(() => !document.querySelector("#remote-target-path-add-input").disabled && document.querySelector("#remote-state-text").textContent.includes("backup@"));
    assert.equal(trustCount, 1);
    assert.equal(submissionCount, 2, "重新信任与连接不得自动执行解压");

    // 历史保留服务器身份，失败重试沿用当前远端任务入口。
    cancelled = false;
    await page.evaluate(() => {
      renderExtractionHistory({ run_count: 1, runs: [{ run_id: "remote-history-fixture", status: "completed",
        execution_host: "backup@192.0.2.20:22", total: 1, succeeded: 0, failed: 1, cancelled: 0,
        target_paths: ["/srv/downloads"], started_at: new Date().toISOString(), results: [{ position: 1,
          archive_path: "/srv/downloads/失败.7z", output_directory: "/srv/downloads/失败", status: "failed",
          execution_host: "backup@192.0.2.20:22", attempts: 2, message: "未找到匹配密码" }] }] });
      WorkspaceLayout.reveal(elements.extractionHistoryList);
    });
    assert.match(await page.locator("#extraction-history-list .history-run-summary").textContent(), /远端 backup@/);
    assert.equal(await page.locator("#extraction-history-list").getByRole("button", { name: "打开输出目录", exact: true }).count(), 0);
    await page.locator("#extraction-history-list").getByRole("button", { name: "仅重试失败压缩包", exact: true }).click();
    await waitFor(() => retryPayload !== null);
    assert.equal(retryPayload.run_id, "remote-history-fixture");
    assert.equal(retryPayload.host_id, "h2");
    assert.deepEqual(retryPayload.folders, [], "失败重试不能重新扫描全部目录");
    await page.waitForFunction(() => !extractionRunning);

    // 提交在到达服务前中断时，核对不存在的任务后退出等待，不永久锁住界面。
    missingTask = true;
    dropSubmission = true;
    await page.evaluate(() => RemoteExtraction.retry({ run_id: "remote-history-fixture", execution_host: "backup@192.0.2.20:22" }));
    await page.waitForFunction(() => !extractionRunning && document.querySelector("#task-state").textContent.includes("无法恢复"));
    assert.match(await page.locator("#remote-state-text").textContent(), /未找到本次任务/);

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

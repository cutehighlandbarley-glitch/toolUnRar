// 使用真实回环 SSH 测试工作台切换，所有写操作只使用临时数据。
const assert = require("node:assert/strict");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { chromium } = require("playwright");

async function main() {
  const fixture = spawn("python", ["-X", "utf8", "-u", "-m", "tests.serve_nas_fixture", "--ssh", "--operations"], {
    cwd: path.resolve(__dirname, ".."), windowsHide: true, stdio: ["pipe", "pipe", "inherit"],
  });
  const closed = new Promise((resolve) => fixture.once("close", resolve));
  const lines = readline.createInterface({ input: fixture.stdout });
  const signalFixture = (name) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("SSH 测试服务未确认：" + name)), 6000);
    lines.once("line", (line) => { clearTimeout(timer); if (line === name) resolve(); else reject(new Error(line)); });
    fixture.stdin.write(name + "\n");
  });
  let browser;
  try {
    const data = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => { lines.close(); reject(new Error("SSH 测试服务启动超时")); }, 15000);
      lines.once("line", (line) => {
        clearTimeout(timer);
        try { resolve(JSON.parse(line)); } catch (error) { reject(error); }
      });
      fixture.once("error", reject);
    });
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 360, height: 760 } });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(data.local_url + "/?desktop=1");
    await page.waitForFunction(() => applicationStarted);
    assert.equal(await page.locator(".extract-mode-switch").isVisible(), false);
    await page.locator("#ssh-workspace-button").click();
    await page.locator("#ssh-workspace-connect").waitFor();
    await page.waitForFunction(() => !document.getElementById("ssh-workspace-connect").disabled);
    const layout = await page.locator("#ssh-workspace-settings").evaluate((dialog) => {
      const box = dialog.getBoundingClientRect();
      return box.left >= 0 && box.right <= innerWidth && dialog.scrollWidth <= dialog.clientWidth + 1;
    });
    assert.equal(layout, true);
    await page.locator("#ssh-workspace-port").fill(String(data.remote_port));
    await page.locator("#ssh-workspace-remember").check();
    await signalFixture("stop-workspace");
    const connectionAttempt = page.waitForRequest((request) => new URL(request.url()).pathname === "/api/ssh-workspace/connect");
    await Promise.all([page.waitForURL(/desktop=1&ssh=[a-f0-9]{32}/), page.locator("#ssh-workspace-connect").click()]);
    const { attempt_id: attemptId } = (await connectionAttempt).postDataJSON();
    const connectionProgress = await page.request.get(data.local_url + "/api/ssh-workspace/attempts/" + attemptId);
    assert.deepEqual(await connectionProgress.json(), { state: "completed", stage: "正在读取远端目录配置" });
    await page.waitForFunction(() => applicationStarted && NasIntegration.enabled);
    assert.equal(await page.locator("#extract-execution-place").textContent(), "运行位置：测试 NAS");
    assert.equal(await page.locator(".extract-mode-switch").isVisible(), false);
    const session = new URL(page.url()).searchParams.get("ssh");
    const prefix = `/api/ssh-workspace/${session}`;
    const other = await context.newPage();
    await other.goto(data.local_url + "/?local=1");
    await other.waitForFunction(() => applicationStarted);
    assert.equal(await other.evaluate(() => NasIntegration.enabled), false);
    assert.equal((await page.request.get(data.local_url + prefix + "/api/config")).status(), 200);
    assert.equal((await fetch(data.local_url + prefix + "/api/config")).status, 403);

    const requests = [];
    page.on("request", (request) => {
      const target = new URL(request.url()).pathname;
      if (target.startsWith("/api/")) requests.push(target);
    });
    await page.locator('.picker-button[data-target="target-path"]').click();
    await page.locator("#workspace-browser").getByRole("region", { name: "浏览目录" }).getByRole("button", { name: /网页选择测试目录/ }).click();
    await page.getByRole("button", { name: "使用当前目录", exact: true }).click();
    await page.waitForFunction((folder) => folderEditors.extract.values.includes(folder), data.folder);
    await page.evaluate((folder) => folderEditors.extract.setValues([folder]), data.folder);
    const [extraction] = await Promise.all([
      page.waitForResponse((response) => new URL(response.url()).pathname === prefix + "/api/start"),
      page.locator("#start-button").click(),
    ]);
    assert.equal(extraction.status(), 202, await extraction.text());
    const { task_id: taskId } = await extraction.json();
    await page.waitForFunction(() => !extractionRunning);
    const snapshot = await page.evaluate((id) => api(`/api/task?task_id=${id}`), taskId);
    assert.equal(snapshot.summary?.succeeded, 1, JSON.stringify(snapshot));
    assert.equal(await page.locator("#summary-success").textContent(), "1");
    const runFeed = await page.evaluate(() => api("/api/run-records"));
    assert.ok(runFeed.runs.some((run) => run.id === taskId && run.counts["成功"] === 1));

    // 新页面即使上次停在其他功能，也应直接显示同一个远端任务的进度。
    await page.locator('[data-workspace-pane-target="input"]').click();
    await page.evaluate((folder) => folderEditors.extract.setValues([folder]), data.active_folder);
    const [continued] = await Promise.all([
      page.waitForResponse((response) => new URL(response.url()).pathname === prefix + "/api/start"),
      page.locator("#start-button").click(),
    ]);
    assert.equal(continued.status(), 202, await continued.text());
    const { task_id: activeTaskId } = await continued.json();
    await page.waitForFunction(() => elements.summarySuccess.textContent === "1" && elements.progressValue.textContent === "1 / 3");
    const reopenedTask = await browser.newPage();
    try {
      await reopenedTask.addInitScript(() => localStorage.setItem("toolUnRar.activeFeature", "netdisk"));
      await reopenedTask.goto(data.local_url + "/?desktop=1");
      await reopenedTask.waitForURL(/desktop=1&ssh=[a-f0-9]{32}/);
      await reopenedTask.waitForFunction(() => applicationStarted && extractionRunning);
      assert.equal(new URL(reopenedTask.url()).searchParams.get("ssh"), session, "同一主机重连应复用已保存的工作台编号");
      assert.equal(await reopenedTask.evaluate(() => currentTaskId), activeTaskId);
      assert.equal(await reopenedTask.evaluate(() => activeFeatureName()), "extract");
      assert.equal(await reopenedTask.locator("#progress-value").textContent(), "1 / 3");
      assert.equal(await reopenedTask.locator("#summary-success").textContent(), "1");
      await page.evaluate((taskId) => api("/api/queue/pause", { method: "POST", body: JSON.stringify({ task_id: taskId }) }), activeTaskId);
    } finally {
      await signalFixture("release-archive");
    }
    await page.waitForFunction(() => elements.taskState.textContent === "已暂停");
    await reopenedTask.reload();
    await reopenedTask.waitForFunction(() => applicationStarted && extractionRunning);
    assert.equal(await reopenedTask.evaluate(() => currentTaskId), activeTaskId);
    assert.equal(await reopenedTask.locator("#task-state").textContent(), "已暂停");
    assert.equal(await reopenedTask.locator("#progress-value").textContent(), "2 / 3");
    await reopenedTask.close();
    await page.evaluate((taskId) => api("/api/queue/resume", { method: "POST", body: JSON.stringify({ task_id: taskId }) }), activeTaskId);
    await page.waitForFunction(() => !extractionRunning);
    assert.equal(await page.locator("#summary-success").textContent(), "3");
    await page.evaluate(() => switchFeature("cleanup"));
    await page.waitForFunction(() => loadedFeatures.has("cleanup"));
    const sample = await page.request.post(data.local_url + prefix + "/api/cleanup/sample", {
      data: Buffer.from("SSH 通道样本数据"), headers: { "Content-Type": "application/octet-stream",
        "X-File-Name": encodeURIComponent("远端样本.txt") },
    });
    assert.equal(sample.status(), 200, await sample.text());
    await page.evaluate(({ organize, disabled }) => {
      switchFeature("tools");
      folderEditors.tools.setValues([organize, disabled], [disabled]);
    }, { organize: data.organize, disabled: path.join(data.organize, "关闭的文件夹") });
    const [scan] = await Promise.all([
      page.waitForResponse((response) => new URL(response.url()).pathname === prefix + "/api/folder-tools/scan"),
      page.locator("#folder-tool-scan").click(),
    ]);
    assert.equal(scan.status(), 200, await scan.text());
    assert.equal((await scan.json()).candidates.length, 1);
    await page.waitForFunction(() => elements.folderToolState.textContent === "扫描完成");

    const observeOperation = async (panelId, feature, finished) => {
      const observer = await browser.newPage();
      try {
        await observer.goto(data.local_url);
        await observer.waitForURL(/ssh=[a-f0-9]{32}/);
        const progress = observer.locator(`#${panelId}`);
        await progress.waitFor({ state: "visible" });
        await observer.waitForFunction((id) => document.querySelector(`#${id} .operation-progress-count`)?.textContent.includes("1 / 3"), panelId);
        assert.equal(await observer.evaluate(() => activeFeatureName()), feature);
        assert.match(await progress.locator(".operation-progress-count").textContent(), /1 \/ 3/);
        assert.ok(await observer.locator("#workspace-activity button").count());
        await signalFixture("release-operation");
        await observer.waitForFunction(finished);
      } finally { await observer.close(); }
    };
    await page.locator("#folder-tool-select-all").setChecked(true);
    await page.locator("#folder-tool-apply").click();
    await page.waitForFunction(() => document.querySelector("#folder-tool-progress .operation-progress-count")?.textContent.includes("1 / 3"));
    await observeOperation("folder-tool-progress", "tools", () => elements.folderToolState.textContent === "整理完成");
    await page.waitForFunction(() => elements.folderToolState.textContent === "整理完成");

    await page.evaluate((folder) => {
      switchFeature("cleanup");
      folderEditors.cleanup.setValues([folder]);
      cleanupRuleEditors.file_patterns.setValues(["*.txt"]);
    }, data.folder);
    await page.locator("#scan-cleanup-button").click();
    await page.waitForFunction(() => document.querySelector("#cleanup-progress .operation-progress-count")?.textContent.includes("1 / 3"));
    await observeOperation("cleanup-progress", "cleanup", () => Boolean(cleanupScanId));
    await page.waitForFunction(() => Boolean(cleanupScanId));
    await page.locator("#cleanup-select-all").setChecked(true);
    await page.locator("#clean-selected-button").click();
    await page.waitForFunction(() => document.querySelector("#cleanup-progress .operation-progress-count")?.textContent.includes("1 / 3"));
    await observeOperation("cleanup-progress", "cleanup", () => elements.cleanupState.textContent === "清理完成");

    await page.evaluate(() => switchFeature("netdisk"));
    await page.waitForFunction(() => loadedFeatures.has("netdisk"));
    for (const endpoint of ["/api/nas/browse", "/api/cleanup/rules", "/api/folder-tools/scan", "/api/netdisk"]) {
      assert.ok(requests.includes(prefix + endpoint), endpoint + " 必须复用同一个 SSH 连接");
    }
    // 文件和账号操作必须全走已选 SSH 会话。版本面板只读客户端的更新状态。
    const [status] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === "/api/updates"),
      page.locator("#update-brand").click(),
    ]);
    assert.equal(status.request().method(), "GET");
    assert.equal((await status.json()).variant, "source");
    await page.locator("#update-close").click();
    assert.ok(!requests.includes(prefix + "/api/updates"));
    assert.deepEqual([...new Set(requests.filter(target => !target.startsWith(prefix + "/")))], ["/api/updates"]);

    const remotePassword = "仅用于 SSH 工作台测试";
    assert.equal(await page.evaluate(async (password) => (await api("/api/password-book", { method: "POST",
      body: JSON.stringify({ passwords: [password] }) })).added, remotePassword), 1);
    assert.ok(!(await other.evaluate(async () => (await api("/api/password-book")).content)).includes(remotePassword));
    const backup = await page.evaluate(() => api("/api/backups/create", { method: "POST", body: "{}" }));
    const download = await page.request.get(data.local_url + prefix + "/api/backups/download?id=" + encodeURIComponent(backup.id));
    assert.equal(download.status(), 200);
    assert.match(download.headers()["content-disposition"], /attachment; filename=/);
    assert.equal((await download.body()).subarray(0, 2).toString(), "PK");

    // 远端会话更新时，页面自行恢复，但已失败的写请求不能被重放。
    await signalFixture("rotate-session");
    const pendingPassword = "连接恢复时不得重放";
    const expired = await page.evaluate((password) => api("/api/password-book", {
      method: "POST", body: JSON.stringify({ passwords: [password] }),
    }).catch((error) => error.status), pendingPassword);
    assert.equal(expired, 502);
    await page.locator("#connection-banner").waitFor({ state: "visible" });
    await page.locator("#connection-banner").waitFor({ state: "hidden", timeout: 15000 });
    assert.equal(new URL(page.url()).searchParams.get("ssh"), session);
    assert.ok(!(await page.evaluate(async () => (await api("/api/password-book")).content)).includes(pendingPassword));

    // 传输断开也保持同一个工作台编号，恢复后的读操作继续发送到远端。
    await signalFixture("drop-connection");
    const afterDrop = await page.evaluate(() => api("/api/password-book").then(() => 200, error => error.status));
    if (afterDrop === 502) await page.locator("#connection-retry-button").click();
    else assert.equal(afterDrop, 200, "读请求可以在连接恢复后直接返回");
    await page.locator("#connection-banner").waitFor({ state: "hidden", timeout: 15000 });
    assert.equal(new URL(page.url()).searchParams.get("ssh"), session);
    assert.ok((await page.evaluate(async () => (await api("/api/password-book")).content)).includes(remotePassword));
    await page.reload();
    await page.waitForFunction(() => applicationStarted && NasIntegration.enabled);
    assert.equal(await page.locator("#workspace-location").textContent(), "SSH · 测试 NAS");
    const stale = await context.newPage();
    await stale.goto(page.url());
    await stale.waitForFunction(() => applicationStarted && NasIntegration.enabled);
    await page.locator("#ssh-workspace-button").click();
    await page.waitForFunction(() => !document.getElementById("ssh-workspace-disconnect").disabled);
    await Promise.all([page.waitForURL(/\?desktop=1&local=1$/), page.locator("#ssh-workspace-disconnect").click()]);
    const blocked = await stale.evaluate(() => api("/api/password-book", {
      method: "POST", body: JSON.stringify({ passwords: ["失效的远端请求"] }),
    }).catch((error) => error.status));
    assert.equal(blocked, 410);
    assert.ok(!(await other.evaluate(async () => (await api("/api/password-book")).content)).includes("失效的远端请求"));
    await stale.locator("#connection-local-button").waitFor({ state: "visible" });
    assert.equal(await stale.locator("#ssh-workspace-settings").isVisible(), false);
    await signalFixture("rotate-local-session");
    assert.equal(await stale.evaluate(() => api("/api/config").catch((error) => error.status)), 403);
    await Promise.all([
      stale.waitForFunction(() => applicationStarted && !document.querySelector("#connection-banner").getClientRects().length),
      stale.locator("#connection-retry-button").click(),
    ]);
    await stale.waitForFunction(() => applicationStarted && NasIntegration.enabled);
    const expiredPage = await context.newPage();
    await expiredPage.goto(data.local_url + "/?ssh=" + "0".repeat(32));
    await expiredPage.locator("#connection-local-button").click();
    await expiredPage.waitForURL(/\?local=1$/);
    await expiredPage.close();
    await stale.close();
    await page.reload();
    await page.waitForFunction(() => applicationStarted);
    await page.locator("#ssh-workspace-button").click();
    await page.waitForFunction(() => !document.getElementById("ssh-workspace-connect").disabled);
    assert.equal(await page.locator("#ssh-workspace-port").inputValue(), String(data.remote_port));
    assert.equal(await page.locator("#ssh-workspace-remember").isChecked(), true);
    await signalFixture("stop-workspace");
    const reopened = await browser.newPage();
    await reopened.goto(data.local_url + "/?desktop=1");
    await reopened.waitForURL(/desktop=1&ssh=[a-f0-9]{32}/);
    await reopened.waitForFunction(() => applicationStarted && NasIntegration.enabled);
    await reopened.close();
    assert.deepEqual(errors, []);
    console.log("真实 SSH 工作台检查通过：远端冷启动、自动连接、接回已有任务、四个功能页及断开后隔离");
  } finally {
    if (browser) await browser.close();
    lines.close();
    if (fixture.exitCode === null) fixture.stdin.end("停止\n");
    await closed;
  }
}

main().catch((error) => { console.error(error.stack); process.exitCode = 1; });

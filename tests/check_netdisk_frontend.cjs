// 用缓慢的模拟连接器验证页面先就绪、请求去重和旧响应隔离，不访问真实网盘。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const application = fs.readFileSync(path.join(__dirname, "../tool_unrar/web/app.js"), "utf8");
const fragment = application.slice(
  application.indexOf("async function loadNetdiskOverview("),
  application.indexOf("async function saveNetdiskSettings("),
);

function createFixture(connector = { state: "unchecked" }) {
  const requests = [];
  const responses = [];
  const states = [];
  const context = {
    elements: { netdiskSourceUrl: { value: "" }, netdiskCheckStatusButton: { disabled: false } },
    window: { localStorage: { getItem: () => "" } },
    settings: { executable: "测试连接器" },
    netdiskStatusRequest: null,
    netdiskStatusRevision: 0,
    netdiskBusy: false,
    readNetdiskSettings: () => context.settings,
    fillNetdiskSettings: () => {},
    fillNetdiskConnector: (value) => states.push(value),
    renderNetdiskHistory: () => { context.historyRendered = true; },
    syncWebsiteAccountFromSource: () => {},
    loadWebsiteAccounts: async () => {},
    toast: () => {},
    SshWorkspace: { storageKey: (key) => key },
    api: async (url) => {
      requests.push(url);
      if (url === "/api/netdisk?check_connector=0") return { settings: context.settings, connector, history: {} };
      assert.ok(url.startsWith("/api/netdisk/status"), "配置读取必须使用不检查连接器的接口");
      return new Promise((resolve, reject) => responses.push({ resolve, reject }));
    },
  };
  vm.createContext(context);
  vm.runInContext(fragment, context);
  return { context, requests, responses, states };
}

async function readyWithoutWaitingForConnector(promise) {
  let timeout;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error("页面被连接器检查阻塞")), 500); }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}

(async () => {
  const first = createFixture();
  await readyWithoutWaitingForConnector(first.context.loadNetdiskOverview());
  assert.equal(first.context.historyRendered, true);
  assert.equal(first.states.at(-1).state, "checking");
  await readyWithoutWaitingForConnector(first.context.loadNetdiskOverview());
  assert.equal(first.responses.length, 1, "同一配置的未完成检查应复用，不重复唤醒 WSL");
  const pending = first.context.netdiskStatusRequest.promise;
  first.responses[0].resolve({ state: "connected", authenticated: true });
  await pending;
  assert.equal(first.states.at(-1).state, "connected");
  assert.equal(first.context.elements.netdiskCheckStatusButton.disabled, false);

  const cached = createFixture({ state: "connected", authenticated: true });
  await cached.context.loadNetdiskOverview();
  assert.equal(cached.responses.length, 0, "有效缓存不应启动后台检查");

  const changed = createFixture();
  const oldRequest = changed.context.refreshNetdiskConnector();
  changed.context.settings = { executable: "另一个连接器" };
  const newRequest = changed.context.refreshNetdiskConnector(true);
  changed.responses[1].resolve({ state: "connected", username: "新配置" });
  await newRequest;
  changed.responses[0].resolve({ state: "login_required", username: "旧配置" });
  await oldRequest;
  assert.equal(changed.states.at(-1).username, "新配置", "旧请求不能覆盖新配置的状态");
  assert.ok(changed.requests.includes("/api/netdisk/status?refresh=1"));

  const oauth = createFixture();
  const outdated = oauth.context.refreshNetdiskConnector();
  oauth.context.netdiskStatusRevision += 1;
  oauth.context.fillNetdiskConnector({ state: "connected" });
  oauth.responses[0].resolve({ state: "login_required" });
  await outdated;
  assert.equal(oauth.states.at(-1).state, "connected", "旧检查不能覆盖 OAuth 登录成功状态");
  assert.equal(oauth.context.netdiskStatusRequest, null);

  const failure = createFixture();
  await readyWithoutWaitingForConnector(failure.context.loadNetdiskOverview());
  const failedRequest = failure.context.netdiskStatusRequest.promise;
  failure.responses[0].reject(new Error("模拟连接器超时"));
  await failedRequest.catch(() => {});
  assert.equal(failure.states.at(-1).state, "error");
  assert.equal(failure.context.elements.netdiskCheckStatusButton.disabled, false);
  const summaries = [
    { total: 1, succeeded: 0, failed: 0, pending: 1 },
    { total: 1, succeeded: 1, failed: 0, pending: 0 },
  ];
  for (const summary of summaries) {
    const requests = [];
    const messages = [];
    const valueNode = () => ({ textContent: "旧值" });
    const taskContext = {
      elements: {
        netdiskTaskTotal: valueNode(), netdiskTaskSuccess: valueNode(),
        netdiskTaskFailed: valueNode(), netdiskTaskPending: valueNode(),
        netdiskCancelButton: {}, netdiskTransferButton: {},
      },
      netdiskTaskId: "模拟任务", netdiskLastSequence: 0,
      netdiskPollTimer: null, netdiskBusy: true,
      window: { clearTimeout: () => {}, setTimeout: () => { throw new Error("任务已结束，不应继续轮询"); } },
      appendNetdiskTaskEvent: () => {}, setNetdiskBusy: () => {},
      WorkspaceActivity: { updateTransfer: () => {}, finish: () => {} },
      fillNetdiskConnector: () => {}, renderNetdiskHistory: () => {},
      toast: (message) => messages.push(message),
      api: async (url) => {
        requests.push(url);
        return url.startsWith("/api/netdisk/task")
          ? { status: "completed", last_sequence: 4, summary, events: [] }
          : { history: {} };
      },
    };
    vm.createContext(taskContext);
    vm.runInContext(application.slice(
      application.indexOf("function stopNetdiskPolling("),
      application.indexOf('elements.workspaceTabs.forEach(', application.indexOf("function stopNetdiskPolling(")),
    ), taskContext);
    await taskContext.pollNetdiskTask();
    assert.equal(taskContext.elements.netdiskTaskPending.textContent, String(summary.pending));
    assert.equal(taskContext.elements.netdiskTaskFailed.textContent, "0");
    assert.equal(taskContext.netdiskBusy, false);
    assert.ok(requests.includes("/api/netdisk?check_connector=0"), "任务完成后读历史不应再次等待连接检测");
    assert.ok(summary.pending ? messages[0].includes("待核验") : messages[0].includes("目标内容已核验"));
  }
  console.log("前端加载、缓存、请求去重、旧响应隔离、错误恢复和待核验显示：7 项检查通过");
})().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});

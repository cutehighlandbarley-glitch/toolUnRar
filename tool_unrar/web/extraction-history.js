// 任务页只取摘要。展开后按需请求文件，避免首次加载为几千个文件创建节点。
let historyRequestNumber = 0;
let historySearchTimer = null;

function historyButton(label, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await action(); }
    catch (error) { toast(error.message, "error"); }
    finally { button.disabled = false; }
  });
  return button;
}

function historyPager(page, navigate, name) {
  const bar = document.createElement("nav");
  bar.className = "history-run-tools history-pager";
  bar.setAttribute("aria-label", name);
  const { offset, matched, limit } = page;
  const previous = historyButton("上一页", () => navigate(Math.max(0, offset - limit)));
  const next = historyButton("下一页", () => navigate(offset + limit));
  previous.disabled = offset === 0;
  next.disabled = offset + limit >= matched;
  const info = document.createElement("span");
  info.textContent = matched ? `${offset + 1} – ${Math.min(offset + limit, matched)} / ${matched}` : "0 项";
  info.setAttribute("role", "status");
  bar.append(previous, info, next);
  return bar;
}

async function historyFiles(run, offset, status, query, limit = 40) {
  const params = new URLSearchParams({view: "files", run_id: run.run_id, offset, status, q: query, limit});
  const data = await api(`/api/history?${params}`);
  if (data.view !== "files" || data.run_id !== run.run_id) throw new Error("服务版本已变更，请刷新后重试");
  return data;
}

function appendFileGroups(container, results) {
  for (const [status, title] of [["failed", "失败文件"], ["success", "成功文件"], ["cancelled", "取消文件"]]) {
    appendHistoryResultGroup(container, title, results.filter((item) => item.status === status), status);
  }
}

async function copyHistoryErrors(run) {
  const failures = [];
  if (run.error) failures.push(run.error);
  const append = (item) => failures.push(`${item.archive_path}\n${item.message || "解压失败"}`);
  if (Array.isArray(run.results) && !run.results_truncated) {
    run.results.filter((item) => item.status === "failed").forEach(append);
  } else if (run.failed) {
    let offset = 0;
    while (true) {
      const page = await historyFiles(run, offset, "failed", "", 100);
      page.results.forEach(append);
      offset += page.results.length;
      if (!page.results.length || offset >= page.matched) break;
    }
  }
  if (!failures.length) throw new Error("当前任务没有可复制的失败信息");
  await copyText(failures.join("\n\n"), "本次失败信息已复制");
}

function attachHistoryFiles(card, body, run, query) {
  const hasFailures = Number(run.failed) > 0 || run.results?.some((item) => item.status === "failed");
  if (hasFailures || run.error) {
    const tools = document.createElement("div");
    tools.className = "history-run-tools";
    if (hasFailures) {
      tools.append(historyButton("仅重试失败压缩包", () => (
        run.execution_host ? RemoteExtraction.retry(run) : retryFailedRun(run)
      )));
    }
    tools.append(historyButton("复制本次失败信息", () => copyHistoryErrors(run)));
    body.append(tools);
  }

  const content = document.createElement("div");
  content.className = "history-result-list";
  body.append(content);
  if (Array.isArray(run.results)) {
    // 旧版的工作台直接返回明细，仍能正常查看。
    appendFileGroups(content, run.results);
    if (run.results_truncated) content.append(createHistoryEmpty("历史记录未完整返回", "请更新工作台后查看其余文件。"));
    if (run.results.length || run.results_truncated) return;
  }
  if (!run.result_count) {
    const running = run.status === "running";
    content.append(createHistoryEmpty(running ? "任务正在扫描" : "没有压缩包明细",
      running ? "处理压缩包后，刷新可查看文件结果。" : "本次任务没有生成可记录的压缩包结果。"));
    return;
  }

  const controls = document.createElement("div");
  controls.className = "history-file-controls";
  const select = document.createElement("select");
  select.setAttribute("aria-label", "筛选文件状态");
  for (const [value, text] of [["all", "全部文件"], ["failed", "失败"], ["success", "成功"], ["cancelled", "取消"]]) {
    select.add(new Option(text, value));
  }
  const matchRun = normalizeSearchText([
    ...run.target_paths, run.execution_host, run.error, ...(run.scan_warnings || []),
  ].join(" ")).includes(normalizeSearchText(query));
  let filter = matchRun ? "" : query;
  const reset = historyButton("查看本次全部文件", async () => {
    filter = "";
    select.value = "all";
    await load(0);
  });
  reset.hidden = !filter;
  const slot = document.createElement("div");
  controls.append(select, reset, slot);
  content.before(controls);
  let latest = 0;
  async function load(offset) {
    const request = ++latest;
    content.setAttribute("aria-busy", "true");
    content.replaceChildren();
    slot.textContent = "正在读取…";
    reset.hidden = !filter;
    try {
      const page = await historyFiles(run, offset, select.value, filter);
      if (request !== latest) return;
      const pager = historyPager(page, load, "文件明细分页");
      if (page.matched > page.limit) slot.replaceChildren(pager);
      else slot.textContent = `${page.matched} 个文件`;
      if (!page.results.length) {
        content.append(createHistoryEmpty("没有匹配的文件", "请切换文件状态或调整搜索词。"));
      } else {
        const fragment = document.createDocumentFragment();
        appendFileGroups(fragment, page.results);
        content.replaceChildren(fragment);
      }
    } catch (error) {
      if (request !== latest) return;
      slot.replaceChildren(historyButton("重试读取", () => load(offset)));
      content.replaceChildren(createHistoryEmpty("文件明细读取失败", error.message));
    } finally {
      if (request === latest) content.removeAttribute("aria-busy");
    }
  }
  select.addEventListener("change", () => load(0));
  const onOpen = () => {
    if (!card.open || latest) return;
    card.removeEventListener("toggle", onOpen);
    load(0);
  };
  card.addEventListener("toggle", onOpen);
  onOpen();
}

function runStatusMeta(run) {
  if (run.status === "running" || run.status === "preparing") {
    return { label: "正在运行", tone: "running", icon: "↻" };
  }
  if (run.status === "cancelled") {
    return { label: "任务已取消", tone: "cancelled", icon: "·" };
  }
  if (run.status === "interrupted") {
    return { label: "异常中断", tone: "failed", icon: "!" };
  }
  if (run.status === "error") {
    return { label: "任务失败", tone: "failed", icon: "!" };
  }
  if (Number(run.total) === 0) {
    return { label: "未发现压缩包", tone: "empty", icon: "0" };
  }
  if (Number(run.failed) > 0) {
    return { label: "完成但有失败", tone: "partial", icon: "!" };
  }
  return { label: "全部成功", tone: "success", icon: "✓" };
}

function createHistoryEmpty(titleText, detailText) {
  const empty = document.createElement("div");
  empty.className = "history-empty";
  const title = document.createElement("strong");
  title.textContent = titleText;
  const detail = document.createElement("span");
  detail.textContent = detailText;
  empty.append(title, detail);
  return empty;
}

function createRunMetric(labelText, value, tone = "") {
  const metric = document.createElement("span");
  metric.className = tone ? `history-run-metric ${tone}` : "history-run-metric";
  const label = document.createElement("small");
  label.textContent = labelText;
  const count = document.createElement("strong");
  count.textContent = String(Number(value) || 0);
  metric.append(label, count);
  return metric;
}

function appendHistoryResultGroup(container, titleText, results, tone) {
  if (!results.length) return;
  const group = document.createElement("section");
  group.className = "history-result-group";
  group.dataset.state = tone;
  const heading = document.createElement("h5");
  heading.textContent = `${titleText} ${results.length}`;
  group.append(heading);
  results.forEach((result) => {
    group.append(
      createArchiveResultCard(result, result.position, 0, "history"),
    );
  });
  container.append(group);
}

async function retryFailedRun(run) {
  try {
    if (passwordBookAddRequest) await passwordBookAddRequest;
    if (!extractionRunning) await saveConfiguration(false);
    const result = await api("/api/queue/retry", { method: "POST", body: JSON.stringify({ run_id: run.run_id }) });
    switchFeature("extract");
    WorkspaceLayout.reveal(document.getElementById("queue-title"));
    await window.loadQueueOverview?.();
    toast(result.message);
  } catch (error) { toast(error.message, "error"); }
}

function renderExtractionHistory(data, query = "") {
  const runs = Array.isArray(data.runs) ? data.runs : [];
  const total = Number(data.run_count) || runs.length;
  const matched = data.matched ?? runs.length;
  elements.historyCount.textContent = `${total} 次任务`;
  elements.historyFilterState.textContent = `匹配 ${matched} / ${total}`;
  const pager = document.querySelector("#history-pages");
  pager.replaceChildren();
  if (data.matched > data.limit) {
    pager.append(historyPager(data, (next) => loadExtractionHistory(false, next), "历史任务分页"));
  }
  elements.extractionHistoryList.replaceChildren();
  elements.extractionHistoryList.scrollTop = 0;
  if (!runs.length) {
    elements.extractionHistoryList.append(
      createHistoryEmpty(
        total ? "没有匹配的历史记录" : "暂无解压历史",
        total
          ? "可以清空搜索条件或切换任务状态。"
          : "开始任务后，每个压缩包的最终状态都会保存在这里。",
      ),
    );
    return;
  }

  const fragment = document.createDocumentFragment();
  runs.forEach((run, index) => {
    const status = runStatusMeta(run);
    const card = document.createElement("details");
    card.className = "history-run-card";
    card.dataset.state = status.tone;
    card.open = index === 0 && (
      Number(run.failed) > 0 || Number(run.total) <= 12
    );

    const summary = document.createElement("summary");
    summary.className = "history-run-summary";
    const marker = document.createElement("span");
    marker.className = "history-run-marker";
    marker.textContent = status.icon;
    marker.setAttribute("aria-hidden", "true");
    const copy = document.createElement("span");
    copy.className = "history-run-copy";
    const title = document.createElement("strong");
    title.textContent = run.execution_host ? `${status.label} · 远端 ${run.execution_host}` : status.label;
    const time = document.createElement("small");
    time.textContent = formatTimestamp(run.started_at);
    copy.append(title, time);
    const metrics = document.createElement("span");
    metrics.className = "history-run-metrics";
    metrics.append(
      createRunMetric("成功", run.succeeded, "success"),
      createRunMetric("失败", run.failed, "failed"),
      createRunMetric("总计", run.total),
    );
    summary.append(marker, copy, metrics);

    const body = document.createElement("div");
    body.className = "history-run-body";
    const targets = Array.isArray(run.target_paths) ? run.target_paths : [];
    if (targets.length) {
      const targetBlock = document.createElement("div");
      targetBlock.className = "history-run-targets";
      const targetLabel = document.createElement("small");
      targetLabel.textContent = `扫描位置 ${targets.length} 个`;
      targetBlock.append(targetLabel);
      targets.forEach((target) => {
        const path = document.createElement("code");
        path.textContent = target;
        path.title = target;
        targetBlock.append(path);
      });
      body.append(targetBlock);
    }

    if (run.error) {
      const error = document.createElement("p");
      error.className = "history-run-error";
      error.textContent = run.error;
      body.append(error);
    }
    const warnings = Array.isArray(run.scan_warnings) ? run.scan_warnings : [];
    warnings.forEach((warning) => {
      const item = document.createElement("p");
      item.className = "history-run-warning";
      item.textContent = `扫描警告：${warning}`;
      body.append(item);
    });

    attachHistoryFiles(card, body, run, query);
    card.append(summary, body);
    fragment.append(card);
  });
  elements.extractionHistoryList.append(fragment);
}

async function loadExtractionHistory(showToast = false, offset = 0) {
  clearTimeout(historySearchTimer);
  const number = ++historyRequestNumber;
  const query = elements.historySearch.value.trim();
  const params = new URLSearchParams({
    view: "runs", limit: 12, offset, q: query, status: elements.historyStatusFilter.value,
  });
  const day = elements.historyDateFilter.value;
  if (day) params.set("since", new Date(day + "T00:00:00").toISOString());
  elements.refreshHistoryButton.disabled = true;
  elements.extractionHistoryList.setAttribute("aria-busy", "true");
  try {
    const data = await api(`/api/history?${params}`);
    if (number !== historyRequestNumber) return null;
    renderExtractionHistory(data, query);
    if (showToast === true) toast("解压历史已刷新");
    return data;
  } catch (error) {
    if (number === historyRequestNumber) {
      elements.historyFilterState.textContent = "更新失败，请刷新";
      throw error;
    }
    return null;
  } finally {
    if (number === historyRequestNumber) {
      elements.refreshHistoryButton.disabled = false;
      elements.extractionHistoryList.removeAttribute("aria-busy");
    }
  }
}

function scheduleHistorySearch(event) {
  if (event.isComposing) return;
  clearTimeout(historySearchTimer);
  historyRequestNumber += 1;
  historySearchTimer = setTimeout(() => {
    loadExtractionHistory().catch((error) => toast(error.message, "error"));
  }, event.type === "input" ? 220 : 0);
}

// 结果视图只负责筛选、排序和选择；不会请求扫描、清理或修改文件。
class CleanupResultsView {
  constructor({ rows, list, onSelection, onCopy }) {
    this.rows = rows;
    this.list = list;
    this.onSelection = onSelection;
    this.onCopy = onCopy;
    this.search = document.getElementById("cleanup-result-search");
    this.source = document.getElementById("cleanup-result-source");
    this.order = document.getElementById("cleanup-result-order");
    this.selectedOnly = document.getElementById("cleanup-selected-only");
    this.resetButton = document.getElementById("cleanup-reset-filters");
    this.copyButton = document.getElementById("cleanup-copy-paths");
    this.state = document.getElementById("cleanup-filter-state");
    this.selection = document.getElementById("cleanup-selection-detail");
    this.exportButtons = [document.getElementById("cleanup-export-csv"), document.getElementById("cleanup-export-json")];
    for (const button of this.exportButtons) button.addEventListener("click", () => this.export(button.id.endsWith("csv") ? "csv" : "json"));
    this.sorted = false;
    this.nextOrder = 0;
    this.anchor = "";
    const changed = () => { this.list.scrollTop = 0; this.onSelection(); };
    this.search.addEventListener("input", changed);
    this.search.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.search.value) {
        event.preventDefault();
        this.search.value = "";
        changed();
      }
    });
    this.source.addEventListener("change", changed);
    this.order.addEventListener("change", () => { this.sorted = false; changed(); });
    this.selectedOnly.addEventListener("click", () => {
      this.selectedOnly.setAttribute("aria-pressed", String(this.selectedOnly.getAttribute("aria-pressed") !== "true"));
      changed();
    });
    this.resetButton.addEventListener("click", () => { this.resetFilters(); changed(); this.search.focus(); });
    this.copyButton.addEventListener("click", async () => {
      const paths = [...this.rows.values()].filter((row) => row.querySelector("input").checked)
        .map((row) => CleanupResultsView.fullPath(row.cleanupCandidate));
      if (!paths.length) return;
      this.copyButton.disabled = true;
      try { await this.onCopy(paths.join("\n"), `已复制 ${paths.length} 个选中路径`); }
      finally { this.refresh(); }
    });
    this.list.addEventListener("click", (event) => {
      const input = event.target.closest(".cleanup-candidate-checkbox");
      if (!input) return;
      const visible = [...this.list.querySelectorAll(".candidate-item")].filter((row) => !row.hidden)
        .map((row) => row.querySelector(".cleanup-candidate-checkbox"));
      const start = visible.findIndex((item) => item.value === this.anchor);
      const end = visible.indexOf(input);
      if (event.shiftKey && start >= 0 && end >= 0) {
        for (const item of visible.slice(Math.min(start, end), Math.max(start, end) + 1)) {
          item.checked = input.checked;
          item.dataset.userChoice = "true";
        }
      }
      this.anchor = input.value;
    });
  }

  static text(value) { return String(value || "").normalize("NFKC").toLocaleLowerCase(); }

  export(format) {
    const state = cleanupBusy ? "扫描中，临时结果" : cleanupScanId ? "扫描完成" : "无有效扫描快照";
    const columns = ["文件路径", "类型", "大小（字节）", "匹配来源", "识别依据", "是否选中", "扫描状态"];
    const labels = { sample: "精确样本", download: "下载附带", rule: "名称规则" };
    const rows = [...this.list.querySelectorAll(".candidate-item")].filter((row) => !row.hidden).map((row) => {
      const item = row.cleanupCandidate;
      return { "文件路径": CleanupResultsView.fullPath(item), "类型": item.kind === "directory" ? "文件夹" : item.kind === "symlink" ? "链接" : "文件",
        "大小（字节）": item.size, "匹配来源": CleanupResultsView.mediaLabels(item).join("、") || labels[item.match_source] || item.match_source,
        "识别依据": [item.matched_rule, ...(item.download?.details || [])].join("；"),
        "是否选中": row.querySelector("input").checked ? "是" : "否", "扫描状态": state };
    });
    if (!rows.length) return;
    ReportExport.download("垃圾扫描报告", format, rows, columns, { "生成时间": new Date().toISOString(), "扫描状态": state,
      "扫描编号": cleanupScanId || "临时预览", "候选总数": this.rows.size, "导出数量": rows.length, "范围": "仅当前显示结果，包含当前筛选条件",
      "搜索": this.search.value, "识别类型": this.source.selectedOptions[0].textContent });
    toast("扫描报告已生成，请查看下载位置");
  }

  static mediaLabels(candidate) {
    const labels = { video_ad: "视频广告", video_watermark: "密集水印", poster_ad: "推广图片" };
    return (candidate.download?.categories || []).map((key) => labels[key]).filter(Boolean);
  }

  static fullPath(candidate) {
    const root = candidate.root_path || "";
    if (!root) return candidate.relative_path;
    const windows = /^[a-z]:[\\/]|^\\\\/i.test(root);
    return root.replace(/[\\/]+$/, "") + (windows ? "\\" : "/") + candidate.relative_path;
  }

  register(candidate, row) {
    row.cleanupCandidate = candidate;
    row.cleanupSearchText = CleanupResultsView.text([candidate.root_path, candidate.relative_path, candidate.matched_rule,
      ...(candidate.download?.reasons || []), ...(candidate.download?.details || [])].join("\n"));
    row.cleanupResultOrder ??= this.nextOrder++;
    this.sorted = false;
  }

  resetFilters() {
    this.search.value = "";
    this.source.value = "all";
    this.order.value = "default";
    this.selectedOnly.setAttribute("aria-pressed", "false");
    this.sorted = false;
  }

  reset() {
    this.resetFilters();
    this.anchor = "";
    this.nextOrder = 0;
    this.list.querySelector("[data-filter-empty]")?.remove();
    this.refresh();
  }

  refresh() {
    const rows = [...this.rows.values()];
    const query = CleanupResultsView.text(this.search.value).trim();
    const source = this.source.value;
    const onlySelected = this.selectedOnly.getAttribute("aria-pressed") === "true";
    if (!this.sorted) {
      rows.sort((left, right) => {
        if (this.order.value === "size") return right.cleanupCandidate.size - left.cleanupCandidate.size || left.cleanupResultOrder - right.cleanupResultOrder;
        if (this.order.value === "name") return left.cleanupCandidate.relative_path.localeCompare(right.cleanupCandidate.relative_path, "zh-CN", { numeric: true });
        return left.cleanupResultOrder - right.cleanupResultOrder;
      });
      let position = this.list.firstElementChild;
      const top = this.list.scrollTop;
      for (const row of rows) {
        if (row !== position) this.list.insertBefore(row, position);
        position = row.nextElementSibling;
      }
      this.list.scrollTop = top;
      this.sorted = true;
    }
    let visible = 0, selectedCount = 0, hiddenSelected = 0, selectedSize = 0;
    for (const row of rows) {
      const candidate = row.cleanupCandidate;
      const selected = row.querySelector(".cleanup-candidate-checkbox").checked;
      const matches = source === "all" || (source === "image" ? candidate.image_preview :
        source === "download" ? Boolean(candidate.download) : candidate.match_source === source ||
        candidate.download?.categories?.includes(source));
      row.hidden = Boolean(!matches || (query && !row.cleanupSearchText.includes(query)) || (onlySelected && !selected));
      if (!row.hidden) visible++;
      if (selected) { selectedCount++; selectedSize += Number(candidate.size) || 0; if (row.hidden) hiddenSelected++; }
    }
    this.state.textContent = rows.length ? `显示 ${visible} / ${rows.length} 项${hiddenSelected ? ` · 另有 ${hiddenSelected} 项已选被筛选隐藏` : ""}` : "扫描后可搜索和筛选结果";
    this.selection.textContent = selectedCount ? `已选 ${selectedCount} 项 · ${formatBytes(selectedSize)}${hiddenSelected ? `（含隐藏的 ${hiddenSelected} 项）` : ""}` : "未选择项目；支持 Shift 连选";
    this.copyButton.disabled = selectedCount === 0;
    for (const button of this.exportButtons) button.disabled = visible === 0;
    this.resetButton.disabled = !query && source === "all" && !onlySelected && this.order.value === "default";
    this.list.querySelector("[data-filter-empty]")?.remove();
    if (rows.length && !visible) {
      const empty = document.createElement("div");
      empty.className = "candidate-empty";
      empty.dataset.filterEmpty = "true";
      empty.textContent = "当前条件没有匹配项；清除筛选可查看全部结果，已选项目仍然保留。";
      this.list.append(empty);
    }
    return { visible, hiddenSelected };
  }
}

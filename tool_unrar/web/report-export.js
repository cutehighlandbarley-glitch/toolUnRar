// 报告只导出调用方提供的数据，不额外扫描、不读取密码和账号配置。
const ReportExport = (() => {
  function csvCell(value) {
    let text = String(value ?? "");
    // 表格软件可能把特殊前缀当成公式；以文本形式导出，不执行文件名中的表达式。
    if (/^(?:\s*[=+\-@]|[\t\r\n])/.test(text)) text = "'" + text;
    return `"${text.replaceAll('"', '""')}"`;
  }

  function content(format, rows, columns, metadata = {}) {
    if (format === "json") return JSON.stringify({ metadata, rows }, null, 2);
    if (format !== "csv") throw new Error("报告格式不支持");
    return "\uFEFF" + [columns.map(csvCell).join(","), ...rows.map((row) => columns.map((key) => csvCell(row[key])).join(","))].join("\r\n");
  }

  function download(name, format, rows, columns, metadata = {}) {
    const type = format === "json" ? "application/json;charset=utf-8" : "text/csv;charset=utf-8";
    const blob = new Blob([content(format, rows, columns, metadata)], { type });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${name}-${new Date().toISOString().replace(/[:.]/g, "-")}.${format}`;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 10000);
  }
  return { content, download };
})();

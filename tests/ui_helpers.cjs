// 详细功能回归主动展开低频区域；默认折叠行为由独立的简洁界面测试验证。
async function expandSecondaryPanels(page) {
  await page.evaluate(() => {
    document.querySelectorAll("[data-secondary-panel]").forEach((details) => { details.open = true; });
  });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

async function openWorkspaceTool(page, id) {
  if (await page.locator(`#${id}`).isVisible()) return;
  if (!(await page.locator("#workspace-tool-dialog").isVisible())) await page.locator("#workspace-more-button").click();
  if (await page.locator(`#${id}`).isVisible()) return;
  if (await page.locator("#workspace-tool-back").isVisible()) await page.locator("#workspace-tool-back").click();
  await page.locator(`[data-workspace-tool-option="${id}"]`).click();
}

async function closeWorkspaceTool(page) {
  if (await page.locator("#workspace-tool-dialog").isVisible()) await page.locator("#workspace-tool-close").click();
}

async function openRunRecordDetails(page, category) {
  if (!(await page.locator("#workspace-run-records").isVisible())) await page.locator('[data-workspace-pane-target="results"]').click();
  const details = page.locator("#run-record-details");
  if (await details.getAttribute("open") === null) await details.locator(":scope > summary").click();
  const group = details.locator(`[data-run-record-group="${category}"]`);
  if (await group.getAttribute("open") === null) await group.locator(":scope > summary").click();
}

module.exports = { expandSecondaryPanels, openWorkspaceTool, closeWorkspaceTool, openRunRecordDetails };

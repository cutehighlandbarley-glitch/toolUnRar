// 详细功能回归主动展开低频区域；默认折叠行为由独立的简洁界面测试验证。
async function expandSecondaryPanels(page) {
  await page.evaluate(() => {
    document.querySelectorAll("[data-secondary-panel]").forEach((details) => { details.open = true; });
  });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

module.exports = { expandSecondaryPanels };

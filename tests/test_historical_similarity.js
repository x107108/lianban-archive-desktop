const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
assert.match(html, /id="historical-stock-label" title="只比较两个交易日的首板股票[^\"]*">个股最相似日（首板）/);
assert.match(html, /id="historical-sector-label" title="只比较两个交易日的首板股票[^\"]*">板块最相似日（首板）/);
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {
    value: "", hidden: false, innerHTML: "", listeners: {},
    set textContent(value) { this.text = value; this.innerHTML = ""; },
    get textContent() { return this.text; },
    addEventListener(type, fn) { this.listeners[type] = fn; },
    showModal() { this.open = true; },
  });
  return elements.get(id);
};
let loads = 0;
const context = vm.createContext({$: element, state: {selectedStock: {name: "之前查看的股票"}},
  loadCycleDay() { loads++; }});
const load = (from, to) => {
  const start = source.indexOf(from);
  vm.runInContext(source.slice(start, source.indexOf(to, start)), context);
};
load("function escapeHTML", "const RECENT_STOCKS_KEY");
load("function dateLabel", "function latestLimitUp");
load("function renderHistoricalSimilarity", "function renderDate(data)");
load("function openCycleDayDialog", "async function loadCycleDay");
load('$("historical-similarity-view").addEventListener', '$("date-table-area").addEventListener');
const preview = element("historical-similarity-preview"), button = element("historical-similarity-view");
const data = {date: "2026-11-27", data_status: "ok", historical_similarity: {
  current_total: 50, compared_days: 1200, match: {date: "2026-11-26", common_count: 20, similarity_pct: 40},
}, sector_similarity: {current_total: 6, tagged_stocks: 45, pool_total: 50, compared_days: 1000, historical_days: 1200,
  match: {date: "2026-08-12", common_count: 4, similarity_pct: 97.4}}};
context.renderHistoricalSimilarity(data);
assert.ok(preview.innerHTML.includes("2026.11.26") && preview.innerHTML.includes(">20</strong>") && preview.innerHTML.includes("40.0%"));
assert.ok(preview.innerHTML.includes("共同首板 20 只 ÷ 所选日首板 50 只"), "the percentage explains its first-board denominator");
assert.equal(button.hidden, false);
assert.equal(button.value, "2026-11-26");
element("trade-date").value = data.date;
button.listeners.click({currentTarget: button});
assert.equal(element("cycle-day-dialog").open, true);
assert.equal(element("cycle-day-date").value, "2026-11-26");
assert.equal(element("cycle-day-context").textContent, "2026.11.27 的个股最相似日 · 2026.11.26");
assert.equal(element("cycle-day-filters").hidden, false);
assert.equal(element("cycle-day-exclude-st").checked, true);
assert.equal(element("cycle-day-exclude-gem").checked, true);
assert.equal(element("trade-date").value, "2026-11-27", "opening the full ladder preserves the parent query");
assert.equal(loads, 1);
const sectorPreview = element("historical-sector-similarity-preview"), sectorButton = element("historical-sector-similarity-view");
assert.ok(sectorPreview.innerHTML.includes("2026.08.12") && sectorPreview.innerHTML.includes("共同板块") && sectorPreview.innerHTML.includes("97.4%"));
assert.ok(sectorPreview.innerHTML.includes("45 / 50 只首板股票有板块标签"));
assert.equal(sectorButton.value, "2026-08-12");
element("cycle-day-exclude-st").checked = false;
element("cycle-day-exclude-gem").checked = false;
sectorButton.listeners.click({currentTarget: sectorButton});
assert.equal(element("cycle-day-date").value, "2026-08-12");
assert.equal(element("cycle-day-context").textContent, "2026.11.27 的板块最相似日 · 2026.08.12");
assert.equal(element("cycle-day-filters").hidden, false);
assert.equal(element("cycle-day-exclude-st").checked, true, "the sector result opens with the default ST filter");
assert.equal(element("cycle-day-exclude-gem").checked, true, "the sector result opens with the default ChiNext filter");
assert.equal(element("trade-date").value, "2026-11-27");
assert.equal(loads, 2);
context.renderHistoricalSimilarity({...data, provisional: true});
assert.equal(element("historical-similarity-provisional").hidden, false);
assert.equal(element("historical-sector-similarity-provisional").hidden, false);
assert.doesNotMatch(preview.innerHTML + sectorPreview.innerHTML, /盘中暂定/);
context.renderHistoricalSimilarity({...data, provisional: true, sector_similarity: {...data.sector_similarity, current_total: 0}});
assert.ok(sectorPreview.textContent.includes("暂无板块标签"));
assert.equal(element("historical-sector-similarity-provisional").hidden, true);
assert.equal(sectorButton.hidden, true);
assert.equal(button.hidden, false, "missing sector labels do not hide the individual-stock result");
context.renderHistoricalSimilarity({...data, sector_similarity: {...data.sector_similarity, current_total: 0, pool_total: 0}});
assert.ok(sectorPreview.textContent.includes("暂无首板股票"));
context.renderHistoricalSimilarity({...data, sector_similarity: {...data.sector_similarity, compared_days: 0}});
assert.ok(sectorPreview.textContent.includes("历史首板记录暂无可比较的板块标签"));
assert.equal(element("historical-similarity-provisional").hidden, true);
for (const [value, message] of [
  [{...data, data_status: "missing"}, "尚未收录"],
  [{...data, historical_similarity: {...data.historical_similarity, current_total: 0}}, "暂无首板股票"],
  [{...data, historical_similarity: {...data.historical_similarity, compared_days: 0}}, "暂无已收录的历史交易日"],
  [{...data, historical_similarity: {...data.historical_similarity, match: null}}, "暂无共同首板股票"],
  [null, "获取当日首板数据后自动对比"],
]) {
  context.renderHistoricalSimilarity(value);
  assert.ok(preview.textContent.includes(message));
  assert.equal(button.hidden, true);
  assert.equal(button.value, "", "loading or empty states cannot open a stale historical date");
  assert.equal(preview.innerHTML, "");
}
context.renderHistoricalSimilarity(null, "正在对比历史首板数据…");
assert.equal(preview.textContent, "正在对比历史首板数据…");
assert.equal(sectorPreview.textContent, "正在对比历史首板数据…");
assert.equal(sectorButton.value, "");
console.log("Stock/sector similarity previews: independent dates, empty/loading states, provisional updates and shared ladder dialogs passed.");

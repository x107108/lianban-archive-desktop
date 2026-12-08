const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(require.resolve("../web/app.js"), "utf8");
const page = fs.readFileSync(require.resolve("../web/index.html"), "utf8");
const dialog = page.match(/<dialog id="industry-ebk-dialog"[^>]*>([\s\S]*?)<\/dialog>/)[1];
assert.doesNotMatch(dialog, /industry-ebk-single|industry-ebk-sector/);
assert.match(dialog, /id="industry-ebk-title"[\s\S]*id="industry-ebk-location"[\s\S]*id="industry-ebk-all"/);
const day = "2026-12-02", labels = ["算力", "AI应用"];
const controls = new Map();
function element(id) {
  if (!controls.has(id)) controls.set(id, {
    classList: {add() {}, remove() {}}, addEventListener() {}, showModal() {}, close() {}, focus() {}
  });
  return controls.get(id);
}
const context = vm.createContext({$: element, AbortController, getDateQuery: () => "current",
  currentDateDown: () => context.state.dateDown,
  state: {grouping: "industry", dateQuery: "current", meta: {tag_order: labels}}});
vm.runInContext(source.slice(source.indexOf("function escapeHTML"), source.indexOf("function debounce")), context);
vm.runInContext(source.slice(source.indexOf("function stockTags"), source.indexOf("function renderTagEditor")), context);
let bundle;
const build = context.buildIndustryEbkExport;
context.buildIndustryEbkExport = (...args) => bundle = build(...args);

function stock(code, market, boards, name = "同名股") {
  return {code, market, boards, name, date: day, tags: labels, note: "私人备注"};
}
function render(stocks, options = {}) {
  const html = context.renderIndustryColumns(stocks, null, options);
  assert.equal(html.match(/\bdata-export-industry-ebk\b/g)?.length, 1);
  assert.match(html.split('class="industry-board-controls"')[0], /aria-haspopup="dialog">导出 EBK 文件<\/button>/);
  assert.doesNotMatch(html.split('class="industry-board-controls"')[1], /data-export|matrix-ebk-export/);
  const data = {date: day, rows: stocks, suspended_rows: options.suspendedRows};
  context.state.dateDetail = options.limitDown ? "down" : "up";
  if (options.limitDown) context.state.dateDown = {data};
  else context.state.dateData = data;
  bundle = null;
  context.openIndustryEbkExport();
  return bundle;
}
function lines(file) {
  assert.match(file.content, /^(?:\d{7}\r\n)+$/, "every market-prefixed ASCII code ends in CRLF, including the last");
  return file.content.split("\r\n").slice(0, -1);
}
const leader = stock("002197", "sz", 6);
const gem = {...stock("300287", "gem", 1), first_time: "11:00:00"};
const st = {...stock("600510", "sh", 1, "*ST样本"), first_time: "09:30:00"};
const other = {...stock("688801", "star", 1), first_time: "09:30:00"};
const halted = {...stock("603030", "sh", 5), suspended: true, board_date: "2026-11-30"};
const rows = [gem, other, st, leader];
const all = render(rows, {suspendedRows: [halted]});
assert.deepEqual([...all.files.keys()], labels, "each individual sector gets one file across all board heights");
assert.ok(all.folder.includes(day));
assert.equal(all.day, day);
assert.equal(all.side, "涨停");
for (const label of labels) {
  const file = all.files.get(label);
  assert.equal(file.name, day + "-" + label + "-涨停.ebk");
  assert.deepEqual(lines(file), ["0002197", "1603030", "1600510", "1688801", "0300287"],
    "sort by descending board height, then by time and stock code");
}
const filtered = render([other, leader], {suspendedRows: [halted]});
assert.deepEqual(lines(filtered.files.get("算力")), ["0002197", "1603030", "1688801"],
  "the displayed ST/ChiNext-filtered set and suspended rows determine the download");
const down = render([leader, other], {limitDown: true}).files.get("算力");
assert.equal(down.name, day + "-算力-跌停.ebk");
assert.deepEqual(lines(down), ["0002197", "1688801"]);
const repeated = context.buildIndustryEbkExport([{labels, stocks: [other, leader, other]}], day, false);
assert.deepEqual(lines(repeated.files.get("算力")), ["0002197", "1688801"], "deduplicate codes while keeping same-name stocks");
const beijing = ["920001", "835185", "430047"].map(code => stock(code, "bj", 1));
assert.deepEqual(lines(context.buildIndustryEbkExport([{labels, stocks: beijing}], day, false).files.get("算力")),
  ["2430047", "2835185", "2920001"], "prefix both current and historical Beijing stock codes with 2");
const sparse = render([...rows, {...stock("600000", "sh", 5), tags: ["医药"]}]);
assert.deepEqual(lines(sparse.files.get("医药")), ["1600000"], "sector files keep their individual stock sets");
const collisions = ["AI/芯片", "AI:芯片", "ai-芯片"];
const archive = context.buildIndustryEbkExport(collisions.map(label => ({labels: [label], stocks: [leader]})), day, false);
const names = collisions.map(label => archive.files.get(label).name);
assert.equal(new Set(names.map(name => name.toLowerCase())).size, names.length, "sanitized names are distinct on Windows");
for (const name of names) {
  assert.doesNotMatch(name, /[<>:"/\\|?*\x00-\x1f]/);
  assert.match(name, /\.ebk$/);
}
for (const grouping of ["region", "pinyin", "code"]) {
  context.state.grouping = grouping;
  assert.deepEqual([...render(rows).files.keys()], labels, "all layouts export industry sectors");
}
context.state.dateQuery = "older-filters";
bundle = null;
context.openIndustryEbkExport();
assert.equal(bundle, null, "do not offer previous filter results while new data are loading");

async function testBatchDialog() {
  const directory = "D:\\复盘资料\\EBK 文件\\";
  const destination = directory + day;
  const savedDirectory = "D:\\新导出目录\\" + day;
  let copied;
  context.navigator = {clipboard: {writeText: async text => {copied = text;}}};
  context.request = async () => ({directory});
  let posted;
  context.fetch = async (endpoint, options) => {
    const body = JSON.parse(options.body);
    posted = {endpoint, body};
    return {ok: true, json: async () => ({count: body.files.length, directory: savedDirectory})};
  };
  context.state.dateQuery = "current";
  context.state.meta.capabilities = {local_ebk_export: true};
  const batch = render(rows);
  await new Promise(resolve => setImmediate(resolve));
  const location = element("industry-ebk-location");
  const detail = element("industry-ebk-all-detail");
  assert.equal(location.hidden, false);
  assert.equal(element("industry-ebk-path").textContent, destination);
  assert.doesNotMatch(detail.textContent, /复盘资料/);
  await element("industry-ebk-copy").onclick();
  assert.equal(copied, destination, "copy the full path including the trade date");
  assert.equal(posted, undefined, "copying the path does not export files");

  const clear = element("industry-ebk-clear");
  assert.equal(element("industry-ebk-clear-row").hidden, false);
  assert.equal(clear.checked, false);
  clear.checked = false;
  await element("industry-ebk-all").onclick();
  assert.deepEqual(posted, {
    endpoint: "/api/export/industry-ebk/directory",
    body: {date: day, clear_history: false, files: [...batch.files.values()].map(({name, content}) => ({name, content}))}
  });
  assert.equal(element("industry-ebk-feedback").hidden, false);
  assert.match(element("industry-ebk-feedback").textContent, /已导出/);
  assert.equal(element("industry-ebk-path").textContent, savedDirectory);
  await element("industry-ebk-copy").onclick();
  assert.equal(copied, savedDirectory, "copy the actual saved directory after exporting");

  context.state.meta.capabilities.local_ebk_export = false;
  render(rows);
  assert.equal(location.hidden, true, "the browser download must hide the previous local path and copy button");
  assert.equal(element("industry-ebk-clear-row").hidden, true);
  assert.match(detail.textContent, /ZIP/);
}

testBatchDialog().then(() => {
  console.log("Industry EBK exports: all-sector batch, separate copyable path, filters, distinct files and CRLF records passed.");
}).catch(error => {console.error(error); process.exitCode = 1;});

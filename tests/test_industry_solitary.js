// A solitary stock's complete tag union must match only itself over the full day.
const assert = require("node:assert/strict"), fs = require("node:fs"), vm = require("node:vm");
const source = fs.readFileSync(require("node:path").join(__dirname, "../web/app.js"), "utf8");
const context = vm.createContext({canManageTags: () => true, state: {grouping: "industry", meta: {latest_date: "2026-10-26", tag_order: ["主线", "第二主线", "唯高甲", "唯高乙"]}}});
vm.runInContext(source.slice(source.indexOf("function escapeHTML"), source.indexOf("function debounce")), context);
vm.runInContext(source.slice(source.indexOf("function stockTags"), source.indexOf("function renderTagEditor")), context);
const stock = (code, boards, tags) => ({code, boards, tags, name: `样本${code}`, date: "2026-10-26", registered_province: "北京"});
const rows = [stock("000001", 5, ["主线", "领涨私有"]), stock("000002", 1, ["主线", "唯一甲", "唯一乙"]),
  stock("000003", 1, ["主线", "第二主线"]), stock("000004", 1, ["第二主线", "独有丙"]),
  stock("000005", 1, []), stock("000006", 6, ["唯高甲", "唯高乙"])];
const headers = html => [...html.matchAll(/data-group-label="([^"]+)"/g)].map(match => match[1]);
const occurrences = (html, code) => (html.match(new RegExp(`data-card-code="${code}"`, "g")) || []).length;
const cell = (html, height, label) => html.split(`data-board-height="${height}"`)[1]
  .split(`data-group-label="${label}"`)[1].split('<section class="matrix-cell')[0];
const before = JSON.stringify(rows), counts = context.industryTagBoardCounts(rows), countsBefore = JSON.stringify(counts);
const full = context.renderIndustryColumns(rows, counts);
const columns = headers(full).slice(0, headers(full).length / 3);
assert.deepEqual(headers(full), [6, 5, 1].flatMap(() => columns), "all heights use the same classification columns");
assert.equal(columns.at(-1), "独苗", "first-board solitary remains rightmost");
assert.ok(["唯一甲", "唯一乙", "独有丙"].every(label => !columns.some(column => column.split(" / ").includes(label))),
  "a shared sector replaces otherwise redundant private first-board columns");
assert.equal(occurrences(cell(full, 1, "独苗"), "000005"), 1, "untagged stocks retain their existing solitary fallback");
for (const code of ["000002", "000004"]) assert.equal(occurrences(cell(full, 1, "独苗"), code), 0,
  "a stock with any shared label must not also appear in solitary because of its private labels");
assert.equal(occurrences(cell(full, 6, "独苗"), "000006"), 0, "tagged consecutive-board stocks keep their own concept");
assert.equal(occurrences(cell(full, 6, "唯高甲"), "000006"), 1, "an independent leader keeps its own concept column");
assert.equal(columns[0], "唯高甲", "the independent highest leader uses normal height-first ordering");
assert.equal(occurrences(full, "000001"), 1, "existing cross-height prioritization still suppresses a leader's unused private tags");
for (const label of ["唯高乙", "未分类"]) {
  assert.ok(!headers(full).includes(label), "an independent leader retains the existing single-concept fallback instead of unused duplicate columns");
}
assert.ok(full.includes('<span class="stock-tag">唯一甲</span>') && full.includes('<span class="stock-tag">唯一乙</span>'),
  "original custom and source labels remain on stock cards");
assert.ok(full.includes('<strong>6</strong> 只股票'), "extra presentations never inflate the underlying stock total");

const first = context.renderIndustryColumns(rows.filter(row => row.boards === 1), counts);
assert.deepEqual(headers(first), columns.filter(label => label !== "唯高甲"));
const five = context.renderIndustryColumns(rows.filter(row => row.boards === 5), counts);
assert.deepEqual(headers(five), ["主线"], "a shared daily tag remains a regular sector when the board filter shows only one of its stocks");
assert.equal(occurrences(first, "000001"), 0);
assert.equal(occurrences(first, "000006"), 0);
assert.equal(JSON.stringify(rows), before);
assert.equal(JSON.stringify(counts), countsBefore);

const sameMembers = [stock("000010", 1, ["共同", "私有甲"]), stock("000011", 1, ["共同", "私有乙"])];
assert.deepEqual(headers(context.renderIndustryColumns(sameMembers)), ["共同"],
  "shared first-board membership suppresses both stocks' private extra columns");
const sameHeightPeers = [stock("000020", 5, ["私有先", "同高共享"]), stock("000021", 5, ["同高共享"])];
assert.ok(!headers(context.renderIndustryColumns(sameHeightPeers)).includes("独苗"),
  "classification checks all original labels before higher-board display rules reduce them to one fallback");
const privateOnly = context.renderIndustryColumns([stock("600980", 1, ["3D打印", "稀土永磁"])]);
assert.deepEqual(headers(privateOnly), ["独苗"], "a one-stock cohort now uses solitary instead of a merged private-label column");
assert.equal(occurrences(privateOnly, "600980"), 1);
for (const boards of [2, 3, 5]) {
  const consecutive = context.renderIndustryColumns([stock("600261", boards, ["照明"])]);
  assert.deepEqual(headers(consecutive), ["照明"], `${boards}-board singleton keeps its own concept even without any leaders or followers`);
  assert.equal(occurrences(consecutive, "600261"), 1);
}
const untaggedRows = [stock("000030", 2, []), stock("000031", 3, []), stock("000032", 2, [])];
context.state.meta.capabilities = {manage_tags: true};
const untagged = context.renderIndustryColumns(untaggedRows);
assert.deepEqual(headers(untagged), ["独苗", "独苗"], "each board height uses a single solitary module");
for (const {code, boards} of untaggedRows) {
  assert.equal(occurrences(untagged, code), 1);
  assert.equal(occurrences(cell(untagged, boards, "独苗"), code), 1, "untagged stocks stay at their own board height");
}
assert.ok(!untagged.includes('data-add-sector-tag='), "solitary remains an automatic grouping");
assert.deepEqual(headers(context.renderIndustryColumns([stock("000012", 1, [])])), ["独苗"], "the old unclassified category is renamed");
const newlyShared = [stock("600980", 1, ["3D打印", "稀土永磁"]), stock("600981", 1, ["3D打印"])];
const regrouped = headers(context.renderIndustryColumns(newlyShared));
assert.deepEqual(regrouped, ["3D打印"],
  "a newly shared tag moves the stock out of solitary without creating its still-private extra column");

context.state.meta.tag_order = ['金融', 'AI应用', 'AI智能体', '数字货币', '银行'];
context.state.meta.tag_hierarchy = [{name: '金融', parent: ''}, {name: '数字货币', parent: '金融'}, {name: '银行', parent: '金融'}];
const chutian = {...stock('003040', 1, ['数字货币', 'AI智能体', 'AI应用']), name: '楚天龙'};
const chutianRows = [chutian, stock('002197', 2, ['数字货币', 'AI应用']), stock('600567', 1, ['银行'])];
const chutianCounts = context.industryTagBoardCounts(chutianRows), chutianBefore = JSON.stringify(chutianRows);
const fullChutian = context.renderIndustryColumns(chutianRows, chutianCounts);
assert.ok(!headers(fullChutian).includes('AI智能体'));
assert.equal(occurrences(fullChutian, '003040'), 2, 'both genuinely shared sectors retain the first-board stock');
assert.ok(fullChutian.includes('<span class="stock-tag">AI智能体</span>'), 'the private original tag stays on its stock card');
const firstChutian = context.renderIndustryColumns(chutianRows.filter(row => row.boards === 1), chutianCounts);
assert.equal(occurrences(firstChutian, '003040'), 2, 'filtering out the leader cannot turn a genuine daily sector into a private tag');
assert.ok(!headers(firstChutian).includes('AI智能体'));
const privateParent = [stock('000041', 1, ['银行', '共同']), stock('000042', 1, ['共同'])];
assert.deepEqual(headers(context.renderIndustryColumns(privateParent)), ['共同'], 'a private parent sector also cannot bypass first-board deduplication');
assert.equal(JSON.stringify(chutianRows), chutianBefore, 'deduplication never rewrites original stock tags or facts');

context.state.meta.tag_order = ["消费", "油气", "影视传媒"];
context.state.meta.tag_hierarchy = [
  {name: "家电", parent: "消费"}, {name: "白酒", parent: "消费"}, {name: "石油化工", parent: "油气"},
];
const singleTags = [stock("002543", 1, ["家电"]), stock("002221", 1, ["石油化工"]), stock("603103", 1, ["影视传媒"])];
const solitary = context.renderIndustryColumns(singleTags);
assert.deepEqual(headers(solitary), ["独苗"], "only members of parent and standalone sectors share the solitary column");
for (const row of singleTags) {
  assert.equal(occurrences(solitary, row.code), 1);
  assert.ok(solitary.includes(`<span class="stock-tag">${row.tags[0]}</span>`), "the original tag stays on the card");
}
const appliance = singleTags[0];
const withLeader = context.industryTagBoardCounts([appliance, stock("000051", 2, ["白酒"])]);
assert.deepEqual(headers(context.renderIndustryColumns([appliance], withLeader)), ["消费"],
  "a hidden higher board in another child tag still counts towards the whole parent");
assert.deepEqual(headers(context.renderIndustryColumns([{...appliance, tags: ["消费"]}])), ["独苗"]);
assert.deepEqual(headers(context.renderIndustryColumns([{...appliance, tags: ["家电", "白酒"]}])), ["独苗"],
  "two child tags under one parent still count as a single stock");
const multi = stock("000052", 1, ["家电", "石油化工"]);
assert.deepEqual(headers(context.renderIndustryColumns([multi])), ["独苗"],
  "a first board that is alone in every parent belongs in solitary");
const multiDaily = context.industryTagBoardCounts([multi, stock("000053", 2, ["白酒"])]);
assert.deepEqual(headers(context.renderIndustryColumns([multi], multiDaily)), ["消费"],
  "one shared parent excludes the stock from solitary even when the peer is hidden");
assert.deepEqual(headers(context.renderIndustryColumns([{...multi, limit_down: true}])), ["消费 / 油气"],
  "limit-down parent cohorts retain the existing merge rule");
assert.deepEqual(headers(context.renderIndustryColumns([{...appliance, boards: 2}])), ["消费"]);
assert.deepEqual(headers(context.renderIndustryColumns([{...appliance, limit_down: true}])), ["消费"]);
context.state.grouping = "region";
assert.deepEqual(headers(context.renderIndustryColumns(rows)), ["北京"], "the province contains all board heights outside the solitary-tag rules");
console.log("Solitary industry category: complete-stock tag union, any-shared-tag exclusion, pre-display classification, full-day filters, final placement and regrouping: passed.");

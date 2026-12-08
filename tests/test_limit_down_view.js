const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: "", classList: {toggle() {}},
    setAttribute(name, value) { this[name] = value; },
    querySelector() { return null; },
  });
  return elements.get(id);
}
const state = {tab: "date", grouping: "industry", excludeST: false};
const pending = [];
const context = vm.createContext({
  state, $: element, URLSearchParams,
  window: {scrollY: 321, scrollTo({top}) { this.scrollY = top; }},
  document: {querySelectorAll: () => []},
  request: path => new Promise((resolve, reject) => pending.push({path, resolve, reject})),
  loadingHTML: () => "正在加载",
  emptyHTML: (title, description) => `${title} · ${description}`,
  renderDateStatus() {}, updateIndustryNavigation() {}, canManageTags: () => false,
});
function load(start, end) {
  vm.runInContext(source.slice(source.indexOf(start), source.indexOf(end)), context);
}
load("function escapeHTML", "function debounce");
load("function applySavedTierNote", "function renderHistoricalSimilarity");
load("function getDateQuery()", "async function loadDate(");
load("function currentDateDown()", "function updateIndustryNavigation()");
load("function stockTags(", "function renderTagEditor(");

const area = element("date-table-area"), count = element("date-limit-down-count");
const first = "2026-11-26", next = "2026-11-27";
const missing = {data_status: "missing", stats: {total: null}, rows: [], coverage_note: "来源暂无该日资料。"};
const groups = {data_status: "ok", stats: {total: 3}, rows: [
  {boards: 1, code: "600001", name: "一号", initials: "YH", limit_down: true, first_time: "09:31:02", last_time: "14:58:01"},
  {boards: 2, code: "600002", name: "二号", initials: "EH", limit_down: true, first_time: null, last_time: "14:52:03"},
  {boards: null, code: "600003", name: "三号", initials: "SH", limit_down: true, first_time: null, last_time: null},
]};
const query = () => String(context.getDateQuery());
element("trade-date").value = first;

(async () => {
  area.innerHTML = "现有涨停列表";
  const firstLoad = context.loadDateDown(query());
  assert.equal(area.innerHTML, "现有涨停列表", "跌停请求不得改写默认涨停面板");
  assert.equal(count.textContent, "—");
  state.dateDetail = "down";
  context.renderDateDetails();
  assert.equal(area["aria-busy"], "true");
  pending.shift().resolve(groups);
  await firstLoad;
  assert.equal(count.textContent, "3");
  assert.equal(area["aria-busy"], "false");
  assert.match(area.innerHTML, /2 板[\s\S]*首板[\s\S]*板数待核实/);
  assert.doesNotMatch(area.innerHTML, />0 板</);
  const expectedTimes = {
    "600001": '<time class="stock-first-time" datetime="09:31:02" title="首次跌停时间：09:31:02">09:31:02</time>',
    "600002": '<time class="stock-first-time" datetime="14:52:03" title="最后跌停时间：14:52:03">末封 14:52:03</time>',
    "600003": '<time class="stock-first-time" title="首次跌停时间暂缺">—</time>',
  };
  for (const grouping of ["industry", "region", "pinyin", "code"]) {
    state.grouping = grouping;
    context.renderDateDetails();
    const cardTops = [...area.innerHTML.matchAll(/data-card-code="(\d+)"><div class="industry-stock-top">(.*?)<\/div>/g)];
    assert.deepEqual(new Set(cardTops.map(([, code]) => code)), new Set(Object.keys(expectedTimes)), grouping);
    for (const [, code, top] of cardTops) assert.ok(top.endsWith(expectedTimes[code]), `${grouping} ${code}`);
  }
  state.grouping = "industry";
  const up = {...groups.rows[1], limit_down: false};
  assert.match(context.renderStockCard(up), /title="首次涨停时间暂缺">—<\/time>/);
  assert.doesNotMatch(context.renderStockCard(up, {showFirstTime: false}), /stock-first-time/);

  const refresh = context.loadDateDown(query(), true);
  pending.shift().reject(new Error("source offline"));
  await refresh;
  assert.equal(count.textContent, "3");
  assert.match(element("date-coverage-note").textContent, /保留上次记录/);

  const oldFilters = context.loadDateDown(query(), true);
  const oldResponse = pending.shift();
  state.excludeST = true;
  const newFilters = context.loadDateDown(query());
  const newResponse = pending.shift();
  assert.match(newResponse.path, /exclude_st=1/);
  assert.equal(area["aria-busy"], "true");
  assert.match(area.innerHTML, /二号/, "筛选时保留原有跌停列表的高度");
  context.renderDateDetails();
  assert.match(area.innerHTML, /二号/, "较快返回的涨停数据不能折叠正在更新的跌停页签");
  newResponse.resolve({data_status: "ok", stats: {total: 0}, rows: []});
  await newFilters;
  assert.equal(context.window.scrollY, 321);
  oldResponse.resolve(groups);
  await oldFilters;
  assert.equal(count.textContent, "0");
  assert.match(area.innerHTML, /没有符合条件的跌停记录/);

  element("trade-date").value = next;
  const newDate = context.loadDateDown(query());
  pending.shift().resolve(missing);
  await newDate;
  assert.equal(count.textContent, "—");
  assert.match(area.innerHTML, /暂无可用跌停数据/);

  state.excludeST = false;
  const limited = context.loadDateDown(query());
  pending.shift().resolve({data_status: "provisional", source_excludes_st: true, stats: {total: 0}, rows: []});
  await limited;
  assert.equal(element("date-limit-down-caption").textContent, "盘中仅统计非 ST");
  const market = context.loadDateDown(query(), true);
  pending.shift().resolve({data_status: "provisional", source_excludes_st: true, market_count: 2, stats: {total: 0}, rows: []});
  await market;
  assert.equal(count.textContent, "2");
  assert.equal(element("date-result-count-down").textContent, "0", "the tab counts its covered detail rows, independently of the market total");
  assert.equal(element("date-limit-down-caption").textContent, "当前筛选结果");

  state.excludeSTAR = true;
  const withoutStar = context.loadDateDown(query());
  const filteredResponse = pending.shift();
  assert.match(filteredResponse.path, /exclude_star=1/);
  filteredResponse.resolve({data_status: "provisional", market_count: 2, stats: {total: 0}, rows: []});
  await withoutStar;
  assert.equal(count.textContent, "0", "a board filter uses the filtered count instead of the whole-market total");
  state.excludeSTAR = false;

  state.dateDetail = "up";
  context.renderDateDetails({rows: [{boards: 1, code: "600004", name: "涨停样本"}]});
  assert.match(area.innerHTML, /涨停样本/);
  assert.equal(element("date-result-count-up").textContent, "1");
  assert.equal(element("date-result-count-down").textContent, "0", "switching to 涨停 leaves the 跌停 badge on its own value");
  const background = context.loadDateDown(query(), true);
  pending.shift().resolve(groups);
  await background;
  assert.equal(element("date-result-count-down").textContent, "3", "the inactive tab still receives its own count");
  assert.equal(element("date-result-count-up").textContent, "1");
  assert.match(area.innerHTML, /涨停样本/);

  const shared = {date: next, initials: "XZ", registered_province: "浙江省", tags: ["芯片"]};
  const trading = {...shared, code: "600123", name: "当日涨停样本", boards: 5, first_time: "10:15:00"};
  const held = {...shared, code: "000123", name: "停牌样本", boards: 5, suspended: true,
    first_time: "09:25:00", board_date: first, resume_date: "2026-11-30"};
  const heldAlone = {...shared, code: "000321", name: "独立梯队停牌样本", boards: 3, suspended: true,
    board_date: first, resume_date: null};
  const upData = {date: next, rows: [trading], suspended_rows: [held, heldAlone], stats: {total: 1},
    tag_board_counts: context.industryTagBoardCounts([trading])};
  const original = JSON.stringify(upData);
  state.meta = {latest_date: next, tag_hierarchy: [{name: "封装", parent: "芯片"}]};
  state.dateData = upData;
  state.dateQuery = query();

  for (const [grouping, label] of [["industry", "芯片"], ["region", "浙江"], ["pinyin", "XZ"], ["code", "0123"]]) {
    state.grouping = grouping;
    state.dateDetail = "up";
    context.renderDateDetails();
    assert.equal(element("date-result-count-up").textContent, "1", grouping);
    const html = area.innerHTML;
    assert.doesNotMatch(html, /class="suspended-leaders"|aria-label="停牌保留高度"/, grouping);
    assert.match(html, /<strong>1<\/strong> 只涨停 · <strong>2<\/strong> 只停牌/, grouping);
    const tiers = new Map([...html.matchAll(/data-board-height="(\d+)"([\s\S]*?)(?=<section class="board-height-section"|$)/g)]
      .map(([, height, content]) => [height, content]));
    assert.deepEqual([...tiers.keys()], ["5", "3"], grouping);
    const mixed = tiers.get("5"), heldTier = tiers.get("3");
    assert.match(mixed, /aria-label="5 板，1 只涨停 · 1 只停牌"/, grouping);
    assert.match(mixed, /<h4>5 板<\/h4><span><strong>1<\/strong> 只涨停 · <strong>1<\/strong> 只停牌<\/span>/, grouping);
    assert.match(heldTier, /<h4>3 板<\/h4><span><strong>0<\/strong> 只涨停 · <strong>1<\/strong> 只停牌<\/span>/, grouping);
    const cell = mixed.split(`data-group-label="${label}"`)[1]?.split('<section class="matrix-cell')[0];
    assert.ok(cell?.includes('data-card-code="600123"') && cell.includes('data-card-code="000123"'),
      `${grouping} regular and suspended stocks share their original group and board height`);
    assert.doesNotMatch(mixed, /data-card-code="000321"/, grouping);
    assert.match(heldTier, /data-card-code="000321"/, grouping);
    assert.doesNotMatch(heldTier, /data-card-code="(?:600123|000123)"/, grouping);
    assert.match(cell, /停牌前 5 板/, grouping);
    assert.match(cell, /末次涨停<\/dt><dd><time datetime="2026-11-26"/, grouping);
    assert.match(cell, /预计复牌<\/dt><dd><time datetime="2026-11-30"/, grouping);
    assert.match(heldTier, /预计复牌<\/dt><dd>待公告<\/dd>/, grouping);
    assert.doesNotMatch(html, /09:25:00/, "the last active day's limit-up time is not today's seal time");
    if (grouping === "industry") {
      assert.match(cell, /上午 1 只，下午 0 只/);
      assert.match(cell, />上 <strong>1<\/strong> 下 <strong>0<\/strong> · 停牌 <strong>1<\/strong><\/span>/);
      assert.match(heldTier, />上 <strong>0<\/strong> 下 <strong>0<\/strong> · 停牌 <strong>1<\/strong><\/span>/);
      assert.doesNotMatch(cell, /未知 <strong>1|上午 2 只|时间暂缺 1 只/);
      assert.match(cell, /data-industry-sort=/);
      let sorted = cell;
      const matrixCell = {
        querySelectorAll(selector) {
          return selector === "[data-card-code]" ? [...sorted.matchAll(/data-card-code="(\d+)"/g)]
            .map(([, cardCode]) => ({dataset: {cardCode}})) : [];
        },
        querySelector() { return {insertAdjacentHTML(position, value) { sorted = value; }}; },
      };
      const sortButton = {dataset: {industrySort: JSON.stringify([5, "芯片"])}, closest: () => matrixCell,
        setAttribute(name, value) { this[name] = value; }};
      for (const pressed of ["true", "false"]) {
        context.toggleIndustryCellSort(sortButton);
        assert.equal(sortButton["aria-pressed"], pressed);
        assert.deepEqual(new Set([...sorted.matchAll(/data-card-code="(\d+)"/g)].map(match => match[1])),
          new Set(["600123", "000123"]), "the same-height trading and retained cards survive both sort modes");
        assert.match(sorted, /停牌前 5 板/);
      }
    }
    state.dateDetail = "down";
    context.renderDateDetails();
    assert.match(area.innerHTML, /data-card-code="600001"/, grouping);
    assert.doesNotMatch(area.innerHTML, /suspension-card-note|data-card-code="(?:000123|000321|600123)"/, grouping);
    assert.equal(element("date-result-count-down").textContent, "3");
  }
  assert.equal(JSON.stringify(upData), original, "switching tabs and groups cannot rewrite the day's pool");
  state.dateDetail = "up";
  context.renderDateDetails({...upData, rows: [], suspended_rows: [heldAlone], stats: {total: 0}, tag_board_counts: {}});
  assert.equal(element("date-result-count-up").textContent, "0");
  assert.match(area.innerHTML, /data-board-height="3"[\s\S]*data-card-code="000321"/);
  assert.doesNotMatch(area.innerHTML, /没有符合条件的涨停记录/);
})().catch(error => { console.error(error); process.exitCode = 1; });

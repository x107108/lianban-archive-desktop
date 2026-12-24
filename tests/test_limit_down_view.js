const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: "", hidden: false, classList: {toggle() {}},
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
load("function renderRoundPeer(", "function renderStockCycles(");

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
    const cardTops = [...area.innerHTML.matchAll(/data-card-code="(\d+)"[^>]*><div class="industry-stock-top">(.*?)<\/div>/g)];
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
  const fallback = context.loadDateDown(query(), true);
  pending.shift().resolve({data_status: "partial", source_excludes_st: true, market_count: 2,
    stats: {total: 1}, coverage_note: "备用来源：通达信。明细仅含非 ST。",
    rows: [groups.rows[2]]});
  await fallback;
  assert.equal(count.textContent, "1");
  assert.equal(element("date-limit-down-caption").textContent, "备用明细仅含非 ST");
  assert.match(element("date-coverage-note").textContent, /备用来源：通达信/);
  assert.match(area.innerHTML, /板数待核实[\s\S]*三号/);
  const refreshFallback = context.loadDateDown(query(), true);
  pending.shift().resolve({data_status: "ok", stats: {total: 0}, rows: []});
  await refreshFallback;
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
    let cell, heldTier;
    if (grouping !== "industry") {
      assert.doesNotMatch(html, /data-board-height|matrix-above-hints/);
      cell = html.split(`data-group-label="${label}"`)[1].split('<section class="matrix-cell')[0];
      heldTier = cell;
      assert.deepEqual([...cell.matchAll(/data-card-code="(\d+)"/g)].map(([, code]) => code), ["600123", "000123", "000321"],
        "regular and suspended stocks at different heights share their group");
    } else {
      const tiers = new Map([...html.matchAll(/data-board-height="(\d+)"([\s\S]*?)(?=<section class="board-height-section"|$)/g)]
        .map(([, height, content]) => [height, content]));
      assert.deepEqual([...tiers.keys()], ["5", "3"], grouping);
      const mixed = tiers.get("5");
      heldTier = tiers.get("3");
      assert.match(mixed, /aria-label="5 板，1 只涨停 · 1 只停牌"/, grouping);
      assert.match(mixed, /<h4>5 板<\/h4><span><strong>1<\/strong> 只涨停 · <strong>1<\/strong> 只停牌<\/span>/, grouping);
      assert.match(heldTier, /<h4>3 板<\/h4><span><strong>0<\/strong> 只涨停 · <strong>1<\/strong> 只停牌<\/span>/, grouping);
      cell = mixed.split(`data-group-label="${label}"`)[1]?.split('<section class="matrix-cell')[0];
      assert.ok(cell?.includes('data-card-code="600123"') && cell.includes('data-card-code="000123"'),
        `${grouping} regular and suspended stocks share their original group and board height`);
      assert.doesNotMatch(mixed, /data-card-code="000321"/, grouping);
      assert.match(heldTier, /data-card-code="000321"/, grouping);
      assert.doesNotMatch(heldTier, /data-card-code="(?:600123|000123)"/, grouping);
    }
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
      for (const pressed of ["false", "true"]) {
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
  assert.match(area.innerHTML, /data-group-label="未匹配"[\s\S]*data-card-code="000321"[\s\S]*class="stock-board-badge"[^>]*>3板/);
  assert.doesNotMatch(area.innerHTML, /没有符合条件的涨停记录/);

  state.dateDetail = "broken";
  state.grouping = "industry";
  let clock = 100000;
  context.Date = {now: () => clock};
  const brokenCount = element("date-result-count-broken"), note = element("date-coverage-note");
  const cached = {date: next, stats: {total: 1}, provisional: true, fetched_at: `${next}T10:15:23`,
    stale: true, needs_collection: true, rows: [{...trading, boards: 0, broken: true, name: "缓存炸板股"}]};
  const unavailable = {...missing, needs_collection: true, coverage_note: "来源暂未更新。"};
  const opening = context.loadDateBroken(query());
  pending.shift().resolve(cached);
  await new Promise(setImmediate);
  const collect = pending.shift();
  assert.match(collect.path, /&refresh=1$/);
  assert.equal(area["aria-busy"], "false");
  assert.equal(brokenCount.textContent, "1");
  assert.match(area.innerHTML, /缓存炸板股/, "补采未完成时先显示缓存名单");
  assert.match(note.textContent, /获取于 10:15:23.*保留上次记录/);
  collect.resolve(unavailable);
  await opening;
  assert.equal(brokenCount.textContent, "1");
  assert.match(area.innerHTML, /缓存炸板股/);
  assert.match(note.textContent, /保留上次记录.*来源暂未更新/);

  load("async function refreshMeta()", "function updateDateNavigation()");
  Object.assign(context, {renderMeta() {}, loadSiteLinks() {}, updateDateNavigation() {}});
  state.meta = {...state.meta, query_dates: [next], live: {today: next}, capabilities: {limit_broken: true}};
  const poll = () => {
    const reading = context.refreshMeta();
    pending.shift().resolve(state.meta);
    return reading;
  };
  clock += 59999;
  await poll();
  assert.equal(pending.length, 0, "频繁的盘中状态轮询不能跳过失败后的重试间隔");
  const retry = context.loadDateBroken(query(), true);
  pending.shift().resolve(unavailable);
  await new Promise(setImmediate);
  context.renderDateDetails();
  assert.match(area.innerHTML, /缓存炸板股/, "本地查询暂缺时，其他刷新也不能清空名单");
  pending.shift().reject(new Error("source offline"));
  await retry;
  assert.equal(brokenCount.textContent, "1");
  assert.match(note.textContent, /获取于 10:15:23.*保留上次记录.*暂时无法读取/);

  clock += 60000;
  await poll();
  pending.shift().resolve(cached);
  await new Promise(setImmediate);
  const recover = pending.shift();
  assert.match(recover.path, /&refresh=1$/, "重试间隔到期后继续补采");
  recover.resolve({...cached, stale: false, needs_collection: false, data_status: "partial",
    fetched_at: `${next}T10:17:23`, coverage_note: "备用名单。", rows: [{...cached.rows[0], name: "备用炸板股"}]});
  await new Promise(setImmediate);
  assert.match(area.innerHTML, /备用炸板股/);
  assert.match(note.textContent, /获取于 10:17:23.*备用名单/);
  assert.doesNotMatch(note.textContent, /保留上次记录/);

  const oldRead = context.loadDateBroken(query(), true);
  const oldList = pending.shift();
  state.excludeSTAR = true;
  const filtered = context.loadDateBroken(query());
  assert.equal(brokenCount.textContent, "—");
  assert.doesNotMatch(area.innerHTML, /缓存炸板股/);
  pending.shift().resolve({...cached, stats: {total: 0}, rows: []});
  await new Promise(setImmediate);
  assert.equal(brokenCount.textContent, "0");
  assert.match(area.innerHTML, /没有符合条件的炸板记录/);
  pending.shift().resolve(unavailable);
  await filtered;
  oldList.resolve(cached);
  await oldRead;
  assert.equal(brokenCount.textContent, "0", "零条也是有效结果，空缺和旧筛选响应不能覆盖它");
  element("trade-date").value = first;
  const otherDay = context.loadDateBroken(query());
  pending.shift().resolve(missing);
  await otherDay;
  assert.equal(brokenCount.textContent, "—");
  assert.match(area.innerHTML, /暂无可用炸板数据/);

  state.dateDetail = "up";
  state.dateDetailMode = "compact";
  state.meta = {...state.meta, latest_date: next};
  state.latestLimitUps = new Map([[trading.code, trading.boards]]);
  const firstBoard = {...trading, code: "600124", name: "首板样本", boards: 1, industry: "汽车"};
  const compact = {...upData, rows: [firstBoard, trading], suspended_rows: []};
  context.renderDateDetails(compact);
  assert.equal(element("date-grouping-switch").hidden, false);
  assert.equal(element("industry-layout-switch").hidden, true);
  assert.match(area.innerHTML, /class="round-opponents date-compact-board".*当日涨停 2 只 · 2 个梯队/);
  assert.deepEqual([...area.innerHTML.matchAll(/data-boards="(\d+)"/g)].map(match => match[1]), ["5", "1"]);
  assert.match(area.innerHTML, /round-cohort-grid[\s\S]*round-peer-heading[\s\S]*<small>600123<\/small>/);
  assert.doesNotMatch(area.innerHTML, /industry-board|stock-note-button|stock-tag|round-peer-profile|latest-limit-up|芯片/);
  assert.match(area.innerHTML, /date-compact-industry[^>]*>汽车<\/span>/);
  assert.match(area.innerHTML, /行业待补充/);
  assert.equal(pending.length, 0, "简约模式直接使用行情里的行业字段");

  state.shareholderAlertTypes = new Map([[firstBoard.code, ["个人"]]]);
  context.shareholderTypeBlocked = type => type === "基金";
  context.renderDateDetails(compact);
  assert.match(area.innerHTML, /shareholder-icon has-shareholder-alert" data-shareholder-code="600124"/);
  state.shareholderAlertTypes.set(firstBoard.code, ["基金"]);
  context.renderDateDetails(compact);
  assert.doesNotMatch(area.innerHTML, /has-shareholder-alert/);
  const blocked = {...firstBoard, blacklisted: true};
  const sample = {...compact, stats: {total: 2}, rows: [blocked, trading]};
  for (const tab of ["up", "broken", "down"]) {
    state.dateDetail = tab;
    if (tab !== "up") state[tab === "down" ? "dateDown" : "dateBroken"] = {query: query(), data: sample};
    context.renderDateDetails(sample);
    const cards = area.innerHTML.match(/<div[^>]*data-card-code[^>]*>[\s\S]*?<\/div>/g);
    assert.equal(cards.length, 2);
    assert.match(cards[0], /data-stock-code=.*?<\/button><button type="button" class="shareholder-icon/);
    assert.equal((area.innerHTML.match(/data-shareholder-code=/g) || []).length, 2);
    for (const grouping of ["region", "code", "pinyin"]) {
      state.grouping = grouping;
      context.renderDateDetails(sample);
      assert.match(area.innerHTML, /date-compact-groups/);
      assert.match(area.innerHTML, /data-group-label=/);
      assert.match(area.innerHTML, /data-shareholder-code="600124"/);
      assert.match(area.innerHTML, /data-shareholder-code="600123"/);
      assert.doesNotMatch(area.innerHTML, /matrix-tier-stocks/);
    }
    state.grouping = "industry";
    assert.match(cards.find(card => card.includes(blocked.code)), /blacklisted-stock[\s\S]*汽车.*stock-blacklist-badge">黑名单</);
    assert.doesNotMatch(cards.find(card => card.includes(trading.code)), /blacklisted-stock|黑名单/);
  }
  state.dateDetail = "up";
  context.renderDateDetails(compact);
  assert.doesNotMatch(area.innerHTML, /blacklisted-stock|黑名单/, "移出黑名单后恢复普通卡片");
  assert.match(context.renderRoundPeer(blocked), /blacklisted-stock/, "历史竞争卡片保留黑名单标记");
  assert.match(context.renderRoundPeer({...trading, blacklisted:true}), /latest-limit-up blacklisted-stock[\s\S]*>黑名单</);

  const timed = {...compact, rows: [
    firstBoard, trading, {...firstBoard, code: "000001", first_time: null},
    {...trading, code: "600999", first_time: "09:25:01", last_time: "14:50:00"},
    {...firstBoard, code: "600300", first_time: "09:30:00"},
    {...firstBoard, code: "600200", first_time: "09:30:00"},
  ], suspended_rows: [held]};
  for (const date of [next, first]) {
    context.renderDateDetails({...timed, date});
    assert.deepEqual([...area.innerHTML.matchAll(/data-card-code="(\d+)"/g)].map(match => match[1]),
      ["600999", "600123", "000123", "600200", "600300", "600124", "000001"],
      "简约模式逐梯队按首次涨停时间排序，同秒按代码，停牌和缺失时间排在各自梯队末尾");
    assert.equal(area.innerHTML.includes("latest-limit-up"), date === first, "历史高亮保留且不改变时间顺序");
  }

  const jinYuan = {...blocked, code: "000546", name: "金圆股份", first_time: "10:50:48"};
  const xinZhu = {...firstBoard, code: "002480", name: "新筑股份", first_time: "11:17:45"};
  const october = {...compact, date: "2026-10-09", rows: [xinZhu, jinYuan], suspended_rows: [held]};
  state.meta.latest_date = "2026-12-15";
  state.latestLimitUps = new Map([[xinZhu.code, 1]]);
  state.meta.live = {date: "2026-12-16"};
  state.liveLimitUps = new Map([[jinYuan.code, 1], [held.code, 1]]);
  for (const date of [october.date, state.meta.latest_date]) {
    context.renderDateDetails({...october, date});
    const marked = [...area.innerHTML.matchAll(/class="round-peer latest-limit-up[^"]*"[^>]*data-card-code="(\d+)"/g)];
    assert.deepEqual(marked.map(match => match[1]), ["000546"], "历史简约卡片按今日盘中名单高亮，排除停牌和昨日独有股票");
    assert.match(area.innerHTML, /latest-limit-up blacklisted-stock"[^>]*data-card-code="000546"[^>]*>[\s\S]*?黑名单/);
    assert.match(area.innerHTML, /2026\.12\.16 涨停（暂定）股票高亮/);
    assert.equal((area.innerHTML.match(/data-highlight-latest="compact"/g) || []).length, 2);
    assert.doesNotMatch(area.innerHTML, /latest-limit-badge/);
  }
  context.renderDateDetails({...october, date: state.meta.live.date, provisional: true});
  assert.doesNotMatch(area.innerHTML, /latest-limit-up|latest-priority-note|data-highlight-latest/);

  const classes = new Set(["active"]);
  const card = {dataset: {cardCode: jinYuan.code, highlightLatest: "compact"},
    classList: {toggle(name, active) { active ? classes.add(name) : classes.delete(name); }}};
  const priorityNote = {};
  const container = {querySelectorAll: () => [card], querySelector: () => priorityNote};
  context.updateStockCardHighlights(container, october.date);
  assert.ok(classes.has("latest-limit-up"));
  state.liveLimitUps.clear();
  context.updateStockCardHighlights(container, october.date);
  assert.deepEqual([...classes], ["active"], "盘中池变化时只更新高亮，保留其余状态");
  assert.equal(priorityNote.innerHTML, "");
  context.renderDateDetails(october);
  assert.doesNotMatch(area.innerHTML, /latest-limit-up|latest-priority-note/, "盘中池为空时不回退到昨日名单");
  state.dateDetailMode = "detailed";
  context.renderDateDetails(compact);
  assert.equal(element("date-grouping-switch").hidden, false);
  assert.equal(element("industry-layout-switch").hidden, false);
  assert.match(area.innerHTML, /industry-board/);
})().catch(error => { console.error(error); process.exitCode = 1; });

const assert = require("node:assert/strict");
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
assert.deepEqual([...html.matchAll(/data-leader-key="([^"]+)"/g)].map(match => match[1]), ["morning", "afternoon", "micro"]);
assert.match(html, /全部 A 股 · 14:59—15:00/);
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {
    markup: "", writes: 0, nextElementSibling: null, listeners: {},
    get innerHTML() { return this.markup; },
    set innerHTML(value) { this.markup = value; this.writes++; },
    after(note) { this.nextElementSibling = note; note.remove = () => { this.nextElementSibling = null; }; },
    addEventListener(type, callback) { this.listeners[type] = callback; },
  });
  return elements.get(id);
};
let selected, editing;
const context = vm.createContext({$: element, state: {meta: {latest_date: "2026-11-27", capabilities: {edit_tags: true}}}, chooseStock(stock) { selected = stock.code; }, openStockEditor(code) { editing = code; },
  document: {createElement() { return {textContent: "", className: ""}; }}});
const load = (from, to) => {
  const start = source.indexOf(from);
  assert.ok(start >= 0);
  vm.runInContext(source.slice(start, source.indexOf(to, start)), context);
};
load("function escapeHTML", "function debounce");
load("function stockTags", "function renderTagEditor");
load("function updateDateOverviewMarkup", "function renderDate(data)");
load('$("date-highlights").addEventListener', '$("date-table-area").addEventListener');
const rows = [{code: "000001", name: '<样本"股票>', date: "2026-11-27", first_time: "09:31:00", total_market_cap: 2_000_000_000, free_float_market_cap: 1_230_000_000, free_float_date: "2026-11-27", tags: ['金融', '<自定义"标签>'], closing_speed_pct: 3.14159,
  blacklisted: true, has_convertible_bond: true, initials: "YBGP", registered_province: "安徽省", note: '备注 <纯文本>'}];
const data = {data_status: "ok", daily_leaders: {
  morning: {rows, missing: 0}, afternoon: {rows: [], missing: 0}, micro: {rows, missing: 2},
  tail: {rows, status: "partial", missing: 2, covered: 4, total: 6},
}};
context.renderDateLeaders(data);
assert.ok(element("morning-leaders").innerHTML.includes("&lt;样本&quot;股票&gt;"));
assert.ok(element("morning-leaders").innerHTML.includes('data-stock-code="000001"'));
assert.ok(element("morning-leaders").innerHTML.includes("09:31:00"));
assert.ok(element("micro-leaders").innerHTML.includes("12.30 亿"));
assert.match(element("micro-leaders").innerHTML, /20\.00<\/span> \/ <span title="自由流通市值 · 股本日期 2026-11-27">12\.30 亿/);
assert.equal(element("micro-leaders").innerHTML.match(/12\.30 亿/g).length, 1);
assert.ok(element("micro-leaders").innerHTML.includes("股本日期 2026-11-27"));
const microBadge = element("micro-leaders-provisional");
assert.equal(microBadge.hidden, false);
assert.equal(microBadge.textContent, "2 只资料待补齐，仅列已知排名");
assert.equal(element("micro-leaders").nextElementSibling, null);
assert.match(element("afternoon-leaders").innerHTML, /暂无符合条件的股票/);
const missingLeaders = {...data, daily_leaders: {...data.daily_leaders,
  morning: {rows, missing: 5, auction_missing: 2}, afternoon: {rows: [], missing: 3},
  consecutive: {morning: {rows: [], missing: 1, auction_missing: 1}, afternoon: {rows, missing: 1}},
}};
context.renderDateLeaders(missingLeaders, undefined, ["morning", "afternoon"]);
assert.equal(element("morning-leaders").nextElementSibling.textContent, "3 只缺首次封板时间 · 2 只缺 09:25 竞价数据，仅列已知排名");
assert.match(element("afternoon-leaders").innerHTML, /暂无可确认的排名/);
assert.equal(element("afternoon-leaders").nextElementSibling.textContent, "3 只缺首次封板时间");
context.state.dateLeaderBoards = {morning: "consecutive", afternoon: "consecutive"};
context.renderDateLeaders(missingLeaders, undefined, ["morning", "afternoon"]);
assert.match(element("morning-leaders").innerHTML, /暂无可确认的排名/);
assert.equal(element("morning-leaders").nextElementSibling.textContent, "1 只缺 09:25 竞价数据");
assert.equal(element("afternoon-leaders").nextElementSibling.textContent, "1 只缺首次封板时间，仅列已知排名");
delete context.state.dateLeaderBoards;
context.renderDateLeaders(data, undefined, ["morning", "afternoon"]);
assert.equal(element("morning-leaders").nextElementSibling, null);
assert.equal(element("afternoon-leaders").nextElementSibling, null);
for (const key of ["morning", "micro", "tail"]) {
  assert.match(element(`${key}-leaders`).innerHTML, /class="matrix-stock-details" data-stock-highlight-slot>/);
  assert.match(element(`${key}-leaders`).innerHTML, /class="stock-note-row" data-note-code="000001"/);
  assert.match(element(`${key}-leaders`).innerHTML, /20\.00<\/span> \/ <span title="自由流通市值/);
  assert.match(element(`${key}-leaders`).innerHTML, /class="stock-tag">金融/);
  assert.match(element(`${key}-leaders`).innerHTML, /&lt;自定义&quot;标签&gt;/);
  assert.doesNotMatch(element(`${key}-leaders`).innerHTML, />黑名单</);
  for (const text of ['blacklisted-stock', '>债<', 'YBGP', '>安徽<', '备注 &lt;纯文本&gt;', 'data-shareholder-code="000001"', 'data-edit-stock-tags="000001"', 'data-note-preview-code="000001"', 'stock-card-footer', 'stock-card-edit']) {
    assert.ok(element(`${key}-leaders`).innerHTML.includes(text), `${key} must preserve the shared card's ${text}`);
  }
  assert.match(element(`${key}-leaders`).innerHTML, /class="date-leader-rank">1/);
}
const tailList = element("tail-leaders");
const tailRule = element("tail-leaders-rule");
assert.equal(tailList.title, undefined, "stock names must not inherit the coverage tooltip");
assert.match(tailList.innerHTML, /<div class="industry-stock-top">.*<span class="stock-closing-rate">\+3\.14%<\/span><\/div>/);
assert.doesNotMatch(tailList.innerHTML, /14:59—15:00|stock-first-time|date-leader-detail/);
assert.match(tailRule.textContent, /14:59—15:00/);
assert.match(tailRule.title, /分时覆盖 4 \/ 6 只 · 2 只资料待补齐，仅列已知排名/);
assert.match(tailRule.title, /按 14:59 至 15:00 的涨幅/);
assert.equal(tailList.nextElementSibling, null, "tail coverage belongs in the rule tooltip");
const renderTail = tail => context.renderDateLeaders({...data, daily_leaders: {...data.daily_leaders, tail}}, undefined, ["tail"]);
for (const [excludeST, excludeGEM, label] of [
  [true, false, "隐藏 ST"], [false, true, "隐藏创业板"], [true, true, "隐藏 ST · 隐藏创业板"], [false, false, "全部 A 股"],
]) {
  Object.assign(context.state, {excludeST, excludeGEM});
  renderTail(data.daily_leaders.tail);
  assert.equal(element("tail-leaders-rule").textContent, `${label} · 14:59—15:00`);
  assert.ok(tailRule.title.startsWith(`${label} · 分时覆盖`));
}
renderTail({...data.daily_leaders.tail, scope_pending: true, needs_collection: true});
assert.match(tailList.innerHTML, /正在补齐全市场股票目录/);
assert.doesNotMatch(tailList.innerHTML, /000001|data-closing-retry/, "a legacy main-board-only cache cannot supply a full-market ranking");
assert.doesNotMatch(tailRule.title, /4 \/ 6/, "the legacy denominator is not the filtered market universe");
renderTail({...data.daily_leaders.tail, scope_pending: true, status: "error"});
assert.match(tailList.innerHTML, /全市场股票目录读取失败/);
assert.match(tailList.innerHTML, /data-closing-retry/);
renderTail({rows: [{...rows[0], first_time: null, tags: [], closing_speed_pct: 0.001}], status: "ok", missing: 0, covered: 1, total: 1});
assert.match(tailList.innerHTML, /<span class="stock-closing-rate">&lt;0\.01%<\/span>/);
assert.doesNotMatch(tailList.innerHTML, /\+0\.00%/);
assert.match(tailList.innerHTML, /<div class="stock-tags"><span class="stock-tag stock-region-tag"[^>]*>.*<\/svg>安徽<\/span>/);
assert.doesNotMatch(tailList.innerHTML, /暂无标签/);
assert.doesNotMatch(tailList.innerHTML, /首次涨停时间暂缺/);
assert.match(tailList.innerHTML, /data-stock-code="000001"/);
assert.equal(tailList.nextElementSibling, null);
context.renderDateLeaders({...data, data_status: "missing"});
assert.match(tailList.innerHTML, /\+3\.14%/, "marketwide ranking works without a limit-up archive for the selected day");
assert.match(element("morning-leaders").innerHTML, /涨停数据尚未收录/);
for (const [ranking, message, retry] of [
  [{status: "waiting", total: 1, covered: 0, missing: 0}, "当日尚未收盘，收盘后排名", false],
  [{status: "missing", total: 0, covered: 0, missing: 0, needs_collection: false}, "所选日暂无收盘分时", false],
  [{status: "missing", total: 0, covered: 0, missing: 0, needs_collection: true}, "正在获取收盘分时", false],
  [{status: "ok", total: 0, covered: 0, missing: 0}, "当前筛选下没有股票", false],
  [{status: "ok", total: 1, covered: 1, missing: 0}, "最后 1 分钟暂无上涨的股票", false],
  [{status: "partial", total: 1, covered: 1, missing: 0}, "最后 1 分钟暂无上涨的股票", false],
  [{status: "collecting", total: 2, covered: 1, missing: 1}, "正在获取收盘分时", false],
  [{status: "partial", total: 2, covered: 1, missing: 1}, "已覆盖股票最后 1 分钟暂无上涨，仍有分时待补齐", true],
  [{status: "error", total: 1, covered: 0, missing: 1}, "资料待补齐，暂无可确认的排名", true],
  [{status: "error", total: 0, covered: 0, missing: 0}, "收盘分时获取失败，暂无法排名", true],
]) {
  renderTail({...ranking, rows: []});
  assert.ok(tailList.innerHTML.includes(message), message);
  assert.equal(tailList.innerHTML.includes("data-closing-retry"), retry);
  assert.doesNotMatch(tailRule.title, /仅列已知排名/);
}
element("date-highlights").listeners.click({target: {closest(selector) { return selector === "[data-stock-code]" ? {dataset: {stockCode: "000001"}} : null; }}});
assert.equal(selected, "000001");
element("date-highlights").listeners.click({target: {closest(selector) { return selector === "[data-edit-stock-tags]" ? {dataset: {editStockTags: "000001"}} : null; }}});
assert.equal(editing, "000001");
context.renderDateLeaders({...data, provisional: true});
for (const key of ["morning", "afternoon", "micro"]) assert.equal(element(`${key}-leaders-provisional`).hidden, false);
assert.equal(element("morning-leaders").nextElementSibling, null);
assert.equal(microBadge.textContent, "盘中暂定 · 2 只资料待补齐，仅列已知排名");
assert.equal(element("micro-leaders").nextElementSibling, null);
context.renderDateLeaders({...data, provisional: true, daily_leaders: {...data.daily_leaders, micro: {rows, missing: 0}}});
assert.equal(microBadge.textContent, "盘中暂定");
context.renderDateLeaders({...data, daily_leaders: {...data.daily_leaders, micro: {rows: [{...rows[0], first_time: null}], missing: 0}}});
assert.equal(element("morning-leaders-provisional").hidden, true);
assert.equal(microBadge.hidden, true);
assert.match(element("micro-leaders").innerHTML, /首次涨停时间暂缺/);
assert.match(element("micro-leaders").innerHTML, /12.30 亿/);
context.renderDateLeaders({...data, daily_leaders: {...data.daily_leaders, micro: {rows: [{...rows[0], free_float_basis: "report", free_float_date: "2026-09-30", free_float_announced_date: "2026-10-28"}], missing: 0}}});
assert.match(element("micro-leaders").innerHTML, /12.30 亿（估算）/);
assert.match(element("micro-leaders").innerHTML, /公告 2026-10-28 · 按当时已公告财报估算/);
context.renderDateLeaders({...data, daily_leaders: {...data.daily_leaders, micro: {rows: [], missing: 2, needs_collection: true}}});
assert.match(element("micro-leaders").innerHTML, /正在自动补齐历史股本/);
context.renderDateLeaders({...data, daily_leaders: {...data.daily_leaders, micro: {rows: [], missing: 3}}});
assert.match(element("micro-leaders").innerHTML, /资料待补齐/);
assert.equal(microBadge.textContent, "3 只资料待补齐");
const boardData = {...data, daily_leaders: {...data.daily_leaders, consecutive: Object.fromEntries(
  ["morning", "afternoon", "micro"].map(key => [key, {rows: [{...rows[0], code: "000002", boards: 2, name: "样本连板"}], missing: 0}]),
)}};
Object.assign(context.state, {dateQuery: "date=2026-11-27", dateData: boardData});
context.renderDateLeaders(boardData);
const originalTail = tailList.innerHTML;
for (const key of ["morning", "afternoon", "micro"]) {
  const group = {dataset: {leaderKey: key}, querySelectorAll: () => buttons};
  const buttons = ["first", "consecutive"].map(board => ({
    dataset: {leaderBoard: board}, closest: () => group,
    setAttribute(name, value) { this[name] = value; },
  }));
  const other = key === "morning" ? "micro" : "morning";
  const before = element(`${other}-leaders`).innerHTML;
  const select = button => element("date-highlights").listeners.click({
    target: {closest(selector) {return selector === "[data-leader-board]" ? button : null;}},
  });
  select(buttons[1]);
  assert.match(element(`${key}-leaders`).innerHTML, /样本连板/);
  assert.match(element(`${key}-leaders`).innerHTML, /class="matrix-stock-details" data-stock-highlight-slot>/);
  assert.match(element(`${key}-leaders`).innerHTML, /class="date-leader-rank">1/);
  assert.match(element(`${key}-leaders`).innerHTML, /class="stock-note-row" data-note-code="000002"/);
  assert.equal(buttons[1]["aria-pressed"], "true");
  assert.equal(buttons[0]["aria-pressed"], "false");
  assert.equal(element(`${other}-leaders`).innerHTML, before, "each card switches independently");
  assert.equal(tailList.innerHTML, originalTail, "the marketwide ranking ignores board switches");
  select(buttons[0]);
  assert.doesNotMatch(element(`${key}-leaders`).innerHTML, /样本连板/);
  assert.equal(buttons[0]["aria-pressed"], "true");
}
for (const [value, message] of [[{data_status: "missing"}, "尚未收录"], [null, "获取当日涨停数据"]]) {
  context.renderDateLeaders(value);
  assert.ok(element("morning-leaders").innerHTML.includes(message));
  assert.ok(!element("morning-leaders").innerHTML.includes("000001"), "date switches do not keep stale leaders");
  assert.equal(element("micro-leaders").nextElementSibling, null);
  assert.equal(element("tail-leaders").nextElementSibling, null);
}
context.renderDateLeaders(null, "正在读取排名…");
assert.match(element("micro-leaders").innerHTML, /正在读取排名/);
const scan = {...data, daily_leaders: {...data.daily_leaders, afternoon: {rows, note: "收盘后确认"}, tail: {rows: [], status: "collecting"}}};
context.renderDateLeaders(scan);
const afternoonList = element("afternoon-leaders");
const afternoonWrites = afternoonList.writes, afternoonNote = afternoonList.nextElementSibling;
const tailWrites = tailList.writes;
context.renderDateLeaders({...scan, daily_leaders: {...scan.daily_leaders, tail: data.daily_leaders.tail}});
assert.equal(afternoonList.writes, afternoonWrites, "tail polling preserves unchanged afternoon cards");
assert.equal(afternoonList.nextElementSibling, afternoonNote, "unchanged notes retain their DOM nodes");
assert.equal(tailList.writes, tailWrites + 1, "the completed tail ranking still renders");
console.log("Daily leaders: independent board filters, dates, missing/provisional states, market values and stock navigation passed.");

// Live UI polling must preserve navigation, pending work, series and user state.
const assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const elements = new Map(), requests = [], renders = [], records = [];
function $(id) {
  if (!elements.has(id)) elements.set(id, {value: "", textContent: "", scrollTop: 125, scrollLeft: 88,
    querySelector() {return null;}, querySelectorAll() {return [];}, setAttribute() {}});
  return elements.get(id);
}
const day = "2026-10-27", previous = "2026-10-26";
let clock = 100000, active = 0, maxActive = 0, responder;
const detail = code => ({date: day, stock: {code}, points: [{time: "09:30", price: 11}], fetched_at: `${day}T10:00:00+08:00`});
class Clock extends Date { constructor(...args) { super(...(args.length ? args : [`${day}T10:00:00+08:00`])); } static now() { return clock; } }
const context = vm.createContext({$, Date: Clock, URLSearchParams,
  document: {activeElement: null}, state: {tab: "intraday", intradayDate: day, intradayGeneration: 1,
    minuteCompareCodes: ["600001", "600002", "600003", "600004", "600005"], minuteComparisons: new Map(), minuteCursorSlot: 35,
    meta: {live: {enabled: true, today: day}, capabilities: {edit_tags: true}}},
  request: async (...args) => {requests.push(args); return responder(...args);},
  renderMinuteList() {$("minute-stock-list").scrollTop = 0;},
  loadMinuteTagGroups() {}, updateMinuteDateNavigation() {}, updateMinuteTimelineControls() {}, recordMinuteData: data => records.push(data.stock.code),
  refreshMinuteComparisonChart() {renders.push(context.state.minuteCursorSlot);}, loadMinuteTimeline: async () => renders.push("timeline")
});
function load(from, to) {vm.runInContext(source.slice(source.indexOf(from), source.indexOf(to)), context);}
load("async function requestMinuteData", "function recordMinuteData");
load("async function refreshVisibleMinuteData", "function minuteDisplayPoint");
load("function minuteDisplayPoint", "function openMinuteMatchPair");
const intervalDetail = {minute_grid: "tdx_interval_end",
  auction: {points: [{time: "09:25", price: 11, volume: 200, amount: 2200}]}};
const firstInterval = {time: "09:31", open_price: 11, price: 11.01, volume: 600, amount: 6604};
assert.equal(context.minuteDisplayPoint(intervalDetail, firstInterval).volume, 400);
assert.equal(context.minuteDisplayPoint(intervalDetail, firstInterval).amount, 4404);
const differentOpen = {...firstInterval, open_price: 11.01};
assert.equal(context.minuteDisplayPoint(intervalDetail, differentOpen), differentOpen,
  "keep the actual interval when its opening price cannot verify the auction subtraction");
function normalResponder(url, channel, options) {
  if (channel === "minute-live-overview") return {date: day, rows: [], dates: [previous, day]};
  if (url === "/api/intraday/collect") return detail(JSON.parse(options.body).code);
  const code = new URL(url, "http://localhost").searchParams.get("code");
  active++; maxActive = Math.max(maxActive, active);
  return new Promise(done => setImmediate(() => {active--; done({...detail(code), needs_refresh: true});}));
}
(async () => {
  responder = normalResponder;
  await context.refreshVisibleMinuteData();
  assert.equal(records.length, 5, "all selected series update");
  assert.equal(maxActive, 3, "collection concurrency is bounded");
  assert.equal(requests.filter(([url]) => url === "/api/intraday/collect").length, 5);
  assert.equal($("minute-stock-list").scrollTop, 125);
  assert.equal(context.state.minuteCursorSlot, 35, "hovered time survives automatic refresh");
  assert.ok(renders.includes(35));
  const count = requests.length;
  clock += 59999;
  await context.refreshVisibleMinuteData();
  assert.equal(requests.length, count, "frequent status polls do not restart collection within a minute");
  clock++;
  context.state.intradayDate = previous;
  await context.refreshVisibleMinuteData();
  assert.equal(requests.length, count, "historical dates stay offline during live ticks");
  context.state.intradayDate = day;
  context.state.meta.capabilities.edit_tags = false;
  await context.refreshVisibleMinuteData();
  assert.equal(requests.filter(([url]) => url === "/api/intraday/collect").length, 5, "read-only sessions never collect");

  clock += 60000;
  let finish;
  responder = (url, channel) => channel === "minute-live-overview" ? new Promise(done => finish = done) : normalResponder(url, channel);
  const pending = context.refreshVisibleMinuteData();
  await context.refreshVisibleMinuteData();
  context.state.intradayDate = previous; context.state.intradayGeneration++;
  finish({date: day, rows: [], dates: [day]});
  await pending;
  assert.equal(context.state.intradayDate, previous, "late results cannot reopen the old date");
  assert.equal(context.state.minuteLiveRefreshing, false);

  // Metadata advances the daily query, while stock history remains based on closes.
  const base = {latest_date: previous, dates: [previous], available_start: previous, available_end: previous, coverage: {records: 1}, archive_updated_at: "close"};
  let nextMeta, dateLoads = [], tailLoads = [], stockLoads = 0;
  const replacedDates = [];
  const highlightUpdates = [];
  Object.assign(context, {renderMeta(meta) {meta.query_dates = [...new Set([...meta.dates, ...(meta.live?.dates || [])])].sort();},
    updateURL({replace}) { if (replace) replacedDates.push($("trade-date").value); },
    refreshClosingSpeed: data => tailLoads.push(data.date),
    loadSiteLinks() {}, updateDateNavigation() {}, renderDateStatus() {}, loadDate: options => dateLoads.push(options), loadStock: () => stockLoads++,
    updateStockCardHighlights: (view, date) => { assert.equal(view, $("date-view")); highlightUpdates.push(date); },
    loadIntraday() {}, loadBlacklist() {}, clearTimeout() {}, setTimeout() {}});
  load("async function refreshMeta", "function updateDateNavigation");
  load("function dateMarketCapRows", "function applyDateMarketCaps");
  context.state.tab = "date"; context.state.meta = {...base, query_dates: [previous]}; $("trade-date").value = previous;
  nextMeta = {...base, live: {enabled: true, today: day, date: day, dates: [day], fetched_at: "10:00"}};
  responder = () => nextMeta;
  const readsBeforeEditing = requests.length;
  context.document.hidden = true;
  await context.refreshMeta();
  context.document.hidden = false;
  $("tag-dialog").open = true;
  await context.refreshMeta();
  assert.equal(requests.length, readsBeforeEditing, "hidden and editing states defer background requests");
  $("tag-dialog").open = false;
  await context.refreshMeta();
  assert.equal($("trade-date").value, day);
  assert.deepEqual(replacedDates, [day], "reloading after rollover must keep the new session");
  assert.equal(dateLoads.length, 1); assert.equal(dateLoads[0].quiet, true);
  $("trade-date").value = "2026-10-23";
  context.state.dateData = {date: "2026-10-23"};
  nextMeta = {...nextMeta, live: {...nextMeta.live, fetched_at: "10:01"}};
  await context.refreshMeta();
  assert.equal($("trade-date").value, "2026-10-23");
  assert.deepEqual(replacedDates, [day], "keep the selected historical date in the URL");
  assert.equal(dateLoads.length, 1, "a live tick does not rerender a historical query");
  assert.deepEqual(highlightUpdates, ["2026-10-23"], "a live tick updates the open historical cards in place");
  context.state.tab = "stock";
  nextMeta = {...nextMeta, live: {...nextMeta.live, fetched_at: "10:02"}};
  await context.refreshMeta();
  assert.equal(stockLoads, 0, "provisional updates cannot alter historical competition");
  context.state.tab = "date"; $("trade-date").value = day;
  context.state.dateData = {date: day, time_coverage: {missing: 1}};
  await context.refreshMeta();
  assert.equal(dateLoads.length, 2, "missing first seals refresh even when today's confirmed pool has not changed");
  context.state.dateData.time_coverage.missing = 0;
  await context.refreshMeta();
  assert.equal(dateLoads.length, 2, "complete source clocks do not force an extra page refresh");
  context.state.dateData.time_coverage.missing = 1;
  $("trade-date").value = previous;
  await context.refreshMeta();
  assert.equal(dateLoads.length, 2, "a pending date switch does not refresh the former day's missing clocks");

  context.state.dateData.time_coverage.missing = 0;
  $("trade-date").value = day;
  nextMeta = {...nextMeta, closing_speed_update: {date: day, fetched_at: "15:02"}};
  await context.refreshMeta();
  assert.deepEqual(tailLoads, [day], "a page left open before close receives the completed ranking");
  nextMeta = {...nextMeta, closing_speed_update: {...nextMeta.closing_speed_update}};
  await context.refreshMeta();
  assert.deepEqual(tailLoads, [day], "an identical update stamp does not reload the ranking twice");
  nextMeta = {...nextMeta, closing_speed_update: {date: day, fetched_at: "15:07"}};
  await context.refreshMeta();
  assert.deepEqual(tailLoads, [day, day], "the next completed scan refreshes the same date");

  $("trade-date").value = previous;
  nextMeta = {...nextMeta, closing_speed_update: {date: day, fetched_at: "15:22"}};
  await context.refreshMeta();
  assert.deepEqual(tailLoads, [day, day], "another day's ranking does not refresh the selected day");
  context.state.dateData.date = previous;
  nextMeta = {...nextMeta, closing_speed_update: {date: previous, fetched_at: "15:22"}};
  await context.refreshMeta();
  assert.deepEqual(tailLoads, [day, day, previous], "a catch-up scan for the selected historical date can share the preceding scan's timestamp");
  context.state.tab = "stock";
  nextMeta = {...nextMeta, closing_speed_update: {date: previous, fetched_at: "15:32"}};
  await context.refreshMeta();
  assert.deepEqual(tailLoads, [day, day, previous]);
  assert.equal(dateLoads.length, 2, "ranking notifications leave the stock list alone");
  assert.equal(stockLoads, 0, "background rankings do not reload a stock details tab");

  context.state.tab = "date";
  nextMeta.capabilities = {edit_tags: true};
  for (const [selected, rankings, interval] of [
    [day, {morning: {auction_missing: 1}}, 60000],
    [previous, {consecutive: {morning: {auction_missing: 1}}}, 300000],
  ]) {
    $("trade-date").value = selected;
    context.state.dateData = {date: selected, time_coverage: {missing: 0}, daily_leaders: rankings};
    context.state.dateLastReadAt = clock;
    const count = dateLoads.length;
    clock += interval - 1;
    await context.refreshMeta();
    assert.equal(dateLoads.length, count);
    clock++;
    await context.refreshMeta();
    assert.equal(dateLoads.length, count + 1, "an open date finds auction writes even when pool and clocks are unchanged");
    assert.equal(dateLoads.at(-1).quiet, true);
    context.state.dateData.daily_leaders = {morning: {auction_missing: 0}};
    clock += interval;
    await context.refreshMeta();
    assert.equal(dateLoads.length, count + 1, "the extra reads stop once rankings are complete");
  }

  const tail = {code: "600001", close: 11};
  context.state.dateData.daily_leaders = {tail: {rows: [tail]}};
  context.state.dateLastReadAt = clock;
  const lastDateLoad = dateLoads.length;
  clock += 299999;
  await context.refreshMeta();
  assert.equal(dateLoads.length, lastDateLoad);
  clock++;
  await context.refreshMeta();
  assert.equal(dateLoads.length, lastDateLoad + 1, "an open date rereads market values filled in the background");
  tail.total_market_cap = 1.2e9;
  clock += 300000;
  await context.refreshMeta();
  assert.equal(dateLoads.length, lastDateLoad + 1, "stop refreshing when the market value is present");

  load("function getDateQuery()", "async function loadDate(");
  const recovered = [];
  const beforeRecovery = nextMeta;
  nextMeta = {...beforeRecovery, capabilities: {...beforeRecovery.capabilities, limit_down: true}};
  context.loadDateDown = (query, refresh) => recovered.push([query, refresh]);
  context.state.dateFailureQuery = String(context.getDateQuery());
  await context.refreshMeta();
  assert.equal(dateLoads.length, lastDateLoad + 2, "recover a failed daily list even if the archive revision is unchanged");
  assert.deepEqual(recovered, [[context.state.dateFailureQuery, true]], "recover the failed limit-down read with the date");
  nextMeta = beforeRecovery;
  $("trade-date").value = day;
  await context.refreshMeta();
  assert.equal(dateLoads.length, lastDateLoad + 2, "a failed query must not retry on another date");
  context.state.dateFailureQuery = null;
  $("trade-date").value = previous;

  context.Date = Date;
  context.dateLabel = value => value;
  load("function renderDateStatus", "function updateIndustryNavigation");
  const provisional = {date: day, provisional: true, fetched_at: `${day}T10:02:00+08:00`};
  context.state.meta.live.status = "error";
  context.renderDateStatus(provisional);
  assert.equal($("date-provisional").hidden, false);
  assert.match($("date-subtitle").textContent, /获取于 10:02:00.*每分钟刷新.*获取失败/);
  assert.doesNotMatch($("date-subtitle").textContent + $("date-coverage-note").textContent, /盘中暂定/);
  context.state.meta.live.status = "waiting";
  context.renderDateStatus(provisional);
  assert.match($("date-subtitle").textContent, /来源待更新，保留上次数据/);
  context.renderDateStatus({date: previous, provisional: false});
  assert.equal($("date-provisional").hidden, true);
  assert.ok(!$("date-subtitle").textContent.includes("盘中"), "confirmed dates keep their confirmed label");
  console.log("Minute refresh: 60-second cadence, bounded selected-stock collection, cache retention, scroll/hover preservation, read-only and stale-date guards, latest-date navigation and historical isolation: passed.");
})().catch(error => {console.error(error); process.exitCode = 1;});

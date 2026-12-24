// Protect minute viewing from stale responses, wrong routes and unsafe labels.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const markup = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const elements = new Map();
const htmlWrites = new Map(), failures = [];
let compareNodes = [], sectorNodes = [], volumeNodes = [], stockRequests = 0, focusedCode = "";
const requestLog = [], peerDetails = new Map(), needsCollection = new Set();
function $(id) {
  if (!elements.has(id)) {
    const element = {value: "", textContent: "", hidden: false, scrollTop: 0, listeners: new Map(),
    addEventListener(type, listener) {this.listeners.set(type, listener);},
    dispatchEvent(event) {this.listeners.get(event.type)?.(event);},
    append(...nodes) {nodes.forEach(node => {node.parentElement = this;});},
    classList: {toggle(name, force) {this[name] = force;}}, getComputedTextLength() {return this.textContent.length * 8;}, setAttribute(k,v) {this[k] = v;}, getAttribute(k) {return this[k];}, removeAttribute(k) {delete this[k];},
    setCustomValidity() {}, focus() {this.focused = true;}, scrollIntoView() {this.scrolled = true;}, querySelector(selector) {
      if (id !== "minute-stock-list") return null;
      if (selector === "[data-minute-more]") return markup.includes("data-minute-more") ? {} : null;
      const code = selector === "[data-minute-compare]:focus" ? focusedCode : selector.match(/^\[data-minute-compare="(\d+)"\]$/)?.[1];
      return compareNodes.find(row => row.dataset.compareRow === code)?.querySelector("input") || null;
    }, querySelectorAll(selector) {
      if (id === "minute-chart" && selector === "[data-minute-volume-row]") return volumeNodes;
      if (id === "minute-sector-list" && selector === "[data-minute-sector]") return sectorNodes;
      return id === "minute-stock-list" && selector === "[data-compare-row]" ? compareNodes : [];
    }};
    let markup = "";
    Object.defineProperty(element, "innerHTML", {get() {return markup;}, set(value) {
      markup = value;
      htmlWrites.set(id, (htmlWrites.get(id) || 0) + 1);
      if (id === "minute-sector-list") {
        sectorNodes = [...value.matchAll(/data-minute-sector="([a-z0-9]+)"/gi)].map(([, code]) => {
          const name = {}, status = {};
          const row = {style: {setProperty() {}}, querySelector: selector => selector === "[data-sector-name]" ? name : status};
          return {dataset: {minuteSector: code}, closest: () => row, setAttribute(key, value) { this[key] = value; }};
        });
      }
      if (id === "minute-stock-list") {
        element.scrollTop = 0;
        focusedCode = "";
        compareNodes = [...value.matchAll(/data-compare-row="([0-9]+)"/g)].map(match => {
          const input = {dataset: {minuteCompare: match[1]}, focus(options) {assert.equal(options.preventScroll, true); focusedCode = match[1];}, scrollIntoView() {}}, status = {}, remove = {};
          return {dataset: {compareRow: match[1]}, classList: {toggle() {}}, style: {setProperty() {}},
            querySelector(selector) {return selector === "input" ? input : selector === "[data-minute-remove]" ? remove : status;}};
        });
      }
    }});
    elements.set(id, element);
  }
  return elements.get(id);
}
const rows = [
  {code: "600001", name: "甲<测试>", initials: "JCS", boards: 3, status: "ok", tags: ["<行业>"], note: "<script>备注</script>", registered_province: "浙江省"},
  {code: "600002", name: "乙测试", initials: "YCS", boards: 1, status: "partial", tags: ["标签乙"], note: "第二只备注", registered_province: "广东省"}
];
const points = [{time: "09:30", slot: 0, price: 10, average: null, volume: 100, amount: 1000},
  {time: "09:32", slot: 2, price: 11, average: 10.5, volume: 200, amount: 2200}];
const industry = {code: "TDX880471", name: "元器件", provider: "tdx", category: "industry"};
const lithium = {code: "THS885710", name: "锂电池", provider: "ths", category: "concept", aliases: ["新能源电池"]};
const solid = {code: "THS886032", name: "固态电池", provider: "ths", category: "concept"};
const technology = {code: "THS881101", name: "行业丁", provider: "ths", category: "industry"};
const sectorMemberships = new Map([["600001", [lithium, technology]], ["600002", [solid, lithium]]]);
const industryCatalog = (date, codes) => {
  const overlap = new Map();
  for (const code of codes) {
    for (const member of sectorMemberships.get(code) || []) {
      const stock_count = (overlap.get(member.code)?.stock_count || 0) + 1;
      overlap.set(member.code, {...member, stock_count});
    }
  }
  return {date, codes, status: "ok", source: "同花顺板块指数", rows: [...overlap.values()].reverse()};
};
const industryDetail = (date, code) => {
  const stock = [industry, lithium, solid, technology].find(row => row.code === code) || {code, name: code};
  const source = stock.provider === "ths" ? "同花顺公开分钟分时" : "通达信行业指数";
  return {date, stock, source, points, previous_close: 10, status: "ok"};
};
let sectorCatalogResponse = industryCatalog, sectorDetailResponse = industryDetail;
let timelineExtraRows = [];
const detail = (code, day = "2026-10-21") => ({date: day, stock: rows.find(r => r.code === code) || timelineExtraRows.find(r => r.code === code), points,
  previous_close: 10, source: "synthetic", status: "partial", note: "测试缺口"});
let held, visits = [], availableDates = ["2026-10-21", "2026-10-20"];
const location = {pathname: "/", search: ""};
const storage = new Map();
const context = vm.createContext({
  $, location, URLSearchParams, Event, Option: function(label, value) {this.text = label; this.value = value;},
  localStorage: {getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value)},
  document: {documentElement: {classList: {toggle() {}}}},
  state: {tab: "date", requests: {}, intradayDate: "2026-10-21", meta: {}, intradayData: {rows, total: 2}},
  history: {pushState(_a, _b, url) {visits.push(url); location.search = url.slice(1);},
    replaceState(_a, _b, url) {location.search = url.slice(1);}},
  hideSuggestions() {}, hideBlacklistSuggestions() {}, clearError() {}, updateDateNavigation() {},
  showError(error, retry) {failures.push({error, retry});}, loadingHTML: () => "loading", emptyHTML: (title, description) => `${title} ${description}`,
  request: async (url, channel, options = {}) => {
    if (url === "/api/intraday/collect") {
      const {date, code} = JSON.parse(options.body);
      assert.equal(options.method, "POST");
      requestLog.push({url, channel, date, code});
      needsCollection.delete(code);
      return detail(code, date);
    }
    const params = new URL(url, "http://localhost").searchParams;
    const day = params.get("date") || "2026-10-21";
    requestLog.push({url, channel});
    if (channel === "intraday") return {date: day, dates: availableDates, rows, total: rows.length, ready: 1, partial: 1, missing: 0};
    if (channel === "minute-sector-catalog") return sectorCatalogResponse(day, params.get("codes")?.split(",") || []);
    if (channel.startsWith("minute-sector-")) return sectorDetailResponse(day, params.get("code"));
    if (channel === "minute-tag-groups") return {date: day, data_status: "ok", rows: rows.filter(row => row.boards > 0).map(row => ({
      ...row, total_market_cap: 4e9, free_float_market_cap: row.code === "600001" ? 2e9 : 3e9, free_float_date: day,
    }))};
    if (channel === "minute-timeline" || channel === "minute-compare-pool") {
      const excludeGem = new URL(url, "http://localhost").searchParams.get("exclude_gem") !== "0";
      return {date: day, events: [], jobs: [], pool: excludeGem ? [] : timelineExtraRows, scope: {start_time: "09:30", exclude_st: true, exclude_gem: excludeGem}, coverage: {total: 0, analyzed: 0, partial: 0, missing: 0}};
    }
    stockRequests++;
    const code = new URL(url, "http://localhost").searchParams.get("code");
    if (held && code === held.code) return held.promise;
    return peerDetails.get(code) || {...detail(code, day), needs_collection: needsCollection.has(code)};
  }
});
function load(start, end) {vm.runInContext(source.slice(source.indexOf(start), source.indexOf(end)), context);}
vm.runInContext(fs.readFileSync(require.resolve("../web/personal-preferences.js"), "utf8"), context);
context.PersonalPreferences.initialize(false);
load("function escapeHTML", "const RECENT_STOCKS_KEY");
load("function dateLabel", "function debounce");
load("function stockTags", "function codeDigits");
load("function shareholderHasAlert", "function renderStockCard");
load("function industryTagBoardCounts", "function renderIndustryColumns");
load("function updateURL", "function canEditBlacklist");
load("function minutePinnedCodes", "async function loadStorageSettings");
load("async function restoreFromURL", "async function initialize");
const draw = (...details) => context.minuteChartHTML(details.map((detail, index) => ({detail, ...context.minuteCompareStyle(index)})));
const selected = () => Array.from(context.state.minuteCompareCodes || []);
const hasLine = code => $("minute-chart").innerHTML.includes(`data-minute-price-code="${code}"`);
(async () => {
  rows.reverse();
  await context.loadIntraday();
  rows.reverse();
  assert.equal(context.state.tab, "intraday");
  assert.equal($("intraday-view").hidden, false);
  assert.equal($("stock-sticky").hidden, true);
  assert.match(location.search, /view=intraday/);
  assert.deepEqual(selected(), [], "fresh entry leaves every stock unselected");
  assert.equal(stockRequests, 0, "fresh entry does not fetch any individual stock's minute data");
  assert.equal($("minute-sector-panel").hidden, true, "the membership panel stays hidden without a selected stock");
  assert.ok(!requestLog.some(({channel}) => channel === "minute-sector-catalog"), "no stock means no membership request");
  assert.equal(compareNodes.length, rows.length);
  assert.ok(compareNodes.every(row => row.querySelector("input").checked === false));
  assert.match($("minute-chart").innerHTML, /请选择股票或板块指数/);
  assert.equal(new URLSearchParams(location.search).has("minute_compare"), false, "fresh entry leaves no empty comparison parameter");

  await context.selectMinuteStock("600001", true);
  assert.deepEqual(selected(), ["600001"], "checking a stock explicitly selects it");
  assert.deepEqual(requestLog.filter(row => row.channel.startsWith("minute-compare-")).map(row => row.channel), ["minute-compare-600001"]);
  assert.ok(hasLine("600001"));
  assert.ok(!hasLine("600002"));
  assert.match(location.search, /minute_compare=600001/);
  const minuteRowsMarkup = $("minute-stock-list").innerHTML;
  const links = [...minuteRowsMarkup.matchAll(/<a\b([^>]*)>([^<]*)<\/a>/g)];
  assert.equal(links.length, 2, "both compared and unselected stocks have detail links");
  for (const [code, name, checked] of [["600001", "甲&lt;测试&gt;", true], ["600002", "乙测试", false]]) {
    const link = links.find(([, attrs]) => attrs.includes(`href="?date=2026-10-21&amp;code=${code}"`));
    assert.ok(link, `${code} links to its archive using only the current minute date and code`);
    assert.equal(link[2], name, "the visible linked stock name is escaped");
    assert.match(link[1], /\btarget="_blank"/);
    assert.match(link[1], /\brel="[^"]*\bnoopener\b[^"]*"/);
    assert.match(link[1], /data-stock-detail-link/);
    assert.doesNotMatch(link[1], /\btabindex="-1"/, "links remain keyboard-focusable");
    assert.equal(compareNodes.find(row => row.dataset.compareRow === code).querySelector("input").checked, checked);
  }
  for (const [label] of minuteRowsMarkup.matchAll(/<label\b[^>]*>[\s\S]*?<\/label>/g)) {
    assert.doesNotMatch(label, /<a\b/, "opening a stock link must not activate its checkbox label");
  }
  assert.doesNotMatch(markup, /id="minute-show-stock-tags"/);
  assert.doesNotMatch(minuteRowsMarkup, /minute-stock-details|注册省份|&lt;行业&gt;/);
  assert.match($("minute-stock-list").innerHTML, /部分数据/);
  assert.equal($("minute-stock-initials").textContent, "JCS");
  assert.match($("minute-stock-tags").innerHTML, /^<span class="stock-tag stock-region-tag"[^>]*>.*<\/svg>浙江<\/span>/);
  assert.match($("minute-stock-market-cap").innerHTML, />40\.00<\/span> \/ <span[^>]*>20\.00 亿<\/span>/);
  assert.match($("minute-stock-tags").innerHTML, /&lt;行业&gt;/);
  assert.match($("minute-stock-note").innerHTML, /&lt;script&gt;备注&lt;\/script&gt;/);
  assert.equal($("minute-stock-list")["aria-busy"], "false");
  assert.equal($("minute-date").value, "2026-10-21");
  assert.equal($("minute-date").min, "2026-10-20");
  assert.equal($("minute-date").max, "2026-10-21");
  assert.equal($("minute-prev-date").disabled, false);
  assert.equal($("minute-next-date").disabled, true);
  assert.equal($("minute-latest-date").disabled, false);
  $("minute-compare-search").value = "YCS";
  assert.equal(context.minuteRows().length, 1);
  assert.equal(context.minuteRows()[0].code, "600002");
  $("minute-compare-search").value = "";
  // A slow stock request must leave the existing view, focusable nodes and
  // scroll intact instead of inserting a shorter skeleton and moving the page.
  const originalNodes = [...compareNodes], listWrites = htmlWrites.get("minute-stock-list");
  $("minute-stock-list").scrollTop = 175;
  let finishSlow;
  held = {code: "600002", promise: new Promise(done => finishSlow = done)};
  const slow = context.selectMinuteStock("600002", true);
  assert.equal($("minute-chart")["aria-busy"], "true");
  assert.equal($("minute-stock-title").textContent, "分时走势");
  assert.equal($("minute-quote").hidden, true);
  assert.ok(hasLine("600001"));
  assert.ok(!hasLine("600002"));
  assert.equal(htmlWrites.get("minute-stock-list"), listWrites);
  assert.equal(compareNodes[0], originalNodes[0]);
  assert.equal(compareNodes[1].querySelector("input").checked, true);
  assert.equal($("minute-stock-list").scrollTop, 175);
  const pendingRequests = stockRequests;
  const duplicate = context.selectMinuteStock("600002", true);
  assert.equal(stockRequests, pendingRequests, "selecting a pending series again does not refetch");
  finishSlow(detail("600002"));
  await Promise.all([slow, duplicate]);
  held = null;
  assert.equal($("minute-chart")["aria-busy"], "false");
  assert.ok(hasLine("600001") && hasLine("600002"));
  assert.equal(htmlWrites.get("minute-stock-list"), listWrites);
  assert.equal(compareNodes[0], originalNodes[0]);
  assert.equal($("minute-stock-list").scrollTop, 175);
  assert.equal($("minute-stock-title").textContent, "分时走势");
  const beforeFocusRequests = requestLog.length;
  context.state.minuteChartFocusCode = "600002";
  context.renderMinuteChartHeading();
  assert.equal($("minute-stock-title").textContent, "乙测试");
  assert.match($("minute-stock-shareholder-icon").innerHTML, /data-shareholder-code="600002" data-shareholder-date="2026-10-21"/);
  assert.match($("minute-stock-tags").innerHTML, /^<span class="stock-tag stock-region-tag"[^>]*>.*<\/svg>广东<\/span>/);
  assert.match($("minute-stock-market-cap").innerHTML, />40\.00<\/span> \/ <span[^>]*>30\.00 亿<\/span>/);
  assert.match($("minute-stock-tags").innerHTML, /标签乙/);
  assert.match($("minute-stock-note").innerHTML, /data-edit-stock-note="600002".*第二只备注/);
  assert.equal($("minute-stock-note")["data-note-code"], "600002");
  assert.equal($("minute-stock-history").hidden, false);
  assert.equal($("minute-quote").hidden, true, "focusing a line keeps the multi-stock quote layout");
  context.setMinuteChartHover("600001");
  assert.equal($("minute-stock-title").textContent, "甲<测试>");
  assert.equal($("minute-stock-note")["data-note-code"], "600001");
  assert.equal(context.state.minuteChartFocusCode, "600002");
  context.setMinuteChartHover("sector:TDX880001");
  assert.equal($("minute-stock-title").textContent, "乙测试", "a sector line leaves the focused stock profile visible");
  context.setMinuteChartHover("600001");
  context.setMinuteChartHover();
  assert.equal($("minute-stock-title").textContent, "乙测试", "leaving the stock line restores the focused profile");
  context.state.minuteChartFocusCode = "";
  context.renderMinuteChartHeading();
  assert.equal($("minute-stock-title").textContent, "分时走势");
  assert.equal($("minute-stock-shareholder-icon").innerHTML, "");
  assert.equal($("minute-stock-tags").innerHTML, "");
  assert.equal($("minute-stock-market-cap").innerHTML, "");
  assert.equal($("minute-stock-note")["data-note-code"], undefined);
  assert.equal(requestLog.length, beforeFocusRequests, "the focus profile uses the loaded chart detail");
  await context.selectMinuteStock("600001", false);
  assert.equal($("minute-stock-title").textContent, "乙测试");
  assert.match($("minute-stock-tags").innerHTML, /<\/svg>广东<\/span>/);
  assert.match($("minute-stock-note").innerHTML, /第二只备注/);

  const chart = draw(detail("600001"));
  assert.match(chart, /class="minute-compare-line" data-minute-price-code="600001"/);
  assert.doesNotMatch(chart, /主图/);
  const requestsBeforePane = requestLog.length;
  context.setIntradayPane("compare");
  assert.equal($("intraday-mainboard-panel").hidden, true);
  assert.equal($("intraday-comparison-panel").hidden, false);
  assert.equal($("intraday-comparison-tab")["aria-selected"], "true");
  assert.match(location.search, /minute_tab=compare/);
  assert.equal(requestLog.length, requestsBeforePane, "opening the interaction demo does not collect market data");
  context.setIntradayPane("mainboard");
  assert.equal($("intraday-mainboard-panel").hidden, false);
  assert.equal($("intraday-comparison-panel").hidden, true);
  assert.ok(!location.search.includes("minute_tab="));
  assert.ok(!chart.includes("NaN"));
  assert.match(chart, /甲&lt;测试&gt;/);
  assert.match(chart, /id="minute-crosshair" hidden/);
  assert.match(chart, /id="minute-cursor-time-text"/);
  assert.doesNotMatch(chart, /minute-cursor-dot/);
  const pricePath = chart.match(/d="([^"]+)" class="minute-compare-line"/)[1];
  assert.equal((pricePath.match(/M/g) || []).length, 2, "missing minute must remain a gap");
  context.setView("date");
  assert.equal($("intraday-view").hidden, true);
  assert.equal($("date-view").hidden, false);
  assert.ok(!location.search.includes("minute_code"));
  assert.ok(!location.search.includes("view=intraday"));
  const original = context.state.intradayData;
  const originalPeers = context.state.minuteCompareCodes;
  context.state.minuteHiddenCodes = new Set();
  context.state.minuteCompareCodes = [];
  context.state.meta.latest_date = "2026-10-21";
  context.state.latestLimitUps = new Map([["600002", 1]]);
  context.state.intradayData = {rows: [
    {code: "600003", boards: 1, date: "2026-10-20"},
    {code: "600001", boards: 1, date: "2026-10-20"},
    {code: "600002", boards: 1, date: "2026-10-20"},
    {code: "600004", boards: 3, date: "2026-10-20"}
  ]};
  assert.deepEqual(Array.from(context.minuteRows(), row => row.code), ["600004", "600002", "600001", "600003"], "same priorities as daily search: board height, latest-day limit-up, then code");
  context.state.intradayData.rows.push({code: "000001", boards: 0, stock_type: "mainboard"}, {code: "600005", name: "破板测试", boards: 0, stock_type: "broken"});
  assert.deepEqual(Array.from(context.minuteRows(), row => row.code), ["600004", "600002", "600001", "600003", "600005", "000001"], "broken stocks follow all first-board stocks and precede other main-board stocks regardless of code");
  context.renderMinuteList();
  assert.match($("minute-stock-list").innerHTML, /minute-broken-type.*破板/);
  assert.match($("minute-stock-list").innerHTML, /<small>000001<\/small>/);
  assert.doesNotMatch($("minute-stock-list").innerHTML, /主板<\/b>/, "ordinary stocks show the code without a main-board label or trailing separator");
  context.state.minuteCompareCodes = ["000001", "600005"];
  context.updateMinuteCompareSelection();
  const visualCodes = () => [...compareNodes].sort((a, b) => Number(a.style.order) - Number(b.style.order)).map(row => row.dataset.compareRow);
  assert.deepEqual(visualCodes(), ["600005", "000001", "600004", "600002", "600001", "600003"], "primary and checked peers move ahead of unselected higher-board stocks");
  context.state.minuteCompareCodes = ["000001"];
  context.updateMinuteCompareSelection();
  assert.deepEqual(visualCodes(), ["000001", "600004", "600002", "600001", "600003", "600005"], "unchecking a peer returns it to its normal rank");
  $("minute-compare-search").value = "600";
  context.renderMinuteList();
  assert.deepEqual(visualCodes(), ["600004", "600002", "600001", "600003", "600005"], "search keeps its normal ranking and excludes a non-matching selected stock");
  context.state.intradayData.rows.push({code: "301001", name: "创业样本", boards: 0, market: "创业板"});
  $("minute-compare-search").value = "301001";
  context.renderMinuteList();
  assert.deepEqual(visualCodes(), ["301001"], "GEM stocks are searchable even without a board streak");
  load('$("minute-compare-search").addEventListener("input"', '$("minute-stock-list").addEventListener("scroll"');
  $("minute-search-clear").listeners.get("click")();
  assert.equal($("minute-compare-search").value, "");
  assert.ok($("minute-compare-search").focused);
  assert.equal(visualCodes().length, 7);
  assert.deepEqual(Array.from(context.state.minuteCompareCodes), ["000001"]);
  context.state.intradayData.rows.pop();
  context.state.minuteListLimit = 1;
  context.renderMinuteList();
  assert.deepEqual(visualCodes(), ["000001"], "a selected ordinary stock remains visible before pagination");
  context.state.minuteListLimit = 150;
  context.state.intradayData = original;
  context.state.minuteCompareCodes = originalPeers;
  // Different nominal prices with the same returns must trace the same curve.
  context.state.minuteCompareCodes = ["600001"];
  context.state.minuteHiddenCodes = new Set();
  await context.loadIntraday();
  peerDetails.set("600002", {...detail("600002"), previous_close: 20,
    points: points.map(p => ({...p, price: p.price * 2}))});
  const peersBefore = [...compareNodes];
  await context.selectMinuteStock("600002", true);
  const comparisonChart = $("minute-chart").innerHTML;
  const samePaths = [...comparisonChart.matchAll(/d="([^"]+)" class="minute-compare-line"/g)].map(match => match[1]);
  assert.equal(samePaths.length, 2);
  assert.equal(samePaths[0], samePaths[1], "each series uses its own previous close");
  assert.equal(compareNodes[1], peersBefore[1], "checkbox updates preserve list nodes");
  assert.notEqual(compareNodes[0].querySelector("input").disabled, true, "the primary can be unchecked from the combined picker");
  assert.equal(compareNodes[0].querySelector("input").checked, true);
  assert.equal(compareNodes[1].querySelector("input").checked, true);
  assert.equal(new URLSearchParams(location.search).get("minute_compare"), "600001,600002");
  context.showMinuteSlot(0);
  assert.match($("minute-compare-legend").innerHTML, /0\.00%/);
  context.renderMinuteCompareLegend(1);
  assert.match($("minute-compare-legend").innerHTML, /该分钟缺失/);
  assert.ok(!$("minute-compare-legend").innerHTML.includes("NaN"));
  const peer = context.state.minuteComparisons.get("600002");
  const peerPoints = peer.data.points;
  peer.data.points = peerPoints.slice(1);
  context.renderMinuteCompareLegend(0);
  assert.match($("minute-compare-legend").innerHTML, /乙测试<\/span><span>该分钟缺失/);
  peer.data.points = peerPoints;
  $("minute-compare-search").value = "YCS";
  context.renderMinuteList();
  assert.equal(compareNodes.length, 1);
  assert.equal(compareNodes[0].querySelector("input").checked, true);
  $("minute-compare-search").value = "";
  context.renderMinuteList();
  rows.push({code: "600003", name: "丙测试", boards: 1, status: "ok"});
  context.renderMinuteList();
  await context.selectMinuteStock("600003", true);
  assert.equal(($("minute-chart").innerHTML.match(/class="minute-compare-line"/g) || []).length, 3);
  assert.deepEqual(requestLog.filter(row => row.channel.startsWith("minute-compare-")).slice(-2).map(row => row.channel), ["minute-compare-600002", "minute-compare-600003"], "each selected stock uses its own request channel");
  await context.selectMinuteStock("600001", false);
  context.excludeMinuteStock("600001");
  let finishTimelinePeer, timelineAborts = 0;
  held = {code: "600001", promise: new Promise(done => finishTimelinePeer = done)};
  const pendingTimelinePeer = context.selectMinuteStock("600001", true);
  context.state.requests["minute-compare-600001"] = {abort() {timelineAborts++;}};
  held = null;
  await context.openMinuteTimelineNode("600002", "09:32", "600003");
  assert.equal(timelineAborts, 1, "timeline pair changes abort the previous stock request");
  assert.deepEqual(selected(), ["600002", "600003"]);
  finishTimelinePeer({...detail("600001"), points: [{...points[0], price: 999}]});
  await pendingTimelinePeer;
  assert.equal(context.state.minuteComparisons.has("600001"), false, "late responses cannot restore cleared stocks");
  assert.equal(($("minute-chart").innerHTML.match(/class="minute-volume-row"/g) || []).length, 2);
  assert.equal(new URLSearchParams(location.search).get("minute_compare"), "600002,600003");
  await context.openMinuteTimelineNode("600003", "09:32", "600001");
  assert.deepEqual(selected(), ["600003", "600001"]);
  assert.equal($("minute-cursor-time-text").textContent, "09:32");
  assert.match($("minute-hover").textContent, /丙测试.*09:32/);

  context.clearMinuteStocks();
  assert.equal($("minute-compare-legend").hidden, true);
  let finishPeer;
  held = {code: "600001", promise: new Promise(done => finishPeer = done)};
  const stalePeer = context.selectMinuteStock("600001", true);
  await context.selectMinuteStock("600001", false);
  held = null;
  await context.selectMinuteStock("600001", true);
  finishPeer({...detail("600001"), points: [{...points[0], price: 999}]});
  await stalePeer;
  assert.equal(context.state.minuteComparisons.get("600001").data.points[0].price, 10, "uncheck/recheck ignores a late same-stock response");

  held = {code: "600003", promise: Promise.reject(new Error("offline"))};
  await context.selectMinuteStock("600003", true);
  held = null;
  assert.match($("minute-compare-legend").innerHTML, /读取失败/);
  assert.equal(context.state.minuteComparisons.get("600003").loading, false);
  assert.ok(hasLine("600001"), "one failure retains other curves");
  await context.selectMinuteStock("600003", false);
  peerDetails.set("600003", {...detail("600003"), points: []});
  await context.selectMinuteStock("600003", true);
  assert.match($("minute-compare-legend").innerHTML, /暂无分时/);
  assert.ok(!hasLine("600003"));
  await context.selectMinuteStock("600003", false);
  peerDetails.delete("600003");

  held = {code: "600003", promise: new Promise(done => finishPeer = done)};
  const previousDayPeer = context.selectMinuteStock("600003", true);
  context.clearMinuteStocks();
  await context.loadIntraday({day: "2026-10-20"});
  finishPeer(detail("600003"));
  await previousDayPeer;
  held = null;
  assert.equal(context.state.minuteComparisons.size, 0, "old-date data cannot return after clearing and date switching");
  context.state.minuteCompareCodes = ["600002", "600002", "999999", "600001"];
  await context.loadIntraday({day: "2026-10-21"});
  assert.deepEqual(selected(), ["600002", "600001"], "date loads keep unique available stocks");
  peerDetails.clear();
  context.state.meta.capabilities = {edit_tags: true};
  needsCollection.add("600001");
  needsCollection.add("600002");
  const dateCollectionStart = requestLog.length;
  await context.navigateMinuteDate("previous");
  assert.equal(context.state.intradayDate, "2026-10-20");
  assert.equal(context.state.minuteComparisons.get("600001").data.date, "2026-10-20");
  assert.deepEqual(selected(), ["600002", "600001"], "date navigation retains both selected stocks");
  const dateCollections = requestLog.slice(dateCollectionStart).filter(r => r.url === "/api/intraday/collect");
  assert.deepEqual(dateCollections.map(r => [r.date, r.code]).sort(), [["2026-10-20", "600001"], ["2026-10-20", "600002"]], "only the requested date and selected primary/comparison are collected");
  assert.match(location.search, /date=2026-10-20/);
  assert.match($("minute-stock-list").innerHTML, /href="\?date=2026-10-20&amp;code=600001"/);
  assert.equal($("minute-prev-date").disabled, true);
  assert.equal($("minute-next-date").disabled, false);
  await context.navigateMinuteDate("next");
  assert.equal(context.state.intradayDate, "2026-10-21");
  await context.changeMinuteDate("2026-10-20");
  await context.navigateMinuteDate("latest");
  assert.equal(context.state.intradayDate, "2026-10-21");
  const navigationRequests = requestLog.length;
  await context.navigateMinuteDate("next");
  await context.navigateMinuteDate("latest");
  await context.changeMinuteDate("");
  $("minute-date").checkValidity = () => false;
  await context.changeMinuteDate("2026-10-19");
  assert.equal(requestLog.length, navigationRequests, "empty, invalid and unchanged dates do not fetch");
  assert.equal(context.state.intradayDate, "2026-10-21");
  $("minute-date").checkValidity = () => true;
  await context.changeMinuteDate("2026-10-18");
  assert.equal(requestLog.length, navigationRequests, "non-trading days do not issue collection requests");
  availableDates = ["2026-10-21", "2026-10-16", "2026-10-20", "2026-10-20"];
  await context.loadIntraday({day: "2026-10-20"});
  await context.navigateMinuteDate("previous");
  assert.equal(context.state.intradayDate, "2026-10-16", "previous follows the project calendar even when that date was not already cached");
  await context.navigateMinuteDate("next");
  assert.equal(context.state.intradayDate, "2026-10-20");
  await context.navigateMinuteDate("latest");
  assert.equal(context.state.intradayDate, "2026-10-21");
  availableDates = ["2026-10-21"];
  await context.loadIntraday();
  assert.equal($("minute-prev-date").disabled, true);
  assert.equal($("minute-next-date").disabled, true);
  assert.equal($("minute-date").disabled, false);
  timelineExtraRows = [{code: "300001", name: "创业测试", boards: 2, status: "ok"}];
  const timelineGem = $("minute-timeline-exclude-gem");
  const timelineGemKey = "limit-up-archive.stock-filter.timeline_gem";
  const beforeGemToggle = location.search, visitsBeforeGemToggle = visits.length;
  timelineGem.checked = false;
  await context.changeMinuteTimelineGemFilter();
  assert.match(storage.get(timelineGemKey), /^0:\d+$/);
  assert.equal(location.search, beforeGemToggle);
  assert.equal(visits.length, visitsBeforeGemToggle, "changing a local filter leaves browser history alone");
  assert.match(requestLog.at(-1).url, /[?&]exclude_gem=0$/);

  context.state.minuteCompareCodes = ["300001", "600001"];
  const failuresBeforeGem = failures.length;
  await context.loadIntraday({day: "2026-10-21"});
  assert.equal(failures.length, failuresBeforeGem);
  assert.ok(hasLine("300001"), "a GEM series from the timeline survives a full date/view load");
  const sharedComparison = new URLSearchParams(location.search);
  assert.equal(sharedComparison.has("timeline_gem"), false);
  assert.equal(sharedComparison.get("minute_compare"), "300001,600001");
  assert.ok(!context.minuteRows().some(row => row.code === "300001"), "timeline-only rows do not get inserted into the stock directory");
  assert.match($("minute-compare-legend").innerHTML, /创业测试/);

  const comparisonURL = location.search;
  timelineGem.checked = true;
  await context.changeMinuteTimelineGemFilter();
  assert.match(storage.get(timelineGemKey), /^1:\d+$/);
  assert.equal(location.search, comparisonURL);
  assert.match(requestLog.at(-1).url, /[?&]exclude_gem=1$/);

  context.state.meta.dates = availableDates;
  context.state.minuteCompareCodes = [];
  timelineGem.checked = false;
  const beforeRestore = requestLog.length;
  await context.restoreFromURL();
  delete context.state.meta.dates;
  assert.equal(timelineGem.checked, true, "a refreshed timeline uses the locally saved filter");
  assert.equal(location.search, comparisonURL);
  assert.deepEqual(selected(), ["300001", "600001"], "the explicitly linked comparison restores both stocks");
  assert.ok(hasLine("300001") && hasLine("600001"), "excluding GEM from the timeline does not remove the linked chart series");
  assert.ok(!context.state.minuteTimelineData.pool.some(row => row.code === "300001"), "the rendered timeline still excludes GEM");
  const timelineScopes = requestLog.slice(beforeRestore)
    .filter(({channel}) => channel === "minute-timeline" || channel === "minute-compare-pool")
    .map(({channel, url}) => [channel, new URL(url, "http://localhost").searchParams.get("exclude_gem")]);
  assert.deepEqual(timelineScopes.sort(), [["minute-compare-pool", "0"], ["minute-timeline", "1"]]);
  timelineExtraRows = [];
  availableDates = [];
  await context.loadIntraday();
  assert.equal($("minute-date").disabled, true);
  assert.equal($("minute-prev-date").disabled, true);
  assert.equal($("minute-next-date").disabled, true);
  assert.equal($("minute-latest-date").disabled, true);
  // One opening coordinate uses each stock's real auction/open values.
  const base = {...detail("600001"), auction: {status: "match_only", points: [{time: "09:25", price: 9.5, volume: 100, amount: 1000}]}};
  const other = {...detail("600002"), previous_close: 20, points: [
    {time: "09:30", slot: 0, price: 20, volume: 300, amount: 6000},
    {time: "09:32", slot: 2, price: 22, volume: 500, amount: 11000}],
    auction: {status: "match_only", points: [{time: "09:25", price: 19.5, volume: 200, amount: 3900}]}};
  context.state.minuteCompareCodes = ["600001", "600002"];
  context.state.minuteComparisons = new Map([["600001", {data: base}], ["600002", {data: other}]]);
  const compared = draw(base, other);
  assert.doesNotMatch(compared, /主图|09:15|minute-auction-bg/);
  assert.match(compared, /09:25 \/ 09:30/);
  const lines = [...compared.matchAll(/d="([^"]+)" class="minute-compare-line" data-minute-price-code="(\d+)" stroke="([^"]+)"/g)];
  for (const [, path, code, color] of lines) {
    assert.match(path, /^M70\.00,[\d.]+ L70\.00,[\d.]+ M/);
    assert.match(compared, new RegExp(`data-volume-code="${code}" style="fill:${color}"`));
  }
  assert.equal(lines.length, 2);
  assert.match(compared, /<g class="minute-price-lines"><g data-minute-series-code="600001">.*<g data-minute-series-code="600002">/);
  assert.doesNotMatch(compared, /<circle\b/, "opening and crosshair values are shown without point markers");
  assert.equal((compared.match(/data-minute-volume-row=/g) || []).length, 2);
  assert.match(compared, /data-minute-volume-row="600001" data-volume-max="500"/);
  assert.match(compared, /data-minute-volume-row="600002" data-volume-max="500"/);
  assert.match(compared, /x="68\.60"[^>]+class="minute-auction-volume" data-volume-code="600002"/);
  context.state.minuteVolumeScale = "individual";
  const individual = draw(base, other);
  assert.match(individual, /data-minute-volume-row="600001" data-volume-max="200"/);
  assert.match(individual, /data-minute-volume-scale="individual" aria-pressed="true"/);
  context.state.minuteVolumeScale = "shared";

  const flat = [0, 1, 10, 11].map(slot => ({...points[0], slot, price: 10}));
  draw({...base, points: flat}, {...other, points: flat.map(point => ({...point, price: point.slot < 2 ? 20.008 : 20}))});
  const {x, priceSeries} = context.state.minuteChartScale;
  const primaryY = priceSeries[0].vertices[1].y, otherY = priceSeries[1].vertices[1].y;
  assert.equal(context.minutePriceHit(x(0.5), otherY, 1, 1).code, "600002");
  assert.equal(context.minutePriceHit(x(10.5), primaryY, 1, 1).code, "600002", "exact overlaps follow drawing order");
  context.state.minuteChartFocusCode = "600001";
  assert.equal(context.minutePriceHit(x(10.5), primaryY, 1, 1).code, "600001", "the focused line stays on top at exact overlaps");
  assert.deepEqual(Array.from(context.minuteRows("乙"), row => row.code).sort(), ["600001", "600002"], "the focused stock remains reachable under a different search");
  context.state.minuteChartFocusCode = "";
  assert.equal(context.minutePriceHit(x(5), primaryY, 1, 1), null, "missing prices remain a gap");
  assert.equal(context.minutePriceHit(x(10.5), primaryY + 20, 1, 1), null);

  draw(base, other);
  volumeNodes = ["600001", "600002"].map(code => {
    const reading = {}, cursor = {toggleAttribute(name, active) {this[name] = active;}, setAttribute(name, value) {this[name] = value;}};
    return {dataset: {minuteVolumeRow: code}, reading, cursor, querySelector: selector => selector === "[data-volume-reading]" ? reading : cursor};
  });
  context.showMinuteSlot(0);
  assert.equal($("minute-cursor-time-text").textContent, "09:25 / 09:30");
  assert.match(volumeNodes[1].reading.textContent, /09:25 \/ 09:30 · 3 手/);
  assert.equal(context.minuteDisplayPoint(base, points[0]).volume, 0, "auction volume is not counted twice");
  assert.equal(base.points[0].volume, 100, "chart drawing keeps original volume");
  const rounded = {auction: {rounded_opening: true, points: [
    {time: "09:25", price: 10.25, volume: 7000650, amount: 71756662.5}]}};
  const snapshot = {time: "09:30", price: 10.25, volume: 7000600, amount: 71756150};
  const display = context.minuteDisplayPoint(rounded, snapshot);
  assert.deepEqual([display.volume, display.amount], [0, 0]);
  assert.equal(context.minuteDisplayPoint(rounded, rounded.auction.points[0]).volume, 7000650);
  assert.equal(context.minuteDisplayPoint(rounded, {...snapshot, time: "09:31"}).volume, 7000600);
  const auctionVertex = context.state.minuteChartScale.priceSeries[0].vertices[0];
  const hit = context.minutePriceHit(x(0), auctionVertex.y, 1, 1);
  assert.equal(hit.point.time, "09:25");
  context.showMinuteSlot(0, hit);
  assert.equal($("minute-cursor-time-text").textContent, "09:25");
  assert.match(volumeNodes[1].reading.textContent, /09:25 · 2 手/);
  context.showMinuteSlot(0, {code: "600001", point: points[0]});
  assert.equal($("minute-cursor-time-text").textContent, "09:30");
  assert.ok(volumeNodes.every(row => row.cursor.x1 === x(0)), "auction and open use the same guide in every volume row");
  assert.match(volumeNodes[0].reading.textContent, /09:30 · 0 手/);
  context.showMinuteSlot(2, {code: "600002", point: other.points[1]});
  assert.equal($("minute-cursor-time-text").textContent, "09:32");
  context.showMinuteSlot(2);
  assert.equal($("minute-cursor-time-text").textContent, "09:32", "blank plot shows only time");
  assert.match(volumeNodes[0].reading.textContent, /09:32 · 2 手/);
  assert.match(volumeNodes[1].reading.textContent, /09:32 · 5 手/);
  context.state.minuteComparisons.get("600002").data = {...other, points: other.points.slice(0, 1)};
  context.showMinuteSlot(2);
  assert.match(volumeNodes[1].reading.textContent, /09:32 · 该分钟缺失/);
  assert.equal(volumeNodes[0].cursor.x1, volumeNodes[1].cursor.x1);
  volumeNodes = [];

  const stockCodesBeforeSectors = context.state.minuteCompareCodes;
  const indexDetail = (code, name, prices, status = "ok") => ({kind: "sector", source: "通达信行业分时", status,
    date: context.state.intradayDate, previous_close: 100, stock: {code: `sector:${code}`, name, provider: "tdx", category: "industry"},
    points: prices.map(([slot, price, volume]) => ({slot, time: `09:${30 + slot}`, price, volume, amount: null, average: null}))});
  const priceOnly = indexDetail("TDX880001", "行业<甲>", [[1, 100, null], [2, 110, null], [5, 105, null]], "partial");
  const withVolume = indexDetail("TDX880002", "行业乙", [[1, 101, 1000], [2, 102, null]]);
  const unavailable = {name: "行业丙", member: {provider: "tdx", category: "industry"}, loading: true};
  context.state.minuteCompareCodes = ["600001"];
  context.state.minuteSectorCodes = ["TDX880001", "TDX880002", "TDX880003"];
  context.state.minuteSectorComparisons = new Map([["TDX880001", {data: priceOnly}], ["TDX880002", {data: withVolume}], ["TDX880003", unavailable]]);
  context.refreshMinuteComparisonChart();
  const mixed = $("minute-chart").innerHTML;
  assert.equal($("minute-chart")["aria-busy"], "true");
  assert.equal($("minute-stock-title").textContent, "甲<测试>");
  assert.equal($("minute-stock-history").hidden, false, "one selected stock retains its profile alongside industries");
  assert.match(mixed, /data-minute-price-code="sector:TDX880001"[^>]+stroke-dasharray=/);
  assert.match(mixed, /data-minute-price-code="sector:TDX880002"/);
  assert.doesNotMatch(mixed, /data-minute-volume-row="sector:TDX880001"|NaN|Infinity/);
  assert.equal((mixed.match(/data-volume-code="sector:TDX880002"/g) || []).length, 1, "draw only verified sector volume bars");
  assert.doesNotMatch(markup, /minute-chart-legend|id="minute-show-average"/);
  assert.doesNotMatch(mixed, /minute-average-line/);
  assert.match($("minute-compare-legend").innerHTML, /行业&lt;甲&gt; · 通达信 · 行业指数（部分数据）/);
  assert.match($("minute-compare-legend").innerHTML, /行业丙 · 通达信 · 行业指数<\/span><span>读取中/);
  const [stockPlot, industryPlot] = context.state.minuteChartScale.priceSeries;
  assert.equal(industryPlot.vertices[0].slot, 1, "the source starts at its actual minute, without a synthetic opening price");
  assert.equal(industryPlot.vertices[1].y, stockPlot.vertices.at(-1).y, "index and stock returns normalize against their respective previous closes");
  assert.equal(industryPlot.vertices[2].move, true, "the index line does not interpolate missing minutes");
  const indexHit = context.minutePriceHit(industryPlot.vertices[2].x, industryPlot.vertices[2].y, 1, 1);
  assert.equal(indexHit.code, "sector:TDX880001");
  context.showMinuteSlot(5, indexHit);
  assert.match($("minute-hover").textContent, /行业<甲>.*点位 105\.00.*\+5\.00%/);
  assert.doesNotMatch($("minute-hover").textContent, /成交量|成交额|均价/);
  context.showMinuteSlot(1, {code: withVolume.stock.code, point: withVolume.points[0]});
  assert.match($("minute-hover").textContent, /点位 101\.00.*成交量 10 手/);
  assert.doesNotMatch($("minute-hover").textContent, /成交额|均价/);
  unavailable.loading = false;
  unavailable.error = "读取行业分时失败";
  context.refreshMinuteComparisonChart();
  assert.equal($("minute-chart")["aria-busy"], "false");
  assert.match($("minute-compare-legend").innerHTML, /行业丙 · 通达信 · 行业指数<\/span><span>读取失败/);
  assert.match($("minute-chart").innerHTML, /data-minute-price-code="600001"/);
  assert.equal($("minute-quote").hidden, false);
  context.state.minuteChartFocusCode = priceOnly.stock.code;
  context.renderMinuteChartHeading();
  assert.equal($("minute-quote").hidden, false, "sector focus reserves the stock quote's existing height");
  assert.equal($("minute-quote").classList["is-sector-focused"], true);
  context.state.minuteChartFocusCode = "";

  context.state.minuteCompareCodes = [];
  context.state.minuteSectorCodes = ["TDX880001"];
  context.refreshMinuteComparisonChart();
  assert.equal($("minute-stock-title").textContent, "行业<甲>");
  assert.equal($("minute-stock-shareholder-icon").innerHTML, "");
  assert.equal($("minute-stock-code").textContent, "TDX880001 · 通达信 · 行业指数");
  assert.equal($("minute-stock-history").hidden, true);
  assert.equal($("minute-stock-tags").innerHTML, "");
  assert.equal($("minute-stock-note").innerHTML, "");
  assert.match($("minute-quote").innerHTML, /105\.00 点/);
  assert.doesNotMatch($("minute-quote").innerHTML, /成交/);
  assert.doesNotMatch($("minute-chart").innerHTML, /minute-volume|09:25|minute-average-line/);
  context.showMinuteSlot(0);
  assert.equal($("minute-cursor-time-text").textContent, "09:30");

  context.state.minuteSectorCodes = ["TDX880001", "TDX880002"];
  context.refreshMinuteComparisonChart();
  assert.equal($("minute-stock-title").textContent, "板块指数分时");
  assert.match($("minute-chart").innerHTML, /data-minute-volume-row="sector:TDX880002"/);
  assert.doesNotMatch($("minute-chart").innerHTML, /data-minute-volume-scale=/);
  const openingSector = indexDetail("TDX880002", "行业乙", [[0, 101, 1000]]);
  context.state.minuteSectorComparisons.get("TDX880002").data = openingSector;
  const sectorVolumeReading = {}, sectorVolumeCursor = {toggleAttribute() {}, setAttribute() {}};
  volumeNodes = [{dataset: {minuteVolumeRow: openingSector.stock.code},
    querySelector: selector => selector === "[data-volume-reading]" ? sectorVolumeReading : sectorVolumeCursor}];
  context.showMinuteSlot(0);
  assert.equal(sectorVolumeReading.textContent, "09:30 · 10 手", "sector volume starts at the actual 09:30 minute without an auction");
  volumeNodes = [];
  context.state.minuteSectorCodes = ["TDX880003"];
  context.refreshMinuteComparisonChart();
  assert.match($("minute-chart").innerHTML, /暂无可用分时.*读取行业分时失败/);

  context.state.minuteCompareCodes = stockCodesBeforeSectors;
  context.state.minuteSectorCodes = [];
  context.state.minuteSectorComparisons = new Map();
  const withoutAuction = {...base, auction: {status: "unavailable", points: []}};
  draw(withoutAuction);
  assert.equal(context.state.minuteChartScale.priceSeries[0].vertices[0].time, "09:30");
  assert.equal(context.minuteDisplayPoint(withoutAuction, points[0]).volume, 100);
  const late = draw({...base, points: base.points.slice(1)});
  assert.match(late, /d="M70\.00,[\d.]+ M[\d.]+,[\d.]+" class="minute-compare-line"/);
  // A changed selection must not let a stale GET start a POST that aborts the new selection.
  context.state.meta.capabilities = {edit_tags: true};
  needsCollection.add("600003");
  const beforeCollect = requestLog.filter(r => r.url === "/api/intraday/collect").length;
  assert.equal(await context.requestMinuteData("2026-10-21", "600003", "intraday-stock", () => false), null);
  assert.equal(requestLog.filter(r => r.url === "/api/intraday/collect").length, beforeCollect);
  await context.requestMinuteData("2026-10-21", "600003", "intraday-stock");
  assert.equal(requestLog.filter(r => r.url === "/api/intraday/collect").length, beforeCollect + 1);
  context.state.meta.capabilities.edit_tags = false;
  needsCollection.add("600003");
  await context.requestMinuteData("2026-10-21", "600003", "intraday-stock");
  assert.equal(requestLog.filter(r => r.url === "/api/intraday/collect").length, beforeCollect + 1, "read-only browsing never starts collection");
  context.state.intradayData = {total: 501, rows: Array.from({length: 501}, (_, i) => ({code: String(600000 + i), name: `主板${i}`, boards: ({8: 4, 9: 3, 10: 1})[i] || 0, status: "missing"}))};
  context.state.minuteCompareCodes = ["600500"];
  $("minute-compare-search").value = "";
  context.renderMinuteList();
  assert.equal(compareNodes.length, 150, "selected stocks count toward the first bounded page");
  assert.match($("minute-stock-list").innerHTML, /向下滚动自动加载/);
  assert.doesNotMatch($("minute-stock-list").innerHTML, /<button[^>]+data-minute-more/, "loading the next page needs no button");
  assert.ok(!$("minute-stock-list").innerHTML.includes("0 板"));
  assert.ok(compareNodes.some(node => node.dataset.compareRow === "600500"));
  assert.deepEqual(compareNodes.slice(0, 4).map(node => node.dataset.compareRow), ["600500", "600008", "600009", "600010"], "an ordinary selected stock is pinned ahead of higher-board stocks");
  assert.match($("minute-stock-list").innerHTML, /剩余 351 只/, "remaining count excludes the pinned selection already displayed");
  $("minute-compare-search").value = "";
  context.state.minuteCompareCodes = ["600500", "600450"];
  context.renderMinuteList();
  assert.deepEqual(compareNodes.slice(0, 5).map(node => node.dataset.compareRow), ["600450", "600500", "600008", "600009", "600010"], "selected stocks are pinned with the remaining board priorities preserved");
  assert.match($("minute-stock-list").innerHTML, /剩余 351 只/);
  load('$("minute-stock-list").addEventListener("scroll"', '$("minute-stock-list").addEventListener("keydown"');
  const list = $("minute-stock-list"), scrollList = list.listeners.get("scroll"), beforeScrollRequests = requestLog.length;
  load('$("minute-stock-list").addEventListener("keydown"', '$("minute-stock-history").addEventListener');
  const navigate = list.listeners.get("keydown");
  const arrowDown = () => navigate({key: "ArrowDown", preventDefault() {},
    target: {closest: () => list.querySelector('[data-minute-compare="600450"]')}});
  arrowDown();
  assert.equal(focusedCode, "600008", "down moves two places in the compact grid");
  list.scrollHeight = 7000; list.clientHeight = 600; list.scrollTop = 5000;
  scrollList();
  assert.equal(compareNodes.length, 150, "scrolling within a page does not load the entire directory");
  list.scrollTop = 6350; focusedCode = "600008";
  scrollList();
  assert.equal(compareNodes.length, 300, "approaching the bottom adds one bounded batch including pinned selections");
  assert.equal(list.scrollTop, 6350, "paging restores the previous position after rebuilding the list");
  assert.equal(focusedCode, "600008", "paging preserves keyboard focus without scrolling back to the focused stock");
  assert.equal(list.querySelector('[data-minute-compare="600450"]').checked, true);
  assert.equal(list.querySelector('[data-minute-compare="600500"]').checked, true);
  list.scrollHeight = 14000;
  scrollList();
  assert.equal(compareNodes.length, 300, "the scroll event after restoring position cannot eagerly load the next batch");
  list.scrollTop = 13400; scrollList();
  list.scrollHeight = 21000; list.scrollTop = 20400; scrollList();
  assert.equal(compareNodes.length, 501);
  assert.equal(new Set(compareNodes.map(row => row.dataset.compareRow)).size, 501, "retained selections become normal rows without duplicates");
  assert.equal(list.querySelector("[data-minute-more]"), null, "the end has no load prompt");
  const finishedWrites = htmlWrites.get("minute-stock-list");
  scrollList();
  assert.equal(htmlWrites.get("minute-stock-list"), finishedWrites, "scrolling at the end stops adding pages");
  $("minute-compare-search").value = "主板1"; context.state.minuteListLimit = 150; context.renderMinuteList();
  list.scrollTop = 20400; scrollList();
  assert.equal(compareNodes.length, context.minuteRows().length, "a short search result stays complete without loading unrelated rows");
  assert.equal(requestLog.length, beforeScrollRequests, "scrolling expands cached candidates without fetching stock quotes or starting collection");
  $("minute-compare-search").value = "";
  // Unified checkboxes: selecting, hiding, restoring and ignoring late replies.
  context.state.intradayData = {rows, total: rows.length};
  context.clearMinuteStocks();
  assert.deepEqual(selected(), []);
  assert.equal($("minute-compare-count").textContent, "0");
  assert.equal($("minute-compare-clear").disabled, true);
  assert.equal($("minute-stock-history").hidden, true);
  assert.equal($("minute-quote").hidden, true);
  await context.loadIntraday();
  assert.deepEqual(selected(), [], "refresh preserves an explicitly cleared selection");
  await context.selectMinuteStock("600001", true);
  await context.selectMinuteStock("600002", true);
  await context.selectMinuteStock("600003", true);
  assert.equal($("minute-compare-count").textContent, "3");
  assert.ok(hasLine("600001"));
  const pinnedOrder = Array.from(context.minuteRows()).map(row => row.code);
  const beforeHide = requestLog.length;
  await context.selectMinuteStock("600001", false);
  assert.ok(hasLine("600002") && hasLine("600003"));
  assert.deepEqual(selected(), ["600002", "600003"]);
  assert.equal($("minute-compare-count").textContent, "3");
  assert.equal($("minute-compare-visible-count").textContent, "2");
  assert.deepEqual(Array.from(context.minuteRows()).map(row => row.code), pinnedOrder);
  const hiddenCard = compareNodes.find(row => row.dataset.compareRow === "600001");
  assert.equal(hiddenCard.querySelector("input").checked, false);
  assert.equal(hiddenCard.querySelector(".minute-compare-status").textContent, "已隐藏");
  assert.equal(hiddenCard.querySelector("[data-minute-remove]").hidden, false);
  assert.ok(!$("minute-chart").innerHTML.includes('data-minute-volume-row="600001"'));
  await context.selectMinuteStock("600001", true);
  assert.match($("minute-chart").innerHTML, /data-minute-price-code="600001"/);
  assert.deepEqual(requestLog.slice(beforeHide).map(({channel}) => channel), ["minute-sector-catalog", "minute-sector-catalog"],
    "hiding or showing a cached stock curve only refreshes the sector memberships");
  await context.selectMinuteStock("600003", false);
  assert.deepEqual(selected(), ["600002", "600001"]);
  assert.ok(!$("minute-chart").innerHTML.includes('data-minute-price-code="600003"'));
  await context.excludeMinuteStock("600003");
  assert.equal($("minute-compare-count").textContent, "2");
  assert.equal(context.state.minuteComparisons.has("600003"), false);
  await context.selectMinuteStock("600001", false);
  await context.selectMinuteStock("600002", false);
  assert.deepEqual(selected(), [], "unchecking the last stock restores the empty chart");
  assert.equal($("minute-compare-visible-count").textContent, "0");
  assert.equal($("minute-compare-clear").disabled, false);
  assert.equal(new URLSearchParams(location.search).get("minute_hidden"), "600001,600002");
  const emptyRenderer = context.emptyHTML;
  context.emptyHTML = (title, description) => title + description;
  await context.loadIntraday();
  assert.match($("minute-chart").innerHTML, /勾选左侧对比列表中的股票恢复显示/);
  context.emptyHTML = emptyRenderer;
  assert.deepEqual([...context.state.minuteHiddenCodes], ["600001", "600002"]);
  assert.equal($("minute-compare-count").textContent, "2");
  assert.equal($("minute-compare-visible-count").textContent, "0");
  let finishCleared;
  held = {code: "600001", promise: new Promise(done => finishCleared = done)};
  const clearedRequest = context.selectMinuteStock("600001", true);
  context.clearMinuteStocks();
  finishCleared(detail("600001"));
  await clearedRequest;
  held = null;
  assert.equal(context.state.minuteComparisons.size, 0, "a late response cannot restore a cleared stock");
  assert.ok(!location.search.includes("minute_code="));
  assert.equal(new URLSearchParams(location.search).has("minute_compare"), false, "clearing removes the comparison parameter");
  assert.ok(!location.search.includes("minute_hidden="));
  const normalRequest = context.request;
  const brokenOverview = {date: "2026-10-21", rows: [...rows, {code: "000001", name: "破板测试", boards: 0, stock_type: "broken"}], total: rows.length + 1, scope_note: "主板", broken_pool: {needs_collection: false}};
  context.state.tab = "intraday";
  context.state.intradayDate = "2026-10-21";
  context.state.intradayData = {...brokenOverview, broken_pool: {needs_collection: true}};
  context.state.meta.capabilities.edit_tags = true;
  let finishBroken, brokenPosts = 0;
  context.request = (url, channel, options) => {
    assert.equal(url, "/api/intraday/broken-pool");
    assert.equal(JSON.parse(options.body).date, "2026-10-21");
    brokenPosts++;
    return new Promise(done => finishBroken = done);
  };
  const pendingBroken = context.refreshMinuteBrokenPool();
  await context.refreshMinuteBrokenPool();
  assert.equal(brokenPosts, 1, "one selected day has only one in-flight metadata request");
  const oldOverview = context.state.intradayData;
  context.state.intradayDate = "2026-10-20";
  finishBroken(brokenOverview);
  await pendingBroken;
  assert.equal(context.state.intradayData, oldOverview, "a response for the previous date cannot reorder the new date");
  context.state.intradayDate = "2026-10-21";
  context.request = async () => {brokenPosts++; return brokenOverview;};
  $("minute-stock-list").scrollTop = 145;
  await context.refreshMinuteBrokenPool();
  assert.equal(context.state.intradayData, brokenOverview);
  assert.equal($("minute-stock-list").scrollTop, 145);
  assert.match($("minute-stock-list").innerHTML, /破板测试/);
  context.state.intradayData = {...brokenOverview, broken_pool: {needs_collection: true}};
  context.state.meta.capabilities.edit_tags = false;
  await context.refreshMinuteBrokenPool();
  assert.equal(brokenPosts, 2, "read-only viewing never collects metadata");
  context.request = normalRequest;
  const gem = {code: "300001", name: "创业样本", boards: 0, status: "partial"};
  timelineExtraRows = [gem];
  const pairDay = "2026-10-20";
  availableDates = ["2026-10-21", pairDay];
  $("minute-timeline-exclude-gem").checked = true;
  context.state.intradayPane = "compare";
  context.state.minuteCompareCodes = ["600001"];
  $("minute-compare-search").value = "上一次的搜索";
  await context.openMinuteMatchPair(pairDay, "600002", gem.code);
  assert.equal($("intraday-mainboard-tab")["aria-selected"], "true");
  assert.equal($("intraday-tabs").scrolled, true);
  assert.equal($("minute-compare-search").value, "");
  const pairParams = new URLSearchParams(location.search);
  assert.equal(pairParams.get("date"), pairDay);
  assert.equal(pairParams.has("minute_code"), false);
  assert.equal(pairParams.get("minute_compare"), `600002,${gem.code}`);
  assert.equal(pairParams.has("minute_tab"), false);
  assert.equal($("minute-compare-count").textContent, "2");
  assert.deepEqual(compareNodes.filter(row => row.querySelector("input").checked).map(row => row.dataset.compareRow), ["600002", gem.code]);
  assert.match($("minute-chart").innerHTML, /data-minute-price-code="300001"/);
  assert.match($("minute-chart").innerHTML, /data-minute-volume-row="600002"/);
  assert.match($("minute-chart").innerHTML, /data-minute-volume-row="300001"/);
  assert.ok(requestLog.some(({url}) => url.includes("date=2026-10-20&code=300001&cached_match=1")));
  timelineExtraRows = [];
  await context.changeMinuteDate("2026-10-21");
  assert.equal(new URLSearchParams(location.search).has("minute_match"), false);
  assert.equal(new URLSearchParams(location.search).get("minute_compare"), "600002");
  assert.equal($("minute-compare-count").textContent, "1");

  const boardDay = "2026-10-21";
  const member = (code, tags, boards) => ({code, name: code, tags, boards, status: "ok"});
  load('[["minute-tag-group", "minuteTagGroups"]', '$("minute-compare-search").addEventListener("input"');
  const chooseGroup = (id, value) => {
    const target = $(id);
    target.value = value;
    return target.listeners.get("change")({target});
  };
  const first = member("600811", ["食饮"], 2), second = member("600812", ["消费"], 1);
  const star = member("688813", ["消费"], 1), gemOnly = member("300814", ["科技"], 2);
  const broken = {...member("600815", ["消费"], 0), stock_type: "broken"};
  const unrelated = member("600816", ["科技"], 0), sameBoard = member("600817", ["科技"], 2);
  context.state.meta.tag_hierarchy = [{name: "食饮", parent: "消费"}];
  context.state.intradayData = {date: boardDay, rows: [first, second, broken, unrelated, sameBoard], total: 5};
  context.request = async (url, channel) => {
    assert.equal(channel, "minute-tag-groups");
    assert.match(url, /\/api\/date\?date=2026-10-21/);
    return {date: boardDay, data_status: "ok", rows: [first, second, star, gemOnly]};
  };
  await context.loadMinuteTagGroups();
  assert.match($("minute-tag-group").innerHTML, /消费 · 2 只/);
  assert.doesNotMatch($("minute-tag-group").innerHTML, /科技|食饮|独苗/);
  context.request = normalRequest;
  for (const row of [first, second, unrelated, sameBoard]) peerDetails.set(row.code, {...detail("600001", boardDay), stock: row});
  context.clearMinuteStocks();
  await context.selectMinuteStock(unrelated.code, true);
  $("minute-compare-search").value = unrelated.code;
  await chooseGroup("minute-tag-group", "消费");
  assert.equal($("minute-compare-search").value, "");
  assert.equal($("minute-compare-count").textContent, "3");
  assert.deepEqual(selected(), [unrelated.code, first.code, second.code]);
  assert.ok(compareNodes.filter(row => row.querySelector("input").checked).every(row => row.dataset.compareRow !== broken.code));
  const beforeRepeat = requestLog.length;
  await chooseGroup("minute-tag-group", "消费");
  assert.equal(requestLog.length, beforeRepeat, "applying the same tag again does not fetch checked stocks twice");
  await context.selectMinuteStock(second.code, false);
  assert.equal(context.state.minuteHiddenCodes.has(second.code), true);
  await chooseGroup("minute-tag-group", "消费");
  assert.equal(context.state.minuteHiddenCodes.has(second.code), false);
  assert.equal($("minute-compare-visible-count").textContent, "3");
  assert.deepEqual(requestLog.slice(beforeRepeat).map(({channel}) => channel), ["minute-sector-catalog", "minute-sector-catalog"],
    "hiding and restoring a stock in bulk retains its loaded minutes and refreshes the sector list");
  context.clearMinuteStocks();
  await chooseGroup("minute-tag-group", "消费");
  assert.deepEqual(selected(), [first.code, second.code]);
  assert.equal(new URLSearchParams(location.search).get("minute_compare"), "600811,600812");
  assert.match($("minute-chart").innerHTML, /data-minute-price-code="600812"/);

  const options = $("minute-board-group");
  assert.match(options.innerHTML, /批量勾选.*value="2">2 板 · 2 只.*value="1">首板 · 1 只/);
  assert.doesNotMatch(options.innerHTML, /value="0"/);
  await context.selectMinuteStock(first.code, false);
  $("minute-compare-search").value = second.code;
  const beforeBoard = requestLog.length;
  await chooseGroup("minute-board-group", "2");
  assert.deepEqual(selected(), [second.code, first.code, sameBoard.code], "a board choice adds exactly that tier and restores hidden members");
  assert.equal($("minute-compare-search").value, "");
  assert.equal(options.value, "");
  assert.ok(hasLine(first.code) && hasLine(sameBoard.code));
  assert.equal(context.state.minuteHiddenCodes.has(first.code), false);
  assert.deepEqual(requestLog.slice(beforeBoard).map(({channel}) => channel).sort(), [
    `minute-compare-${sameBoard.code}`, "minute-sector-catalog",
  ].sort());
  const afterBoard = requestLog.length;
  await chooseGroup("minute-board-group", "2");
  assert.equal(requestLog.length, afterBoard, "reselecting the tier does not fetch its checked stocks again");
  context.state.intradayData = {date: boardDay, rows: [broken, unrelated], total: 2};
  context.renderMinuteList();
  assert.equal(options.disabled, true);
  assert.match(options.innerHTML, /当日暂无涨停梯队/);

  load('$("minute-sector-search").addEventListener', '$("minute-stock-list").addEventListener("change"');
  const industryList = $("minute-sector-list"), selectedIndustries = () => Array.from(context.state.minuteSectorCodes);
  context.state.minuteCompareCodes = ["600001"];
  context.state.minuteHiddenCodes = new Set();
  await context.loadIntraday({day: boardDay});
  const sectorSearch = $("minute-sector-search");
  const search = value => { sectorSearch.value = value; sectorSearch.listeners.get("input")(); };
  const sectorChoices = () => sectorNodes.map(node => node.dataset.minuteSector);
  const checkSector = code => {
    const sector = sectorNodes.find(node => node.dataset.minuteSector === code);
    sector.checked = true;
    return industryList.listeners.get("change")({target: sector});
  };
  assert.ok(!/id="minute-sector-(?:concept|industry)"/.test(markup), "concept and industry toggle buttons are removed");
  const searchInput = markup.match(/<input\b[^>]*\bid="minute-sector-search"[^>]*>/g) || [];
  assert.equal(searchInput.length, 1, "the unified catalogue has one search input");
  assert.match(searchInput[0], /placeholder="[^"]*指数代码"/);
  assert.doesNotMatch(searchInput[0], /placeholder="[^"]*(?:概念|行业)/);
  const sources = () => requestLog.filter(({channel}) => channel === "minute-sector-catalog")
    .map(({url}) => new URL(url, "http://localhost").searchParams);
  const requestedStocks = () => sources().at(-1).get("codes").split(",").sort();
  assert.equal($("minute-sector-panel").hidden, false);
  assert.doesNotMatch(markup, /id="minute-sector-stock"/);
  assert.equal(sources().at(-1).get("date"), boardDay);
  assert.deepEqual(requestedStocks(), ["600001"]);
  assert.deepEqual(sectorChoices().sort(), [lithium.code, technology.code].sort(),
    "the sidebar lists the checked stock's memberships");
  assert.equal($("minute-sector-count").textContent, "2");
  const beforeIndustryRequests = stockRequests;
  search("同花顺 新能源电池");
  assert.deepEqual(sectorChoices(), [lithium.code], "provider and aliases are searchable together");
  assert.match(industryList.innerHTML, /THS885710.*概念指数.*覆盖 1 只/s);
  await checkSector(lithium.code);
  assert.ok(hasLine("600001") && hasLine(`sector:${lithium.code}`));
  assert.match($("minute-compare-legend").innerHTML, /同花顺公开分钟分时.*锂电池 · 同花顺 · 概念指数/s);
  assert.equal(new URLSearchParams(location.search).get("minute_sectors"), lithium.code);
  search("同花顺 行业");
  assert.deepEqual(sectorChoices(), [technology.code], "the single search matches industry keywords within memberships");
  assert.equal($("minute-sector-count").textContent, "1 / 2");
  assert.match(industryList.innerHTML, /THS881101.*行业指数.*覆盖 1 只/s);
  search("881101");
  assert.deepEqual(sectorChoices(), [technology.code]);
  await checkSector(technology.code);
  assert.deepEqual(selectedIndustries(), [lithium.code, technology.code]);
  assert.deepEqual(selected(), ["600001"], "a sector adds a curve without changing stock selection");
  assert.equal(stockRequests, beforeIndustryRequests, "selecting sectors fetches no stock detail");
  assert.ok(hasLine(`sector:${lithium.code}`) && hasLine(`sector:${technology.code}`));
  assert.match($("minute-compare-legend").innerHTML, /行业丁 · 同花顺 · 行业指数/);
  assert.equal(new URLSearchParams(location.search).get("minute_sectors"), `${lithium.code},${technology.code}`);
  search("");
  assert.deepEqual(sectorChoices().sort(), [lithium.code, technology.code].sort());
  await context.selectMinuteStock("600002", true);
  assert.deepEqual(requestedStocks(), ["600001", "600002"]);
  assert.deepEqual(sectorChoices(), [lithium.code, solid.code, technology.code],
    "the common sector ranks above sectors in either stock alone");
  assert.match(industryList.innerHTML, /锂电池.*?覆盖 2 只.*?固态电池.*?覆盖 1 只/s,
    "the rows tell users how many checked stocks each sector covers");
  assert.equal($("minute-sector-count").textContent, "3", "shared memberships appear only once");
  assert.deepEqual(selectedIndustries(), [lithium.code, technology.code], "adding a stock keeps checked sectors in the union");
  assert.ok(hasLine("600001") && hasLine("600002"));
  assert.ok(hasLine(`sector:${lithium.code}`) && hasLine(`sector:${technology.code}`));
  assert.ok(!hasLine(`sector:${solid.code}`), "new memberships are not overlaid automatically");
  assert.equal(new URLSearchParams(location.search).get("minute_sector_stock"), null, "no individual stock is focused");

  sectorDetailResponse = (date, code) => ({...industryDetail(date, code), points: [], previous_close: null, status: "missing", note: "所选日未提供分时"});
  await checkSector(solid.code);
  assert.doesNotMatch($("minute-chart").innerHTML, /data-minute-price-code="sector:THS886032"/);
  assert.match($("minute-compare-legend").innerHTML, /所选日未提供分时.*固态电池 · 同花顺 · 概念指数<\/span><span>暂无分时/s);
  assert.deepEqual(selected(), ["600001", "600002"], "selecting a concept leaves the stocks in place");
  sectorDetailResponse = industryDetail;
  await context.selectMinuteStock("600002", false);
  assert.deepEqual(requestedStocks(), ["600001"], "unchecked stocks are omitted from the memberships request");
  assert.deepEqual(sectorChoices().sort(), [lithium.code, technology.code].sort());
  assert.deepEqual(selectedIndustries(), [lithium.code, technology.code], "unchecking a stock prunes its exclusive sector only");
  assert.ok(hasLine(`sector:${lithium.code}`) && hasLine(`sector:${technology.code}`));
  assert.equal(new URLSearchParams(location.search).get("minute_sectors"), `${lithium.code},${technology.code}`);
  await context.selectMinuteStock("600002", true);
  $("minute-sector-clear").listeners.get("click")();
  assert.deepEqual(selectedIndustries(), [], "clearing sectors leaves both stock lines selected");
  assert.deepEqual(selected(), ["600001", "600002"]);

  context.state.minuteSectorCodes = [lithium.code, solid.code, industry.code];
  await context.loadIntraday({day: boardDay});
  assert.deepEqual(selectedIndustries(), [lithium.code, solid.code], "restored overlays require membership in at least one checked stock");
  assert.ok(hasLine(`sector:${lithium.code}`) && hasLine(`sector:${solid.code}`));
  assert.ok(!hasLine(`sector:${industry.code}`));

  let finishOldCatalog;
  sectorCatalogResponse = (date, codes) => date === pairDay
    ? new Promise(resolve => { finishOldCatalog = () => resolve(industryCatalog(date, codes)); })
    : industryCatalog(date, codes);
  const oldCatalog = context.changeMinuteDate(pairDay);
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(finishOldCatalog, "the prior date started its membership request");
  await context.changeMinuteDate(boardDay);
  finishOldCatalog();
  await oldCatalog;
  assert.equal(context.state.minuteSectorCatalog.date, boardDay, "a late membership response cannot restore another date");
  assert.deepEqual(sectorChoices(), [lithium.code, solid.code, technology.code]);

  await context.selectMinuteStock("600002", false);
  let finishOldSelection;
  sectorCatalogResponse = (date, codes) => codes.length === 2
    ? new Promise(resolve => { finishOldSelection = () => resolve(industryCatalog(date, codes)); })
    : industryCatalog(date, codes);
  const oldSelection = context.selectMinuteStock("600002", true);
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(finishOldSelection, "the prior selection started its membership request");
  await context.selectMinuteStock("600002", false);
  finishOldSelection();
  await oldSelection;
  assert.deepEqual(Array.from(context.state.minuteSectorCatalog.codes), ["600001"], "a late same-day response cannot replace current memberships");
  assert.deepEqual(sectorChoices().sort(), [lithium.code, technology.code].sort());

  await checkSector(lithium.code);
  assert.ok(hasLine(`sector:${lithium.code}`));
  context.clearMinuteStocks();
  assert.deepEqual(selected(), []);
  assert.deepEqual(selectedIndustries(), []);
  assert.equal($("minute-sector-panel").hidden, true);
  assert.ok(!hasLine(`sector:${lithium.code}`));

  console.log("Grouped volumes, shared scale, independent auction points, no double counting, missing auctions, on-demand POST races/read-only guards and bounded stock lists: passed.");
  console.log("Minute calendar: full calendar navigation, selected-date-only collection, retained selections, non-trading day guards and cache reuse: passed.");
  console.log("Multi-stock comparison: return-normalized paths, multiple peers, separate requests, independent series, selected-node stability, missing data, errors and date/cancellation races: passed.");
  console.log("Minute loading: stable list nodes/scroll, retained charts and failed series, duplicate selection and stale replies: passed.");
  console.log("Sector picker: ranked overlaps across checked stocks, overlay retention and pruning, and stale responses: passed.");
})().catch(error => {console.error(error); process.exitCode = 1;});

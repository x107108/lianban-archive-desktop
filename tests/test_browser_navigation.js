// Exercise real route loaders against a browser-like back/forward stack.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const elements = new Map(), listeners = new Map(), entries = ["/"], visits = [], requests = [];
const storage = new Map(), storageWrites = [];
const storageKey = key => "limit-up-archive.stock-filter." + key;
const location = {pathname: "/", search: ""};
let index = 0, replacements = 0, renderedDate = null, pendingStock = null, pendingDate = null;
const stocks = {"600668": "尖峰集团", "000530": "冰山冷热", "600802": "福建水泥"};
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    value: "", hidden: false, checked: false, textContent: "", innerHTML: "",
    classList: {toggle() {}}, setAttribute(name, value) {this[name] = value;},
    addEventListener(type, listener) { listeners.set(`${id}:${type}`, listener); },
    focus() {this.focused = true;}, scrollIntoView(options) {this.scrollOptions = options;},
    removeAttribute(name) {delete this[name];}, setCustomValidity() {}, querySelector() {return null;}, querySelectorAll() {return [];}
  });
  return elements.get(id);
}
function readLocation(url) {
  const parsed = new URL(url, "http://localhost");
  location.pathname = parsed.pathname;
  location.search = parsed.search;
}
const groupingButton = element("group-code");
groupingButton.dataset = {grouping: "code"};
const context = vm.createContext({
  URLSearchParams, location, $: element,
  state: {tab: "date", requests: {}, meta: {latest_date: "2026-10-16", dates: ["2026-10-15", "2026-10-16"],
    minute_dates: ["2026-10-15", "2026-10-16", "2026-10-21"], capabilities: {abnormal: true, local_storage: true}}},
  abnormalPage: {
    restore(params, date) {this.date = date; this.pane = params.get("abnormal_tab") || "metrics";},
    urlParams(params) {
      params.set("view", "abnormal");
      params.set("date", this.date);
      if (this.pane !== "metrics") params.set("abnormal_tab", this.pane);
    },
    async load() {},
    leave() {}
  },
  history: {
    pushState(_a, _b, url) {entries.splice(++index); entries.push(url); readLocation(url);},
    replaceState(_a, _b, url) {entries[index] = url; replacements++; readLocation(url);}
  },
  document: {documentElement: {classList: {toggle() {}}}, querySelectorAll: () => [groupingButton]},
  localStorage: {getItem: key => storage.get(key) || null, setItem(key, value) {storage.set(key, value); storageWrites.push(key);}},
  window: {addEventListener(type, listener) {listeners.set(type, listener);}, scrollTo() {}},
  hideSuggestions() {}, hideBlacklistSuggestions() {}, clearError() {}, setStats() {}, loadShareholderAlerts() {},
  updateDateNavigation() {}, renderStockProfile() {}, renderDateLeaders() {},
  async loadIntraday() {context.state.intradayRestored = [...(context.state.minuteCompareCodes || [])];},
  async loadSeven() {},
  async loadStorageSettings() {},
  async loadTagManager() {context.setView("tags"); context.state.restoredTag = context.state.tagManagerName;},
  renderRelationships() {}, loadRelationHistory() {}, renderChart: () => "chart", renderStockCycles: () => "cycles",
  renderDate(data) {
    renderedDate = data;
    element("date-result-count-up").textContent = String(data.rows.length);
    element("date-table-area").setAttribute("aria-busy", "false");
  },
  renderDateDetails() {groupingButton.setAttribute("aria-pressed", String(context.state.grouping === "code"));},
  renderBlacklist(data) {context.state.blacklistData = data;}, updateBlacklistControls() {}, blacklistError() {},
  loadingHTML: () => "loading", emptyHTML: () => "empty", textValue: value => String(value),
  rememberStock(stock) {visits.push(stock.code);}, showError(error) {throw error;},
  request: async (url, channel) => {
    requests.push({url, channel});
    if (channel === "stock") {
      const code = new URL(url, "http://localhost").searchParams.get("code");
      if (pendingStock?.code === code) return pendingStock.promise;
      return {stock: {code, name: stocks[code]}, rows: [{date: "2026-10-16"}], stats: {}};
    }
    if (channel === "date") return pendingDate || {date: element("trade-date").value, query: url, rows: []};
    if (channel === "blacklist") return {rows: [], total: 0};
    throw Error(`Unexpected request: ${url}`);
  }
});
function load(from, to) {vm.runInContext(source.slice(source.indexOf(from), source.indexOf(to)), context);}
vm.runInContext(fs.readFileSync(require.resolve("../web/personal-preferences.js"), "utf8"), context);
context.PersonalPreferences.initialize(false);
load("function updateURL", "function canEditBlacklist");
load("async function loadBlacklist", "function hideBlacklistSuggestions");
load("function getDateQuery", "async function loadDate");
load("async function loadDate", "function renderDate");
load("function chooseStock", "function renderStockProfile");
load("function renderStock(data)", "function relationStockButton");
load("function returnToDate", "function runQuery");
load("function setRelationFilters", "function relationPeerRowsHTML");
load("async function restoreFromURL", "async function initialize");
vm.runInContext(source.split(/\r?\n/).find(line => line.startsWith('window.addEventListener("popstate"')), context);
vm.runInContext(source.split(/\r?\n/).find(line => line.includes('addEventListener("storage", syncStockFilter)')), context);
load("for (const [param, field, id] of STOCK_FILTERS) {", '["close-tags", "cancel-tags"].forEach');
load('$("nav-search").addEventListener', '$("nav-blacklist").addEventListener');
load('document.querySelectorAll("[data-grouping]").forEach(button => button.addEventListener', '$("date-detail-tabs").addEventListener');
async function traverse(offset) {
  assert.ok(index + offset >= 0 && index + offset < entries.length);
  index += offset;
  readLocation(entries[index]);
  await listeners.get("popstate")();
}
async function openStock(code) {
  context.chooseStock({code, name: stocks[code]}, false);
  await context.loadStock();
}
(async () => {
  await context.restoreFromURL();
  assert.equal(entries.length, 1, "initial URL normalization replaces the current visit");
  assert.equal(replacements, 1);
  assert.equal(location.search, "?date=2026-10-16");
  readLocation("/?date=2026-10-16&exclude_st=1");
  await context.restoreFromURL();
  assert.equal(location.search, "?date=2026-10-16");
  assert.equal(element("exclude-st").checked, true);
  assert.equal(element("exclude-star").checked, true, "STAR Market stocks are hidden before a preference is saved");
  assert.equal(element("exclude-bse").checked, true, "Beijing stocks are hidden before a preference is saved");
  assert.equal(element("relation-exclude-bse").checked, true);
  assert.equal(new URL(renderedDate.query,"http://localhost").searchParams.get("exclude_bse"), "1");
  assert.equal(new URL(renderedDate.query,"http://localhost").searchParams.get("exclude_star"), "1");
  assert.deepEqual(storageWrites, [storageKey("exclude_st")], "a legacy archive URL can fill a missing local preference");
  const star = element("exclude-star");
  star.checked = false;
  listeners.get("exclude-star:change")({target: star});
  await context.restoreFromURL();
  assert.equal(star.checked, false);
  assert.equal(new URL(renderedDate.query,"http://localhost").searchParams.get("exclude_star"), "0");
  assert.equal(element("exclude-bse").checked, true);
  assert.match(storage.get(storageKey("exclude_star")), /^0:\d+$/);
  storageWrites.length = 0;
  for (const filter of ["exclude_st", "exclude_gem", "relation_exclude_st", "relation_exclude_gem", "relation_exclude_latest"]) {
    storage.set(storageKey(filter), "1:100");
  }
  context.history.replaceState(null, "", "/?date=2026-10-16&layout=pinyin");
  await context.restoreFromURL();
  const dailyURL = entries[index], dailyIndex = index;
  assert.equal(dailyURL, "/?date=2026-10-16&layout=pinyin");
  await openStock("600668");
  assert.equal(location.search, "?date=2026-10-16&code=600668");
  const firstStockIndex = index;
  await openStock("000530");
  assert.equal(location.search, "?date=2026-10-16&code=000530");
  assert.equal(index, firstStockIndex + 1, "one entry per stock, despite loading and rendering URL updates");
  const length = entries.length, recentVisits = [...visits];
  await context.loadStock({remember: false});
  assert.equal(entries.length, length, "background refreshes do not add visits");
  await traverse(-1);
  assert.equal(element("stock-name-label").textContent, "尖峰集团");
  assert.equal(element("stock-search").value, "尖峰集团 600668");
  assert.equal(element("relation-exclude-st").checked, true);
  assert.equal(element("relation-exclude-gem").checked, true);
  assert.equal(element("relation-exclude-latest").checked, true);
  assert.equal(location.search, "?date=2026-10-16&code=600668", "navigation keeps saved filters out of stock URLs");
  assert.equal(element("stock-view").hidden, false);
  assert.equal(element("date-view").hidden, true);
  assert.deepEqual(visits, recentVisits, "history traversal does not reorder recent stocks");
  await traverse(1);
  assert.equal(element("stock-name-label").textContent, "冰山冷热");
  assert.equal(entries.length, length, "back and forward never add visits");
  await traverse(-1);
  await traverse(-1);
  assert.equal(index, dailyIndex);
  assert.equal(entries[index], dailyURL);
  assert.equal(context.state.tab, "date");
  assert.equal(context.state.selectedStock, null);
  assert.equal(element("stock-search").value, "");
  assert.equal(context.state.grouping, "pinyin");
  assert.equal(element("exclude-st").checked, true);
  assert.equal(element("exclude-gem").checked, true);
  assert.ok(!new URL(renderedDate.query, "http://localhost").searchParams.has("boards") && renderedDate.query.includes("exclude_gem=1"));
  await traverse(1);
  await context.loadBlacklist();
  assert.equal(context.state.tab, "blacklist");
  assert.equal(location.search, "?view=blacklist");
  assert.equal(element("blacklist-view").hidden, false);
  await traverse(-1);
  assert.equal(element("stock-name-label").textContent, "尖峰集团");
  await traverse(1);
  assert.equal(context.state.tab, "blacklist");
  assert.equal(element("search-workspace").hidden, true);
  await traverse(-1);
  element("trade-date").value = "2026-10-15";
  context.returnToDate();
  await traverse(-1);
  assert.equal(context.state.tab, "stock");
  assert.equal(element("trade-date").value, "2026-10-16");
  await traverse(1);
  assert.equal(context.state.tab, "date");
  assert.equal(element("trade-date").value, "2026-10-15");
  assert.equal(context.state.excludeGEM, true);

  // A slower stock response must not undo a newer back action or erase forward history.
  pendingStock = {code: "600802"};
  pendingStock.promise = new Promise(resolve => {pendingStock.resolve = resolve;});
  context.chooseStock({code: "600802", name: stocks["600802"]}, false);
  const slowLoad = context.loadStock();
  await traverse(-1);
  const restoredURL = entries[index], count = entries.length;
  pendingStock.resolve({stock: {code: "600802", name: stocks["600802"]}, rows: [{date: "2026-10-16"}]});
  await slowLoad;
  assert.equal(context.state.tab, "date");
  assert.equal(location.pathname + location.search, restoredURL);
  assert.equal(entries.length, count);
  await openStock("000530");
  assert.ok(!entries.slice(index + 1).length, "a new visit after back replaces only the forward branch");
  assert.ok(!entries.some(url => url.includes("code=600802")));
  context.state.grouping = "code";
  context.returnToDate();
  await context.loadDate();
  assert.ok(location.search.includes("layout=code"));
  await openStock("600668");
  await traverse(-1);
  assert.equal(context.state.tab, "date");
  assert.equal(context.state.grouping, "code", "back restores the code grouping");
  await traverse(1);
  assert.equal(context.state.grouping, "code", "forward retains code grouping on stock detail");
  assert.equal(context.state.selectedStock.code, "600668");
  context.state.intradayDate = "2026-10-21";
  context.state.minuteCompareCodes = ["603278", "300296", "002929"];
  context.setView("intraday");
  const comparedURL = entries[index];
  context.state.minuteCompareCodes = ["300296"];
  context.state.minuteSectorCodes = ["TDX880471", "THS886032"];
  context.updateURL();
  const comparedCount = entries.length;
  await traverse(-1);
  assert.equal(entries[index], comparedURL);
  assert.equal(context.state.tab, "intraday");
  assert.deepEqual(Array.from(context.state.intradayRestored), ["603278", "300296", "002929"]);
  assert.deepEqual(Array.from(context.state.minuteSectorCodes), []);
  await traverse(1);
  assert.deepEqual(Array.from(context.state.intradayRestored), ["300296"]);
  assert.deepEqual(Array.from(context.state.minuteSectorCodes), ["TDX880471", "THS886032"], "forward traversal restores both providers separately from stocks");
  assert.equal(entries.length, comparedCount, "comparison history traversal does not add visits");
  readLocation("/?date=2026-10-21&view=intraday&minute_code=603278&minute_compare=300296,300296,bad,002929");
  await context.restoreFromURL();
  assert.deepEqual(Array.from(context.state.intradayRestored), ["603278", "300296", "002929"], "restore sanitizes peer codes and removes duplicates");
  readLocation("/?date=2026-10-21&view=intraday&minute_code=603278&minute_compare=002929&minute_hidden=600185,600185,bad,002929,603278");
  await context.restoreFromURL();
  assert.deepEqual([...context.state.minuteHiddenCodes], ["600185"], "the restored hidden list is disjoint from visible stocks");
  readLocation("/?date=2026-10-21&view=intraday&minute_hidden=600185");
  await context.restoreFromURL();
  assert.deepEqual(Array.from(context.state.minuteCompareCodes), [], "a link with every stock hidden keeps the chart empty");
  assert.deepEqual(Object.fromEntries(new URLSearchParams(location.search)),
    {date: "2026-10-21", view: "intraday", minute_hidden: "600185"});
  readLocation("/?date=2026-10-21&view=intraday&minute_compare=");
  await context.restoreFromURL();
  assert.deepEqual(Array.from(context.state.minuteCompareCodes), [], "a cleared comparison remains empty");
  assert.deepEqual(Object.fromEntries(new URLSearchParams(location.search)), {date: "2026-10-21", view: "intraday"});
  readLocation("/?date=2026-10-21&view=intraday&minute_sectors=TDX880471,tdx880471,bad%21,TDX880400,ths885710,THS886032");
  await context.restoreFromURL();
  assert.deepEqual(Array.from(context.state.minuteSectorCodes), ["TDX880471", "TDX880400", "THS885710", "THS886032"]);
  assert.deepEqual(Array.from(context.state.minuteCompareCodes), [], "an industry-only link does not select a default stock");
  assert.deepEqual(Object.fromEntries(new URLSearchParams(location.search)),
    {date: "2026-10-21", view: "intraday", minute_sectors: "TDX880471,TDX880400,THS885710,THS886032"});
  readLocation("/?date=2026-10-21&view=intraday");
  await context.restoreFromURL();
  assert.deepEqual(Array.from(context.state.minuteCompareCodes), [], "a fresh link supplies no selected stock");
  context.state.tagManagerName = "机器人";
  context.setView("tags");
  const tagURL = entries[index];
  assert.deepEqual(Object.fromEntries(new URL(tagURL, "http://localhost").searchParams), {view: "tags", tag: "机器人"});
  context.setView("date");
  await traverse(-1);
  assert.equal(context.state.tab,"tags");
  assert.equal(context.state.restoredTag,"机器人");
  assert.equal(element("tag-management-view").hidden,false);
  assert.equal(element("search-workspace").hidden,true);
  await traverse(1);
  assert.equal(context.state.tab,"date");
  assert.equal(element("tag-management-view").hidden,true);
  // Exercise the actual sidebar click handler, not only direct route loaders.
  context.state.selectedStock = null;
  context.state.tagManagerName = "机器人";
  const selectedDate = element("trade-date").value;
  await context.loadTagManager();
  const managerURL = entries[index];
  const managerIndex = index;
  listeners.get("nav-search:click")();
  await Promise.resolve();
  assert.equal(context.state.tab,"date","search leaves tag management and opens the daily search workspace");
  assert.equal(element("search-workspace").hidden,false);
  assert.equal(element("tag-management-view").hidden,true);
  assert.equal(element("nav-search")["aria-current"],"page");
  assert.equal(element("stock-search").focused,true);
  assert.equal(element("search-workspace").scrollOptions.block,"center");
  assert.equal(element("trade-date").value,selectedDate);
  assert.ok(!location.search.includes("view=tags") && !location.search.includes("tag="));
  assert.equal(index,managerIndex+1,"leaving management creates exactly one search visit");
  await traverse(-1);
  assert.equal(entries[index],managerURL);
  assert.equal(context.state.tab,"tags");
  await traverse(1);
  assert.equal(context.state.tab,"date");
  await openStock("600668");
  const priorVisits = [...visits];
  await context.loadTagManager();
  listeners.get("nav-search:click")();
  await Promise.resolve();
  assert.equal(context.state.tab,"stock","search restores the previously selected stock when entered from its detail");
  assert.equal(context.state.selectedStock.code,"600668");
  assert.deepEqual(visits,priorVisits,"returning through the sidebar does not add a recent-stock visit");
  readLocation("/?date=2026-10-15&boards=2&layout=region&exclude_st=1&exclude_gem=1");
  await context.restoreFromURL();
  assert.equal(new URLSearchParams(location.search).has("boards"), false, "legacy links cannot retain an invisible height restriction");
  assert.equal(new URL(renderedDate.query, "http://localhost").searchParams.has("boards"), false);
  assert.equal(context.state.grouping, "region");
  assert.equal(element("exclude-st").checked, true);
  assert.equal(element("exclude-gem").checked, true);
  let resolveDate;
  pendingDate = new Promise(resolve => { resolveDate = resolve; });
  element("trade-date").value = "2026-10-16";
  const priorDate = renderedDate;
  const nextDate = context.loadDate();
  assert.equal(element("date-result-count-up").textContent, "—", "new date cannot display the old count while loading");
  assert.equal(element("date-table-area")["aria-busy"], "true");
  listeners.get("group-code:click")();
  assert.equal(groupingButton["aria-pressed"], "true", "layout updates even while the new date loads");
  assert.equal(renderedDate, priorDate);
  assert.equal(element("date-result-count-up").textContent, "—", "switching layout cannot restore the old date count");
  resolveDate({rows: [{}, {}]});
  await nextDate;
  assert.equal(element("date-result-count-up").textContent, "2");
  let surfaced;
  context.showError = error => { surfaced = error.message; };
  element("trade-date").value = "2026-10-15";
  pendingDate = Promise.reject(new Error("日期查询失败"));
  context.window.scrollTo = () => {};
  await context.loadDate({quiet: true});
  assert.equal(surfaced, "日期查询失败", "a background trigger must report an error when the selected date has no displayed data");
  assert.equal(element("date-table-area")["aria-busy"], "false");

  pendingDate = null;
  storage.delete(storageKey("exclude_gem"));
  storage.set(storageKey("exclude_st"), "1:100");
  storage.set(storageKey("relation_exclude_st"), "1:100");
  storage.set(storageKey("relation_exclude_gem"), "1:100");
  storage.set(storageKey("relation_exclude_latest"), "1:100");
  const stockURL = "?date=2026-10-15&code=600668";
  readLocation("/?date=2026-10-15&view=intraday&exclude_st=0&relation_exclude_gem=0");
  await context.restoreFromURL();
  const filters = () => new URLSearchParams(location.search);
  assert.equal(element("exclude-st").checked, true, "saved preferences win over an old intraday link");
  assert.equal(element("relation-exclude-st").checked, true, "an old link missing a filter reads saved preferences");
  assert.equal(element("relation-exclude-gem").checked, true);
  assert.equal(element("relation-exclude-latest").checked, true);
  assert.deepEqual(Object.fromEntries(filters()), {date: "2026-10-15", view: "intraday"});
  assert.equal(context.stockDetailHref("2026-10-15", "600668"), stockURL);
  assert.equal(storage.get(storageKey("exclude_st")), "1:100");
  assert.deepEqual(storageWrites, [], "a legacy URL cannot replace existing saved preferences");

  const currentEntry = index, previousCount = entries.length;
  const sync = (name, value) => {
    const key = storageKey(name);
    storage.set(key, value);
    listeners.get("storage")({key, newValue: value});
  };
  sync("exclude_st", "1:200");
  sync("relation_exclude_st", "0:200");
  assert.equal(index, currentEntry);
  assert.equal(entries.length, previousCount, "cross-tab changes update the current entry without navigating");
  assert.deepEqual(Object.fromEntries(filters()), {date: "2026-10-15", view: "intraday"});
  assert.equal(element("exclude-st").checked, true);
  assert.equal(element("relation-exclude-st").checked, false);
  assert.equal(context.stockDetailHref("2026-10-15", "600668"), stockURL, "cross-tab preference changes cannot lengthen a detail link");
  assert.equal(context.state.tab, "intraday");
  context.history.pushState(null, "", "/" + stockURL + "&exclude_st=0&exclude_gem=1&relation_exclude_st=1");
  await context.restoreFromURL();
  assert.equal(location.search, stockURL);
  assert.equal(element("exclude-st").checked, true, "saved preferences win over old stock links");
  assert.equal(element("relation-exclude-st").checked, false);
  assert.equal(element("exclude-gem").checked, true, "a legacy value fills an unset local preference");
  assert.deepEqual(storageWrites, [storageKey("exclude_gem")]);
  assert.match(storage.get(storageKey("exclude_gem")), /^1:\d+$/);
  storageWrites.length = 0;
  await traverse(-1);
  assert.equal(element("exclude-st").checked, true);
  assert.equal(element("relation-exclude-st").checked, false);
  await traverse(1);
  assert.equal(location.search, stockURL);
  assert.equal(element("exclude-gem").checked, true, "the compact address restores the imported preference");
  assert.equal(element("relation-exclude-st").checked, false);
  assert.deepEqual(storageWrites, [], "restoring the compact address does not write saved preferences again");
  let relationRefreshes = 0, dateCutoffRefreshes = 0;
  context.renderPeerSelection = ({resetScroll}) => { assert.equal(resetScroll, true); relationRefreshes++; };
  context.loadRelationHistory = () => { dateCutoffRefreshes++; };
  context.state.relationships = {};
  sync("relation_exclude_st", "1:201");
  sync("relation_exclude_latest", "0:201");
  assert.equal(context.state.relationExcludeST, true);
  assert.equal(context.state.relationExcludeLatest, false);
  assert.equal(relationRefreshes, 1, "an open detail immediately refilters related stocks");
  assert.equal(dateCutoffRefreshes, 1, "changing the latest-date cutoff reloads that relation history");
  assert.equal(location.search, stockURL, "cross-tab updates keep the detail address compact");

  readLocation("/?date=2026-10-15&exclude_st=0&relation_exclude_gem=0");
  await context.restoreFromURL();
  const gem = element("exclude-gem");
  gem.checked = false;
  const currentDateVisits = entries.length;
  const previousRows = context.state.dateData;
  const area = element("date-table-area");
  area.innerHTML = "当日明细";
  let board = {scrollLeft: 210};
  area.querySelector = () => board;
  context.window.scrollY = 410;
  context.window.scrollTo = ({top}) => { context.window.scrollY = top; };
  context.updateIndustryNavigation = () => {};
  const render = context.renderDate;
  context.renderDate = data => { render(data); context.window.scrollY = 0; board = {scrollLeft: 0}; };
  let finishGem, finishST;
  pendingDate = new Promise(resolve => { finishGem = resolve; });
  listeners.get("exclude-gem:change")({target: gem});
  assert.equal(area.innerHTML, "当日明细", "changing GEM keeps the current day's full list while fetching");
  assert.equal(context.state.dateData, previousRows);
  const gemQuery = requests.at(-1).url;
  assert.deepEqual(storageWrites, [storageKey("exclude_gem")], "changing one checkbox only saves that preference");
  assert.equal(storage.get(storageKey("relation_exclude_gem")), "1:100");
  assert.match(storage.get(storageKey("exclude_gem")), /^0:\d+$/);
  assert.equal(entries.length, currentDateVisits, "changing an archive filter does not navigate");
  assert.equal(location.search, "?date=2026-10-15");
  assert.equal(new URL(gemQuery, "http://localhost").searchParams.get("exclude_gem"), "0");
  pendingDate = new Promise(resolve => { finishST = resolve; });
  sync("exclude_st", "0:202");
  assert.equal(area.innerHTML, "当日明细", "another filter change does not collapse the page");
  assert.equal(context.window.scrollY, 410);
  context.window.scrollY = 475; board.scrollLeft = 280;  // The reader scrolls during the request.
  finishST({date: "2026-10-15", query: requests.at(-1).url, rows: [{}]});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(context.window.scrollY, 475);
  assert.equal(board.scrollLeft, 280);
  finishGem({date: "2026-10-15", query: gemQuery, rows: []});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(new URL(renderedDate.query, "http://localhost").searchParams.get("exclude_st"), "0", "an open daily page reissues its filtered date request");
  assert.equal(context.window.scrollY, 475, "a late response cannot move the reader back");
  pendingDate = null;
  context.renderDate = render;
  area.querySelector = () => null;
  assert.equal(location.search, "?date=2026-10-15");
  readLocation("/?date=2026-10-17");
  await context.restoreFromURL();
  assert.equal(element("trade-date").value, "2026-10-16", "a weekend link opens the previous available session");
  assert.equal(new URL(renderedDate.query, "http://localhost").searchParams.get("date"), "2026-10-16");
  readLocation("/?view=intraday&date=2026-10-24");
  await context.restoreFromURL();
  assert.equal(context.state.intradayDate, "2026-10-21", "the minute calendar can include sessions outside the archive");
  await openStock("600668");
  const compactStock = context.stockDetailHref(element("trade-date").value, "600668");
  const detailVisits = entries.length, relationGEM = element("relation-exclude-gem");
  relationGEM.checked = false;
  listeners.get("relation-exclude-gem:change")({target: relationGEM});
  assert.equal(location.search, compactStock);
  assert.equal(entries.length, detailVisits, "changing a relationship filter does not navigate");
  await context.restoreFromURL();
  assert.equal(relationGEM.checked, false, "restoring a stock from its compact URL uses saved filters");

  const abnormalURL = "?view=abnormal&date=2026-10-15&abnormal_tab=suspended";
  context.history.pushState(null, "", "/" + abnormalURL + "&layout=region&exclude_st=0&abnormal_fund=0");
  await context.restoreFromURL();
  assert.equal(location.search, abnormalURL);
  assert.equal(context.state.tab, "abnormal");
  assert.equal(context.abnormalPage.date, "2026-10-15");
  assert.equal(context.abnormalPage.pane, "suspended");
  await traverse(-1);
  assert.equal(location.search, compactStock);
  await traverse(1);
  assert.equal(location.search, abnormalURL);
  assert.equal(context.abnormalPage.pane, "suspended");
  readLocation("/?view=777&date=2026-10-15&seven_st=1&seven_gem=1");
  await context.restoreFromURL();
  assert.equal(location.search, "?view=777");
  assert.equal(element("trade-date").value, "2026-10-15", "an undated view can read a legacy explicit date once");
  for (const [parameter, id] of [["seven_st", "seven-exclude-st"], ["seven_gem", "seven-exclude-gem"]]) {
    assert.equal(element(id).checked, false, "a legacy 777 flag means show");
    assert.match(storage.get(storageKey(parameter)), /^0:\d+$/);
    element(id).checked = true;
  }

  readLocation("/?view=settings");
  await context.restoreFromURL();
  assert.equal(location.search, "?view=settings");
  assert.equal(element("trade-date").value, "2026-10-15", "opening another undated view preserves the archive's date");
  assert.equal(element("seven-exclude-st").checked, false, "saved 777 filters are initialized on other routes");
  assert.equal(element("seven-exclude-gem").checked, false);

  readLocation("/?view=intraday&date=2026-10-21&timeline_gem=1");
  await context.restoreFromURL();
  assert.equal(element("minute-timeline-exclude-gem").checked, false);
  assert.match(storage.get(storageKey("timeline_gem")), /^0:\d+$/);
  assert.deepEqual(Object.fromEntries(filters()), {date: "2026-10-21", view: "intraday"});
  element("minute-timeline-exclude-gem").checked = true;
  element("trade-date").value = "";
  readLocation("/?view=blacklist");
  await context.restoreFromURL();
  assert.equal(location.search, "?view=blacklist");
  assert.equal(element("trade-date").value, "2026-10-16", "a fresh undated URL defaults to the latest archive date");
  assert.equal(element("minute-timeline-exclude-gem").checked, false, "saved timeline filters are initialized on other routes");

  console.log("Compact addresses, local filters, legacy URLs, browser history, and stale responses: passed.");
})().catch(error => {console.error(error); process.exitCode = 1;});

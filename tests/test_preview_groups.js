"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const web = file => fs.readFileSync(path.join(__dirname, "..", "web", file), "utf8");
const app = web("app.js");
const groups = web("preview-groups.js");
const day = "2026-12-30";
const previous = "2026-12-29";
const tick = () => new Promise(resolve => setImmediate(resolve));

// Exactly one shared token per tab (136, L, 甘肃). Each board also has a different badge.
const up = {code: "001306", name: "甲", initials: "LA", registered_province: "甘肃省", boards: 1};
const broken = {code: "603169", name: "乙", initials: "LB", registered_province: "甘肃省", stock_type: "broken"};
const down = {code: "603261", name: "丙", initials: "LC", registered_province: "甘肃省", limit_down: true, boards: 2};
const stocks = [up, broken, down];

function preview() {
  const tabs = ["code", "pinyin", "region", "strong-links"];
  const buttons = tabs.map(stockPreviewClueTab => ({dataset: {stockPreviewClueTab}, setAttribute() {}}));
  const sections = tabs.map(() => ({isConnected: true, querySelectorAll: () => []}));
  const panel = {
    querySelector: key => key === "[data-stock-strong-links]" ? sections[3] : sections[tabs.indexOf(key.slice("#stock-preview-clue-".length))],
    querySelectorAll: key => key === "[data-stock-preview-clue-tab]" ? buttons : sections,
    addEventListener(type, handler) { if (type === "click") this.click = handler; },
  };
  const calls = [], opened = [];
  const state = {meta: {capabilities: {limit_broken: true, limit_down: true}}, excludeST: true, excludeSTAR: true};
  const ctx = vm.createContext({
    state, URLSearchParams, AbortController, window: {addEventListener() {}}, document: {addEventListener() {}},
    $: id => id === "trade-date" ? {value: day} : panel,
    PersonalPreferences: {read() {}, write() {}}, StockStrongLinks: {mount() {}},
    openStockPreview: (row, date, tab) => opened.push([row, date, tab]),
    async request(url, channel) {
      const {pathname, searchParams} = new URL(url, "http://localhost");
      calls.push({pathname, searchParams, channel});
      if (pathname === "/api/date/limit-broken") throw new Error("unavailable");
      return {date: previous, rows: pathname === "/api/date" ? [up] : [down]};
    },
  });
  // Exercise the actual date filters, cache accessors, matching rules and badge renderer.
  for (const [first, next] of [["escapeHTML", "debounce"], ["getDateQuery", "updateDateSector"],
    ["currentDateDown", "supplementDetailMarketCaps"], ["stockTags", "renderTagEditor"]]) {
    vm.runInContext(app.slice(app.indexOf("function " + first + "("), app.indexOf("function " + next + "(")), ctx);
  }
  vm.runInContext(groups, ctx);
  const query = String(ctx.getDateQuery());
  state.dateQuery = query;
  state.dateData = {date: day, rows: [up]};
  state.dateBroken = {query, data: {date: day, rows: [broken]}};
  state.dateDown = {query, data: {date: day, rows: [down]}};
  const click = (selector, dataset) => panel.click({target: {closest: key => key === selector ? {dataset} : null}});
  return {
    state, calls, opened, current: () => sections.find(section => !section.hidden).innerHTML,
    async mount(row, date = day, clueLadder) {
      state.stockPreview = {code: row.code, day: date, row, tab: "clues", clueLadder};
      ctx.mountPreviewGroups(panel, state.stockPreview);
      await tick();
    },
    async refresh(date) {
      ctx.refreshPreviewGroups(date);
      await tick();
    },
    tab(key) {
      click("[data-stock-preview-clue-tab]", {stockPreviewClueTab: key});
      const section = sections[tabs.indexOf(key)];
      assert.equal(section.hidden, false);
      return section.innerHTML;
    },
    open: code => click("[data-stock-preview-clue]", {stockPreviewClue: code}),
  };
}

const codes = html => [...html.matchAll(/data-stock-preview-clue="(\d+)"/g)].map(match => match[1]).sort();

test("all three boards can open each other under each automatic clue without changing the lists", async () => {
  const {mount, state, tab, open, opened, calls} = preview();
  const lists = () => JSON.stringify([state.dateData, state.dateBroken, state.dateDown]);
  const before = lists();
  for (const row of stocks) {
    await mount(row);
    const peers = stocks.filter(other => other !== row);
    for (const key of ["code", "pinyin", "region"]) {
      const html = tab(key);
      assert.deepEqual(codes(html), peers.map(peer => peer.code).sort(), row.code + " " + key);
      for (const peer of peers) {
        const text = html.split('data-stock-preview-clue="' + peer.code + '"')[1].split("</button>")[0].replace(/<[^>]+>/g, "");
        assert.match(text, peer === up ? /首板/ : peer === down ? /跌停/ : /炸板/);
        open(peer.code);
        assert.deepEqual(opened.shift(), [peer, day, key]);
      }
    }
  }
  assert.deepEqual(calls, [], "all three date lists were already available");
  assert.equal(lists(), before);
});

test("overlapping broken records cannot override the closing results", async () => {
  const {mount, state, tab, open, opened} = preview();
  state.dateBroken.data.rows.push({...up, stock_type: "broken"}, {...down, limit_down: false, stock_type: "broken"});
  await mount(broken);
  assert.deepEqual(codes(tab("region")), [up.code, down.code]);
  for (const peer of [up, down]) {
    open(peer.code);
    assert.deepEqual(opened.shift(), [peer, day, "region"]);
  }
});

test("historical clues keep the filters and available peers when one board fails", async () => {
  const {mount, calls, tab, open, opened} = preview();
  await mount(broken, previous);
  assert.deepEqual(calls.map(call => call.pathname).sort(), ["/api/date", "/api/date/limit-broken", "/api/date/limit-down"]);
  assert.equal(new Set(calls.map(call => call.channel)).size, 3, "requests must not cancel one another");
  for (const {searchParams} of calls) {
    assert.equal(searchParams.get("date"), previous);
    assert.deepEqual(["st", "gem", "star", "bse"].map(k => searchParams.get("exclude_" + k)), ["1", "0", "1", "0"]);
    assert.notEqual(searchParams.get("refresh"), "1");
  }
  assert.deepEqual(codes(tab("code")), [up.code, down.code]);
  open(down.code);
  assert.deepEqual(opened.shift(), [down, previous, "code"]);
});

test("an earlier day's response cannot repaint a newly opened preview", async () => {
  const {mount, current} = preview();
  const pending = mount(broken, previous);
  await mount(up);
  await pending;
  assert.deepEqual(codes(current()), [broken.code, down.code]);
});

test("a late board updates the active clue tab only for its own date without fetching twice", async () => {
  const {state, mount, refresh, tab, current, calls, open, opened} = preview();
  state.tab = "date";
  const entry = state.dateDown;
  state.dateDown = {query: entry.query, pending: true};
  await mount(broken);
  assert.deepEqual(codes(tab("pinyin")), [up.code]);
  state.dateDown = entry;
  await refresh(previous);
  assert.deepEqual(codes(current()), [up.code]);
  await refresh(day);
  assert.deepEqual(codes(current()), [up.code, down.code]);
  open(down.code);
  assert.deepEqual(opened.shift(), [down, day, "pinyin"]);
  assert.deepEqual(calls, []);
});

test("a ladder uses its own filters and reads only the two missing boards", async () => {
  const {mount, calls, tab} = preview();
  const query = new URLSearchParams({date: previous, sector: "0", exclude_st: "0", exclude_gem: "1", exclude_bse: "1"});
  await mount(broken, previous, {day: previous, query: String(query), pool: "broken", data: {date: previous, rows: [broken]}});
  assert.deepEqual(calls.map(call => call.pathname).sort(), ["/api/date", "/api/date/limit-down"]);
  for (const {searchParams} of calls) {
    for (const [key, value] of query) assert.equal(searchParams.get(key), value);
    assert.equal(searchParams.has("refresh"), false);
  }
  assert.deepEqual(codes(tab("region")), [up.code, down.code]);
});

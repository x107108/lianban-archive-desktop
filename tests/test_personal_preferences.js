// Exercise the browser adapter against the local preference API's folder and migration semantics.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {test} = require("node:test");
const vm = require("node:vm");

const source = readFileSync(require.resolve("../web/personal-preferences.js"), "utf8");
const prefix = "limit-up-archive.";
const recentKey = prefix + "recent-stocks.v1";
const trendKey = prefix + "recent-trend-targets.v1";
const sortKey = prefix + "search-default-sort.v1";
const newsKey = prefix + "author-news-open.v1";
const heightKey = prefix + "relation-height.v1";
const shareholderKey = prefix + "shareholder-blocked-types.v1";
const filterKey = key => prefix + "stock-filter." + key;
const stock = {code: "000001", name: "历史股票"};
const comparison = {code: "600002", name: "对比标的"};
const tick = () => new Promise(resolve => setImmediate(resolve));
const copy = value => value === undefined ? undefined : JSON.parse(JSON.stringify(value));

function service(initial = {}) {
  const server = {folder: "folder-A", values: {...initial}, writes: [], messages: [], fail: false, reads: 0};
  const channels = new Set();
  server.fetch = async (url, options = {}) => {
    assert.equal(String(url), "/api/settings/preferences");
    if ((options.method || "GET") === "GET") server.reads++;
    else {
      assert.equal(options.method, "POST");
      const update = JSON.parse(options.body);
      server.writes.push(update);
      if (server.beforeWrite) await server.beforeWrite();
      if (update.storage_id !== server.folder) return Response.json({error: "资料夹已切换"}, {status: 409});
      if (server.fail) return Response.json({error: "暂时无法写入"}, {status: 503});
      for (const [key, value] of Object.entries(update.values)) {
        if (!update.migrate || !(key in server.values)) server.values[key] = value;
      }
    }
    return Response.json({storage_id: server.folder, values: server.values});
  };
  server.BroadcastChannel = class {
    constructor(name) { this.name = name; channels.add(this); }
    addEventListener(event, listener) { assert.equal(event, "message"); this.onmessage = listener; }
    postMessage(data) {
      server.messages.push(data);
      for (const other of channels) {
        if (other !== this && other.name === this.name) queueMicrotask(() => other.onmessage?.({data: copy(data)}));
      }
    }
    close() { channels.delete(this); }
  };
  return server;
}

function tab(server, storage = new Map()) {
  const errors = [], writes = [], changed = [], timers = new Map();
  let status;
  const context = vm.createContext({fetch: server.fetch, BroadcastChannel: server.BroadcastChannel,
    setTimeout(fn, delay) { timers.set(fn, delay); return fn; },
    clearTimeout(fn) { timers.delete(fn); }, console,
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem(key, value) { writes.push(key); storage.set(key, String(value)); },
      removeItem: key => storage.delete(key),
    },
  });
  context.window = context;
  vm.runInContext(source, context);
  const prefs = context.PersonalPreferences;
  return {prefs, errors, writes, changed, storage, timers, get status() { return status; },
    async fireRetry() {
      assert.equal(timers.size, 1);
      const [retry] = timers.keys();
      timers.delete(retry);
      return retry();
    },
    initialize: () => prefs.initialize(true, keys => changed.push(...keys), (error, retry) => {
      status = error;
      if (error) errors.push({error, retry});
    })};
}

test("background preference reads reconnect silently, then clear only their own status", async () => {
  const server = service({exclude_st: true});
  const fetch = server.fetch;
  let offline = false;
  server.fetch = (...args) => offline ? Promise.reject(new TypeError("Failed to fetch")) : fetch(...args);
  const first = tab(server);
  await first.initialize();
  offline = true;
  assert.equal(await first.prefs.refresh(), false);
  assert.equal(first.prefs.read("exclude_st"), true);
  assert.equal(first.errors.length, 0);
  assert.deepEqual([...first.timers.values()], [1000]);
  offline = false;
  server.values.exclude_st = false;
  assert.equal(await first.fireRetry(), true);
  assert.equal(first.prefs.read("exclude_st"), false);
  assert.equal(first.errors.length, 0);

  offline = true;
  await first.prefs.refresh();
  for (const delay of [1000, 2000, 4000, 5000]) {
    assert.deepEqual([...first.timers.values()], [delay]);
    assert.equal(first.errors.length, 0);
    await first.fireRetry();
  }
  assert.match(first.status.message, /个人设置暂未同步/);
  assert.deepEqual([...first.timers.values()], [30000]);
  offline = false;
  assert.equal(await first.errors[0].retry(), true);
  assert.equal(first.status, null);
  assert.equal(first.timers.size, 0);
});

test("failed writes retain the latest edit across background reads and retry only for the original archive", async () => {
  const server = service({relation_height: 900});
  const first = tab(server);
  await first.initialize();
  server.fail = true;
  assert.equal(await first.prefs.write("relation_height", 1000), false);
  assert.equal(await first.prefs.write("relation_height", 1150), false);
  await first.prefs.refresh();
  assert.match(first.status.message, /个人设置尚未保存/);
  assert.equal(first.prefs.read("relation_height"), 1150);
  server.fail = false;
  assert.equal(await first.fireRetry(), true);
  assert.equal(server.values.relation_height, 1150);
  assert.equal(first.status, null);
  assert.equal(first.timers.size, 0);
  server.folder = "folder-B";
  assert.equal(await first.prefs.write("relation_height", 1250), false);
  assert.equal(first.status.status, 409);
  assert.equal(first.timers.size, 0);
  assert.equal(server.values.relation_height, 1150);
});

test("retrying settings clears the settings notice without touching a real query failure", async () => {
  const app = readFileSync(require.resolve("../web/app.js"), "utf8");
  const nodes = {}, $ = id => nodes[id] ??= {};
  const state = {};
  const ui = vm.createContext({$, state});
  vm.runInContext(app.slice(app.indexOf("function showError("), app.indexOf("function setStats(")), ui);
  const queryRetry = () => {};
  ui.showError(new Error("行情查询失败"), queryRetry);
  const server = service();
  const first = tab(server);
  await first.prefs.initialize(true, () => {}, ui.renderPreferenceStatus);
  server.fail = true;
  await first.prefs.write("exclude_st", true);
  assert.equal($("preference-status").hidden, false);
  assert.match($("preference-message").textContent, /个人设置尚未保存/);
  server.fail = false;
  await $("retry-preferences").onclick();
  assert.equal($("preference-status").hidden, true);
  assert.equal($("retry-preferences").onclick, null);
  assert.equal(first.timers.size, 0);
  assert.equal($("error-banner").hidden, false);
  assert.equal($("error-message").textContent, "行情查询失败");
  assert.equal(state.retry, queryRetry);
});

test("migration is acknowledged by the folder before removing legacy preferences", async () => {
  const server = service({relation_height: 1200, exclude_st: false});
  const storage = new Map([
    [recentKey, JSON.stringify([stock])], [trendKey, JSON.stringify([comparison])],
    [sortKey, JSON.stringify("subgroup")],
    [heightKey, "900"], [filterKey("exclude_st"), "1:100"],
    [filterKey("seven_st"), "0:101"], [filterKey("timeline_gem"), "1:102"],
    [filterKey("abnormal_fund"), "0:103"], [shareholderKey, JSON.stringify([["QFII", false]])],
    ["unrelated", "retained"],
  ]);
  const first = tab(server, storage);
  await first.initialize();
  assert.equal(first.prefs.local, true);
  assert.equal(first.prefs.read("relation_height"), 1200);
  assert.equal(first.prefs.read("exclude_st"), false);
  assert.equal(first.prefs.read("abnormal_fund"), false);
  assert.equal(first.prefs.read("seven_st"), false);
  assert.equal(first.prefs.read("timeline_gem"), true);
  assert.equal(first.prefs.read("search_default_sort"), "subgroup");
  assert.deepEqual(copy(first.prefs.read("shareholder_blocked_types")), [["QFII", false]]);
  assert.deepEqual(server.values.recent_stocks, [stock]);
  assert.deepEqual(server.values.recent_trend_targets, [comparison]);
  assert.deepEqual([...storage], [["unrelated", "retained"]]);
  assert.deepEqual(first.writes, []);

  // A second browser has different legacy values and opens the same already configured directory.
  const otherBrowser = tab(server, new Map([[heightKey, "1500"], [recentKey, JSON.stringify([comparison])]]));
  await otherBrowser.initialize();
  assert.equal(otherBrowser.prefs.read("relation_height"), 1200);
  assert.deepEqual(copy(otherBrowser.prefs.read("recent_stocks")), [stock]);
  assert.deepEqual([...otherBrowser.storage], []);
  assert.ok(server.writes.every(update => update.migrate));
});

test("a failed import leaves legacy data available for a later retry", async () => {
  const server = service();
  const storage = new Map([[recentKey, JSON.stringify([stock])]]);
  server.fail = true;
  let release;
  server.beforeWrite = () => new Promise(resolve => {release = resolve;});
  const first = tab(server, storage);
  const pending = first.initialize().catch(() => {});
  await tick();
  assert.equal(typeof release, "function");
  assert.equal(storage.get(recentKey), JSON.stringify([stock]), "pending is not acknowledgement");
  release();
  await pending;
  assert.equal(storage.get(recentKey), JSON.stringify([stock]));
  assert.deepEqual(server.values, {});
  assert.equal(first.writes.length, 0);
  server.fail = false;
  server.beforeWrite = null;
  const reload = tab(server, storage);
  await reload.initialize();
  assert.deepEqual(server.values.recent_stocks, [stock]);
  assert.equal(storage.has(recentKey), false);
});

test("local edits synchronize across tabs without copying personal values to browser storage", async () => {
  const server = service();
  const first = tab(server), second = tab(server);
  await first.initialize();
  await second.initialize();
  assert.equal(second.prefs.read("search_default_sort"), undefined);
  await first.prefs.write("recent_stocks", [stock]);
  await first.prefs.write("search_default_sort", "subgroup");
  await tick();
  assert.deepEqual(copy(second.prefs.read("recent_stocks")), [stock]);
  assert.ok(second.changed.includes("recent_stocks"));
  assert.equal(second.prefs.read("search_default_sort"), "subgroup");
  assert.ok(second.changed.includes("search_default_sort"));
  server.values.search_default_sort = "time";
  await second.prefs.refresh();
  assert.equal(second.prefs.read("search_default_sort"), "time");
  assert.equal(second.changed.filter(key => key === "search_default_sort").length, 2);
  assert.deepEqual(server.values.recent_stocks, [stock]);
  assert.ok(server.messages.length > 0);
  assert.ok(!JSON.stringify(server.messages).includes(stock.code));
  assert.deepEqual(first.writes, []);
  assert.deepEqual(second.writes, []);
  assert.deepEqual([...first.storage, ...second.storage], []);

  server.folder = "folder-B";
  server.values = {relation_height: 700};
  await first.prefs.write("relation_height", 1510).catch(() => {});
  assert.equal(server.values.relation_height, 700, "a tab from folder A cannot overwrite B");
  const fresh = tab(server);
  await fresh.initialize();
  assert.equal(fresh.prefs.read("relation_height"), 700);
  assert.equal(fresh.prefs.read("recent_stocks"), undefined);
});

test("browser preferences decode only the supported search sort values", async () => {
  const server = service();
  const storage = new Map([[sortKey, JSON.stringify(["time"])]]);
  const first = tab(server, storage), second = tab(server, storage);
  await first.prefs.initialize(false);
  await second.prefs.initialize(false);
  assert.equal(first.prefs.read("search_default_sort"), undefined);
  for (const mode of ["subgroup", "time"]) {
    first.prefs.write("search_default_sort", mode);
    assert.equal(storage.get(sortKey), JSON.stringify(mode));
    assert.equal(second.prefs.read("search_default_sort"), mode);
  }
  assert.equal(server.reads, 0);
});

test("deferred industries survive an immediate reload, restore and stay scoped to the archive", async () => {
  const key = "deferred_industry_columns";
  const server = service(), storage = new Map();
  const original = tab(server, storage);
  await original.initialize();
  for (const order of [{"2026-12-14/up": ["中央国资", "汽车"], "2026-12-14/broken": ["能源"]}, {}]) {
    let release;
    server.beforeWrite = () => new Promise(resolve => { release = resolve; });
    const saving = original.prefs.write(key, order);
    const fresh = tab(server, storage);
    await fresh.initialize();
    assert.deepEqual(copy(fresh.prefs.read(key)), order);
    release();
    assert.equal(await saving, true);
    const fromArchive = tab(server);
    await fromArchive.initialize();
    assert.deepEqual(copy(fromArchive.prefs.read(key)), order);
  }
  server.folder = "folder-B";
  server.values = {};
  const other = tab(server, storage);
  await other.initialize();
  assert.equal(other.prefs.read(key), undefined);
});

test("a failed edit keeps its newest value available to retry without saving a browser copy", async () => {
  const server = service({relation_height: 900});
  const first = tab(server);
  await first.initialize();
  server.fail = true;
  await first.prefs.write("relation_height", 1200);
  assert.equal(first.prefs.read("relation_height"), 1200);
  assert.equal(server.values.relation_height, 900);
  assert.equal(first.errors.length, 1);
  assert.deepEqual([...first.storage], []);
  server.fail = false;
  await first.errors[0].retry();
  const reloaded = tab(server);
  await reloaded.initialize();
  assert.equal(reloaded.prefs.read("relation_height"), 1200);
  assert.deepEqual(first.writes, []);
});

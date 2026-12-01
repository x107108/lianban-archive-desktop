// Exercise the browser adapter against the local preference API's folder and migration semantics.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {test} = require("node:test");
const vm = require("node:vm");

const source = readFileSync(require.resolve("../web/personal-preferences.js"), "utf8");
const prefix = "limit-up-archive.";
const recentKey = prefix + "recent-stocks.v1";
const trendKey = prefix + "recent-trend-targets.v1";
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
  const errors = [], writes = [], changed = [];
  const context = vm.createContext({fetch: server.fetch, BroadcastChannel: server.BroadcastChannel,
    setTimeout, clearTimeout, console,
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem(key, value) { writes.push(key); storage.set(key, String(value)); },
      removeItem: key => storage.delete(key),
    },
  });
  context.window = context;
  vm.runInContext(source, context);
  const prefs = context.PersonalPreferences;
  return {prefs, errors, writes, changed, storage,
    initialize: () => prefs.initialize(true, keys => changed.push(...keys), (error, retry) => errors.push({error, retry}))};
}

test("migration is acknowledged by the folder before removing legacy preferences", async () => {
  const server = service({relation_height: 1200, exclude_st: false});
  const storage = new Map([
    [recentKey, JSON.stringify([stock])], [trendKey, JSON.stringify([comparison])],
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
  await first.prefs.write("recent_stocks", [stock]);
  await tick();
  assert.deepEqual(copy(second.prefs.read("recent_stocks")), [stock]);
  assert.ok(second.changed.includes("recent_stocks"));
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

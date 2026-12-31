const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(require("node:path").join(__dirname, "../web/app.js"), "utf8");
const responses = new Map(), calls = [];
const store = {
  async match(path) { return responses.get(path)?.clone(); },
  async put(path, response) { responses.delete(path); responses.set(path, response.clone()); },
  async keys() { return [...responses.keys()]; },
  async delete(path) { return responses.delete(path); },
};
const data = {rows: [{code: "001229", tags: ["AI应用"], note: "完整备注", blacklisted: true}]};
const json = (value, tag = 'W/"first"') => new Response(JSON.stringify(value), {
  headers: {"Content-Type": "application/json", ...(tag ? {ETag: tag} : {})},
});
let next;
function reload(storage = {open: async () => store}, timer = setTimeout) {
  const context = vm.createContext({state: {requests: {}, meta: {capabilities: {}}}, TypeError, AbortController, setTimeout: timer, clearTimeout,
    caches: storage, fetch: async (path, options) => {calls.push({path, options}); return next(path, options);}});
  vm.runInContext(source.slice(source.indexOf("async function request("), source.indexOf("function showError(")), context);
  return context;
}
(async () => {
  const path = "/api/stock?code=001229";
  const archive = reload();
  archive.state.meta.capabilities.personal_preferences = true;
  const seen = [];
  const readDay = () => archive.request("/api/date?date=2026-12-24&sector=0", "date",
    {reuse: true, onCached: (_, timestamp) => seen.push(timestamp)});
  next = async () => json(data);
  await readDay();
  next = async () => new Response(null, {status: 304});
  await readDay();
  assert.ok(seen.pop() > 0, "a validated archive can paint before the server answers");
  next = async () => json({code: "001229", content: "新备注"});
  await archive.request("/api/stock-note", "note", {method: "POST"});
  next = async () => json(data, 'W/"edited"');
  await readDay();
  assert.equal(seen.pop(), null, "a local edit requires revalidation before showing old rows");
  archive.state.meta.storage_revision = 2;
  await readDay();
  assert.equal(seen.length, 0, "a different archive must not show the previous date snapshot");

  const localPage = reload();
  localPage.state.meta.capabilities.personal_preferences = true;
  next = async (_, options) => {
    assert.equal(options.cache, "no-store");
    return json(data);
  };
  assert.deepEqual(await localPage.request(path, "local-stock", {reuse: true}), data);
  assert.equal(responses.has(path), false, "personal tags, notes and blacklist flags stay out of persistent browser caches");
  next = async (_, options) => {
    assert.equal(options.headers["If-None-Match"], 'W/"first"');
    return new Response(null, {status: 304});
  };
  assert.deepEqual(await localPage.request(path, "local-stock", {reuse: true}), data);
  let page = reload();
  next = async () => json(data);
  const remembered = await page.request(path, "stock", {reuse: true});
  assert.deepEqual(remembered, data);
  next = async (_, options) => {
    assert.equal(options.headers["If-None-Match"], 'W/"first"');
    return new Response(null, {status: 304});
  };
  assert.equal(await page.request(path, "stock", {reuse: true}), remembered, "same-page 304 keeps the decoded object for the existing UI");
  assert.equal(responses.get(path).headers.get("ETag"), 'W/"first"');
  page = reload(); // The stored body survives a new page state.
  next = async (_, options) => {
    assert.equal(options.headers["If-None-Match"], 'W/"first"');
    assert.equal(options.cache, "no-store", "explicit local storage works even when the browser's HTTP cache is disabled");
    return new Response(null, {status: 304});
  };
  assert.deepEqual(await page.request(path, "stock"), data, "304 reuses the complete local body after refresh");

  const changed = {rows: [{...data.rows[0], tags: ["新标签"], note: "新备注", blacklisted: false}]};
  next = async () => json(changed, 'W/"changed"');
  assert.deepEqual(await page.request(path, "stock"), changed);
  assert.equal(responses.get(path).headers.get("ETag"), 'W/"changed"');
  next = async () => json({rows: [], provisional: true}, "");
  assert.equal((await page.request(path, "stock")).provisional, true);
  assert.equal(responses.has(path), false, "uncacheable responses remove the previously stored body");

  next = async () => json(data);
  await page.request("/api/meta", "meta");
  assert.equal(calls.at(-1).options.headers["If-None-Match"], undefined);
  assert.equal(responses.has("/api/meta"), false, "metadata remains fresh");
  await page.request(path, "write", {method: "POST"});
  assert.equal(responses.has(path), false, "mutations never enter the query cache");
  for (let index = 0; index < 14; index++) await page.request(`/api/date?date=2026-10-${index + 1}`, "day");
  assert.equal(responses.size, 12, "local storage retains at most twelve queries");
  assert.equal(responses.has("/api/date?date=2026-10-1"), false);

  for (const route of ["/api/tags", "/api/blacklist", "/api/tag-stocks?tag=光伏", "/api/stock-note?code=001229",
    "/api/stock-tags?code=001229", "/api/seven-boards?exclude_st=1", "/api/intraday?date=2026-10-13",
    "/api/intraday/timeline?date=2026-10-13", "/api/intraday/comparison?date=2026-10-13", "/api/stock-shareholders?code=001229&date=2026-10-13"]) {
    page = reload();
    next = async () => json(data);
    await page.request(route, "other-page");
    page = reload();
    next = async (_, options) => {
      assert.equal(options.headers["If-None-Match"], 'W/"first"', `new page persists its validator: ${route}`);
      return new Response(null, {status: 304});
    };
    assert.deepEqual(await page.request(route, "other-page"), data);
  }
  next = async () => json({needs_refresh: true}, "");
  const liveRoute = "/api/intraday/stock?date=2026-11-24&code=001229";
  await page.request(liveRoute, "live");
  assert.equal(responses.has(liveRoute), false, "today's minute results receive no server validator and are not saved");
  await page.request("/api/stocks?q=测试", "search");
  assert.equal(responses.has("/api/stocks?q=测试"), false, "autocomplete does not displace cached pages");

  next = async () => json(data);
  page = reload({open: async () => {throw new Error("storage blocked");}});
  assert.deepEqual(await page.request(path, "stock"), data, "unavailable local storage falls back to a normal fetch");
  page = reload({open: async () => ({...store, put: async () => {throw new Error("quota full");}})});
  assert.deepEqual(await page.request(path, "stock"), data, "storage quotas do not fail a successful query");
  next = async () => new Response('{"error":"测试失败"}', {status: 503});
  await assert.rejects(page.request(path, "stock"), /测试失败/, "failed requests do not silently show stale data");
  next = async (_, options) => {
    options.signal.addEventListener("abort", () => {});
    const error = new Error("canceled"); error.name = "AbortError"; throw error;
  };
  assert.equal(await page.request(path, "stock"), null, "existing cancellation behavior is preserved");

  const waits = [], retries = [];
  const editor = reload(null, (callback, delay) => {
    if (delay === 30000) return setTimeout(callback, delay);
    waits.push(delay);
    return setTimeout(callback, 1);
  });
  editor.state.meta.capabilities.personal_preferences = true;
  const options = {reuse: true, onReadRetry: attempt => retries.push(attempt)};
  const tagPath = "/api/stock-tags?code=605198", notePath = "/api/stock-note?code=605198";
  let attempts = 0;
  next = async url => {
    if (url === notePath) return json({entries: []});
    if (++attempts === 1) throw new TypeError("Failed to fetch");
    if (attempts === 2) return new Response("Temporarily unavailable", {status: 503});
    return json({tags: ["饮料"]});
  };
  const start = calls.length;
  const [tags, notes] = await Promise.all([editor.request(tagPath, "tags", options), editor.request(notePath, "stock-note", options)]);
  assert.deepEqual(tags.tags, ["饮料"]);
  assert.deepEqual(notes.entries, []);
  assert.equal(calls.slice(start).filter(call => call.path === notePath).length, 1, "a successful pane is not reread");
  assert.deepEqual(waits, [1000, 3000]);
  assert.deepEqual(retries, [1, 2]);
  retries.length = 0;
  next = async () => {
    const response = json({entries: []});
    if (!retries.length) response.json = async () => {throw new TypeError("connection interrupted while reading");};
    return response;
  };
  assert.deepEqual((await editor.request(notePath, "stock-note", options)).entries, []);
  assert.deepEqual(retries, [1], "a connection lost while reading the response body retries the affected pane");
  next = async () => {throw new TypeError("Failed to fetch");};
  retries.length = 0;
  const beforeOutage = calls.length;
  await assert.rejects(editor.request(tagPath, "tags", options));
  assert.equal(calls.length - beforeOutage, 3);
  assert.deepEqual(retries, [1, 2], "a persistent outage stops after two automatic retries");

  retries.length = 0;
  const beforeWrite = calls.length;
  await assert.rejects(editor.request("/api/stock-note", "save-note", {method: "POST", onReadRetry: options.onReadRetry}));
  await assert.rejects(editor.request("/api/meta", "meta"));
  next = async () => new Response('{"error":"股票代码无效"}', {status: 400});
  await assert.rejects(editor.request(tagPath, "tags", options), /股票代码无效/);
  assert.equal(calls.length - beforeWrite, 3);
  assert.deepEqual(retries, [], "writes, permanent errors and unrelated reads must never be replayed");

  const newerPath = "/api/stock-tags?code=000001";
  next = async url => {
    if (url === newerPath) return json({code: "000001"});
    throw new TypeError("Failed to fetch");
  };
  let newer;
  const beforeSwitch = calls.length;
  const stale = editor.request(tagPath, "tags", {onReadRetry: () => {
    queueMicrotask(() => {newer = editor.request(newerPath, "tags", options);});
  }});
  assert.equal(await stale, null);
  assert.equal((await newer).code, "000001");
  assert.deepEqual(calls.slice(beforeSwitch).map(call => call.path), [tagPath, newerPath], "switching stocks cancels a waiting retry");
  console.log("Query cache and editor reads: cache validation, bounded retries, independent panes and cancellation passed.");
})().catch(error => {console.error(error); process.exitCode = 1;});

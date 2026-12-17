const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const day = "2026-12-02";
const firstDay = "2026-11-26";
const sharedKey = firstDay + "/up";

function setup() {
  const state = {
    meta: {capabilities: {edit_notes: true}}, grouping: "industry",
    dateData: {date: day, tier_notes: {}}, dateDown: {data: {date: day, tier_notes: {}}},
  };
  const timers = new Set(), handlers = {}, requests = [], errors = [];
  const peers = [];
  const area = {querySelectorAll() {return peers;}, addEventListener(type, handler) {handlers[type] = handler;}};
  const context = vm.createContext({
    state, $: () => area, window: {addEventListener() {}},
    setTimeout(callback) {timers.add(callback); return callback;},
    clearTimeout(callback) {timers.delete(callback);},
    showError(error, retry) {errors.push({error, retry});},
    fetch(route, options) {
      assert.equal(route, "/api/tier-note");
      assert.equal(options.method, "POST");
      const payload = JSON.parse(options.body);
      return new Promise(resolve => requests.push({
        payload, headers: options.headers, respond(ok = true) {
          resolve({ok, json: async () => ok ? payload : {error: "写入失败"}});
        },
      }));
    },
  });
  function run(start, end) {
    vm.runInContext(source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start))), context);
  }
  run("function escapeHTML", "function debounce");
  run("function applySavedTierNote", "function renderHistoricalSimilarity");
  run("function stockTags", "function renderTagEditor");
  run('$("date-table-area").addEventListener("input", editTierNote)', '$("date-table-area").addEventListener("click"');
  function input(key, value, isComposing = false) {
    handlers.input({target: {dataset: {tierNote: key}, value}, isComposing});
  }
  function expireTimers() {
    const expired = [...timers];
    timers.clear();
    return Promise.all(expired.map(callback => callback()));
  }
  return {context, state, requests, errors, timers, handlers, peers, input, expireTimers};
}

test("the latest known first-board date shares notes across trading days and heights", () => {
  const {context, state, input} = setup();
  const rows = [firstDay, "2026-11-25", firstDay, null, firstDay, null].map((first_board_date, i) => ({
    code: "00000" + i, name: "样本" + i, date: day, boards: i < 4 ? 5 : i === 4 ? 4 : 0, tags: ["测试"], first_board_date,
  }));
  const options = {day, firstBoardNotes: {[firstDay]: '\n"<&>首板\n</textarea>'}, tierNotes: {5: "未归属旧记录"}};
  const html = context.renderIndustryColumns(rows, null, options);
  const headings = [...html.matchAll(/<header class="board-height-heading">([\s\S]*?)<\/header>/g)].map(match => match[1]);
  assert.equal(headings.length, 3);
  assert.deepEqual(headings[0].match(/data-tier-note="[^"]+"/g), [
    'data-tier-note="2026-11-26/up"', 'data-tier-note="2026-12-02/up/5"',
  ]);
  assert.match(headings[0], /title="首板日期 2026\.11\.26 · 部分股票首板日期待核实">2026\.11\.26<\/span>/);
  assert.doesNotMatch(headings[0], /2026[.-]11[.-]25/);
  assert.match(headings[0], />原梯队备注<\/span><textarea[^>]+>\n未归属旧记录<\/textarea>/);
  assert.match(headings[2], />待核实<\/span>/);
  assert.doesNotMatch(headings[2], /<textarea/);
  // HTML parsing skips the first newline immediately after the opening textarea tag.
  for (const heading of headings.slice(0, 2)) assert.match(heading, />\n\n&quot;&lt;&amp;&gt;首板\n&lt;\/textarea&gt;<\/textarea>/);
  input(sharedKey, "<b>修改中</b>");
  const nextDay = context.renderIndustryColumns([{...rows[0], boards: 6}], null, {day: "2026-12-03"});
  assert.match(nextDay, /data-tier-note="2026-11-26\/up" data-tier-view="2026-12-03\/up"/);
  assert.match(nextDay, />\n&lt;b&gt;修改中&lt;\/b&gt;<\/textarea>/);
  const falling = context.renderIndustryColumns(rows, null, {...options, limitDown: true, firstBoardNotes: {[firstDay]: "跌停备注"}});
  assert.match(falling, /data-tier-note="2026-11-26\/down"/);
  assert.match(falling, />\n跌停备注<\/textarea>/);
  assert.doesNotMatch(falling, /修改中/);
  state.meta.capabilities.edit_notes = false;
  const readOnly = context.renderIndustryColumns(rows, null, options);
  assert.match(readOnly, /readonly/);
  assert.doesNotMatch(readOnly, /data-tier-note=/);
});

test("halted stocks remain in the tier count and do not supply its first-board date", () => {
  const {context} = setup();
  const active = {boards: 5, first_board_date: firstDay};
  const halted = {boards: 5, first_board_date: "2026-11-30", suspended: true};
  const heading = context.renderTierHeading([active, halted], "5 板", "1 只涨停 · 1 只停牌", day, "up", {});
  assert.match(heading, /1 只涨停 · 1 只停牌/);
  assert.match(heading, /data-tier-note="2026-11-26\/up"/);
  assert.equal(heading.match(/class="board-first-date"/g).length, 1);
  assert.doesNotMatch(heading, /2026[.-]11[.-]30/);
  assert.doesNotMatch(context.renderTierHeading([halted], "5 板", "1 只停牌", day, "up", {}), /board-first-date|textarea/);
});

test("auto-save synchronizes matching inputs, preserves IME and writes each cohort just once", async () => {
  const {state, input, handlers, peers, requests, timers, expireTimers} = setup();
  peers.push({dataset: {tierNote: sharedKey}, value: ""}, {dataset: {tierNote: day + "/up"}, value: "其他"});
  input(sharedKey, "p", true);
  assert.equal(timers.size, 0);
  handlers.compositionend({target: {dataset: {tierNote: sharedKey}, value: "盘中"}});
  input(sharedKey, "盘后\n换行记录");
  assert.deepEqual(peers.map(peer => peer.value), ["盘后\n换行记录", "其他"]);
  input(firstDay + "/down", "跌停");
  input(day + "/up/2", "原梯队");
  input("2026-12-01/up/1", "其他日的旧记录");
  assert.equal(requests.length, 0);
  const saved = expireTimers();
  assert.deepEqual(requests.map(request => request.payload), [
    {first_board_date: firstDay, direction: "up", content: "盘后\n换行记录"},
    {first_board_date: firstDay, direction: "down", content: "跌停"},
    {date: day, direction: "up", boards: 2, content: "原梯队"},
    {date: "2026-12-01", direction: "up", boards: 1, content: "其他日的旧记录"},
  ]);
  for (const request of requests) request.respond();
  await saved;
  assert.equal(state.dateData.first_board_notes[firstDay], "盘后\n换行记录");
  assert.deepEqual(state.dateData.tier_notes, {2: "原梯队"});
  assert.equal(state.dateDown.data.first_board_notes[firstDay], "跌停");
  assert.equal(state.tierNoteDrafts.size, 0);
});

test("switching trading days while saving shows the saved note even when an older snapshot arrives last", async () => {
  const {context, input, requests, expireTimers} = setup();
  input(sharedKey, "123");
  const saving = expireTimers();
  let finishRead;
  context.request = () => new Promise(resolve => {finishRead = resolve;});
  const newDay = context.requestDateWithNotes("/api/date?date=2026-12-03", "date", {reuse: true});
  requests[0].respond();
  await saving;
  finishRead({date: "2026-12-03", first_board_notes: {}});
  assert.equal((await newDay).first_board_notes[firstDay], "123");
});

test("a failed save preserves input and can be retried", async () => {
  const {context, state, input, requests, expireTimers, errors} = setup();
  input(sharedKey, "保留草稿");
  const failed = expireTimers();
  requests[0].respond(false);
  await failed;
  assert.equal(errors.length, 1);
  assert.match(errors[0].error.message, /写入失败/);
  assert.match(context.renderTierHeading([{boards: 5, first_board_date: firstDay}], "5 板", "1 只股票", day, "up", {}, ""), />\n保留草稿<\/textarea>/);
  const retried = errors[0].retry();
  assert.deepEqual(requests[1].payload, requests[0].payload);
  requests[1].respond();
  await retried;
  assert.equal(state.tierNoteDrafts.size, 0);
  assert.equal(state.dateData.first_board_notes[firstDay], "保留草稿");
});

test("typing again during a slow save sends the latest text after the first response", async () => {
  const {state, input, requests, expireTimers} = setup();
  input(sharedKey, "初稿");
  const saving = expireTimers();
  input(sharedKey, "随后补充");
  await expireTimers();
  assert.equal(requests.length, 1);
  requests[0].respond();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 2);
  assert.equal(requests[1].payload.content, "随后补充");
  assert.equal(requests[1].payload.original, "初稿");
  requests[1].respond();
  await saving;
  assert.equal(state.dateData.first_board_notes[firstDay], "随后补充");
  assert.equal(state.tierNoteDrafts.size, 0);
});

test("first-board and legacy notes compare the text that was originally opened", async () => {
  const {state, handlers, requests, errors, expireTimers} = setup();
  state.meta.storage_id = "local-archive";
  const legacyKey = day + "/up/2";
  for (const tierNote of [sharedKey, legacyKey]) {
    handlers.input({target: {dataset: {tierNote}, value: "新内容", defaultValue: "原文字"}});
  }
  const pending = expireTimers();
  assert.equal(requests.length, 2);
  for (const request of requests) {
    assert.equal(request.payload.original, "原文字");
    assert.equal(request.headers["X-Archive-Id"], "local-archive");
    request.respond(false);
  }
  await pending;
  assert.equal(errors.length, 2);
  assert.equal(state.tierNoteDrafts.get(sharedKey).content, "新内容");
  assert.equal(state.tierNoteDrafts.get(legacyKey).content, "新内容");
});

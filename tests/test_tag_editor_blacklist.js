// Exercise the real dialog workflow without changing the user's database.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const template = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const elements = new Map();
const calls = [];
let stored = false, pending = null, fail = false, dateRenders = 0;
let storedProvinces = null, sourceProvince = "浙江省", storedTags = ["水泥"], tagRevision = 2;
const provinceOptions = ["北京市", "浙江省", "广西壮族自治区"];
const effectiveProvinces = () => storedProvinces ?? (sourceProvince ? [sourceProvince] : []);
const dateRefreshes = [];
const board = {scrollLeft: 340};
const element = id => {
  if (!elements.has(id)) elements.set(id, {value: "", disabled: false, checked: false, hidden: false, style: {}, listeners: {},
    setCustomValidity() {}, setAttribute(name,value) {this[name]=value;}, removeAttribute(name) {delete this[name];},
    set innerHTML(value) {
      this.markup = value;
      this.removeButtons = [...value.matchAll(/<button\b([^>]*data-remove-stock-province="\d+"[^>]*)>/g)]
        .map(([, attributes]) => ({disabled:/\bdisabled\b/.test(attributes), matches:selector => selector === "[data-remove-stock-province]"}));
    },
    get innerHTML() { return this.markup; },
    querySelector: selector => selector === ".industry-board" ? board : null,
    querySelectorAll(selector) {
      return ["select, button", "[data-remove-stock-province]"].includes(selector) ? this.removeButtons ?? [] : [];
    }, reportValidity: () => true,
    addEventListener(name, listener) { this.listeners[name] = listener; }, focus() {},
    showModal() { this.open = true; }, close() { this.open = false; }});
  return elements.get(id);
};
const context = vm.createContext({
  URLSearchParams, clearTimeout, $: element, window: {scrollX: 0, scrollY: 400, scrollTo() {}},
  state: {tab: "date", requests: {}, meta: {capabilities: {edit_tags: true, edit_blacklist: true}},
    dateData: {rows: [{code:"600668",blacklisted:false},{code:"600802",blacklisted:false}],
      suspended_rows: [{code:"600668",blacklisted:false}], daily_leaders: {morning: {rows: [{code:"600668",blacklisted:false}]}, tail: {rows: [{code:"600668",blacklisted:false}]}}},
    stockData: {stock: {code:"600668",blacklisted:false}}, selectedStock: {code:"600668",blacklisted:false}},
  renderDate: () => { dateRenders++; board.scrollLeft = 0; }, updateIndustryNavigation() {},
  request: async (url, channel, options) => {
    calls.push({url, body: options?.method === "POST" ? JSON.parse(options.body) : null,
      ...(channel === "tags" ? {onReadRetry: options?.onReadRetry} : {})});
    if (pending) await pending;
    if (fail) throw new Error("测试保存失败");
    if (url === "/api/tags") return {tags:[{name:"水泥",count:10}],revision:"catalog"};
    if (url.startsWith("/api/stock-tags")) {
      if (options?.method === "POST") {
        const body = JSON.parse(options.body);
        if ("province_overrides" in body) storedProvinces = body.province_overrides;
        if ("tags" in body) { storedTags = body.tags; tagRevision++; }
      }
      const provinces = effectiveProvinces();
      return {code:"600668", name:"尖峰集团", tags:storedTags, revision:tagRevision, blacklisted:stored,
        source_province:sourceProvince, registered_province:provinces[0] ?? null, registered_provinces:provinces,
        province_override:storedProvinces?.[0] ?? null, province_overrides:storedProvinces,
        province_options:provinceOptions};
    }
    stored = JSON.parse(options.body).action === "add";
    return {rows:stored ? [{code:"600668"}] : [],total:stored ? 1 : 0};
  }, renderDateDetails() {
    const row = context.state.dateData.rows[0];
    const {columns} = context.buildIndustryColumns([row], null, context.state.grouping);
    dateRefreshes.push(Array.from(columns, column => column.labels[0]));
  }
});
function load(from, to) { vm.runInContext(source.slice(source.indexOf(from), source.indexOf(to)), context); }
load("function escapeHTML", "function textValue");
load("function dateLeaderRows", "function applyDateMarketCaps");
load("function canEditBlacklist", "function blacklistError");
load("function stockTags", "function canEditTags");
load("function canEditTags", "function renderTagEditor");
load("function renderTagEditor", "function renderTable");
load('$("add-stock-province").addEventListener', '$("retry-stock-note").addEventListener');
context.loadEditorNotes = async () => {};
(async () => {
  const badgeSlot = () => ({
    querySelector(selector) { return selector === ".stock-blacklist-badge:not(.stock-bond-badge)" ? this.badge : null; },
    insertAdjacentHTML(position, html) {
      assert.equal(position, "beforeend");
      assert.equal(html, context.renderStockBlacklistBadge());
      assert.ok(!this.badge);
      this.badge = {remove: () => { this.badge = null; }};
    },
  });
  const compact = badgeSlot(), highlighted = badgeSlot(), ordinary = badgeSlot();
  const cards = [ordinary, highlighted, compact].map(slot => ({
    classList: {"latest-limit-up": slot === highlighted, contains(name) { return !!this[name]; }, toggle(name, active) { this[name] = active; }},
    querySelector(selector) {
      if (selector === ".date-compact-meta" && slot === compact) return slot;
      return selector.includes(".date-leader-identity") ? slot : null;
    },
  }));
  element("date-view").querySelectorAll = selector => selector === '[data-card-code="600668"]' ? cards : [];
  context.state.dateDown = {data: {rows: [{code: "600668"}]}};
  context.state.dateBroken = {data: {rows: [{code: "600668"}]}};
  await context.openStockEditor("600668");
  assert.equal(typeof calls.find(call => call.url.startsWith("/api/stock-tags?"))?.onReadRetry, "function",
    "opening the tags pane enables automatic read retries");
  assert.equal(element("tag-blacklist").checked, false);
  assert.equal(element("tag-blacklist").disabled, false);
  context.state.tagDraft = ["未保存的标签"];
  element("tag-blacklist").checked = true;
  let finish;
  pending = new Promise(resolve => { finish = resolve; });
  const save = context.changeTagBlacklist();
  assert.equal(element("tag-blacklist").disabled, true);
  assert.equal(element("save-tags").disabled, true);
  context.closeStockEditor();
  assert.equal(element("tag-dialog").open, true, "closing is blocked during persistence");
  await context.changeTagBlacklist();
  await context.finishStockEditor(true);
  assert.equal(calls.filter(call => call.body).length, 1, "no duplicate or tag write while blacklist is saving");
  finish(); await save; pending = null;
  assert.equal(stored, true);
  assert.deepEqual(calls.at(-1), {url:"/api/blacklist",body:{code:"600668",action:"add"}});
  assert.equal(context.state.dateData.rows[0].blacklisted, true);
  assert.equal(context.state.dateData.rows[1].blacklisted, false);
  assert.equal(context.state.dateData.suspended_rows[0].blacklisted, true);
  assert.equal(context.state.dateData.daily_leaders.morning.rows[0].blacklisted, true);
  assert.equal(context.state.dateData.daily_leaders.tail.rows[0].blacklisted, true);
  assert.equal(context.state.dateDown.data.rows[0].blacklisted, true);
  assert.equal(context.state.dateBroken.data.rows[0].blacklisted, true);
  assert.ok(cards.every(card => card.classList["blacklisted-stock"]), "all matching cards update immediately");
  assert.ok(compact.badge);
  assert.ok(highlighted.badge && !ordinary.badge);
  context.syncTagBlacklistMembership("600668", false, {rows: [], total: 0});
  assert.ok(cards.every(card => !card.classList["blacklisted-stock"]));
  assert.equal(compact.badge, null);
  assert.equal(highlighted.badge, null);
  assert.ok(cards[1].classList.contains("latest-limit-up"));
  context.syncTagBlacklistMembership("600668", true, {rows: [{code: "600668"}], total: 1});
  assert.equal(dateRenders, 0, "blacklist changes never rebuild the rankings or board");
  assert.equal(board.scrollLeft, 340, "matrix scroll stays in place");
  assert.deepEqual(context.state.tagDraft, ["未保存的标签"], "checkbox does not save or overwrite tag drafts");
  context.closeStockEditor();
  await context.openStockEditor("600668");
  assert.equal(element("tag-blacklist").checked, true, "reopening reads persistent membership");
  element("tag-blacklist").checked = false;
  await context.changeTagBlacklist();
  assert.equal(stored, false);
  assert.equal(context.state.selectedStock.blacklisted, false, "the existing stock detail updates immediately");
  element("tag-blacklist").checked = true; fail = true;
  await context.changeTagBlacklist(); fail = false;
  assert.equal(element("tag-blacklist").checked, false, "failed requests restore the last confirmed checkbox state");
  assert.equal(element("tag-blacklist-error").hidden, false);
  assert.equal(element("tag-blacklist").disabled, false);
  assert.equal(element("save-tags").disabled, false);
  const count = calls.length;
  context.state.meta.capabilities.edit_blacklist = false;
  context.updateTagEditorControls();
  await context.changeTagBlacklist();
  assert.equal(calls.length, count, "read-only capability blocks writes");
  assert.equal(element("tag-blacklist-control").hidden, true);
  context.state.meta.capabilities.edit_blacklist = true;
  context.state.tagEditorData = null;
  context.updateTagEditorControls();
  assert.equal(element("tag-blacklist").disabled, true, "membership cannot change before loading finishes");

  context.closeStockEditor();
  context.state.tab = "date";
  context.state.grouping = "region";
  await context.openStockEditor("600668");
  const provinceList = element("stock-province-list");
  const addProvince = element("add-stock-province");
  const removeButtons = () => provinceList.querySelectorAll("[data-remove-stock-province]");
  const removeProvince = index => provinceList.listeners.click({target:{closest:() => ({dataset:{removeStockProvince:String(index)}})}});
  const provinceControls = template.split('class="stock-province-controls">')[1].split("</section>")[0];
  assert.match(provinceControls, /id="stock-province-list"[^>]*><\/div>\s*<label[^>]*>[^<]*<\/label>\s*<select id="add-stock-province"[^>]*><\/select>/,
    "label rows and add select share one layout container");
  assert.doesNotMatch(provinceControls, /恢复自动识别|id="restore-stock-provinces"/);
  assert.equal(context.state.stockProvinceDraft, null);
  assert.match(provinceList.innerHTML, /data-stock-province="0"/);
  assert.match(provinceList.innerHTML, /浙江省/);
  assert.deepEqual(removeButtons().map(button => button.disabled), [true], "the single automatic address cannot be removed");
  removeProvince(0);
  assert.equal(context.state.stockProvinceDraft, null);
  assert.equal(addProvince.disabled, false);
  assert.match(addProvince.innerHTML, /<option value="广西壮族自治区">/);
  assert.doesNotMatch(addProvince.innerHTML, /<option value="浙江省">/, "already selected labels cannot be added again");
  const oldWrites = calls.filter(call => call.body).length;
  await context.finishStockEditor(true);
  assert.equal(calls.filter(call => call.body).length, oldWrites, "saving an unchanged automatic address does not make a write");
  await context.openStockEditor("600668");
  const addresses = () => Array.from(context.state.stockProvinceDraft || []);
  addProvince.listeners.change({target:{value:"广西壮族自治区"}});
  context.editStockProvince(undefined, "广西壮族自治区");
  assert.deepEqual(addresses(), ["浙江省", "广西壮族自治区"]);
  assert.deepEqual(removeButtons().map(button => button.disabled), [false, false]);
  fail = true;
  await context.finishStockEditor(true);
  fail = false;
  assert.equal(element("tag-dialog").open, true);
  assert.deepEqual(addresses(), ["浙江省", "广西壮族自治区"], "a failed write keeps both address labels");
  assert.equal(addProvince.disabled, false);
  await context.finishStockEditor(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls.filter(call => call.body).at(-1), {url:"/api/stock-tags",
    body:{code:"600668", province_overrides:["浙江省", "广西壮族自治区"], previous_province_overrides:null}});
  assert.equal(element("tag-dialog").open, false);
  assert.deepEqual(dateRefreshes, [["广西", "浙江"]], "saved addresses appear together on the regional board");
  assert.equal(board.scrollLeft, 340);

  await context.openStockEditor("600668");
  assert.deepEqual(addresses(), ["浙江省", "广西壮族自治区"], "reopening reads both addresses");
  provinceList.listeners.change({target:{matches:() => true, dataset:{stockProvince:"1"}, value:"北京市"}});
  await context.finishStockEditor(true);
  assert.deepEqual(calls.filter(call => call.body).at(-1).body, {code:"600668", province_overrides:["浙江省", "北京市"],
    previous_province_overrides:["浙江省", "广西壮族自治区"]});

  await context.openStockEditor("600668");
  removeProvince(1);
  assert.deepEqual(addresses(), ["浙江省"], "deleting one row keeps the other address");
  assert.deepEqual(removeButtons().map(button => button.disabled), [true]);
  removeProvince(0);
  assert.deepEqual(addresses(), ["浙江省"], "even a dispatched click cannot remove the last address");
  await context.finishStockEditor(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls.filter(call => call.body).at(-1), {url:"/api/stock-tags",
    body:{code:"600668", province_overrides:["浙江省"], previous_province_overrides:["浙江省", "北京市"]}});
  assert.deepEqual(dateRefreshes.at(-1), ["浙江"]);

  storedProvinces = [];
  await context.openStockEditor("600668");
  assert.equal(provinceList.innerHTML, "");
  assert.equal(addProvince.disabled, false);
  assert.match(addProvince.innerHTML, /<option value="">选择地址<\/option>/);
  addProvince.listeners.change({target:{value:"广西壮族自治区"}});
  await context.finishStockEditor(true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls.filter(call => call.body).at(-1), {url:"/api/stock-tags",
    body:{code:"600668", province_overrides:["广西壮族自治区"], previous_province_overrides:[]}});
  assert.deepEqual(dateRefreshes.at(-1), ["广西"], "a legacy empty override can select its first address manually");

  storedProvinces = null;
  sourceProvince = null;
  await context.openStockEditor("600668");
  assert.equal(addProvince.disabled, false);
  assert.match(addProvince.innerHTML, /<option value="">选择地址<\/option>/);
  context.state.tagDraft.push("新标签");
  await context.finishStockEditor(true);
  assert.deepEqual(calls.filter(call => call.body).at(-1).body, {code:"600668", tags:["水泥", "新标签"], revision:2},
    "a stock with no known address can still save unrelated labels");

  await context.openStockEditor("600668");
  addProvince.listeners.change({target:{value:"北京市"}});
  assert.deepEqual(removeButtons().map(button => button.disabled), [true]);
  removeProvince(0);
  assert.deepEqual(addresses(), ["北京市"], "the first manually selected address must remain");
  await context.finishStockEditor(true);
  assert.deepEqual(calls.filter(call => call.body).at(-1).body, {code:"600668", province_overrides:["北京市"], previous_province_overrides:null});

  const snapshot = await context.request("/api/stock-tags?code=600668", "tags");
  context.request = async (url, channel, options) => {
    options.onCached(snapshot);
    return {...snapshot, tags: ["另一窗口的标签"], province_overrides: ["浙江省"]};
  };
  const warm = context.openStockEditor("600668");
  assert.equal(element("tag-editor-loading").hidden, true);
  assert.equal(element("tag-new").disabled, false);
  assert.deepEqual(addresses(), ["北京市"]);
  context.state.tagDraft.push("未保存的标签");
  await warm;
  assert.equal(context.state.tagDraft.at(-1), "未保存的标签");
  context.closeStockEditor();
  const moving = context.openStockEditor("600668");
  addProvince.listeners.change({target:{value:"广西壮族自治区"}});
  await moving;
  assert.deepEqual(addresses(), ["北京市", "广西壮族自治区"], "a recheck preserves unsaved address changes");
  context.closeStockEditor();
  await context.openStockEditor("600668");
  assert.deepEqual(Array.from(context.state.tagDraft), ["另一窗口的标签"]);
  assert.deepEqual(addresses(), ["浙江省"]);
  console.log("Tag editor blacklist and address writes, persistence, independent drafts, and error/busy guards: passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });

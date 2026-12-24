const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {test} = require("node:test");
const vm = require("node:vm");

const html = readFileSync(join(__dirname, "../web/index.html"), "utf8");
const source = readFileSync(join(__dirname, "../web/abnormal.js"), "utf8");
const appSource = readFileSync(join(__dirname, "../web/app.js"), "utf8");
const preferenceSource = readFileSync(require.resolve("../web/personal-preferences.js"), "utf8");
const preferences = appSource.match(/^const STOCK_FILTER_PREFIX = .*;$/m)[0] + "\n" +
  appSource.slice(appSource.indexOf("function sharedStockFilterEnabled"), appSource.indexOf("function syncStockFilter"));
const day = "2026-12-01";

function makePage(candidates, quotesFor, {
  confirmed = [], monitor = {rows: []}, disclosurePending = false, disclosureMissingDates = [],
  liveToday, queryDates = [day], overviewFor = data => data, suspensionsFor, clock, storage = new Map(),
} = {}) {
  const elements = new Map(), listeners = new Map(), calls = [];
  function element(id) {
    assert.doesNotMatch(id, /^abnormal-direction/);
    if (!elements.has(id)) elements.set(id, {
      hidden: false,
      setAttribute(name, value) { this[name] = value; },
      addEventListener(type, handler) { listeners.set(id + ":" + type, handler); },
      replaceChildren() { this.innerHTML = ""; },
    });
    return elements.get(id);
  }
  let savedParams;
  const context = vm.createContext({
    document: {hidden: false, addEventListener() {}},
    $: element, URLSearchParams, clearTimeout, clearInterval, ...clock?.globals,
    localStorage: {getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value)},
    state: {tab: "abnormal", meta: {query_dates: queryDates, live: {today: liveToday}}, requests: {}},
    numberValue: (value, digits) => Number(value).toFixed(digits), escapeHTML: String,
    stockDetailHref: (date, code) => "?" + new URLSearchParams({date, code}),
    updateURL() {
      savedParams = new URLSearchParams();
      page.urlParams(savedParams);
    },
    async request(url, channel) {
      calls.push(url);
      const {pathname, searchParams: params} = new URL(url, "http://localhost");
      if (channel === "abnormal-metrics") {
        return {rows: await quotesFor(params.get("codes").split(","), params)};
      }
      const date = params.get("date") || day;
      if (pathname === "/api/abnormal/suspensions") return suspensionsFor(date, params);
      return overviewFor({date, confirmed, confirmed_dates: [date], disclosure_pending: disclosurePending,
        disclosure_missing_dates: disclosureMissingDates, unavailable_sources: [], candidates, monitor}, params);
    },
  });
  vm.runInContext(preferenceSource, context);
  context.PersonalPreferences.initialize(false);
  vm.runInContext(preferences, context);
  const page = vm.runInContext(source + "\nabnormalPage", context);
  page.bind();
  return {page, element, listeners, calls, storage, urlParams: () => savedParams};
}

const settle = () => new Promise(resolve => setImmediate(resolve));

function deferred() {
  let resolve, reject;
  const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
  return {promise, resolve, reject};
}

function makeClock() {
  let now = Date.parse(day + "T09:30:00+08:00"), id = 0;
  const tasks = new Map();
  class ClockDate extends Date {
    constructor(...values) { super(...(values.length ? values : [now])); }
    static now() { return now; }
  }
  const schedule = repeat => (run, delay) => {
    tasks.set(++id, {run, at: now + delay, repeat: repeat ? delay : 0});
    return id;
  };
  return {
    globals: {
      Date: ClockDate, setTimeout: schedule(false), setInterval: schedule(true),
      clearTimeout: task => tasks.delete(task), clearInterval: task => tasks.delete(task),
    },
    async advance(ms) {
      const target = now + ms;
      while (true) {
        const next = [...tasks].sort((a, b) => a[1].at - b[1].at)[0];
        if (!next || next[1].at > target) break;
        const [task, {at, run, repeat}] = next;
        now = at;
        if (repeat) tasks.get(task).at += repeat;
        else tasks.delete(task);
        run();
        await settle();
      }
      now = target;
    },
  };
}

test("today refresh remains on its 30-minute opening cadence after a manual refresh", async () => {
  const previous = "2026-11-30";
  const minute = 60000;
  const clock = makeClock();
  const opening = deferred();
  let firstOverview;
  const {page, listeners, calls} = makePage([], () => [], {
    liveToday: day, queryDates: [previous, day], clock,
    overviewFor(data) {
      if (firstOverview) return data;
      firstOverview = data;
      return opening.promise;
    },
  });
  const overviewDates = () => calls.filter(url => url.startsWith("/api/abnormal?")).map(url =>
    new URL(url, "http://localhost").searchParams.get("date"));

  page.restore(new URLSearchParams({date: day}));
  const opened = page.load();
  await clock.advance(5 * minute);
  opening.resolve(firstOverview);
  await opened;
  assert.deepEqual(overviewDates(), [day]);

  await clock.advance(5 * minute);
  listeners.get("abnormal-refresh:click")();
  await settle();
  assert.deepEqual(overviewDates(), [day, day]);
  assert.match(calls.at(-1), /[?&]refresh=1(?:&|$)/);

  await clock.advance(20 * minute - 1);
  assert.deepEqual(overviewDates(), [day, day]);
  await clock.advance(1);
  assert.deepEqual(overviewDates(), [day, day, day]);
  await clock.advance(30 * minute);
  assert.deepEqual(overviewDates(), [day, day, day, day]);

  listeners.get("abnormal-date:change")({target: {value: previous}});
  await settle();
  assert.deepEqual(overviewDates(), [day, day, day, day, previous]);
  await clock.advance(60 * minute);
  assert.deepEqual(overviewDates(), [day, day, day, day, previous]);
  page.leave();
});

test("same-date refresh retains successful quotes until replacement and when fresh quotes fail", async () => {
  const candidates = [{code: "002771", name: "真视通"}, {code: "605255", name: "天普股份"}];
  const freshQuotes = deferred(), unavailable = deferred();
  let round = 0;
  const {page, element, listeners, calls} = makePage(candidates, codes => {
    if (++round === 2) return freshQuotes.promise;
    if (round === 3) return unavailable.promise;
    return codes.map((code, index) => ({code, price: 11.11 + index, today: {price: 21.21 + index, space: 10}}));
  });
  const rows = () => element("abnormal-metrics-rows").innerHTML;

  page.restore(new URLSearchParams({date: day}));
  await page.load();
  assert.match(rows(), /真视通.*¥11\.11.*¥21\.21.*天普股份.*¥12\.11.*¥22\.21/);

  listeners.get("abnormal-refresh:click")();
  await settle();
  assert.equal(round, 2);
  assert.match(calls.at(-1), /[?&]refresh=1(?:&|$)/);
  assert.match(rows(), /真视通.*¥11\.11.*¥21\.21.*天普股份.*¥12\.11.*¥22\.21/);
  assert.doesNotMatch(rows(), /正在获取行情/);

  freshQuotes.resolve([
    {code: "002771", price: 13.13, today: {price: 23.23, space: 10}},
    {code: "605255", error: "行情暂缺"},
  ]);
  await settle();
  assert.match(rows(), /真视通.*¥13\.13.*¥23\.23.*天普股份.*¥12\.11.*¥22\.21/);
  assert.doesNotMatch(rows(), /¥11\.11|¥21\.21/);

  listeners.get("abnormal-refresh:click")();
  await settle();
  assert.equal(round, 3);
  unavailable.reject(new Error("行情来源暂缺"));
  await settle();
  assert.match(rows(), /真视通.*¥13\.13.*¥23\.23.*天普股份.*¥12\.11.*¥22\.21/);
});

test("abnormal metrics always render upward estimates even for legacy downward links", async () => {
  assert.equal(html.match(/\bid="abnormal-direction[^"]*"/)?.[0], undefined);
  const {page, element, calls, urlParams} = makePage([{code: "002771", name: "真视通"}], () => [{
    code: "002771", today: {price: 24.02, rule: "10日100%"},
    next: {price: 26.47, rule: "10日100%"}, official_reset_checked: true,
    deviations: {
      "10": {value: 63.38, start_date: "2026-11-18", lower_value: -9.36,
        lower_start_date: "2026-11-27", today_down: {price: 11.69, rule: "10日-50%"},
        next_down: {price: 11.69, rule: "10日-50%"}},
      "30": {value: 72.11, start_date: "2026-11-10", lower_value: -10.42},
    },
  }]);
  page.restore(new URLSearchParams({date: day, abnormal_direction: "down"}));
  await page.load();
  const rows = element("abnormal-metrics-rows").innerHTML;
  assert.match(rows, /\+63\.38%.*2026-11-18.*\+72\.11%.*2026-11-10.*¥24\.02.*¥26\.47/);
  assert.doesNotMatch(rows, /-9\.36%|-10\.42%|¥11\.69|2026-11-27/);
  assert.match(element("abnormal-metrics-status").textContent, /^上涨触发/);
  assert.equal(urlParams().has("abnormal_direction"), false);
  assert.equal(urlParams().get("date"), day);
  assert.equal(calls.length, 2);
});

test("abnormal metrics rank by today's remaining points and hide only unmonitored stocks over 50", async () => {
  const cases = [
    {code: "600001", today: {price: 20, space: 50.01}},
    {code: "600003", today: {price: 20, space: 50}},
    {code: "600004", today: {price: 20, space: 78}, monitored: true},
    {code: "600005", today: {price: null, space: 80}},
    {code: "600006", today: {price: 20, space: null}},
    {code: "600007", today: {price: 20, space: 80, reached: true}},
    {code: "600008", today: {price: 20, pct: 55, space: 10}, next: {price: 40, space: 90}},
    {code: "600009", error: "行情暂缺"},
  ];
  const candidates = cases.map(({code, monitored}) => ({code, name: "样本" + code, monitored,
    monitor_period: monitored ? {start: "2026-11-30", end: "2026-12-14"} : null}));
  const {page, element, listeners, calls} = makePage(candidates, codes =>
    cases.filter(row => codes.includes(row.code)));
  const visible = () => [...element("abnormal-metrics-rows").innerHTML.matchAll(/data-stock-detail-link href="[^"<>]*code=(\d{6})"/g)]
    .map(match => match[1]);
  const more = element("abnormal-more");

  page.restore(new URLSearchParams({date: day}));
  await page.load();
  assert.deepEqual(visible(), ["600007", "600008", "600003", "600004", "600005", "600006", "600009"]);
  assert.match(element("abnormal-metrics-rows").innerHTML,
    /样本600004<\/a><\/strong><span class="abnormal-flag">重点监控<span class="abnormal-flag-period">2026-11-30 至 2026-12-14<\/span><\/span>/);
  const cells = element("abnormal-metrics-rows").innerHTML.split("样本600008")[1].split("</tr>")[0];
  assert.match(cells, /<strong>¥20\.00<\/strong><small>[^<]*\+55\.00% · 距 <strong class="abnormal-positive">10\.00<\/strong> 个百分点<\/small>/);
  assert.match(cells, /<strong>¥40\.00<\/strong><small>.*距 <strong class="abnormal-positive">90\.00<\/strong> 个百分点<\/small>/);
  assert.match(element("abnormal-metrics-status").textContent, /已收起 1 只/);
  assert.match(html, /id="abnormal-more"[^>]*>查看更多<\/button>/);
  assert.equal(more.hidden, false);
  assert.equal(more.disabled, false);
  assert.equal(calls.length, 2);

  listeners.get("abnormal-more:click")();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(visible(), ["600007", "600008", "600003", "600001", "600004", "600005", "600006", "600009"]);
  assert.equal(more.hidden, true);
  assert.equal(calls.length, 2);
});

test("the initial view includes nearby and monitored candidates beyond the first quote batch", async () => {
  const candidates = Array.from({length: 15}, (_, index) => ({
    code: String(600100 + index), name: "样本" + index, monitored: index === 14,
  }));
  const {page, element, listeners, calls} = makePage(candidates, codes => codes.map(code => ({
    code, name: "查询结果", today: {price: 20,
      space: code === "600112" ? 8.36 : ["600100", "600114", "600999"].includes(code) ? 80 : 30},
  })));
  const measured = () => calls.filter(url => url.startsWith("/api/abnormal/metrics?")).map(url =>
    new URL(url, "http://localhost").searchParams.get("codes").split(","));
  const rows = () => element("abnormal-metrics-rows").innerHTML;
  async function search(value) {
    element("abnormal-search").value = value;
    listeners.get("abnormal-search-form:submit")({preventDefault() {}});
    await new Promise(resolve => setImmediate(resolve));
  }

  page.restore(new URLSearchParams({date: day}));
  await page.load();
  assert.deepEqual(measured(), [candidates.slice(0, 12).map(row => row.code), candidates.slice(12).map(row => row.code)]);
  assert.doesNotMatch(rows(), /600100/);
  assert.match(rows(), /600112.*600101.*600114.*重点监控/);

  await search("600100");
  assert.match(rows(), /600100/);
  assert.equal(measured().length, 2);
  await search("样本0");
  assert.match(rows(), /600100/);
  assert.equal(measured().length, 2);
  await search("600999");
  assert.match(rows(), /600999/);
  assert.deepEqual(measured().at(-1), ["600999"]);

  await search("");
  assert.doesNotMatch(rows(), /600100|600999/);
  assert.match(rows(), /600112.*600114/);
  listeners.get("abnormal-more:click")();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(rows(), /600100/);
  assert.match(rows(), /600114/);
  assert.equal(measured().length, 3, "showing more uses the already measured candidates");

  await search("600100");
  await search("");
  assert.doesNotMatch(rows(), /600100|600999/);
  assert.match(rows(), /600112.*600114/);
  assert.equal(measured().length, 3);
});

test("abnormal filters default to on and request metrics only for newly visible candidates", async () => {
  const candidates = [
    {code: "002771", name: "真视通"},
    {code: "000711", name: "ST京蓝"},
    {code: "600365", name: "*ST通葡"},
    {code: "300949", name: "奥雅股份"},
    {code: "301313", name: "凡拓数创"},
    {code: "301030", name: "*ST仕净"},
    {code: "688585", name: "上纬新材"},
    {code: "689009", name: "九号公司-WD"},
  ];
  const quotesFor = codes => codes.map(code => ({code, official_reset_checked: true}));
  const {page, element, listeners, calls, storage, urlParams} = makePage(candidates, quotesFor);
  const stId = "abnormal-exclude-st", gemId = "abnormal-exclude-gem", starId = "abnormal-exclude-star";
  const st = element(stId), gem = element(gemId), star = element(starId);
  for (const id of [stId, gemId, starId]) {
    assert.ok(html.match(new RegExp('<input\\b(?=[^>]*\\bid="' + id + '")(?=[^>]*\\btype="checkbox")[^>]*>')),
      id + " must be a checkbox");
  }
  assert.ok(html.indexOf('id="' + starId + '"') > html.indexOf('id="' + gemId + '"'));
  const measured = () => calls.filter(url => url.startsWith("/api/abnormal/metrics?")).map(url =>
    new URL(url, "http://localhost").searchParams.get("codes").split(",").sort());
  const visible = () => candidates.filter(row => element("abnormal-metrics-rows").innerHTML.includes(row.code))
    .map(row => row.code);
  async function change(id, checked) {
    const input = element(id);
    input.checked = checked;
    listeners.get(id + ":change")({target: input, currentTarget: input});
    await new Promise(resolve => setImmediate(resolve));
  }

  page.restore(new URLSearchParams({date: day, exclude_st: "0", exclude_gem: "0"}));
  assert.equal(st.checked, true);
  assert.equal(gem.checked, true);
  assert.equal(star.checked, true);
  await page.load();
  assert.deepEqual(visible(), ["002771"]);
  assert.match(element("abnormal-metrics-status").textContent, /显示 1 \/ 1 只/);
  assert.deepEqual(measured(), [["002771"]]);
  const compact = urlParams();
  assert.equal(compact.toString(), "view=abnormal&date=" + day);

  const search = element("abnormal-search");
  search.value = "300949";
  listeners.get("abnormal-search-form:submit")({preventDefault() {}});
  assert.match(element("abnormal-metrics-rows").innerHTML, /匹配的股票已被屏蔽/);
  assert.equal(measured().length, 1);
  search.value = "689009";
  listeners.get("abnormal-search-form:submit")({preventDefault() {}});
  assert.match(element("abnormal-metrics-rows").innerHTML, /匹配的股票已被屏蔽/);
  assert.equal(measured().length, 1);
  search.value = "";
  listeners.get("abnormal-search-form:submit")({preventDefault() {}});

  await change(stId, false);
  assert.deepEqual(visible(), ["002771", "000711", "600365"]);
  assert.match(element("abnormal-metrics-status").textContent, /显示 3 \/ 3 只/);
  assert.deepEqual(measured(), [["002771"], ["000711", "600365"]]);

  await change(gemId, false);
  assert.deepEqual(visible(), candidates.slice(0, 6).map(row => row.code));
  assert.match(element("abnormal-metrics-status").textContent, /显示 6 \/ 6 只/);
  assert.deepEqual(measured(), [["002771"], ["000711", "600365"], ["300949", "301030", "301313"]]);

  await change(starId, false);
  assert.deepEqual(visible(), candidates.map(row => row.code));
  assert.match(element("abnormal-metrics-status").textContent, /显示 8 \/ 8 只/);
  assert.deepEqual(measured().at(-1), ["688585", "689009"]);
  assert.equal(measured().length, 4);

  await change(stId, true);
  assert.deepEqual(visible(), ["002771", "300949", "301313", "688585", "689009"]);

  await change(starId, true);
  assert.deepEqual(visible(), ["002771", "300949", "301313"]);
  assert.equal(measured().length, 4);
  assert.equal(urlParams(), compact, "changing a filter leaves the current history entry alone");

  const reloaded = makePage(candidates, quotesFor, {storage});
  reloaded.page.restore(new URLSearchParams({date: day, abnormal_st: "0", abnormal_gem: "1", abnormal_star: "0"}));
  assert.equal(reloaded.element(stId).checked, true);
  assert.equal(reloaded.element(gemId).checked, false);
  assert.equal(reloaded.element(starId).checked, true);
  await reloaded.page.load();
  const rendered = reloaded.element("abnormal-metrics-rows").innerHTML;
  assert.deepEqual(candidates.filter(row => rendered.includes(row.code)).map(row => row.code), ["002771", "300949", "301313"]);
  assert.equal(reloaded.urlParams().toString(), compact.toString(), "saved preferences take priority over old link parameters");
});

test("abnormal tabs share filters without requesting quotes outside the metrics tab", async () => {
  const candidates = [
    {code: "002771", name: "真视通", market: "SZ"},
    {code: "600365", name: "*ST通葡", market: "SH"},
    {code: "301313", name: "凡拓数创", market: "SZ"},
    {code: "689009", name: "九号公司-WD", market: "SH"},
    {code: "920871", name: "派特尔", market: "BJ"},
    {code: "836871", name: "北交所历史代码"},
  ];
  const confirmed = candidates.map(row => ({...row, date: day, reason: "10 日偏离", deviation_pct: 100}));
  const monitor = {
    fetched_at: day + "T11:30:00+08:00",
    rows: candidates.map(row => ({...row, start: day, end: "2026-12-14"})),
  };
  const {page, element, listeners, calls, urlParams} = makePage(
    candidates, codes => codes.map(code => ({code, official_reset_checked: true})), {confirmed, monitor});
  const search = element("abnormal-search-form");
  const visible = pane => candidates.filter(row => element("abnormal-" + pane + "-rows").innerHTML.includes(row.code))
    .map(row => row.code);
  function assertCount(pane, count) {
    const node = element("abnormal-" + pane + "-status");
    assert.match(pane === "watch" ? node.innerHTML : node.textContent,
      new RegExp("\\b" + count + "\\s*(?:/\\s*" + candidates.length + "\\s*)?条"));
  }
  const select = pane => listeners.get("abnormal-tabs:click")({
    target: {closest: () => ({dataset: {pane}})},
  });
  function show(id) {
    const input = element("abnormal-exclude-" + id);
    input.checked = false;
    listeners.get("abnormal-exclude-" + id + ":change")({target: input, currentTarget: input});
  }

  page.restore(new URLSearchParams({date: day, abnormal_tab: "confirmed"}));
  await page.load();
  assert.equal(search.hidden, true);
  assert.deepEqual(visible("confirmed"), ["002771"]);
  assertCount("confirmed", 1);
  assert.equal(calls.length, 1);

  show("st");
  assert.deepEqual(visible("confirmed"), ["002771", "600365"]);
  assertCount("confirmed", 2);
  assert.equal(urlParams().toString(), "view=abnormal&date=" + day + "&abnormal_tab=confirmed");
  assert.equal(calls.length, 1);

  select("watch");
  assert.equal(search.hidden, true);
  assert.deepEqual(visible("watch"), ["002771", "600365"]);
  assertCount("watch", 2);
  const watchURL = urlParams();
  assert.equal(watchURL.toString(), "view=abnormal&date=" + day + "&abnormal_tab=watch");
  show("gem");
  assert.deepEqual(visible("watch"), ["002771", "600365", "301313"]);
  assertCount("watch", 3);
  show("star");
  const all = candidates.map(row => row.code);
  assert.deepEqual(visible("watch"), all.slice(0, 4));
  assert.equal(element("abnormal-exclude-bse").checked, true);
  show("bse");
  assert.deepEqual(visible("watch"), all);
  assertCount("watch", 6);
  assert.equal(urlParams(), watchURL);
  assert.equal(calls.length, 1);

  select("confirmed");
  assert.deepEqual(visible("confirmed"), all);
  assertCount("confirmed", 6);
  select("metrics");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(search.hidden, false);
  assert.deepEqual(visible("metrics"), all);
  assert.equal(calls.length, 2);
  assert.deepEqual(new URL(calls[1], "http://localhost").searchParams.get("codes").split(","), all);

  const header = html.indexOf('class="abnormal-header"');
  const toolbar = html.indexOf('class="abnormal-toolbar"');
  const date = html.indexOf('id="abnormal-date"');
  const firstFilter = html.indexOf('id="abnormal-exclude-st"');
  const tabs = html.indexOf('id="abnormal-tabs"');
  const searchForm = html.indexOf('id="abnormal-search-form"');
  const panel = html.indexOf('id="abnormal-metrics"');
  assert.ok(header >= 0 && header < date && date < firstFilter && firstFilter < toolbar);
  assert.ok(toolbar < tabs && tabs < searchForm && searchForm < panel);
});

test("abnormal tabs share a default fund filter based on exchange codes", async () => {
  const securities = [
    {code: "002771", name: "真视通", market: "SZ"},
    {code: "600900", name: "样本基金投资", market: "SH"},
    {code: "123273", name: "三江转债", market: "SZ"},
    {code: "163001", name: "样本公司债", market: "SH"},
    {code: "580000", name: "宝钢JTB1", market: "SH"},
    {code: "513500", name: "标普500", market: "SH"},
    {code: "159660", name: "纳指100", market: "SZ"},
    {code: "160119", name: "中证500", market: "SZ"},
    {code: "508001", name: "红土盐田港", market: "SH"},
    {code: "588000", name: "科创50", market: "SH"},
  ];
  const retained = securities.slice(0, 5).map(row => row.code);
  const all = securities.map(row => row.code);
  const confirmed = securities.map(({market, ...row}) => ({
    ...row, exchange: market === "SH" ? "SSE" : "SZSE", date: day, reason: "样本披露",
  }));
  const monitor = {
    fetched_at: day + "T09:00:00+08:00",
    rows: securities.map(row => ({...row, start: day, end: "2026-12-14"})),
  };
  const candidates = [...securities.slice(0, 2), ...securities.slice(5)];
  const {page, element, listeners, calls, urlParams} = makePage(
    candidates, codes => codes.map(code => ({code, official_reset_checked: true})), {confirmed, monitor});
  const control = element("abnormal-exclude-fund");
  const visible = pane => all.filter(code => element("abnormal-" + pane + "-rows").innerHTML.includes(code));
  function select(pane) {
    listeners.get("abnormal-tabs:click")({target: {closest: () => ({dataset: {pane}})}});
  }
  function setFilter(checked) {
    control.checked = checked;
    listeners.get("abnormal-exclude-fund:change")({target: control, currentTarget: control});
  }

  assert.ok(/<input\b(?=[^>]*\bid="abnormal-exclude-fund")(?=[^>]*\btype="checkbox")[^>]*>/.test(html),
    "fund filter must be a checkbox");
  page.restore(new URLSearchParams({date: day, abnormal_tab: "watch"}));
  await page.load();
  assert.equal(control.checked, true);
  assert.deepEqual(visible("watch"), retained);
  assert.equal(urlParams().toString(), "view=abnormal&date=" + day + "&abnormal_tab=watch");
  select("confirmed");
  assert.deepEqual(visible("confirmed"), retained);
  setFilter(false);
  assert.deepEqual(visible("confirmed"), all);
  assert.equal(urlParams().toString(), "view=abnormal&date=" + day + "&abnormal_tab=confirmed");
  select("watch");
  assert.deepEqual(visible("watch"), all);
  setFilter(true);
  assert.deepEqual(visible("watch"), retained);
  assert.equal(urlParams().toString(), "view=abnormal&date=" + day + "&abnormal_tab=watch");
  assert.equal(calls.length, 1);

  select("metrics");
  await settle();
  assert.deepEqual(visible("metrics"), retained.slice(0, 2));
  assert.equal(calls.length, 2);
  assert.deepEqual(new URL(calls[1], "http://localhost").searchParams.get("codes").split(","), retained.slice(0, 2));
  element("abnormal-search").value = "513500";
  listeners.get("abnormal-search-form:submit")({preventDefault() {}});
  await settle();
  assert.deepEqual(visible("metrics"), []);
  assert.equal(calls.length, 2);

  const legacy = makePage([], () => [], {monitor});
  legacy.page.restore(new URLSearchParams({date: day, abnormal_tab: "watch", abnormal_fund: "0"}));
  await legacy.page.load();
  assert.equal(legacy.element("abnormal-exclude-fund").checked, false);
  assert.equal(legacy.urlParams().toString(), "view=abnormal&date=" + day + "&abnormal_tab=watch");

  const reloaded = makePage([], () => [], {monitor, storage: legacy.storage});
  reloaded.page.restore(legacy.urlParams());
  await reloaded.page.load();
  assert.equal(reloaded.element("abnormal-exclude-fund").checked, false);
  const watchRows = reloaded.element("abnormal-watch-rows").innerHTML;
  assert.deepEqual(all.filter(code => watchRows.includes(code)), all);
  assert.equal(calls.filter(url => url.startsWith("/api/abnormal/metrics?")).length, 1);
});

test("all four abnormal stock lists link to stock details on the selected day", async () => {
  const previous = "2026-11-30";
  const rows = {
    metrics: {code: "002579", name: "中京电子", market: "SZ"},
    confirmed: {code: "002685", name: "华东重机", market: "SZ", date: "2026-11-25"},
    watch: {code: "002771", name: "真视通", market: "SZ", start: "2026-11-27"},
    suspended: {code: "603030", name: "全筑股份", market: "SH", start: "2026-11-27T09:30:00"},
  };
  const {page, element, listeners} = makePage([rows.metrics], () => [{...rows.metrics, price: 20.7}], {
    confirmed: [rows.confirmed],
    monitor: {rows: [rows.watch]},
    suspensionsFor: date => ({date, status: "ok", rows: [rows.suspended]}),
    queryDates: [previous, day],
  });
  function assertLink(pane, date) {
    const {code, name} = rows[pane];
    assert.ok(element("abnormal-" + pane + "-rows").innerHTML.includes(
      `<a data-stock-detail-link href="?date=${date}&code=${code}">${name}</a>`), pane);
  }

  page.restore(new URLSearchParams({date: day}));
  await page.load();
  for (const pane of ["metrics", "confirmed", "watch"]) assertLink(pane, day);
  listeners.get("abnormal-tabs:click")({target: {closest: () => ({dataset: {pane: "suspended"}})}});
  await settle();
  assertLink("suspended", day);
  listeners.get("abnormal-previous:click")();
  await settle();
  assertLink("suspended", previous);
});

test("direct suspension links fetch only suspensions and reuse the shared filters", async () => {
  const rows = [
    {code: "603030", name: "全筑股份", market: "SH", reason: "交易异常波动"},
    {code: "600180", name: "*ST瑞茂", market: "SH", reason: "交易异常波动"},
    {code: "300663", name: "科蓝软件", market: "SZ", reason: "刊登重要公告", resume: "2026-12-02"},
    {code: "688059", name: "华锐精密", market: "SH", reason: "拟筹划重大资产重组"},
    {code: "159660", name: "纳指100", market: "SZ", reason: "样本基金停牌"},
    {code: "920871", name: "派特尔", market: "BJ", reason: "公告"},
  ].map(row => ({start: day + "T09:30:00", end: null, resume: null, ...row}));
  const {page, element, listeners, calls, urlParams} = makePage([], () => [], {
    confirmed: [{code: "002771", name: "真视通", date: day, reason: "样本披露"}],
    suspensionsFor(date) {
      return {date, status: "ok", rows, fetched_at: date + "T09:10:00+08:00",
        source_url: "https://data.eastmoney.com/tfpxx/"};
    },
  });
  const requests = () => calls.map(url => {
    const {pathname, searchParams} = new URL(url, "http://localhost");
    return [pathname, searchParams.get("date")];
  });
  const rendered = () => element("abnormal-suspended-rows").innerHTML;
  const visibleCodes = () => rows.filter(row => rendered().includes(row.code)).map(row => row.code);

  assert.match(html, /id="abnormal-tab-suspended"[^>]*aria-controls="abnormal-suspended"/);
  page.restore(new URLSearchParams({date: day, abnormal_tab: "suspended"}));
  await page.load();
  assert.equal(element("abnormal-tab-suspended")["aria-selected"], "true");
  assert.equal(element("abnormal-search-form").hidden, true);
  assert.equal(element("abnormal-date").hidden, false);
  assert.equal(urlParams().get("abnormal_tab"), "suspended");
  assert.deepEqual(requests(), [["/api/abnormal/suspensions", day]]);
  assert.deepEqual(visibleCodes(), ["603030"]);
  assert.match(rendered(), /全筑股份.*2026-12-01.*交易异常波动/);

  for (const suffix of ["st", "gem", "star", "fund", "bse"]) {
    const id = "abnormal-exclude-" + suffix;
    const input = element(id);
    input.checked = false;
    listeners.get(id + ":change")({target: input, currentTarget: input});
  }
  assert.deepEqual(visibleCodes(), rows.map(row => row.code));
  assert.match(rendered(), /科蓝软件.*2026-12-02/);
  assert.deepEqual(requests(), [["/api/abnormal/suspensions", day]]);

  listeners.get("abnormal-tabs:click")({target: {closest: () => ({dataset: {pane: "confirmed"}})}});
  await settle();
  assert.deepEqual(requests(), [["/api/abnormal/suspensions", day], ["/api/abnormal", day]]);
  assert.match(element("abnormal-confirmed-rows").innerHTML, /真视通.*样本披露/);
  assert.equal(urlParams().get("abnormal_tab"), "confirmed");
});

test("shared date controls stay visible and load the selected day's monitoring list", async () => {
  const earliest = "2026-11-26", previous = "2026-11-30", previousSnapshot = "2026-11-27";
  const watchLists = {
    [earliest]: {rows: [], pending: false, fetched_at: null, historical_missing: true},
    [previous]: {
      rows: [{code: "002685", name: "华东重机", market: "SZ", start: previousSnapshot, end: "2026-12-08"}],
      snapshot_date: previousSnapshot, fetched_at: previousSnapshot + "T09:00:00+08:00",
    },
    [day]: {
      rows: [{code: "002771", name: "真视通", market: "SZ", start: day, end: "2026-12-14"}],
      snapshot_date: day, fetched_at: day + "T09:00:00+08:00",
    },
  };
  const {page, element, listeners, calls, urlParams} = makePage([], () => [], {
    queryDates: [earliest, previous, day],
    overviewFor(data) { return {...data, monitor: {...watchLists[data.date], query_date: data.date}}; },
    suspensionsFor(date) { return {date, status: "ok", rows: []}; },
  });
  const input = element("abnormal-date");
  const watched = () => element("abnormal-watch-rows").innerHTML;
  const watchStatus = () => element("abnormal-watch-status").innerHTML;
  const requested = () => calls.map(url => {
    const {pathname, searchParams} = new URL(url, "http://localhost");
    return [pathname, searchParams.get("date")];
  });
  const dateControls = ["abnormal-previous", "abnormal-date", "abnormal-next"];
  const tabsIndex = html.indexOf('id="abnormal-tabs"');
  for (const id of dateControls) {
    const controlIndex = html.indexOf('id="' + id + '"');
    assert.ok(controlIndex >= 0 && controlIndex < tabsIndex, id + " must precede the tabs");
  }
  function assertControlsVisible() {
    for (const id of dateControls) assert.equal(element(id).hidden, false, id);
  }
  function select(pane) {
    listeners.get("abnormal-tabs:click")({target: {closest: () => ({dataset: {pane}})}});
  }

  page.restore(new URLSearchParams({abnormal_tab: "watch"}));
  await page.load();
  assertControlsVisible();
  assert.equal(input.value, day);
  assert.equal(element("abnormal-next").disabled, true);
  assert.match(watched(), /真视通/);
  assert.match(watchStatus(), /名单日期 2026-12-01/);

  input.value = previous;
  listeners.get("abnormal-date:change")({target: input});
  await settle();
  assert.equal(input.value, previous);
  assert.equal(urlParams().get("date"), previous);
  assert.equal(urlParams().get("abnormal_tab"), "watch");
  assert.equal(element("abnormal-next").disabled, false);
  assert.match(watched(), /华东重机/);
  assert.doesNotMatch(watched(), /真视通/);
  assert.match(watchStatus(), /名单日期 2026-11-27/);
  assert.match(watchStatus(), /显示此前最近快照/);
  assert.doesNotMatch(watchStatus(), /待 09:00 更新/);

  listeners.get("abnormal-previous:click")();
  await settle();
  assert.equal(input.value, earliest);
  assert.equal(element("abnormal-previous").disabled, true);
  assert.doesNotMatch(watched(), /华东重机|真视通/);
  assert.match(element("abnormal-watch-status").textContent, /所选日期及此前暂无已保存的重点监控名单/);
  assert.doesNotMatch(element("abnormal-watch-status").textContent, /待 09:00 更新/);

  listeners.get("abnormal-next:click")();
  await settle();
  assert.equal(input.value, previous);
  assert.match(watched(), /华东重机/);
  assert.deepEqual(requested(), [day, previous, earliest, previous].map(date => ["/api/abnormal", date]));

  for (const pane of ["confirmed", "metrics", "suspended", "watch"]) {
    select(pane);
    await settle();
    assertControlsVisible();
    assert.equal(input.value, previous);
  }
});

test("abnormal disclosures and monitoring distinguish pending, missing and saved morning data", async () => {
  const {page, element} = makePage([], () => [], {
    disclosurePending: true,
    monitor: {
      pending: true,
      snapshot_date: "2026-11-30",
      fetched_at: "2026-11-30T09:00:00+08:00",
      rows: [{code: "002771", name: "真视通", market: "SZ", start: day, end: "2026-12-14"}],
    },
  });
  page.restore(new URLSearchParams({date: day, abnormal_tab: "watch"}));
  await page.load();
  assert.match(element("abnormal-confirmed-status").textContent, /待 09:00 更新/);
  assert.match(element("abnormal-confirmed-rows").innerHTML, /待 09:00 更新，此前暂无已保存的披露/);
  assert.match(element("abnormal-watch-status").innerHTML, /待 09:00 更新.*名单日期 2026-11-30.*2026-11-30 09:00 获取/);
  assert.match(element("abnormal-watch-rows").innerHTML, /真视通/);

  const firstDay = makePage([], () => [], {disclosurePending: true, monitor: {pending: true, rows: []}});
  firstDay.page.restore(new URLSearchParams({date: day, abnormal_tab: "watch"}));
  await firstDay.page.load();
  assert.match(firstDay.element("abnormal-watch-status").textContent, /重点监控名单待 09:00 更新/);
  assert.match(firstDay.element("abnormal-watch-rows").innerHTML, /暂无已保存的重点监控名单/);

  const complete = makePage([], () => [], {
    monitor: {snapshot_date: day, fetched_at: day + "T09:00:00+08:00", rows: []},
  });
  complete.page.restore(new URLSearchParams({date: day, abnormal_tab: "watch"}));
  await complete.page.load();
  assert.match(complete.element("abnormal-confirmed-status").textContent, / · 交易日披露次日 09:00 更新$/);
  assert.match(complete.element("abnormal-confirmed-rows").innerHTML, /这段期间暂无严重异动披露/);
  assert.match(complete.element("abnormal-watch-status").innerHTML, /^每日 09:00 更新.*名单日期 2026-12-01/);
  assert.match(complete.element("abnormal-watch-rows").innerHTML, /已保存的名单为空/);

  const missing = makePage([], () => [], {
    disclosureMissingDates: ["2026-11-30"],
    monitor: {snapshot_date: "2026-11-30", fetched_at: "2026-11-30T09:00:00+08:00", unavailable: true, rows: []},
  });
  missing.page.restore(new URLSearchParams({date: day, abnormal_tab: "watch"}));
  await missing.page.load();
  assert.match(missing.element("abnormal-confirmed-status").textContent, /1 个交易日的披露未收录/);
  assert.match(missing.element("abnormal-confirmed-rows").innerHTML, /这段期间暂无已保存的披露/);
  assert.match(missing.element("abnormal-watch-status").innerHTML, /名单日期 2026-11-30.*最近一次取数失败/);
});

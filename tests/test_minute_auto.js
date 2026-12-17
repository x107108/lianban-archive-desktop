const assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const day = "2026-10-27", codes = Array.from({length: 8}, (_, i) => String(600001 + i));

function harness({beforePost, getDetail, coverage, startTime = "13:21:00", freshFirst = true, editable = true} = {}) {
  let now = Date.parse(`${day}T${startTime}+08:00`), active = 0, peak = 0;
  class Clock extends Date { constructor(...args) {super(...(args.length ? args : [now]));} static now() {return now;} }
  const elements = new Map(), posts = [], gets = [], records = [], positions = [], timelineChecks = [];
  const $ = id => {if (!elements.has(id)) elements.set(id, {hidden: false, textContent: "", disabled: false, checked: true, scrollTop: id === "minute-stock-list" ? 123 : 456, querySelector() {return null;}}); return elements.get(id);};
  const detail = code => ({date: day, stock: {code}, status: "partial", points: [{time: "09:30"}], fetched_at: "2026-10-27T13:21:00+08:00"});
  const context = vm.createContext({$, Date: Clock, document: {hidden: false, activeElement: null},
    state: {tab: "intraday", intradayDate: day, intradayGeneration: 1, minuteCompareCodes: codes.slice(0, 2), minuteCursorSlot: 7,
      minuteComparisons: new Map([[codes[0], {data: detail(codes[0])}]]), meta: {capabilities: {edit_tags: editable}, live: {enabled: true, polling: true, today: day}}},
    request: async (url, channel, options = {}) => {
      if (channel === "minute-live-overview") return {date: day, rows: codes.concat("600999").map(code => ({code})), total: 9};
      if (options.method === "POST") {
        const body = JSON.parse(options.body); posts.push(body); active++; peak = Math.max(peak, active);
        try {await beforePost?.(body, context); await new Promise(done => setImmediate(done)); return detail(body.code);} finally {active--;}
      }
      const code = new URL(url, "http://localhost").searchParams.get("code"); gets.push(code);
      return {...detail(code), needs_refresh: code !== codes[0] || !freshFirst, ...getDetail?.(code)};
    },
    loadMinuteTimeline: async options => {
      assert.equal(options.quiet, true);
      const date = context.state.intradayDate;
      timelineChecks.push(date);
      context.state.minuteTimelineData = {date, pool: [...codes, codes[2]].map(code => ({code})), coverage};
    },
    loadMinuteTagGroups() {}, updateMinuteDateNavigation() {}, renderMinuteList() {$("minute-stock-list").scrollTop = 0;},
    recordMinuteData(data) {records.push(data.stock.code);},
    refreshMinuteComparisonChart() {positions.push(context.state.minuteCursorSlot);},
    updateMinuteTimelineControls() {context.updateMinuteTimelineLiveStatus();}
  });
  vm.runInContext(source.slice(source.indexOf("async function requestMinuteData"), source.indexOf("function recordMinuteData")), context);
  vm.runInContext(source.slice(source.indexOf("async function refreshVisibleMinuteData"), source.indexOf("function minuteDisplayPoint")), context);
  return {context, $, posts, gets, records, positions, timelineChecks, advance(ms) {now += ms;}, peak: () => peak};
}

(async () => {
  const h = harness(), cycle = h.context.refreshVisibleMinuteData();
  await h.context.refreshVisibleMinuteData();
  await cycle;
  assert.deepEqual(h.gets.slice().sort(), codes, "the visible charts and entire timeline pool are checked once, with duplicate codes removed");
  assert.deepEqual(h.posts.map(body => body.code).sort(), codes.slice(1), "fresh cached series is reused while unselected timeline stocks acquire new data");
  assert.ok(h.posts.every(body => body.date === day && !body.force));
  assert.equal(h.peak(), 3, "one shared queue bounds all collection to three workers");
  assert.equal(h.context.state.minuteTimelineLiveStatus.failed, 0, "normal partial intraday data is successful, not an error");
  assert.deepEqual(h.positions, [7], "chart observation time is preserved");
  assert.equal(h.$("minute-stock-list").scrollTop, 123);
  assert.match(h.$("minute-timeline-live-status").textContent, /每分钟自动获取.*13:21:00/);
  await h.context.refreshVisibleMinuteData();
  assert.equal(h.gets.length, 8, "a completed cycle is not started again within one minute");
  h.advance(60000);
  await h.context.refreshVisibleMinuteData();
  assert.equal(h.gets.length, 16, "the next minute automatically checks the pool again");
  h.advance(60000); h.context.document.hidden = true;
  await h.context.refreshVisibleMinuteData();
  h.context.document.hidden = false; h.context.state.intradayDate = "2026-10-26";
  await h.context.refreshVisibleMinuteData();
  h.context.state.intradayDate = day; h.context.state.minuteTimelineCollecting = true;
  await h.context.refreshVisibleMinuteData();
  assert.equal(h.gets.length, 16, "background tabs, historical dates and manual collection do not start automatic work");

  const readOnly = harness({editable: false});
  readOnly.context.state.meta.minute_live_background = true;
  await readOnly.context.refreshVisibleMinuteData();
  assert.equal(readOnly.posts.length, 0, "read-only browsing never collects automatically");
  assert.deepEqual(readOnly.gets, codes.slice(0, 2), "read-only views do not sweep timeline stocks");

  const nonPool = "600999", liveCoverage = {total: 8, analyzed: 6, partial: 6};
  const background = harness({coverage: liveCoverage, getDetail: code => ({
    stock: {code, boards: code === nonPool ? 0 : 1}, provisional: true, needs_collection: true, needs_refresh: true
  })});
  background.context.state.meta.minute_live_background = true;
  background.context.state.minuteCompareCodes = [codes[0], nonPool];
  await background.context.refreshVisibleMinuteData();
  assert.deepEqual(background.gets, [codes[0], nonPool], "selected charts read cache and the timeline pool avoids per-stock requests");
  assert.deepEqual(background.posts.map(body => body.code), [nonPool], "only the explicitly selected non-pool stock is collected in the page");
  assert.deepEqual(background.timelineChecks, [day], "the timeline quietly follows the service's cache once each cycle");
  assert.match(background.$("minute-timeline-live-status").textContent, /后台每分钟自动采集.*6 \/ 8/);
  assert.deepEqual(background.positions, [7], "background collection also preserves chart position");
  await background.context.refreshVisibleMinuteData();
  assert.deepEqual(background.timelineChecks, [day]);
  background.advance(60000);
  background.context.state.minuteCompareCodes = [];
  await background.context.refreshVisibleMinuteData();
  assert.deepEqual(background.timelineChecks, [day, day], "a timeline with no selected charts still follows the latest cached series");

  const awaiting = harness({startTime: "15:13:00"});
  awaiting.context.updateMinuteTimelineLiveStatus();
  assert.match(awaiting.$("minute-timeline-live-status").textContent, /等待收盘涨停池确认.*自动补齐/);
  awaiting.context.state.meta.live.polling = false;
  await awaiting.context.refreshVisibleMinuteData();
  assert.deepEqual(awaiting.gets, codes.slice(0, 2), "without a confirmed pool there is no extra browser bulk request");

  const inProgress = {total: 8, analyzed: 7, partial: 2};
  const closed = harness({startTime: "15:13:00", coverage: inProgress, getDetail: code => ({
    stock: {code, boards: 1}, status: code === codes[0] ? "partial" : "ok", needs_refresh: true,
    needs_collection: code === codes[1]
  })});
  closed.context.state.meta.minute_backfill_dates = [day];
  closed.context.state.minuteTimelineData = {date: day, coverage: inProgress};
  await closed.context.refreshVisibleMinuteData();
  assert.deepEqual(closed.gets, codes.slice(0, 2), "the confirmed pool hands off to background backfill even before live polling ends");
  assert.deepEqual(closed.posts.map(body => body.code), [codes[1]], "the browser reads a pending covered stock but still requests its selected auction-only gap");
  assert.deepEqual(closed.timelineChecks, [day], "a recent incomplete pool quietly rereads its timeline");
  assert.match(closed.$("minute-timeline-live-status").textContent, /后台自动补采.*5 \/ 8.*3 只待补齐/);
  const outsideBackfill = "688001";
  await closed.context.requestMinuteData(day, outsideBackfill, `minute-live-${outsideBackfill}`);
  assert.equal(closed.posts.at(-1).code, outsideBackfill, "stocks outside the background market scope retain on-demand reads");

  const previous = "2026-10-26", completed = {total: 8, analyzed: 8, partial: 0};
  const historical = harness({coverage: completed});
  historical.context.state.meta.minute_backfill_dates = [previous];
  historical.context.state.intradayDate = previous;
  historical.context.state.minuteCompareCodes = [];
  historical.context.state.minuteTimelineData = {date: previous, coverage: inProgress};
  await historical.context.refreshVisibleMinuteData();
  assert.deepEqual(historical.timelineChecks, [previous]);
  assert.equal(historical.posts.length, 0, "historical coverage catches up via cache reads only");
  assert.match(historical.$("minute-timeline-live-status").textContent, /分时已补齐.*8 只.*完整分时/);
  historical.advance(60000);
  await historical.context.refreshVisibleMinuteData();
  assert.deepEqual(historical.timelineChecks, [previous], "completed historical coverage stops automatic reads");

  const sectors = harness();
  const requestedSectors = [];
  Object.assign(sectors.context.state, {intradayDate: previous, minuteCompareCodes: [], minuteSectorCatalog: {},
    minuteSectorCodes: ["complete", "partial", "missing", "error"], minuteSectorComparisons: new Map()});
  for (const name of sectors.context.state.minuteSectorCodes) {
    sectors.context.state.minuteSectorComparisons.set(name, {data: {status: name === "complete" ? "ok" : name},
      checkedAt: sectors.context.Date.now()});
  }
  sectors.context.loadMinuteSector = code => requestedSectors.push(code);
  await sectors.context.refreshVisibleMinuteData();
  assert.deepEqual(requestedSectors, [], "historical sectors respect the provider cooldown");
  sectors.advance(600000);
  sectors.context.state.meta.capabilities.edit_tags = false;
  await sectors.context.refreshVisibleMinuteData();
  assert.deepEqual(requestedSectors, [], "a read-only view cannot collect sector data");
  sectors.context.state.meta.capabilities.edit_tags = true;
  await sectors.context.refreshVisibleMinuteData();
  assert.deepEqual(requestedSectors, ["partial", "missing", "error"], "historical sector gaps can recover independently of completed stock charts");
  assert.equal(sectors.gets.length, 0);

  const failed = harness({freshFirst: false, beforePost: body => {if (body.code === codes[0]) throw Error("offline");}});
  const previousSeries = failed.context.state.minuteComparisons.get(codes[0]).data;
  await failed.context.refreshVisibleMinuteData();
  assert.equal(failed.context.state.minuteComparisons.get(codes[0]).data, previousSeries, "a failed refresh retains the visible cached series");
  assert.equal(failed.context.state.minuteTimelineLiveStatus.failed, 1);
  assert.match(failed.$("minute-timeline-live-status").textContent, /下分钟重试/);

  const switched = harness({beforePost: (body, context) => {context.state.intradayDate = "2026-10-26"; context.state.intradayGeneration++;}});
  await switched.context.refreshVisibleMinuteData();
  assert.ok(switched.posts.length <= 3, "changing dates stops launching the queued old-day work");
  assert.equal(switched.records.length, 0, "late responses cannot replace current-day UI");
  const changedScope = harness({beforePost: (body, context) => {changedScope.$("minute-timeline-exclude-gem").checked = false;}});
  await changedScope.context.refreshVisibleMinuteData();
  assert.ok(changedScope.posts.length <= 3, "changing the board scope stops the prior queue");
  assert.equal(changedScope.records.length, 0, "responses for the previous scope do not replace the new view");
  console.log("Minute timeline auto collection: full current pool, one-minute cadence, cache reuse, bounded concurrency, failures, history/read-only/background guards, date/scope cancellation and retained chart/list positions: passed.");
})().catch(error => {console.error(error); process.exitCode = 1;});

// Session totals use first seals, unique stocks and the current height/filter cohort.
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../web/app.js'), 'utf8');
const context = vm.createContext({canManageTags: () => true, state: {grouping: 'industry', meta: {latest_date: '2026-10-30',
  tag_hierarchy: [{name: '食品', parent: '消费'}, {name: '白酒', parent: '消费'}]}}});
vm.runInContext(source.slice(source.indexOf('function escapeHTML'), source.indexOf('function debounce')), context);
vm.runInContext(source.slice(source.indexOf('function stockTags'), source.indexOf('function renderTagEditor')), context);
const stock = (code, first_time, boards = 1, tags = ['消费', '食品', '白酒']) => ({code, name: code,
  date: '2026-10-30', first_time, last_time: '14:59:59', boards, tags});
const rows = ['09:25:00', '09:30:00', '10:54:32', '11:30:00', '13:00:00', '13:05:11', '14:02:03', '15:00:00']
  .map((clock, index) => stock(String(index + 1).padStart(6, '0'), clock));
const before = JSON.stringify(rows);
const header = (html, height = 1) => html.split(`data-board-height="${height}"`)[1].split('</header>')[1].split('</header>')[0];
const html = context.renderIndustryColumns(rows);
assert.match(html, /<h4>首板<\/h4><span><strong>8<\/strong> 只股票<\/span>/);
assert.ok(header(html).includes('>上 <strong>4</strong> 下 <strong>4</strong></span>'), 'first seals, including auction and session endpoints, determine AM/PM rather than last seals');
assert.ok(header(html).includes('上午 4 只，下午 4 只；共 8 只'), 'hover retains explicit counts and the unique-stock total');
assert.equal((html.match(/class="stock-session-summary"/g) || []).length, 1, 'overlapping child tags do not multiply the main count');
assert.equal((html.match(/data-card-code=/g) || []).length, 8, 'identical child groups reuse eight cards');
assert.ok(!html.includes('class="board-badge'), 'stock cards no longer show a board badge');
for (const row of rows) assert.ok(html.includes(`datetime="${row.first_time}" title="首次涨停时间：${row.first_time}">${row.first_time}</time>`));
const mixed = [...rows, stock('000010', null), stock('000011', '13:01:02', 3)];
const full = context.renderIndustryColumns(mixed);
assert.ok(header(full, 1).includes('上 <strong>4</strong> 下 <strong>4</strong> · 未知 <strong>1</strong>'));
assert.ok(header(full, 3).includes('上 <strong>0</strong> 下 <strong>1</strong>'), 'another board height has a separate session count');
assert.ok(header(context.renderIndustryColumns(rows.slice(0, 4))).includes('上 <strong>4</strong> 下 <strong>0</strong>'), 'filtered-out stocks cannot remain in session totals');
assert.ok(!context.renderStockCard(stock('000010', null)).includes('datetime='));
assert.ok(context.renderStockCard(stock('000010', null)).includes('title="首次涨停时间暂缺">—</time>'));
context.state.grouping = 'region';
assert.ok(!context.renderIndustryColumns(rows).includes('stock-session-summary'), 'region counts keep their existing meaning');
assert.equal(JSON.stringify(rows), before, 'display changes never rewrite the archive or tags');

// Historical clocks load once; today's missing clocks retry at the minute cadence.
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {value: '2026-10-30', innerHTML: '', textContent: '',
    setAttribute() {}, querySelectorAll: () => [], querySelector: () => null});
  return elements.get(id);
};
let requests = [], pending, fail = false, clock = 100000, shareTimer;
const daily = {date: '2026-10-30', data_status: 'ok', rows: [stock('000001', null)], time_coverage: {cached: false, missing: 1}};
const loader = vm.createContext({URLSearchParams, Date: {now: () => clock, parse: Date.parse}, $: element,
  setTimeout(callback, delay) {shareTimer = {callback, delay}; return 1;}, clearTimeout() {},
  state: {tab: 'date', meta: {capabilities: {edit_tags: true}}, requests: {}},
  setView() {}, clearError() {}, loadingHTML() {}, setStats() {}, updateDateNavigation() {}, updateURL() {}, loadShareholderAlerts() {},
  getDateQuery: () => new URLSearchParams({date: element('trade-date').value}),
  renderDate() {}, renderDateLeaders() {}, updateIndustryNavigation() {}, window: {scrollX: 0, scrollY: 0, scrollTo() {}},
  showError(error) {throw error;}, request: async (url, channel, options) => {
    requests.push({url, channel, options});
    if (channel === 'date') return {...daily};
    if (fail) throw Error('source unavailable');
    if (pending) await pending;
    return {date: daily.date, cached: false};
  }});
vm.runInContext(source.slice(source.indexOf('function updateDateSector('), source.indexOf('function renderDate')), loader);
(async () => {
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1);
  assert.equal(JSON.parse(requests.find(r => r.channel === 'date-times').options.body).details, true);
  assert.equal(requests.filter(r => r.channel === 'date').length, 2, 'successful supplementation re-reads the date once');
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'filter changes cannot repeatedly collect a missing date');
  loader.state.dateTimesRequested.clear(); requests = []; fail = true;
  await loader.loadDate();
  assert.equal(loader.state.dateData.time_coverage.missing, 1, 'a failed source leaves the original results available');
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'a failed source is not retried on every filter');
  loader.state.dateTimesRequested.clear(); requests = []; fail = false;
  loader.state.meta.capabilities.edit_tags = false;
  await loader.loadDate();
  assert.equal(requests.length, 1, 'read-only views never collect');
  loader.state.meta.capabilities.edit_tags = true; daily.data_status = 'provisional'; requests = [];
  await loader.loadDate();
  assert.equal(requests.length, 3, 'provisional snapshots can request date-validated source clocks');
  daily.data_status = 'ok'; daily.time_coverage.cached = true; requests = [];
  await loader.loadDate();
  assert.equal(requests.length, 1, 'an existing partial cache is reused');
  loader.state.dateTimesRequested.clear(); requests = [];
  daily.time_coverage.missing = 0; daily.daily_leaders = {needs_collection: true};
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'legacy caches with complete clocks can supplement ranking fields');
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'legacy ranking supplementation is attempted once per date');
  clock += 3600000;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 2, 'unavailable historical data can retry after an hour');
  loader.state.dateTimesRequested.clear(); requests = [];
  daily.daily_leaders = {needs_collection: false, micro: {missing: 1, retry_at: new Date(clock - 1).toISOString()}};
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'a cached 304 body cannot freeze a past retry deadline');
  assert.equal(shareTimer.delay, 60000, 'an expired cached deadline cannot start a tight timer loop');
  loader.state.dateTimesRequested.clear(); requests = [];
  daily.daily_leaders.micro.retry_at = new Date(clock + 600000).toISOString();
  await loader.loadDate();
  assert.equal(shareTimer.delay, 600000, 'historical share supplementation schedules the server ten-minute deadline');
  clock += 599999;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 0, 'historical shares wait for the retry deadline');
  clock++;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'historical shares retry at ten minutes');
  clock += 599999;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'a stale cached deadline cannot retry within ten minutes');
  clock++;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 2, 'the next share retry is not held by the former one-hour client limit');
  for (const live of [null, {today: daily.date}]) {
    loader.state.meta.live = live;
    daily.daily_leaders = {needs_collection: true, consecutive: {morning: {auction_missing: 1}}};
    loader.state.dateTimesRequested.clear(); requests = []; fail = true;
    await loader.loadDate();
    clock += 299999;
    await loader.loadDate({quiet: true});
    assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'auction retries respect the five-minute source cooldown');
    clock++;
    await loader.loadDate({quiet: true});
    assert.equal(requests.filter(r => r.channel === 'date-times').length, 2, 'a missing auction retries after cooldown even with complete clocks');
  }
  delete daily.daily_leaders; daily.time_coverage.missing = 1;
  loader.state.meta.live = {today: daily.date};
  loader.state.dateTimesRequested.clear(); requests = []; fail = true;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'today retries an incomplete cache');
  clock += 59999;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 1, 'filtering cannot retry a failure within the minute');
  clock++;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 2, 'today retries failures after one minute');
  fail = false; daily.data_status = 'provisional'; clock += 60000;
  await loader.loadDate();
  assert.equal(requests.filter(r => r.channel === 'date-times').length, 3, 'new provisional stocks can supplement the shared cache');
  assert.equal(JSON.parse(requests.at(-2).options.body).force, undefined, 'automatic polling respects the server cache throttle');
  daily.data_status = 'ok'; loader.state.meta.live = null;
  loader.state.dateTimesRequested.clear();
  daily.time_coverage.cached = false; requests = [];
  let release;
  pending = new Promise(resolve => { release = resolve; });
  const old = loader.loadDate();
  await Promise.resolve();
  element('trade-date').value = '2026-10-29';
  release(); await old;
  assert.equal(requests.filter(r => r.channel === 'date').length, 1, 'a completed old collection cannot reload a newly selected date');
  const saved = {...daily, date: '2026-10-29', time_coverage: {missing: 0}};
  loader.state.meta.live = {today: '2026-10-30'};
  const painted = [];
  loader.renderDate = data => painted.push(data);
  loader.renderDateStatus = () => {};
  let cached = saved, checked = clock;
  loader.request = (_, channel, options) => {
    assert.equal(channel, 'date');
    options.onCached(cached, checked);
    return new Promise(resolve => {release = resolve;});
  };
  const revisit = loader.loadDate();
  assert.deepEqual(painted, [saved], 'display a matching recent day before revalidation returns');
  assert.match(element('date-subtitle').textContent, /正在核对归档记录/);
  release(saved);
  await revisit;
  assert.equal(painted.length, 1, 'an unchanged response must not replace the list');
  loader.state.dateQuery = null;
  const changed = loader.loadDate();
  const newer = {...saved, rows: []};
  release(newer);
  await changed;
  assert.equal(painted.at(-1), newer, 'an updated response replaces the snapshot');
  for (const [record, timestamp] of [[saved, clock - 60001], [saved, null], [{...saved, provisional: true}, clock],
      [{...saved, date: '2026-10-28'}, clock], [daily, clock]]) {
    loader.state.dateQuery = null;
    element('trade-date').value = record === daily ? daily.date : saved.date;
    cached = record;
    checked = timestamp;
    painted.length = 0;
    const refresh = loader.loadDate();
    assert.equal(painted.length, 0, 'ignore expired, edited, provisional, mismatched or current-day snapshots');
    release(null);
    await refresh;
  }
  console.log('Daily first-seal clocks, AM/PM totals, hierarchy deduplication, missing data, per-height filters and collection lifecycle: passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});

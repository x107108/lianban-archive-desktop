const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
const nodes = new Map();
const element = id => {
  if (!nodes.has(id)) nodes.set(id, {value: '2026-11-27', textContent: '', innerHTML: '',
    setAttribute() {}, querySelector: () => null, querySelectorAll: () => []});
  return nodes.get(id);
};
let status = 'missing', posts = 0, gets = 0, fail = false, nextTimer = 1, startDelay, queryDelay;
let sectorPending = false;
const freshSector = {match: {date: '2026-10-12'}};
const rendered = [];
const timers = new Map();
const state = {tab: 'date', requests: {}, meta: {capabilities: {edit_tags: true}}};
const context = vm.createContext({state, $: element, URLSearchParams,
  setTimeout(callback) {const id = nextTimer++; timers.set(id, callback); return id;},
  clearTimeout(id) {timers.delete(id);},
  loadShareholderAlerts() {}, setView() {}, clearError() {}, renderDate(data) {rendered.push(data.query);}, setStats() {},
  loadingHTML: () => 'loading', emptyHTML: () => 'empty', updateDateNavigation() {}, updateURL() {},
  renderHistoricalSimilarity() {}, renderDateLeaders() {}, showError(error) {throw error;},
  async request(url) {
    if (url.startsWith('/api/date/sector?')) return {sector_similarity: freshSector};
    if (url === '/api/intraday/closing-speed') {
      posts++;
      if (fail) throw new Error('正在采集另一个交易日');
      if (startDelay) await startDelay;
      status = 'collecting';
      return {status};
    }
    gets++;
    const query = url.split('?')[1], params = new URLSearchParams(query);
    if (queryDelay) await queryDelay;
    return {date: params.get('date'), query, data_status: 'ok', rows: [], sector_pending: sectorPending, time_coverage: {cached: true, missing: 0},
      daily_leaders: {tail: {status, scope_pending: status === 'partial' && Boolean(startDelay),
        needs_collection: ['missing', 'collecting'].includes(status) || Boolean(startDelay)}}};
  },
  window: {scrollX: 0, scrollY: 0, scrollTo() {}},
});
vm.runInContext(source.slice(source.indexOf('function getDateQuery('), source.indexOf('function renderHistoricalSimilarity(')), context);
(async () => {
  await context.loadDate();
  assert.equal(posts, 1);
  assert.equal(timers.size, 1, 'the first scan continues without blocking the page');
  const oldCallback = [...timers.values()][0];
  await context.loadDate({quiet: true});
  assert.equal(posts, 1, 'polling must not start duplicate full-market scans');
  assert.equal(timers.size, 1);
  status = 'partial';
  await context.loadDate({quiet: true});
  assert.equal(timers.size, 0, 'a completed partial cache stops polling and refetching');
  const previousGets = gets;
  element('trade-date').value = '2026-11-26';
  oldCallback();
  assert.equal(gets, previousGets, 'an old date timer cannot reload another date');
  status = 'missing'; state.meta.capabilities.edit_tags = false;
  await context.loadDate({quiet: true});
  assert.equal(posts, 1, 'read-only queries never trigger upstream scans');
  state.meta.capabilities.edit_tags = true; fail = true;
  await context.loadDate({quiet: true});
  assert.equal(element('tail-leaders-rule').title, '正在采集另一个交易日');
  assert.equal(element('tail-leaders').title, undefined);
  await context.loadDate({quiet: true});
  assert.equal(posts, 2, 'a failed start must not create a request loop');
  // Change filters while the daily cache is expanding from main-board-only coverage.
  fail = false;
  status = 'partial';
  element('trade-date').value = '2026-11-25';
  let releaseStart;
  startDelay = new Promise(resolve => {releaseStart = resolve;});
  const oldScope = context.loadDate();
  await new Promise(resolve => setImmediate(resolve));
  state.excludeST = true;
  const newScope = context.loadDate();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(posts, 3, 'screening the same date reuses its in-flight scan');
  releaseStart();
  await Promise.all([oldScope, newScope]);
  startDelay = null;
  assert.equal(timers.size, 1, 'the current scope polls until the shared scan finishes');
  assert.match(rendered.at(-1), /exclude_st=1&exclude_gem=0/);
  let releaseQuery;
  queryDelay = new Promise(resolve => {releaseQuery = resolve;});
  const stale = context.loadDate({quiet: true});
  queryDelay = null;
  state.excludeGEM = true;
  await context.loadDate();
  const current = rendered.length;
  releaseQuery();
  await stale;
  assert.equal(rendered.length, current, 'an older scope cannot overwrite the new ranking');
  assert.match(rendered.at(-1), /exclude_st=1&exclude_gem=1/);
  sectorPending = true;
  const priorSector = {match: {date: '2026-10-13'}};
  state.dateData.sector_similarity = priorSector;
  await context.loadDate({quiet: true});
  assert.equal(state.dateData.sector_similarity, priorSector, 'keep the visible sector result while reading the same query');
  await [...timers.values()][0]();
  assert.equal(state.dateData.sector_similarity, freshSector, 'the new sector calculation replaces the visible result');
  assert.equal(state.dateData.sector_pending, false);
  element('trade-date').value = '2026-11-24';
  await context.loadDate();
  assert.equal(state.dateData.sector_similarity, undefined, 'another date must not display an old sector result');
  console.log('Closing-minute scan: initial fill, bounded polling, partial-cache reuse, date switches, read-only and start failures passed.');
})().catch(error => {console.error(error); process.exitCode = 1;});

// Every displayed stock cohort uses first limit-up time, including flat tags and matching layouts.
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../web/app.js'), 'utf8');
const context = vm.createContext({canManageTags: () => true, state: {grouping: 'industry', meta: {
  latest_date: '2026-11-01', tag_order: ['总类', '颜色', '医药'], tag_hierarchy: []
}, latestLimitUps: new Map([['001001', 2], ['001004', 1]])}});
vm.runInContext(source.slice(source.indexOf('function escapeHTML'), source.indexOf('function debounce')), context);
vm.runInContext(source.slice(source.indexOf('function stockTags'), source.indexOf('function renderTagEditor')), context);
const times = ['13:00:00', '09:32:07', '09:30:00', null, '09:32:07', '09:25:00'];
const initials = ['HX', 'XH', 'HH', 'HQ', 'YH', 'QH'];
const rows = times.map((first_time, i) => ({code: `00100${i + 1}`, name: `样本${i + 1}`,
  date: '2026-10-30', boards: 1, first_time, initials: initials[i], registered_province: '上海市',
  tags: ['颜色', '医药'], blacklisted: i === 1}));
const expected = ['001006', '001003', '001002', '001005', '001001', '001004'];
const before = JSON.stringify(rows);
const cards = html => [...html.matchAll(/data-card-code="([^"]+)"/g)].map(match => match[1]);
function verify(html, name) {
  let full = false;
  for (const cell of html.split('<section class="matrix-cell ').slice(1)) {
    const codes = cards(cell);
    if (!codes.length) continue;
    assert.deepEqual(codes, expected.filter(code => codes.includes(code)), `${name}: each classification sorts by time, then code, with missing time last`);
    if (codes.length === expected.length) full = true;
  }
  assert.equal(full, true, `${name}: at least one shared cohort includes every fixture`);
}
for (const height of [1, 2]) {
  const sameBoard = rows.map(row => ({...row, boards: height}));
  for (const mode of ['industry', 'region', 'pinyin', 'code']) {
    context.state.grouping = mode;
    for (const highlightLatest of [true, false]) {
      const html = context.renderIndustryColumns(sameBoard, null, {highlightLatest});
      verify(html, `${mode}/${height}/${highlightLatest}`);
      assert.equal(context.renderIndustryColumns([...sameBoard].reverse(), null, {highlightLatest}), html, 'arrival order does not affect the rendered order');
      if (highlightLatest) {
        assert.ok(html.includes('latest-limit-up'), 'today highlighting remains available without displacing earlier times');
        assert.ok(!html.includes('涨停股票高亮置顶'), 'the date view no longer claims highlighted stocks are pinned');
      }
    }
  }
}
context.state.grouping = 'industry';
context.state.searchDefaultSort = 'subgroup';
context.state.meta.tag_hierarchy = [{name: '颜色', parent: '总类'}, {name: '医药', parent: '总类'}];
const hierarchy = context.renderIndustryColumns(rows);
assert.ok(hierarchy.includes('data-child-tag="颜色 / 医药"'), 'identical child cohorts stay merged');
verify(hierarchy, 'hierarchical child cohort');
assert.deepEqual(cards(context.renderHierarchyStockGroups(rows, ['颜色', '医药'], true)), expected, 'flat tag renderer also honors time when called directly');
context.state.meta.live = {date: '2026-11-02'};
context.state.liveLimitUps = new Map([['001005', 4]]);
const liveMarked = context.renderIndustryColumns(rows, null, {day: rows[0].date});
verify(liveMarked, 'historical ladder with provisional highlights');
assert.doesNotMatch(liveMarked, /11\.01 涨停/);
assert.match(liveMarked, /latest-limit-up" data-card-code="001005"[^]*?title="最新交易日 2026.11.02 涨停（暂定） · 4 板">11.02 涨停（暂定）/);
assert.match(liveMarked, /2026\.11\.02 涨停（暂定）股票高亮/);
assert.doesNotMatch(context.renderIndustryColumns(rows, null, {highlightLatest: false, limitDown: true}), /data-highlight-latest|latest-limit-badge|latest-priority-note/);
assert.doesNotMatch(context.renderStockCard({...rows[4], suspended: true}), /data-highlight-latest|latest-limit-badge/);
assert.doesNotMatch(context.renderStockCard({...rows[4], date: '2026-11-02'}), /latest-limit-badge/);
context.state.liveLimitUps.clear();
assert.doesNotMatch(context.renderIndustryColumns(rows), /latest-limit-badge|latest-priority-note/, 'waiting for a newer pool never restores yesterday\'s highlights');
assert.equal(JSON.stringify(rows), before, 'tags, notes, blacklist and source ordering remain untouched');
const wide = Array.from({length: 20}, (_, i) => ({...rows[i % rows.length], code: String(600100 + i),
  tags: ['行业' + Math.floor(i / 2)]}));
const pending = [];
const partial = context.renderIndustryColumns(wide, null, {pending});
assert.ok(pending.length && pending.length < wide.length);
assert.deepEqual(cards(partial), cards(context.renderIndustryColumns(wide)), 'deferred cards keep every position');
const complete = () => partial.replace(/ data-pending-card="(\d+)">[^<]+<\/li>/g, (_, i) => '>' + pending[i]() + '</li>');
assert.equal(complete(), context.renderIndustryColumns(wide));
for (const row of wide) row.note = '更新后的备注';
assert.ok(pending.every(render => render().includes('更新后的备注')), 'offscreen cards use the latest data');
console.log('All classification stock orders: flat/merged/hierarchical tags, region, pinyin, code, both board heights, highlights, equal/unknown times and no source mutation passed.');

// Scroll guidance shows rendered higher-board cohorts once their titles pass the toolbar.
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../web/app.js'), 'utf8');
let scrollY = 0, scrollLeft = 0;
const cell = (index, count, label, suspended) => ({dataset: {matrixColumn: String(index), stockCount: String(count), groupLabel: label,
  ...(suspended ? {suspendedCount: String(suspended)} : {})},
  getBoundingClientRect: () => ({left: 120 + index * 256 - scrollLeft, right: 364 + index * 256 - scrollLeft, width: 244})});
const labels = ['消费', '颜色', '医药', '机器人'];
const cohort = (height, headingBottom, bottom, counts, suspensions = []) => ({dataset: {boardHeight: String(height)},
  cells: counts.map((count, index) => cell(index, count, labels[index], suspensions[index])),
  getBoundingClientRect: () => ({bottom: bottom - scrollY}),
  querySelector(selector) {
    assert.equal(selector, '.board-height-heading');
    return {getBoundingClientRect: () => ({bottom: headingBottom - scrollY})};
  },
  querySelectorAll() {return this.cells.filter(item => Number(item.dataset.stockCount) > 0 || item.dataset.suspendedCount);}});
let sections = [cohort(5, 560, 800, [1, 0, 0, 0]), cohort(3, 880, 1100, [1, 2, 0, 0], [0, 0, 0, 1]),
  cohort(2, 1450, 1900, [2, 0, 2, 0]), cohort(1, 1940, 3000, [9, 2, 7, 7])];
const buttons = labels.map((_, index) => ({dataset: {aboveColumn: String(index)}, hidden: true, style: {}, count: {innerHTML: ''},
  querySelector() {return this.count;}, setAttribute(name, value) {this[name] = value;}}));
const hints = {hidden: true, style: {}, querySelectorAll: () => buttons};
const board = {clientWidth: 600,
  getBoundingClientRect: () => ({top: 500 - scrollY, bottom: 3000 - scrollY, left: 120}),
  querySelectorAll: () => sections, querySelector: () => ({children: sections[0].cells})};
const area = {querySelector: selector => selector === '.matrix-above-hints' ? hints : board};
const context = vm.createContext({state: {tab: 'date'}, window: {innerHeight: 900},
  $: id => id === 'date-table-area' ? area : {querySelector: () => ({getBoundingClientRect: () => ({bottom: 200})})}});
vm.runInContext(source.slice(source.indexOf('function updateIndustryAboveHints'), source.indexOf('function stockTags')), context);
const update = () => context.updateIndustryAboveHints();
const chips = button => Array.from(button.count.innerHTML.matchAll(/<span class="matrix-above-tier[^"]*">([^<]+)<\/span>/g),
  ([, label]) => label);
update(); assert.equal(hints.hidden, true, 'no cue before reaching the matrix');
scrollY = 650; update();
assert.equal(hints.hidden, false);
assert.deepEqual(chips(buttons[0]), ['5板 1只'], 'a market-wide gap adds no chip');
assert.equal(buttons[1].hidden, true, 'a cohort with its heading still visible has no cue');
assert.equal(hints.style.top, '200px', 'guidance sits immediately below the pinned toolbar');
assert.equal(hints.style.left, '120px');
assert.equal(hints.style.width, '600px');
scrollY = 1000; update();
assert.deepEqual(chips(buttons[0]), ['5板 1只', '3板 1只'], 'higher boards show their own counts');
assert.deepEqual(chips(buttons[1]), ['3板 2只'], 'a column begins at its own highest board');
assert.equal(buttons[0].dataset.aboveHeight, '5');
assert.equal(buttons[1].dataset.aboveHeight, '3');
assert.match(buttons[1]['aria-label'], /颜色.*3\s*板\s*2\s*只.*点击回看最高 3 板/);
assert.equal(buttons[2].hidden, true, 'lower stocks with a visible heading do not yet count');
assert.equal(buttons[3].hidden, true, 'offscreen columns do not float over unrelated columns');
scrollLeft = 400; update();
assert.equal(buttons[0].hidden, true);
assert.equal(buttons[1].style.left, '-144px', 'partial columns remain aligned and clipped by the hint viewport');
assert.equal(buttons[1].style.width, '244px');
assert.equal(buttons[3].hidden, false);
assert.equal(buttons[3].style.left, '368px');
assert.deepEqual(chips(buttons[3]), ['3板 1停牌'], 'only the suspension count is shown when no stocks hit the limit');
assert.doesNotMatch(buttons[3]['aria-label'], /0只/);
scrollLeft = 0; scrollY = 1600; update();
assert.ok(sections[2].getBoundingClientRect().bottom > 200 && sections[3].querySelector('.board-height-heading').getBoundingClientRect().bottom < 900,
  'the viewport can show the end of the second-board cards and the first-board heading together');
assert.deepEqual(chips(buttons[0]), ['5板 1只', '3板 1只', '2板 2只']);
assert.deepEqual(chips(buttons[1]), ['3板 2只'], 'an empty tier in just this industry adds no chip');
assert.deepEqual(chips(buttons[2]), ['2板 2只'], 'second board becomes visible in the hint as soon as its heading passes');
assert.equal(buttons[0].title, '消费，5板 1只，3板 1只，2板 2只。点击回看最高 5 板');
assert.equal(buttons[0]['aria-label'], buttons[0].title);
assert.doesNotMatch(buttons[1].title, /2板/);
context.state.tab = 'intraday'; update(); assert.equal(hints.hidden, true, 'other views cannot inherit a floating cue');
context.state.tab = 'date'; scrollY = 2900; update(); assert.equal(hints.hidden, true, 'guidance ends with the matrix');
sections = [sections[2]]; scrollY = 1600; update();
assert.equal(hints.hidden, true, 'a single rendered tier has no floating cue even after its heading passes');

vm.runInContext(source.slice(source.indexOf('function escapeHTML'), source.indexOf('function debounce')), context);
vm.runInContext(source.slice(source.indexOf('function stockTags'), source.indexOf('function renderTagEditor')), context);
const rows = [
  ['603451', 5, 'HYW', '浙江省', '机器人'],
  ['603454', 5, 'HYK', '浙江省', '机器人'],
  ['603452', 3, 'HYG', '浙江省', '机器人'],
  ['002888', 3, 'QSR', '安徽省', '消费'],
  ['603453', 1, 'HYL', '浙江省', '机器人'],
].map(([code, boards, initials, province, tag]) => ({code, name: code, boards, initials, registered_province: province, tags: [tag]}));
for (const limitDown of [false, true]) {
  for (const grouping of ['region', 'pinyin', 'code']) {
    context.state.grouping = grouping;
    assert.doesNotMatch(context.renderIndustryColumns(rows, null, {highlightLatest: false, limitDown}), /matrix-above-hints|data-board-height/,
      `${grouping} groups have no tier navigation`);
  }
  context.state.grouping = 'industry';
  const html = context.renderIndustryColumns(rows, null, {highlightLatest: false, limitDown});
  const hintMarkup = html.match(/class="matrix-above-hints"[^>]*>[\s\S]*?<\/div>/)?.[0];
  assert.ok(hintMarkup, 'industry groups still render the hint bar');
  const columnHints = [...hintMarkup.matchAll(/data-above-column="(\d+)"[^>]*><span class="matrix-above-label">↑ ([^<]+)<\/span>/g)];
  const boardRows = [...html.matchAll(/data-board-height="(\d+)"[\s\S]*?(?=<section class="board-height-section"|$)/g)];
  const matchingCounts = boardRows.map(([row, height]) => {
    const cells = [...row.matchAll(/data-matrix-column="(\d+)" data-stock-count="(\d+)" data-group-label="([^"]+)"/g)];
    assert.deepEqual(columnHints.map(([, index, name]) => [index, name]), cells.map(([, index, , name]) => [index, name]),
      'the hint preserves industry column selectors and names for counts and return navigation');
    return [height, Number(cells.find(([, , , name]) => name === '机器人')?.[2])];
  });
  assert.deepEqual(matchingCounts, [['5', 2], ['3', 1], ['1', 1]], 'industry groups map the count for each height onto the same column');
}
console.log('Scroll guidance: rendered columns across daily groupings, hidden cohort counts, geometry, horizontal alignment and view/filter boundaries passed.');

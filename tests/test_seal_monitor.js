const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../web/app.js'), 'utf8');
const context = vm.createContext({
  state: {meta: {}}, regionLabel: () => '上海', stockTags: () => [], nameInitials: () => 'CS',
  renderStockNote: () => '', canEditTags: () => false, canEditNotes: () => false, renderShareholderIcon: () => ''
});
vm.runInContext(source.slice(source.indexOf('function escapeHTML'), source.indexOf('function debounce')), context);
vm.runInContext(source.slice(source.indexOf('function regionLabels'), source.indexOf('function codeDigits')), context);
vm.runInContext(source.slice(source.indexOf('function renderStockCard'), source.indexOf('function renderSuspensionNote')), context);
const stock = {code: '600001', name: '测试股份'};
assert.ok(!context.renderStockCard(stock).includes('疑似横单'));
const tagged = context.renderStockCard({...stock, horizontal_seal: {start: '13:25:00', variation_pct: 9.5}});
assert.match(tagged, /class="stock-horizontal-seal" title="13:25:00 至收盘，封单量波动 9.5%">疑似横单<\/span>/);
assert.match(tagged, /class="industry-stock-meta">.*<\/div><span class="stock-horizontal-seal"[^>]*>[^<]+<\/span><div class="stock-tags">/);

const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/model-validation.js"), "utf8");
let chosen;
const window = {}, handlers = {}, table = {}, requests = [];
const mount = {
  setAttribute() {}, addEventListener(type, fn) { handlers[type] = fn; },
  querySelector: selector => selector === ".mv-samples" ? table : {focus() {}},
  querySelectorAll: () => [],
};
const presets = {"afternoon-first": "午盘涨停前三 · 首板"};
const sample = (rank, result, peer_hits, peer_count, date = "2026-01-05") =>
  ({rank, result, peer_hits, peer_count, date, peers: Array.from({length: peer_count}, (_, i) => ({name:"对照股", code:String(600001+i), hit:i<peer_hits})), name: "样本", code: "000001", evidence: "", detail: ""});
const hit = sample(1, "hit", 1, 2), miss = sample(1, "miss", 0, 8, "2025-12-31");
const solo = sample(2, "hit", 0, 0), pending = sample(3, "pending", 0, 0);
let samples = [hit, miss, solo, pending, sample(3, "missing", 1, 1), sample(1, "suspended", 4, 4)];
let url;
vm.runInNewContext(source, {
  openStockPreview(stock, day) { chosen = {...stock, day}; }, window, URLSearchParams, document: {getElementById: () => mount},
  escapeHTML: String, dateLabel: day => day.replaceAll("-", "."),
  async request(path) {
    requests.push(path);
    const params = new URL(path, "http://localhost").searchParams;
    return {presets, period: params.get("period"),
      samples, days: 6, confirmed: 6, start: "2025-12-30", end: "2026-01-07"};
  },
  updateURL() {
    url = new URLSearchParams("view=validation");
    window.ModelValidation.urlParams(url);
  },
});
const pane = window.ModelValidation;
const click = dataset => handlers.click({target: {closest: () => ({dataset})}});
const outcomes = () => [...table.innerHTML.matchAll(/data-outcome="(\w+)"/g)].map(m => m[1]);

(async () => {
  await pane.load();
  assert.equal(requests[0], "/api/model-validation?model=afternoon-first&period=60");
  assert.match(mount.innerHTML, /mv-rate">66\.67%/);
  assert.match(mount.innerHTML, /晋级 <b>2<\/b> \/ 已判定 <b>3<\/b> · 未计入 3/);
  // Equal weights give (1/2 + 0/8) / 2, not 1/10. Only paired rows enter the gap.
  assert.match(mount.innerHTML, /同梯队 25\.00% <b>\+25\.00 个百分点<\/b><br>可比 2 例，晋级率 50\.00%/);
  assert.match(table.innerHTML, /data-stock-code="600001" data-preview-date="2026-01-05"/);
  click({stockCode:"600001", stockName:"对照股", previewDate:"2026-01-05"});
  assert.deepEqual(chosen, {code:"600001",name:"对照股",day:"2026-01-05"});
  click({result: "hit"});
  assert.deepEqual(outcomes(), ["hit", "hit"]);
  click({bucket: "第 1 名"});
  assert.deepEqual(outcomes(), ["hit", "miss", "suspended"]);
  click({result: "miss"});
  assert.deepEqual(outcomes(), ["miss"]);
  assert.equal(requests.length, 1, "group and outcome filters are local");
  samples = [solo, pending];
  await pane.load();
  assert.match(mount.innerHTML, /暂无同日同板数对照/);
  assert.doesNotMatch(mount.innerHTML, /个百分点/);
  samples = [pending];
  await pane.load();
  assert.match(mount.innerHTML, /mv-rate">—/);

  assert.doesNotMatch(mount.innerHTML, /管理模型|我的模型/);
  assert.match(table.innerHTML, /data-stock-code="000001"/);
  click({stockCode:"000001", stockName:"样本"});
  assert.equal(chosen.code, "000001");
  pane.restore(new URLSearchParams("validation_model=morning-multi&validation_period=all"));
  await pane.load();
  handlers.change({target: {value: "20", matches: selector => selector === "[data-period]"}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(url.toString(), "view=validation&validation_model=morning-multi&validation_period=20");
  assert.equal(requests.at(-1), "/api/model-validation?model=morning-multi&period=20");
})().catch(error => { console.error(error); process.exitCode = 1; });

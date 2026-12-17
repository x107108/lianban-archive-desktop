// BoardUI always mounts and preserves the application hooks.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const root = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(root,"web/index.html"),"utf8");
const script = fs.readFileSync(path.join(root,"web/ui-theme.js"),"utf8");
const parts = JSON.parse(script.match(/const uiParts = (.+);\r?\n/)[1]);
const ids = markup => [...markup.matchAll(/\bid="([^"]+)"/g)].map(m => m[1]);
assert.equal(ids(html).length, new Set(ids(html)).size, "Page IDs must be unique");
assert.ok(html.includes('<body class="boardui-preview">'), "BoardUI styles must be active from the initial HTML");
assert.doesNotMatch(html, /ui-theme-control|data-ui-mode|lianban\.ui-mode/);
assert.ok(html.indexOf('/ui-theme.js?') < html.indexOf('/app.js?'), "UI must initialize before application bindings");
assert.deepEqual([...parts.stats.matchAll(/data-stat="([^"]+)"/g)].map(m=>m[1]), ["total","max_boards","first_boards","limit_down"]);
assert.ok(ids(parts.stats).includes("date-limit-down-count"));
assert.match(html, /id="date-detail-up"[^>]+aria-selected="true"[^>]+aria-describedby="date-result-count-up"[^>]*>涨停<span[^>]+id="date-result-count-up"/);
assert.match(html, /id="date-detail-broken"[^>]+aria-selected="false"[^>]+aria-describedby="date-result-count-broken"[^>]*>炸板<span[^>]+id="date-result-count-broken"/);
assert.match(html, /id="date-detail-down"[^>]+aria-selected="false"[^>]+aria-describedby="date-result-count-down"[^>]*>跌停<span[^>]+id="date-result-count-down"/);
assert.deepEqual([...parts.stockStats.matchAll(/data-stat="([^"]+)"/g)].map(m=>m[1]), ["limit_days","max_boards","cycles"]);
assert.ok(parts.buttons.find(item=>item.id==="stock-query-button").html.includes('type="submit"'));

const replacements = new Map();
const inserted = [];
const nodes = new Map(ids(html).map(id => [id, {
  set outerHTML(markup) { replacements.set(id, markup); },
  insertAdjacentHTML(position, markup) { inserted.push({id, position, markup}); },
}]));
const fadeListeners = new Map();
for (const {id} of parts.scrollFades) {
  Object.assign(nodes.get(id), {
    nextElementSibling: {children: [{style: {}}]},
    scrollTop: 0,
    addEventListener(event, callback) { assert.equal(event, "scroll"); fadeListeners.set(id, callback); },
  });
}
vm.runInNewContext(script, {
  document: {
    documentElement: {dataset: {ui: "classic"}},
    getElementById(id) {
      assert.ok(nodes.has(id), `Missing application hook: ${id}`);
      return nodes.get(id);
    },
  },
  get localStorage() { throw new Error("BoardUI must not access the former browser preference"); },
});

assert.equal(replacements.get("date-stats"), parts.stats);
assert.equal(replacements.get("stock-stats"), parts.stockStats);
assert.match(nodes.get("loading-placeholder").innerHTML, /bui-skeleton/);
assert.match(replacements.get("close-announcement"), /aria-label="关闭公告"/);
assert.equal(replacements.size, parts.buttons.length + parts.stockEditorHeadings.length + parts.dateStatusChips.length + 2);
for (const [id, markup] of replacements) assert.ok(ids(markup).includes(id));
assert.deepEqual(inserted, [
  {id: "stock-query-form", position: "beforebegin", markup: parts.queryHeading},
  ...parts.scrollFades.map(({id, html}) => ({id, position: "afterend", markup: html})),
]);
for (const [id, updateFade] of fadeListeners) {
  const scroller = nodes.get(id);
  for (const [scrollTop, opacity] of [[12, 0.5], [50, 1], [0, 0]]) {
    scroller.scrollTop = scrollTop;
    updateFade();
    assert.equal(scroller.nextElementSibling.children[0].style.opacity, opacity);
  }
}
console.log("Always-on BoardUI and application hooks passed.");

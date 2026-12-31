// Exercise the real refresh path with a flat card list. Count actual writes, not reads.
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const writes = [];
let day = "2026-12-30";
const state = {grouping: "region", dateDetail: "up", industryLayout: "vertical"};

function card(html) {
  const code = html.match(/data-card-code="(\d+)"/)[1];
  return {
    localName: "li", dataset: {cardCode: code}, style: {}, html,
    classList: {0: "industry-stock", contains: () => false},
    hasAttribute: name => name === "data-new-card" && html.includes("data-new-card"),
    get nextElementSibling() { return area.children[area.children.indexOf(this) + 1] || null; },
    isEqualNode(other) { return other.html === this.html; },
    remove() {
      writes.push("remove:" + code);
      area.children.splice(area.children.indexOf(this), 1);
    },
    replaceWith(other) {
      writes.push("change:" + code);
      area.children[area.children.indexOf(this)] = other;
    },
  };
}
const parse = html => [...html.matchAll(/<li .*?<\/li>/g)].map(m => card(m[0]));
const area = {
  set innerHTML(html) { writes.push("full"); this.children = parse(html); },
  get firstElementChild() { return this.children[0]; },
  querySelector: () => null, querySelectorAll() { return [...this.children]; },
  insertBefore(node, next) {
    const index = this.children.indexOf(node);
    if (index >= 0) this.children.splice(index, 1);
    writes.push((index >= 0 ? "move:" : "add:") + node.dataset.cardCode);
    this.children.splice(next ? this.children.indexOf(next) : this.children.length, 0, node);
  },
};
const document = {
  createElement() {
    return {set innerHTML(html) { this.content = {children: parse(html), querySelectorAll: () => []}; }};
  },
  createRange: () => ({selectNode() {}, createContextualFragment: html => ({firstElementChild: card(html)})}),
};
const context = vm.createContext({state, document, getDateQuery: () => day, escapeHTML: String,
  renderIndustryColumns: (rows, counts, options) => rows.map(row => options.renderCard(row, {}, options.pending)).join(""),
  renderStockCard: (row, settings, pending) => {
    if (pending) pending.push(() => row.time);
    return `<li data-card-code="${row.code}">${row.time}</li>`;
  },
});
vm.runInContext(source.slice(source.indexOf("function updateDateBoard("), source.indexOf("function updateIndustryNavigation(")), context);
const a = {code: "000001", time: "09:30"}, b = {code: "000002", time: "10:00"}, c = {code: "000003", time: "10:05"};
function refresh(rows, expected, pending) {
  context.updateDateBoard(area, {rows}, {pending});
  assert.deepEqual(writes.splice(0), expected);
  assert.deepEqual(area.children.map(node => node.dataset.cardCode), rows.map(row => row.code));
}
refresh([a, b, a], ["full"]);
const unchanged = area.children[1];
refresh([{...a}, {...b}, {...a}], []);
const revised = {...a, time: "09:31"};
refresh([revised, b, revised], ["change:000001", "change:000001"]);
assert.equal(area.children[1], unchanged, "both copies update without replacing their neighbor");
refresh([b, revised, revised], ["move:000002"]);
refresh([b, revised], ["remove:000001"]);
refresh([b, c, revised], ["add:000003", "change:000003"]);
assert.equal(area.firstElementChild, unchanged);
const pending = [];
area.children[1].dataset.pendingCard = "1";
refresh([b, c, revised], [], pending);
assert.equal(pending[0], null, "a visible card keeps its position without becoming a placeholder");
assert.equal(pending[1](), c.time);
day = "2026-12-29";
refresh([a, b], ["full"]);

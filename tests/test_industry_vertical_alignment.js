const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
// All three detailed card views share the same grid tracks and fallback gaps.
const css = fs.readFileSync(path.join(__dirname, "../web/boardui-home.css"), "utf8");
assert.ok(/\.industry-board\{[^}]*--matrix-stock-gap:8px/.test(css), "all industry boards share the 8px stock gap");
assert.ok(/\.board-matrix-row\.matrix-row-aligned\{[^}]*grid-template-rows:repeat\(var\(--matrix-vertical-row-count\),\s*max-content\)/.test(css),
  "each track fits the tallest card across all columns, including wrapped labels and notes");
assert.ok(/\.matrix-row-aligned>\.matrix-cell\{[^}]*grid-template-rows:subgrid/.test(css),
  "columns inherit the common row heights");
assert.ok(/\.industry-board \.matrix-cell\{[^}]*row-gap:var\(--matrix-stock-gap\)/.test(css), "separate headings from cards");
assert.ok(/\.matrix-cell :is\(\.matrix-tag-subgroup,\.industry-stock-list\)\{[^}]*row-gap:var\(--matrix-stock-gap\)/.test(css), "separate cards in independent lists and subgroups");

const context = vm.createContext({});
const alignStart = source.indexOf("function alignVerticalIndustryRow(");
assert.ok(alignStart >= 0, "the date matrix exposes its row alignment function");
vm.runInContext(source.slice(alignStart, source.indexOf("function updateIndustryNavigation")), context);

function subgroupHeading(firstCard) {
  return {
    style: {},
    parentElement: {querySelector(selector) {
      assert.equal(selector, ":scope > .industry-stock-list > .industry-stock");
      return firstCard;
    }},
  };
}

function column(items, headings = []) {
  return {
    items, headings,
    querySelectorAll(selector) {
      if (selector === ".matrix-tag-subgroup > .matrix-stock-subgroup") return this.headings;
      assert.equal(selector, ".industry-stock-list > .industry-stock", "only the stock cards occupy alignment rows");
      return this.items;
    },
  };
}

const stock = () => ({style: {}});
const a = [stock(), stock(), stock(), stock()];
const b = [stock(), stock(), stock()];
const aColumn = column(a);
const firstHeading = subgroupHeading(b[0]), secondHeading = subgroupHeading(b[2]);
const bColumn = column(b, [firstHeading, secondHeading]);
const emptyColumn = column([]);
const properties = new Map(), classes = new Set();
const row = {
  children: [aColumn, emptyColumn, bColumn],
  style: {setProperty: (name, value) => properties.set(name, String(value))},
  classList: {add: name => classes.add(name)},
};
const positions = items => items.map(item => Number(item.style.gridRow));

context.alignVerticalIndustryRow(row);
assert.ok(classes.has("matrix-row-aligned"));
assert.equal(properties.get("--matrix-vertical-row-count"), "5", "the sector heading plus the longest list determine the row count");
assert.deepEqual(positions(a), [2, 3, 4, 5]);
assert.deepEqual(positions(b), [2, 3, 4]);
assert.equal(firstHeading.style.gridRow, "2 / span 1");
assert.equal(secondHeading.style.gridRow, "4 / span 1", "a later subgroup shares its first card's track");

bColumn.items = [b[2], b[0], b[1]];
bColumn.headings = [secondHeading, firstHeading];
context.alignVerticalIndustryRow(row);
assert.equal(properties.get("--matrix-vertical-row-count"), "5");
assert.deepEqual(positions(a), [2, 3, 4, 5]);
assert.deepEqual(positions(b), [3, 4, 2], "reordered cards occupy consecutive rows in their new order");
assert.equal(firstHeading.style.gridRow, "3 / span 1");
assert.equal(secondHeading.style.gridRow, "2 / span 1", "subgroup headings follow their first cards when reordered");

aColumn.items = a.slice(0, 2);
context.alignVerticalIndustryRow(row);
assert.equal(properties.get("--matrix-vertical-row-count"), "4", "a shorter longest column removes the unused row");
assert.deepEqual(positions(aColumn.items), [2, 3]);

console.log("Vertical industry matrix row alignment passed for consecutive stock rows, subgroup overlays, reordering, and empty groups.");

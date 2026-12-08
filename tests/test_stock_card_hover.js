const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const listeners = new Map();
const makeCard = (code) => {
  const classes = new Set();
  return {dataset: {cardCode: code}, classes,
    classList: {toggle(name, active) { if (active) classes.add(name); else classes.delete(name); }}};
};
const cards = [makeCard("600198"), makeCard("600198"), makeCard("603232")];
const [first, duplicate, other] = cards;
const area = {
  addEventListener(type, listener) { listeners.set(type, listener); },
  contains(card) { return cards.includes(card); },
  querySelectorAll(selector) { return cards.filter(card => selector === `[data-card-code="${card.dataset.cardCode}"]`); }
};
const start = source.indexOf('for (const type of ["pointerover", "pointerout"])');
const end = source.indexOf('document.querySelectorAll("[data-grouping]").forEach', start);
assert.ok(start >= 0 && end > start);
vm.runInNewContext(source.slice(start, end), {$: () => area, CSS: {escape: String}});

const target = card => ({closest: selector => selector === "[data-card-code]" ? card : null});
const move = (type, card, related, pointerType = "mouse") =>
  listeners.get(type)({target: target(card), relatedTarget: related ? target(related) : null, currentTarget: area, pointerType});
const highlighted = () => cards.filter(card => card.classes.has("stock-card-hovered"));

move("pointerover", first, null, "touch");
assert.deepEqual(highlighted(), [], "tapping leaves no hover highlight");
move("pointerover", first, null);
assert.deepEqual(highlighted(), [first, duplicate], "same-code cards highlight across columns");
move("pointerout", first, first);
move("pointerout", first, duplicate);
assert.deepEqual(highlighted(), [first, duplicate], "moving within or between copies of a stock keeps its highlight");
move("pointerout", duplicate, other);
move("pointerover", other, duplicate);
assert.deepEqual(highlighted(), [other], "moving to another stock transfers the highlight");
move("pointerout", other, makeCard("603232"));
assert.deepEqual(highlighted(), [], "the highlight clears when leaving the results, even toward the same ticker elsewhere");
move("pointerover", duplicate, null);
move("pointerout", duplicate, null);
assert.deepEqual(highlighted(), [], "moving the pointer out clears all copies");

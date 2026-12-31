// A near-zero opening must survive a first-minute surge in seven-board charts.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const context = vm.createContext({
  escapeHTML: value => String(value || ""),
  numberValue: (value, digits) => Number(value).toFixed(digits),
});
vm.runInContext(source.slice(source.indexOf("function sevenChartHTML"), source.indexOf("function renderSevenRun")), context);
// A mobile viewport resize must not navigate from search to the seven-board page.
const viewport = {scrollWidth: 600, clientWidth: 330, scrollLeft: 50};
const scrollbar = {hidden: true, firstElementChild: {style: {}}};
const resize = vm.createContext({state: {tab: "date"}, $: id => id === "seven-scroll" ? viewport : scrollbar});
vm.runInContext(source.slice(source.indexOf("function updateSevenScrollbar()"), source.indexOf("function renderSevenTypes(")), resize);
resize.updateSevenScrollbar();
assert.equal(resize.state.tab, "date");
assert.equal(scrollbar.hidden, true);
resize.state.tab = "seven";
resize.updateSevenScrollbar();
assert.equal(scrollbar.hidden, false);
assert.equal(scrollbar.scrollLeft, 50);
assert.equal(scrollbar.firstElementChild.style.width, "600px");

const day = {
  date: "2026-09-04", previous_close: 14.14, open_price: 14.22,
  points: [[1, 15.50], [2, 15.55], [3, 15.55]],
  interval: 1, minute_source: "通达信历史分时", opening_source: "日行情",
};
const limit = 15.55 / 14.14 - 1;
const pricePath = html => html.match(/class="seven-price" d="([^"]+)"/)[1];
const original = JSON.stringify(day.points);
const chart = context.sevenChartHTML(day, limit);
assert.match(pricePath(chart), /^M4\.00,37\.18 L4\.63,8\.13 L5\.27,7\.00/);
assert.match(chart, /09:30 开盘 14.22 元/);
assert.equal(JSON.stringify(day.points), original, "rendering preserves cached minute samples");
assert.match(pricePath(context.sevenChartHTML({...day, open_price: undefined}, limit)), /^M4\.63,/);
assert.match(pricePath(context.sevenChartHTML({...day, points: [[0, 14.30], ...day.points]}, limit)), /^M4\.00,35\.37/);
assert.match(pricePath(context.sevenChartHTML({...day, points: [[2, 15.55]]}, limit)), /^M4\.00,37\.18 M5\.27,7\.00/);
assert.match(pricePath(context.sevenChartHTML({...day, interval: 5, points: [[5, 15.55]]}, limit)), /^M4\.00,37\.18 L7\.17,7\.00/);
const partial = {...day, status: "partial", points: [[93, 15.55]], intraday_pct_change: 10.04, last_minute: "11:03"};
const interim = context.renderMinuteReplayCell(partial);
assert.doesNotMatch(interim.split("</div>")[0], /10\.04%/);
assert.match(interim, /截至 11:03 <span class="seven-up">\+10\.04%<\/span>/);
const closed = context.renderMinuteReplayCell({...partial, pct_change: -1.05});
assert.match(closed.split("</div>")[0], /class="seven-down">-1\.05%/);
assert.match(closed, /部分缺失/);
assert.doesNotMatch(closed, /截至|10\.04%/);
const details = context.renderSevenDays({days: [
  {...day, pct_change: 9.98, open_times: 2}, partial, {date: "2026-09-08", status: "halted"}, null,
  {...day, terminal: "broken", pct_change: -1.05},
]});
assert.equal(details.filter(html => html.includes("<svg")).length, 3);
assert.match(details[0], /首板.*\+9\.98%.*2026-09-04.*开板 2 次/s);
assert.match(details[1], /截至 11:03 .*\+10\.04%/);
assert.match(details[2], /停牌/);
assert.match(details[3], /板次记录缺失/);
assert.match(details[4], /5板晋级日.*-1\.05%.*收盘破板/s);
console.log("Seven-board openings, first-minute surges, existing 09:30 samples, gaps and five-minute precision passed.");

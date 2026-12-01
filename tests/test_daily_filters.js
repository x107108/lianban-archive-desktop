// Daily filters affect data requests, while the page URL retains only the date and layout.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
let url = "";
const context = vm.createContext({
  URLSearchParams, state: { tab:"date", boards:"2", grouping:"region", excludeST:true, excludeGEM:true },
  $: () => ({value:"2026-10-15"}), location: {pathname:"/"},
  history: { replaceState: (_a, _b, next) => { url = next; }, pushState: (_a, _b, next) => { url = next; } }
});
vm.runInContext(source.slice(source.indexOf("function updateURL"),source.indexOf("function setView")),context);
vm.runInContext(source.slice(source.indexOf("function getDateQuery"),source.indexOf("async function loadDate")),context);
assert.equal(context.getDateQuery().get("exclude_st"), "1");
assert.equal(context.getDateQuery().get("exclude_gem"), "1");
assert.equal(context.getDateQuery().has("boards"), false, "daily requests always include all heights, even with stale filter state");
context.updateURL();
const dailyURL = "/?date=2026-10-15&layout=region";
assert.equal(url, dailyURL);
context.state.tab = "stock";
context.state.selectedStock = {code:"600825"};
context.updateURL();
assert.equal(url, "/?date=2026-10-15&code=600825", "stock URLs contain only the date and stock code");
context.state.tab = "date";
context.updateURL();
assert.equal(url, dailyURL, "returning from a stock preserves the daily layout");
assert.equal(context.getDateQuery().get("exclude_st"), "1");
assert.equal(context.getDateQuery().get("exclude_gem"), "1");
context.state.excludeST = false;
context.updateURL();
assert.equal(url, dailyURL, "changing ST exclusion leaves the page address alone");
assert.equal(context.getDateQuery().get("exclude_st"), "0");
assert.equal(context.getDateQuery().get("exclude_gem"), "1", "ST and GEM checkboxes operate independently");
context.state.excludeGEM = false;
context.updateURL();
assert.equal(url, dailyURL, "changing GEM exclusion leaves the page address alone");
assert.equal(context.getDateQuery().get("exclude_gem"), "0");
context.state.excludeGEM = true;
context.state.grouping = "pinyin";
context.updateURL();
assert.equal(url, "/?date=2026-10-15&layout=pinyin", "the pinyin layout is shareable");
context.state.grouping = "code";
context.updateURL();
assert.equal(url, "/?date=2026-10-15&layout=code", "the code layout is shareable");
context.state.tab = "stock";
context.updateURL();
assert.equal(url, "/?date=2026-10-15&code=600825", "the daily code layout stays out of stock URLs");
context.state.tab = "date";
context.state.grouping = "industry";
context.updateURL();
assert.equal(url, "/?date=2026-10-15", "the default layout needs no URL parameter");
console.log("Independent ST/GEM filter queries, all heights, region/pinyin/code layouts, and URL state: passed.");

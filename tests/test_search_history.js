// Exercise the actual MRU storage and typed-query resolution flows without a browser.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const elements = new Map(), storage = new Map(), requests = [], listeners = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {value:"", hidden:false,
    setAttribute(name,value){this[name]=value;}, removeAttribute(name){delete this[name];},
    querySelectorAll(){return [];}, querySelector(){return null;},
    addEventListener(type, listener){if(!listeners.has(`${id}:${type}`))listeners.set(`${id}:${type}`, listener);},
    setCustomValidity(value){this.validity=value;}, reportValidity(){this.reported=true;}});
  return elements.get(id);
};
let suggestions = [], fail = false, denyStorage = false, pendingSearch;
const stock = {code:"600802", name:"福建水泥", initials:"FJSN"};
const context = vm.createContext({
  URLSearchParams, state:{requests:{},suggestions:[],recentStocks:[],tab:"date"}, $:element,
  localStorage:{getItem:key=>{if(denyStorage)throw Error("disabled");return storage.get(key)||null;},
                setItem:(key,value)=>{if(denyStorage)throw Error("disabled");storage.set(key,value);}},
  clearError(){}, setStats(){}, updateURL(){}, renderStockProfile(){}, loadShareholderAlerts(){},
  renderShareholderIcon:()=>"", marketValue:value=>value, debounce:fn=>fn, runQuery(){},
  setView(view){context.state.tab=view;}, loadingHTML:()=>"loading", emptyHTML:()=>"empty",
  showError(error){context.error=error.message;},
  renderStock(data){context.state.selectedStock=data.stock;},
  request:async(url,channel)=>{
    requests.push({url,channel});
    if(url.startsWith("/api/stocks?"))return channel==="search" && pendingSearch ? pendingSearch : {rows:suggestions};
    if(fail)throw Error("offline");
    return {stock:context.state.selectedStock,rows:[{date:"2026-10-16"}]};
  }
});
function load(from,to){vm.runInContext(source.slice(source.indexOf(from),source.indexOf(to)),context);}
vm.runInContext(fs.readFileSync(require.resolve("../web/personal-preferences.js"), "utf8"), context);
context.PersonalPreferences.initialize(false);
load("function escapeHTML","function numberValue");
load("const RECENT_STOCKS_KEY","function marketValue");
load("function hideSuggestions", "function chooseStock");
load("async function loadStock","function renderStockProfile");
load('$("stock-query-form").addEventListener', '$("recent-stock-list").addEventListener');
load('$("blacklist-search").addEventListener("keydown"', '$("blacklist-suggestions").addEventListener');
for(let i=0;i<12;i++)context.rememberStock({code:String(600000+i),name:`测试${i}`});
assert.equal(context.state.recentStocks.length,10);
assert.equal(context.state.recentStocks[0].code,"600011");
assert.equal(context.state.recentStocks.at(-1).code,"600002");
context.rememberStock({code:"600005",name:"更新名称"});
assert.equal(context.state.recentStocks[0].name,"更新名称");
assert.equal(context.state.recentStocks.filter(x=>x.code==="600005").length,1);
assert.equal(context.readRecentStocks()[0].code,"600005","history survives a page reload");
assert.equal(context.normalizeRecentStocks([null,{code:"bad",name:"坏数据"},{code:"600802",name:""}]).length,0);
storage.set("limit-up-archive.recent-stocks.v1","not json");
assert.equal(context.readRecentStocks().length,0);
context.rememberStock({code:"600802",name:"<&测试>"});
assert.ok(element("recent-stock-list").innerHTML.includes("&lt;&amp;测试&gt;"));
denyStorage=true;
context.rememberStock({code:"600803",name:"会话记录"});
assert.equal(context.state.recentStocks[0].code,"600803","blocked storage still allows this session");
denyStorage=false;
storage.clear();context.state.recentStocks=[];
(async()=>{
  element("stock-search").value="fjsn";suggestions=[stock];
  await context.loadStock();
  assert.ok(requests.some(x=>x.channel==="stock-resolve"));
  assert.ok(requests.some(x=>x.url==="/api/stock?code=600802"));
  assert.equal(context.state.recentStocks[0].name,"福建水泥");
  context.state.selectedStock={code:"600999",name:"失败查询"};fail=true;
  await context.loadStock();
  assert.equal(context.state.recentStocks[0].code,"600802","failed requests do not enter history");
  fail=false;
  context.state.selectedStock={code:"600999",name:"后台刷新"};
  await context.loadStock({remember:false});
  assert.equal(context.state.recentStocks[0].code,"600802","background refresh never reorders history");

  const options = [stock, {code:"600803",name:"测试一"}, {code:"600804",name:"测试二"}];
  const key = name => ({key:name, preventDefault(){}});
  const input = element("stock-search"), popup = element("stock-suggestions");
  context.state.selectedStock = null;
  input.value = "福建";
  context.showSuggestions(options, input.value);
  listeners.get("stock-search:keydown")(key("ArrowUp"));
  assert.equal(input["aria-activedescendant"], "suggestion-2", "ArrowUp starts at the last option");
  listeners.get("stock-search:keydown")(key("ArrowDown"));
  assert.equal(input["aria-activedescendant"], "suggestion-0", "ArrowDown wraps to the first option");
  let rejectSearch;
  pendingSearch = new Promise((_resolve, reject) => { rejectSearch = reject; });
  const oldSearch = context.searchStocks();
  input.value = "山东";
  listeners.get("stock-search:input")();
  assert.equal(popup.hidden, true, "typing hides old clickable suggestions before debounce completes");
  assert.equal(input["aria-activedescendant"], undefined);
  rejectSearch(new Error("offline"));
  await oldSearch;
  assert.equal(popup.hidden, true, "an outdated search error does not reopen the popup");
  pendingSearch = null;
  await context.searchStocks();
  assert.equal(popup.hidden, false);
  assert.equal(context.state.suggestionsQuery, "山东");
  context.state.blacklistSuggestions = options;
  context.state.blacklistSuggestionIndex = -1;
  listeners.get("blacklist-search:keydown")(key("ArrowUp"));
  assert.equal(element("blacklist-search")["aria-activedescendant"], "blacklist-suggestion-2");
  listeners.get("blacklist-search:keydown")(key("ArrowDown"));
  assert.equal(element("blacklist-search")["aria-activedescendant"], "blacklist-suggestion-0");
  console.log("Pinyin submit, recent 10 unique stocks, persistence, invalid storage, and successful-visit recording: passed.");
})().catch(error=>{console.error(error);process.exitCode=1;});

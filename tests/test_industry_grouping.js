// Verify the business rule with synthetic multi-height cohorts, using real renderers.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const context = vm.createContext({ state: { grouping: "industry", meta: { latest_date: "2026-10-15" } } });
vm.runInContext(source.slice(source.indexOf("function escapeHTML"), source.indexOf("function debounce")), context);
vm.runInContext(source.slice(source.indexOf("function stockTags"), source.indexOf("function renderTagEditor")), context);
const stock = (code, boards, tags, province = "广西壮族自治区") => ({
  code, name: `样本${code}`, date: "2026-10-15", boards, tags, registered_province: province
});
const rows = [
  stock("000001", 5, ["主业", "独有", "同板业务", "跨板业务", "首板关联", "另一个跨板业务"]),
  stock("000002", 5, ["同板业务"]),
  stock("000003", 3, ["跨板业务"]),
  stock("000004", 1, ["首板关联", "首板独有"]),
  stock("000005", 2, ["另一个跨板业务"]),
  stock("000006", 3, []),
];
const unchanged = JSON.stringify(rows);
const full = context.renderIndustryColumns(rows);
const occurrences = (html, code) => (html.match(new RegExp(`data-card-code="${code}"`, "g")) || []).length;
assert.equal(occurrences(full, "000001"), 3, "cross-height groups replace an otherwise redundant private fallback");
assert.ok(!full.includes('data-group-label="主业"'), "a private primary tag is unnecessary when cross-height groups already show the stock");
assert.ok(!full.includes('data-group-label="独有"'), "a private secondary tag creates no duplicate column");
const fiveBoardRow = full.slice(full.indexOf('data-board-height="5"'), full.indexOf('data-board-height="3"'));
const sameHeightCell = fiveBoardRow.split('data-group-label="同板业务"')[1].split('<section class="matrix-cell')[0];
assert.ok(!sameHeightCell.includes('data-card-code="000001"'), "same-height peers cannot trigger extra cards");
assert.equal(occurrences(full, "000004"), 1, "a first-board stock drops its private column when a shared sector already carries it");
assert.equal(occurrences(full, "000006"), 1, "an untagged stock still has a fallback card");
assert.ok(full.includes('data-group-label="独苗"') && !full.includes('data-group-label="暂无标签 · 样本000006"'), "an untagged consecutive-board stock uses the shared solitary column");
const selected = context.renderIndustryColumns(rows.filter(row => row.boards === 5), context.industryTagBoardCounts(rows));
assert.equal(occurrences(selected, "000001"), 3, "board filtering preserves full-day cross-height evidence");
assert.equal(occurrences(selected, "000002"), 1);
const regressionRows = [stock("003029",2,["金融","博弈","低空"]),stock("000099",1,["低空"]),
  stock("600668",2,["医药生物","水泥"]),stock("603168",1,["医药生物"]),stock("600802",1,["水泥"]),
  stock("000007",3,["独立主业","独立副业"]),stock("000008",2,["仅同板"]),stock("000009",2,["仅同板"])];
const regressionHTML=context.renderIndustryColumns(regressionRows);
assert.equal(occurrences(regressionHTML,"003029"),1,"吉大正元 has only its useful low-altitude grouping");
assert.ok(!regressionHTML.includes('data-group-label="金融"') && !regressionHTML.includes('data-group-label="博弈"'));
assert.equal(occurrences(regressionHTML,"600668"),2,"尖峰集团 keeps both real cross-height links");
assert.equal(occurrences(regressionHTML,"000007"),1,"a stock with no cross-height links keeps one fallback");
assert.ok(!regressionHTML.includes('data-group-label="独苗"') && ["独立主业", "独立副业"].filter(tag => regressionHTML.includes(`data-group-label="${tag}"`)).length === 1, "an independent leader retains one normal concept column");
const regressionSelected=context.renderIndustryColumns(regressionRows.filter(row=>row.boards===2),context.industryTagBoardCounts(regressionRows));
assert.equal(occurrences(regressionSelected,"003029"),1);
assert.equal(occurrences(regressionSelected,"600668"),2);
const blocked=context.renderStockCard({...regressionRows[4],blacklisted:true});
const bondCard=context.renderStockCard({...regressionRows[4],blacklisted:true,has_convertible_bond:true});
assert.ok(bondCard.includes('<span class="stock-blacklist-badge stock-bond-badge" aria-label="可转债正股" title="可转债正股">债</span>'),"bond status uses the existing passive blacklist badge styling");
assert.ok(bondCard.indexOf('data-shareholder-code=') < bondCard.indexOf('stock-bond-badge') && !bondCard.includes('>黑名单</span>'),"bond badge remains after shareholders without a blacklist label");
assert.ok(!blocked.includes('stock-bond-badge') && !context.renderStockCard({...regressionRows[4],has_convertible_bond:false}).includes('stock-bond-badge'),"non-bond and unknown stocks do not receive the badge");
assert.ok(blocked.includes("blacklisted-stock") && !blocked.includes('stock-blacklist-badge'));
assert.doesNotMatch(full, /data-strong-alert=/);
assert.ok(!context.renderStockCard(regressionRows[4]).includes("blacklisted-stock"));
context.state.latestLimitUps=new Map([["600802",1]]);
const latestBlocked=context.renderStockCard({...regressionRows[4],date:"2026-10-14",blacklisted:true});
assert.ok(latestBlocked.includes("latest-limit-up blacklisted-stock") && latestBlocked.includes("涨停"),"blacklist status coexists with latest-day evidence");
context.state.grouping = "region";
const regional = context.renderIndustryColumns(rows);
for (const row of rows) assert.equal(occurrences(regional, row.code), 1, "region mode shows each stock once");
assert.equal(JSON.stringify(rows), unchanged, "grouping must not alter stored tags or stock facts");
context.state.grouping = "pinyin";
const pinyinRows = [
  {...stock("600802",1,["水泥","建材"]),name:"福建水泥",initials:"fjsn",date:"2026-10-14"},
  {...stock("002949",1,["传媒"]),name:"华阳国际",initials:"HYGJ"},
  {...stock("002724",1,["军工"]),name:"海洋王",initials:"HYW"},
  {...stock("000003",1,["甲"]),initials:"CCJG"},
  {...stock("000004",2,["乙"]),initials:"CCJGZ"},
  {...stock("000005",2,["甲"]),initials:"XXHYZ"},
  {...stock("000999",1,[]),name:"待补名称"}
];
const pinyinBefore = JSON.stringify(pinyinRows);
const pinyinHTML = context.renderIndustryColumns(pinyinRows);
const headings = [...pinyinHTML.matchAll(/data-group-label="([^"]+)"/g)].map(match=>match[1]);
const expectedGroups = ["CCJG","CCJ","CJG","CC","CJ","HY","JG","C","F","G","H","J","N","S","W","X","Y","Z","#"];
assert.deepEqual(headings,expectedGroups,"all matching tokens, including middle letters, sort by 4/3/2/1 length and then alphabetically");
const cellHTML = (html, token) => html.split(`data-group-label="${token}"`)[1].split('<section class="matrix-cell')[0];
for(const token of ["HY","H","Y"]){
  const cell = cellHTML(pinyinHTML,token);
  for(const code of ["002949","002724"]) assert.equal(occurrences(cell,code),1,"华阳国际 and 海洋王 both appear once in each HY, H and Y group");
  assert.ok(cell.includes('>HYGJ</span>') && cell.includes('>HYW</span>'),"cards retain their complete initials in every group");
  assert.equal(occurrences(cell,"000005"),1,"the same group includes a matching longer name at a different board height");
}
assert.equal(occurrences(cellHTML(pinyinHTML,"C"),"000003"),1,"two C letters in a name cannot duplicate its card within the C group");
assert.equal(occurrences(cellHTML(pinyinHTML,"X"),"000005"),1,"repeated X letters also deduplicate within a group");
assert.equal(occurrences(pinyinHTML,"600802"),4,"FJSN participates in F, J, S and N groups");
assert.equal(occurrences(pinyinHTML,"002949"),5,"HYGJ participates in HY, H, Y, G and J groups");
assert.equal(occurrences(pinyinHTML,"002724"),4,"HYW participates in HY, H, Y and W groups");
assert.equal(occurrences(pinyinHTML,"000999"),1,"missing initials have a single unknown-group card");
for(const row of pinyinRows) assert.ok(occurrences(pinyinHTML,row.code)>0,"no underlying stock may disappear");
assert.ok(pinyinHTML.includes('--matrix-columns:19') && pinyinHTML.includes('<strong>7</strong> 只股票'),"unique-stock totals remain separate from cross-group appearances");
assert.ok(pinyinHTML.includes('同一股票可跨组展示'));
assert.ok(pinyinHTML.includes('title="股票名称首字母：FJSN">FJSN'));
assert.ok(pinyinHTML.includes("按拼音分组"));
assert.equal(context.renderIndustryColumns([...pinyinRows].reverse()).split('<div class="board-comparison"')[1],pinyinHTML.split('<div class="board-comparison"')[1],"input order cannot change groups or card order");
const jCell = cellHTML(pinyinHTML,"J");
assert.deepEqual([...jCell.matchAll(/data-card-code="([^"]+)"/g)].map(match => match[1]), ["000004", "000003", "002949", "600802"], "higher boards come first and same-height missing times use stable stock-code order");
const selectedPinyin = context.renderIndustryColumns(pinyinRows.filter(row=>row.boards===1));
for(const token of ["HY","H","Y"]) for(const code of ["002949","002724"]) assert.equal(occurrences(cellHTML(selectedPinyin,token),code),1,"board filtering retains overlapping memberships");
assert.equal(occurrences(selectedPinyin,"000005"),0,"another height's stock must remain filtered out");
const longRows = [{...stock("000010",1,[]),initials:"HYW"},{...stock("000011",1,[]),initials:"ZZZHYW"}];
const longHTML = context.renderIndustryColumns(longRows);
assert.ok(longHTML.includes('data-group-label="HYW"') && longHTML.includes('data-group-label="YW"'),"matching scans past the first four positions while keeping tokens at most four letters");
assert.ok([...longHTML.matchAll(/data-group-label="([^"]+)"/g)].every(match=>match[1].length<=4));
const repeatedHTML=context.renderIndustryColumns([{...stock("000012",1,[]),initials:"AAAAA"}]);
assert.ok(!repeatedHTML.includes('data-group-label="AA"') && occurrences(repeatedHTML,"000012")===1,"self-repetition cannot create a multi-stock matching group");
assert.equal(JSON.stringify(pinyinRows),pinyinBefore,"overlapping presentation never rewrites names, tags or archived facts");
assert.deepEqual(Array.from(context.orderPinyinGroups(new Map(),"#")),[],"an empty classification remains valid");
context.state.grouping="code";
const codeRows = [stock("001234",1,["甲","乙"]),stock("001235",2,["甲"]),
  stock("123450",1,["乙"]),stock("999999",1,[]),stock("000001",1,[]),
  stock("601234",1,[]),stock("603451",2,[]),stock("600001",1,[])];
const codeBefore = JSON.stringify(codeRows);
const codeHTML = context.renderIndustryColumns(codeRows);
const codeGroups = [...codeHTML.matchAll(/data-group-label="([^"]+)"/g)].map(match=>match[1]);
assert.deepEqual(codeGroups,["0001","1234","123X","345X","000","001","123","124","134","135","234","345","23X","45X","未匹配"],"each suffix length lists shared digits before single-position differences");
assert.ok(codeHTML.includes("按代码分组") && codeHTML.includes("代码后四位或后三位 · X 表示不同的一位"));
assert.ok(codeHTML.includes('<strong>8</strong> 只股票'),"cross-group duplicates do not inflate the stock total");
const displayedStockCodes = html => [...html.matchAll(/<span\b[^>]*class="row-stock-code"[^>]*>(\d+)<\/span>/g)].map(match => match[1]);
const fullCodeHint = /title="[^"]*600001[^"]*"[^>]*>0001<\/span>/;
for (const layout of ["vertical", "horizontal"]) {
  context.state.industryLayout = layout;
  const groups = context.renderIndustryColumns(codeRows);
  const codes = displayedStockCodes(groups);
  assert.equal(codes.length, codeRows.reduce((sum, row) => sum + occurrences(groups, row.code), 0));
  assert.ok(codes.every(code => /^\d{4}$/.test(code)), `${layout} code grouping shows suffixes only`);
  assert.match(groups, fullCodeHint, "a leading-zero suffix keeps the full code in the hover hint");
  assert.match(groups, /data-card-code="600001"[\s\S]*?data-stock-code="600001"/, "card identity and archive action retain the full code");
}
delete context.state.industryLayout;
assert.deepEqual(displayedStockCodes(context.renderStockCard(codeRows[0])), ["001234"], "ordinary cards do not inherit the code group display mode");
assert.deepEqual(displayedStockCodes(regional).sort(), rows.map(row => row.code).sort(), "region groups still display full codes");
assert.ok(displayedStockCodes(pinyinHTML).some(code => code === "002949"), "pinyin groups still display full codes");
for (const token of ["1234","123","234"]) {
  assert.equal(occurrences(cellHTML(codeHTML,token),"001234"),1);
  assert.equal(occurrences(cellHTML(codeHTML,token),"601234"),1,"market prefixes do not affect suffix matching");
}
assert.equal(occurrences(cellHTML(codeHTML,"123"),"001235"),1);
assert.equal(occurrences(cellHTML(codeHTML,"345"),"123450"),1);
assert.equal(occurrences(cellHTML(codeHTML,"345"),"603451"),1,"three-digit matches can start inside the final four digits");
assert.equal(occurrences(cellHTML(codeHTML,"001"),"001234"),0,"a match in the discarded prefix must not create membership");
for (const token of ["0001","000","001"]) assert.equal(occurrences(cellHTML(codeHTML,token),"000001"),1,"leading zeros remain meaningful and do not duplicate cards");
assert.equal(occurrences(codeHTML,"999999"),1,"self-repetition cannot create multi-stock numeric matches");
assert.ok(cellHTML(codeHTML,"0001").indexOf('data-card-code="000001"') < cellHTML(codeHTML,"0001").indexOf('data-card-code="600001"'),"stable stock-code ordering is retained");
for (const row of codeRows) assert.ok(occurrences(codeHTML,row.code)>0,"unmatched stocks stay visible");
const shortOnlyRows = [stock("600082",1,[]),stock("600093",1,[])];
const shortOnlyHTML = context.renderIndustryColumns(shortOnlyRows);
assert.deepEqual([...shortOnlyHTML.matchAll(/data-group-label="([^"]+)"/g)].map(match=>match[1]),["未匹配"],"shared market prefixes and two-digit suffix matches do not create columns");
for (const row of shortOnlyRows) assert.equal(occurrences(shortOnlyHTML,row.code),1);
assert.equal(context.renderIndustryColumns([...codeRows].reverse()).split('<div class="board-comparison"')[1],codeHTML.split('<div class="board-comparison"')[1]);
const codeSelected=context.renderIndustryColumns(codeRows.filter(row=>row.boards===2));
assert.equal(occurrences(cellHTML(codeSelected,"135"),"001235"),1);
assert.equal(occurrences(cellHTML(codeSelected,"135"),"603451"),1,"a filtered cohort still matches non-adjacent shared digits");
assert.equal(occurrences(codeSelected,"001234"),0);
assert.equal(JSON.stringify(codeRows),codeBefore,"numeric grouping does not change codes, tags or archive facts");
assert.equal(context.codeDigits({code:"000001"}),"0001");
assert.equal(context.codeDigits({code:"１２３４５６"}),"");
assert.deepEqual(Array.from(context.orderCodeGroups(new Map(),"#")),[]);

const similarRows = [stock("600839",1,[]),stock("603038",1,[]),stock("603838",1,[])];
const similarHTML = context.renderIndustryColumns(similarRows);
for (const code of ["603038", "603838"]) {
  assert.equal(occurrences(cellHTML(similarHTML,"3X38"),code),1);
  assert.equal(occurrences(cellHTML(similarHTML,"338"),code),1,"same-position groups coexist with shared-digit groups");
}
assert.equal(occurrences(cellHTML(similarHTML,"3X38"),"600839"),0,"different positions cannot qualify for the same-position group");
assert.equal(occurrences(cellHTML(similarHTML,"038"),"600839"),1);
assert.ok(similarHTML.indexOf('data-group-label="3X38"') < similarHTML.indexOf('data-group-label="038"'));

const changes = [["009234","X234"],["001934","1X34"],["001294","12X4"],["001239","123X"]];
const positionHTML = context.renderIndustryColumns([stock("001234",1,[]), ...changes.map(([code])=>stock(code,2,[]))]);
for (const [code, token] of changes) {
  assert.equal(occurrences(cellHTML(positionHTML,token),"001234"),1);
  assert.equal(occurrences(cellHTML(positionHTML,token),code),1,"any of the four positions may vary across board heights");
}
const identicalHTML = context.renderIndustryColumns([stock("001234",1,[]),stock("601234",1,[])]);
assert.doesNotMatch(identicalHTML,/data-group-label="[0-9]*X[0-9]*"/,"identical suffixes do not create a group for a differing position");
const sameLastThree = context.renderIndustryColumns([stock("600877",2,[]),stock("601877",1,[])]);
assert.deepEqual([...sameLastThree.matchAll(/data-group-label="([^"]*X[^"]*)"/g)].map(match=>match[1]),["X877"],
  "a difference outside the last three digits cannot produce a three-digit wildcard");
const lastThree = [["601777","X77"],["602807","8X7"],["603879","87X"]];
const lastThreeHTML = context.renderIndustryColumns([stock("600877",2,[]), ...lastThree.map(([code])=>stock(code,1,[]))]);
for (const [code, token] of lastThree) {
  const cell = cellHTML(lastThreeHTML,token);
  assert.equal(occurrences(cell,"600877"),1);
  assert.equal(occurrences(cell,code),1,"any of the last three positions may vary independently of the fourth");
}
const leadingZero = context.renderIndustryColumns([stock("600017",1,[]),stock("601027",2,[])]);
assert.match(leadingZero,/data-group-label="0X7"/);

const anagramRows = [stock("001234",1,[]),stock("004321",2,[])];
const anagramHTML = context.renderIndustryColumns(anagramRows);
for (const token of ["1234","123","124","134","234"]) {
  assert.equal(occurrences(cellHTML(anagramHTML,token),"001234"),1);
  assert.equal(occurrences(cellHTML(anagramHTML,token),"004321"),1,"1234 and 4321 share both the four-digit and three-digit groups");
}
const overlapRows = [stock("001234",1,[]),stock("001245",1,[]),stock("001456",1,[])];
const overlapHTML = context.renderIndustryColumns(overlapRows);
assert.equal(occurrences(cellHTML(overlapHTML,"124"),"001234"),1,"three shared digits need not be adjacent in either suffix");
assert.equal(occurrences(cellHTML(overlapHTML,"124"),"001245"),1);
assert.equal(occurrences(cellHTML(overlapHTML,"145"),"001245"),1);
assert.equal(occurrences(cellHTML(overlapHTML,"145"),"001456"),1);
assert.equal(occurrences(cellHTML(overlapHTML,"124"),"001456"),0,"pairwise links do not transitively merge stocks sharing only two digits");
assert.equal(occurrences(cellHTML(overlapHTML,"145"),"001234"),0);
const repeatedDigitHTML = context.renderIndustryColumns([stock("001123",1,[]),stock("003211",1,[]),stock("001223",1,[])]);
assert.equal(occurrences(cellHTML(repeatedDigitHTML,"1123"),"003211"),1,"repeated digits may be permuted");
assert.equal(occurrences(cellHTML(repeatedDigitHTML,"1123"),"001223"),0,"1123 and 1223 have only three common digits when multiplicity is counted");
for (const code of ["001123","003211","001223"]) assert.equal(occurrences(cellHTML(repeatedDigitHTML,"123"),code),1);
const twiceOnly = context.renderIndustryColumns([stock("001111",1,[]),stock("001122",1,[])]);
assert.deepEqual([...twiceOnly.matchAll(/data-group-label="([^"]+)"/g)].map(match=>match[1]),["未匹配"],"four copies of 1 cannot match just two copies more than twice");
const zeroHTML = context.renderIndustryColumns([stock("000001",1,[]),stock("600100",1,[])]);
for (const token of ["0001","000","001"]) for (const code of ["000001","600100"]) {
  assert.equal(occurrences(cellHTML(zeroHTML,token),code),1,"permuted leading zeros remain significant without duplicate cards");
}

context.state.grouping="industry";
const metadataCard = context.renderStockCard({...pinyinRows[0],blacklisted:true,registered_province:"福建省",registered_address:"福建<&地址",total_market_cap:10_441_864_363.41});
const metadata = metadataCard.split('<div class="industry-stock-meta">')[1].split('</div>')[0];
assert.equal(metadata, '<span class="row-stock-code">600802</span><span class="stock-initials" title="股票名称首字母：FJSN">FJSN</span><span class="stock-market-cap" title="总市值">104.42 亿</span>');
assert.match(metadataCard, /<div class="stock-tags"><span class="stock-tag stock-region-tag"><svg[^>]*aria-hidden="true"[^>]*>.*<\/svg>福建<\/span><span class="stock-tag">水泥<\/span>/);
assert.ok(!metadataCard.includes("地址"), "the region tag only displays the province");
const pairedCard = context.renderStockCard({...pinyinRows[0],total_market_cap:10_441_864_363.41,
  free_float_market_cap:4_939_772_607,free_float_date:"2026-12-03"});
assert.match(pairedCard, />FJSN<\/span><span class="stock-market-cap"><span title="总市值（亿元）">104\.42<\/span> \/ <span title="自由流通市值 · 股本日期 2026-12-03">49\.40 亿<\/span><\/span>/);
assert.doesNotMatch(context.renderStockCard({...pinyinRows[0],registered_province:null}), /stock-region-tag/);
assert.ok(!context.renderStockCard(pinyinRows[0]).includes("stock-market-cap"),"unavailable market caps leave the existing line intact");
assert.ok(!metadata.includes("stock-blacklist-badge"),"blacklist status stays out of the metadata line");
assert.match(metadataCard, /blacklisted-stock/);
assert.match(metadataCard, /latest-limit-up blacklisted-stock[\s\S]*>黑名单</);
assert.ok(context.renderStockCard(stock("000000",1,[])).includes('title="股票名称首字母：暂未获取">—</span>'),"missing initials keep their metadata position without inventing a name");
console.log("Cross-height tags, pinyin overlaps, final-four-digit code multiset groups with multiplicity and three/four-digit overlaps, deduplication and card metadata: passed.");

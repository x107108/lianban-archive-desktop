const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const state = {grouping: "industry", industryLayout: "vertical"};
const context = vm.createContext({state, canManageTags: () => true});
vm.runInContext(source.slice(source.indexOf("function escapeHTML"), source.indexOf("function debounce")), context);
vm.runInContext(source.slice(source.indexOf("function stockTags"), source.indexOf("function renderTagEditor")), context);

const ai = "AI应用", quantum = "量子科技";
const firstBoardName = "保留完整名称的首板测试公司";
const stock = (code, boards, tags, first_time) => ({
  code, name: `样本${code}`, date: "2026-12-08", boards, tags, first_time,
});
const rows = [
  {...stock("000001", 1, [ai, quantum], "09:40:00"), name: firstBoardName, blacklisted: true},
  {...stock("000002", 2, [ai, quantum], "09:50:00"), top10_float_holder_ratio: 0, top10_float_holder_report_date: "2026-06-30"},
  {
    ...stock("000003", 4, [ai, quantum], "10:00:00"), initials: "yb", registered_province: "四川省",
    registered_provinces: ["四川省", "北京市"],
    total_market_cap: 10_441_864_363.41, free_float_market_cap: 4_939_772_607, free_float_date: "2026-12-03",
    top10_float_holder_ratio: 23.4567, top10_float_holder_report_date: "2026-09-30",
    note: "高位备注",
  },
  stock("000004", 1, [ai], "10:10:00"),
  stock("000005", 4, [], "09:30:00"),
];
const codes = html => [...html.matchAll(/data-card-code="([^"]+)"/g)].map(match => match[1]);
const sections = html => new Map([...html.matchAll(/data-board-height="(\d+)"[^>]*>([\s\S]*?)(?=<section class="board-height-section"|$)/g)]
  .map(([, height, tierHTML]) => [Number(height), tierHTML]));
const verticalCells = html => html.matchAll(/<section\b[^>]*data-group-label="([^"]+)"[^>]*>([\s\S]*?)<\/section>/g);
const horizontalCells = html => html.matchAll(/<tbody\b[^>]*\bmatrix-tier-group\b[^>]*data-group-label="([^"]+)"[^>]*>([\s\S]*?)<\/tbody>/g);
const sectorTags = html => [...html.matchAll(/class="[^"]*\bstock-sector-tag\b[^"]*"[^>]*>([^<]*)<\/span>/g)].map(match => match[1]);
const addressTags = html => [...html.matchAll(/<span class="stock-tag stock-region-tag"[^>]*>([\s\S]*?)<\/span>/g)]
  .map(([, content]) => {
    assert.equal([...content.matchAll(/<svg\b/g)].length, 1, "each address label has one map pin");
    const label = content.match(/^<svg\b[^>]*>[\s\S]*?<\/svg>([^<]+)$/);
    assert.ok(label, "the map pin is followed by the address text");
    return label[1];
  });
const vertical = context.renderIndustryColumns(rows);
const verticalTiers = sections(vertical);
assert.equal(codes(verticalTiers.get(4)).filter(code => code === "000003").length, 2);
assert.equal(codes(verticalTiers.get(2)).filter(code => code === "000002").length, 2);
assert.match(vertical, /class="industry-board industry-board-vertical"/);
assert.match(vertical, /class="matrix-stock-details" data-stock-highlight-slot>/);
assert.doesNotMatch(vertical, /industry-board-horizontal|matrix-tier-stocks|matrix-stock-scroll|matrix-tier-holder-ratio/);
assert.doesNotMatch(verticalTiers.get(2), /点击添加备注|data-edit-stock-note|data-note-preview-code/);
assert.match(verticalTiers.get(2), /stock-card-footer[\s\S]*stock-card-edit" data-edit-stock-tags="000002"/);
const verticalLeaders = new Map(Array.from(verticalCells(verticalTiers.get(4)), ([, label, html]) => [label, html]));
for (const sector of [ai, quantum]) {
  const leader = verticalLeaders.get(sector);
  assert.deepEqual(sectorTags(leader), [sector], "the same card highlights the industry it is currently displayed in");
  assert.deepEqual(addressTags(leader), ["四川 / 北京"], "all addresses appear in one card label");
  assert.match(leader, /data-edit-stock-tags="000003"/);
  assert.match(leader, /data-note-preview-code="000003"[\s\S]*高位备注/);
}
const merged = context.renderIndustryColumns([rows[0], rows[2]]);
const mergedCells = Array.from(verticalCells(sections(merged).get(1)));
assert.equal(mergedCells.length, 1, "identical industry memberships still share a column");
assert.deepEqual(new Set(sectorTags(mergedCells[0][2])), new Set([ai, quantum]));

state.industryLayout = "horizontal";
const horizontal = context.renderIndustryColumns(rows);
const horizontalTiers = sections(horizontal);
assert.match(horizontal, /industry-board-horizontal/);
assert.doesNotMatch(horizontal, /matrix-stock-details/);
assert.deepEqual([...horizontalTiers.keys()], [4, 2, 1]);
const fourBoard = horizontalTiers.get(4);
const headers = ["股票", "涨停时间", "代码", "首字母", "总市值", "自由流通市值", "十大流通股东占比", "地区", "标签", "备注", "操作"];
const fields = ["name", "time", "code", "initials", "total-cap", "float-cap", "holder-ratio", "region", "tags", "note", "edit"];
const columnHeaders = html => [...html.matchAll(/<th\b[^>]*>(.*?)<\/th>/g)].map(match => match[1]);
const stockRows = html => [...html.matchAll(/<tr\b[^>]*data-card-code="([^"]+)"[^>]*>([\s\S]*?)<\/tr>/g)];
const stockCells = html => new Map([...html.matchAll(/<(th|td)\b[^>]*class="[^"]*\bmatrix-tier-([\w-]+)\b[^"]*"[^>]*>([\s\S]*?)<\/\1>/g)]
  .map(([, , field, content]) => [field, content]));
for (const [height, html] of horizontalTiers) {
  if (height >= 2) assert.doesNotMatch(html, /stock-sector-tag/, "二板及以上没有当前板块标签");
  const table = html.match(/<table\b[^>]*class="[^"]*\bmatrix-tier-stocks\b[^"]*"[^>]*>([\s\S]*?)<\/table>/);
  assert.ok(table, `${height} 板使用表格`);
  const [head, body] = table[1].split("</thead>");
  assert.deepEqual(columnHeaders(head), headers);
  assert.match(head, /class="matrix-tier-holder-ratio" title="十大流通股东持股数量合计 ÷ 流通股本"/);
  assert.match(head, /<th\b[^>]*scope="col"[^>]*>操作<\/th>/);
  assert.match(body, /<tbody\b[^>]*>[\s\S]*<tr\b[^>]*data-card-code=[\s\S]*<\/tbody>/);
  for (const [, , stockHTML] of stockRows(body)) {
    assert.deepEqual([...stockCells(stockHTML).keys()], fields, `${height} 板每只股票有十一列`);
  }
}
assert.deepEqual(codes(fourBoard), ["000005", "000003"]);
assert.deepEqual(codes(horizontalTiers.get(2)), ["000002"]);
const [, , secondBoardRow] = stockRows(horizontalTiers.get(2))[0];
const secondBoardCells = stockCells(secondBoardRow);
assert.match(secondBoardCells.get("note"), /data-edit-stock-note="000002"[^>]*><span class="stock-note-preview">—<\/span>/);
assert.match(secondBoardCells.get("holder-ratio"), /title="[^"]*报告期 2026-06-30">0%<\/span>/);
assert.equal(secondBoardCells.get("region"), "—");
const [, , missingRatioRow] = stockRows(fourBoard)[0];
assert.equal(stockCells(missingRatioRow).get("holder-ratio"), "—");
const stockRow = stockRows(fourBoard).find(([, code]) => code === "000003");
assert.ok(stockRow, "高位股票独占一行");
assert.match(stockRow[2], /<th\b[^>]*scope="row"[^>]*>/);
const cells = stockCells(stockRow[2]);
assert.match(cells.get("name"), /data-stock-code="000003"[^>]*>样本000003<\/button>/);
assert.match(cells.get("name"), /data-shareholder-code="000003"/);
assert.match(cells.get("time"), /datetime="10:00:00"[^>]*>10:00:00<\/time>/);
assert.match(cells.get("code"), /000003/);
assert.match(cells.get("initials"), /YB/);
assert.match(cells.get("total-cap"), /104\.42/);
assert.match(cells.get("float-cap"), /49\.40/);
assert.match(cells.get("holder-ratio"), /title="[^"]*报告期 2026-09-30">23\.46%<\/span>/);
assert.deepEqual(addressTags(cells.get("region")), ["四川 / 北京"], "all addresses appear in one table label");
assert.match(cells.get("tags"), /AI应用[\s\S]*量子科技/);
assert.doesNotMatch(cells.get("tags"), /四川|北京|data-edit-stock-tags/);
assert.match(cells.get("note"), /data-edit-stock-note="000003"[\s\S]*高位备注/);
assert.match(cells.get("edit"), /data-edit-stock-tags="000003"/);
const firstBoard = horizontalTiers.get(1);
assert.match(firstBoard, /<tr class="matrix-tier-group-heading"><th colspan="11" scope="rowgroup">/);
const groupStockCodes = match => Array.from(match, ([, group, html]) => [group, codes(html)])
  .filter(([, groupCodes]) => groupCodes.length);
const verticalGroups = groupStockCodes(verticalCells(verticalTiers.get(1)));
const horizontalGroups = groupStockCodes(horizontalCells(firstBoard));
assert.deepEqual(horizontalGroups, verticalGroups, "首板按原板块及组内顺序分组");
const firstBoardCells = new Map(Array.from(horizontalCells(firstBoard), ([, group, html]) => [group, html]));
for (const [active, unrelated] of [[ai, quantum], [quantum, ai]]) {
  const [, , stockHTML] = stockRows(firstBoardCells.get(active)).find(([, code]) => code === "000001");
  const tags = stockCells(stockHTML).get("tags");
  assert.deepEqual(sectorTags(tags), [active], "同一只首板股票按所在板块高亮");
  assert.ok(tags.includes(`<span class="stock-tag">${unrelated}</span>`));
}
const mergedHorizontal = sections(context.renderIndustryColumns([rows[0], rows[2]])).get(1);
assert.equal(Array.from(horizontalCells(mergedHorizontal)).length, 1);
assert.deepEqual(new Set(sectorTags(mergedHorizontal)), new Set([ai, quantum]), "横向合并板块高亮各自标签");
const repeated = stockRows(firstBoard).filter(([, code]) => code === "000001");
assert.equal(repeated.length, 2, "首板股票在每个所属板块都出现");
for (const [markup, , stockHTML] of repeated) {
  assert.match(markup, /blacklisted-stock/);
  assert.ok(stockCells(stockHTML).get("name").includes(`>${firstBoardName}</button>`));
  assert.match(stockCells(stockHTML).get("note"), /data-edit-stock-note="000001"[^>]*><span class="stock-note-preview">—<\/span>/);
}
const supplemental = [{limitDown: true}, {limitBroken: true}];
const renderSupplemental = (stocks, options) => context.renderIndustryColumns(stocks.map(row =>
  options.limitBroken ? {...row, boards: 0, stock_type: "broken"} : {...row, limit_down: true}), null, options);
for (const options of supplemental) {
  const board = renderSupplemental(rows, options);
  assert.match(board, /class="industry-board industry-board-vertical"/, "炸板和跌停进入涨停卡片的跨列等高网格");
  assert.match(board, /class="board-matrix-row"/);
  assert.doesNotMatch(board, /matrix-tier-stocks/);
  const cells = new Map(Array.from(verticalCells(board), ([, group, html]) => [group, html]));
  for (const [active, other] of [[ai, quantum], [quantum, ai]]) {
    const card = cells.get(active).match(/<li\b[^>]*data-card-code="000001"[^>]*>[\s\S]*?<\/li>/)[0];
    assert.match(card, /class="matrix-stock-details" data-stock-highlight-slot>/);
    assert.deepEqual(sectorTags(card), [active], "炸板和跌停的同一张卡片只突出当前板块");
    assert.ok(card.includes('<span class="stock-tag">' + other + '</span>'));
  }
}
const mergedDown = sections(renderSupplemental([rows[0], rows[2]], {limitDown: true})).get(1);
assert.deepEqual(new Set(sectorTags(mergedDown)), new Set([ai, quantum]), "跌停合并列突出全部所属板块");

const localStock = rows.find(row => row.code === "000002");
const unarchivedNote = stockCells(context.renderStockCard({...localStock, archived: false}, {tableRow: true})).get("note");
assert.match(unarchivedNote, /(^|>)\s*—\s*($|<)/);
assert.doesNotMatch(unarchivedNote, /data-edit-stock-note/);
state.meta = {capabilities: {edit_notes: false}};
const readOnlyNote = stockCells(context.renderStockCard(localStock, {tableRow: true})).get("note");
assert.match(readOnlyNote, /(^|>)\s*—\s*($|<)/);
assert.doesNotMatch(readOnlyNote, /data-edit-stock-note/);

state.meta = {tag_hierarchy: [{name: "消费", parent: ""}, {name: "乳业", parent: "消费"}, {name: "白酒", parent: "消费"}]};
const nestedRows = [
  stock("000011", 1, ["乳业"], "09:30:00"), stock("000012", 1, ["白酒"], "09:31:00"),
  stock("000013", 1, ["乳业", "白酒", "其他概念"], "09:32:00"),
];
const secondBoardRows = nestedRows.map(row => ({...row, boards: 2}));
for (const options of supplemental) {
  const board = renderSupplemental(nestedRows, options);
  const [, , consumer] = [...verticalCells(board)].find(([, group]) => group === "消费");
  const card = consumer.match(/<li\b[^>]*data-card-code="000013"[^>]*>[\s\S]*?<\/li>/)[0];
  assert.deepEqual(new Set(sectorTags(card)), new Set(["乳业", "白酒"]));
  assert.ok(card.includes('<span class="stock-tag">其他概念</span>'));
}
const chronologicalSecondBoard = sections(context.renderIndustryColumns(secondBoardRows)).get(2);
state.searchDefaultSort = "subgroup";
const groupedSecondBoard = sections(context.renderIndustryColumns(secondBoardRows)).get(2);
assert.equal(groupedSecondBoard, chronologicalSecondBoard, "首板以上的横向表格不随默认排序调整");
assert.doesNotMatch(groupedSecondBoard, /data-child-tag|data-industry-sort/);
assert.deepEqual(codes(groupedSecondBoard), ["000011", "000012", "000013"]);
const nested = sections(context.renderIndustryColumns(nestedRows)).get(1);
assert.deepEqual([...nested.matchAll(/data-child-tag="([^"]+)"/g)].map(match => match[1]), ["乳业", "白酒"]);
assert.match(nested, /<tr class="matrix-tier-subgroup" data-child-tag="乳业"><th colspan="11"><div class="matrix-tag-subgroup"><header>/);
assert.doesNotMatch(nested, /matrix-stock-subgroup/);
assert.deepEqual(codes(nested), ["000011", "000013", "000012", "000013"]);
state.industrySortOverrides = new Set([JSON.stringify([1, "消费"])]);
const flat = sections(context.renderIndustryColumns(nestedRows)).get(1);
assert.doesNotMatch(flat, /data-child-tag/);
assert.deepEqual(codes(flat), ["000011", "000012", "000013"], "切换细分排序后按涨停时间排列");
for (const tier of [nested, flat]) {
  for (const [, code, stockHTML] of stockRows(tier)) {
    if (code !== "000013") continue;
    const tags = stockCells(stockHTML).get("tags");
    assert.deepEqual(new Set(sectorTags(tags)), new Set(["乳业", "白酒"]), "横向首板的子标签在两种排序下都匹配父板块");
    assert.ok(tags.includes('<span class="stock-tag">其他概念</span>'));
  }
}

state.industryLayout = "vertical";
for (const flatMode of [true, false]) {
  if (!flatMode) state.industrySortOverrides.clear();
  const tier = sections(context.renderIndustryColumns(nestedRows)).get(1);
  const crossSubgroupCards = [...tier.matchAll(/<li\b[^>]*data-card-code="000013"[^>]*>[\s\S]*?<\/li>/g)];
  assert.equal(crossSubgroupCards.length, flatMode ? 1 : 2);
  for (const [card] of crossSubgroupCards) {
    assert.deepEqual(new Set(sectorTags(card)), new Set(["乳业", "白酒"]), "the actual child labels stand in for their parent sector");
  }
}

state.grouping = "code";
const codeRows = [
  stock("000123", 1, ["0123"], "09:25:00"),
  {...rows[2], code: "300123", first_time: "10:10:00"},
  stock("680123", 4, [], "09:40:00"), stock("600123", 4, [], "09:40:00"),
  stock("020123", 2, [], "09:30:00"), stock("999999", null, [], "09:20:00"),
];
const suspendedCode = {...stock("920123", 6, [], "09:25:00"), suspended: true, board_date: "2026-12-07", resume_date: null};
const suffixGroups = ["0123", "012", "013", "023", "123"];
assert.deepEqual(sectorTags(renderSupplemental(codeRows, {limitBroken: true})), [], "炸板按代码分组不高亮同名行业标签");
for (const [layout, limitDown] of [["vertical", false], ["horizontal", false], ["horizontal", true]]) {
  state.industryLayout = layout;
  const inputs = limitDown ? codeRows.map(row => ({...row, limit_down: true})) : codeRows;
  const classified = context.renderIndustryColumns(inputs, null, {limitDown, suspendedRows: limitDown ? [] : [suspendedCode]});
  assert.doesNotMatch(classified, /data-board-height|board-height-heading|matrix-above-hints|stock-sector-tag|data-industry-sort/);
  assert.equal([...classified.matchAll(/class="board-height-section board-group-section"/g)].length, 1);
  const horizontalCode = layout === "horizontal" && !limitDown;
  const cells = horizontalCode ? horizontalCells(classified) : verticalCells(classified);
  const expectedMatches = ["600123", "680123", "300123", "020123", "000123"];
  if (!limitDown) expectedMatches.push("920123");
  assert.deepEqual(groupStockCodes(cells), [...suffixGroups.map(group => [group, expectedMatches]), ["未匹配", ["999999"]]],
    "代码分组保留跨组匹配，组内先按板数，再按封板时间和代码排序，停牌置后");
  assert.match(classified, /class="stock-board-badge"[^>]*>4板<\/span>/);
  if (horizontalCode) {
    assert.match(classified, /class="industry-board industry-board-horizontal"/);
    assert.equal([...classified.matchAll(/<table class="matrix-tier-stocks"/g)].length, 1);
    assert.deepEqual(columnHeaders(classified.split("</thead>")[0]), headers);
    assert.match(classified, /<tr class="matrix-tier-group-heading"><th colspan="11" scope="rowgroup">/);
    for (const [, , stockHTML] of stockRows(classified)) assert.deepEqual([...stockCells(stockHTML).keys()], fields);
    const highestStock = stockRows(classified).find(([, code]) => code === "300123");
    assert.match(stockCells(highestStock[2]).get("holder-ratio"), /报告期 2026-09-30">23\.46%<\/span>/);
  } else {
    assert.match(classified, /class="industry-board industry-board-vertical"/);
    assert.match(classified, /class="matrix-stock-details" data-stock-highlight-slot>/);
    assert.equal([...classified.matchAll(/class="board-matrix-row\b/g)].length, 1);
    assert.doesNotMatch(classified, /matrix-tier-stocks/);
    if (limitDown) assert.doesNotMatch(classified, /stock-card-board-time|data-stock-board-color/);
    else assert.match(classified, /class="stock-card-board-time"><span class="stock-board-badge" data-stock-board-color="4"[^>]*>4板<\/span>/);
  }
}

state.grouping = "region";
const regionalRows = [
  {...rows[0], registered_province: "四川省", registered_provinces: ["四川省", "浙江省"], first_time: "09:25:00"},
  {...rows[1], registered_province: "四川省", registered_provinces: ["四川省", "四川省"], first_time: "09:30:00"},
  {...rows[2], registered_province: "浙江省", registered_provinces: ["浙江省"]},
  {...rows[3], registered_province: "安徽省"},
  {...stock("000009", 4, [], "09:30:00"), registered_province: "四川省"},
  {...rows[4], registered_province: "四川省"},
  {...stock("000010", 4, [], "09:29:00"), registered_province: "四川省"},
  {...stock("000006", 1, [], null), registered_province: "四川省"},
  {...stock("000007", 5, [], "09:20:00"), registered_provinces: []},
  {...stock("000008", null, [], "09:29:00"), registered_province: "浙江省"},
];
const suspendedRegion = {...stock("000011", 6, [], "09:25:00"), registered_province: "四川省",
  suspended: true, board_date: "2026-12-07", resume_date: null};
const expectedProvinces = [
  ["四川", ["000010", "000005", "000009", "000002", "000001", "000006", "000011"],
    ["000001", "000010", "000002", "000005", "000009", "000006"]],
  ["浙江", ["000003", "000001", "000008"], ["000001", "000008", "000003"]],
  ["安徽", ["000004"], ["000004"]],
  ["地区待补充", ["000007"], ["000007"]],
];
for (const [layout, limitDown] of [["vertical", false], ["horizontal", false], ["horizontal", true]]) {
  state.industryLayout = layout;
  const suspendedRows = limitDown ? [] : [suspendedRegion];
  const regional = context.renderIndustryColumns(regionalRows, null, {limitDown, suspendedRows});
  assert.doesNotMatch(regional, /data-board-height|board-height-heading|matrix-above-hints|stock-sector-tag|data-industry-sort/);
  const horizontalRegion = layout === "horizontal" && !limitDown;
  const cells = Array.from(horizontalRegion ? horizontalCells(regional) : verticalCells(regional));
  const expected = expectedProvinces.map(([province, limitUps, limitDowns]) => [province, limitDown ? limitDowns : limitUps]);
  assert.deepEqual(groupStockCodes(cells), expected, limitDown
    ? "地区按股票数降序，组内跌停维持时间及代码排序"
    : "地区按股票数降序，组内涨停先按板数，再按时间及代码排序，停牌股票置后");
  for (const [, group, markup] of cells.filter(([, group]) => ["四川", "浙江"].includes(group))) {
    assert.equal(addressTags(markup).filter(label => label === "四川 / 浙江").length, 1, `${group} displays the same combined address label`);
  }
  assert.deepEqual(addressTags(cells.find(([, group]) => group === "安徽")[2]), ["安徽"], "a single address needs no separator");
  assert.equal(codes(regional).length, regionalRows.length + suspendedRows.length + 1, "跨地址股票在各自地区内各出现一次");
  assert.equal(new Set(codes(regional)).size, regionalRows.length + suspendedRows.length);
  assert.match(regional, limitDown ? /<strong>10<\/strong> 只股票/ : /<strong>10<\/strong> 只涨停 · <strong>1<\/strong> 只停牌/);
  for (const badge of ["首板", "2板", "4板", "5板", "—"]) {
    assert.match(regional, new RegExp(`class="stock-board-badge"[^>]*>${badge}</span>`));
  }
  if (horizontalRegion) {
    assert.match(regional, /class="industry-board industry-board-horizontal"/);
    assert.equal([...regional.matchAll(/<table class="matrix-tier-stocks"/g)].length, 1);
    assert.deepEqual(columnHeaders(regional.split("</thead>")[0]), headers);
    for (const [, , stockHTML] of stockRows(regional)) assert.deepEqual([...stockCells(stockHTML).keys()], fields);
  } else {
    assert.match(regional, /class="industry-board industry-board-vertical"/);
    assert.equal([...regional.matchAll(/class="board-matrix-row\b/g)].length, 1);
    assert.doesNotMatch(regional, /matrix-tier-stocks/);
    if (!limitDown) {
      const cards = [...regional.matchAll(/<li [^>]*data-card-code="(\d+)"[^>]*>(.*?)<\/li>/gs)];
      assert.equal(cards.length, regionalRows.length + suspendedRows.length + 1);
      for (const [, code, card] of cards) {
        const row = [...regionalRows, ...suspendedRows].find(stock => stock.code === code);
        const badge = row.boards === 1 ? "首板" : row.boards > 1 ? `${row.boards}板` : "—";
        assert.match(card, new RegExp(`class="stock-card-board-time"><span class="stock-board-badge"[^>]*>${badge}</span>`));
        if (row.boards > 0) assert.match(card, new RegExp(`data-stock-board-color="${row.boards}"`));
        else assert.doesNotMatch(card, /data-stock-board-color/);
        assert.equal([...card.matchAll(/class="stock-board-badge"/g)].length, 1);
        if (!row.suspended) assert.match(card, /<span class="stock-board-badge"[^>]*>[^<]+<\/span><time class="stock-first-time"/);
      }
    } else assert.doesNotMatch(regional, /stock-card-board-time/);
  }
}

const [anhui] = regionalRows.filter(row => row.registered_province === "安徽省");
const beijing = {...stock("000012", 1, [], "09:30:00"), registered_province: "北京市"};
const missingProvince = {...stock("000013", 1, [], "09:31:00"), registered_provinces: []};
const filteredRegionRows = [beijing, anhui, anhui, anhui, regionalRows[8], missingProvince];
const filteredRegions = context.buildIndustryColumns(filteredRegionRows, null, "region").columns;
assert.deepEqual(Array.from(filteredRegions, ({labels, stocks}) => [labels[0], stocks.length]),
  [["地区待补充", 2], ["安徽", 1], ["北京", 1]], "当前结果按去重后的组内数量排序，同数量的地区沿用地区名称顺序");

state.grouping = "pinyin";
const pinyinRows = regionalRows.filter(row => row.registered_province === "四川省")
  .map(row => ({...row, initials: "YBBD", tags: [...row.tags, "YBBD"]}));
pinyinRows.push(stock("000008", null, [], "09:29:00"));
const suspendedPinyin = {...suspendedRegion, initials: "YBBD"};
const matchingGroups = ["YBBD", "BBD", "YBB", "BB", "BD", "YB", "B", "D", "Y"];
for (const [layout, limitDown] of [["vertical", false], ["horizontal", false], ["horizontal", true]]) {
  state.industryLayout = layout;
  const inputs = limitDown ? pinyinRows.map(row => ({...row, limit_down: true})) : pinyinRows;
  const pinyin = context.renderIndustryColumns(inputs, null, {limitDown, suspendedRows: limitDown ? [] : [suspendedPinyin]});
  assert.doesNotMatch(pinyin, /data-board-height|board-height-heading|matrix-above-hints|stock-sector-tag|data-industry-sort/);
  assert.equal([...pinyin.matchAll(/class="board-height-section board-group-section"/g)].length, 1);
  const horizontalPinyin = layout === "horizontal" && !limitDown;
  const cells = horizontalPinyin ? horizontalCells(pinyin) : verticalCells(pinyin);
  const expectedMatches = ["000010", "000005", "000009", "000002", "000001", "000006"];
  if (!limitDown) expectedMatches.push("000011");
  assert.deepEqual(groupStockCodes(cells), [...matchingGroups.map(group => [group, expectedMatches]), ["#", ["000008"]]],
    "拼音按四到一个字母分组，组内先按板数，再按封板时间和代码排序，停牌置后");
  assert.match(pinyin, /class="stock-board-badge"[^>]*>4板<\/span>/);
  if (horizontalPinyin) {
    assert.match(pinyin, /class="industry-board industry-board-horizontal"/);
    assert.equal([...pinyin.matchAll(/<table class="matrix-tier-stocks"/g)].length, 1);
    assert.deepEqual(columnHeaders(pinyin.split("</thead>")[0]), headers);
    for (const [, , stockHTML] of stockRows(pinyin)) assert.deepEqual([...stockCells(stockHTML).keys()], fields);
  } else {
    assert.match(pinyin, /class="industry-board industry-board-vertical"/);
    assert.equal([...pinyin.matchAll(/class="board-matrix-row\b/g)].length, 1);
    assert.doesNotMatch(pinyin, /matrix-tier-stocks/);
    if (limitDown) assert.doesNotMatch(pinyin, /stock-card-board-time|data-stock-board-color/);
    else assert.match(pinyin, /class="stock-card-board-time"><span class="stock-board-badge" data-stock-board-color="4"[^>]*>4板<\/span>/);
  }
}
assert.match(context.renderStockCard(stock("000123", 9), {showBoard: true, boardInHeader: true}),
  /class="stock-board-badge" data-stock-board-color="8"[^>]*>9板<\/span>/);
console.log("各分类横向表格和竖向卡片的布局、分组、排序及股票操作通过。");

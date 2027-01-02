const STOCK_PREVIEW_KEY = "limit-up-archive.stock-preview";
const STOCK_PREVIEW_TAB_KEY = "stock_preview_tab";
const STOCK_PREVIEW_TABS = [["clues", "线索"], ["history", "历史"], ["basic", "基础"], ["holders", "股东"]];

function renderStockPreviewNoteEntries(entries) {
  return entries.map(entry => {
    const day = entry.note_date ?? entry.occurred_at?.slice(0, 10);
    return `<div class="stock-preview-note-entry">${day ? `<time datetime="${escapeHTML(day)}">${escapeHTML(day)}</time>` : ""}<p class="stock-preview-note">${escapeHTML(entry.content)}</p></div>`;
  }).join("");
}

function stockPreviewProfileContent(row, entries) {
  const provinces = row.registered_provinces ?? (row.registered_province ? [row.registered_province] : []);
  const notes = entries?.length ? renderStockPreviewNoteEntries(entries)
    : row.note ? `<p class="stock-preview-note">${escapeHTML(row.note)}</p>` : '<p class="stock-preview-empty">暂无备注</p>';
  return `${provinces.length ? `<p class="stock-preview-address" data-stock-preview-address>${escapeHTML(provinces.join("、"))}</p>` : '<p class="stock-preview-empty" data-stock-preview-address>未设置地区</p>'}
    <div class="stock-preview-profile-group"><h4>标签</h4><div class="stock-preview-tags">${stockCardTagsHTML(row, true, false)}</div></div>
    <div class="stock-preview-profile-group stock-preview-profile-notes"><h4>备注</h4>${notes}</div>`;
}

function updateStockPreviewIdentity(row, provisional, day) {
  const title = $("stock-preview-name");
  const name = textValue(row.name);
  const listing = $("stock-preview-listing");
  const description = [row.code, nameInitials(row), day !== $("trade-date").value && dateLabel(day)].filter(Boolean).join(" · ");
  if (title.textContent !== name) title.textContent = title.title = name;
  if (listing.textContent !== description) listing.textContent = description;
  $("stock-preview-provisional").hidden = !provisional;
  $("back-stock-preview").disabled = !state.stockPreviewHistory?.length;
}

async function updateStockPreviewMarketValues(selected) {
  if (selected.marketValues === undefined) {
    selected.marketValues = null;
    const values = await readStockMarketValues(selected.code, selected.day, "stock-preview-market-values", cached => {
      selected.marketValues = cached;
      paintStockPreviewMarketValues(selected);
    });
    if (values.date === selected.day || !selected.marketValues) selected.marketValues = values;
  }
  paintStockPreviewMarketValues(selected);
}

function paintStockPreviewMarketValues(selected) {
  if (state.stockPreview !== selected || !selected.marketValues) return;
  const body = $("stock-preview-body");
  const {total, free_float, free_float_date, actual_circulating: value, actual_circulating_holding_ratio: ratio,
    actual_circulating_report_date: reportDate} = selected.marketValues;
  const foot = body.querySelector("[data-preview-asof]");
  const report = reportDate || selected.row.top10_float_holder_report_date;
  foot.textContent = [free_float_date && "自由流通股本 " + free_float_date, report && "股东报告期 " + report, value != null && "实际流通市值按披露估算"].filter(Boolean).join(" · ");
  const cell = body.querySelector("[data-stock-preview-actual-cap]");
  cell.textContent = value == null ? "—" : `${numberValue(value / 1e8, 2)} 亿`;
  cell.title = actualCirculatingTitle(selected.marketValues);
  if (!selected.row.total_market_cap && total > 0)
    body.querySelector("[data-stock-preview-total-cap]").textContent = `${numberValue(total / 1e8, 2)} 亿`;
  if (!selected.row.free_float_market_cap && free_float > 0) {
    const free = body.querySelector("[data-stock-preview-free-cap]");
    free.textContent = `${numberValue(free_float / 1e8, 2)} 亿`;
    free.title = `自由流通市值 · 股本日期 ${free_float_date}`;
  }
  if (selected.row.top10_float_holder_ratio == null && ratio != null) {
    const holder = body.querySelector("[data-stock-preview-holder-ratio]");
    holder.textContent = `${ratio.toLocaleString("zh-CN", {maximumFractionDigits: 2})}%`;
    holder.classList.add("stock-preview-holder-share");
    holder.title = `十大流通股东持股数量合计 ÷ 流通股本 · 本地缓存的最新披露 · 报告期 ${reportDate}`;
  }
}

function renderStockPreview(row, day, noteEntries) {
  const editable = canEditTags() || canEditNotes();
  const {totalCap, freeFloatCap, estimated, freeFloatTitle} = stockCardMarketCaps(row);
  const {top10_float_holder_ratio: holderRatio, top10_float_holder_report_date: reportDate} = row;
  const hasHolderRatio = Number.isFinite(holderRatio);
  const holderTitle = hasHolderRatio ? `十大流通股东持股数量合计 ÷ 流通股本 · 本地缓存的最新披露${reportDate ? ` · 报告期 ${reportDate}` : ""}` : "暂无可用的披露数据";
  return `<div class="stock-preview-tabs stock-preview-primary-tabs" role="tablist" aria-label="股票资料">${STOCK_PREVIEW_TABS.map(([tab, label]) =>
      `<button type="button" role="tab" id="stock-preview-tab-${tab}" data-stock-preview-tab="${tab}" aria-selected="${tab === "basic"}" aria-controls="stock-preview-${tab}" tabindex="${tab === "basic" ? 0 : -1}">${label}</button>`).join("")}</div>
    <div id="stock-preview-history" role="tabpanel" aria-labelledby="stock-preview-tab-history" hidden></div>
    <div id="stock-preview-clues" class="stock-preview-clues" role="tabpanel" aria-labelledby="stock-preview-tab-clues" tabindex="0" hidden></div>
    <div id="stock-preview-basic" class="stock-preview-basic" role="tabpanel" aria-labelledby="stock-preview-tab-basic" tabindex="0">
    <section class="stock-preview-section stock-preview-overview" title="${escapeHTML(dateLabel(day))} 市值与股权">
      <div class="stock-preview-overview-heading"><h4>市值与股权</h4><time datetime="${escapeHTML(day)}" dir="ltr">${escapeHTML(dateLabel(day))}</time></div>
      <dl class="stock-preview-facts">
        <div><dt>总市值</dt><dd data-stock-preview-total-cap>${totalCap ? `${totalCap} 亿` : "—"}</dd></div>
        <div><dt>自由流通市值</dt><dd data-stock-preview-free-cap${freeFloatCap ? ` title="${escapeHTML(freeFloatTitle)}"` : ""}>${freeFloatCap ? `${freeFloatCap} 亿${estimated ? "（估算）" : ""}` : "—"}</dd></div>
        <div><dt>实际流通市值</dt><dd data-stock-preview-actual-cap>—</dd></div>
        <div><dt>十大流通股东占比</dt><dd data-stock-preview-holder-ratio${hasHolderRatio ? ' class="stock-preview-holder-share"' : ""} title="${escapeHTML(holderTitle)}">${hasHolderRatio ? `${holderRatio.toLocaleString("zh-CN", {maximumFractionDigits: 2})}%` : "—"}</dd></div>
      </dl>
      <p class="preview-asof" data-preview-asof>${reportDate ? `股东报告期 ${escapeHTML(reportDate)}` : ""}</p>
      <div class="stock-preview-controls" data-stock-preview-controls data-stock-preview-control-body></div>
    </section>
    <section class="stock-preview-section stock-preview-profile" aria-label="地区、标签和备注"${editable ? ` data-edit-preview-profile="${escapeHTML(row.code)}"` : ""}>
      <div class="stock-preview-profile-heading"><h4>地区</h4>${editable ? `<button type="button" class="button secondary small stock-preview-profile-edit" aria-label="编辑${escapeHTML(row.name)}的地区、标签和备注" aria-haspopup="dialog">编辑</button>` : ""}</div>
      <div data-stock-preview-profile>${stockPreviewProfileContent(row, noteEntries)}</div>
    </section>
    </div>
    <section id="stock-preview-holders" class="stock-preview-section stock-preview-holders" role="tabpanel" aria-labelledby="stock-preview-tab-holders" tabindex="0" hidden></section>`;
}

function paintPreviewProfile(selected) {
  if (state.stockPreview !== selected) return;
  const profile = $("stock-preview-basic").querySelector("[data-stock-preview-profile]");
  profile.innerHTML = stockPreviewProfileContent(selected.row, selected.noteEntries);
}

function previewDay() {
  return (state.tab === "intraday" && state.intradayDate) || $("trade-date").value || state.meta.latest_date;
}

function previewCardRow(day, code) {
  if (state.dateData?.date !== day) return;
  for (const rows of [state.dateData.rows, state.dateData.suspended_rows, state.dateDown?.data?.rows,
      state.dateBroken?.data?.rows, dateLeaderRows()]) {
    const row = rows?.find(item => item.code === code && (!item.date || item.date === day));
    if (row) return row;
  }
}

async function readPreviewProfile(selected) {
  const {code, day} = selected;
  const oldRow = selected.row;
  const fields = await request("/api/stock-tags?code=" + code, "preview-profile").catch(() => null);
  if (state.stockPreview !== selected || selected.row !== oldRow) return;
  selected.profileReady = true;
  if (fields) {
    Object.assign(oldRow, fields);
    if (fields.source_tag && !oldRow.industry) oldRow.industry = fields.source_tag;
  }
  updateStockPreviewIdentity(oldRow, selected.provisional, day);
  paintPreviewProfile(selected);
  if (oldRow.name && oldRow.name !== code && fields) rememberStock(oldRow);
  if (!fields && oldRow.archived === false) {
    const edit = $("stock-preview-basic").querySelector(".stock-preview-profile-edit");
    if (edit) edit.hidden = true;
    $("stock-preview-basic").querySelector(".stock-preview-profile").removeAttribute("data-edit-preview-profile");
  }
  if (selected.tab === "clues" && !selected.groupsReady) showStockPreviewTab("clues");
}

async function readPreviewBasic(selected) {
  const {code} = selected;
  const panel = $("stock-preview-basic");
  const controls = panel.querySelector("[data-stock-preview-controls]");
  const paintOwners = data => {
    if (state.stockPreview !== selected) return;
    controls.innerHTML = renderPreviewControls(data, {compact:true});
  };
  paintOwners(selected.owners);
  void updateStockPreviewMarketValues(selected);
  if (!selected.owners) {
    request("/api/stock-control-owners?code=" + code, "preview-owners").then(data => {
      if (data) { selected.owners = data; paintOwners(data); }
    }).catch(() => paintOwners({control_status:"error"}));
  }
  if (!selected.noteEntries) {
    const notes = await request("/api/stock-note?code=" + code, "preview-notes").catch(() => null);
    if (state.stockPreview !== selected || selected.noteEntries) return;
    if (notes) selected.noteEntries = notes.entries;
    paintPreviewProfile(selected);
  }
}

function showStockPreviewTab(tab, focus = false) {
  const selected = state.stockPreview;
  if (!selected) return;
  if (!STOCK_PREVIEW_TABS.some(([id]) => id === tab)) tab = "basic";
  const body = $("stock-preview-body");
  const previous = selected.tab;
  if (previous && tab !== previous) {
    selected.offsets[previous] = body.scrollTop;
    if (previous === "history") closePreviewRound();
  }
  selected.tab = tab;
  if (PersonalPreferences.read(STOCK_PREVIEW_TAB_KEY) !== tab) PersonalPreferences.write(STOCK_PREVIEW_TAB_KEY, tab);
  for (const [key] of STOCK_PREVIEW_TABS) {
    const active = key === tab, button = $("stock-preview-tab-" + key);
    $("stock-preview-" + key).hidden = !active;
    button.setAttribute("aria-selected", String(active));
    button.tabIndex = active ? 0 : -1;
    if (active && focus) button.focus({preventScroll:true});
  }
  if (tab === "basic") void readPreviewBasic(selected);
  else if (tab === "holders") void updateStockPreviewShareholders(selected);
  else if (tab === "history") void showPreviewHistory(selected, {refresh:previous === tab});
  else if (!selected.groupsReady && selected.profileReady) {
    selected.groupsReady = true;
    void mountPreviewGroups($("stock-preview-clues"), selected);
  }
  const target = selected.offsets[tab] || 0;
  if (previous !== tab) {
    body.scrollTop = target;
    if (target > body.scrollTop) {
      const panel = $("stock-preview-" + tab);
      panel.style.minBlockSize = (target + body.clientHeight) + "px";
      body.scrollTop = target;
    }
  }
}

function highlightPreviewCards() {
  const current = state.stockPreview;
  for (const node of document.querySelectorAll(".stock-preview-selected")) node.classList.remove("stock-preview-selected");
  if (!current || state.dateData?.date !== current.day) return;
  current.provisional = Boolean(state.dateData.provisional);
  $("stock-preview-provisional").hidden = !current.provisional;
  for (const node of $("date-view").querySelectorAll('[data-card-code="' + current.code + '"]')) {
    node.classList.add("stock-preview-selected");
  }
}

function displayPreview(selected) {
  state.stockPreview = selected;
  const {code, row, day} = selected;
  const tab = selected.tab || PersonalPreferences.read(STOCK_PREVIEW_TAB_KEY) || "basic";
  selected.tab = null;
  if (selected.marketValues === null) selected.marketValues = undefined;
  selected.groupsReady = false;
  $("stock-preview").hidden = false;
  const body = $("stock-preview-body");
  body.innerHTML = renderStockPreview(row, day, selected.noteEntries);
  updateStockPreviewIdentity(row, selected.provisional, day);
  highlightPreviewCards();
  showStockPreviewTab(tab);
  if (tab === "clues" && !selected.profileReady) $("stock-preview-clues").innerHTML = loadingHTML();
  try {
    sessionStorage.setItem(STOCK_PREVIEW_KEY, JSON.stringify({code, day, pageDay:selected.pageDay, page:state.tab}));
  } catch { /* The open panel still works when session storage is disabled. */ }
  if (!selected.profileReady) void readPreviewProfile(selected);

  if (document.activeElement && $("stock-preview").contains(document.activeElement)) return;
  $("stock-preview-tab-" + selected.tab).focus({preventScroll:true});
}

function openStockPreview(stock, day = previewDay(), targetClue) {
  const code = String(stock.code);
  if (!/^\d{6}$/.test(code)) return;
  const old = state.stockPreview;
  const ladder = $("cycle-day-dialog").open ? state.cycleDayLadder : targetClue ? old?.clueLadder : null;
  const clueLadder = ladder?.day === day ? ladder : null;
  if ($("cycle-day-dialog").open) $("cycle-day-dialog").close();
  if ($("stock-owner-stocks-dialog").open) $("stock-owner-stocks-dialog").close();
  if (old) closePreviewRound();
  if (old && old.code === code && old.day === day && old.clueLadder === clueLadder) {
    if (targetClue) {
      old.clueTab = targetClue;
      old.groupsReady = false;
      showStockPreviewTab("clues", true);
    }
    return;
  }
  if (old) {
    old.offsets[old.tab] = $("stock-preview-body").scrollTop;
    state.stockPreviewHistory.push(old);
  } else {
    state.stockPreviewHistory = [];
    state.stockPreviewAnchor = document.activeElement === document.body
      ? $("date-view").querySelector('[data-card-code="' + code + '"]') : document.activeElement;
  }
  const row = {...stock, ...previewCardRow(day, code), code};
  if (!row.name) row.name = code;
  const selected = {code,day,row,clueLadder,tab:targetClue ? "clues" : old?.tab,clueTab:targetClue || old?.clueTab,
    pageDay:previewDay(),offsets:{},provisional:state.dateData?.date === day && Boolean(state.dateData.provisional)};
  displayPreview(selected);
}

function backStockPreview() {
  if (!state.stockPreviewHistory?.length) return;
  closePreviewRound();
  const previous = state.stockPreviewHistory.pop();
  displayPreview(previous);
}

function closeStockPreview(focus = true) {
  if (!state.stockPreview) return;
  closePreviewRound();
  state.stockPreview = null;
  state.stockPreviewHistory = [];
  $("stock-preview").hidden = true;
  $("stock-preview-body").replaceChildren();
  highlightPreviewCards();
  try { sessionStorage.removeItem(STOCK_PREVIEW_KEY); } catch { /* Session storage disabled. */ }
  const anchor = state.stockPreviewAnchor;
  if (focus) (anchor?.isConnected ? anchor : $("stock-search")).focus({preventScroll:true});
  state.stockPreviewAnchor = null;
}

function restoreStockPreview() {
  if (state.stockPreview) return;
  let saved;
  try { saved = JSON.parse(sessionStorage.getItem(STOCK_PREVIEW_KEY)); } catch { return; }
  if (saved && saved.page === state.tab && saved.pageDay === previewDay() && /^\d{4}-\d{2}-\d{2}$/.test(saved.day))
    openStockPreview({code:saved.code}, saved.day);
}
$("close-stock-preview").onclick = () => closeStockPreview();
$("back-stock-preview").onclick = backStockPreview;
$("close-stock-owner-stocks").onclick = () => $("stock-owner-stocks-dialog").close();
$("stock-owner-stocks-dialog").addEventListener("close", () => {
  state.stockOwnerStocks = null;
  state.requests["stock-owner-stocks"]?.abort();
});
$("stock-preview").addEventListener("click", event => {
  const target = event.target;
  const selected = state.stockPreview;
  const tab = target.closest("[data-stock-preview-tab]");
  if (tab) return showStockPreviewTab(tab.dataset.stockPreviewTab, true);
  const edit = target.closest("[data-edit-preview-profile]");
  if (edit && (target.closest("button") || getSelection().isCollapsed))
    return openStockEditor(selected.code, Boolean(target.closest(".stock-preview-profile-notes")));
  const owner = target.closest("[data-stock-preview-owner]");
  if (owner) return void openStockOwnerStocks(owner);
  const holderTab = target.closest("[data-stock-preview-holder-tab]");
  if (holderTab) return switchStockPreviewHolderTab(holderTab.dataset.stockPreviewHolderTab);
  const peer = target.closest("[data-shareholder-peer]");
  if (peer) return openStockPreview({code:peer.dataset.shareholderPeer, name:peer.dataset.peerName}, selected.day);
  if (target.closest("[data-stock-preview-holders-retry]")) return void updateStockPreviewShareholders(selected, true);
  if (target.closest("[data-shareholder-more]")) {
    const offset = selected.shareholders.limit;
    selected.shareholders.limit += 50;
    void updateStockPreviewShareholders(selected).then(() => {
      if (state.stockPreview === selected) $("stock-preview-holders").querySelectorAll("[data-shareholder-peer]")[offset]?.focus({preventScroll:true});
    });
  }
});
$("stock-preview").addEventListener("change", event => {
  const input = event.target.closest("[data-shareholder-block-group]");
  if (!input) return;
  const group = SHAREHOLDER_FILTER_GROUPS.find(item => item.id === input.dataset.shareholderBlockGroup);
  for (const type of group.types) state.shareholderBlockedTypes.set(type, input.checked);
  PersonalPreferences.write("shareholder_blocked_types", [...state.shareholderBlockedTypes]);
  syncShareholderAlertIcons();
  state.stockPreview.shareholders.limit = 50;
  void updateStockPreviewShareholders(state.stockPreview);
});
$("stock-owner-stocks-results").addEventListener("click", event => {
  const link = event.target.closest("[data-open-stock-preview]");
  if (link) openStockPreview({code:link.dataset.openStockPreview,name:link.textContent},link.dataset.previewDate);
});

function selectCardPreview(card) {
  const code = card.dataset.cardCode;
  const name = card.dataset.previewName || card.querySelector(".stock-name-button,.compact-stock-link,strong")?.textContent;
  const day = card.closest("#cycle-day-dialog") ? $("cycle-day-date").value : previewDay();
  card.focus({preventScroll:true});
  openStockPreview({code, name}, day);
}

document.addEventListener("click", event => {
  if (event.defaultPrevented || event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) return;
  const link = event.target.closest("[data-stock-detail-link]");
  if (link) {
    const params = new URL(link.href).searchParams;
    if (!params.has("code")) return;
    event.preventDefault();
    event.stopPropagation();
    return openStockPreview({code:params.get("code"), name:link.querySelector("strong")?.textContent || link.textContent.trim()}, params.get("date"));
  }
  const card = event.target.closest("#date-view [data-card-code], #cycle-day-dialog [data-card-code]");
  if (!card || !getSelection().isCollapsed) return;
  if (event.target.closest("button,a,textarea,input,select,summary,[data-edit-stock-tags],[data-edit-stock-note],[data-note-code],[contenteditable]")) return;
  selectCardPreview(card);
},true);

document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.isComposing) return;
  if (event.key === "Escape" && state.stockPreview && !document.querySelector("dialog[open]")) {
    if (!$("stock-suggestions").hidden || state.shareholderAnchor || event.target.closest("[data-strong-search]")) return;
    event.preventDefault();
    if (!closePreviewRound()) closeStockPreview();
    return;
  }
  if (event.target.matches("[data-card-code][tabindex]") && ["Enter"," "].includes(event.key)) {
    event.preventDefault();
    return selectCardPreview(event.target);
  }
  const button = event.target.closest("[data-stock-preview-tab],[data-stock-preview-holder-tab]");
  if (!button || !["ArrowRight","ArrowLeft","Home","End"].includes(event.key)) return;
  event.preventDefault();
  const list = [...button.parentNode.querySelectorAll("button")];
  const index = event.key === "Home" ? 0 : event.key === "End" ? list.length - 1
    : (list.indexOf(button) + list.length + (event.key === "ArrowLeft" ? -1 : 1)) % list.length;
  list[index].click();
  list[index].focus({preventScroll:true});
});

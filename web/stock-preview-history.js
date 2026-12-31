"use strict";

(() => {
function comparisonSegmentsHTML(peer, detail, target) {
  if (!detail) return '<div class="loading-state">正在整理双方完整连板周期…</div>';
  if (detail.error) return `<div class="comparison-load-error"><p>${escapeHTML(detail.error)}</p><button type="button" class="button secondary small" data-retry-comparison>重新加载</button></div>`;
  const entries = peerComparisonEntries(peer);
  const maxDays = Math.max(0, ...detail.segments.map(segment => new Set([...segment.target_dates, ...segment.peer_dates, ...(segment.leader?.dates || [])].map(row => row.date)).size));
  const records = detail.segments.map(segment => {
    const leader = segment.leader;
    const days = [...new Set([...segment.target_dates, ...segment.peer_dates, ...(leader?.dates || [])].map(row => row.date))].sort();
    const commonDates = new Set(segment.common_dates);
    const outcomes = entries.filter(entry => entry.date >= segment.start && entry.date <= segment.end).flatMap(entry =>
      ["wins", "losses"].flatMap(key => entry[key].map(round => `<div class="peer-outcome ${key}"><span class="peer-outcome-date">${relationDateButton(round.date)} → ${round.next_date ? relationDateButton(round.next_date) : "待收录"}</span><p>${key === "wins" ? `本票晋级 ${round.boards + 1} 板，对方未入池。` : `对方晋级 ${round.boards + 1} 板，本票未入池。`}${verificationBadge()}</p></div>`))).join("");
    return `<article class="peer-comparison-record" data-comparison-start="${escapeHTML(segment.start)}" data-comparison-end="${escapeHTML(segment.end)}"><header><span class="comparison-period">${relationDateButton(segment.start)}${segment.start !== segment.end ? `<span>—</span>${relationDateButton(segment.end)}` : ""}</span><span class="peer-record-kind">同涨 ${numberValue(commonDates.size)} 天</span></header><div class="comparison-timeline-section" role="group" aria-label="${escapeHTML(dateLabel(segment.start))} 起涨停节点对比"><div class="comparison-timeline" style="--comparison-days:${days.length}">${comparisonRunHTML(target || {}, segment.target_dates, days, commonDates, "target")}${comparisonRunHTML(peer, segment.peer_dates, days, commonDates, "peer")}${leader ? comparisonRunHTML(leader, leader.dates, days, new Set(), "leader") : ""}</div></div>${segment.leader === null ? '<p class="comparison-leader-empty">该周期暂无其他已收录的涨停股票。</p>' : ""}${outcomes}</article>`;
  }).join("");
  return records ? `<div class="peer-comparison-content" style="--comparison-max-days:${maxDays}">${records}</div>` : '<p class="relation-picker-empty">暂无已收录的共同涨停周期。</p>';
}

function requestPeerComparison(code, peerCode, channel) {
  return request(`/api/comparison?${new URLSearchParams({code, peer: peerCode,
    exclude_st: state.relationExcludeST ? "1" : "0", exclude_gem: state.relationExcludeGEM ? "1" : "0", exclude_bse: state.relationExcludeBSE ? "1" : "0",
    exclude_latest: state.relationExcludeLatest ? "1" : "0"})}`, channel, {reuse: true});
}

function setRelationSort(key, view = state) {
  if (!Object.hasOwn(relationSortLabels, key)) return false;
  view.relationSortDirection = view.relationSort === key && view.relationSortDirection === "desc" ? "asc" : "desc";
  view.relationSort = key;
  return true;
}

function relationSortButtonsHTML(view = state) {
  return Object.entries(relationSortLabels).map(([key, label]) => {
    const active = (view.relationSort || "commonCount") === key;
    const ascending = active && view.relationSortDirection === "asc";
    const description = active ? `当前${ascending ? "升序" : "降序"}，点击${ascending ? "降序" : "升序"}` : "点击降序";
    return `<button type="button" data-relation-sort="${key}" aria-pressed="${active}" aria-label="按${label}排序，${description}" title="按${label}的次数排序，${description}">${label}<span aria-hidden="true">${active ? ascending ? "↑" : "↓" : "↕"}</span></button>`;
  }).join("");
}

function matchesRelationFilters(peer) {
  if (peer.is_target) return true;
  return (!state.relationExcludeST || !/^\*?ST/i.test(String(peer.name || "").replace(/\s+/g, "")))
    && (!state.relationExcludeGEM || !/^(300|301)/.test(String(peer.code)))
    && (!state.relationExcludeBSE || !/^(?:4|8|92)/.test(peer.code));
}

function filteredRelationPeers(view = state) {
  const query = (view.relationQuery || "").trim().toLocaleLowerCase();
  const key = Object.hasOwn(relationSortLabels, view.relationSort) ? view.relationSort : "commonCount";
  const direction = view.relationSortDirection === "asc" ? 1 : -1;
  const rows = (view.relationPeers || []).filter(peer => matchesRelationFilters(peer)
    && (!query || `${peer.name} ${peer.code} ${nameInitials(peer)}`.toLocaleLowerCase().includes(query)));
  return prioritizeLatest(rows.sort((a, b) => direction * (a[key] - b[key]) || b.lastDate.localeCompare(a.lastDate) || a.code.localeCompare(b.code)));
}

function peerComparisonHTML(peer, target, detail) {
  const targetName = target?.name || "本票";
  const entries = peerComparisonEntries(peer);
  const records = comparisonSegmentsHTML(peer, detail, target);
  return `<header class="peer-detail-heading"><div><h4>${relationStockButton(peer)}<small>${escapeHTML(peer.code)}</small><small class="peer-stock-initials" title="股票名称首字母">${escapeHTML(nameInitials(peer) || "—")}</small><small class="peer-stock-location">${escapeHTML(regionLabel(peer))}</small>${latestLimitBadge(peer)}</h4><div class="peer-detail-profile"><p>与 ${escapeHTML(targetName)} 的历史对比</p><div class="stock-tags" aria-label="${escapeHTML(peer.name)}行业标签">${stockTags(peer).map(tag => `<span class="stock-tag">${escapeHTML(tag)}</span>`).join("") || '<span class="stock-tag-empty">暂无标签</span>'}</div></div></div></header><div class="peer-comparison-totals"><div class="wins"><span>本票胜出</span><strong>${numberValue(peer.winCount)}<small>轮</small></strong></div><div class="losses"><span>本票落后</span><strong>${numberValue(peer.lossCount)}<small>轮</small></strong></div><div><span>同日涨停</span><strong>${numberValue(peer.commonCount)}<small>次</small></strong></div></div><div class="peer-records-heading">对比记录 · ${detail?.segments ? `${numberValue(detail.segments.length)} 组周期` : `${numberValue(entries.length)} 个关联日`}<span class="peer-scroll-hint"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v6"/><circle cx="12" cy="7" r=".8" fill="currentColor" stroke="none"/></svg>Ctrl＋滚轮横向浏览</span></div><div class="relation-scroll peer-comparison-records" role="region" aria-label="与${escapeHTML(peer.name)}的对比记录" tabindex="0">${records}</div>`;
}

function previewPeerList(view) {
  const rows = filteredRelationPeers(view);
  const arrow = $("next-date").innerHTML;
  const list = rows.slice(0, view.limit).map(peer => `<button type="button" class="history-peer" data-history-peer="${peer.code}"
      aria-haspopup="dialog" aria-controls="stock-preview-rounds"${view.peerCode === peer.code ? ' aria-current="true"' : ""}>
      <span><strong>${escapeHTML(peer.name)}</strong><small>${peer.code}</small>${latestLimitBadge(peer)}</span>
      <span>${peer.winCount}</span><span>${peer.lossCount}</span><span>${peer.commonCount}</span>${arrow}</button>`).join("");
  const more = rows.length > view.limit ? `<button type="button" class="history-more" data-history-more>继续显示 · 已显示 ${view.limit} / ${numberValue(rows.length)} 只</button>` : "";
  return `<div class="history-columns"><strong>关联股票 <small>${numberValue(rows.length)}</small></strong>${relationSortButtonsHTML(view)}</div>
    ${list || '<p class="history-message">没有匹配的关联股，可调整搜索或筛选条件。</p>'}${more}`;
}

function showPreviewComparison(preview, peer) {
  const panel = openPreviewHistoryPanel("历史关联对比",
    '<section class="relation-peer-main" aria-live="polite"></section>');
  const body = panel.querySelector("section");
  async function load() {
    body.innerHTML = peerComparisonHTML(peer, preview.row, null);
    const detail = await requestPeerComparison(preview.code, peer.code, "stock-preview-comparison")
      .catch(error => ({error: error.message}));
    if (detail && body.isConnected) body.innerHTML = peerComparisonHTML(peer, preview.row, detail);
  }
  body.onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    const {relationDate, relationCode, relationName, retryComparison} = button.dataset;
    if (retryComparison !== undefined) return load();
    if (relationDate) return openCycleDayDialog(relationDate, true, `${preview.row.name} · ${peer.name} · ${dateLabel(relationDate)}`);
    if (relationCode && relationCode !== preview.code) {
      closePreviewRound();
      openStockPreview({code: relationCode, name: relationName}, preview.day);
    }
  };
  return load();
}

function previewCycleList(data, current) {
  const rounds = new Map(data.relationships.competition.rounds.map(round => [round.date, round]));
  const labels = {win: "胜出", loss: "落后", together: "共同晋级", cutoff: "待确认",
    no_peers: "无同板对手", missing: "数据待补", unresolved: "未分胜负"};
  return data.cycles.map(cycle => {
    const days = cycle.dates.filter(date => rounds.has(date)).map(date => {
      const round = filteredPreviewRound(rounds.get(date));
      return `<button type="button" class="history-cycle-day" data-history-round="${date}" aria-haspopup="dialog" aria-controls="stock-preview-rounds"${date === current ? ' aria-current="date"' : ""}>
        <time>${dateLabel(date)}</time><span>${round.boards} 进 ${round.boards + 1}</span>
        <strong>${labels[round.outcome]}</strong>${$("next-date").innerHTML}</button>`;
    }).join("");
    const range = cycle.start === cycle.end ? "" : dateLabel(cycle.start) + " — " + dateLabel(cycle.end);
    return `<section class="history-cycle"><h4>${cycle.boards === 1 ? "首板" : cycle.boards + " 连板"}<span>${range}</span></h4>${days}</section>`;
  }).join("") || '<p class="history-message">暂无已收录的连板周期。</p>';
}

async function showPreviewHistory(preview, {refresh = false} = {}) {
  const panel = $("stock-preview-history");
  const view = preview.historyView ||= {};
  view.limit ||= 30;
  if (!refresh) closePreviewRound();
  view.mode ||= state.previewHistoryMode || "peers";
  const cycles = view.mode === "cycles";
  const key = !cycles && state.relationExcludeLatest ? "cut" : "full";
  const labels = {relation_exclude_st: "隐藏ST", relation_exclude_gem: "隐藏创业板",
    relation_exclude_bse: "屏蔽北交所", relation_exclude_latest: "剔除最新交易日"};
  const filters = STOCK_FILTERS.filter(([param]) => param.startsWith("relation_") && !(cycles && param === "relation_exclude_latest"))
    .map(([param, field]) => `<label class="hide-st-control"><input type="checkbox" data-history-filter="${param}" ${state[field] ? "checked" : ""}>${labels[param]}</label>`).join("");
  panel.innerHTML = `<div class="stock-preview-tabs history-modes" role="group" aria-label="历史视图">
      <button type="button" data-history-mode="peers" aria-pressed="${!cycles}">历史关联</button>
      <button type="button" data-history-mode="cycles" aria-pressed="${cycles}">逐轮竞争</button></div>
    <div class="history-tools">
      ${cycles ? '<strong id="history-cycle-count">连板周期</strong>' : `<label>${icons.search}<input type="search" aria-label="搜索关联股票" placeholder="名称 / 代码 / 首字母" value="${escapeHTML(view.relationQuery)}"></label>`}
      <button type="button" data-history-filters aria-expanded="${!!view.filters}" aria-controls="history-filters">筛选${$("next-date").innerHTML}</button></div>
    <div id="history-filters" ${view.filters ? "" : "hidden"}>${filters}</div>
    <p id="history-scope"></p><div id="history-results"><p class="history-message" role="status">正在读取历史记录…</p></div>`;
  const results = $("history-results");
  const scope = $("history-scope");
  const active = () => state.stockPreview === preview && preview.tab === "history" && results.isConnected;

  view.refreshList = null;
  panel.onchange = event => {
    const param = event.target.dataset.historyFilter;
    if (!param) return;
    const filter = STOCK_FILTERS.find(([key]) => key === param);
    rememberStockFilter(param, event.target.checked);
    const [, field, id] = filter;
    state[field] = event.target.checked;
    if (id && $(id)) $(id).checked = state[field];
    view.limit = 30;
    void showPreviewHistory(preview);
    panel.querySelector(`[data-history-filter="${param}"]`).focus({preventScroll: true});
  };
  panel.oninput = event => {
    if (event.target.type !== "search") return;
    view.relationQuery = event.target.value;
    view.limit = 30;
    closePreviewRound();
    view.refreshList?.();
  };
  panel.onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    const {historyMode, historyFilters, historyPeer, historyRound, historyMore, historyRetry, relationSort} = button.dataset;
    if (historyMode || historyRetry !== undefined) {
      if (historyMode) view.mode = state.previewHistoryMode = historyMode;
      void showPreviewHistory(preview);
      panel.querySelector('[aria-pressed="true"]').focus({preventScroll: true});
    } else if (historyFilters !== undefined) {
      view.filters = !view.filters;
      button.setAttribute("aria-expanded", String(view.filters));
      $("history-filters").hidden = !view.filters;
    } else if (historyRound) {
      results.querySelector("[aria-current]")?.removeAttribute("aria-current");
      view.roundDate = historyRound;
      button.setAttribute("aria-current", "date");
      showPreviewRound(preview, data, historyRound);
    } else if (historyPeer) {
      closePreviewRound();
      view.peerCode = historyPeer;
      button.setAttribute("aria-current", "true");
      const peer = view.relationPeers.find(row => row.code === historyPeer);
      return showPreviewComparison(preview, peer);
    } else if (relationSort || historyMore !== undefined) {
      closePreviewRound();
      if (relationSort) setRelationSort(relationSort, view);
      if (historyMore !== undefined) view.limit += 30;
      view.refreshList();
      const focus = relationSort ? `[data-relation-sort="${relationSort}"]` : "[data-history-more]";
      results.querySelector(focus)?.focus({preventScroll: true});
    }
  };
  const cached = view[key];
  let data = cached;
  if (!cached) {
    const url = `/api/stock?code=${preview.code}${key === "cut" ? "&exclude_latest=1" : ""}&compact=1`;
    try {
      data = await request(url, "stock-preview-history", {reuse: true});
    } catch {
      if (active()) scope.innerHTML = '历史记录读取失败 <button type="button" class="text-button" data-history-retry>重试</button>';
    }
  }
  if (!active() || !data) { results.replaceChildren(); return; }
  // Share the current profile across appearances without replacing historical names or dates.
  if (!cached && data.profiles) {
    const {competition, cooccurrences} = data.relationships;
    const attach = peers => {
      for (const peer of peers) Object.assign(peer, data.profiles[peer.code]);
    };
    attach(competition.wins);
    attach(competition.losses);
    attach(cooccurrences.rows);
    for (const round of competition.rounds) {
      attach(round.wins);
      attach(round.losses);
      attach(round.cohort);
    }
    const fields = ["tags", "tags_customized", "registered_provinces", "registered_province", "blacklisted"];
    for (const cycle of data.cycles) {
      for (const row of cycle.following_day.rows) {
        const profile = data.profiles[row.code];
        for (const field of fields) if (field in profile) row[field] = profile[field];
      }
    }
    delete data.profiles;
  }
  view[key] = data;
  const end = dateLabel(data.relationships.range_end);
  if (cycles) {
    $("history-cycle-count").textContent = `连板周期 · ${numberValue(data.cycles.length)} 个`;
    scope.textContent = `完整档案至 ${end} · 按本票晋级结果统计`;
    results.innerHTML = previewCycleList(data, view.roundDate);
    if (!cached && view.roundDate) {
      if (results.querySelector("[aria-current]")) showPreviewRound(preview, data, view.roundDate, true);
      else closePreviewRound();
    }
  } else {
    scope.textContent = `统计至 ${end} · 最新日涨停优先`;
    view.relationPeers = mergeRelationPeers(data.relationships, preview.code);
    view.refreshList = () => { results.innerHTML = previewPeerList(view); };
    view.refreshList();
    if (!cached && view.peerCode) {
      const peer = view.relationPeers.find(row => row.code === view.peerCode);
      if (peer) void showPreviewComparison(preview, peer);
      else closePreviewRound();
    }
  }
}

Object.assign(window, {showPreviewHistory, matchesPreviewRelationFilters: matchesRelationFilters});
})();

"use strict";

(() => {
async function refreshCycleLiveDay(source, area, channel) {
  const cycle = source?.cycles?.[0];
  if (cycle?.following_day?.status !== "cutoff" || cycle.end !== state.meta?.latest_date) return;
  const date = state.meta.live?.dates?.find(day => day > cycle.end);
  if (!date || (cycle.following_day.date && cycle.following_day.date !== date)) return;
  const column = area.querySelector("[data-following-date]");
  if (!column) return;
  const params = new URLSearchParams({date, sector: "0", exclude_st: "0", exclude_gem: "0", exclude_star: "0", exclude_bse: "0"});
  let data;
  try {
    data = await request(`/api/date?${params}`, channel);
  } catch {
    column.querySelector(".cycle-rounds-empty")?.replaceChildren("盘中梯队暂时无法读取。");
    return;
  }
  if (!data || !column.isConnected) return;
  const target = source.stock;
  const rows = data.rows.map(row => ({...row, is_target: row.code === target.code}));
  const scroller = column.parentElement;
  const top = column.querySelector(".competition-round-body").scrollTop;
  column.outerHTML = renderCycleColumn(cycle.boards + 1, {date, rows, status: data.provisional ? "live" : "ok"});
  scroller.lastElementChild.querySelector(".competition-round-body").scrollTop = top;
}

function compareRoundPeers(a, b) {
  return Number(!!b.is_target) - Number(!!a.is_target) || a.code.localeCompare(b.code);
}

function renderRoundOpponents(rows) {
  const tiers = new Map();
  for (const peer of rows) {
    const boards = Number(peer.boards) || 0;
    if (!tiers.has(boards)) tiers.set(boards, []);
    tiers.get(boards).push(peer);
  }
  const groups = [...tiers].sort(([a], [b]) => b - a).map(([boards, stocks]) => {
    const tierLabel = boards === 1 ? "首板" : boards > 0 ? `${numberValue(boards)} 板`
      : "板数待核实";
    const cards = prioritizeLatest(stocks.sort(compareRoundPeers)).map(renderRoundPeer).join("");
    return `<section class="round-cohort-group" data-boards="${boards}" aria-label="${tierLabel}"><h5>${tierLabel} <span>${numberValue(stocks.length)} 只</span></h5><div class="round-cohort-grid">${cards}</div></section>`;
  }).join("");
  const tierCount = tiers.size - Number(tiers.has(0));
  const summary = tierCount ? ` · ${tierCount} 个梯队` : "";
  return `<div class="round-opponents"><span>当日涨停 ${numberValue(rows.length)} 只${summary}</span>${groups}</div>`;
}

function renderCompetitionRounds({rounds, cycle, otherTiers}) {
  const count = cycle.boards + 1;
  const missingStart = cycle.boards - rounds.length;
  const columns = Array.from({length: cycle.boards}, (_, i) => {
    const round = rounds[i - missingStart];
    if (!round) return renderCycleColumn(i + 1, {status: "unknown"});
    const rows = [...round.cohort, ...(otherTiers?.get(round.date) || [])];
    return renderCycleColumn(i + 1, {date: round.date, rows, round});
  });
  columns.push(renderCycleColumn(count, cycle.following_day || {status: "cutoff"}));
  return `<section class="competition-rounds" aria-label="逐轮竞争">
    <div class="competition-rounds-heading"><h4>逐轮竞争</h4><span>共 ${numberValue(count)} 天</span>
      <div class="cycle-day-nav${count === 2 ? " two-days" : ""}">
        <button type="button" class="icon-button" data-cycle-step="-1" aria-label="向前查看一天" title="向前查看一天" disabled><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 6-6 6 6 6"/></svg></button>
        <button type="button" class="icon-button" data-cycle-step="1" aria-label="向后查看一天" title="向后查看一天"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m10 6 6 6-6 6"/></svg></button>
      </div>
    </div>
    <div class="competition-rounds-scroll" role="region" aria-label="全部逐轮竞争记录" tabindex="0">${columns.join("")}</div>
  </section>`;
}

function filteredPreviewRound(round) {
  // Use the archived evidence for the visible same-height peers in both views.
  const cohort = round.cohort.filter(matchesPreviewRelationFilters);
  if (cohort.length === round.cohort.length) return round;
  const wins = round.wins.filter(matchesPreviewRelationFilters), losses = round.losses.filter(matchesPreviewRelationFilters);
  const together = round.together_count ? cohort.filter(peer => !peer.is_target && peer.promotion_status === "advanced").length : 0;
  const outcome = cohort.length === 1 ? "no_peers"
    : ["missing", "cutoff"].includes(round.status) ? round.status
    : wins.length ? "win" : losses.length ? "loss" : together ? "together" : "unresolved";
  return {...round, cohort, wins, losses, together_count: together, outcome};
}

function renderCycleColumn(index, day) {
  const {date} = day;
  const rows = (day.rows || []).filter(matchesPreviewRelationFilters);
  const round = day.round && filteredPreviewRound(day.round);
  const following = !round && day.status !== "unknown";
  const stage = following ? "末板次日" : index === 1 ? "首板" : `${index} 板`;
  const dateText = date ? dateLabel(date) : following ? "下一交易日" : "日期待确认";
  const dateHTML = date && (round || day.status === "live" || day.status === "ok") ? relationDateButton(date) : dateText;
  const attributes = following ? `data-following-date="${escapeHTML(date || "")}"`
    : round ? `data-round-date="${escapeHTML(date)}" data-round-height="${round.boards}"` : "";
  let status = day.status === "live" ? "盘中暂定" : "";
  let description = following ? "仅展示当日梯队，不计入本周期胜负。" : "本轮涨停记录暂未收录。";
  if (round) {
    const labels = {win: "胜出 1 轮", loss: "落后 1 轮", together: "共同晋级", cutoff: "待后续结果", missing: "数据待补", no_peers: "无同级对手", unresolved: "未形成单方胜负"};
    status = `${round.boards} 进 ${round.boards + 1} · ${labels[round.outcome]}`;
    if (round.outcome === "win") description = `本票晋级 ${round.boards + 1} 板，涉及 ${round.wins.length} 只同板对手。`;
    else if (round.outcome === "loss") description = `本票次日未入池，${round.losses.length} 只同板对手晋级 ${round.boards + 1} 板。`;
    else if (round.outcome === "cutoff") description = "次日结果超出当前收录范围，暂不计胜负。";
    else if (round.outcome === "missing") description = "次日涨停池数据未确认，暂不计胜负。";
    else if (round.outcome === "no_peers") description = day.round.cohort.length > 1 ? "当前筛选下没有同板对手。" : "当天没有与本票板数相同的其他股票。";
    else if (round.outcome === "together") description = `本票与 ${round.together_count} 只同板对手共同晋级 ${round.boards + 1} 板。`;
    else if (round.cohort.some(member => member.promotion_status === "suspended")) description = "次日全天停牌的股票不计胜负，其他同板股票未形成单方晋级。";
    else description = "共同未入池或板数异常，不计胜负。";
  }
  const heading = `<header class="competition-round-heading">
    <strong>${stage}</strong><span class="competition-round-date">${dateHTML}</span>
    <span class="competition-round-status status-${escapeHTML(round?.outcome || day.status)}">${status}</span>
    <div class="competition-round-context"><span class="competition-round-description" title="${escapeHTML(description)}">${escapeHTML(description)}</span>${round && (round.wins.length || round.losses.length) ? verificationBadge() : ""}</div>
  </header>`;
  const empty = day.status === "cutoff" ? "等待下一交易日的涨停数据" : day.status === "missing" || day.status === "unknown" ? "当日梯队暂未收录"
    : day.rows?.length ? "当前筛选下没有涨停股票" : "当日暂无涨停股票";
  const body = rows.length ? renderRoundOpponents(rows) : `<p class="cycle-rounds-empty">${empty}</p>`;
  return `<article class="competition-round" data-cycle-column="${index}" ${attributes}>${heading}<div class="competition-round-body relation-scroll" role="region" aria-label="${stage} ${dateText} 涨停梯队" tabindex="0">${body}</div></article>`;
}

function renderStockCycles(data) {
  const cycles = data.cycles || [];
  const pending = data.cycle_verification_pending ? '<div class="empty-inline" role="status">正在核验历史停牌资料，当前周期待确认。</div>' : "";
  if (!cycles.length) return pending + emptyHTML("暂无连板周期", "已收录数据中没有这只股票的涨停周期。");
  const rounds = data.relationships?.competition?.rounds || [];
  // 同板股票已在每轮的 cohort 中，其他梯队复用同日涨停记录。
  const otherTiers = new Map(rounds.map(round => [round.date, []]));
  for (const peer of data.relationships?.cooccurrences?.rows || []) {
    for (const day of peer.dates) {
      if (day.peer_boards === day.target_boards) continue;
      otherTiers.get(day.date).push({ ...peer, name: day.peer_name || peer.name, boards: day.peer_boards });
    }
  }
  return pending + cycles.map(cycle => {
    const uncertain = cycle.clipped || cycle.start_known === false;
    const status = uncertain ? "周期边界待确认" : cycle.ongoing ? "" : cycle.end_known === true ? "已结束" : "后续状态待确认";
    const statusHTML = status ? `<span class="cycle-status ${cycle.ongoing ? "ongoing" : ""}" title="${escapeHTML(status)}">${escapeHTML(status)}</span>` : "";
    const count = Math.min(24, (cycle.dates || []).length || Number(cycle.boards) || 1);
    const dates = new Set(cycle.dates || []);
    const cycleRounds = rounds.filter(round => dates.size ? dates.has(round.date) : round.date >= cycle.start && round.date <= cycle.end)
      .sort((a, b) => a.date.localeCompare(b.date));
    return `<article class="cycle-card cycle-with-rounds" data-cycle-start="${escapeHTML(cycle.start)}"><div class="cycle-summary"><div class="cycle-head"><strong>${numberValue(cycle.boards)}<small>板</small></strong>${statusHTML}</div><div class="cycle-date">${escapeHTML(dateLabel(cycle.start))}<span>→</span>${escapeHTML(dateLabel(cycle.end))}</div><button type="button" class="button secondary cycle-day-button" data-cycle-day="${escapeHTML(cycle.start)}" data-cycle-start-known="${cycle.start_known === false ? "0" : "1"}"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10"/></svg>当天梯队数据</button><p class="cycle-height-label">周期内已收录的最高高度</p><div class="cycle-steps" aria-hidden="true">${Array.from({ length: count }, (_, index) => `<span class="cycle-step" style="height:${Math.min(28, 7 + index * (20 / count))}px"></span>`).join("")}</div>${cycle.note ? `<p class="cycle-note">${escapeHTML(cycle.note)}</p>` : ""}</div>${renderCompetitionRounds({rounds: cycleRounds, otherTiers, cycle})}</article>`;
  }).join("");
}

function handleRelationClick(event) {
  const step = event.target.closest("[data-cycle-step]");
  if (step) {
    const scroller = step.closest(".competition-rounds").querySelector(".competition-rounds-scroll");
    scroller.scrollBy({left: Number(step.dataset.cycleStep) * scroller.firstElementChild.offsetWidth, behavior: "smooth"});
    return;
  }
  const button = event.target.closest("button");
  if (!button) return;
  const {cycleDay, cycleStartKnown, relationDate, relationCode} = button.dataset;
  if (cycleDay) return openCycleDayDialog(cycleDay, cycleStartKnown !== "0",
    [state.stockPreview.row.name, cycleStartKnown === "0" ? "首个已收录日" : "首板日", dateLabel(cycleDay)].join(" · "));
  if (relationDate) return openCycleDayDialog(relationDate, true, `${state.stockPreview.row.name} · 逐轮竞争 · ${dateLabel(relationDate)}`);
  if (relationCode && relationCode !== state.stockPreview.code) {
    const day = state.stockPreview.day;
    closePreviewRound();
    return openStockPreview({code: relationCode, name: button.dataset.relationName}, day);
  }
}

function syncCycleNavigation(event) {
  const scroller = event.target;
  if (!scroller.matches(".competition-rounds-scroll")) return;
  const nav = scroller.previousElementSibling.querySelector(".cycle-day-nav");
  nav.firstElementChild.disabled = scroller.scrollLeft <= 1;
  nav.lastElementChild.disabled = scroller.scrollLeft + scroller.clientWidth >= scroller.scrollWidth - 1;
}

function closePreviewRound() {
  const panel = $("stock-preview-rounds");
  if (panel.hidden) return false;
  state.requests["stock-preview-comparison"]?.abort();
  state.requests["stock-preview-cycle-live"]?.abort();
  const view = state.stockPreview?.historyView;
  if (view) view.peerCode = view.roundDate = "";
  const current = $("stock-preview-history")?.querySelector("[aria-current]");
  current?.removeAttribute("aria-current");
  if (panel.contains(document.activeElement) || document.activeElement === document.body) {
    (current || $("stock-preview-tab-history"))?.focus({preventScroll: true});
  }
  $("main").inert = false;
  panel.hidden = true;
  panel.replaceChildren();
  return true;
}

function openPreviewHistoryPanel(title, content) {
  const panel = $("stock-preview-rounds");
  panel.innerHTML = `<header><h3 id="preview-history-title">${title}</h3>
    <button type="button" class="icon-button" aria-label="关闭${title}" title="关闭">${$("close-cycle-day").innerHTML}</button></header>${content}`;
  const close = panel.querySelector("header button");
  close.onclick = closePreviewRound;
  $("main").inert = true;
  panel.parentElement.onclick = event => {
    if (event.target === event.currentTarget) closePreviewRound();
  };
  panel.onkeydown = event => {
    if (event.key === "Escape" && !event.isComposing) {
      event.stopPropagation();
      closePreviewRound();
    }
  };
  panel.hidden = false;
  close.focus({preventScroll: true});
  return panel;
}

function showPreviewRound(preview, data, date, refresh = false) {
  let body = $("preview-stock-cycles");
  if (!body || refresh) {
    const panel = openPreviewHistoryPanel("连板周期与逐轮竞争",
      `<section id="preview-stock-cycles" class="stock-cycle-section" aria-label="${escapeHTML(preview.row.name)}的连板周期" tabindex="0">
        <p class="cycle-scope-note">${escapeHTML(data.relationships.competition.scope_note || "")}</p>
        <div class="cycle-grid">${renderStockCycles(data)}</div>
      </section>`);
    body = panel.querySelector("section");
    body.onclick = handleRelationClick;
    body.addEventListener("scroll", syncCycleNavigation, true);
    void refreshCycleLiveDay(data, body, "stock-preview-cycle-live");
  }
  body.querySelector('[aria-current="date"]')?.removeAttribute("aria-current");
  body.querySelector(`[data-round-date="${date}"]`)?.setAttribute("aria-current", "date");
  positionPreviewRound();
}

// 切换日期或改变中间区域宽度时，只移动弹窗内的两个滚动区域。
function positionPreviewRound() {
  const body = $("preview-stock-cycles");
  const day = body?.querySelector('[aria-current="date"]');
  if (!day) return;
  const card = day.closest(".cycle-card");
  day.parentElement.scrollLeft = (Number(day.dataset.cycleColumn) - 1) * day.offsetWidth;
  syncCycleNavigation({target: day.parentElement});
  body.scrollTop = card === body.querySelector(".cycle-card") ? 0
    : body.scrollTop + card.getBoundingClientRect().top - body.getBoundingClientRect().top - 12;
}

Object.assign(window, {closePreviewRound, openPreviewHistoryPanel, showPreviewRound, filteredPreviewRound});
new ResizeObserver(positionPreviewRound).observe(document.getElementById("stock-preview-rounds"));
})();

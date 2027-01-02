(() => {
  "use strict";
  const endpoint = "/api/stock-strong-links";
  const preference = "stock_preview_clue_tab";
  const tabs = [["code", "代码"], ["pinyin", "拼音"], ["region", "地区"], ["strong-links", "强关联"]];
  const mounts = new WeakMap();

  function alertIcon(code, inDialog) {
    return `<button type="button" class="shareholder-icon stock-strong-alert" data-strong-alert="${escapeHTML(code)}"
      aria-label="强关联股涨停，查看关联备注" aria-controls="${inDialog ? "stock-note-tooltip" : "stock-preview-clue-strong-links"}">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/></svg></button>`;
  }

  function renderDateCardAlerts(row, data = state.dateData, inDialog = false) {
    const active = inDialog ? data : state.strongLinkAlerts;
    const day = inDialog ? data?.day : data?.date || $("trade-date").value;
    const visible = (inDialog || active?.date === day) && active?.matches?.[row.code]?.length;
    return `<span data-card-alerts="${escapeHTML(row.code)}" data-alert-name="${escapeHTML(row.name)}">${visible ? alertIcon(row.code, inDialog) : ""}</span>`;
  }

  async function loadStrongLinkAlerts(ladder = null) {
    const day = ladder ? ladder.day : $("trade-date").value;
    if (!ladder && state.strongLinkAlerts?.date !== day) state.strongLinkAlerts = null;
    if (!day) return;
    const data = await request(`${endpoint}?${new URLSearchParams({date: day})}`,
      ladder ? "cycle-day-strong-links" : "strong-link-alerts", {reconnect: true}).catch(() => null);
    if (data?.date !== day) return;
    if (ladder) {
      if (state.cycleDayLadder !== ladder) return;
      ladder.matches = data.matches;
    } else {
      if (day !== $("trade-date").value) return;
      state.strongLinkAlerts = data;
    }
    const root = $(ladder ? "cycle-day-results" : "date-view");
    for (const slot of root.querySelectorAll("[data-card-alerts]")) {
      const code = slot.dataset.cardAlerts;
      const icon = slot.querySelector("[data-strong-alert]");
      if (!data.matches[code]?.length) {
        if (icon && state.noteTooltipAnchor === icon) hideStockNoteTooltip();
        icon?.remove();
      } else if (!icon) slot.insertAdjacentHTML("beforeend", alertIcon(code, !!ladder));
    }
  }

  function showAlert(button) {
    const dialog = button.closest("#cycle-day-dialog");
    const peers = (dialog ? state.cycleDayLadder : state.strongLinkAlerts)?.matches?.[button.dataset.strongAlert];
    if (!peers?.length) return;
    hideStockNoteTooltip();
    const tip = $("stock-note-tooltip");
    if (dialog && !dialog.contains(tip)) {
      dialog.append(tip);
      dialog.addEventListener("close", () => { hideStockNoteTooltip(); document.body.append(tip); }, {once: true});
    }
    state.noteTooltipAnchor = button;
    button.setAttribute("aria-describedby", tip.id);
    tip.innerHTML = peers.map(peer => `<section class="stock-strong-alert-peer">
      <header><strong>${escapeHTML(peer.name)}</strong><small>${escapeHTML(peer.code)}</small><span>强关联涨停</span></header>
      ${peer.notes.length ? `<div role="list">${peer.notes.map(note => `<div class="stock-note-tooltip-entry" role="listitem">
        ${note.note_date ? `<time datetime="${escapeHTML(note.note_date)}">${escapeHTML(note.note_date)}</time>` : ""}
        <div class="stock-note-tooltip-content">${StockStrongLinks.badge(note.direction)}${escapeHTML(note.content)}</div>
      </div>`).join("")}</div>` : '<p class="stock-note-tooltip-message">暂无关联备注</p>'}
    </section>`).join("");
    tip.hidden = false;
    tip.scrollTop = 0;
    positionStockNoteTooltip(button);
  }

  for (const kind of ["pointerover", "pointerout", "focusin", "focusout"]) {
    document.addEventListener(kind, event => {
      if (event.pointerType === "touch") return;
      const button = event.target.closest("[data-strong-alert]");
      if (!button || button.contains(event.relatedTarget)) return;
      if (kind === "pointerover" || kind === "focusin") showAlert(button);
      else if (state.noteTooltipAnchor === button) scheduleStockNoteTooltipHide();
    });
  }

  document.addEventListener("click", event => {
    const button = event.target.closest("[data-strong-alert]");
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    if (button.closest("#cycle-day-dialog")) return showAlert(button);
    const code = button.dataset.strongAlert, day = $("trade-date").value;
    const data = [state.dateData, currentDateBroken()?.data, currentDateDown()?.data];
    const stock = data.filter(item => item?.date === day).flatMap(item => [...(item.rows || []), ...(item.suspended_rows || [])])
      .find(row => row.code === code);
    hideStockNoteTooltip();
    openStockPreview(stock || {code, name: button.closest("[data-card-alerts]").dataset.alertName}, day, "strong-links");
  }, true);

  function renderPeer(stock, group, links) {
    const code = escapeHTML(stock.code);
    const suffix = group === "pinyin" ? nameInitials(stock) : group === "code" ? codeDigits(stock) : "";
    const strong = links?.has(String(stock.code));
    const css = [strong && "stock-preview-strong-peer", stock.blacklisted && "blacklisted-stock"].filter(Boolean).join(" ");
    return `<button type="button" data-stock-preview-clue="${code}" class="${css}">
      <strong>${escapeHTML(stock.name)}</strong><small${suffix ? ` title="完整代码 ${code}"` : ""}>${suffix || code}</small>
      ${stockBoardBadge(stock, true, true)}${strong ? '<span class="stock-preview-strong-label">强关联</span>' : ""}
      ${stock.blacklisted ? renderStockBlacklistBadge() : ""}</button>`;
  }

  function renderGroups(rows, counts, selected, group) {
    const {columns, unknown} = buildIndustryColumns(rows, counts || {}, group);
    const groups = columns.filter(({labels, stocks}) => labels[0] !== unknown && stocks.length > 1 &&
      stocks.some(stock => stock.code === selected.code));
    return groups.map(({labels, stocks}) => {
      const peers = stocks.filter(stock => stock.code !== selected.code).sort((a, b) => (b.boards ?? 0) - (a.boards ?? 0));
      const label = escapeHTML(labels[0]);
      return `<details class="stock-preview-clue-group" data-stock-preview-clue-group="${group}:${label}" open>
        <summary><h5>${label}<small>${peers.length} 只</small></h5></summary>
        <ul class="stock-preview-clue-list">${peers.map(peer =>
          `<li>${renderPeer(peer, group, selected.strongLinks)}</li>`).join("")}</ul>
      </details>`;
    }).join("") || '<p class="stock-preview-clue-state">当日暂无同组股票</p>';
  }

  function linkDetails(peer) {
    const caps = stockCardMarketCapsHTML(peer);
    const time = escapeHTML(peer.first_time || "");
    const board = peer.boards > 0 ? stockBoardBadge(peer, true) : "";
    const sealTime = time ? `<time class="stock-first-time" datetime="${time}" title="首次涨停时间">${time}</time>` : "";
    const seal = board || sealTime ? `<div class="stock-strong-link-seal">${board}${sealTime}</div>` : "";
    const meta = caps || seal ? `<div class="industry-stock-meta">${caps ? `<span>市值</span>${caps}` : ""}${seal}</div>` : "";
    return `${meta}<div class="stock-tags">${stockCardTagsHTML(peer)}</div>`;
  }


  function mountPreviewGroups(container, selected) {
    const {code, day, row} = selected;
    const prior = mounts.get(container);
    const restore = selected.clueTab || PersonalPreferences.read(preference);
    const initial = tabs.some(([key]) => key === restore) ? restore : "code";
    if (prior?.selected === selected && prior.panel.isConnected && prior.code === code && prior.day === day) {
      prior.show(initial);
      prior.paint();
      return;
    }
    prior?.events.abort();
    const events = new AbortController();
    const listen = (type, handler) => container.addEventListener(type, handler, {signal: events.signal});
    container.innerHTML = `<div class="stock-preview-tabs stock-preview-clue-tabs" role="tablist" aria-label="线索分类">
      ${tabs.map(([key, title]) => `<button type="button" role="tab" id="stock-preview-clue-tab-${key}"
        data-stock-preview-clue-tab="${key}" aria-controls="stock-preview-clue-${key}">${title}</button>`).join("")}
      </div>
      ${tabs.map(([key]) => `<section id="stock-preview-clue-${key}" class="stock-preview-section stock-preview-clue-category"
        role="tabpanel" aria-labelledby="stock-preview-clue-tab-${key}" tabindex="0" hidden
        ${key === "code" ? 'title="比较代码后四位和后三位，X 表示不同的一位。悬停代码可查看完整六位。"' : ""}>
        ${key === "strong-links" ? "<div data-stock-strong-links></div>" : '<p class="stock-preview-clue-state" role="status">正在读取当日同组股票…</p>'}
      </section>`).join("")}`;
    const panel = container.querySelector("[data-stock-strong-links]");
    const buttons = [...container.querySelectorAll("[data-stock-preview-clue-tab]")];
    const panels = [...container.querySelectorAll('[role="tabpanel"]')];
    const requested = new Set();
    let pool, poolRead = 0;
    const active = () => panel.isConnected && !events.signal.aborted;

    function paint() {
      const group = selected.clueTab;
      if (!active() || !pool || group === "strong-links") return;
      const section = container.querySelector(`#stock-preview-clue-${group}`);
      const closed = new Set(Array.from(section.querySelectorAll("details:not([open])"), item => item.dataset.stockPreviewClueGroup));
      const rows = [...(pool.rows || [])];
      const index = rows.findIndex(stock => stock.code === code);
      if (index < 0) rows.push(selected.row);
      else rows[index] = {...rows[index], ...selected.row};
      section.innerHTML = pool.previewStatus ? `<p class="stock-preview-clue-state" role="status">${escapeHTML(pool.previewStatus)}</p>`
        : renderGroups(rows, pool.tag_board_counts, selected, group);
      for (const group of section.querySelectorAll("details")) {
        if (closed.has(group.dataset.stockPreviewClueGroup)) group.open = false;
      }
    }

    async function collectCaps() {
      if (selected.clueTab !== "strong-links" || !selected.strongLinks) return;
      const missing = [...selected.strongLinks.values()]
        .filter(peer => !(peer.total_market_cap > 0) && !requested.has(peer.code)).map(peer => peer.code);
      for (let i = 0; i < missing.length; i += 100) {
        const batch = missing.slice(i, i + 100);
        batch.forEach(key => requested.add(key));
        const params = new URLSearchParams({date: day, codes: batch.join(","), free_float: "1"});
        const result = await request(`/api/date/market-caps?${params}`, `strong-link-caps-${code}-${batch[0]}`,
          {reconnect: true}).catch(() => null);
        if (!active() || result?.date !== day) return;
        for (const [key, quote] of Object.entries(result.quotes)) {
          const peer = selected.strongLinks.get(key);
          if (!peer || (peer.close > 0 && Math.round(peer.close * 100) !== Math.round(quote.close * 100))) continue;
          Object.assign(peer, quote);
          panel.querySelector(`[data-strong-peer="${key}"] .stock-strong-link-details`).innerHTML = linkDetails(peer);
        }
      }
    }

    function show(key, remember = false) {
      selected.clueTab = key;
      if (remember) PersonalPreferences.write(preference, key);
      buttons.forEach((button, i) => {
        const current = button.dataset.stockPreviewClueTab === key;
        button.setAttribute("aria-selected", String(current));
        button.tabIndex = current ? 0 : -1;
        panels[i].hidden = !current;
      });
      if (key === "strong-links") void collectCaps();
      else paint();
    }

    async function readPool() {
      const ladder = selected.clueLadder;
      const params = ladder ? new URLSearchParams(ladder.query) : getDateQuery();
      params.set("date", day);
      const query = String(params);
      params.set("sector", "0");
      const read = ++poolRead;
      const caps = state.meta?.capabilities;
      const sources = [
        ["up", {data: !state.dateQuery || state.dateQuery === query ? state.dateData : null}],
        ["down", currentDateDown()],
        ["broken", currentDateBroken()],
      ];
      const lists = await Promise.all(sources.map(async ([kind, entry]) => {
        if (caps?.["limit_" + kind] === false) return;
        if (ladder) {
          if (kind === ladder.pool) return ladder.data;
        } else {
          if (entry?.data?.date === day && !entry.data.previewStatus) return entry.data;
          if (entry?.pending && entry.query === query && state.tab === "date") return;
        }
        const path = kind === "up" ? `/api/date?${params}&seals=defer-all` : `/api/date/limit-${kind}?${query}`;
        return request(path, "preview-groups-" + kind, {reuse: true, reconnect: true}).catch(() => null);
      }));
      if (!active() || read !== poolRead) return;
      const available = lists.filter(data => data?.date === day && data.records_available !== false);
      // 同一代码只进组一次。收盘涨跌停状态优先于盘中炸板记录。
      const stocks = new Map();
      for (const data of available) {
        for (const stock of [...(data.rows || []), ...(data.suspended_rows || [])]) {
          if (!stocks.has(stock.code)) stocks.set(stock.code, stock);
        }
      }
      pool = available.length ? {rows: [...stocks.values()], tag_board_counts: available[0].tag_board_counts}
        : {previewStatus: lists.find(data => data?.date === day && data.coverage_note)?.coverage_note || "当日同组股票暂时无法读取"};
      paint();
    }

    async function save(payload) {
      const result = await request(endpoint, `stock-strong-links-save-${code}`, {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({...payload, date: day})});
      if (!result) throw new Error("请求已中断，请重新读取。");
      void loadStrongLinkAlerts();
      if (state.cycleDayLadder) void loadStrongLinkAlerts(state.cycleDayLadder);
      return result;
    }

    mounts.set(container, {panel, events, selected, code, day, show, paint, readPool});
    selected.strongLinks = null;
    show(initial);
    void readPool();
    StockStrongLinks.mount(panel, {
      code,
      load: () => request(`${endpoint}?${new URLSearchParams({code, date: day})}`, "stock-preview-strong-links", {reconnect: true}),
      search: async q => (await request(`/api/stocks?${new URLSearchParams({q})}`, `stock-strong-links-search-${code}`))?.rows || [],
      save,
      renderPeer(peer) {
        const bond = peer.has_convertible_bond ? '<span class="stock-blacklist-badge stock-bond-badge" title="可转债正股">债</span>' : "";
        const initials = nameInitials(peer);
        return `<button type="button" class="stock-strong-link-peer" data-stock-preview-clue="${escapeHTML(peer.code)}">
          <strong>${escapeHTML(peer.name)}</strong></button>${bond}${peer.blacklisted ? renderStockBlacklistBadge() : ""}
          <small dir="ltr">${escapeHTML(peer.code)}${initials ? ` · ${initials}` : ""}</small>`;
      },
      renderDetails: linkDetails,
      renderNotes: StockStrongLinks.renderNotes,
      editNotes: (peer, id, done) => StockStrongLinks.editNotes(selected, peer, save, done),
      onChange(rows) {
        selected.strongLinks = new Map(rows.map(item => [item.code, item]));
        paint();
        void collectCaps();
      },
    });

    listen("click", event => {
      const tab = event.target.closest("[data-stock-preview-clue-tab]");
      if (tab) return show(tab.dataset.stockPreviewClueTab, true);
      const key = event.target.closest("[data-stock-preview-clue]")?.dataset.stockPreviewClue;
      if (!key) return;
      const peer = pool?.rows?.find(stock => stock.code === key)
        || selected.strongLinks?.get(key);
      if (peer) openStockPreview(peer, day, selected.clueTab);
    });
    listen("keydown", event => {
      const tab = event.target.closest("[data-stock-preview-clue-tab]");
      if (!tab || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const i = buttons.indexOf(tab);
      const next = event.key === "Home" ? buttons[0] : event.key === "End" ? buttons.at(-1)
        : buttons[(i + (event.key === "ArrowLeft" ? -1 : 1) + buttons.length) % buttons.length];
      show(next.dataset.stockPreviewClueTab, true);
      next.focus({preventScroll: true});
    });
    for (const type of ["pointerover", "pointerout", "focusin", "focusout"]) {
      listen(type, event => {
        if (event.pointerType === "touch") return;
        const key = event.target.closest("[data-stock-preview-clue]")?.dataset.stockPreviewClue;
        if (!key || key === event.relatedTarget?.closest?.("[data-stock-preview-clue]")?.dataset.stockPreviewClue) return;
        for (const peer of container.querySelectorAll(`[data-stock-preview-clue="${CSS.escape(key)}"]`)) {
          peer.classList.toggle("stock-preview-clue-hovered", type === "pointerover" || type === "focusin");
        }
      });
    }
  }

  function refreshPreviewGroups(day) {
    if (!day || state.stockPreview?.day !== day || state.stockPreview.clueLadder) return;
    const view = mounts.get($("stock-preview-clues"));
    if (view?.selected === state.stockPreview) void view.readPool();
  }

  Object.assign(globalThis, {mountPreviewGroups, refreshPreviewGroups, renderDateCardAlerts, loadStrongLinkAlerts});
})();

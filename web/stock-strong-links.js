(() => {
  const mounted = new WeakSet();
  const escape = value => String(value ?? "").replace(/[&<>"']/g, character =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[character]);

  function stockMarkup(stock) {
    return `<strong>${escape(stock.name)}</strong><small>${escape(stock.code)}</small>`;
  }

  function peerMarkup(peer, renderNotes, renderPeer, renderDetails) {
    const notes = peer.notes || [];
    return `<li class="stock-strong-link${peer.blacklisted ? " blacklisted-stock" : ""}" data-strong-peer="${escape(peer.code)}">
      <div class="stock-strong-link-heading">
        <h5>${renderPeer(peer)}</h5>
        <div class="stock-strong-link-actions">
          <button class="stock-strong-link-action" type="button" data-strong-action="notes" aria-haspopup="dialog" aria-label="${escape(peer.name)} 备注" title="添加或编辑关联备注">备注</button>
          <button class="stock-strong-link-action" type="button" data-strong-action="remove" aria-label="移除${escape(peer.name)}">移除</button>
        </div>
      </div>
      <div class="stock-strong-link-details matrix-stock-details">${renderDetails(peer)}</div>
      <div class="stock-strong-link-notes">${notes.length ? renderNotes(notes) : ""}</div>
    </li>`;
  }

  function mount(container, {code, load, search, save, onChange, renderNotes, editNotes, renderPeer, renderDetails}) {
    if (mounted.has(container)) return;
    mounted.add(container);
    const searchId = `stock-strong-search-${code}`, resultsId = `stock-strong-results-${code}`;
    container.classList.add("stock-preview-strong-links");
    container.innerHTML = `<div class="stock-strong-link-heading">
      <h4 aria-live="polite" aria-atomic="true">关联股 <span data-strong-count></span></h4>
      <button class="button secondary small" type="button" data-strong-action="toggle-search" aria-expanded="false" aria-controls="${searchId}" disabled><span aria-hidden="true">＋</span>添加股票</button>
    </div>
    <div class="stock-strong-link-picker" id="${searchId}" hidden>
      <input type="search" placeholder="名称 / 代码 / 首字母" aria-label="搜索关联股票" autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="${resultsId}">
      <ul class="stock-strong-link-results" id="${resultsId}" role="listbox" aria-label="可添加的关联股票" hidden></ul>
      <p class="stock-preview-empty" data-strong-search-status role="status" hidden></p>
    </div>
    <p class="stock-preview-empty" data-strong-status role="status">正在读取强关联…</p>
    <p class="stock-strong-link-error" data-strong-error role="alert" hidden></p>
    <button class="stock-strong-link-action" type="button" data-strong-action="retry-load" hidden>重新读取</button>
    <ul class="stock-strong-link-list" data-strong-list aria-label="关联股"></ul>`;

    const toggle = container.querySelector('[data-strong-action="toggle-search"]');
    const retry = container.querySelector('[data-strong-action="retry-load"]');
    const picker = container.querySelector(".stock-strong-link-picker");
    const input = picker.querySelector("input"), options = picker.querySelector("ul");
    const searchStatus = picker.querySelector("[data-strong-search-status]");
    const status = container.querySelector("[data-strong-status]");
    const error = container.querySelector("[data-strong-error]");
    const list = container.querySelector("[data-strong-list]");
    const count = container.querySelector("[data-strong-count]");
    let rows = new Map(), matches = [], active = -1, searchRevision = 0, timer, saving = false;

    function message(value, failure = "") {
      status.textContent = value;
      status.hidden = !value;
      error.textContent = failure;
      error.hidden = !failure;
    }

    function accept(response) {
      if (!response) throw new Error("请求已中断，请重试。");
      const previous = rows;
      // Note and removal responses contain only the relationship fields.
      rows = new Map(response.rows.map(peer => [peer.code, {...previous.get(peer.code), ...peer}]));
      count.textContent = rows.size;
      const existing = new Map(Array.from(list.children, card => [card.dataset.strongPeer, card]));
      for (const [peerCode, card] of existing) {
        if (!rows.has(peerCode)) card.remove();
      }
      for (const [peerCode, peer] of rows) {
        const card = existing.get(peerCode);
        const prior = previous.get(peerCode);
        if (!card) list.insertAdjacentHTML("beforeend", peerMarkup(peer, renderNotes, renderPeer, renderDetails));
        else if (prior.name !== peer.name) card.outerHTML = peerMarkup(peer, renderNotes, renderPeer, renderDetails);
        else if (JSON.stringify(prior.notes) !== JSON.stringify(peer.notes)) {
          card.querySelector(".stock-strong-link-confirm")?.remove();
          const notes = peer.notes || [];
          card.querySelector(".stock-strong-link-notes").innerHTML = notes.length ? renderNotes(notes) : "";
        }
      }
      onChange?.([...rows.values()]);
    }

    async function read() {
      message("正在读取强关联…");
      retry.hidden = true;
      try {
        const response = await load();
        if (!container.isConnected) return;
        accept(response);
        toggle.disabled = false;
        message(rows.size ? "" : "暂无强关联股票");
      } catch (failure) {
        if (!container.isConnected) return;
        message("", failure.message || "暂时无法读取强关联。");
        retry.hidden = false;
      }
    }

    function paintMatches(items, hint = "") {
      matches = items;
      active = -1;
      options.innerHTML = matches.map((stock, index) => `<li id="${resultsId}-${index}" role="option" aria-selected="false" data-strong-option="${index}">${stockMarkup(stock)}</li>`).join("");
      options.hidden = !matches.length;
      input.setAttribute("aria-expanded", String(Boolean(matches.length)));
      input.removeAttribute("aria-activedescendant");
      searchStatus.textContent = hint;
      searchStatus.hidden = !hint;
    }

    function closePicker() {
      searchRevision++;
      clearTimeout(timer);
      input.value = "";
      paintMatches([]);
      picker.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
    }

    function queueSearch(immediate = false) {
      const revision = ++searchRevision, query = input.value.trim();
      clearTimeout(timer);
      paintMatches([], query ? "正在查询…" : "");
      if (!query) return;
      timer = setTimeout(async () => {
        try {
          const stocks = await search(query);
          if (revision !== searchRevision || !container.isConnected) return;
          const available = stocks.filter(stock => stock.code !== code && !rows.has(stock.code)).slice(0, 6);
          paintMatches(available, available.length ? "" : "暂无可添加的股票");
        } catch {
          if (revision === searchRevision && container.isConnected) paintMatches([], "查询失败，请重试");
        }
      }, immediate ? 0 : 180);
    }

    async function mutate(peerCode, action) {
      if (saving) return false;
      saving = true;
      message("正在保存…");
      container.setAttribute("aria-busy", "true");
      try {
        const payload = {code, peer_code: peerCode, action};
        if (action === "remove") payload.note_versions = rows.get(peerCode).notes.map(note => [note.id, note.revision]);
        const response = await save(payload);
        if (!container.isConnected) return false;
        accept(response);
        message(rows.size ? "" : "暂无强关联股票");
        return true;
      } catch (failure) {
        if (container.isConnected) {
          message("", failure.message || "保存失败，请重试。");
          retry.hidden = failure.status !== 409 || failure.storageChanged;
        }
        return false;
      } finally {
        saving = false;
        container.removeAttribute("aria-busy");
      }
    }

    async function selectStock(index) {
      const stock = matches[index];
      if (!stock || saving) return;
      if (await mutate(stock.code, "add")) {
        closePicker();
        toggle.focus({preventScroll: true});
      }
    }

    input.addEventListener("input", () => queueSearch());
    input.addEventListener("keydown", event => {
      if (event.isComposing) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        closePicker();
        toggle.focus({preventScroll: true});
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (active >= 0 || matches.length === 1) void selectStock(Math.max(0, active));
        else if (!matches.length) queueSearch(true);
      } else if (matches.length && ["ArrowDown", "ArrowUp"].includes(event.key)) {
        event.preventDefault();
        active = active < 0 ? (event.key === "ArrowUp" ? matches.length - 1 : 0)
          : (active + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length;
        Array.from(options.children).forEach((option, index) => option.setAttribute("aria-selected", String(active === index)));
        input.setAttribute("aria-activedescendant", options.children[active].id);
      }
    });

    container.addEventListener("click", async event => {
      if (saving) return;
      const option = event.target.closest("[data-strong-option]");
      if (option) return void selectStock(Number(option.dataset.strongOption));
      const button = event.target.closest("[data-strong-action]");
      if (!button) return;
      const action = button.dataset.strongAction;
      if (action === "retry-load") return void read();
      if (action === "toggle-search") {
        if (picker.hidden) {
          picker.hidden = false;
          toggle.setAttribute("aria-expanded", "true");
          input.focus();
        } else closePicker();
        return;
      }
      const card = button.closest("[data-strong-peer]"), peer = rows.get(card.dataset.strongPeer);
      if (action === "notes") {
        editNotes(peer, null, response => {
          if (container.isConnected) accept(response);
        });
      } else if (action === "remove" && peer.notes?.length) {
        card.querySelector(".stock-strong-link-confirm")?.remove();
        card.insertAdjacentHTML("beforeend", `<div class="stock-strong-link-confirm">
          <p>移除后，该股票的关联备注也会删除。</p>
          <div class="stock-strong-link-actions">
            <button class="button secondary small" type="button" data-strong-action="cancel-remove">取消</button>
            <button class="button secondary small" type="button" data-strong-action="confirm-remove">确认移除</button>
          </div>
        </div>`);
        card.querySelector('[data-strong-action="cancel-remove"]').focus();
      } else if (action === "cancel-remove") {
        card.querySelector(".stock-strong-link-confirm").remove();
        card.querySelector('[data-strong-action="remove"]').focus();
      } else if (action === "remove" || action === "confirm-remove") {
        if (await mutate(peer.code, "remove")) toggle.focus({preventScroll: true});
      }
    });

    void read();
  }

  globalThis.StockStrongLinks = {mount};
})();

(() => {
  const directions = {guide: "指引", guided: "被指引", mutual: "相互指引"};

  function badge(key) {
    return Object.hasOwn(directions, key)
      ? `<span class="strong-note-badge ${key}">${directions[key]}</span>` : "";
  }

  function renderNotes(entries) {
    return entries.map(note => `<div class="stock-preview-note-entry">
      ${note.note_date ? `<time datetime="${escapeHTML(note.note_date)}">${escapeHTML(note.note_date)}</time>` : ""}
      <p class="stock-preview-note">${badge(note.direction)}${escapeHTML(note.content)}</p>
    </div>`).join("");
  }

  // The preview edits relationship notes only. The stock editor remains dedicated
  // to ordinary stock notes and tags, which have a different revision history.
  function editNotes({row, day}, peer, save, onSaved) {
    const dialog = document.createElement("dialog");
    dialog.className = "strong-notes-dialog";
    dialog.setAttribute("aria-labelledby", "strong-notes-title");
    const current = row.name || row.code;
    const names = {guide: `${current} 指引 ${peer.name}`, guided: `${peer.name} 指引 ${current}`,
      mutual: `${current} 与 ${peer.name} 相互指引`};
    dialog.innerHTML = `<header>
      <div><h3 id="strong-notes-title">关联备注</h3><p>${escapeHTML(current)} / ${escapeHTML(peer.name)}</p></div>
      <button class="button secondary small" type="button" data-strong-close>关闭</button>
    </header>
    <form>
      <div class="strong-note-controls">
        <fieldset class="strong-note-direction" aria-label="指引方向">
          ${Object.entries(directions).map(([value, label]) => `<label title="${escapeHTML(names[value])}">
            <input type="radio" name="direction" value="${value}"><span>${label}</span></label>`).join("")}
        </fieldset>
        <input type="date" name="note_date" aria-label="备注日期">
      </div>
      <p class="strong-note-hint" role="status"></p>
      <textarea name="content" aria-label="关联备注内容" maxlength="5000" rows="3" placeholder="记录两只股票的关联，也可以只选择指引方向"></textarea>
      <div class="strong-note-footer">
        <button class="stock-strong-link-action" type="button" data-strong-cancel hidden>取消编辑</button>
        <button class="button primary small" type="submit">添加备注</button>
      </div>
    </form>
    <p class="stock-strong-link-error" role="alert" hidden></p>
    <div class="strong-note-undo" hidden><span>已删除关联备注</span>
      <button class="stock-strong-link-action" type="button" data-strong-undo>撤销</button></div>
    <section class="strong-note-history" aria-label="已有备注"></section>`;
    const form = dialog.querySelector("form"), fields = form.elements;
    const history = dialog.querySelector(".strong-note-history"), notice = dialog.querySelector('[role="alert"]');
    const hint = dialog.querySelector(".strong-note-hint"), undo = dialog.querySelector(".strong-note-undo");
    const cancel = dialog.querySelector("[data-strong-cancel]"), submit = form.querySelector('[type="submit"]');
    let entries = peer.notes || [], editing = null, deleted = null, saving = false;

    function paint() {
      history.innerHTML = entries.map(entry => `<div data-link-note="${entry.id}">
        ${renderNotes([entry])}
        <div class="stock-strong-link-actions">
          <button type="button" class="stock-strong-link-action" data-strong-edit>编辑</button>
          <button type="button" class="stock-strong-link-action" data-strong-delete>删除</button>
        </div></div>`).join("");
    }

    function explain() {
      hint.textContent = names[fields.direction.value] || "指引方向以左侧股票为准，备注对两只股票都可见。";
    }

    function edit(entry) {
      editing = entry;
      form.reset();
      if (entry?.direction) fields.direction.value = entry.direction;
      fields.note_date.value = entry ? entry.note_date || "" : day;
      fields.content.value = entry?.content || "";
      cancel.hidden = !entry;
      submit.textContent = entry ? "保存修改" : "添加备注";
      notice.hidden = true;
      explain();
      fields.content.focus();
    }

    async function write(action, entry, values = {}) {
      if (saving) return;
      saving = true;
      notice.hidden = true;
      const inputs = dialog.querySelectorAll("button,input,textarea");
      inputs.forEach(control => control.disabled = true);
      try {
        const result = await save({action, code: row.code, peer_code: peer.code, note_id: entry?.id,
          revision: entry?.revision, ...values});
        const linked = result?.rows.find(item => item.code === peer.code);
        if (!linked) throw new Error("该强关联已变更，请重新读取。");
        entries = linked.notes;
        onSaved(result);
        if (action === "delete_note") deleted = {id: entry.id, revision: result.undo_revision};
        if (action === "restore_note") deleted = null;
        undo.hidden = !deleted;
        paint();
        if (action === "add_note" || action === "update_note" || editing?.id === entry?.id) edit(null);
      } catch (error) {
        notice.textContent = error.message || "关联备注保存失败，请重试。";
        notice.hidden = false;
      } finally {
        inputs.forEach(control => control.disabled = false);
        saving = false;
      }
    }

    form.addEventListener("change", explain);
    form.addEventListener("submit", event => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(form));
      if (!values.direction && !values.content.trim()) {
        notice.textContent = "请选择指引方向或填写关联备注。";
        notice.hidden = false;
        return;
      }
      void write(editing ? "update_note" : "add_note", editing, values);
    });
    form.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing && (event.ctrlKey || event.metaKey)) form.requestSubmit();
    });
    cancel.addEventListener("click", () => edit(null));
    undo.querySelector("button").addEventListener("click", () => write("restore_note", deleted));
    history.addEventListener("click", event => {
      const card = event.target.closest("[data-link-note]");
      if (!card || saving) return;
      const entry = entries.find(note => String(note.id) === card.dataset.linkNote);
      if (event.target.closest("[data-strong-edit]")) edit(entry);
      if (event.target.closest("[data-strong-delete]")) void write("delete_note", entry);
    });
    dialog.querySelector("[data-strong-close]").addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", event => { if (saving) event.preventDefault(); });
    dialog.addEventListener("close", () => dialog.remove(), {once: true});
    document.body.append(dialog);
    paint();
    dialog.showModal();
    edit(null);
  }

  Object.assign(globalThis.StockStrongLinks, {badge, renderNotes, editNotes});
})();

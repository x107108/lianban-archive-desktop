"use strict";

const $ = (id) => document.getElementById(id);
const state = { meta: null, tab: "date", grouping: "industry", industryLayout: "vertical", searchDefaultSort: "time", excludeST: false, excludeGEM: false, excludeSTAR: true, excludeBSE: true, relationExcludeST: false, relationExcludeGEM: false, relationExcludeBSE: true, relationExcludeLatest: false, dateData: null, stockData: null, selectedStock: null, suggestions: [], suggestionIndex: -1, retry: null, requests: {}, relationPeers: [], relationPeerCode: "", relationQuery: "", relationSort: "commonCount", relationSortDirection: "desc" };
const markets = { sh: "沪市主板", sz: "深市主板", gem: "创业板", star: "科创板", bj: "北交所", SH: "沪市主板", SZ: "深市主板", GEM: "创业板", STAR: "科创板", BJ: "北交所" };
const icons = { search: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/></svg>', calendar: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="5" width="16" height="16" rx="2"/><path d="M4 10h16M8 3v4m8-4v4m-8 7 2 2 4-4"/></svg>', arrow: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12h16m-6-6 6 6-6 6"/></svg>' };

function escapeHTML(value) { return String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char])); }
function textValue(value) { return value === undefined || value === null || value === "" ? "—" : String(value); }
const numberFormats = new Map();
function numberValue(value, digits = 0) {
  if (value === undefined || value === null || value === "" || !Number.isFinite(Number(value))) return "—";
  if (!numberFormats.has(digits)) numberFormats.set(digits, new Intl.NumberFormat("zh-CN", {minimumFractionDigits: digits, maximumFractionDigits: digits}));
  return numberFormats.get(digits).format(Number(value));
}
const RECENT_STOCKS_KEY = "recent_stocks";
const RECENT_TREND_TARGETS_KEY = "recent_trend_targets";
const RELATION_HEIGHT_KEY = "relation_height";
const SEARCH_DEFAULT_SORT_KEY = "search_default_sort";
function normalizeRelationHeight(value) {
  const height = Number(value);
  return String(value ?? "").trim() && Number.isFinite(height) ? Math.min(1600, Math.max(600, Math.round(height))) : 880;
}
function readRelationHeight() {
  return normalizeRelationHeight(PersonalPreferences.read(RELATION_HEIGHT_KEY));
}
function applyRelationHeight(value, remember = true) {
  const height = normalizeRelationHeight(value);
  $("relation-height").value = String(height);
  $("stock-relations").style.setProperty("--relation-height", `${height}px`);
  if (remember) PersonalPreferences.write(RELATION_HEIGHT_KEY, height);
}
function normalizeRecentStocks(items) {
  return PersonalPreferences.normalizeRecentStocks(items);
}
function readRecentStocks(key = RECENT_STOCKS_KEY) {
  return PersonalPreferences.read(key) || [];
}
function rememberRecentStock(key, stock, previous = []) {
  const recent = normalizeRecentStocks([stock, ...readRecentStocks(key), ...previous]);
  PersonalPreferences.write(key, recent);
  return recent;
}
function renderRecentStocks() {
  $("recent-stock-list").innerHTML = (state.recentStocks || []).map(stock => `<button type="button" class="recent-stock" data-recent-code="${escapeHTML(stock.code)}" data-recent-name="${escapeHTML(stock.name)}" title="${escapeHTML(stock.name)} ${escapeHTML(stock.code)} · 查看历史">${escapeHTML(stock.name)}</button>`).join("") || '<span class="recent-stocks-empty">暂无记录</span>';
}
function rememberStock(stock) {
  state.recentStocks = rememberRecentStock(RECENT_STOCKS_KEY, stock, state.recentStocks);
  renderRecentStocks();
}
function marketValue(value) { return markets[value] || textValue(value); }
function dateLabel(value) { return value ? String(value).replaceAll("-", ".") : "—"; }
function latestLimitUp(row) { return state.latestLimitUps?.has(String(row.code)) || false; }
function prioritizeLatest(rows, historicalOnly = false) {
  return [...rows].sort((a, b) => Number(latestLimitUp(b) && (!historicalOnly || b.date !== state.meta?.latest_date)) - Number(latestLimitUp(a) && (!historicalOnly || a.date !== state.meta?.latest_date)));
}
function latestLimitBadge(row) {
  return limitBadgeHTML(state.meta?.latest_date, state.latestLimitUps?.get(String(row.code)));
}
function limitBadgeHTML(day, boards, provisional = false) {
  if (!day || boards == null) return "";
  const date = escapeHTML(dateLabel(day));
  const label = provisional ? "涨停（暂定）" : "涨停";
  return `<span class="latest-limit-badge" title="最新交易日 ${date} ${label} · ${numberValue(boards)} 板">${date.slice(5)} ${label}</span>`;
}
function latestPriorityNote(pinned = true, {date = state.meta?.latest_date, provisional = false} = {}) {
  return date ? `<span class="latest-priority-note"><i aria-hidden="true"></i>${escapeHTML(dateLabel(date))} 涨停${provisional ? "（暂定）" : ""}股票高亮${pinned ? "置顶" : ""}</span>` : "";
}
function stockCardLimitPool() {
  const confirmed = state.meta?.latest_date || "";
  const live = state.meta?.live?.date || "";
  return live > confirmed ? {date: live, limits: state.liveLimitUps, provisional: true}
    : {date: confirmed, limits: state.latestLimitUps, provisional: false};
}
function stockCardPriorityNote(day, pool) {
  return day !== pool.date && pool.limits?.size ? latestPriorityNote(false, pool) : "";
}
function updateStockCardHighlights(container, day) {
  const pool = stockCardLimitPool();
  for (const card of container.querySelectorAll("[data-highlight-latest]")) {
    const boards = day === pool.date ? undefined : pool.limits?.get(card.dataset.cardCode);
    const marker = limitBadgeHTML(pool.date, boards, pool.provisional);
    card.classList.toggle("latest-limit-up", Boolean(marker));
    if (card.dataset.highlightLatest === "compact" || card.dataset.pendingCard != null) continue;
    const previous = card.querySelector(".latest-limit-badge");
    if (previous?.outerHTML === marker) continue;
    previous?.remove();
    if (marker) {
      const slot = card.querySelector("[data-stock-highlight-slot]");
      if (slot) slot.insertAdjacentHTML("afterbegin", marker);
      else card.firstElementChild.insertAdjacentHTML("afterend", marker);
    }
    if (card.classList.contains("blacklisted-stock")) syncStockBlacklistBadge(card);
  }
  const note = container.querySelector("[data-stock-card-priority-note]");
  if (note) note.innerHTML = stockCardPriorityNote(day, pool);
}
function debounce(fn, delay = 250) { let timer; return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), delay); }; }
function emptyHTML(title, description, icon = "search") { return `<div class="empty-state">${icons[icon]}<h4>${escapeHTML(title)}</h4><p>${escapeHTML(description)}</p></div>`; }
function loadingHTML() { return $("loading-placeholder")?.innerHTML || '<div class="loading-state" aria-label="正在加载"><div class="skeleton-line"></div><div class="skeleton-line"></div><div class="skeleton-line"></div></div>'; }

async function request(path, channel, {reuse = false, reconnect = false, onReadRetry, onCached, prefetch = false, ...options} = {}) {
  state.requests[channel]?.abort();
  const controller = new AbortController();
  state.requests[channel] = controller;
  const timeout = setTimeout(() => controller.abort("timeout"), 30000);
  try {
    const route = path.split("?")[0];
    const read = (!options.method || options.method === "GET") && path.startsWith("/api/") &&
      !["/api/meta", "/api/stocks", "/api/settings/storage"].includes(route);
    const local = state.meta?.capabilities?.personal_preferences;
    // The tooltip and editor read the same complete stock profile.
    // Drafts live separately. Only confirmed saves may replace its snapshot.
    const profile = local && (route === "/api/stock-note" || route === "/api/stock-tags");
    if (profile) reuse = true;
    const pages = profile || (read && (reuse || local)) ? (state.queryPages ||= new Map()) : null;
    const {storage_id, storage_revision} = state.meta || {};
    const keyFor = url => JSON.stringify([storage_id, storage_revision, reuse && !profile ? channel : null, url]);
    let key = keyFor(path);
    const memory = read && pages?.get(key);
    if (memory) {
      pages.delete(key);
      pages.set(key, memory);
      if (prefetch) return memory.data;
      if (local && reuse) onCached?.(memory.data, memory.validatedAt);
    }
    let cache = null, cached = null;
    if (read && state.meta && !local && typeof caches !== "undefined") {
      try {
        cache = await caches.open("lianban-query-v1");
        if (!memory) cached = await cache.match(path);
      } catch { /* Storage restrictions must not prevent a normal query. */ }
    }
    const headers = { Accept: "application/json", ...options.headers };
    if (options.method === "POST" && state.meta?.storage_id) headers["X-Archive-Id"] = state.meta.storage_id;
    if (memory?.etag || cached) headers["If-None-Match"] = memory?.etag || cached.headers.get("ETag");
    if (prefetch) options.priority = "low";
    if (profile) options.priority = "high";
    const {response, data: result, copy, raw} = await fetchQueryJson(path, {...options, signal: controller.signal, headers, cache: "no-store"},
      {cache, reconnect, onReadRetry, keepText: pages && !reuse});
    if (controller.signal.aborted) controller.signal.throwIfAborted();
    // Don't roll a completed save back when an earlier GET arrives late.
    if (profile && read && pages.has(key) && pages.get(key) !== memory) return pages.get(key).data;
    if (response.status === 304 && memory) {
      memory.validatedAt = Date.now();
      return reuse ? memory.data : JSON.parse(memory.raw);
    }
    const stored = response.status === 304 && cached;
    const data = stored ? await cached.json() : result;
    const etag = (stored || response).headers.get("ETag");
    if (!stored && !response.ok) throw Object.assign(new Error(data?.error || data?.message || `服务器返回 ${response.status}`),
      {status: response.status, storageChanged: Boolean(data?.storage_changed)});
    if (!data) throw new Error("服务器未返回有效的数据。");
    if (local && !read && path === "/api/blacklist") {
      const tagKey = keyFor(`/api/stock-tags?code=${data.code}`);
      const tags = state.queryPages?.get(tagKey);
      if (tags) state.queryPages.set(tagKey, {...tags, etag: null, data: {...tags.data, blacklisted: data.action === "add"}});
    }
    if (local && !read && (profile || route === "/api/blacklist" || route.startsWith("/api/tag-"))) {
      for (const [id, entry] of state.queryPages || []) {
        if (entry.route === "/api/date") entry.validatedAt = null;
        if (route.startsWith("/api/tag-") && entry.route === "/api/stock-tags") state.queryPages.delete(id);
      }
    }
    if (pages && !controller.signal.aborted) {
      if (!read) key = keyFor(`${route}?code=${data.code}`);
      pages.delete(key);
      // Some sidebar values have no validator. Show the last good response
      // while fetching a fresh one, without persisting it outside this tab.
      if (etag || !read || (local && reuse && onCached && route !== "/api/date")) {
        const headers = (stored || response).headers;
        const bytes = Number(headers.get("X-Uncompressed-Length") || headers.get("Content-Length")) || raw?.length || 0;
        pages.set(key, reuse ? {route, etag, bytes, data, validatedAt: etag ? Date.now() : null} : {etag, bytes, raw});
        let size = 0;
        for (const entry of pages.values()) size += entry.bytes;
        for (const [oldest, entry] of pages) {
          if (pages.size <= 80 && size <= 40 * 1024 * 1024) break;
          size -= entry.bytes;
          pages.delete(oldest);
        }
      }
    }
    if (cache && !stored) {
      try {
        if (copy) {
          await cache.put(path, copy);
          const keys = await cache.keys();
          if (keys.length > 12) await cache.delete(keys[0]);
        } else await cache.delete(path);
      } catch { /* Quota limits leave the freshly fetched result usable. */ }
    }
    return data;
  } catch (error) {
    if (controller.signal.reason === "timeout") throw new Error("查询时间超过 30 秒，请稍后重新加载。");
    if (error.name === "AbortError") return null;
    throw error;
  } finally { clearTimeout(timeout); }
}

async function fetchQueryJson(path, options, {cache, reconnect, onReadRetry, keepText} = {}) {
  const {signal} = options;
  // A local service restart can take longer than the two short editor retries.
  const delays = options.method && options.method !== "GET" ? [] :
    reconnect ? [1000, 2000, 4000, 5000] : onReadRetry ? [1000, 3000] : [];
  for (let attempt = 0; ; attempt++) {
    signal.throwIfAborted();
    try {
      const response = await fetch(path, options);
      if (keepText && response.ok && response.headers.get("ETag")) {
        const raw = await response.text();
        return {response, raw, data: JSON.parse(raw)};
      }
      const copy = cache && response.ok && response.headers.get("ETag") ? response.clone() : null;
      const data = response.status === 304 ? null : await response.json().catch(error => {
        signal.throwIfAborted();
        if (delays.length && response.ok && error.name === "TypeError") throw error;
        return null;
      });
      if (attempt >= delays.length || ![502, 503, 504].includes(response.status)) return {response, data, copy};
    } catch (error) {
      if (!delays.length || signal.aborted || error.name !== "TypeError") throw error;
      if (attempt >= delays.length) throw new Error("与本地服务的连接中断，请重新读取。");
    }
    signal.throwIfAborted();
    onReadRetry?.(attempt + 1);
    await new Promise(resolve => {
      const finish = () => {
        clearTimeout(timer);
        signal.removeEventListener("abort", finish);
        resolve();
      };
      const timer = setTimeout(finish, delays[attempt]);
      signal.addEventListener("abort", finish, {once: true});
    });
  }
}

function showError(error, retry) { $("error-message").textContent = error.message || "无法连接本地服务，请确认服务正在运行。"; $("error-banner").hidden = false; state.retry = retry; }
function clearError() { $("error-banner").hidden = true; state.retry = null; }
function renderPreferenceStatus(error, retry) {
  $("preference-status").hidden = !error;
  $("preference-message").textContent = error?.message || "";
  $("retry-preferences").textContent = error?.status === 409 ? "刷新页面" : "重试同步";
  $("retry-preferences").onclick = error?.status === 409 ? reloadChangedArchive : retry || null;
}
function setStats(id, values = {}) { $(id).querySelectorAll("[data-stat]").forEach((element) => { element.textContent = numberValue(values[element.dataset.stat]); }); }
function updateQueryStickyOffset() {
  const query = $("stock-sticky");
  const offset = query.getBoundingClientRect().height + (parseFloat(getComputedStyle(query).top) || 0);
  document.documentElement.style.setProperty("--query-sticky-bottom", `${Math.ceil(offset)}px`);
}
function updateURL({replace = false} = {}) {
  const params = new URLSearchParams();
  const queryDate = state.tab === "intraday" ? state.intradayDate
    : ["date", "stock"].includes(state.tab) ? $("trade-date").value : "";
  if (queryDate) params.set("date", queryDate);
  if (state.tab === "intraday") {
    params.set("view", "intraday");
    if (state.intradayPane === "compare") params.set("minute_tab", "compare");
    if (state.minuteCompareCodes?.length) params.set("minute_compare", state.minuteCompareCodes.join(","));
    if (state.minuteHiddenCodes?.size) params.set("minute_hidden", [...state.minuteHiddenCodes].join(","));
    if (state.minuteSectorCodes?.length) params.set("minute_sectors", state.minuteSectorCodes.join(","));
    if (state.minuteMatchDate === queryDate && (state.minuteCompareCodes?.length || state.minuteHiddenCodes?.size)) params.set("minute_match", "1");
  }
  if (state.tab === "stock" && state.selectedStock) {
    params.set("code", state.selectedStock.code);
  }
  if (state.tab === "blacklist") params.set("view", "blacklist");
  if (state.tab === "settings") params.set("view", "settings");
  if (state.tab === "abnormal") abnormalPage.urlParams(params);
  if (state.tab === "seven") params.set("view", "777");
  if (state.tab === "validation") {
    params.set("view", "validation");
    window.ModelValidation.urlParams(params);
  }
  if (state.tab === "tags") { params.set("view", "tags"); if (state.tagManagerName) params.set("tag", state.tagManagerName); }
  if (state.tab === "date") {
    const grouping = ["region", "pinyin", "code"].includes(state.grouping) ? state.grouping : null;
    if (state.industryLayout === "horizontal") {
      params.set("layout", "horizontal");
      if (grouping) params.set("grouping", grouping);
    } else if (grouping) params.set("layout", grouping);
  }
  const url = `${location.pathname}${params.size ? `?${params}` : ""}`;
  if (url === `${location.pathname}${location.search}`) return;
  if (replace) history.replaceState(null, "", url);
  else history.pushState(null, "", url);
}

const STOCK_FILTERS = [
  ["exclude_st", "excludeST", "exclude-st"], ["exclude_gem", "excludeGEM", "exclude-gem"],
  ["exclude_star", "excludeSTAR", "exclude-star", true],
  ["exclude_bse", "excludeBSE", "exclude-bse", true],
  ["relation_exclude_st", "relationExcludeST", "relation-exclude-st"],
  ["relation_exclude_gem", "relationExcludeGEM", "relation-exclude-gem"],
  ["relation_exclude_bse", "relationExcludeBSE", "relation-exclude-bse", true],
  ["relation_exclude_latest", "relationExcludeLatest", "relation-exclude-latest"],
];
const SEVEN_FILTERS = [["seven_st", "seven-exclude-st"], ["seven_gem", "seven-exclude-gem"], ["seven_bse", "seven-exclude-bse"]];
const STOCK_FILTER_PREFIX = "limit-up-archive.stock-filter.";

function stockDetailHref(day, code) {
  return `?${new URLSearchParams({date: day, code})}`;
}

function sharedStockFilterEnabled(value) {
  return value?.split(":", 1)[0] === "1";
}

function readStockFilter(param, legacyValue, defaultChecked = false) {
  const legacyChecked = legacyValue === "1" ? true : legacyValue === "0" ? false : undefined;
  const saved = PersonalPreferences.read(param);
  if (saved !== undefined) return saved;
  if (!PersonalPreferences.local && legacyChecked !== undefined) rememberStockFilter(param, legacyChecked);
  return legacyChecked ?? defaultChecked;
}

function rememberStockFilter(param, checked) {
  PersonalPreferences.write(param, checked);
}

function syncStockFilter(event) {
  if (PersonalPreferences.local || !state.meta || !event.key?.startsWith(STOCK_FILTER_PREFIX)) return;
  const filter = STOCK_FILTERS.find(([param]) => event.key === STOCK_FILTER_PREFIX + param);
  if (!filter) return;
  applySharedStockFilter(filter, event.newValue === null ? (filter[3] ?? false) : sharedStockFilterEnabled(event.newValue));
}
function applySharedStockFilter([param, field, id], checked) {
  const changed = state[field] !== checked;
  $(id).checked = checked;
  const relation = param.startsWith("relation_");
  if (changed && relation && state.tab === "stock") setRelationFilters({replace: true});
  else {
    state[field] = checked;
    if (changed && !relation && state.tab === "date") {
      loadDate({quiet: true});
    }
  }
}

function setView(view, update = true) {
  if (state.tab !== view) {
    if (state.stockPreview) closeStockPreview(false);
    if (state.tab === "abnormal") abnormalPage.leave();
    if (state.tab === "validation") window.ModelValidation.leave();
    if (state.tab === "seven") stopSevenCharts();
    ["date", "stock", "blacklist", "intraday", "tags", "seven"].filter(channel => channel !== view).forEach(channel => state.requests[channel]?.abort());
    if (view !== "date") {
      if (state.dateSectorTimer) clearTimeout(state.dateSectorTimer);
      state.dateSector = null;
      state.requests["date-sector"]?.abort();
      state.requests["date-down"]?.abort();
      if (state.dateDown?.pending) state.dateDown = {...state.dateDown, pending: false};
      state.requests["date-broken"]?.abort();
      if (state.dateBroken?.pending) state.dateBroken = {...state.dateBroken, pending: false};
    }
    if (view !== "tags") { state.requests["tag-members"]?.abort(); state.requests["tag-manager-search"]?.abort(); }
    if (view !== "intraday") {
      state.requests["minute-tag-groups"]?.abort();
      if (typeof stopMinuteTimelineCollection === "function") stopMinuteTimelineCollection(false);
      Object.keys(state.requests).filter(channel => channel.startsWith("minute-compare-") || channel.startsWith("minute-sector-")).forEach(channel => state.requests[channel]?.abort());
    }
  }
  state.tab = view;
  document.documentElement.classList.toggle("stock-mode", view === "stock");
  $("stock-summary").hidden = view !== "stock";
  if (view !== "stock") { state.requests.comparison?.abort(); state.requests.relations?.abort(); }
  const blacklist = view === "blacklist";
  const tags = view === "tags";
  const minutes = view === "intraday";
  const seven = view === "seven";
  const validation = view === "validation";
  const settings = view === "settings";
  const abnormal = view === "abnormal";
  const separate = validation || blacklist || minutes || tags || seven || settings || abnormal;
  $("free-notice").hidden = settings;
  $("stock-sticky").hidden = separate;
  $("date-view").hidden = view !== "date";
  $("stock-view").hidden = view !== "stock";
  $("blacklist-view").hidden = !blacklist;
  $("tag-management-view").hidden = !tags;
  $("intraday-view").hidden = !minutes;
  $("seven-view").hidden = !seven;
  $("model-validation-view").hidden = !validation;
  $("settings-view").hidden = !settings;
  $("abnormal-view").hidden = !abnormal;
  $("search-workspace").hidden = separate;
  $("archive-range").hidden = separate;
  const title = validation ? "榜单验证" : seven ? "777" : tags ? "标签管理" : minutes ? "股票分时" : blacklist ? "黑名单" : settings ? "设置" : abnormal ? "异动提醒" : "";
  $("page-title").textContent = title || "连板档案";
  $("page-description").hidden = settings;
  $("page-description").textContent = validation ? "查看早盘换手板和午盘涨停前三的次日晋级率，与同日同板数的其他股票对照。" : seven ? "按七板当天倒序查看历史连板，收录封住七板和七板当天破板。" : tags ? "查看全部标签，管理所属股票，统一改名与合并。" : minutes ? "查看沪深主板和创业板的分时、成交量与竞价，对比不同股票的走势。" : blacklist ? "管理你的黑名单股票，名单中的每一只都持续有效。" : abnormal ? "查看异动披露、临界价格与重点监控名单。" : "从交易日看市场高度，从个股看连板轨迹。";
  $("breadcrumb-page").textContent = title || "历史连板";
  Object.entries({"nav-search": !separate, "nav-blacklist": blacklist, "nav-intraday": minutes,
    "nav-tags": tags, "nav-seven": seven, "nav-validation": validation, "nav-settings": settings, "nav-abnormal": abnormal}).forEach(([id, active]) => {
    $(id).classList.toggle("active", active);
    if (active) $(id).setAttribute("aria-current", "page"); else $(id).removeAttribute("aria-current");
  });
  if (separate) {
    state.requests.search?.abort();
    state.requests["stock-resolve"]?.abort();
    hideSuggestions();
  } else {
    state.requests["blacklist-search"]?.abort();
    hideBlacklistSuggestions();
  }
  $("stock-query-button").disabled = false;
  clearError();
  if (minutes) setIntradayPane(state.intradayPane || "mainboard", false);
  if (update) updateURL();
}

function setIntradayPane(pane, update = true) {
  state.intradayPane = pane === "compare" ? "compare" : "mainboard";
  const comparison = state.intradayPane === "compare";
  $("minute-toolbar").hidden = comparison;
  $("intraday-mainboard-panel").hidden = comparison;
  $("intraday-comparison-panel").hidden = !comparison;
  ["intraday-mainboard-tab", "intraday-comparison-tab"].forEach((id, index) => {
    const active = comparison === Boolean(index);
    $(id).setAttribute("aria-selected", String(active));
    $(id).setAttribute("tabindex", active ? "0" : "-1");
  });
  $("page-title").textContent = comparison ? "走势对比" : "股票分时";
  $("breadcrumb-page").textContent = comparison ? "走势对比" : "股票分时";
  $("page-description").textContent = comparison ? "框选一段分时，查找同步、先后与反向变化。" : "查看沪深主板和创业板的分时、成交量与竞价，对比股票和板块指数的走势。";
  if (comparison && typeof intradayComparisonUI !== "undefined") intradayComparisonUI.syncContext();
  if (update) updateURL();
}

function sevenChartHTML(day, limit) {
  const points = day.open_price > 0 && day.points[0][0] > 0 ? [[0, day.open_price], ...day.points] : day.points;
  const changes = points.map(([, price]) => price / day.previous_close - 1);
  const upper = Math.max(limit, ...changes);
  const lower = Math.min(-upper, ...changes);
  const y = change => (7 + (upper - change) / (upper - lower) * 64).toFixed(2);
  let lastSlot = null;
  const path = points.map(([slot], i) => {
    const command = lastSlot === null || slot - lastSlot > (day.interval || 1) ? "M" : "L";
    lastSlot = slot;
    return `${command}${(4 + slot / 240 * 152).toFixed(2)},${y(changes[i])}`;
  }).join(" ");
  return `<svg class="seven-chart" viewBox="0 0 160 78" role="img" aria-label="${escapeHTML(day.date)} 分时涨幅，范围 ${numberValue(lower * 100, 2)}% 至 ${numberValue(upper * 100, 2)}%">
    <title>${escapeHTML(day.minute_source)}${day.open_price > 0 ? ` · 09:30 开盘 ${numberValue(day.open_price, 2)} 元（${escapeHTML(day.opening_source)}）` : day.points[0][0] > 0 ? " · 开盘价暂缺" : ""}${day.status === "partial" ? " · 部分分钟缺失" : ""}</title>
    <path class="seven-grid" d="M4,7H156 M4,71H156 M80,7V71"/>
    <path class="seven-reference" d="M4,${y(0)}H156"/>
    <path class="seven-price" d="${path}"/>
  </svg>`;
}

function renderMinuteReplayCell(day, {label = "", limit = 0.1, terminal = "", final = false} = {}) {
  const date = `<time>${escapeHTML(day?.date || "—")}</time>`;
  const interim = day?.pct_change == null && day?.intraday_pct_change != null;
  const change = day?.pct_change ?? day?.intraday_pct_change;
  const quote = change == null ? "" : `<span class="${change >= 0 ? "seven-up" : "seven-down"}">${change > 0 ? "+" : ""}${numberValue(change, 2)}%</span>`;
  const unavailable = !day ? "板次记录缺失" : day.status === "halted" ? "停牌" : "分时暂缺";
  const chart = day?.points?.length ? sevenChartHTML(day, limit) : `<div class="seven-missing">${unavailable}</div>`;
  const interval = day?.interval === 5 ? "5 分钟" : day?.status === "partial" ? "部分缺失" : "";
  return `<div class="seven-day${final ? " seven-final" : ""}"><div class="seven-day-head">${label ? `<strong>${escapeHTML(label)}</strong>` : date}${interim ? "" : quote}</div>
    ${label ? date : ""}${chart}
    <div class="seven-axis">${day?.points?.length ? `<span>09:30</span><span>${interval}</span><span>15:00</span>` : ""}</div>
    ${interim ? `<small class="seven-opening">截至 ${escapeHTML(day.last_minute || minuteSlotLabel(day.points.at(-1)[0], false))} ${quote}</small>` : ""}
    ${terminal ? `<small class="seven-opening">${escapeHTML(terminal)}</small>` : day?.open_times > 0 ? `<small class="seven-opening">开板 ${numberValue(day.open_times)} 次</small>` : ""}</div>`;
}

function renderSevenStockMetadata(stock) {
  const tags = stockTags(stock).map(tag => `<span class="stock-tag">${escapeHTML(tag)}</span>`).join("");
  return `<div class="stock-tags">${tags || '<span class="stock-tag-empty">暂无标签</span>'}</div>
    <div class="stock-note-row" data-note-code="${escapeHTML(stock.code)}">${renderStockNote(stock)}</div>`;
}

const sevenTerminalLabels = {broken: "收盘破板", reset: "连板中断", unsealed: "收盘未封板"};
function renderSevenDays(run) {
  let limit = 0.1;
  return run.days.map((day, i) => {
    const terminal = sevenTerminalLabels[day?.terminal] || (i === 6 && run.outcome === "broken" ? "收盘破板" : "");
    const label = i === 0 ? "首板" : `${i + 1}板${day?.terminal ? "晋级日" : ""}`;
    const change = day?.pct_change;
    if (day?.boards > 0 && change > 0) {
      limit = day.close > day.previous_close ? day.close / day.previous_close - 1 : change / 100;
    }
    return renderMinuteReplayCell(day, {label, limit, terminal, final: i === 6 || Boolean(terminal)});
  });
}

function renderSevenRun(run, lazy, compact) {
  const start = run.days[0]?.date;
  const lastDay = run.days.at(-1);
  const ending = run.outcome === "broken" ? "broken" : lastDay.terminal;
  const end = ending ? lastDay.date : null;
  const height = run.days.length === 7 ? "七板" : `${run.days.length}板`;
  const outcome = ending ? {broken: "破板", reset: "未晋级", unsealed: "未封板"}[ending]
    : run.days.length === 7 && run.outcome === "resealed" ? "回封" : "封住";
  const boards = compact ? "" : lazy
    ? '<div class="seven-day" data-seven-pending style="min-height:165px"><span class="seven-missing">正在读取分时…</span></div>'
    : renderSevenDays(run).join("");
  return `<article class="seven-run" aria-label="${escapeHTML(run.name)} ${escapeHTML(start || "首板待核")} 至 ${escapeHTML(end || "待确认")}">
    <header class="seven-stock">
      <button type="button" class="stock-name-button" data-preview-date="${escapeHTML(lastDay.date)}" data-seven-code="${escapeHTML(run.code)}">${escapeHTML(run.name)}</button>
      <span>${escapeHTML(run.code)} · ${escapeHTML(marketValue(run.market))}</span>
      <strong class="seven-outcome${ending ? " broken" : ""}" title="${escapeHTML(lastDay.date)}${ending ? ` · ${sevenTerminalLabels[ending]}` : ""}">${height}${outcome}</strong>
      <span class="seven-range">${start ? `<time title="首板日期">${escapeHTML(start)}</time>` : "首板待核"}
        <span>至 ${end ? `<time title="${sevenTerminalLabels[ending]}日期">${escapeHTML(end)}</time>` : "待确认"}</span></span>
      ${renderSevenStockMetadata(run)}
    </header>${boards}</article>`;
}

function updateSevenScrollbar() {
  if (state.tab !== "seven") return;
  const scroll = $("seven-scroll"), bar = $("seven-scrollbar");
  bar.hidden = scroll.scrollWidth <= scroll.clientWidth;
  if (!bar.hidden) {
    bar.firstElementChild.style.width = `${scroll.scrollWidth}px`;
    bar.scrollLeft = scroll.scrollLeft;
  }
}

function renderSevenTypes(data) {
  $("seven-types-sample").textContent = `每个板数统计 ${numberValue(data.total)} 个周期`;
  const renderRows = labels => Object.entries(labels).map(([type, label]) => {
    const cells = data.board_types.map(counts => {
      const count = counts[type];
      const ratio = data.total ? `${numberValue(count / data.total * 100, 1)}%` : "—";
      return `<td title="${count} / ${data.total} 个周期">${ratio}</td>`;
    }).join("");
    return `<tr${type === "opened" ? ' class="seven-opened-row"' : ""}><th scope="row">${label}</th>${cells}</tr>`;
  }).join("");
  $("seven-types-body").innerHTML = renderRows({one_price: "一字板", t_shape: "T 字板", intraday: "盘中封板", opened: "盘中曾开板"});
  $("seven-types-extra").innerHTML = renderRows({broken: "收盘破板", unknown: "待核实"});
  $("seven-types").hidden = $("seven-types-disclosure").getAttribute("aria-expanded") !== "true";
}

function stopSevenCharts() {
  state.sevenChartObserver?.disconnect();
  state.sevenChartObserver = null;
  state.sevenMinutes?.abort();
  state.sevenMinutes = null;
}

async function showSevenRows(items, signal) {
  const details = state.sevenDetails;
  const keys = items.flatMap(([, run]) => !details || details.has(run) ? []
    : run.days.filter(Boolean).map(day => `${run.code}:${day.date}`));
  const charts = {};
  try {
    for (let i = 0; i < keys.length; i += 200) {
      const {response, data} = await fetchQueryJson("/api/seven-boards/charts?keys=" + keys.slice(i, i + 200).join(","),
        {signal, cache: "no-store"});
      if (!response.ok || !data?.charts) throw new Error("分时读取失败");
      Object.assign(charts, data.charts);
    }
  } catch {
    if (signal.aborted) return;
    for (const [row, run] of items) {
      const slot = row.querySelector("[data-seven-pending]");
      slot.innerHTML = '<button class="button secondary small">重试读取分时</button>';
      slot.firstElementChild.onclick = () => {
        slot.textContent = "正在读取分时…";
        void showSevenRows([[row, run]], signal);
      };
    }
    return;
  }
  if (signal.aborted) return;
  for (const [row, run] of items) {
    if (details && !details.has(run)) {
      const days = run.days.map(day => {
        if (!day) return null;
        const {pct_change, ...minute} = charts[`${run.code}:${day.date}`];
        return {...day, ...minute, pct_change: day.terminal === "unsealed" ? pct_change : day.pct_change};
      });
      details.set(run, {...run, days});
    }
    const full = details?.get(run) || run;
    row.querySelector("[data-seven-pending]").outerHTML = renderSevenDays(full).join("");
  }
}

function renderSevenRows(cycles) {
  const runs = $("seven-runs");
  const compact = $("seven-scroll").classList.contains("is-compact");
  stopSevenCharts();
  const lazy = !compact && typeof IntersectionObserver === "function";
  runs.style.setProperty("--seven-columns", Math.max(7, ...cycles.map(run => run.days.length)));
  runs.innerHTML = cycles.map(run => renderSevenRun(run, lazy, compact)).join("")
    || emptyHTML("暂无七板记录", "当前筛选条件下没有可核验的七板周期。");
  updateSevenScrollbar();
  if (!lazy) return;

  const rows = [...runs.querySelectorAll(".seven-run")];
  state.sevenMinutes = new AbortController();
  const {signal} = state.sevenMinutes;
  const pending = new Map(rows.map((row, index) => [row, cycles[index]]));
  const observer = new IntersectionObserver(entries => {
    if (signal.aborted) return;
    const visible = [];
    for (const entry of entries) {
      if (!entry.isIntersecting || !pending.has(entry.target)) continue;
      visible.push([entry.target, pending.get(entry.target)]);
      observer.unobserve(entry.target);
      pending.delete(entry.target);
    }
    if (visible.length) void showSevenRows(visible, signal);
  }, {rootMargin: "320px 0px"});
  for (const row of rows) observer.observe(row);
  state.sevenChartObserver = observer;
}

function visibleSevenCycles() {
  const data = state.sevenData, year = state.sevenYear;
  return year ? data.rows.filter(run => run.days[0]?.date.startsWith(year)) : data.rows;
}

function bindSevenSearch() {
  const field = $("seven-search"), list = $("seven-suggestions");
  let matches = [], current = 0;
  function close() {
    list.hidden = true;
    field.setAttribute("aria-expanded", "false");
    field.removeAttribute("aria-activedescendant");
  }
  function select(index) {
    const match = matches[index];
    field.value = match.name;
    close();
    const row = $("seven-runs").children[match.index];
    row.classList.add("is-located");
    $("seven-scroll").scrollLeft = 0;
    row.querySelector("[data-seven-code]").focus({preventScroll: true});
    row.scrollIntoView({block: "center", inline: "nearest", behavior: "instant"});
  }
  field.addEventListener("input", () => {
    $("seven-runs").querySelector(".is-located")?.classList.remove("is-located");
    const key = field.value.trim().toUpperCase();
    if (!key) return close();
    matches = visibleSevenCycles().flatMap(({code, name, initials, days, date}, index) =>
      (code + " " + name + " " + (initials || "")).toUpperCase().includes(key)
        ? [{code, name, index, detail: days[0] ? "首板 " + days[0].date : "七板 " + date}] : []);
    current = 0;
    list.innerHTML = matches.map((r, i) => '<li role="presentation"><button type="button" role="option" tabindex="-1" id="seven-match-' + i +
      '" aria-selected="' + (i === 0) + '" data-match="' + i + '">' + escapeHTML(r.name) + ' ' + escapeHTML(r.code) +
      '<span class="suggestion-market">' + escapeHTML(r.detail) + '</span></button></li>').join("") || "<li>没有匹配的周期</li>";
    list.hidden = false;
    field.setAttribute("aria-expanded", "true");
    if (matches.length) field.setAttribute("aria-activedescendant", "seven-match-0");
    else field.removeAttribute("aria-activedescendant");
  });
  field.addEventListener("keydown", event => {
    if (list.hidden) return;
    if (event.key === "Escape") return close();
    if (!matches.length || event.isComposing) return;
    if (event.key === "Enter") { event.preventDefault(); return select(current); }
    if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    $("seven-match-" + current).setAttribute("aria-selected", "false");
    current = (current + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length;
    const option = $("seven-match-" + current);
    option.setAttribute("aria-selected", "true");
    field.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({block:"nearest"});
  });
  list.addEventListener("mousedown", event => event.preventDefault());
  list.addEventListener("click", event => {
    const option = event.target.closest("[data-match]");
    if (option) select(Number(option.dataset.match));
  });
  field.addEventListener("blur", close);
}

function renderSevenYear() {
  const data = state.sevenData, year = state.sevenYear;
  const cycles = visibleSevenCycles();
  $("seven-search").value = "";
  $("seven-suggestions").hidden = true;
  const unchecked = !year && data.unchecked_dates ? ` · ${numberValue(data.unchecked_dates)} 个交易日的破板池待核对` : "";
  $("seven-summary").textContent = `共 ${numberValue(cycles.length)} 个周期${unchecked}`;
  renderSevenTypes({total: cycles.length, board_types: year ? data.board_types_by_year[year] : data.board_types});
  renderSevenRows(cycles);
}

async function loadSeven() {
  setView("seven");
  const runs = $("seven-runs");
  const params = new URLSearchParams({exclude_st: $("seven-exclude-st").checked ? "1" : "0",
                                      exclude_gem: $("seven-exclude-gem").checked ? "1" : "0",
                                      exclude_bse: $("seven-exclude-bse").checked ? "1" : "0"});
  if (typeof IntersectionObserver === "function") params.set("summary", "1");
  const query = String(params);
  if (state.sevenQuery !== query) {
    stopSevenCharts();
    state.sevenQuery = null;
    $("seven-summary").textContent = "正在读取七板档案…";
    $("seven-search").disabled = true;
    for (const count of $("seven-year-tabs").querySelectorAll(".seven-year-count")) count.textContent = "—";
    $("seven-scrollbar").hidden = true;
    $("seven-types").hidden = true;
    $("seven-types-disclosure").disabled = true;
    runs.setAttribute("aria-busy", "true");
    runs.innerHTML = loadingHTML();
  }
  const pending = request(`/api/seven-boards?${query}`, "seven", {reuse: true});
  const controller = state.requests.seven;
  try {
    const data = await pending;
    if (!data || state.tab !== "seven" || state.requests.seven !== controller) return;
    if (state.sevenQuery === query && data === state.sevenData) {
      if (!state.sevenChartObserver && runs.querySelector("[data-seven-pending]")) renderSevenYear();
      else updateSevenScrollbar();
      return;
    }
    const years = Object.keys(data.yearly_sealed).filter(year => year !== "2019").reverse();
    if (!years.includes(state.sevenYear)) state.sevenYear = "";
    $("seven-year-tabs").innerHTML = ["", ...years].map(year => {
      const value = escapeHTML(year), selected = year === state.sevenYear;
      const label = year ? `${value}年<span class="result-count seven-year-count">${numberValue(data.yearly_sealed[year])}只</span>` : "全部";
      return `<button type="button" id="seven-year-${value || "all"}" role="tab" data-year="${value}" aria-controls="seven-year-panel"
        aria-selected="${selected}" tabindex="${selected ? 0 : -1}">${label}</button>`;
    }).join("");
    $("seven-year-panel").setAttribute("aria-labelledby", `seven-year-${state.sevenYear || "all"}`);
    state.sevenData = data;
    state.sevenDetails = data.charts_deferred ? new Map() : null;
    renderSevenYear();
    $("seven-search").disabled = false;
    $("seven-types-disclosure").disabled = false;
    state.sevenQuery = query;
  } catch (error) {
    if (state.tab === "seven" && state.requests.seven === controller) {
      if (state.sevenQuery !== query) {
        $("seven-summary").textContent = "";
        runs.innerHTML = emptyHTML("读取七板档案失败", error.message);
      }
      showError(error, loadSeven);
    }
  } finally {
    if (state.tab === "seven" && state.requests.seven === controller) runs.setAttribute("aria-busy", "false");
  }
}

function canEditBlacklist() { return state.meta?.capabilities?.edit_blacklist === true; }
function blacklistError(message = "") {
  $("blacklist-error").textContent = message;
  $("blacklist-error").hidden = !message;
}
function updateBlacklistControls() {
  const editable = canEditBlacklist();
  $("blacklist-add-panel").hidden = !editable;
  $("blacklist-readonly").hidden = editable;
  $("blacklist-add-form").querySelectorAll("input, button").forEach(element => { element.disabled = !editable || Boolean(state.blacklistSaving || state.blacklistLoading); });
  $("blacklist-refresh").disabled = Boolean(state.blacklistSaving || state.blacklistLoading);
  $("blacklist-table-area").querySelectorAll("[data-blacklist-remove]").forEach(button => { button.disabled = !editable || Boolean(state.blacklistSaving || state.blacklistLoading); });
}
function renderBlacklist(data) {
  state.blacklistData = data;
  $("blacklist-count").textContent = numberValue(data.total);
  const editable = canEditBlacklist();
  $("blacklist-table-area").innerHTML = data.rows.length ? `<table class="blacklist-table"><caption class="sr-only">黑名单股票管理列表</caption><thead><tr><th scope="col">股票</th><th scope="col">注册省份</th><th scope="col">行业标签</th><th scope="col">加入时间</th>${editable ? '<th scope="col">操作</th>' : ""}</tr></thead><tbody>${data.rows.map(stock => `<tr><td><button type="button" class="stock-name-button" data-blacklist-code="${escapeHTML(stock.code)}" data-blacklist-name="${escapeHTML(stock.name)}" title="查看${escapeHTML(stock.name)}的历史">${escapeHTML(stock.name)}</button><div class="row-stock-code">${escapeHTML(stock.code)}</div></td><td class="blacklist-province">${escapeHTML(regionLabel(stock))}</td><td><div class="blacklist-tags">${stockTags(stock).map(tag => `<span class="stock-tag">${escapeHTML(tag)}</span>`).join("") || '<span class="stock-tag-empty">暂无标签</span>'}</div></td><td class="blacklist-created">${escapeHTML(dateLabel(stock.created_at.slice(0, 10)))} <span>${escapeHTML(stock.created_at.slice(11, 16))}</span></td>${editable ? `<td><button type="button" class="blacklist-remove" data-blacklist-remove="${escapeHTML(stock.code)}" aria-label="将${escapeHTML(stock.name)}移出黑名单">移除</button></td>` : ""}</tr>`).join("")}</tbody></table>` : emptyHTML("黑名单还是空的", editable ? "在上方搜索并添加股票，建立你的黑名单。" : "目前没有黑名单股票。");
  updateBlacklistControls();
}
async function loadBlacklist() {
  setView("blacklist");
  if (state.blacklistSaving) return;
  blacklistError();
  const generation = (state.blacklistGeneration || 0) + 1;
  state.blacklistGeneration = generation;
  state.blacklistLoading = true;
  updateBlacklistControls();
  $("blacklist-table-area").setAttribute("aria-busy", "true");
  if (!state.blacklistData) $("blacklist-table-area").innerHTML = loadingHTML();
  try {
    const data = await request("/api/blacklist", "blacklist");
    if (data && state.tab === "blacklist" && state.blacklistGeneration === generation) renderBlacklist(data);
  } catch (error) {
    if (state.tab === "blacklist" && state.blacklistGeneration === generation) {
      blacklistError(error.message);
      if (!state.blacklistData) $("blacklist-table-area").innerHTML = emptyHTML("暂时无法读取黑名单", "请点击「刷新列表」重试。");
    }
  } finally {
    // Only the newest list request may unlock the controls.
    if (state.blacklistGeneration === generation) {
      state.blacklistLoading = false;
      $("blacklist-table-area").setAttribute("aria-busy", "false");
      updateBlacklistControls();
    }
  }
}
function hideBlacklistSuggestions() {
  $("blacklist-suggestions").hidden = true;
  $("blacklist-search").setAttribute("aria-expanded", "false");
  $("blacklist-search").removeAttribute("aria-activedescendant");
  state.blacklistSuggestionIndex = -1;
}
function showBlacklistSuggestions(rows) {
  state.blacklistSuggestions = rows.slice(0, 15);
  state.blacklistSuggestionIndex = -1;
  const codes = new Set((state.blacklistData?.rows || []).map(stock => stock.code));
  $("blacklist-suggestions").innerHTML = state.blacklistSuggestions.map((stock, index) => `<li role="presentation"><button type="button" role="option" aria-selected="false" id="blacklist-suggestion-${index}" data-blacklist-suggestion="${index}"><span class="suggestion-code">${escapeHTML(stock.code)}</span><span>${escapeHTML(stock.name)}</span><span class="suggestion-market">${codes.has(stock.code) ? "已在黑名单" : escapeHTML(marketValue(stock.market))}</span></button></li>`).join("") || '<li role="presentation" class="suggestion-message">未找到已收录的股票，请尝试名称、代码或首字母。</li>';
  $("blacklist-suggestions").hidden = false;
  $("blacklist-search").setAttribute("aria-expanded", "true");
}
function selectBlacklistStock(stock) {
  state.blacklistSelected = stock;
  state.requests["blacklist-search"]?.abort();
  $("blacklist-search").value = `${stock.name} ${stock.code}`;
  hideBlacklistSuggestions();
  blacklistError();
}
async function searchBlacklistStocks() {
  const query = $("blacklist-search").value.trim();
  if (!query || state.blacklistSelected || state.tab !== "blacklist" || state.blacklistSaving) return;
  try {
    const data = await request(`/api/stocks?${new URLSearchParams({q: query})}`, "blacklist-search");
    if (data && state.tab === "blacklist" && !state.blacklistSelected && $("blacklist-search").value.trim() === query) showBlacklistSuggestions(data.rows || []);
  } catch (error) { if (state.tab === "blacklist" && !state.blacklistSelected && $("blacklist-search").value.trim() === query) blacklistError(error.message); }
}
async function changeBlacklist(action, code = null) {
  if (state.blacklistSaving || state.blacklistLoading || !canEditBlacklist()) return;
  state.blacklistSaving = true;
  blacklistError();
  $("blacklist-feedback").textContent = "";
  updateBlacklistControls();
  try {
    if (action === "add") {
      let stock = state.blacklistSelected;
      if (!stock) {
        const query = $("blacklist-search").value.trim();
        if (!query) throw new Error("请先搜索要添加的股票。");
        const data = await request(`/api/stocks?${new URLSearchParams({q: query})}`, "blacklist-search");
        if (!data || state.tab !== "blacklist") return;
        const rows = data.rows || [];
        const exact = rows.filter(row => row.code === query || row.name === query || row.initials === query.toUpperCase());
        stock = exact.length === 1 ? exact[0] : rows.length === 1 ? rows[0] : null;
        if (!stock) { showBlacklistSuggestions(rows); throw new Error(rows.length ? "请选择一只股票后再加入黑名单。" : "未找到已收录的股票。"); }
      }
      code = stock.code;
    }
    hideBlacklistSuggestions();
    const data = await request("/api/blacklist", "blacklist-save", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({code, action})});
    if (!data) return;
    renderBlacklist(data);
    $("blacklist-feedback").textContent = action === "add" ? (data.changed ? "已加入黑名单。" : "这只股票已在黑名单中。") : "已移出黑名单。";
    if (action === "add") { state.blacklistSelected = null; $("blacklist-search").value = ""; }
  } catch (error) { blacklistError(error.message); }
  finally { state.blacklistSaving = false; updateBlacklistControls(); }
}

function canManageTags() { return state.meta?.capabilities?.manage_tags ?? canEditTags(); }
function tagManagerError(message = "") {
  $("tag-manager-error").textContent = message;
  $("tag-manager-error").hidden = !message;
}
function updateTagManagerControls() {
  const editable = canManageTags(), busy = Boolean(state.tagManagerSaving || state.tagManagerLoading);
  $("tag-manager-refresh").disabled = busy;
  $("tag-manager-rename-form").hidden = !editable;
  $("tag-manager-add-form").hidden = !editable;
  $("tag-manager-readonly").hidden = editable;
  $("tag-manager-delete").hidden = !editable;
  $("tag-manager-delete").disabled = !editable || busy || !state.tagManagerMembers || Boolean(state.tagManagerMembersLoading);
  $("tag-manager-create").hidden = !editable;
  $("tag-manager-create").disabled = busy || !state.tagManagerData;
  $("tag-manager-parent-form").hidden = !editable;
  $("tag-manager-child").hidden = !editable;
  $("tag-manager-child").disabled = busy || !state.tagManagerMembers;
  for (const id of ["tag-manager-rename-form", "tag-manager-add-form", "tag-manager-parent-form", "tag-node-form"]) $(id).querySelectorAll("input, button, select").forEach(el => { el.disabled = !editable || busy || Boolean(state.tagManagerMembersLoading); });
  $("tag-manager-list").querySelectorAll("button").forEach(el => { el.disabled = busy; });
  $("tag-manager-members").querySelectorAll("[data-remove-stock-tag]").forEach(el => { el.disabled = !editable || busy || Boolean(state.tagManagerMembersLoading); });
  for (const id of ["tag-merge-confirm", "tag-merge-cancel", "tag-merge-close"]) $(id).disabled = Boolean(state.tagManagerSaving);
  for (const id of ["tag-delete-cancel", "tag-delete-close"]) $(id).disabled = Boolean(state.tagManagerSaving);
  $("tag-delete-confirm").disabled = !editable || Boolean(state.tagManagerSaving) || !state.tagManagerPendingDelete;
  $("tag-node-close").disabled = Boolean(state.tagManagerSaving);
}
function renderTagManagerCatalog() {
  const data = state.tagManagerData;
  if (!data) return;
  const query = $("tag-manager-filter").value.trim().toLocaleLowerCase();
  const tags = data.tags.filter(tag => tag.name.toLocaleLowerCase().includes(query));
  $("tag-manager-count").textContent = numberValue(data.total);
  $("tag-manager-summary").textContent = `${numberValue(data.total)} 个现有标签 · ${numberValue(data.stocks)} 只股票 · 全部已收录股票，跨日期去重统计${query ? ` · 当前匹配 ${numberValue(tags.length)} 个标签` : ""}`;
  const button = tag => `<button type="button" class="tag-manager-item ${tag.name === state.tagManagerName ? "selected" : ""}" data-manage-tag="${escapeHTML(tag.name)}" aria-pressed="${tag.name === state.tagManagerName}" title="${escapeHTML(tag.name)} · ${numberValue(tag.count)} 只股票"><span>${escapeHTML(tag.name)}</span><strong>${numberValue(tag.count)}<small>只</small></strong></button>`;
  if ((data.hierarchy || []).some(node => node.parent)) {
    const relevant = new Set(tags.flatMap(tag => [tag.name, ...tagAncestors(tag.name)]));
    const branch = (parent = "", depth = 0) => data.tags.filter(tag => (tagHierarchy().parents.get(tag.name.toLocaleLowerCase()) || "") === parent && relevant.has(tag.name)).map(tag => {
      const children = branch(tag.name, depth + 1);
      return `<div class="tag-manager-tree-node" style="--tag-depth:${Math.min(depth,6)}">${button(tag)}${children ? `<div class="tag-manager-tree-children">${children}</div>` : ""}</div>`;
    }).join("");
    $("tag-manager-list").innerHTML = branch() || emptyHTML("没有匹配的标签", "请尝试其他标签名称。");
    $("tag-manager-list").classList.toggle("tag-manager-tree", true);
  } else {
    $("tag-manager-list").innerHTML = tags.map(button).join("") || emptyHTML(query ? "没有匹配的标签" : "还没有标签", query ? "请尝试其他标签名称。" : "股票标签补充后，会在这里显示。");
    $("tag-manager-list").classList.toggle("tag-manager-tree", false);
  }
  $("tag-manager-parent").value = tagHierarchy().parents.get((state.tagManagerName || "").toLocaleLowerCase()) || "";
  hideManagerParentSuggestions();
  updateTagManagerControls();
}
function hideManagerParentSuggestions() {
  $("tag-manager-parent-suggestions").hidden = true;
  $("tag-manager-parent").setAttribute("aria-expanded", "false");
  $("tag-manager-parent").setAttribute("aria-activedescendant", "");
  state.tagParentSuggestionIndex = -1;
}
function renderManagerParentSuggestions() {
  const input = $("tag-manager-parent"), query = input.value.trim();
  const choices = state.tagManagerData.tags.filter(tag => tag.name !== state.tagManagerName && !tagAncestors(tag.name).includes(state.tagManagerName)
    && (!query || matchesExistingTag(tag.name, query) || tagAncestors(tag.name).some(parent => matchesExistingTag(parent, query))));
  state.tagParentSuggestionRows = query ? choices : [{name:"", count:0}, ...choices];
  state.tagParentSuggestionIndex = -1;
  $("tag-manager-parent-suggestions").innerHTML = state.tagParentSuggestionRows.map((tag, index) => {
    const ancestors = tag.name ? tagAncestors(tag.name).reverse() : [];
    return `<li role="presentation"><button type="button" role="option" id="tag-parent-option-${index}" aria-selected="false" data-parent-tag-index="${index}"><span>${ancestors.length ? `<span class="tag-suggestion-path">${escapeHTML(ancestors.join(" / "))} / </span>` : ""}${escapeHTML(tag.name || "无父级（独立标签）")}</span>${tag.name ? `<small>${numberValue(tag.count)} 只</small>` : ""}</button></li>`;
  }).join("") || '<li class="suggestion-message">没有匹配的标签，请尝试其他关键词。</li>';
  $("tag-manager-parent-suggestions").hidden = false;
  input.setAttribute("aria-expanded", "true");
  input.setAttribute("aria-activedescendant", "");
}
function chooseManagerParentTag(index) {
  $("tag-manager-parent").value = state.tagParentSuggestionRows[index].name;
  $("tag-manager-parent").focus();
  hideManagerParentSuggestions();
}
async function selectManagerTag(name, replace = false) {
  const generation = state.tagManagerMemberGeneration = (state.tagManagerMemberGeneration || 0) + 1;
  state.requests["tag-members"]?.abort();
  state.tagManagerMembersLoading = false;
  state.tagManagerName = name;
  state.tagManagerMembers = null;
  state.tagManagerStock = null;
  $("tag-manager-stock-search").value = "";
  hideManagerSuggestions();
  $("tag-manager-detail").hidden = !name;
  $("tag-manager-layout").classList.toggle("has-selection", Boolean(name));
  renderTagManagerCatalog();
  updateURL({replace});
  if (!name) return;
  $("tag-manager-name").textContent = name;
  $("tag-manager-rename").value = name;
  $("tag-manager-member-count").textContent = "—";
  $("tag-manager-members").innerHTML = loadingHTML();
  $("tag-manager-members").setAttribute("aria-busy", "true");
  state.tagManagerMembersLoading = true;
  updateTagManagerControls();
  try {
    const data = await request(`/api/tag-stocks?${new URLSearchParams({tag:name})}`, "tag-members");
    if (!data || state.tab !== "tags" || state.tagManagerName !== name || state.tagManagerMemberGeneration !== generation) return;
    state.tagManagerMembers = data;
    $("tag-manager-member-count").textContent = `${numberValue(data.count)} 只`;
    $("tag-manager-members").innerHTML = data.rows.length ? `<ul>${data.rows.map(stock => `<li><div><button type="button" class="stock-name-button" data-tag-stock-code="${escapeHTML(stock.code)}" data-tag-stock-name="${escapeHTML(stock.name)}">${escapeHTML(stock.name)}</button><small>${escapeHTML(stock.code)} · ${escapeHTML(stock.initials)}</small></div><div class="tag-manager-stock-actions"><span>${escapeHTML(regionLabel(stock))}</span>${canManageTags() && stock.direct !== false ? `<button type="button" class="tag-manager-remove" data-remove-stock-tag="${escapeHTML(stock.code)}" aria-label="移除${escapeHTML(stock.name)}的${escapeHTML(data.name)}标签">移除标签</button>` : ""}</div></li>`).join("")}</ul>` : emptyHTML("暂无所属股票", "搜索并加入股票。");
  } catch (error) {
    if (state.tab === "tags" && state.tagManagerMemberGeneration === generation) { tagManagerError(error.message); $("tag-manager-members").innerHTML = emptyHTML("股票列表读取失败", "请点击刷新列表重试。"); }
  } finally {
    if (state.tagManagerMemberGeneration === generation) { state.tagManagerMembersLoading = false; $("tag-manager-members").setAttribute("aria-busy", "false"); updateTagManagerControls(); }
  }
}
async function loadTagManager() {
  setView("tags");
  tagManagerError();
  const generation = state.tagManagerGeneration = (state.tagManagerGeneration || 0) + 1;
  state.tagManagerLoading = true;
  $("tag-manager-list").setAttribute("aria-busy", "true");
  if (!state.tagManagerData) $("tag-manager-list").innerHTML = loadingHTML();
  updateTagManagerControls();
  try {
    const data = await request("/api/tags", "tags");
    if (!data || state.tab !== "tags" || generation !== state.tagManagerGeneration) return;
    state.tagManagerData = data;
    applyTagOrder(data);
    const selected = data.tags.some(tag => tag.name === state.tagManagerName) ? state.tagManagerName : "";
    await selectManagerTag(selected, true);
  } catch (error) { if (state.tab === "tags" && generation === state.tagManagerGeneration) tagManagerError(error.message); }
  finally {
    if (generation === state.tagManagerGeneration) { state.tagManagerLoading = false; $("tag-manager-list").setAttribute("aria-busy", "false"); updateTagManagerControls(); }
  }
}
function hideManagerSuggestions() {
  $("tag-manager-suggestions").hidden = true;
  const input = $("tag-manager-stock-search");
  input.setAttribute("aria-expanded", "false");
  input.removeAttribute("aria-activedescendant");
  state.tagManagerSuggestionIndex = -1;
  state.tagManagerSuggestionQuery = "";
  state.requests["tag-manager-search"]?.abort();
}
function showManagerSuggestions(rows) {
  state.tagManagerSearchResults = rows.slice(0, 15);
  state.tagManagerSuggestionIndex = -1;
  const members = new Set((state.tagManagerMembers?.rows || []).map(row => row.code));
  $("tag-manager-suggestions").innerHTML = state.tagManagerSearchResults.map((stock, index) => `<li role="presentation"><button type="button" role="option" tabindex="-1" id="tag-manager-stock-option-${index}" aria-selected="false" data-tag-suggestion="${index}"><span class="suggestion-code">${escapeHTML(stock.code)}</span><span>${escapeHTML(stock.name)}</span><span class="suggestion-market">${members.has(stock.code) ? (state.tagManagerMembers.rows.find(row => row.code === stock.code)?.direct === false ? "可加入标签" : "已在标签中") : escapeHTML(marketValue(stock.market))}</span></button></li>`).join("") || '<li class="suggestion-message">未找到已收录的股票。</li>';
  $("tag-manager-suggestions").hidden = false;
  $("tag-manager-stock-search").removeAttribute("aria-activedescendant");
  $("tag-manager-stock-search").setAttribute("aria-expanded", "true");
}
function chooseManagerStock(index) {
  const stock = state.tagManagerSearchResults[index];
  state.tagManagerStock = stock;
  $("tag-manager-stock-search").value = `${stock.name} ${stock.code}`;
  hideManagerSuggestions();
}
async function searchManagerStocks() {
  const query = state.tagManagerSuggestionQuery, name = state.tagManagerName;
  if (!query || state.tagManagerStock || state.tagManagerSaving || state.tab !== "tags") return;
  try {
    const data = await request(`/api/stocks?${new URLSearchParams({q:query})}`, "tag-manager-search");
    if (data && state.tab === "tags" && state.tagManagerName === name && state.tagManagerSuggestionQuery === query) showManagerSuggestions(data.rows || []);
  } catch (error) { if (state.tab === "tags" && state.tagManagerName === name && state.tagManagerSuggestionQuery === query) tagManagerError(error.message); }
}
async function refreshAfterTagWrite() {
  state.dateData = null; state.stockData = null;
  if (state.tab === "tags") await loadTagManager();
  else if (state.tab === "stock") await loadStock({remember:false});
  else if (state.tab === "intraday") await loadIntraday();
  else if (state.tab === "blacklist") await loadBlacklist();
  else await loadDate();
}
async function removeManagerStock(code) {
  if (!canManageTags() || state.tagManagerSaving || state.tagManagerLoading || !state.tagManagerMembers) return;
  const stock = state.tagManagerMembers.rows.find(row => row.code === code);
  if (!stock || stock.direct === false) return;
  const name = state.tagManagerName, revision = state.tagManagerMembers.revision;
  const scroll = $("tag-manager-members").scrollTop;
  state.tagManagerSaving = true;
  tagManagerError(); updateTagManagerControls();
  try {
    const data = await request("/api/tag-stocks", "tag-manager-write", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({tag:name,code,revision,action:"remove"})});
    if (!data) return;
    $("tag-manager-feedback").textContent = data.changed ? `已移除${stock.name}的“${name}”标签，其他标签已保留。` : `${stock.name}已没有“${name}”标签。`;
    await refreshAfterTagWrite();
    if (state.tab === "tags" && state.tagManagerName === name) $("tag-manager-members").scrollTop = scroll;
  } catch (error) { tagManagerError(error.message); }
  finally { state.tagManagerSaving = false; updateTagManagerControls(); }
}
async function addManagerStock(event) {
  event?.preventDefault();
  if (!canManageTags() || state.tagManagerSaving || !state.tagManagerName || !state.tagManagerMembers) return;
  state.tagManagerSaving = true;
  tagManagerError(); updateTagManagerControls();
  const name = state.tagManagerName;
  let choices;
  try {
    let stock = state.tagManagerStock;
    if (!stock) {
      const query = $("tag-manager-stock-search").value.trim();
      if (!query) throw new Error("请先搜索要加入的股票。");
      const data = await request(`/api/stocks?${new URLSearchParams({q:query})}`, "tag-manager-search");
      if (!data || state.tab !== "tags" || state.tagManagerName !== name) return;
      const exact = (data.rows || []).filter(row => row.code === query || row.name === query || row.initials === query.toUpperCase());
      stock = exact.length === 1 ? exact[0] : data.rows?.length === 1 ? data.rows[0] : null;
      if (!stock) {
        choices = data.rows || [];
        throw new Error(choices.length ? "请选择一只股票后再加入标签。" : "未找到已收录的股票。");
      }
    }
    const data = await request("/api/tag-stocks", "tag-manager-write", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({tag:name, code:stock.code, revision:state.tagManagerMembers.revision})});
    if (!data) return;
    $("tag-manager-feedback").textContent = data.changed ? `已将${stock.name}加入“${name}”。` : `${stock.name}已在“${name}”中。`;
    await refreshAfterTagWrite();
  } catch (error) { tagManagerError(error.message); }
  finally {
    state.tagManagerSaving = false;
    updateTagManagerControls();
    if (choices) {
      $("tag-manager-stock-search").focus();
      showManagerSuggestions(choices);
    }
  }
}
function cancelManagerMerge() {
  if (state.tagManagerSaving) return;
  state.tagManagerPendingMerge = null;
  $("tag-merge-dialog").close();
}
async function renameManagerTag(merge = false) {
  if (!canManageTags() || state.tagManagerSaving || !state.tagManagerName || !state.tagManagerMembers) return;
  const pending = merge ? state.tagManagerPendingMerge : null;
  if (merge && !pending) return;
  const payload = pending ? {source:pending.source, target:pending.target, revision:pending.revision, merge:true} : {source:state.tagManagerName, target:$("tag-manager-rename").value.trim(), revision:state.tagManagerMembers.revision, merge:false};
  if (!payload.target) { tagManagerError("请输入新的标签名称。"); return; }
  state.tagManagerSaving = true;
  tagManagerError(); $("tag-merge-error").hidden = true; updateTagManagerControls();
  try {
    const data = await request("/api/tag-rename", "tag-manager-write", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)});
    if (!data) return;
    if (data.needs_merge) {
      if (state.tab !== "tags") return;
      state.tagManagerPendingMerge = data;
      $("tag-merge-message").textContent = `已经存在“${data.target}”标签（${numberValue(data.target_count)} 只股票）。是否将“${data.source}”（${numberValue(data.source_count)} 只股票）合并到“${data.target}”？合并后共 ${numberValue(data.combined_count)} 只股票，同一只股票只计一次。`;
      if (!$("tag-merge-dialog").open) $("tag-merge-dialog").showModal();
      return;
    }
    if ($("tag-merge-dialog").open) $("tag-merge-dialog").close();
    state.tagManagerPendingMerge = null;
    state.tagManagerName = data.name;
    if (!data.name.toLocaleLowerCase().includes($("tag-manager-filter").value.trim().toLocaleLowerCase())) $("tag-manager-filter").value = "";
    $("tag-manager-feedback").textContent = merge ? `已合并到“${data.name}”，所有股票已同步，重复标签已去重。` : data.changed ? `已改名为“${data.name}”，所有股票已同步。` : "标签名称没有变化。";
    await refreshAfterTagWrite();
  } catch (error) {
    if (merge && $("tag-merge-dialog").open) { $("tag-merge-error").textContent = error.message; $("tag-merge-error").hidden = false; }
    else tagManagerError(error.message);
  } finally { state.tagManagerSaving = false; updateTagManagerControls(); }
}
function cancelManagerDelete() {
  if (state.tagManagerSaving) return;
  state.tagManagerPendingDelete = null;
  $("tag-delete-dialog").close();
}
async function deleteManagerTag(confirm = false) {
  if (!canManageTags() || state.tagManagerSaving || state.tagManagerLoading || !state.tagManagerMembers) return;
  const pending = confirm ? state.tagManagerPendingDelete : null;
  if (confirm && !pending) return;
  const payload = {tag:pending?.name || state.tagManagerName, revision:pending?.revision || state.tagManagerMembers.revision, confirm};
  state.tagManagerSaving = true;
  tagManagerError(); $("tag-delete-error").hidden = true; updateTagManagerControls();
  try {
    const data = await request("/api/tag-delete", "tag-manager-write", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)});
    if (!data) return;
    if (data.needs_confirmation) {
      if (state.tab !== "tags") return;
      state.tagManagerPendingDelete = data;
      $("tag-delete-message").textContent = `确认删除“${data.name}”标签吗？这会从 ${numberValue(data.count)} 只股票下移除该标签，其他标签和备注会保留。默认数据更新时也不会重新补回该标签。${data.children ? ` ${data.children} 个直属子级会保留，并移到上一级。` : ""}`;
      if (!$("tag-delete-dialog").open) $("tag-delete-dialog").showModal();
      return;
    }
    if (!data.deleted) throw new Error("未能确认删除结果，请刷新列表核实。");
    $("tag-delete-dialog").close();
    state.tagManagerPendingDelete = null;
    state.tagManagerName = "";
    $("tag-manager-feedback").textContent = `已删除“${data.name}”标签，已从 ${numberValue(data.count)} 只股票下移除。`;
    await refreshAfterTagWrite();
  } catch (error) {
    if (confirm && $("tag-delete-dialog").open) { $("tag-delete-error").textContent = error.message; $("tag-delete-error").hidden = false; }
    else tagManagerError(error.message);
  } finally { state.tagManagerSaving = false; updateTagManagerControls(); }
}
function openTagNodeDialog(parent = "") {
  if (!canManageTags() || state.tagManagerSaving || !state.tagManagerData) return;
  $("tag-node-name").value = "";
  $("tag-node-parent").innerHTML = '<option value="">无父级（新建独立父级）</option>' + state.tagManagerData.tags.map(tag => `<option value="${escapeHTML(tag.name)}">${escapeHTML(tag.name)}</option>`).join("");
  $("tag-node-parent").value = parent;
  $("tag-node-title").textContent = parent ? `在「${parent}」下新建子级` : "新建父级标签";
  $("tag-node-error").hidden = true;
  if (!$("tag-node-dialog").open) $("tag-node-dialog").showModal();
  updateTagManagerControls();
  $("tag-node-name").focus();
}

async function saveManagerTagNode(event, action = "create") {
  event.preventDefault();
  if (!canManageTags() || state.tagManagerSaving || !state.tagManagerData) return;
  const creating = action === "create";
  const name = creating ? $("tag-node-name").value.trim() : state.tagManagerName;
  let parent = $(creating ? "tag-node-parent" : "tag-manager-parent").value.trim();
  if (!name) return;
  if (!creating && parent) {
    const selected = state.tagManagerData.tags.find(tag => tag.name.toLocaleLowerCase() === parent.toLocaleLowerCase());
    if (!selected) { tagManagerError("请选择已有的父级标签，或清空输入以设为独立标签。"); $("tag-manager-parent").focus(); renderManagerParentSuggestions(); return; }
    parent = selected.name;
  }
  hideManagerParentSuggestions();
  state.tagManagerSaving = true;
  tagManagerError(); $("tag-node-error").hidden = true; updateTagManagerControls();
  try {
    const data = await request("/api/tag-node", "tag-manager-write", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({name, parent, action, revision:state.tagManagerData.revision})});
    if (!data) throw new Error("未能确认标签关系已保存，请刷新后重试。");
    applyTagOrder(data.catalog);
    if (creating) $("tag-node-dialog").close();
    state.tagManagerName = creating ? parent || data.name : data.name;
    $("tag-manager-filter").value = "";
    $("tag-manager-feedback").textContent = creating ? `已创建“${data.name}”${parent ? `，父级为“${parent}”` : ""}。` : `已保存“${data.name}”的父级关系，股票原有标签归属保持不变。`;
    await refreshAfterTagWrite();
  } catch (error) {
    if (creating) { $("tag-node-error").textContent = error.message; $("tag-node-error").hidden = false; }
    else tagManagerError(error.message);
  } finally { state.tagManagerSaving = false; updateTagManagerControls(); }
}

function openManagerTagBatch() {
  if (state.tab !== "tags" || !canManageTags() || state.tagManagerSaving || state.tagManagerLoading || state.tagManagerMembersLoading || !state.tagManagerName || !state.tagManagerMembers) return;
  hideManagerSuggestions();
  state.requests["tag-manager-search"]?.abort();
  return openTagBatch(state.tagManagerName);
}

function bindTagManager() {
  $("tag-manager-create").addEventListener("click", () => openTagNodeDialog());
  $("tag-manager-child").addEventListener("click", () => openTagNodeDialog(state.tagManagerName));
  $("tag-node-form").addEventListener("submit", event => saveManagerTagNode(event));
  $("tag-manager-parent-form").addEventListener("submit", event => saveManagerTagNode(event, "parent"));
  $("tag-manager-parent").addEventListener("focus", renderManagerParentSuggestions);
  $("tag-manager-parent").addEventListener("input", renderManagerParentSuggestions);
  $("tag-manager-parent").addEventListener("blur", hideManagerParentSuggestions);
  $("tag-manager-parent").addEventListener("keydown", event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === "Escape") { event.preventDefault(); hideManagerParentSuggestions(); return; }
    if (!["ArrowDown", "ArrowUp", "Enter"].includes(event.key)) return;
    if (event.key === "Enter") {
      if (!$("tag-manager-parent-suggestions").hidden && state.tagParentSuggestionRows.length) {
        event.preventDefault(); chooseManagerParentTag(Math.max(0, state.tagParentSuggestionIndex));
      }
      return;
    }
    event.preventDefault();
    if ($("tag-manager-parent-suggestions").hidden) renderManagerParentSuggestions();
    const count = state.tagParentSuggestionRows.length;
    if (!count) return;
    state.tagParentSuggestionIndex = state.tagParentSuggestionIndex < 0 ? (event.key === "ArrowDown" ? 0 : count - 1)
      : (state.tagParentSuggestionIndex + (event.key === "ArrowDown" ? 1 : count - 1)) % count;
    $("tag-manager-parent-suggestions").querySelectorAll("[data-parent-tag-index]").forEach((button, index) => button.setAttribute("aria-selected", String(index === state.tagParentSuggestionIndex)));
    $("tag-manager-parent").setAttribute("aria-activedescendant", `tag-parent-option-${state.tagParentSuggestionIndex}`);
    $("tag-manager-parent-suggestions").querySelector(`[data-parent-tag-index="${state.tagParentSuggestionIndex}"]`)?.scrollIntoView({block:"nearest"});
  });
  $("tag-manager-parent-suggestions").addEventListener("mousedown", event => event.preventDefault());
  $("tag-manager-parent-suggestions").addEventListener("click", event => { const button = event.target.closest("[data-parent-tag-index]"); if (button) chooseManagerParentTag(Number(button.dataset.parentTagIndex)); });
  $("tag-node-close").addEventListener("click", () => { if (!state.tagManagerSaving) $("tag-node-dialog").close(); });
  $("tag-node-dialog").addEventListener("cancel", event => { if (state.tagManagerSaving) event.preventDefault(); });
  $("tag-manager-refresh").addEventListener("click", loadTagManager);
  $("tag-manager-delete").addEventListener("click", () => deleteManagerTag());
  $("tag-manager-filter").addEventListener("input", renderTagManagerCatalog);
  $("tag-manager-close").addEventListener("click", () => {
    if (state.tagManagerSaving) return;
    const name = state.tagManagerName;
    selectManagerTag("");
    const button = [...$("tag-manager-list").querySelectorAll("[data-manage-tag]")].find(item => item.dataset.manageTag === name);
    (button || $("tag-manager-filter")).focus();
  });
  $("tag-manager-list").addEventListener("click", event => {
    const button = event.target.closest("[data-manage-tag]");
    if (button && !state.tagManagerSaving && !state.tagManagerLoading) {
      tagManagerError();
      selectManagerTag(button.dataset.manageTag);
      const heading = $("tag-manager-name");
      heading.tabIndex = -1;
      heading.focus();
    }
  });
  $("tag-manager-rename-form").addEventListener("submit", event => { event.preventDefault(); renameManagerTag(); });
  $("tag-manager-add-form").addEventListener("submit", addManagerStock);
  $("tag-manager-batch-add").addEventListener("click", openManagerTagBatch);
  const input = $("tag-manager-stock-search"), suggestions = $("tag-manager-suggestions");
  const search = debounce(searchManagerStocks);
  input.addEventListener("input", () => {
    state.tagManagerStock = null;
    hideManagerSuggestions();
    state.tagManagerSuggestionQuery = input.value.trim();
    if (state.tagManagerSuggestionQuery) search();
  });
  input.addEventListener("blur", hideManagerSuggestions);
  input.addEventListener("keydown", event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === "Escape" && (!suggestions.hidden || state.tagManagerSuggestionQuery)) {
      event.preventDefault();
      hideManagerSuggestions();
      return;
    }
    const count = state.tagManagerSearchResults?.length;
    if (suggestions.hidden || !count) return;
    const index = state.tagManagerSuggestionIndex;
    if (event.key === "Enter" && index >= 0) {
      event.preventDefault();
      chooseManagerStock(index);
    } else if (["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      const next = event.key === "ArrowDown" ? (index + 1) % count : (index < 0 ? count - 1 : (index - 1 + count) % count);
      state.tagManagerSuggestionIndex = next;
      suggestions.querySelectorAll("[data-tag-suggestion]").forEach((option, position) => {
        const active = position === next;
        option.classList.toggle("focused", active);
        option.setAttribute("aria-selected", String(active));
      });
      input.setAttribute("aria-activedescendant", `tag-manager-stock-option-${next}`);
      suggestions.querySelector('[aria-selected="true"]')?.scrollIntoView({block: "nearest"});
    }
  });
  suggestions.addEventListener("mousedown", event => event.preventDefault());
  suggestions.addEventListener("click", event => {
    const button = event.target.closest("[data-tag-suggestion]");
    if (button) chooseManagerStock(Number(button.dataset.tagSuggestion));
  });
  $("tag-manager-members").addEventListener("click", event => {
    const remove = event.target.closest("[data-remove-stock-tag]");
    if (remove) { removeManagerStock(remove.dataset.removeStockTag); return; }
    const button = event.target.closest("[data-tag-stock-code]");
    if (button) chooseStock({code:button.dataset.tagStockCode, name:button.dataset.tagStockName});
  });
  $("tag-merge-confirm").addEventListener("click", () => renameManagerTag(true));
  $("tag-merge-cancel").addEventListener("click", cancelManagerMerge);
  $("tag-merge-close").addEventListener("click", cancelManagerMerge);
  $("tag-merge-dialog").addEventListener("cancel", event => { if (state.tagManagerSaving) event.preventDefault(); else state.tagManagerPendingMerge = null; });
  $("tag-delete-confirm").addEventListener("click", () => deleteManagerTag(true));
  $("tag-delete-cancel").addEventListener("click", cancelManagerDelete);
  $("tag-delete-close").addEventListener("click", cancelManagerDelete);
  $("tag-delete-dialog").addEventListener("cancel", event => { if (state.tagManagerSaving) event.preventDefault(); else state.tagManagerPendingDelete = null; });
}

function tagBatchError(message = "") {
  $("tag-batch-error").textContent = message;
  $("tag-batch-error").hidden = !message;
}

function tagBatchTokens(value) {
  const tokens = [...new Set(value.trim().split(/[\s,，;；、]+/u).filter(Boolean))];
  if (tokens.length > 200) throw new Error("每批最多输入 200 个名称或代码。");
  if (tokens.some(token => token.length > 100)) throw new Error("请用空格、逗号或换行分隔股票名称或代码。");
  return tokens;
}

function tagBatchStocks() {
  return [...new Map((state.tagBatchResults || []).filter(item => item.stock).map(item => [item.stock.code, item.stock])).values()];
}

function updateTagBatchControls() {
  const busy = Boolean(state.tagBatchSaving), results = state.tagBatchResults || [];
  const ready = Boolean(state.tagBatchRevision) && !state.tagBatchResolving && results.length && results.every(item => item.stock);
  const count = tagBatchStocks().length;
  $("tag-batch-submit").disabled = busy || !canManageTags() || !ready || state.tagBatchSubmitted;
  $("tag-batch-submit").textContent = count ? `添加 ${count} 只股票` : "添加股票";
  $("tag-batch-input").disabled = busy;
  $("tag-batch-preview").querySelectorAll("select").forEach(select => { select.disabled = busy; });
  ["tag-batch-close", "tag-batch-cancel"].forEach(id => { $(id).disabled = busy; });
  $("tag-batch-retry").disabled = busy || state.tagBatchCatalogLoading;
}

function renderTagBatchPreview() {
  const results = state.tagBatchResults || [], stocks = tagBatchStocks();
  $("tag-batch-preview").innerHTML = results.map((item, index) => `<li><span class="tag-batch-query">${escapeHTML(item.query)}</span><div>${item.stock ? `<strong>${escapeHTML(item.stock.name)}</strong><small>${escapeHTML(item.stock.code)}</small>`
    : item.pending ? '<span class="muted">正在匹配…</span>'
    : item.candidates?.length ? `<select data-tag-batch-choice="${index}" aria-label="为${escapeHTML(item.query)}选择股票"><option value="">请选择对应股票</option>${item.candidates.map(stock => `<option value="${escapeHTML(stock.code)}">${escapeHTML(stock.name)} · ${escapeHTML(stock.code)}</option>`).join("")}</select>`
    : `<span class="tag-batch-missing">${escapeHTML(item.error || "未找到已收录股票，请修改名称或代码。")}</span>`}</div></li>`).join("");
  $("tag-batch-summary").textContent = results.length ? `已识别 ${stocks.length} 只股票${results.some(item => !item.stock) ? "，请处理未匹配或待选择的项目。" : "，重复股票已自动去重。"}` : "可一次输入多只股票，输入后自动匹配。";
  updateTagBatchControls();
}

function cancelTagBatchSearch() {
  clearTimeout(state.tagBatchTimer);
  state.tagBatchGeneration = (state.tagBatchGeneration || 0) + 1;
  Object.entries(state.requests).forEach(([key, controller]) => { if (key.startsWith("tag-batch-search-")) controller.abort(); });
}

async function loadTagBatchCatalog() {
  if (state.tagBatchSaving) return;
  const session = state.tagBatchSession, name = state.tagBatchName;
  state.tagBatchCatalogLoading = true;
  state.tagBatchRevision = null;
  tagBatchError(); updateTagBatchControls();
  try {
    const catalog = await request("/api/tags", "tag-batch-catalog");
    if (!catalog || session !== state.tagBatchSession || !$("tag-batch-dialog").open) return;
    const tag = catalog.tags.find(tag => tag.name.toLocaleLowerCase() === name.toLocaleLowerCase());
    if (!tag) throw new Error("这个标签已不存在，请关闭后刷新页面。");
    state.tagBatchName = tag.name;
    state.tagBatchRevision = catalog.revision;
    applyTagOrder(catalog);
  } catch (error) {
    if (session === state.tagBatchSession && $("tag-batch-dialog").open) tagBatchError(error.message);
  } finally {
    if (session === state.tagBatchSession) { state.tagBatchCatalogLoading = false; updateTagBatchControls(); }
  }
}

async function openTagBatch(name) {
  if (!canManageTags() || state.tagBatchSaving) return;
  cancelTagBatchSearch();
  state.tagBatchSession = (state.tagBatchSession || 0) + 1;
  state.tagBatchName = name;
  state.tagBatchRevision = null;
  state.tagBatchResults = [];
  state.tagBatchSubmitted = false;
  state.tagBatchResolving = false;
  $("tag-batch-input").value = "";
  $("tag-batch-title").textContent = `添加股票到「${name}」`;
  $("tag-batch-feedback").textContent = "";
  tagBatchError(); renderTagBatchPreview();
  if (!$("tag-batch-dialog").open) $("tag-batch-dialog").showModal();
  $("tag-batch-input").focus();
  await loadTagBatchCatalog();
}

function closeTagBatch() {
  if (state.tagBatchSaving) return;
  cancelTagBatchSearch();
  state.tagBatchSession = (state.tagBatchSession || 0) + 1;
  state.requests["tag-batch-catalog"]?.abort();
  $("tag-batch-dialog").close();
}

async function resolveTagBatchInput() {
  if (state.tagBatchSaving || !$("tag-batch-dialog").open) return;
  cancelTagBatchSearch();
  const generation = state.tagBatchGeneration;
  let tokens;
  try { tokens = tagBatchTokens($("tag-batch-input").value); }
  catch (error) { state.tagBatchResults = []; state.tagBatchResolving = false; tagBatchError(error.message); renderTagBatchPreview(); return; }
  state.tagBatchResults = tokens.map(query => ({query, pending: true}));
  state.tagBatchResolving = true;
  renderTagBatchPreview();
  let cursor = 0;
  const current = () => generation === state.tagBatchGeneration && $("tag-batch-dialog").open;
  const worker = async () => {
    while (current() && cursor < tokens.length) {
      const index = cursor++, query = tokens[index];
      try {
        const data = await request(`/api/stocks?${new URLSearchParams({q: query})}`, `tag-batch-search-${index}`);
        if (!current()) return;
        if (!data) throw new Error("读取失败，请修改输入后重试。");
        const rows = data.rows || [], exact = rows.filter(row => row.code === query || row.name === query || row.initials === query.toUpperCase());
        state.tagBatchResults[index] = {query, candidates: rows, stock: exact.length === 1 ? exact[0] : rows.length === 1 ? rows[0] : null};
      } catch (error) {
        if (!current()) return;
        state.tagBatchResults[index] = {query, error: error.message};
      }
      renderTagBatchPreview();
    }
  };
  await Promise.all(Array.from({length: Math.min(4, tokens.length)}, worker));
  if (current()) { state.tagBatchResolving = false; renderTagBatchPreview(); }
}

function changeTagBatchInput() {
  if (state.tagBatchSaving) return;
  cancelTagBatchSearch();
  state.tagBatchResults = [];
  state.tagBatchSubmitted = false;
  state.tagBatchResolving = Boolean($("tag-batch-input").value.trim());
  $("tag-batch-feedback").textContent = "";
  tagBatchError(); renderTagBatchPreview();
  state.tagBatchTimer = setTimeout(resolveTagBatchInput, 250);
}

async function saveTagBatch(event) {
  event.preventDefault();
  const results = state.tagBatchResults || [];
  if (!$("tag-batch-dialog").open || !canManageTags() || state.tagBatchSaving || state.tagBatchResolving || state.tagBatchSubmitted || !state.tagBatchRevision
    || !results.length || results.some(item => !item.stock)) return;
  state.tagBatchSaving = true;
  tagBatchError(); updateTagBatchControls();
  try {
    const data = await request("/api/tag-stocks", "tag-batch-save", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({tag: state.tagBatchName, codes: tagBatchStocks().map(stock => stock.code), revision: state.tagBatchRevision})});
    if (!data) throw new Error("未能确认保存结果，请刷新标签信息后重试。");
    state.tagBatchSubmitted = true;
    state.tagBatchRevision = data.catalog.revision;
    applyTagOrder(data.catalog);
    $("tag-batch-feedback").textContent = `已添加 ${data.added} 只股票${data.existing ? `，${data.existing} 只已在标签中` : ""}。`;
    await refreshAfterTagWrite();
  } catch (error) { tagBatchError(error.message); }
  finally { state.tagBatchSaving = false; updateTagBatchControls(); }
}

function bindTagBatch() {
  $("date-table-area").addEventListener("click", event => {
    const button = event.target.closest("[data-add-sector-tag]");
    if (button) openTagBatch(button.dataset.addSectorTag);
  });
  ["tag-batch-close", "tag-batch-cancel"].forEach(id => $(id).addEventListener("click", closeTagBatch));
  $("tag-batch-dialog").addEventListener("cancel", event => { event.preventDefault(); closeTagBatch(); });
  $("tag-batch-input").addEventListener("input", changeTagBatchInput);
  $("tag-batch-form").addEventListener("submit", saveTagBatch);
  $("tag-batch-retry").addEventListener("click", loadTagBatchCatalog);
  $("tag-batch-preview").addEventListener("change", event => {
    const select = event.target.closest("[data-tag-batch-choice]");
    if (!select || state.tagBatchSaving) return;
    const item = state.tagBatchResults?.[Number(select.dataset.tagBatchChoice)];
    if (!item) return;
    item.stock = item.candidates.find(stock => stock.code === select.value) || null;
    renderTagBatchPreview();
  });
}

function renderMeta(meta) {
  $("app-version").textContent = meta.app_version ? `${meta.app_version.channel} · v${meta.app_version.version}` : "";
  $("app-version").hidden = !meta.app_version;
  loadShareholderAlerts();
  document.documentElement.classList.toggle("read-only", !canEditTags());
  $("nav-blacklist").disabled = false;
  $("nav-tags").disabled = false;
  $("storage-panel").hidden = !meta.capabilities?.local_storage;
  $("ebk-panel").hidden = !meta.capabilities?.local_ebk_export;
  $("folder-settings-panel").hidden = $("storage-panel").hidden && $("ebk-panel").hidden;
  $("search-settings-panel").hidden = !meta.capabilities?.personal_preferences;
  $("nav-settings").hidden = $("folder-settings-panel").hidden && $("search-settings-panel").hidden;
  $("nav-abnormal").hidden = !meta.capabilities?.abnormal;
  updateBlacklistControls();
  state.latestLimitUps = new Map((meta.latest_limit_ups || []).map(row => [String(row.code), Number(row.boards)]));
  state.liveLimitUps = new Map((meta.live?.limit_ups || []).map(row => [String(row.code), Number(row.boards)]));
  const coverage = meta.coverage || {};
  const dates = [...new Set(meta.dates || [])].sort();
  meta.dates = dates;
  meta.query_dates = [...new Set([...dates, ...(meta.live?.dates || [])])].sort();
  meta.search_dates = meta.live?.news_date ? [...meta.query_dates, meta.live.news_date] : meta.query_dates;
  meta.minute_dates = [...(meta.minute_dates || meta.query_dates)].sort();
  $("range-label").textContent = `${dateLabel(meta.available_start || meta.range_start)} — ${dateLabel(meta.available_end || meta.range_end)}`;
  $("range-detail").textContent = `${numberValue(coverage.days)} 个有数据交易日 · 本地历史库`;
  $("footer-source").textContent = "公开数据";
  $("trade-date").min = meta.search_dates[0] || "";
  $("trade-date").max = meta.search_dates.at(-1) || "";
  $("latest-date").disabled = !meta.search_dates.length;

  clearTimeout(state.metaPoll);
  const {auto_update_status: autoStatus, industry_status: industryStatus, registration_status: registrationStatus} = meta;
  const updating = autoStatus === "updating" || industryStatus === "updating" || registrationStatus === "updating" || meta.convertible_bond_status === "updating" || meta.suspension_updating || meta.cycle_verification_updating;
  state.metaPoll = setTimeout(refreshMeta, Math.min(updating ? 3000 : 60000, meta.live?.news_opens_in_ms ?? 60000));
}

async function refreshMeta() {
  // Returning to the tab already triggers a refresh. Leave hidden tabs idle.
  if (document.hidden) return;
  if ($("tag-dialog").open) {
    clearTimeout(state.metaPoll);
    state.metaPoll = setTimeout(refreshMeta, 3000);
    return;
  }
  try {
    const previousIndustry = state.meta?.industry_fetched_at;
    const previousConcepts = state.meta?.concept_fetched_at;
    const previousBonds = state.meta?.convertible_bond_fetched_at;
    const previousTagAliases = state.meta?.tag_alias_revision;
    const previousTagCatalog = state.meta?.tag_catalog_revision;
    const previousRegistration = state.meta?.registration_fetched_at;
    const previousStart = state.meta?.available_start;
    const previousEnd = state.meta?.available_end;
    const previousRecords = state.meta?.coverage?.records;
    const previousRevision = state.meta?.archive_updated_at;
    const previousConfirmed = state.meta?.latest_date;
    const previousLatest = state.meta?.search_dates?.at(-1) || state.meta?.query_dates?.at(-1) || previousConfirmed;
    const previousNewsDate = state.meta?.live?.news_date;
    const previousMinuteDates = state.meta?.minute_dates;
    const previousLive = state.meta?.live?.fetched_at;
    const previousLiveDate = state.meta?.live?.date;
    const previousClosing = state.meta?.closing_speed_update;
    const previousSuspension = state.meta?.suspension_revision;
    const meta = await request("/api/meta", "meta");
    if (meta && !document.hidden) {
      if (meta.storage_revision !== state.meta?.storage_revision || meta.storage_id !== state.meta?.storage_id) {
        reloadChangedArchive();
        return;
      }
      state.meta = meta; renderMeta(meta);
      loadSiteLinks();
      const archiveChanged = meta.archive_updated_at !== previousRevision || meta.available_start !== previousStart || meta.available_end !== previousEnd || meta.coverage?.records !== previousRecords;
      const limitPoolChanged = archiveChanged || meta.latest_date !== previousConfirmed || meta.live?.date !== previousLiveDate || meta.live?.fetched_at !== previousLive;
      const profilesChanged = meta.industry_fetched_at !== previousIndustry || meta.registration_fetched_at !== previousRegistration || meta.concept_fetched_at !== previousConcepts || meta.convertible_bond_fetched_at !== previousBonds || meta.tag_alias_revision !== previousTagAliases || meta.tag_catalog_revision !== previousTagCatalog;
      const latestQuery = (meta.search_dates || meta.query_dates).at(-1);
      const followingLatest = !$("trade-date").value || $("trade-date").value === previousLatest;
      const queryDateChanged = followingLatest && latestQuery && latestQuery !== previousLatest;
      const marketReady = previousNewsDate === $("trade-date").value && previousNewsDate !== meta.live?.news_date;
      if (queryDateChanged) {
        $("trade-date").value = latestQuery;
        if (["date", "stock"].includes(state.tab)) updateURL({replace: true});
      }
      updateDateNavigation();
      const retryDate = state.tab === "date" && state.dateFailureQuery && state.dateFailureQuery === String(getDateQuery());
      if ($("cycle-day-dialog").open) {
        const input = $("cycle-day-date");
        globalThis.TradingCalendar?.sync(input, meta.query_dates);
        if (limitPoolChanged) updateStockCardHighlights($("cycle-day-results"), input.value);
      }
      if (limitPoolChanged && state.tab === "date" && state.dateData?.date === $("trade-date").value) {
        updateStockCardHighlights($("date-view"), state.dateData.date);
      }
      if (state.tab === "abnormal") abnormalPage.updateDateField();
      if (state.tab === "intraday" && String(meta.minute_dates) !== String(previousMinuteDates)) {
        if (state.intradayPane === "compare") intradayComparisonUI.syncContext();
        else updateMinuteDateNavigation();
      }
      const liveChanged = meta.live?.fetched_at !== previousLive &&
        (meta.live?.dates?.includes($("trade-date").value) || previousLiveDate === $("trade-date").value);
      const closing = meta.closing_speed_update;
      const closingChanged = closing && closing.date === $("trade-date").value &&
        (closing.date !== previousClosing?.date || closing.fetched_at !== previousClosing?.fetched_at);
      const rankings = state.dateData?.daily_leaders;
      const missingTodayTimes = state.dateData?.date === meta.live?.today && state.dateData.date === $("trade-date").value &&
        (state.dateData.time_coverage?.missing || rankings?.afternoon?.missing || rankings?.consecutive?.afternoon?.missing);
      const auctionReadDue = meta.capabilities?.edit_tags && state.dateData?.date === $("trade-date").value &&
        (rankings?.morning?.auction_missing || rankings?.consecutive?.morning?.auction_missing) &&
        Date.now() - state.dateLastReadAt >= (state.dateData.date === meta.live?.today ? 60000 : 300000);
      const marketCapsReadDue = state.tab === "date" && meta.capabilities?.edit_tags &&
        state.dateData?.date === $("trade-date").value && Date.now() - state.dateLastReadAt >= 300000 &&
        dateMarketCapRows(state.dateData).some(row => row.close > 0 && !(row.total_market_cap > 0));
      if (state.tab === "date" && $("trade-date").value && meta.capabilities?.limit_down &&
          (retryDate || profilesChanged || archiveChanged || $("trade-date").value === meta.live?.today)) {
        void loadDateDown(String(getDateQuery()), true);
      }
      if (state.tab === "date" && $("trade-date").value && meta.capabilities?.limit_broken) {
        const retryAt = currentDateBroken()?.retryAt;
        if ((!retryAt || retryAt <= Date.now()) && (retryDate || profilesChanged || archiveChanged ||
            $("trade-date").value === meta.live?.today || (state.dateDetail === "broken" && retryAt))) {
          void loadDateBroken(String(getDateQuery()), true);
        }
      }
      if (state.tab === "date" && (retryDate || archiveChanged || profilesChanged || liveChanged || queryDateChanged || marketReady ||
          state.dateRefreshDeferred || missingTodayTimes || auctionReadDue || marketCapsReadDue || meta.suspension_revision !== previousSuspension)) loadDate({quiet: true});
      else if (state.tab === "date" && state.dateData) {
        renderDateStatus(state.dateData);
        if (closingChanged || state.dateClosingDeferred) void refreshClosingSpeed(state.dateData);
      }
      if (state.tab === "stock" && (archiveChanged || profilesChanged || meta.suspension_revision !== previousSuspension)) loadStock({remember: false, quiet: true});
      if (state.tab === "intraday" && profilesChanged) loadIntraday();
      else if (state.tab === "intraday") refreshVisibleMinuteData();
      if (state.tab === "blacklist" && profilesChanged) loadBlacklist();
    }
  } catch {
    clearTimeout(state.metaPoll);
    state.metaPoll = setTimeout(refreshMeta, 60000);
  }
}

function updateDateNavigation() {
  const date = $("trade-date").value;
  const dates = state.meta?.search_dates || state.meta?.query_dates || state.meta?.dates || [];
  globalThis.TradingCalendar?.sync($("trade-date"), dates);
  $("prev-date").disabled = !dates.some((item) => item < date);
  $("next-date").disabled = !dates.some((item) => item > date);
}
function getDateQuery() {
  return new URLSearchParams({date: $("trade-date").value, exclude_st: state.excludeST ? "1" : "0",
    exclude_gem: state.excludeGEM ? "1" : "0", exclude_star: state.excludeSTAR ? "1" : "0", exclude_bse: state.excludeBSE ? "1" : "0"});
}

function updateDateSector(data, query, sameQuery) {
  // 只有首板名单、标签或历史档案变化才需要重算板块相似度。
  const meta = state.meta;
  const sectorKey = data.sector_pending && JSON.stringify([query, data.data_status, meta.archive_updated_at,
    meta.tag_catalog_revision, meta.tag_alias_revision, meta.industry_fetched_at, meta.concept_fetched_at,
    data.rows.filter(row => row.boards === 1).map(row => [row.code, row.tags])]);
  if (data.sector_pending && sameQuery) {
    data.sector_similarity = state.dateData?.sector_similarity;
    if (state.dateSector?.key === sectorKey && state.dateSector.result) {
      data.sector_similarity = state.dateSector.result;
      data.sector_pending = false;
    }
  }
  if (data.sector_pending && state.dateSector?.key !== sectorKey) {
    const sector = state.dateSector = {key: sectorKey};
    const current = () => state.dateSector === sector && state.tab === "date" && query === String(getDateQuery());
    clearTimeout(state.dateSectorTimer);
    state.dateSectorTimer = setTimeout(async () => {
      try {
        if (!current()) return;
        const result = await request(`/api/date/sector?${query}`, "date-sector");
        if (!result || !current()) return;
        sector.result = result.sector_similarity;
        state.dateData.sector_similarity = sector.result;
        state.dateData.sector_pending = false;
        renderHistoricalSimilarity(state.dateData);
      } catch {
        if (current()) renderHistoricalSimilarity(state.dateData, "板块相似度暂未读取，下次进入时重试");
      } finally {
        if (state.dateSector === sector && !sector.result) state.dateSector = null;
      }
    }, 300);
  }
}

async function loadDate({quiet = false, restorePreview = false} = {}) {
  if (!state.meta) return;
  state.dateRefreshDeferred = false;
  state.dateClosingDeferred = false;
  state.requests["date-tail"]?.abort();
  if (state.dateSharesTimer) { clearTimeout(state.dateSharesTimer); state.dateSharesTimer = null; }
  if (state.dateClosingTimer) { clearTimeout(state.dateClosingTimer); state.dateClosingTimer = null; }
  if (!quiet) setView("date", false);
  $("date-detail-broken").hidden = !state.meta.capabilities?.limit_broken;
  const day = $("trade-date").value;
  if (day !== state.dateData?.date) state.requests["date-market-caps"]?.abort();
  const waiting = day === state.meta.live?.news_date;
  $("date-waiting").hidden = !waiting;
  $("date-highlights").hidden = waiting;
  $("date-results-panel").hidden = waiting;
  if (!day || waiting) {
    state.requests.date?.abort(); state.dateData = null; state.dateQuery = null; clearError(); setStats("date-stats");
    state.requests["date-down"]?.abort(); state.dateDown = null;
    state.requests["date-broken"]?.abort(); state.dateBroken = null;
    $("date-provisional").hidden = true;
    if (waiting) {
      $("date-subtitle").textContent = dateLabel(day);
      $("date-waiting").innerHTML = emptyHTML("等待今日行情", "行情到达后，本页会自动更新。", "calendar");
      if (!quiet) { updateDateNavigation(); updateURL(); }
      return;
    }
    if (state.meta?.capabilities?.limit_down) renderDateDownMetric();
    renderHistoricalSimilarity();
    renderDateLeaders();
    const available = Boolean(state.meta?.dates?.length);
    $("date-table-area").innerHTML = emptyHTML(available ? "请选择查询日期" : "还没有可查询的交易日", available ? "选择实验数据区间内的日期，查看对应的来源池记录。" : "等待历史数据收录完成后，即可按日期查看涨停记录。", "calendar");
    $("date-table-area").setAttribute("aria-busy", "false");
    $("date-result-count-up").textContent = "0";
    $("date-result-count-down").textContent = "—";
    $("date-result-count-broken").textContent = "—";
    $("prev-date").disabled = true; $("next-date").disabled = true;
    $("date-subtitle").textContent = "选择交易日，查看涨跌停股票明细。";
    $("date-coverage-note").textContent = "仅供参考"; updateURL(); return;
  }
  const query = String(getDateQuery());
  const sameQuery = state.dateQuery === query;
  const keepVisible = sameQuery || (quiet && state.dateData?.date === $("trade-date").value);
  const backgroundRefresh = quiet && sameQuery;
  if (!backgroundRefresh) clearError();
  // Start the read before clearing the previous day's cards. A recent, validated
  // archive in this tab can be painted immediately while its ETag is checked.
  let recent;
  state.dateLastReadAt = Date.now();
  const main = requestDateWithNotes(`/api/date?${query}&sector=0`, "date", {
    reuse: true, priority: "high",
    onCached(data, validatedAt) {
      if (!keepVisible && validatedAt && Date.now() - validatedAt < 60000 &&
          day < state.meta.live?.today && data.date === day && data.data_status === "ok" && !data.provisional) recent = data;
    },
    onReadRetry() {
      if (!keepVisible) $("date-subtitle").textContent = recent ? `${day} · 正在重新核对归档记录…` : "正在重新连接本地服务…";
    },
  });
  if (!keepVisible) {
    if (state.dateSectorTimer) clearTimeout(state.dateSectorTimer);
    state.dateSector = null;
    state.requests["date-sector"]?.abort();
    state.dateData = null;
    state.dateQuery = null;
    state.dateFailureQuery = null;
  }
  if (!keepVisible && !recent) {
    $("date-provisional").hidden = true;
    $("date-subtitle").textContent = "正在读取当日数据…";
    renderHistoricalSimilarity(null, "正在对比历史首板数据…");
    renderDateLeaders(null, "正在读取排名…");
    $("date-table-area").innerHTML = loadingHTML();
    $("date-table-area").setAttribute("aria-busy", "true");
    $("date-result-count-up").textContent = "—";
    if (state.dateDown?.query !== query) $("date-result-count-down").textContent = "—";
    $("date-coverage-note").textContent = "仅供参考";
    $("date-coverage-note").title = "";
    setStats("date-stats");
  } else if (keepVisible && !sameQuery) {
    $("date-subtitle").textContent = "正在更新筛选结果…";
    $("date-table-area").setAttribute("aria-busy", "true");
  }
  try {
    if (!quiet) {
      updateDateNavigation();
      updateURL();
    }
    loadShareholderAlerts();
    if (recent) {
      state.dateData = recent;
      renderDate(recent);
      state.dateQuery = query;
      $("date-subtitle").textContent = `${day} · 正在核对归档记录…`;
    }
    if (state.meta.capabilities?.limit_down) void loadDateDown(query, !quiet);
    if (state.meta.capabilities?.limit_broken) void loadDateBroken(query, !quiet);
    const data = await main;
    if (!data || state.tab !== "date" || query !== String(getDateQuery())) return;
    const marketCaps = state.dateMarketCaps;
    if (marketCaps && marketCaps.date === data.date) applyDateMarketCaps(dateMarketCapRows(data), marketCaps.quotes);
    updateDateSector(data, query, sameQuery);
    if (state.dateQuery !== query || data !== state.dateData || state.dateGrouping !== state.grouping ||
        state.renderedIndustryLayout !== state.industryLayout || state.renderedSearchDefaultSort !== state.searchDefaultSort) {
      const scroll = quiet ? $("date-table-area").querySelector(".industry-board")?.scrollLeft : null;
      const position = quiet ? {left: window.scrollX, top: window.scrollY, behavior: "instant"} : null;
      state.dateData = data;
      renderDate(data);
      state.dateQuery = query;
      if (scroll != null) { const board = $("date-table-area").querySelector(".industry-board"); if (board) board.scrollLeft = scroll; updateIndustryNavigation(); }
      if (position) window.scrollTo(position);
    } else {
      renderDateStatus(data);
      if ((state.dateDetail || "up") === "up") $("date-table-area").setAttribute("aria-busy", "false");
    }
    if (state.stockPreview && state.stockPreview.pageDay !== data.date) closeStockPreview(false);
    globalThis.refreshPreviewGroups?.(data.date);
    if (restorePreview) restoreStockPreview();
    void globalThis.loadStrongLinkAlerts?.();
    void loadDateMarketCaps(data);
    const attempted = state.dateTimesRequested ||= new Map();
    const today = data.date === state.meta?.live?.today;
    const leaders = data.daily_leaders;
    const micro = leaders?.micro, consecutiveMicro = leaders?.consecutive?.micro;
    const missingAuctions = leaders?.morning?.auction_missing || leaders?.consecutive?.morning?.auction_missing;
    const retryAt = micro?.retry_at || consecutiveMicro?.retry_at;
    const needsLeaders = leaders?.needs_collection || retryAt && Date.parse(retryAt) <= Date.now();
    const refreshRankings = () => {
      if (state.tab !== "date" || query !== String(getDateQuery())) return;
      if (document.hidden || $("tag-dialog").open) state.dateRefreshDeferred = true;
      else return loadDate({quiet: true});
    };
    if (retryAt && state.meta?.capabilities?.edit_tags === true) {
      state.dateSharesTimer = setTimeout(refreshRankings, Math.max(60000, Date.parse(retryAt) - Date.now()));
    }
    const tail = leaders?.tail;
    let tailCollecting = tail?.status === "collecting";
    if (tail?.needs_collection && state.meta?.capabilities?.edit_tags === true) {
      // All filter combinations share the same daily scan, even while its start request is pending.
      const scans = state.dateClosingRequested ||= new Map();
      if (!scans.has(data.date)) {
        scans.set(data.date, request("/api/intraday/closing-speed", "date-closing", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: data.date})}));
      }
      try {
        const started = await scans.get(data.date);
        tailCollecting ||= started?.status === "collecting";
      } catch (error) {
        if (state.dateData === data) $("tail-leaders-rule").title = error.message;
      }
    }
    if (tailCollecting && state.tab === "date" && state.dateData === data && query === String(getDateQuery())) {
      clearTimeout(state.dateClosingTimer);
      state.dateClosingTimer = setTimeout(() => refreshClosingSpeed(data), 2500);
    }
    let retryInterval = today ? 60000 : micro?.missing || consecutiveMicro?.missing ? 600000 : 3600000;
    if (missingAuctions && !(today && data.time_coverage?.missing)) retryInterval = 300000;
    const retryDue = !attempted.has(data.date) || Date.now() - attempted.get(data.date) >= retryInterval;
    if (["ok", "provisional"].includes(data.data_status) && state.meta?.capabilities?.edit_tags === true && (data.time_coverage?.missing || needsLeaders) && retryDue) {
      attempted.set(data.date, Date.now());
      try {
        const force = !today && data.time_coverage?.cached && data.time_coverage.missing ? true : undefined;
        await request("/api/intraday/timeline/times", "date-times", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: data.date, details: true, force})});
        if (state.tab === "date" && state.dateData === data && query === String(getDateQuery())) await loadDate({quiet: true});
      } catch { /* Keep unknown clocks visible when the source cannot supplement this date. */ }
    }
  } catch (error) {
    if (backgroundRefresh || state.tab !== "date" || query !== String(getDateQuery())) return;
    showError(error, loadDate);
    if (keepVisible || recent) {
      if ((state.dateDetail || "up") === "up") $("date-table-area").setAttribute("aria-busy", "false");
      if (recent) $("date-subtitle").textContent = `${day} · 核对失败，暂时显示上次读取的记录`;
      else if (!sameQuery) $("date-subtitle").textContent = "筛选更新失败，仍显示上一次的结果";
      return;
    }
    state.dateFailureQuery = query;
    $("date-subtitle").textContent = "当日数据暂未读取成功";
    renderHistoricalSimilarity(null, "当日数据读取失败，暂无比较结果");
    renderDateLeaders(null, "当日数据读取失败，暂无排名");
    if ((state.dateDetail || "up") === "up") {
      $("date-table-area").innerHTML = emptyHTML("未能加载这个交易日", "请检查本地服务或点击上方「重新加载」。", "calendar");
      $("date-table-area").setAttribute("aria-busy", "false");
    }
  }
}

async function refreshClosingSpeed(data) {
  const query = state.dateQuery;
  const current = () => state.tab === "date" && state.dateData === data && query === String(getDateQuery());
  if (!current()) return;
  clearTimeout(state.dateClosingTimer);
  state.dateClosingDeferred = document.hidden || $("tag-dialog").open;
  if (state.dateClosingDeferred) return;
  const result = await request(`/api/date/closing-speed?${query}`, "date-tail", {priority: "low", reconnect: true}).catch(error => {
    if (current()) $("tail-leaders-rule").title = error.message;
  });
  if (!result || !current()) return;
  const tail = data.daily_leaders.tail = result.tail;
  if (state.dateMarketCaps?.date === data.date) applyDateMarketCaps(tail.rows, state.dateMarketCaps.quotes);
  renderDateLeaders(data, undefined, ["tail"]);
  if (tail.rows.some(row => row.close > 0 && !(row.total_market_cap > 0))) void loadDateMarketCaps(data);
  if (tail.status === "collecting") state.dateClosingTimer = setTimeout(() => refreshClosingSpeed(data), 2500);
}

function dateMarketCapRows(data) {
  const rows = [...dateLeaderRows(data), ...(data.rows || [])];
  for (const pool of [state.dateBroken?.data, state.dateDown?.data]) {
    if (pool?.date === data.date && pool?.rows) rows.push(...pool.rows);
  }
  return rows;
}

function dateLeaderRows(data = state.dateData) {
  const leaders = data?.daily_leaders;
  return [...(leaders?.tail?.rows || []), ...[leaders, leaders?.consecutive].flatMap(group =>
    ["morning", "afternoon", "micro"].flatMap(key => group?.[key]?.rows || []))];
}

function applyDateMarketCaps(rows, quotes) {
  const changed = new Set();
  for (const row of rows) {
    const quote = quotes[row.code];
    if (row.total_market_cap > 0 || !(row.close > 0) || !quote || !Number.isFinite(quote.total_market_cap) ||
        quote.total_market_cap <= 0 || Math.round(row.close * 100) !== Math.round(quote.close * 100)) continue;
    row.total_market_cap = quote.total_market_cap;
    changed.add(row);
  }
  return changed;
}

async function loadDateMarketCaps(data) {
  if (state.meta?.capabilities?.edit_tags !== true || !data.date) return;
  if (state.dateMarketCaps?.date !== data.date) {
    state.dateMarketCaps = {date: data.date, quotes: {}, attempts: new Map(), pending: false};
  }
  const entry = state.dateMarketCaps;
  if (entry.pending) {
    entry.queued = true;
    return;
  }
  entry.queued = false;
  const now = Date.now();
  const codes = [...new Set(dateMarketCapRows(data).filter(row => !(row.total_market_cap > 0) && row.close > 0 &&
    (!entry.attempts.has(row.code) || now - entry.attempts.get(row.code) >= 60000)).map(row => row.code))];
  if (!codes.length) return;
  const batch = codes.slice(0, 100);
  for (const code of batch) entry.attempts.set(code, now);
  entry.pending = true;
  try {
    const params = new URLSearchParams({date: data.date, codes: batch.join(",")});
    const result = await request(`/api/date/market-caps?${params}`, "date-market-caps", {priority: "low"});
    if (result?.date === data.date) Object.assign(entry.quotes, result.quotes);
    if (!result) for (const code of batch) entry.attempts.delete(code);
  } catch { /* Keep the archived prices and retry missing values on a later date refresh. */ }
  finally { entry.pending = false; }

  const current = state.dateData;
  if (state.tab !== "date" || state.dateMarketCaps !== entry || current?.date !== entry.date ||
      state.dateQuery !== String(getDateQuery())) return;
  const changed = applyDateMarketCaps(dateMarketCapRows(current), entry.quotes);
  if (changed.size && dateLeaderRows(current).some(row => changed.has(row))) renderDateLeaders(current);
  const visible = state.dateDetail === "broken" ? state.dateBroken?.data : state.dateDetail === "down" ? state.dateDown?.data : current;
  if (visible?.date === current.date && visible.rows?.some(row => changed.has(row))) {
    const area = $("date-table-area");
    const left = area.querySelector(".industry-board")?.scrollLeft;
    const position = {left: window.scrollX, top: window.scrollY, behavior: "instant"};
    renderDateDetails(current);
    const board = area.querySelector(".industry-board");
    if (board && left != null) { board.scrollLeft = left; updateIndustryNavigation(); }
    window.scrollTo(position);
  }
  if (entry.queued || current !== data || codes.length > batch.length) void loadDateMarketCaps(current);
}

function applySavedTierNote(data, note) {
  if (note.first_board_date) (data.first_board_notes ||= {})[note.first_board_date] = note.content;
  else if (data.date === note.date) (data.tier_notes ||= {})[note.boards] = note.content;
}

async function requestDateWithNotes(path, channel, options) {
  const reads = state.tierNoteReads ||= new Map();
  const writes = [];
  reads.set(channel, writes);
  try {
    const data = await request(path, channel, {...options, reconnect: true});
    // A save may finish while an older trading-day snapshot is still being read.
    if (data) for (const write of writes) applySavedTierNote(data, write);
    return data;
  } finally {
    if (reads.get(channel) === writes) reads.delete(channel);
  }
}

function updateDateOverviewMarkup(element, markup) {
  const rendered = state.dateOverviewMarkup ||= new WeakMap();
  if (rendered.get(element) === markup) return;
  element.innerHTML = markup;
  rendered.set(element, markup);
}

function renderHistoricalSimilarity(data = null, initialMessage = "获取当日首板数据后自动对比") {
  for (const [id, key, sector] of [["historical-similarity", "historical_similarity", false], ["historical-sector-similarity", "sector_similarity", true]]) {
    const preview = $(`${id}-preview`), button = $(`${id}-view`);
    const provisional = $(`${id}-provisional`);
    let message = initialMessage;
    let matchDate = "";
    const similarity = data?.[key];
    if (data && !["ok", "provisional"].includes(data.data_status)) message = "所选日涨停数据尚未收录，暂无法比较";
    else if (similarity) {
      if (!similarity.current_total) message = sector && similarity.pool_total ? "当前首板股票暂无板块标签，无法比较" : "当前筛选下暂无首板股票，无法比较";
      else if (!similarity.compared_days) message = sector && similarity.historical_days ? "历史首板记录暂无可比较的板块标签" : "所选日之前暂无已收录的历史交易日";
      else if (!similarity.match) message = `已对比 ${numberValue(similarity.compared_days)} 个历史交易日，暂无共同${sector ? "板块" : "首板股票"}`;
      else {
        const match = similarity.match;
        const explanation = sector ? `按板块首板家数分布比较（余弦相似度）。所选日 ${numberValue(similarity.tagged_stocks)} / ${numberValue(similarity.pool_total)} 只首板股票有板块标签` : `共同首板 ${numberValue(match.common_count)} 只 ÷ 所选日首板 ${numberValue(similarity.current_total)} 只`;
        updateDateOverviewMarkup(preview, `
          <div class="historical-similarity-metrics">
            <div class="historical-similarity-metric">
              <span class="sr-only">相似日期</span>
              <time datetime="${escapeHTML(match.date)}">${escapeHTML(dateLabel(match.date))}</time>
              <span class="historical-similarity-rate" title="${escapeHTML(explanation)}">相似度 <strong>${numberValue(match.similarity_pct, 1)}%</strong></span>
            </div>
            <div class="historical-similarity-metric">
              <div class="historical-similarity-count"><strong>${numberValue(match.common_count)}</strong><span>${sector ? "个" : "只"}</span></div>
              <span>${sector ? "共同板块" : "共同首板"}</span>
            </div>
          </div>`);
        matchDate = match.date;
      }
    }
    if (!matchDate && (state.dateOverviewMarkup?.has(preview) || preview.textContent !== message)) {
      preview.textContent = message;
      state.dateOverviewMarkup?.delete(preview);
    }
    const hideBadge = !(matchDate && data.provisional);
    if (provisional.hidden !== hideBadge) provisional.hidden = hideBadge;
    if (button.hidden !== !matchDate) button.hidden = !matchDate;
    if (button.value !== matchDate) button.value = matchDate;
  }
}

function renderDateLeaders(data = null, initialMessage, keys = ["morning", "afternoon", "micro", "tail"]) {
  const leaders = data?.daily_leaders;
  const usable = data && ["ok", "provisional"].includes(data.data_status);
  for (const key of keys) {
    const tail = key === "tail";
    const group = !tail && state.dateLeaderBoards?.[key] === "consecutive" ? leaders?.consecutive : leaders;
    const list = $(`${key}-leaders`), ranking = group?.[key];
    const scopePending = tail && ranking?.scope_pending;
    const rows = scopePending ? [] : ranking?.rows || [];
    const sealRanking = key === "morning" || key === "afternoon";
    const missing = scopePending ? 0 : ranking?.missing || 0;
    const missingAuction = key === "morning" ? ranking?.auction_missing || 0 : 0;
    const missingTime = missing - missingAuction;
    const missingReason = sealRanking ? [
      missingTime && `${numberValue(missingTime)} 只缺首次封板时间`,
      missingAuction && `${numberValue(missingAuction)} 只缺 09:25 竞价数据`,
    ].filter(Boolean).join(" · ") : missing ? `${numberValue(missing)} 只资料待补齐` : "";
    const missingNote = missingReason && `${missingReason}${rows.length ? "，仅列已知排名" : ""}`;
    if (!tail) {
      const badge = $(`${key}-leaders-provisional`);
      const provisional = Boolean(usable && ranking && data.provisional);
      if (key === "micro") {
        const text = [provisional ? "盘中暂定" : "", usable ? missingNote : ""].filter(Boolean).join(" · ");
        if (badge.textContent !== text) badge.textContent = text;
        if (badge.hidden !== !text) badge.hidden = !text;
      } else if (badge.hidden !== !provisional) badge.hidden = !provisional;
    }
    if (tail) {
      const scope = [state.excludeST && "隐藏 ST", state.excludeGEM && "隐藏创业板", state.excludeSTAR && "屏蔽科创板", state.excludeBSE && "屏蔽北交所"].filter(Boolean).join(" · ") || "全部 A 股";
      const rule = $("tail-leaders-rule");
      const text = `${scope} · 14:59—15:00`;
      if (rule.textContent !== text) rule.textContent = text;
      const title = [
        scope,
        ranking && (scopePending ? "全市场股票目录待补齐" : `分时覆盖 ${numberValue(ranking.covered)} / ${numberValue(ranking.total)} 只`),
        missingNote,
        ranking?.status === "collecting" ? "正在采集" : "",
        ranking?.error,
        "按 14:59 至 15:00 的涨幅从高到低取前三，只计上涨股票，涨幅相同按代码排序。",
      ].filter(Boolean).join(" · ");
      if (rule.title !== title) rule.title = title;
    }
    let message = initialMessage ?? (tail ? "选择交易日，查看尾盘涨速" : "获取当日涨停数据后自动排名");
    let markup = "", retry = false, footer = "";
    if (tail && data && !ranking) message = "所选日暂无收盘分时";
    else if (!tail && data && !usable) message = "所选日涨停数据尚未收录";
    else if (ranking) {
      if (rows.length) {
        markup = rows.map((row, index) => {
          const rate = tail ? numberValue(row.closing_speed_pct, 2) : "";
          const closingRate = rate && (rate === "0.00" ? "<0.01%" : `+${rate}%`);
          return renderStockCard(row, {highlightLatest: !data.provisional, leaderRank: index + 1, closingRate, vertical: true});
        }).join("");
      } else {
        if (tail) {
          if (ranking.status === "waiting") message = "当日尚未收盘，收盘后排名";
          else if (scopePending && ranking.status === "error") message = "全市场股票目录读取失败，暂无法排名";
          else if (scopePending) message = ranking.needs_collection && state.meta?.capabilities?.edit_tags ? "正在补齐全市场股票目录…" : "全市场股票目录待补齐";
          else if (ranking.status === "collecting" || (ranking.status === "missing" && ranking.needs_collection && state.meta?.capabilities?.edit_tags)) message = "正在获取收盘分时…";
          else if (ranking.status === "missing") message = "所选日暂无收盘分时";
          else if (!ranking.total) message = ranking.status === "error" ? "收盘分时获取失败，暂无法排名" : "当前筛选下没有股票";
          else if (!ranking.missing) message = "最后 1 分钟暂无上涨的股票";
          else if (ranking.covered) message = "已覆盖股票最后 1 分钟暂无上涨，仍有分时待补齐";
          else message = "资料待补齐，暂无可确认的排名";
        } else {
          const unavailable = sealRanking ? "暂无可确认的排名" : "资料待补齐，暂无可确认的排名";
          message = key === "micro" && ranking.needs_collection && state.meta?.capabilities?.edit_tags ? "正在自动补齐历史股本…"
            : ranking.missing || ranking.status === "error" ? unavailable : "暂无符合条件的股票";
        }
        retry = tail && state.meta?.capabilities?.edit_tags && ["partial", "error"].includes(ranking.status) && (scopePending ? ranking.status === "error" : ranking.missing || !ranking.total);
      }
      if (!tail) footer = key === "micro" ? ranking.note : [missingNote, ranking.note].filter(Boolean).join(" · ");
    }
    if (!markup) markup = `<li class="date-leader-empty">${escapeHTML(message)}</li>`;
    if (retry) markup += '<li class="date-leader-empty"><button type="button" class="button secondary small" data-closing-retry>重新获取</button></li>';
    updateDateOverviewMarkup(list, markup);
    const currentNote = list.nextElementSibling;
    if (!footer) currentNote?.remove();
    else if (currentNote) {
      if (currentNote.textContent !== footer) currentNote.textContent = footer;
    } else {
      const note = document.createElement("p"); note.className = "date-leader-note";
      note.textContent = footer;
      list.after(note);
    }
  }
  if (state.stockPreview) highlightPreviewCards();
}

function renderDate(data) {
  state.dateGrouping = state.grouping;
  renderHistoricalSimilarity(data, data.sector_pending ? "正在对比历史板块…" : undefined);
  renderDateLeaders(data);
  const rows = data.rows || [];
  const stats = data.stats || { total: rows.length, consecutive: rows.filter((row) => row.boards >= 2).length, max_boards: Math.max(0, ...rows.map((row) => Number(row.boards) || 0)), first_boards: rows.filter((row) => row.boards === 1).length };
  setStats("date-stats", {...stats, limit_down: dateDownOverviewCount(currentDateDown()?.data)});
  const suspended = data.suspended_rows || [];
  $("date-height-note").textContent = suspended.length ? `含停牌保留高度 · 当日最高 ${numberValue(data.trading_max_boards)} 板`
    : data.suspension_status === "error" ? "当日池最高 · 停牌资料待核实"
    : ["unknown", "updating"].includes(data.suspension_status) ? "当日池最高 · 停牌资料核查中" : "当前筛选最高高度";
  if ((state.dateDetail || "up") !== "up") renderDateStatus(data);
  renderDateDetails(data);
  if (["unknown", "updating"].includes(data.suspension_status)) {
    clearTimeout(state.metaPoll); state.metaPoll = setTimeout(refreshMeta, 3000);
  }
}

function renderDateStatus(data) {
  const date = data.date || $("trade-date").value;
  const weekday = new Date(`${date}T12:00:00`).toLocaleDateString("zh-CN", {weekday: "long"});
  const live = state.meta?.live?.date === date ? state.meta.live : data.live;
  const stamp = data.fetched_at ? data.fetched_at.slice(11, 19) : "";
  const problem = live?.status === "error" ? " · 获取失败，保留上次数据并重试"
    : live?.status === "waiting" ? " · 来源待更新，保留上次数据并重试"
    : live?.stale ? " · 上次快照，等待更新" : "";
  const freshness = data.provisional ? `${stamp ? `获取于 ${stamp} · ` : ""}每分钟刷新${problem}`
    : data.live ? "盘中来源待更新 · 每分钟自动重试" : "";
  $("date-provisional").hidden = !data.provisional;
  $("date-subtitle").textContent = `${dateLabel(date)} · ${weekday}${freshness ? ` · ${freshness}` : ""}`;
  if ((state.dateDetail || "up") !== "up") return;
  $("date-coverage-note").textContent = freshness ? `${freshness} · 收盘后确认` : "仅供参考";
  $("date-coverage-note").title = data.provisional ? data.coverage_note : "";
}

function currentDateDown() {
  const entry = state.dateDown;
  return entry && entry.query === String(getDateQuery()) ? entry : null;
}

function currentDateBroken() {
  const entry = state.dateBroken;
  return entry?.query === String(getDateQuery()) ? entry : null;
}

function supplementDetailMarketCaps(data) {
  // Either secondary list can arrive after the first batch of quotes.
  if (!data?.date || data.date !== state.dateData?.date || !data.rows?.length) return;
  if (state.dateMarketCaps?.date === data.date) applyDateMarketCaps(data.rows, state.dateMarketCaps.quotes);
  if (data.rows.some(row => row.close > 0 && !(row.total_market_cap > 0))) void loadDateMarketCaps(state.dateData);
}

async function loadDateBroken(query, reload = false) {
  if ($("trade-date").value === state.meta?.live?.news_date) return;
  const entry = state.dateBroken?.query === query ? state.dateBroken : (state.dateBroken = {query});
  const canCollect = () => state.dateDetail === "broken" && entry.data?.needs_collection;
  if (entry.pending || (entry.data && !reload && (!canCollect() || entry.retryAt > Date.now()))) return;
  const current = () => state.tab === "date" && currentDateBroken() === entry;
  const accept = data => {
    entry.data = entry.data?.stats?.total != null && data.stats?.total == null
      ? {...entry.data, stale: true, needs_collection: data.needs_collection, coverage_note: data.coverage_note}
      : data;
  };
  entry.pending = true;
  if (!entry.data) {
    $("date-result-count-broken").textContent = "—";
    if (state.dateDetail === "broken") renderDateDetails();
  }
  try {
    const path = `/api/date/limit-broken?${query}`;
    if (!entry.data || reload) {
      const data = await request(path, "date-broken", {reconnect: true, priority: state.dateDetail === "broken" ? "high" : "low"});
      if (!current() || !data) return;
      const firstList = entry.data?.stats?.total == null && data.stats?.total != null;
      accept(data);
      if (firstList && canCollect()) {
        $("date-result-count-broken").textContent = numberValue(data.stats.total);
        renderDateDetails();
      }
    }
    if (canCollect()) {
      const data = await request(`${path}&refresh=1`, "date-broken");
      if (!data || !current()) return;
      accept(data);
    }
    entry.retryAt = canCollect() ? Date.now() + 60000 : undefined;
  } catch {
    entry.retryAt = Date.now() + 60000;
    entry.data = {...entry.data, stale: entry.data?.stats?.total != null, coverage_note: "炸板数据暂时无法读取"};
  } finally {
    entry.pending = false;
    if (current()) {
      supplementDetailMarketCaps(entry.data);
      globalThis.refreshPreviewGroups?.(entry.data?.date);
      $("date-result-count-broken").textContent = numberValue(entry.data?.stats?.total);
      if (state.dateDetail === "broken") {
        const area = $("date-table-area");
        const left = area.querySelector(".industry-board")?.scrollLeft;
        const top = window.scrollY;
        renderDateDetails();
        const board = area.querySelector(".industry-board");
        if (board && left != null) { board.scrollLeft = left; updateIndustryNavigation(); }
        if (window.scrollY !== top) window.scrollTo({top, behavior: "instant"});
      }
    }
  }
}

function dateDownOverviewCount(data) {
  const marketCount = !state.excludeST && !state.excludeGEM && !state.excludeSTAR && !state.excludeBSE ? data?.market_count : null;
  return marketCount ?? data?.stats?.total;
}

function renderDateDownMetric(data, pending = false) {
  const metric = $("date-limit-down-count");
  metric.textContent = numberValue(dateDownOverviewCount(data));
  $("date-result-count-down").textContent = numberValue(data?.stats?.total);
  metric.title = pending ? "正在读取跌停数据" : [data?.stale ? "保留上次记录" : "", data?.coverage_note].filter(Boolean).join(" · ");
  const fullMarket = !state.excludeST && !state.excludeGEM && !state.excludeSTAR && !state.excludeBSE && data?.market_count != null;
  $("date-limit-down-caption").textContent = data?.source_excludes_st && !state.excludeST && !fullMarket
    ? data?.data_status === "partial" ? "备用明细仅含非 ST" : "盘中仅统计非 ST"
    : "当前筛选结果";
}

async function loadDateDown(query, refresh = false) {
  if ($("trade-date").value === state.meta?.live?.news_date) return;
  const previous = state.dateDown?.query === query ? state.dateDown : null;
  if (previous?.pending || (previous?.data && !refresh)) return;
  const entry = state.dateDown = previous || {query, data: null};
  const current = () => state.tab === "date" && state.dateDown === entry && query === String(getDateQuery());
  entry.pending = true;
  if (!entry.data) {
    renderDateDownMetric(null, true);
    if (state.dateDetail === "down") renderDateDetails();
  }
  try {
    const data = await requestDateWithNotes(`/api/date/limit-down?${query}`, "date-down",
      {priority: state.dateDetail === "down" ? "high" : "low"});
    if (data && current()) {
      entry.data = entry.data?.stats?.total != null && data.stats?.total == null
        ? {...entry.data, stale: true, coverage_note: data.coverage_note, market_count: data.market_count ?? entry.data.market_count} : data;
    }
  } catch {
    entry.data = {...entry.data, stale: dateDownOverviewCount(entry.data) != null, coverage_note: "跌停数据暂时无法读取"};
  } finally {
    entry.pending = false;
    if (current()) {
      supplementDetailMarketCaps(entry.data);
      globalThis.refreshPreviewGroups?.(entry.data?.date);
      renderDateDownMetric(entry.data);
      if (state.dateDetail === "down") {
        const area = $("date-table-area");
        const left = area.querySelector(".industry-board")?.scrollLeft;
        const position = state.renderedDownDate === $("trade-date").value ? {left: window.scrollX, top: window.scrollY, behavior: "instant"} : null;
        renderDateDetails();
        const board = area.querySelector(".industry-board");
        if (board && left != null) { board.scrollLeft = left; updateIndustryNavigation(); }
        if (position) window.scrollTo(position);
      }
    }
  }
}

function renderCompactStock(peer, {highlightLatest, limits, showBoard = false, detailDate = ""}) {
  const code = escapeHTML(peer.code), name = escapeHTML(peer.name);
  const canHighlight = highlightLatest && !peer.suspended;
  const active = canHighlight && limits?.has(String(peer.code));
  const identity = `<strong>${name}</strong><small>${code}</small>`;
  const title = !detailDate ? `<button type="button" class="compact-stock-link" data-stock-code="${code}" data-stock-name="${name}">${identity}</button>`
    : peer.archived === false ? identity
    : `<a class="compact-stock-link" data-stock-detail-link href="${escapeHTML(stockDetailHref(detailDate, peer.code))}" target="_blank" rel="noopener noreferrer" title="查看股票速览，按 Ctrl 或 ⌘ 点击在新标签页打开">${identity}</a>`;
  const shareholder = detailDate || peer.archived === false ? "" : renderShareholderIcon(peer);
  return `<div class="round-peer${active ? " latest-limit-up" : ""}${peer.blacklisted ? " blacklisted-stock" : ""}" data-card-code="${code}" data-preview-name="${name}" tabindex="0"${canHighlight ? ' data-highlight-latest="compact"' : ""}>
    <span class="round-peer-heading">${title}${shareholder}</span>
    <span class="date-compact-meta">${showBoard ? stockBoardBadge(peer, true) : ""}<span class="date-compact-industry text-caption-1-regular">${escapeHTML(peer.industry || "行业待补充")}</span>${peer.blacklisted ? renderStockBlacklistBadge() : ""}</span>
  </div>`;
}

function renderCompactBoard(rows, label, day, pool, summary, content) {
  const suspended = rows.filter(row => row.suspended).length;
  const count = `当日${label} ${numberValue(rows.length - suspended)} 只${suspended ? ` · 停牌 ${numberValue(suspended)} 只` : ""}`;
  const note = pool ? `<span data-stock-card-priority-note>${stockCardPriorityNote(day, pool)}</span>` : "";
  return `<div class="round-opponents date-compact-board"><span>${count}${summary}${note}</span>${content}</div>`;
}

function renderCompactTiers(rows, {label, day, highlightLatest, renderCard = renderCompactStock}) {
  const byFirstTime = label === "涨停";
  const pool = highlightLatest ? stockCardLimitPool() : null;
  const limits = pool && day !== pool.date ? pool.limits : null;
  const tiers = new Map();
  for (const peer of rows) {
    const boards = Number(peer.boards) || 0;
    if (!tiers.has(boards)) tiers.set(boards, []);
    tiers.get(boards).push(peer);
  }
  const groups = [...tiers].sort(([a], [b]) => b - a).map(([boards, stocks]) => {
    const tierLabel = boards === 1 && label === "涨停" ? "首板" : boards > 0 ? `${numberValue(boards)} 板`
      : label === "炸板" ? label : "板数待核实";
    stocks.sort(byFirstTime ? compareStockFirstTime : (a, b) => a.code.localeCompare(b.code));
    const cards = stocks.map(peer => renderCard(peer, {highlightLatest, limits}));
    return `<section class="round-cohort-group" data-boards="${boards}" aria-label="${tierLabel}"><h5>${tierLabel} <span>${numberValue(stocks.length)} 只</span></h5><div class="round-cohort-grid">${cards.join("")}</div></section>`;
  }).join("");
  const tierCount = tiers.size - Number(tiers.has(0));
  return renderCompactBoard(rows, label, day, pool, tierCount ? ` · ${tierCount} 个梯队` : "", groups);
}

function renderDateDetails(up = state.dateQuery === String(getDateQuery()) ? state.dateData : null) {
  const down = state.dateDetail === "down";
  const broken = state.dateDetail === "broken";
  const supplemental = down || broken;
  const compact = state.dateDetailMode === "compact";
  $("industry-layout-switch").hidden = compact || supplemental;
  document.querySelectorAll("[data-grouping]").forEach(button => {
    if (button.dataset.grouping === "industry") button.textContent = compact ? "默认" : "按行业";
    button.setAttribute("aria-pressed", String(button.dataset.grouping === state.grouping));
  });
  document.querySelectorAll("[data-date-detail-mode]").forEach(button => button.setAttribute("aria-pressed",
    String(button.dataset.dateDetailMode === (compact ? "compact" : "detailed"))));
  document.querySelectorAll("[data-industry-layout]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.industryLayout === state.industryLayout)));
  const entry = down ? currentDateDown() : broken ? currentDateBroken() : null;
  const data = supplemental ? entry?.data : up;
  const rows = data?.rows || [];
  const area = $("date-table-area"), cover = $("date-coverage-note");
  const failedUp = !supplemental && !data && state.dateFailureQuery === String(getDateQuery());
  const total = supplemental ? data?.stats?.total : data ? rows.length : null;
  const loading = supplemental ? (broken ? total == null : !data) && Boolean(entry?.pending)
    : !data && Boolean($("trade-date").value && !failedUp);
  const label = broken ? "炸板" : !down ? "涨停" : data?.source_excludes_st && !state.excludeST ? "非 ST 跌停" : "跌停";
  $("date-result-count-up").textContent = numberValue(up ? (up.rows || []).length : null);
  area.setAttribute("aria-busy", String(loading));
  if (down && loading && state.renderedDownDate === $("trade-date").value) return;
  state.renderedDownDate = down && data ? $("trade-date").value : null;
  if (supplemental) {
    const time = data?.fetched_at?.slice(11, 19);
    cover.textContent = [data?.provisional ? "盘中暂定" : "", time && data?.provisional ? `获取于 ${time}` : "",
      data?.stale ? "保留上次记录" : "", data?.coverage_note].filter(Boolean).join(" · ") || "仅供参考";
    cover.title = "";
  } else if (up) renderDateStatus(up);
  else { cover.textContent = "仅供参考"; cover.title = ""; }
  cover.classList.toggle("warning", supplemental ? total == null || Boolean(data?.stale || data?.unverified_boards || (broken && data?.data_status === "partial"))
    : !rows.length || ["partial", "incomplete"].includes(state.meta?.coverage?.status));
  const suspendedRows = supplemental ? [] : data?.suspended_rows || [];
  const day = data?.date || $("trade-date").value;
  // Keep the active input (including its caret and Chinese IME) during live updates.
  if (!broken && document.activeElement?.dataset.tierView === `${day}/${down ? "down" : "up"}`) {
    state.tierRefreshPending = true;
    return;
  }
  state.tierRefreshPending = false;
  state.renderedIndustryLayout = state.industryLayout;
  state.renderedSearchDefaultSort = state.searchDefaultSort;
  state.cardObserver?.disconnect();
  state.cardObserver = state.fillCard = null;
  const pending = typeof IntersectionObserver === "function" ? [] : null;
  if (!loading && (rows.length || suspendedRows.length)) {
    updateDateBoard(area, data, {compactLabel: compact ? label : "", highlightLatest: !supplemental && !data.provisional,
      limitDown: down, limitBroken: broken, suspendedRows, day, pending, tierNotes: data.tier_notes,
      firstBoardNotes: data.first_board_notes});
  } else {
    state.dateBoard = null;
    if (loading) area.innerHTML = loadingHTML();
    else area.innerHTML = failedUp ? emptyHTML("未能加载这个交易日", "请检查本地服务或点击上方「重新加载」。", "calendar")
      : emptyHTML(!$("trade-date").value ? "请选择查询日期" : supplemental && total == null ? `暂无可用${label}数据` : `没有符合条件的${label}记录`,
        data?.coverage_note || (supplemental ? `选择交易日查看${label}明细。` : "这个日期可能不是交易日、尚未收录，或没有满足当前筛选条件的股票。"), "calendar");
  }
  if (pending?.some(Boolean)) {
    // Read the current row when a card approaches, including changes made since the last tick.
    const fill = card => {
      if (card.dataset.pendingCard == null) return;
      observer.unobserve(card);
      const index = card.dataset.pendingCard;
      card.innerHTML = pending[index]();
      pending[index] = null;
      delete card.dataset.pendingCard;
    };
    const observer = state.cardObserver = new IntersectionObserver(entries => {
      if (state.cardObserver !== observer) return;
      for (const {target, isIntersecting} of entries) if (isIntersecting && target.isConnected) fill(target);
    }, {rootMargin: "800px", scrollMargin: "600px"});
    for (const card of area.querySelectorAll("[data-pending-card]")) observer.observe(card);
    state.fillCard = fill;
  }
  if (state.stockPreview) highlightPreviewCards();
  updateIndustryNavigation();
}

function updateDateBoard(area, data, options) {
  const compact = Boolean(options.compactLabel);
  const scope = [getDateQuery(), state.dateDetail || "up", state.grouping, compact, state.industryLayout].join("|");
  const board = state.dateBoard;
  const reuse = board?.scope === scope && board.first === area.firstElementChild;
  // Keep card contents separate from the layout. A new price or time doesn't
  // require parsing the other cards or touching the surrounding groups.
  const cards = [];
  options.renderCard = (row, settings, deferred) => {
    const render = compact ? renderCompactStock : renderStockCard;
    if (!reuse) {
      const html = render(row, settings, deferred);
      cards.push(html);
      return html;
    }
    cards.push(node => {
      if (deferred && node.dataset.pendingCard == null && !node.hasAttribute("data-new-card")) {
        // Already visible. Reserve its slot so other lazy cards keep their indices.
        deferred.push(null);
        return render(row, settings);
      }
      return render(row, settings, deferred);
    });
    const tag = compact ? "div" : settings.tableRow ? "tr" : "li";
    return `<${tag} class="${compact ? "round-peer" : "industry-stock"}" data-card-code="${escapeHTML(row.code)}" data-new-card></${tag}>`;
  };
  const markup = renderIndustryColumns(data.rows || [], data.tag_board_counts, options);
  if (reuse) {
    if (board.layout !== markup) {
      const template = document.createElement("template");
      template.innerHTML = markup;
      template.content.querySelectorAll(".industry-board-vertical .board-matrix-row").forEach(alignVerticalIndustryRow);
      patchDateBoard(area, template.content);
      board.layout = markup;
    }
    area.querySelectorAll("[data-card-code]").forEach((node, index) => {
      const html = cards[index](node);
      if (board.cards.get(node) === html) return;
      const range = document.createRange();
      range.selectNode(node);
      const card = range.createContextualFragment(html).firstElementChild;
      if (node.style.gridRow) card.style.gridRow = node.style.gridRow;
      if (node.isEqualNode(card)) board.cards.set(node, html);
      else {
        node.replaceWith(card);
        board.cards.set(card, html);
      }
    });
    board.first = area.firstElementChild;
  } else {
    area.innerHTML = markup;
    area.querySelector(".industry-board-vertical")?.querySelectorAll(".board-matrix-row").forEach(alignVerticalIndustryRow);
    state.dateBoard = null;
    if (area.firstElementChild) {
      const rendered = new WeakMap();
      area.querySelectorAll("[data-card-code]").forEach((node, index) => rendered.set(node, cards[index]));
      state.dateBoard = {scope, first: area.firstElementChild, cards: rendered};
    }
  }
}

function patchDateBoard(parent, target) {
  // A code can occur in several columns, and even in several subgroups of one table.
  const key = node => {
    const d = node.dataset;
    return node.localName + "/" + (node.classList[0] || "") + "/" +
      (d.cardCode ?? d.boardHeight ?? d.boards ?? d.groupLabel ?? d.childTag ?? "");
  };
  const existing = new Map();
  for (const node of parent.children) {
    const id = key(node);
    if (!existing.has(id)) existing.set(id, []);
    existing.get(id).push(node);
  }
  const pairs = [...target.children].map(incoming => [incoming, existing.get(key(incoming))?.shift()]);
  for (const remaining of existing.values()) for (const node of remaining) node.remove();
  let next = parent.firstElementChild;
  for (const [incoming, node] of pairs) {
    if (!node) {
      parent.insertBefore(incoming, next);
      continue;
    }
    if (node !== next) {
      if (parent.moveBefore) parent.moveBefore(node, next);
      else parent.insertBefore(node, next);
    }
    next = node.nextElementSibling;
    if (incoming.dataset.cardCode) {
      if (node.style.gridRow !== incoming.style.gridRow) node.style.gridRow = incoming.style.gridRow;
      continue;
    }
    if (node.isEqualNode(incoming)) continue;
    if (incoming.querySelector("[data-card-code]")) {
      for (const {name} of [...node.attributes]) if (!incoming.hasAttribute(name)) node.removeAttribute(name);
      for (const {name, value} of incoming.attributes) if (node.getAttribute(name) !== value) node.setAttribute(name, value);
      patchDateBoard(node, incoming);
    } else {
      node.replaceWith(incoming);
    }
  }
}

function alignVerticalIndustryRow(row) {
  let maxStocks = 0;
  for (const column of row.children) {
    const stocks = column.querySelectorAll(".industry-stock-list > .industry-stock");
    stocks.forEach((stock, index) => { stock.style.gridRow = String(index + 2); });
    for (const heading of column.querySelectorAll(".matrix-tag-subgroup > .matrix-stock-subgroup")) {
      const firstStock = heading.parentElement.querySelector(":scope > .industry-stock-list > .industry-stock");
      heading.style.gridRow = `${firstStock.style.gridRow} / span 1`;
    }
    maxStocks = Math.max(maxStocks, stocks.length);
  }
  row.style.setProperty("--matrix-vertical-row-count", String(maxStocks + 1));
  row.classList.add("matrix-row-aligned");
}

function updateIndustryNavigation() {
  const board = $("date-table-area").querySelector(".industry-board");
  if (!board) return;
  $("date-table-area").querySelectorAll("[data-industry-scroll]").forEach(button => {
    button.disabled = Number(button.dataset.industryScroll) < 0
      ? board.scrollLeft <= 1 : board.scrollLeft + board.clientWidth >= board.scrollWidth - 1;
  });
  updateIndustryAboveHints();
}

function updateIndustryAboveHints() {
  const area = $("date-table-area"), hints = area.querySelector(".matrix-above-hints");
  if (!hints) return;
  const board = area.querySelector(".industry-board"), rect = board.getBoundingClientRect();
  const top = $("date-results-panel").querySelector(".results-heading").getBoundingClientRect().bottom;
  if (state.tab !== "date" || rect.top >= top || rect.bottom <= top + 34 || top >= window.innerHeight) { hints.hidden = true; return; }
  const sections = board.querySelectorAll(".board-height-section");
  if (sections.length < 2) { hints.hidden = true; return; }
  const above = new Map();
  for (const section of sections) {
    const height = Number(section.dataset.boardHeight);
    if (height < 2) break;
    if (section.querySelector(".board-height-heading").getBoundingClientRect().bottom > top) break;
    section.querySelectorAll(".matrix-cell:not(.matrix-cell-empty)").forEach(cell => {
      const index = cell.dataset.matrixColumn;
      const tiers = above.get(index) || new Map();
      tiers.set(height, {count: Number(cell.dataset.stockCount), suspended: Number(cell.dataset.suspendedCount || 0)});
      above.set(index, tiers);
    });
  }
  const columns = [...board.querySelector(".board-matrix-row").children].map(cell => ({cell, rect: cell.getBoundingClientRect()}));
  hints.style.top = `${top}px`;
  hints.style.left = `${rect.left}px`;
  hints.style.width = `${board.clientWidth}px`;
  let visible = false;
  hints.querySelectorAll("[data-above-column]").forEach(button => {
    const tiers = above.get(button.dataset.aboveColumn), column = columns[Number(button.dataset.aboveColumn)];
    button.hidden = !tiers || column.rect.right <= rect.left || column.rect.left >= rect.left + board.clientWidth;
    if (button.hidden) return;
    visible = true;
    button.style.left = `${column.rect.left - rect.left}px`;
    button.style.width = `${column.rect.width}px`;
    const highest = tiers.keys().next().value;
    button.dataset.aboveHeight = String(highest);
    const labels = [], chips = [];
    for (const [height, {count, suspended}] of tiers) {
      const totals = [count && `${count}只`, suspended && `${suspended}停牌`].filter(Boolean);
      const label = `${height}板 ${totals.join(" · ")}`;
      labels.push(label);
      chips.push(`<span class="matrix-above-tier">${label}</span>`);
    }
    const badge = button.querySelector(".matrix-above-count"), content = chips.join("");
    if (badge.innerHTML !== content) badge.innerHTML = content;
    button.title = `${column.cell.dataset.groupLabel}，${labels.join("，")}。点击回看最高 ${highest} 板`;
    button.setAttribute("aria-label", button.title);
  });
  hints.hidden = !visible;
}

function stockTags(row) {
  const tags = allStockTags(row);
  const parents = new Set(tags.flatMap(tag => tagAncestors(tag).map(name => name.toLocaleLowerCase())));
  return tags.filter(tag => !parents.has(tag.toLocaleLowerCase()));
}

function allStockTags(row) {
  return sortedTags(Array.isArray(row.tags) ? row.tags : row.industry ? [row.industry] : []);
}

function tagHierarchy() {
  const nodes = state.meta?.tag_hierarchy || (state.emptyTagHierarchy ||= []);
  if (state.tagHierarchySource !== nodes || !state.tagHierarchyCache) {
    const parents = new Map(nodes.filter(node => node.parent).map(node => [node.name.toLocaleLowerCase(), node.parent]));
    state.tagHierarchySource = nodes;
    state.tagHierarchyCache = {parents, parentKeys: new Set([...parents.values()].map(name => name.toLocaleLowerCase()))};
  }
  return state.tagHierarchyCache;
}

function tagAncestors(name) {
  const result = [], seen = new Set([name.toLocaleLowerCase()]), parents = tagHierarchy().parents;
  while (parents.has(name.toLocaleLowerCase())) {
    name = parents.get(name.toLocaleLowerCase());
    if (seen.has(name.toLocaleLowerCase())) break;
    seen.add(name.toLocaleLowerCase()); result.push(name);
  }
  return result;
}

function tagRoot(name) { return tagAncestors(name).at(-1) || name; }

function stockSortTime(row) {
  return row.suspended ? "99:99:99" : row.first_time || "99:99:99";
}

function compareStockFirstTime(a, b) {
  return stockSortTime(a).localeCompare(stockSortTime(b)) || String(a.code).localeCompare(String(b.code));
}

function compareStockBrokenTime(a, b) {
  return (a.broken_time || "99:99:99").localeCompare(b.broken_time || "99:99:99") || compareStockFirstTime(a, b);
}

function renderIndustryStockList(rows, highlightLatest, layout = "", sectorRoots = [], {showBoard = false, boardInHeader = false, showCodeSuffix = false, pending, renderCard = renderStockCard} = {}) {
  const tableRow = layout === "horizontal";
  const sectorKeys = sectorRoots.length ? new Set(sectorRoots.map(root => root.toLocaleLowerCase())) : null;
  const options = {highlightLatest, tableRow, vertical: !tableRow, sectorKeys, showBoard, boardInHeader, showCodeSuffix};
  const stocks = rows.map(row => renderCard(row, options, pending)).join("");
  return tableRow ? stocks : `<ul class="industry-stock-list" role="list">${stocks}</ul>`;
}

function renderHierarchyStockGroups(rows, roots, highlightLatest, layout = "", pending, renderCard) {
  if (!Array.isArray(roots)) roots = [roots];
  if (!roots.some(root => tagHierarchy().parentKeys.has(root.toLocaleLowerCase()))) {
    return renderIndustryStockList([...rows].sort(compareStockFirstTime), highlightLatest, layout, roots, {pending, renderCard});
  }
  const rootKeys = new Set(roots.map(root => root.toLocaleLowerCase()));
  const groups = new Map();
  rows.forEach(row => {
    const tags = allStockTags(row).filter(tag => rootKeys.has(tagRoot(tag).toLocaleLowerCase()));
    const leaves = tags.filter(tag => !tags.some(other => tagAncestors(other).some(parent => parent.toLocaleLowerCase() === tag.toLocaleLowerCase())));
    leaves.forEach(tag => { if (!groups.has(tag)) groups.set(tag, []); groups.get(tag).push(row); });
  });
  const sections = [], cohorts = new Map();
  for (const [tag, stocks] of [...groups].sort((a,b) => compareTags(a[0],b[0]))) {
    // Subgroups share a parent column and board height, so merge only exact
    // stock-code sets here, including higher boards as well as first boards.
    const key = JSON.stringify(stocks.map(row => String(row.code)).sort());
    const existing = cohorts.get(key);
    if (existing) existing.labels.push(tag);
    else {
      const section = {labels: [tag], stocks};
      sections.push(section); cohorts.set(key, section);
    }
  }
  sections.forEach(({stocks}) => stocks.sort(compareStockFirstTime));
  return sections.sort((a, b) => stockSortTime(a.stocks[0]).localeCompare(stockSortTime(b.stocks[0])) || compareTags(a.labels[0], b.labels[0])).map(({labels, stocks}) => {
    const name = labels.join(" / ");
    const children = labels.filter(tag => !rootKeys.has(tag.toLocaleLowerCase()));
    const heading = `<header${layout === "vertical" ? ` class="matrix-stock-subgroup" title="${escapeHTML(name)}"` : ""}>${(children.length ? children : labels).map(tag => {
      const ancestors = tagAncestors(tag).reverse().slice(roots.length > 1 ? 0 : 1);
      return `${ancestors.length ? `<small>${escapeHTML(ancestors.join(" / "))} / </small>` : ""}${industryColumnHeading([tag], canManageTags(), {compact: true})}`;
    }).join('<span class="matrix-label-divider" aria-hidden="true"> / </span>')}<small>${boardStockCount(stocks, `${stocks.length} 只`)}</small></header>`;
    const list = renderIndustryStockList(stocks, highlightLatest, layout, roots, {pending, renderCard});
    if (layout === "horizontal") {
      return `<tr class="matrix-tier-subgroup" data-child-tag="${escapeHTML(name)}"><th colspan="11"><div class="matrix-tag-subgroup">${heading}</div></th></tr>${list}`;
    }
    return `<section class="matrix-tag-subgroup" data-child-tag="${escapeHTML(name)}">${heading}${list}</section>`;
  }).join("");
}

function tagRanks() {
  const order = state.meta?.tag_order;
  if (!Array.isArray(order)) return null;
  if (state.tagOrderCache !== order) {
    state.tagOrderCache = order;
    state.tagRankCache = new Map(order.map((tag, index) => [tag.toLocaleLowerCase(), index]));
  }
  return state.tagRankCache;
}

function compareTags(a, b) {
  const ranks = tagRanks();
  if (!ranks) return 0;
  const left = a.toLocaleLowerCase(), right = b.toLocaleLowerCase();
  return (ranks.get(left) ?? Infinity) - (ranks.get(right) ?? Infinity) || (left < right ? -1 : left > right ? 1 : 0);
}

function sortedTags(tags) { return [...tags].sort(compareTags); }

function applyTagOrder(catalog) {
  state.meta ||= {};
  state.meta.tag_order = catalog.tags.map(tag => tag.name);
  state.meta.tag_hierarchy = catalog.hierarchy || [];
  state.meta.tag_catalog_revision = catalog.revision;
  state.tagSuggestionCatalog = catalog;
}

async function refreshTagOrder() {
  try {
    const catalog = await request("/api/tags", "tag-order");
    if (catalog) applyTagOrder(catalog);
  } catch { /* Keep the last verified ordering until the next metadata refresh. */ }
}

function canEditTags() {
  return state.meta?.capabilities?.edit_tags !== false;
}

function canEditNotes() {
  return state.meta?.capabilities?.edit_notes !== false;
}

function renderStockNote(row, emptyLabel = "", previewOnly = false) {
  const content = typeof row.note === "string" ? row.note : "";
  const hasNotes = Boolean(content || row.note_count), multiple = row.note_count > 1;
  const editable = canEditNotes();
  if ((!editable || previewOnly) && !hasNotes) return escapeHTML(emptyLabel);
  const preview = content || (hasNotes ? "查看备注" : emptyLabel || "点击添加备注");
  const addHint = !hasNotes && emptyLabel ? ' title="点击添加备注"' : "";
  const classes = `stock-note-button ${hasNotes ? "has-note" : ""}${multiple ? " has-multiple-notes" : ""}`;
  const body = `<span class="stock-note-preview">${escapeHTML(preview)}</span>${multiple ? `<span class="stock-note-entry-count">共 ${row.note_count} 条</span>` : ""}`;
  const action = previewOnly ? "data-note-preview-code" : "data-edit-stock-note";
  const label = `${editable && !previewOnly ? "编辑" : "查看"}${row.name}备注${multiple ? `，共 ${row.note_count} 条` : ""}`;
  return `<button type="button" class="${classes}" ${action}="${escapeHTML(row.code)}" aria-label="${escapeHTML(label)}" aria-haspopup="dialog"${addHint}>${body}</button>`;
}

function renderStockHeaderNote(stock, loading = false) {
  hideStockNoteTooltip();
  const container = $("stock-profile-note");
  container.innerHTML = loading || stock.name === "尚未收录" ? "" : renderStockNote(stock);
  container.hidden = !container.innerHTML;
  if (container.hidden) container.removeAttribute("data-note-code");
  else container.setAttribute("data-note-code", stock.code);
}

function regionLabels(row) {
  const provinces = row.registered_provinces ?? (row.registered_province ? [row.registered_province] : []);
  return provinces.map(province => province.replace(/壮族自治区|回族自治区|维吾尔自治区|自治区|特别行政区/g, "").replace(/[省市]$/, ""));
}

function regionLabel(row) {
  return regionLabels(row).join("、") || "地区待补充";
}

function nameInitials(row) {
  return typeof row.initials === "string" ? row.initials.toUpperCase().replace(/[^A-Z0-9]/g, "") : "";
}

function stockCardTagsHTML(row, includeAncestors = false, includeRegion = true, sectorKeys = null) {
  const regionTag = includeRegion ? stockCardRegionTag(row) : "";
  const tags = stockTags(row).map(tag => {
    const sector = sectorKeys?.has(tag.toLocaleLowerCase()) || sectorKeys?.has(tagRoot(tag).toLocaleLowerCase());
    const label = includeAncestors ? [...tagAncestors(tag).reverse(), tag].join(" / ") : tag;
    return `<span class="stock-tag${sector ? " stock-sector-tag" : ""}">${escapeHTML(label)}</span>`;
  });
  return regionTag + tags.join("") || '<span class="stock-tag-empty">暂无标签</span>';
}

function stockCardRegionTag(row) {
  const labels = regionLabels(row);
  if (!labels.length) return "";
  return `<span class="stock-tag stock-region-tag"${labels.length > 1 ? " data-multiple-regions" : ""}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 1 1 14 0Z"/><circle cx="12" cy="10" r="2.5"/></svg>${escapeHTML(labels.join(" / "))}</span>`;
}

function stockCardMarketCaps(row) {
  const totalCap = row.total_market_cap > 0 ? numberValue(row.total_market_cap / 1e8, 2) : "";
  if (!(row.free_float_market_cap > 0)) return {totalCap};
  const freeFloatCap = numberValue(row.free_float_market_cap / 1e8, 2);
  const estimated = row.free_float_basis === "report";
  const freeFloatTitle = `自由流通市值 · 股本日期 ${row.free_float_date}${estimated ? ` · 公告 ${row.free_float_announced_date} · 按当时已公告财报估算` : ""}`;
  return {totalCap, freeFloatCap, estimated, freeFloatTitle};
}

function stockCardMarketCapsHTML(row) {
  const {totalCap, freeFloatCap, estimated, freeFloatTitle} = stockCardMarketCaps(row);
  if (!freeFloatCap) return totalCap ? `<span class="stock-market-cap" title="总市值">${totalCap} 亿</span>` : "";
  return `<span class="stock-market-cap"><span title="${totalCap ? "总市值（亿元）" : "总市值暂缺"}">${totalCap || "—"}</span> / <span title="${escapeHTML(freeFloatTitle)}">${freeFloatCap} 亿${estimated ? "（估算）" : ""}</span></span>`;
}

function stockBoardBadge(row, colored, mixed = false) {
  if (row.stock_type === "broken") return '<span class="stock-board-badge">炸板</span>';
  const boards = Number(row.boards);
  const direction = row.limit_down ? "跌停" : "涨停";
  const label = mixed && row.limit_down ? (boards > 1 ? `${boards}连跌停` : "跌停")
    : boards === 1 && !row.limit_down ? "首板" : boards > 0 ? `${boards}板` : "—";
  const title = boards > 0 ? `${row.suspended ? "停牌前" : ""}${direction} ${boards} 板` : "板数待核实";
  const color = colored && boards > 0 ? ` data-stock-board-color="${Math.min(boards, 8)}"` : "";
  return `<span class="stock-board-badge"${color} title="${title}">${label}</span>`;
}

function codeDigits(row) {
  const code = String(row.code ?? "");
  return /^[0-9]{6}$/.test(code) ? code.slice(2) : "";
}

function orderMatchingGroups(groups, unknown, sequenceOf, maxLength, minLength = 1) {
  const matches = new Map();
  for (const [sequence, stocks] of groups) {
    if (sequence === unknown) continue;
    // Scan every position, keeping each stock once per token, across all matching groups.
    const tokens = new Set();
    for (let length = Math.min(maxLength, sequence.length); length >= minLength; length--) {
      for (let start = 0; start <= sequence.length - length; start++) {
        tokens.add(sequence.slice(start, start + length));
      }
    }
    for (const token of tokens) {
      if (!matches.has(token)) matches.set(token, new Map());
      stocks.forEach(stock => matches.get(token).set(String(stock.code), stock));
    }
  }
  const ordered = [...matches].filter(([token, stocks]) => token.length === 1 || stocks.size > 1)
    .sort((a, b) => b[0].length - a[0].length || a[0].localeCompare(b[0], "en"))
    .map(([token, stocks]) => [token, [...stocks.values()].sort((a, b) =>
      sequenceOf(a).indexOf(token) - sequenceOf(b).indexOf(token)
      || sequenceOf(a).localeCompare(sequenceOf(b), "en") || String(a.code).localeCompare(String(b.code)))]);
  const matched = new Set(ordered.flatMap(([, stocks]) => stocks.map(stock => String(stock.code))));
  const unmatched = new Map();
  for (const stocks of groups.values()) for (const stock of stocks) {
    if (!matched.has(String(stock.code))) unmatched.set(String(stock.code), stock);
  }
  if (unmatched.size) ordered.push([unknown, [...unmatched.values()].sort((a, b) => String(a.code).localeCompare(String(b.code)))]);
  return ordered;
}

function orderPinyinGroups(groups, unknown) {
  return orderMatchingGroups(groups, unknown, nameInitials, 4);
}

function orderCodeGroups(groups, unknown) {
  const matches = new Map();
  for (const [sequence, stocks] of groups) {
    if (sequence === unknown) continue;
    // A sorted multiset preserves repeated digits while ignoring their positions.
    const digits = [...sequence].sort().join("");
    const tokens = new Set([digits]);
    for (let index = 0; index < digits.length; index++) {
      tokens.add(digits.slice(0, index) + digits.slice(index + 1));
    }
    for (const suffix of [sequence, sequence.slice(-3)]) {
      for (let index = 0; index < suffix.length; index++) {
        tokens.add(`${suffix.slice(0, index)}?${suffix.slice(index + 1)}`);
      }
    }
    for (const token of tokens) {
      if (!matches.has(token)) matches.set(token, {stocks: new Map(), suffixes: new Set()});
      const match = matches.get(token);
      // 0877 and 1877 share the same 877, so they alone cannot form X77.
      if (token.includes("?")) match.suffixes.add(sequence.slice(-token.length));
      stocks.forEach(stock => match.stocks.set(String(stock.code), stock));
    }
  }
  const ordered = [...matches].filter(([token, {stocks, suffixes}]) =>
    stocks.size > 1 && (!token.includes("?") || suffixes.size > 1))
    .sort(([left], [right]) => right.length - left.length
      || Number(left.includes("?")) - Number(right.includes("?")) || left.localeCompare(right, "en"))
    .map(([token, {stocks}]) => [token.replace("?", "X"), [...stocks.values()].sort((a, b) => String(a.code).localeCompare(String(b.code)))]);
  const matched = new Set(ordered.flatMap(([, stocks]) => stocks.map(stock => String(stock.code))));
  const unmatched = new Map();
  for (const stocks of groups.values()) for (const stock of stocks) {
    if (!matched.has(String(stock.code))) unmatched.set(String(stock.code), stock);
  }
  if (unmatched.size) ordered.push([unknown, [...unmatched.values()].sort((a, b) => String(a.code).localeCompare(String(b.code)))]);
  return ordered;
}

function shareholderHasAlert(code, day = "") {
  if (day && day !== state.shareholderAlertDate) return false;
  return (state.shareholderAlertTypes?.get(String(code)) || []).some(type => !shareholderTypeBlocked(type));
}

async function loadShareholderAlerts() {
  const day = $("trade-date").value;
  if (state.shareholderAlertDate !== day) {
    state.shareholderAlertDate = day;
    state.shareholderAlertTypes = new Map();
    syncShareholderAlertIcons();
  }
  if (!day) return;
  try {
    const data = await request(`/api/shareholder-alerts?${new URLSearchParams({date: day})}`, "shareholder-alerts", {reconnect: true});
    if (!data || day !== $("trade-date").value) return;
    state.shareholderAlertTypes = new Map(data.rows.map(row => [row.code, row.types]));
    syncShareholderAlertIcons();
  } catch { /* Keep this date's existing alerts when a refresh fails. */ }
}

function syncShareholderAlertIcons() {
  for (const button of document.querySelectorAll("[data-shareholder-code]")) {
    const active = shareholderHasAlert(button.dataset.shareholderCode, button.dataset.shareholderDate);
    button.classList.toggle("has-shareholder-alert", active);
    if (active) button.setAttribute("aria-description", "所选交易日有未屏蔽的共同股东同涨停");
    else button.removeAttribute("aria-description");
  }
}

function renderShareholderIcon(stock, day = "") {
  const active = shareholderHasAlert(stock.code, day);
  const date = day ? ` data-shareholder-date="${escapeHTML(day)}"` : "";
  return `<button type="button" class="shareholder-icon${active ? " has-shareholder-alert" : ""}" data-shareholder-code="${escapeHTML(stock.code)}"${date} aria-label="查看${escapeHTML(stock.name || stock.code)}的共同股东"${active ? ' aria-description="所选交易日有未屏蔽的共同股东同涨停"' : ""} aria-haspopup="dialog"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2M16 5a3 3 0 0 1 0 6M21 20v-2a6 6 0 0 0-4-5"/></svg></button>`;
}

function renderStockCard(row, options = {}, pending) {
  const {highlightLatest = true, detailDate = "", leaderRank = null, closingRate = "", showFirstTime = true, tableRow = false, vertical = false, sectorKeys = null, showBoard = false, boardInHeader = false, showCodeSuffix = false, contentsOnly} = options;
  const pool = stockCardLimitPool();
  const canHighlight = highlightLatest && !row.suspended;
  const marker = canHighlight && (detailDate || row.date) !== pool.date
    ? limitBadgeHTML(pool.date, pool.limits?.get(String(row.code)), pool.provisional) : "";
  const blacklisted = row.blacklisted === true;
  const attributes = `class="industry-stock ${marker ? "latest-limit-up" : ""}${blacklisted ? " blacklisted-stock" : ""}${leaderRank !== null ? " date-leader-stock" : ""}" data-card-code="${escapeHTML(row.code)}" data-preview-name="${escapeHTML(row.name)}" tabindex="0" aria-label="查看${escapeHTML(row.name)}速览"${canHighlight ? " data-highlight-latest" : ""}`;
  if (pending) {
    const index = pending.push(() => renderStockCard(row, {...options, contentsOnly: true})) - 1;
    return `<li ${attributes} data-pending-card="${index}">${escapeHTML(row.name)} ${escapeHTML(row.code)}</li>`;
  }

  const blacklistBadge = blacklisted && marker ? renderStockBlacklistBadge() : "";
  const initials = nameInitials(row);
  const archiveEntry = row.archived !== false;
  const direction = row.limit_down ? "跌停" : "涨停";
  const stockName = !archiveEntry ? `<strong>${escapeHTML(textValue(row.name))}</strong>` : detailDate
    ? `<a class="stock-name-button" data-stock-detail-link href="${escapeHTML(stockDetailHref(detailDate, row.code))}" target="_blank" rel="noopener noreferrer" title="查看股票速览，按 Ctrl 或 ⌘ 点击在新标签页打开">${escapeHTML(textValue(row.name))}</a>`
    : `<button type="button" class="stock-name-button" data-stock-code="${escapeHTML(row.code)}" data-stock-name="${escapeHTML(row.name)}">${escapeHTML(textValue(row.name))}</button>`;
  const notePlaceholder = tableRow ? "—" : "";
  const cardPreview = archiveEntry && !detailDate && !tableRow;
  const note = detailDate
    ? (row.note ? `<p class="cycle-day-note">${escapeHTML(row.note)}</p>` : "")
    : archiveEntry ? renderStockNote(row, notePlaceholder, cardPreview) : "";
  const seal = row.horizontal_seal;
  const sealBadge = seal ? `<span class="stock-horizontal-seal" title="${escapeHTML(`${seal.start} 至收盘，封单量波动 ${seal.variation_pct}%`)}">疑似横单</span>` : "";
  const lastLimitDownTime = row.limit_down && !row.first_time ? row.last_time : null;
  const broken = row.stock_type === "broken";
  const time = escapeHTML((broken ? row.broken_time || row.first_time : row.first_time || lastLimitDownTime) || "");
  const timeLabel = broken && row.broken_time ? "最后炸板" : lastLimitDownTime ? "最后跌停" : `首次${direction}`;
  const timePrefix = broken ? row.broken_time ? "炸板 " : time ? "首封 " : "" : lastLimitDownTime ? "末封 " : "";
  const topMetric = closingRate ? `<span class="stock-closing-rate">${escapeHTML(closingRate)}</span>`
    : showFirstTime && !row.suspended ? `<time class="stock-first-time"${time ? ` datetime="${time}"` : ""} title="${time ? `${timeLabel}时间：${time}` : `${timeLabel}时间暂缺`}">${timePrefix}${time || "—"}</time>` : "";
  const boardBadge = showBoard ? stockBoardBadge(row, boardInHeader) : "";
  const identity = `${leaderRank !== null ? `<span class="date-leader-rank">${leaderRank}</span>` : ""}${stockName}${globalThis.renderDateCardAlerts?.(row, detailDate ? state.cycleDayLadder : state.dateData, Boolean(detailDate)) ?? ""}${detailDate || !archiveEntry ? "" : renderShareholderIcon(row)}${row.has_convertible_bond === true ? '<span class="stock-blacklist-badge stock-bond-badge" aria-label="可转债正股" title="可转债正股">债</span>' : ""}${tableRow ? boardBadge : ""}`;
  const suffix = showCodeSuffix && codeDigits(row);
  const fullCode = escapeHTML(row.code);
  const codeHTML = `<span class="row-stock-code"${suffix ? ` title="完整代码 ${fullCode}"` : ""}>${suffix || fullCode}</span>`;
  const initialsHTML = `<span class="stock-initials" title="股票名称首字母：${escapeHTML(initials || "暂未获取")}">${escapeHTML(initials || "—")}</span>`;
  const tagsHTML = stockCardTagsHTML(row, Boolean(detailDate), !tableRow, sectorKeys);
  const noteRow = archiveEntry ? `<div class="stock-note-row" data-note-code="${fullCode}"${cardPreview ? " data-note-preview" : ""}${notePlaceholder ? ` data-note-placeholder="${notePlaceholder}"` : ""}>${note}</div>` : "";
  if (tableRow) {
    const editTags = archiveEntry && !detailDate && canEditTags() ? `<button type="button" class="edit-stock-tags" data-edit-stock-tags="${fullCode}" aria-label="编辑${escapeHTML(row.name)}标签">编辑</button>` : "";
    const {totalCap, freeFloatCap, estimated, freeFloatTitle} = stockCardMarketCaps(row);
    const {top10_float_holder_ratio: holderRatio, top10_float_holder_report_date: reportDate} = row;
    const holderTitle = `十大流通股东持股数量合计 ÷ 流通股本 · 本地缓存的最新披露${reportDate ? ` · 报告期 ${reportDate}` : ""}`;
    const holderPercent = Number.isFinite(holderRatio)
      ? `<span title="${escapeHTML(holderTitle)}">${holderRatio.toLocaleString("zh-CN", {maximumFractionDigits: 2})}%</span>` : "—";
    const suspensionInfo = row.suspended ? `停牌前 ${numberValue(row.boards)} 板 · 末次涨停 ${dateLabel(row.board_date)} · 预计复牌 ${row.resume_date ? dateLabel(row.resume_date) : "待公告"}` : "";
    return `<tr ${attributes}>
      <th scope="row" class="matrix-tier-name"><div class="industry-stock-top">${identity}<span class="matrix-tier-status" data-stock-highlight-slot>${marker}${sealBadge}${blacklistBadge}</span></div></th>
      <td class="matrix-tier-time">${suspensionInfo ? `<span class="suspension-status" title="${escapeHTML(suspensionInfo)}" aria-label="停牌中，${escapeHTML(suspensionInfo)}"><i aria-hidden="true"></i>停牌中</span>` : topMetric || "—"}</td>
      <td class="matrix-tier-code">${codeHTML}</td>
      <td class="matrix-tier-initials">${initialsHTML}</td>
      <td class="matrix-tier-total-cap">${totalCap ? `${totalCap} 亿` : "—"}</td>
      <td class="matrix-tier-float-cap">${freeFloatCap ? `<span title="${escapeHTML(freeFloatTitle)}">${freeFloatCap} 亿${estimated ? "（估算）" : ""}</span>` : "—"}</td>
      <td class="matrix-tier-holder-ratio">${holderPercent}</td>
      <td class="matrix-tier-region">${stockCardRegionTag(row) || "—"}</td>
      <td class="matrix-tier-tags"><div class="stock-tags"><div class="matrix-tier-tag-values">${tagsHTML}</div></div></td>
      <td class="matrix-tier-note">${noteRow || notePlaceholder}</td>
      <td class="matrix-tier-edit">${editTags}</td>
    </tr>`;
  }
  const headingMetric = boardInHeader && boardBadge ? `<div class="stock-card-board-time">${boardBadge}${topMetric}</div>` : topMetric;
  const header = `<span class="date-leader-identity">${identity}${blacklistBadge}</span>${headingMetric}`;
  const marketCaps = stockCardMarketCapsHTML(row);
  const brokenChange = broken ? `<span title="当日涨跌幅">${escapeHTML(Number.isFinite(row.pct_change) ? `${row.pct_change > 0 ? "+" : ""}${numberValue(row.pct_change, 2)}%` : "—")}</span>` : "";
  const details = `${marker}<div class="industry-stock-meta">${codeHTML}${initialsHTML}${marketCaps}${boardInHeader ? "" : boardBadge}${brokenChange}</div>${sealBadge}${row.suspended ? renderSuspensionNote(row) : ""}<div class="stock-tags">${tagsHTML}</div>`;
  const body = vertical ? `<div class="matrix-stock-details" data-stock-highlight-slot>${details}</div>` : details;
  let edit = "";
  if (cardPreview && (canEditTags() || canEditNotes())) {
    const fields = canEditTags() ? (canEditNotes() ? "标签和备注" : "标签") : "备注";
    const attrs = `data-edit-stock-tags="${fullCode}" aria-label="编辑${escapeHTML(row.name)}的${fields}" title="编辑${fields}"`;
    edit = globalThis.stockCardEditButton
      ? globalThis.stockCardEditButton.replace('aria-label="编辑标签和备注"', () => attrs)
      : `<button type="button" class="stock-card-edit" ${attrs} aria-haspopup="dialog"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m4 16 13-13 4 4-13 13H4zM14 6l4 4M4 22h16"/></svg></button>`;
  }
  const footer = noteRow || edit ? `<div class="stock-card-footer">${noteRow}${edit}</div>` : "";
  const content = `<div class="industry-stock-top">${header}</div>${body}${footer}`;
  return contentsOnly ? content : `<li ${attributes}>${content}</li>`;
}

function renderStockBlacklistBadge() {
  return '<span class="stock-blacklist-badge">黑名单</span>';
}

function syncStockBlacklistBadge(card) {
  if (card.dataset?.pendingCard != null) return;
  const compact = card.querySelector(".date-compact-meta");
  const slot = compact || card.querySelector(".date-leader-identity, .matrix-tier-status, .round-peer-heading");
  const show = card.classList.contains("blacklisted-stock") && (compact || card.classList.contains("latest-limit-up"));
  const badge = slot.querySelector(".stock-blacklist-badge:not(.stock-bond-badge)");
  if (show && !badge) slot.insertAdjacentHTML("beforeend", renderStockBlacklistBadge());
  if (!show) badge?.remove();
}

function renderSuspensionNote(row) {
  return `<div class="suspension-card-note" role="group" aria-label="停牌信息">
    <div class="suspension-status"><i aria-hidden="true"></i>停牌中<span class="suspension-boards">停牌前 ${numberValue(row.boards)} 板</span></div>
    <dl class="suspension-dates"><div><dt>末次涨停</dt><dd><time datetime="${escapeHTML(row.board_date)}">${escapeHTML(dateLabel(row.board_date))}</time></dd></div><div><dt>预计复牌</dt><dd>${row.resume_date ? `<time datetime="${escapeHTML(row.resume_date)}">${escapeHTML(dateLabel(row.resume_date))}</time>` : "待公告"}</dd></div></dl></div>`;
}

function boardStockCount(rows, fallback) {
  const suspended = rows.filter(row => row.suspended).length;
  return suspended ? `${rows.length - suspended} 只涨停 · ${suspended} 只停牌` : fallback;
}

function industryTagBoardCounts(rows, existing) {
  const counts = Object.create(null);
  for (const [tag, heights] of Object.entries(existing || {})) counts[tag] = {...heights};
  rows.forEach(row => [...new Set(allStockTags(row).flatMap(tag => [tag, tagRoot(tag)]))].forEach(tag => {
    const heights = counts[tag] ||= Object.create(null);
    heights[row.boards] = (heights[row.boards] || 0) + 1;
  }));
  return counts;
}

function industryGroupRank(stocks, boardCounts) {
  const counts = Object.entries(boardCounts || {}).filter(([height, count]) => Number(height) > 0 && Number(count) > 0);
  return counts.length ? {
    height: Math.max(...counts.map(([height]) => Number(height))),
    total: counts.reduce((total, [, count]) => total + Number(count), 0),
  } : {
    height: Math.max(...stocks.map(row => Number(row.boards) || 0)),
    total: stocks.length,
  };
}

function industryColumnHeading(labels, addable, {compact = false, defer = ""} = {}) {
  const addIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';
  const caption = compact ? addIcon : `${addIcon}添加`;
  return labels.map((label, index) => {
    const name = escapeHTML(label);
    const add = addable ? `<button type="button" class="matrix-add-stock" data-add-sector-tag="${name}" aria-label="向${name}添加股票" title="添加股票">${caption}</button>` : "";
    const actions = defer && index === labels.length - 1 ? `<span class="matrix-label-actions">${add}${defer}</span>` : add;
    return `<span class="matrix-label-item"><span>${name}</span>${actions}</span>`;
  }).join('<span class="matrix-label-divider" aria-hidden="true"> / </span>');
}

function stockSessionSummary(rows, limitDown = false) {
  let morning = 0, afternoon = 0, unknown = 0, suspended = 0;
  for (const row of rows) {
    if (row.suspended) suspended++;
    else if (!row.first_time) unknown++;
    else if (row.first_time < "12:00") morning++;
    else afternoon++;
  }
  const label = `上 <strong>${morning}</strong> 下 <strong>${afternoon}</strong>${unknown ? ` · 未知 <strong>${unknown}</strong>` : ""}${suspended ? ` · 停牌 <strong>${suspended}</strong>` : ""}`;
  return `<span class="stock-session-summary" title="首次${limitDown ? "跌停" : "涨停"}时间：上午 ${morning} 只，下午 ${afternoon} 只${unknown ? `，时间暂缺 ${unknown} 只` : ""}；共 ${rows.length - suspended} 只${suspended ? `，另有 ${suspended} 只停牌` : ""}">${label}</span>`;
}

function mergeIdenticalFirstBoardGroups(ordered, tagBoards, separateLabel = null) {
  const columns = [], cohorts = new Map();
  for (const [name, stocks] of ordered) {
    const unique = [...new Map(stocks.map(row => [String(row.code), row])).values()];
    const counts = Object.create(null);
    unique.forEach(row => { counts[Number(row.boards)] = (counts[Number(row.boards)] || 0) + 1; });
    const daily = Object.entries(tagBoards[name] || counts).filter(([, count]) => Number(count) > 0);
    // A board filter or a suppressed leader must not make different daily cohorts look identical.
    const complete = daily.length === Object.keys(counts).length
      && daily.every(([height, count]) => counts[Number(height)] === Number(count));
    const key = name !== separateLabel && counts[1] && complete ? JSON.stringify(unique.map(row => [String(row.code), Number(row.boards)])
      .sort((a, b) => a[0].localeCompare(b[0]))) : null;
    const existing = key === null ? null : cohorts.get(key);
    if (existing) existing.labels.push(name);
    else {
      const column = {labels: [name], stocks: unique};
      columns.push(column);
      if (key !== null) cohorts.set(key, column);
    }
  }
  return columns;
}

function buildIndustryColumns(rows, dailyTagBoards, grouping = "industry") {
  const regional = grouping === "region";
  const phonetic = grouping === "pinyin";
  const numeric = grouping === "code";
  const matchingMode = phonetic || numeric;
  const groupType = numeric ? "代码分组" : phonetic ? "拼音分组" : regional ? "地区" : "行业";
  const unknown = numeric ? "未匹配" : phonetic ? "#" : regional ? "地区待补充" : "独苗";
  const groups = new Map();
  const tagBoards = dailyTagBoards || industryTagBoardCounts(rows);
  const solitaryTags = new Set(Object.entries(tagBoards).filter(([, counts]) =>
    Object.values(counts).reduce((sum, count) => sum + Math.max(0, Number(count) || 0), 0) === 1).map(([tag]) => tag));
  rows.forEach(row => {
    let labels;
    if (numeric) labels = [codeDigits(row) || unknown];
    else if (phonetic) labels = [nameInitials(row) || unknown];
    else if (regional) labels = regionLabels(row);
    else {
      labels = [...new Set(allStockTags(row).map(tagRoot))];
      if (Number(row.boards) === 1) {
        const shared = labels.filter(label => !solitaryTags.has(label));
        if (shared.length) labels = shared;
        else if (!row.limit_down || labels.every(label => !tagHierarchy().parentKeys.has(label.toLocaleLowerCase()))) labels = [unknown];
      } else if (Number(row.boards) > 1) {
        const related = labels.filter(label => Object.entries(tagBoards[label] || {})
          .some(([height, count]) => Number(height) !== Number(row.boards) && Number(count) > 0));
        // Parent sectors use the same cross-height rule as standalone concepts.
        labels = related.length ? related : labels.slice(0, 1);
      }
    }
    (labels.length ? labels : [unknown]).forEach(label => {
      if (!groups.has(label)) groups.set(label, []);
      if (!groups.get(label).some(stock => stock.code === row.code)) groups.get(label).push(row);
    });
  });
  // Keep the day's leader and follower counts when a single board height is selected.
  const groupRanks = regional || matchingMode ? null : new Map([...groups].map(([name, stocks]) =>
    [name, industryGroupRank(stocks, name === unknown ? null : tagBoards[name])]));
  const ordered = matchingMode ? (numeric ? orderCodeGroups(groups, unknown) : orderPinyinGroups(groups, unknown)) : [...groups].sort((a, b) => {
    if (regional && a[1].length !== b[1].length) return b[1].length - a[1].length;
    if (a[0] === unknown) return 1;
    if (b[0] === unknown) return -1;
    if (regional) return a[0].localeCompare(b[0], "zh-CN");
    const left = groupRanks.get(a[0]), right = groupRanks.get(b[0]);
    return right.height - left.height || right.total - left.total
      || compareTags(a[0], b[0]) || a[0].localeCompare(b[0], "zh-CN");
  });
  const columns = !regional && !matchingMode ? mergeIdenticalFirstBoardGroups(ordered, tagBoards, unknown)
    : ordered.map(([name, stocks]) => ({labels: [name], stocks}));
  return {columns, groupCount: ordered.length, unknown, regional, numeric, matchingMode, groupType};
}

function buildIndustryEbkExport(columns, day, limitDown, limitBroken = false) {
  const side = limitBroken ? "炸板" : limitDown ? "跌停" : "涨停";
  const files = new Map(), usedNames = new Set();
  for (const {labels, stocks} of columns) {
    const ordered = [...stocks].sort((a, b) => b.boards - a.boards || compareStockFirstTime(a, b));
    const codes = new Set(ordered.map(row => String(row.code)).filter(code => /^\d{6}$/.test(code)));
    if (!codes.size) continue;
    const content = [...codes].map(code => {
      const market = /^(?:[48]|92)/.test(code) ? "2" : code.startsWith("6") ? "1" : "0";
      return market + code + "\r\n";
    }).join("");
    for (const label of labels) {
      const safeLabel = label.replace(/[<>:"/\\|?*\x00-\x1f]/g, "-").slice(0, 64);
      const base = `${day}-${safeLabel}-${side}`;
      let name = base + ".ebk";
      for (let suffix = 2; usedNames.has(name.toLowerCase()); suffix++) name = `${base} (${suffix}).ebk`;
      usedNames.add(name.toLowerCase());
      files.set(label, {name, content});
    }
  }
  return {folder: `${day}-${side}-所有板块`, files, day, side};
}

function downloadIndustryFile(name, href) {
  const link = document.createElement("a");
  link.download = name;
  link.href = href;
  document.body.append(link);
  link.click();
  link.remove();
}

function openIndustryEbkExport() {
  const down = state.dateDetail === "down";
  const broken = state.dateDetail === "broken";
  const data = down ? currentDateDown()?.data : broken ? currentDateBroken()?.data
    : state.dateQuery === String(getDateQuery()) ? state.dateData : null;
  if (!data) return;
  const suspended = down || broken ? [] : data.suspended_rows || [];
  const rows = [...(data.rows || []), ...suspended];
  const counts = suspended.length && data.tag_board_counts ? industryTagBoardCounts(suspended, data.tag_board_counts) : data.tag_board_counts;
  const {columns} = buildIndustryColumns(rows, counts, "industry");
  const {folder, files, day, side} = buildIndustryEbkExport(columns, data.date, down, broken);
  if (!files.size) return;
  const dialog = $("industry-ebk-dialog"), all = $("industry-ebk-all");
  const allLabel = $("industry-ebk-all-label"), feedback = $("industry-ebk-feedback");
  const direct = state.meta?.capabilities?.local_ebk_export === true;
  const clear = $("industry-ebk-clear");
  $("industry-ebk-clear-row").hidden = !direct;
  clear.checked = false;
  clear.disabled = false;
  const controller = new AbortController();
  dialog.addEventListener("close", () => controller.abort(), {once: true});
  feedback.hidden = true;
  feedback.classList.remove("error");
  const locationRow = $("industry-ebk-location"), path = $("industry-ebk-path");
  locationRow.hidden = true;
  path.textContent = "";
  all.disabled = false;
  allLabel.textContent = "导出所有板块";
  $("industry-ebk-context").textContent = `${dateLabel(day)} · ${side}明细 · 按当前筛选导出`;
  const detail = $("industry-ebk-all-detail");
  detail.textContent = direct ? `${files.size} 个板块，每个板块保存为一份 EBK 文件。`
    : `${files.size} 个板块各一份 EBK，打包为 ZIP。`;
  if (direct) {
    request("/api/settings/industry-ebk", "ebk-export-location").then(({directory}) => {
      if (controller.signal.aborted) return;
      const separator = directory.includes("\\") ? "\\" : "/";
      path.textContent = directory.replace(/[\\/]$/, "") + separator + day;
      locationRow.hidden = false;
    }).catch(() => { /* A successful export also returns the destination. */ });
    $("industry-ebk-copy").onclick = async () => {
      try {
        await navigator.clipboard.writeText(path.textContent);
        if (controller.signal.aborted) return;
        feedback.textContent = "已复制保存地址";
        feedback.classList.remove("error");
      } catch {
        if (controller.signal.aborted) return;
        feedback.textContent = "未能复制，请选中上方地址手动复制。";
        feedback.classList.add("error");
      }
      feedback.hidden = false;
    };
  }
  all.onclick = async () => {
    feedback.hidden = true;
    feedback.classList.remove("error");
    all.disabled = clear.disabled = true;
    allLabel.textContent = direct ? "正在保存…" : "正在打包…";
    try {
      const payload = direct ? {date: day, clear_history: clear.checked} : {folder};
      payload.files = [...files.values()];
      const response = await fetch(direct ? "/api/export/industry-ebk/directory" : "/api/export/industry-ebk", {
        method: "POST", headers: {"Content-Type": "application/json"}, signal: controller.signal,
        body: JSON.stringify(payload)
      });
      if (!response.ok) throw new Error((await response.json()).error || "无法导出板块文件。");
      if (direct) {
        const saved = await response.json();
        if (!controller.signal.aborted) {
          path.textContent = saved.directory;
          locationRow.hidden = false;
          feedback.textContent = `已导出 ${saved.count} 份 EBK 文件`;
          feedback.classList.remove("error");
          feedback.hidden = false;
        }
        return;
      }
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      downloadIndustryFile(folder + ".zip", url);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      dialog.close();
    } catch (error) {
      if (controller.signal.aborted) return;
      feedback.textContent = `导出失败，请重试。${error.message}`;
      feedback.classList.add("error");
      feedback.hidden = false;
    } finally {
      if (!controller.signal.aborted) {
        all.disabled = clear.disabled = false;
        allLabel.textContent = "导出所有板块";
      }
    }
  };
  dialog.showModal();
}

function renderTierHeading(tier, label, countHTML, day, direction, firstBoardNotes, oldNote) {
  const title = `<h4>${label}</h4><span>${countHTML}</span>`;
  if (!day) return `<div class="board-height-summary">${title}</div>`;
  const active = tier.filter(row => !row.suspended);
  const firstDay = active.map(row => row.first_board_date).filter(Boolean).sort().at(-1);
  const basis = direction === "down" && tier[0].boards > 1 ? "（按连续跌停数、交易日历和已确认停牌日推算）" : "";
  const view = `${day}/${direction}`;
  const annotations = [];
  if (firstDay) {
    const text = dateLabel(firstDay);
    const pending = active.some(row => !row.first_board_date) ? " · 部分股票首板日期待核实" : "";
    annotations.push({text, hint: `首板日期 ${text}${basis}${pending}`, key: `${firstDay}/${direction}`, content: firstBoardNotes[firstDay]});
  } else if (active.length) {
    annotations.push({text: "待核实", hint: "首板日期待核实"});
  }
  const oldKey = `${view}/${Number(tier[0].boards)}`;
  if (oldNote || state.tierNoteDrafts?.has(oldKey)) annotations.push({text: "原梯队备注", hint: "此前按交易日和板数保存的备注", key: oldKey, content: oldNote});
  return annotations.map(({text, hint, key, content}, index) => {
    const caption = `<span class="board-first-date" title="${escapeHTML(hint)}">${escapeHTML(text)}</span>`;
    const value = state.tierNoteDrafts?.get(key)?.content ?? content ?? "";
    const editable = canEditNotes();
    const field = key && (editable || value) ? `<textarea class="board-height-note" ${editable ? `data-tier-note="${escapeHTML(key)}" data-tier-view="${escapeHTML(view)}"` : "readonly"} maxlength="5000" rows="1" placeholder="填写梯队备注" aria-label="${escapeHTML(label)} ${escapeHTML(text)}梯队备注">\n${escapeHTML(value)}</textarea>` : "";
    if (!index) return `<div class="board-height-summary">${title}${caption}</div>${field}`;
    return `<div class="board-height-note-row">${caption}${field}</div>`;
  }).join("") || `<div class="board-height-summary">${title}</div>`;
}

async function saveTierNote(key) {
  const draft = state.tierNoteDrafts?.get(key);
  if (!draft || draft.saving || draft.composing) return;
  clearTimeout(draft.timer);
  draft.saving = true;
  const [day, direction, height] = key.split("/");
  const content = draft.content;
  const payload = height === undefined ? {first_board_date: day, direction, content, original: draft.original} : {date: day, direction, boards: Number(height), content, original: draft.original};
  try {
    const headers = {"Content-Type": "application/json"};
    if (state.meta?.storage_id) headers["X-Archive-Id"] = state.meta.storage_id;
    const response = await fetch("/api/tier-note", {
      method: "POST", headers, keepalive: true,
      body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "梯队备注保存失败");
    const data = direction === "down" ? state.dateDown?.data : state.dateData;
    const note = {...payload, content: result.content};
    if (data) applySavedTierNote(data, note);
    if (direction === "up") for (const entry of state.queryPages?.values() || []) {
      if (entry.route === "/api/date" && entry.data !== data) entry.validatedAt = null;
    }
    state.tierNoteReads?.get(direction === "up" ? "date" : "date-down")?.push(note);
    draft.original = result.content;
    for (const peer of $("date-table-area").querySelectorAll("[data-tier-note]")) {
      if (peer.dataset.tierNote === key) peer.defaultValue = result.content;
    }
    if (draft.content === content) state.tierNoteDrafts.delete(key);
    if (draft.retry && state.retry === draft.retry) clearError();
  } catch (error) {
    draft.retry = () => saveTierNote(key);
    showError(new Error(`梯队备注未保存：${error.message}`), draft.retry);
    return;
  } finally {
    draft.saving = false;
  }
  if (draft.content !== content && !draft.composing) await saveTierNote(key);
}

function editTierNote(event) {
  const input = event.target, key = input.dataset.tierNote;
  if (!key || !canEditNotes()) return;
  const drafts = state.tierNoteDrafts ||= new Map();
  const draft = drafts.get(key) || {original: input.defaultValue};
  clearTimeout(draft.timer);
  draft.content = input.value;
  draft.composing = event.isComposing;
  drafts.set(key, draft);
  for (const peer of $("date-table-area").querySelectorAll("[data-tier-note]")) {
    if (peer !== input && peer.dataset.tierNote === key) peer.value = input.value;
  }
  if (!draft.composing) draft.timer = setTimeout(() => saveTierNote(key), 500);
}

function industryColumnKey(labels) {
  return JSON.stringify([...labels].sort());
}

function renderTierStockTable(label, bodies) {
  return `<table class="matrix-tier-stocks" aria-label="${label}股票"><thead><tr>
    <th scope="col" class="matrix-tier-name">股票</th><th scope="col" class="matrix-tier-time">涨停时间</th>
    <th scope="col" class="matrix-tier-code">代码</th><th scope="col" class="matrix-tier-initials">首字母</th>
    <th scope="col" class="matrix-tier-total-cap">总市值</th><th scope="col" class="matrix-tier-float-cap">自由流通市值</th>
    <th scope="col" class="matrix-tier-holder-ratio" title="十大流通股东持股数量合计 ÷ 流通股本">十大流通股东占比</th>
    <th scope="col" class="matrix-tier-region">地区</th><th scope="col" class="matrix-tier-tags">标签</th>
    <th scope="col" class="matrix-tier-note">备注</th><th scope="col" class="matrix-tier-edit">操作</th>
  </tr></thead>${bodies}</table>`;
}

function dateIndustryLayout(limitDown) {
  if (limitDown) return state.grouping === "industry" ? "" : "vertical";
  return state.industryLayout === "horizontal" ? "horizontal" : "vertical";
}

function industryCellTimeOrder(sortKey) {
  return (state.searchDefaultSort !== "subgroup") !== Boolean(state.industrySortOverrides?.has(sortKey));
}

function renderIndustryColumns(rows, dailyTagBoards = null, {compactLabel = "", highlightLatest = true, limitDown = false, limitBroken = false, suspendedRows = [], day, tierNotes = {}, firstBoardNotes = {}, pending, renderCard} = {}) {
  if (suspendedRows.length) {
    rows = [...rows, ...suspendedRows];
    if (dailyTagBoards) dailyTagBoards = industryTagBoardCounts(suspendedRows, dailyTagBoards);
  }
  if (compactLabel) {
    rows = [...new Map(rows.map(row => [row.code, row])).values()];
    if (state.grouping === "industry") return renderCompactTiers(rows, {label: compactLabel, day, highlightLatest, renderCard});
  }
  const {columns, groupCount, unknown, regional, numeric, matchingMode, groupType} =
    buildIndustryColumns(rows, dailyTagBoards, state.grouping);
  const detail = limitBroken ? "broken" : limitDown ? "down" : "up";
  const byIndustry = !regional && !matchingMode;
  const groupFirst = limitBroken || !byIndustry;
  const groupingLabel = regional ? "地区" : numeric ? "代码" : matchingMode ? "拼音" : "行业";
  const deferred = byIndustry && globalThis.PersonalPreferences?.read("deferred_industry_columns")?.[`${day}/${detail}`];
  if (deferred?.length) {
    // Live quotes can merge or split columns. Keep the order on the individual labels.
    const priority = new Map(deferred.map((label, index) => [label, index + 1]));
    for (const column of columns) {
      column.deferredRank = Math.max(...column.labels.map(label => priority.get(label) || 0));
    }
    columns.sort((a, b) => a.deferredRank - b.deferredRank);
  }
  const compareGroupStocks = limitBroken ? compareStockBrokenTime
    : groupFirst && (!regional || !limitDown) ? (a, b) => (
    Number(Boolean(a.suspended)) - Number(Boolean(b.suspended))
    || (a.suspended ? 0 : b.boards - a.boards)
    || compareStockFirstTime(a, b)
  ) : compareStockFirstTime;
  const groupStocks = (stocks, height) => (groupFirst ? [...stocks] : stocks.filter(row => Number(row.boards) === height)).sort(compareGroupStocks);
  const tierLabel = height => height === 0 ? "板数待核实" : height === 1 ? "首板" : `${height} 板`;
  if (compactLabel) {
    const pool = highlightLatest ? stockCardLimitPool() : null;
    const limits = pool && day !== pool.date ? pool.limits : null;
    const groups = columns.map(({labels, stocks}) => {
      const title = escapeHTML(labels.join(" / "));
      const cards = groupStocks(stocks).map(peer => (renderCard || renderCompactStock)(peer, {highlightLatest, limits, showBoard: !limitBroken})).join("");
      return `<section class="date-compact-group" data-group-label="${title}" aria-label="${title}"><h6>${title} <span>${stocks.length} 只</span></h6><div class="round-cohort-grid">${cards}</div></section>`;
    }).join("");
    const repeated = columns.reduce((total, column) => total + column.stocks.length, 0) > rows.length;
    const summary = ` · ${groupCount} 个${groupType}${repeated ? " · 同一股票可跨组展示" : ""}`;
    return renderCompactBoard(rows, compactLabel, day, pool, summary, `<div class="date-compact-groups">${groups}</div>`);
  }
  const industryLayout = dateIndustryLayout(limitDown || limitBroken);
  const horizontal = industryLayout === "horizontal";
  // Reserve a shared name column for the longest rendered identity, including its controls and badges.
  const nameWidth = horizontal ? Math.max(136, ...rows.map(row => (
    Array.from(String(row.name || "—")).length * 15 + (row.archived === false ? 16 : 46)
    + (row.blacklisted === true ? 46 : 0) + (row.has_convertible_bond === true ? 30 : 0) + (groupFirst ? 40 : 0)
  ))) : 0;
  const heights = groupFirst ? [null] : [...new Set(rows.map(row => Number(row.boards)))].sort((a, b) => b - a);
  const sections = heights.map(height => {
    const label = groupFirst ? `按${groupingLabel}分组的` : tierLabel(height);
    const tierRows = groupFirst ? rows : rows.filter(row => Number(row.boards) === height);
    const groupedTable = horizontal && (groupFirst || height === 1);
    const tier = horizontal && height >= 2 ? [...new Map(tierRows.map(row => [row.code, row])).values()].sort(compareStockFirstTime) : tierRows;
    let sectionStart = `<section class="board-height-section board-group-section" aria-label="${label}${limitBroken ? "炸板" : ""}股票">`;
    if (!groupFirst) {
      const countLabel = boardStockCount(tier, `${tier.length} 只股票`);
      const countHTML = countLabel.replace(/\d+/g, "<strong>$&</strong>");
      const heading = renderTierHeading(tier, label, countHTML, day, detail, firstBoardNotes, tierNotes[height]);
      sectionStart = `<section class="board-height-section" data-board-height="${height}" aria-label="${label}，${countLabel}"><header class="board-height-heading">${heading}</header>`;
    }
    if (horizontal && !groupedTable) {
      const stocks = renderIndustryStockList(tier, highlightLatest, industryLayout, [], {renderCard});
      return `${sectionStart}${renderTierStockTable(label, `<tbody>${stocks}</tbody>`)}</section>`;
    }
    const cells = columns.map(({labels, stocks, deferredRank}, index) => {
      const name = labels.join(" / "), merged = labels.length > 1;
      const matching = groupStocks(stocks, height);
      if (groupedTable && !matching.length) return "";
      const addable = byIndustry && name !== unknown && (state.meta?.capabilities?.manage_tags ?? canEditTags());
      const key = industryColumnKey(labels), isDeferred = Boolean(deferredRank);
      const action = isDeferred ? "恢复" : "置后";
      const destination = groupedTable ? "首板末尾" : "最右侧";
      const actionTitle = isDeferred ? "恢复原排序" : `移到${destination}`;
      const actionLabel = isDeferred ? `恢复${name}的原排序` : `将${name}移到${destination}`;
      const actionIcon = isDeferred ? "M9 14 4 9l5-5M4 9h10a5 5 0 0 1 0 10h-3" : "M3 12h14m-5-5 5 5-5 5M21 5v14";
      const defer = addable ? `<button type="button" class="matrix-defer-industry" data-defer-industry="${escapeHTML(key)}" aria-label="${escapeHTML(actionLabel)}" title="${actionTitle}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${actionIcon}"/></svg>${action}</button>` : "";
      const sortKey = JSON.stringify([height, ...labels]), flat = industryCellTimeOrder(sortKey);
      const sortable = !groupFirst && matching.length && labels.some(root => tagHierarchy().parentKeys.has(root.toLocaleLowerCase()));
      const sortLabel = flat ? "按细分排序" : "按时间排序";
      const sortButton = sortable ? `<button type="button" class="matrix-sort-toggle" data-industry-sort="${escapeHTML(sortKey)}" aria-label="${sortLabel}" title="${sortLabel}" aria-pressed="${flat}"><svg class="matrix-sort-grouped" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4v16m0-12h4m-4 8h4M12 5h8M12 9h8M12 15h8M12 19h8"/></svg><svg class="matrix-sort-flat" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5v14m-3-3 3 3 3-3M11 5h10M11 12h7M11 19h4"/></svg></button>` : "";
      const deferredCards = !horizontal && industryLayout === "vertical" && index >= 7 ? pending : null;
      const content = matching.length ? (!groupFirst && !flat
        ? renderHierarchyStockGroups(matching, labels, highlightLatest, industryLayout, deferredCards, renderCard)
        : renderIndustryStockList(matching, highlightLatest, industryLayout, byIndustry ? labels : [], {
          showBoard: groupFirst && !limitBroken, boardInHeader: groupFirst && !limitDown && !limitBroken, showCodeSuffix: numeric, pending: deferredCards, renderCard,
        })) : '<div class="matrix-empty" aria-label="本组没有这个板数的股票">—</div>';
      const suspended = matching.filter(row => row.suspended).length;
      const count = boardStockCount(matching, `${matching.length} 只股票`);
      const groupCountHTML = suspended ? count : `${matching.length}<small>只</small>`;
      const cellHeading = `<h5${merged ? ` title="股票名单相同，合并展示：${escapeHTML(name)}"` : ""}>${industryColumnHeading(labels, addable, {defer})}</h5>${!groupFirst ? stockSessionSummary(matching, limitDown) : `<span>${groupCountHTML}</span>`}${sortButton}`;
      if (groupedTable) {
        return `<tbody class="matrix-tier-group" data-group-label="${escapeHTML(name)}"><tr class="matrix-tier-group-heading"><th colspan="11" scope="rowgroup"><div class="matrix-cell-header">${cellHeading}</div></th></tr>${content}</tbody>`;
      }
      return `<section class="matrix-cell ${matching.length ? "" : "matrix-cell-empty"}${merged ? " matrix-cell-merged" : ""}" data-matrix-column="${index}" data-stock-count="${matching.length - suspended}" data-group-label="${escapeHTML(name)}"${suspended ? ` data-suspended-count="${suspended}"` : ""} aria-label="${escapeHTML(name)}，${groupFirst ? "" : `${label}，`}${count}"><header class="matrix-cell-header">${cellHeading}</header>${content}</section>`;
    }).join("");
    if (groupedTable) return `${sectionStart}${renderTierStockTable(label, cells)}</section>`;
    return `${sectionStart}<div class="board-matrix-row">${cells}</div></section>`;
  }).join("");
  const matchingHint = numeric ? "代码后四位或后三位 · X 表示不同的一位 · 也按共同的 4 位或 3 位数字分组" : "4 → 3 → 2 → 1 个连续字母匹配，同一股票可跨组展示";
  const mergeHint = columns.length < groupCount
    ? `<span class="multi-tag-note"> · ${limitBroken ? "名单相同的分组合并展示" : horizontal ? "名单相同的首板板块合并展示" : `相同首板合并为 ${columns.length} 列`}</span>` : "";
  const aboveHints = horizontal || groupFirst ? "" : `<div class="matrix-above-hints" role="group" aria-label="上方高位股票指引" hidden>${columns.map(({labels}, index) => `<button type="button" data-above-column="${index}" hidden><span class="matrix-above-label">↑ ${escapeHTML(labels.join(" / "))}</span><span class="matrix-above-count"></span></button>`).join("")}</div>`;
  const stockTotal = suspendedRows.length ? `<strong>${rows.length - suspendedRows.length}</strong> 只涨停 · <strong>${suspendedRows.length}</strong> 只停牌` : `<strong>${rows.length}</strong> 只股票`;
  const highlightNote = highlightLatest
    ? `<span data-stock-card-priority-note>${stockCardPriorityNote(day || rows[0]?.date, stockCardLimitPool())}</span>` : "";
  const boardLabel = limitBroken ? `按${groupingLabel}分组、组内按最后炸板时间排列的股票`
    : groupFirst ? `按${groupingLabel}分组、组内按${regional && limitDown ? "时间" : "板数从高到低"}排列的股票` : horizontal ? "按连板高度从高到低横向展示的股票" : `按${groupType}分列、按连板高度分行的股票`;
  const scrollLabel = horizontal ? "内容" : "分组";
  return `<div class="industry-board-summary"><span><strong>${groupCount}</strong> 个${groupType} · ${stockTotal}<button type="button" class="button secondary small" data-export-industry-ebk aria-haspopup="dialog">导出 EBK 文件</button>${matchingMode ? `<span class="multi-tag-note"> · ${matchingHint}</span>` : ""}${mergeHint}${highlightNote}</span><div class="industry-board-controls"><span class="industry-scroll-hint">按住 Shift + 滚轮可左右滑动</span><button type="button" class="icon-button" data-industry-scroll="-1" aria-label="查看左侧${scrollLabel}">←</button><button type="button" class="icon-button" data-industry-scroll="1" aria-label="查看右侧${scrollLabel}">→</button></div></div>${aboveHints}<div class="industry-board${industryLayout ? ` industry-board-${industryLayout}` : ""}" role="region" aria-label="${boardLabel}" tabindex="0"><div class="board-comparison" style="--matrix-columns:${columns.length}${horizontal ? `;--matrix-tier-name-width:${nameWidth}px` : ""}">${sections}</div></div>`;
}

function toggleDeferredIndustryColumn(button) {
  const scope = `${$("trade-date").value}/${state.dateDetail || "up"}`;
  const priorities = {...PersonalPreferences.read("deferred_industry_columns")};
  const order = priorities[scope] || [];
  const labels = JSON.parse(button.dataset.deferIndustry);
  const remaining = order.filter(label => !labels.includes(label));
  if (remaining.length === order.length) remaining.push(...labels);
  if (remaining.length) priorities[scope] = remaining;
  else delete priorities[scope];
  PersonalPreferences.write("deferred_industry_columns", priorities);
  refreshIndustryOrder(button.closest(".industry-board"), button.matches(":focus-visible"));
}

function refreshIndustryOrder(board, restoreFocus = false) {
  if (!board) return;
  const left = board.scrollLeft;
  const position = {left: window.scrollX, top: window.scrollY, behavior: "instant"};
  renderDateDetails();
  const updated = $("date-table-area").querySelector(".industry-board");
  if (updated) {
    updated.scrollLeft = left;
    if (restoreFocus) updated.focus({preventScroll: true});
  }
  window.scrollTo(position);
  updateIndustryNavigation();
}

function toggleIndustryCellSort(button) {
  const key = button.dataset.industrySort, [, ...roots] = JSON.parse(key);
  const cell = button.closest(".matrix-cell, .matrix-tier-group");
  const tableRows = cell.tagName === "TBODY";
  const codes = new Set([...cell.querySelectorAll("[data-card-code]")].map(card => card.dataset.cardCode));
  const down = state.dateDetail === "down";
  const data = down ? state.dateDown?.data : state.dateData;
  const rows = [...(data?.rows || []), ...(down ? [] : data?.suspended_rows || [])].filter(row => codes.has(row.code)).sort(compareStockFirstTime);
  const flat = !industryCellTimeOrder(key), highlightLatest = !down && !data?.provisional;
  const overrides = state.industrySortOverrides ||= new Set();
  if (!overrides.delete(key)) overrides.add(key);
  if (state.dateBoard) state.dateBoard.layout = null;
  const layout = dateIndustryLayout(down);
  const content = flat ? renderIndustryStockList(rows, highlightLatest, layout, roots) : renderHierarchyStockGroups(rows, roots, highlightLatest, layout);
  cell.querySelectorAll(tableRows ? ":scope > tr:not(.matrix-tier-group-heading)" : ":scope > .industry-stock-list, :scope > .matrix-tag-subgroup").forEach(node => node.remove());
  cell.querySelector(tableRows ? ".matrix-tier-group-heading" : ".matrix-cell-header").insertAdjacentHTML("afterend", content);
  const row = cell.parentElement;
  if (row?.classList.contains("matrix-row-aligned")) alignVerticalIndustryRow(row);
  button.title = flat ? "按细分排序" : "按时间排序";
  button.setAttribute("aria-label", button.title);
  button.setAttribute("aria-pressed", String(flat));
  updateIndustryNavigation();
}

function renderTagEditor() {
  const tags = state.tagDraft.map((tag, index) => ({tag, index, name: tagEditorParts(tag).at(-1)}));
  $("tag-editor-list").innerHTML = tags.length ? tags.sort((a,b) => compareTags(a.name,b.name)).map(({tag,index,name}) => `
    <div class="tag-edit-chip">
      <span class="tag-edit-text"><span class="tag-edit-path" data-tag-path="${index}" hidden></span>${escapeHTML(name)}</span>
      <button type="button" data-remove-tag="${index}" aria-label="移除标签 ${escapeHTML(tag)}">×</button>
    </div>`).join("") : '<p class="tag-empty-hint">暂无标签。</p>';
  updateTagEditorPaths();
  $("tag-editor-error").hidden = true;
  renderTagSuggestions();
}

function tagEditorParts(tag) {
  if (tag.includes("/") && (tagRanks()?.has(tag.toLocaleLowerCase()) || state.tagEditorData?.tags?.includes(tag))) return [tag];
  return tag.split("/").map(part => part.trim());
}

function updateTagEditorPaths() {
  $("tag-editor-list").querySelectorAll("[data-tag-path]").forEach(path => {
    const parts = tagEditorParts(state.tagDraft[Number(path.dataset.tagPath)]);
    const parents = [...tagAncestors(parts[0]).reverse(), ...parts.slice(0, -1)];
    path.textContent = parents.length ? `${parents.join(" / ")} / ` : "";
    path.hidden = !parents.length;
  });
}

function defaultEditorTags(data) {
  return sortedTags(Array.isArray(data?.source_tags) ? data.source_tags : data?.source_tag ? [data.source_tag] : []);
}

function hideTagSuggestions() {
  state.tagSuggestionsActive = false;
  state.tagSuggestionRows = [];
  state.tagSuggestionIndex = -1;
  $("tag-new-suggestions").hidden = true;
  $("tag-new").setAttribute("aria-expanded", "false");
  $("tag-new").removeAttribute("aria-activedescendant");
}

function matchesExistingTag(name, query) {
  const value = name.toLocaleLowerCase().replace(/\s+/g, "");
  const needle = query.trim().toLocaleLowerCase().replace(/\s+/g, "");
  if (!needle) return false;
  let offset = 0;
  for (const letter of needle) {
    const index = value.indexOf(letter, offset);
    if (index < 0) return false;
    offset = index + letter.length;
  }
  return true;
}

function positionTagSuggestions() {
  const list = $("tag-new-suggestions");
  if (list.hidden) return;
  const rect = $("tag-new").getBoundingClientRect();
  const width = Math.min(rect.width, window.innerWidth - 24), top = rect.bottom + 5;
  list.style.left = `${Math.max(12, Math.min(rect.left, window.innerWidth - width - 12))}px`;
  list.style.top = `${top}px`;
  list.style.width = `${width}px`;
  list.style.maxHeight = `${Math.max(32, Math.min(200, window.innerHeight - top - 12))}px`;
}

function renderTagSuggestions() {
  const input = $("tag-new"), list = $("tag-new-suggestions"), query = (input.value || "").trim();
  if (!state.tagSuggestionsActive || !$("tag-dialog").open || !state.tagEditorData || !query || state.stockEditorFinishing || state.tagBlacklistSaving) { hideTagSuggestions(); return; }
  const draft = new Set((state.tagDraft || []).map(tag => tag.split("/").at(-1).trim().toLocaleLowerCase()));
  const parts = query.split("/").map(part => part.trim()), parents = parts.slice(0, -1), child = parts.at(-1);
  state.tagSuggestionRows = (state.tagSuggestionCatalog?.tags || []).filter(tag => {
    const ancestors = tagAncestors(tag.name);
    const matches = parents.length
      ? parents.every(Boolean) && ancestors.length >= parents.length && parents.every((parent,index) => parent.toLocaleLowerCase() === ancestors[parents.length - index - 1].toLocaleLowerCase()) && (!child || matchesExistingTag(tag.name, child))
      : matchesExistingTag(tag.name, query) || ancestors.some(parent => matchesExistingTag(parent, query));
    return matches && !draft.has(tag.name.toLocaleLowerCase());
  });
  state.tagSuggestionIndex = -1;
  const message = state.tagSuggestionLoading ? "正在读取已有标签…" : state.tagSuggestionError ? "已有标签暂时无法读取，仍可手动添加新标签。" : parents.length ? (child ? "没有匹配的子标签，可直接添加；新层级将在保存标签后生效。" : "没有可添加的子标签，请在斜杠后输入新子标签名称。") : "没有匹配的已有标签，可直接添加新标签。";
  list.innerHTML = state.tagSuggestionRows.map((tag,index) => {
    const parents = tagAncestors(tag.name).reverse();
    return `<li role="presentation"><button type="button" id="tag-existing-option-${index}" role="option" aria-selected="false" data-existing-tag-index="${index}"><span>${parents.length ? `<span class="tag-suggestion-path">${escapeHTML(parents.join(" / "))} / </span>` : ""}<span>${escapeHTML(tag.name)}</span></span><small>${numberValue(tag.count)} 只股票</small></button></li>`;
  }).join("") || `<li class="tag-suggestion-message" role="presentation">${message}</li>`;
  list.hidden = false;
  input.setAttribute("aria-expanded", "true");
  input.removeAttribute("aria-activedescendant");
  positionTagSuggestions();
}

async function loadTagSuggestionCatalog() {
  const generation = state.tagSuggestionGeneration = (state.tagSuggestionGeneration || 0) + 1;
  const code = state.tagEditingCode;
  state.tagSuggestionCatalog = null;
  state.tagSuggestionLoading = true;
  state.tagSuggestionError = false;
  try {
    const data = await request("/api/tags", "tag-editor-catalog");
    if (!data || generation !== state.tagSuggestionGeneration || !$("tag-dialog").open || state.tagEditingCode !== code) return;
    if (!Array.isArray(data.tags) || data.tags.some(tag => typeof tag.name !== "string")) throw new Error("标签列表格式无效");
    applyTagOrder(data);
    if (state.tagEditorData) updateTagEditorPaths();
  } catch {
    if (generation === state.tagSuggestionGeneration) state.tagSuggestionError = true;
  } finally {
    if (generation === state.tagSuggestionGeneration) { state.tagSuggestionLoading = false; renderTagSuggestions(); }
  }
}

function chooseExistingTag(index) {
  if (!state.tagEditorData || state.stockEditorFinishing || state.tagBlacklistSaving) return;
  const tag = state.tagSuggestionRows?.[index];
  if (!tag) return;
  $("tag-new").value = tag.name;
  addTagDraft();
}

function onTagSuggestionInput() {
  $("tag-new").setCustomValidity("");
  updateAddTagButton();
  if ($("tag-new").value.trim() && !state.tagSuggestionLoading && !state.tagSuggestionError &&
      (!state.tagSuggestionCatalog || state.tagSuggestionCatalog.revision !== state.meta?.tag_catalog_revision)) {
    loadTagSuggestionCatalog();
  }
  state.tagSuggestionsActive = true;
  renderTagSuggestions();
}

function onTagSuggestionKeydown(event) {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === "Escape" && !$("tag-new-suggestions").hidden) { event.preventDefault(); event.stopPropagation(); hideTagSuggestions(); return; }
  if (["ArrowDown", "ArrowUp"].includes(event.key)) {
    event.preventDefault();
    if ($("tag-new-suggestions").hidden) { state.tagSuggestionsActive = true; renderTagSuggestions(); }
    const rows = state.tagSuggestionRows || [];
    if (!rows.length) return;
    const previous = state.tagSuggestionIndex ?? -1;
    state.tagSuggestionIndex = previous < 0 ? event.key === "ArrowDown" ? 0 : rows.length - 1 : (previous + (event.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length;
    $("tag-new-suggestions").querySelectorAll("[data-existing-tag-index]").forEach((button,index) => button.setAttribute("aria-selected", String(index === state.tagSuggestionIndex)));
    $("tag-new").setAttribute("aria-activedescendant", `tag-existing-option-${state.tagSuggestionIndex}`);
    $("tag-new-suggestions").querySelector(`[data-existing-tag-index="${state.tagSuggestionIndex}"]`)?.scrollIntoView({block:"nearest"});
  } else if (event.key === "Enter") {
    event.preventDefault();
    if (!$("tag-new-suggestions").hidden && state.tagSuggestionIndex >= 0) chooseExistingTag(state.tagSuggestionIndex);
    else addTagDraft();
  }
}

function updateAddTagButton() {
  const input = $("tag-new");
  $("add-tag").disabled = input.disabled || !input.value.trim();
}

function updateTagEditorControls() {
  const busy = Boolean(state.stockEditorFinishing || state.tagBlacklistSaving);
  $("save-tags").textContent = state.stockEditorFinishing ? "正在保存…" : "保存";
  $("save-tags").hidden = !canEditTags() && !canEditNotes();
  $("tag-dialog").setAttribute("aria-busy", String(busy));
  $("save-tags").disabled = busy || Boolean(state.noteConflict) || !(canEditTags() && state.tagEditorData || canEditNotes() && state.noteEditorData);
  $("close-tags").disabled = busy;
  $("cancel-tags").disabled = busy;
  $("tag-editor-form").hidden = !canEditTags();
  $("tag-editor-form").querySelectorAll("input, button").forEach(control => { control.disabled = busy || !state.tagEditorData; });
  const hasProvinceOptions = canEditTags() && Boolean(state.tagEditorData?.province_options?.length) && state.tagEditorData.province_overrides !== undefined;
  const provinceCount = stockProvinceDraftValues().length;
  $("stock-editor-address").hidden = !hasProvinceOptions;
  $("add-stock-province").disabled = busy || !hasProvinceOptions || provinceCount >= state.tagEditorData.province_options.length;
  if (hasProvinceOptions) $("stock-province-list").querySelectorAll("select, button").forEach(control => {
    control.disabled = busy || (provinceCount === 1 && control.matches("[data-remove-stock-province]"));
  });
  $("retry-stock-tags").disabled = busy;
  $("tag-blacklist-control").hidden = !canEditBlacklist();
  $("tag-blacklist").disabled = !canEditBlacklist() || !state.tagEditorData || busy;
  $("tag-new").disabled = !state.tagEditorData || busy;
  updateAddTagButton();
  if (busy || !state.tagEditorData) hideTagSuggestions();
}

function syncTagBlacklistMembership(code, blacklisted, data) {
  state.blacklistData = data;
  updateStockProfileRows(code, {blacklisted});
  if (state.tab === "date") {
    // Membership changes neither grouping nor order. Keep the existing board and rankings mounted.
    for (const card of $("date-view").querySelectorAll(`[data-card-code="${code}"]`)) {
      card.classList.toggle("blacklisted-stock", blacklisted);
      syncStockBlacklistBadge(card);
    }
  } else if (state.tab === "stock" && state.selectedStock?.code === code) {
    $("stock-blacklist-label").hidden = !blacklisted;
  } else if (state.tab === "intraday" && minuteProfileStock()?.code === code) {
    $("minute-stock-blacklist").hidden = !blacklisted;
  }
}

async function changeTagBlacklist() {
  const editor = state.tagEditorData;
  if (!editor || !canEditBlacklist() || state.stockEditorFinishing || state.tagBlacklistSaving) return;
  const previous = editor.blacklisted === true;
  const blacklisted = $("tag-blacklist").checked;
  if (blacklisted === previous) return;
  state.tagBlacklistSaving = true;
  $("tag-blacklist-error").hidden = true;
  $("tag-blacklist-status").textContent = "正在保存…";
  updateTagEditorControls();
  try {
    const data = await request("/api/blacklist", "tag-blacklist-save", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({code: editor.code, action: blacklisted ? "add" : "remove"})});
    if (!data) throw new Error("未能确认黑名单状态，请重新打开弹窗核实后重试。");
    editor.blacklisted = blacklisted;
    syncTagBlacklistMembership(editor.code, blacklisted, data);
    $("tag-blacklist-status").textContent = blacklisted ? "已加入黑名单" : "已移出黑名单";
  } catch (error) {
    $("tag-blacklist").checked = previous;
    $("tag-blacklist-status").textContent = "";
    $("tag-blacklist-error").textContent = error.message;
    $("tag-blacklist-error").hidden = false;
  } finally {
    state.tagBlacklistSaving = false;
    updateTagEditorControls();
  }
}

async function loadEditorTags(code) {
  state.tagEditingCode = code;
  state.tagEditorData = null;
  state.tagDraft = [];
  state.stockProvinceDraft = null;
  $("tag-editor-list").hidden = true;
  $("tag-editor-list").innerHTML = "";
  const feedback = $("tag-editor-loading");
  feedback.hidden = true;
  $("tag-editor-error").hidden = true;
  $("retry-stock-tags").hidden = true;
  $("tag-blacklist").checked = false;
  $("tag-blacklist-status").textContent = "";
  $("tag-blacklist-error").hidden = true;
  $("tag-new").value = "";
  $("tag-new").setCustomValidity("");
  hideTagSuggestions();
  state.tagSuggestionLoading = false;
  state.tagSuggestionError = false;
  updateTagEditorControls();
  if (!canEditTags() && !canEditBlacklist()) return;
  feedback.textContent = "正在读取标签…";
  feedback.hidden = false;
  const isCurrent = () => $("tag-dialog").open && state.tagEditingCode === code;
  const display = data => {
    feedback.hidden = true;
    $("tag-editor-list").hidden = false;
    state.tagEditorData = data;
    state.tagDraft = [...data.tags];
    state.stockProvinceDraft = data.province_overrides ?? null;
    if (data.province_options?.length && data.province_overrides !== undefined) renderStockProvinceEditor();
    $("tag-blacklist").checked = data.blacklisted === true;
    $("tag-stock-label").textContent = `${data.name} · ${data.code}`;
    renderTagEditor();
    updateTagEditorControls();
  };
  let cached;
  try {
    const data = await request(`/api/stock-tags?${new URLSearchParams({ code })}`, "tags", {
      reuse: true,
      onCached: $("tag-dialog").open ? null : snapshot => { cached = snapshot; display(snapshot); },
      onReadRetry: attempt => {
        if (!cached && isCurrent()) feedback.textContent = `正在自动重试读取标签（${attempt}/2）…`;
      },
    });
    if (!data || !isCurrent() || data === cached) return;
    if (cached && (state.tagBlacklistSaving || state.stockEditorFinishing || $("tag-new").value ||
        JSON.stringify(state.tagDraft) !== JSON.stringify(cached.tags) ||
        JSON.stringify(state.stockProvinceDraft) !== JSON.stringify(cached.province_overrides ?? null))) return;
    display(data);
  } catch (error) {
    if (!isCurrent()) return;
    feedback.hidden = true;
    $("tag-editor-error").textContent = cached ? "暂时无法核对最新标签，当前显示上次读取的内容。" : `标签读取失败。${error.message}`;
    $("tag-editor-error").hidden = false;
    $("retry-stock-tags").hidden = Boolean(cached);
  }
}

function stockProvinceDraftValues() {
  const source = state.tagEditorData?.source_province;
  return state.stockProvinceDraft ?? (source ? [source] : []);
}

function renderStockProvinceEditor() {
  const provinces = stockProvinceDraftValues();
  const removeTitle = provinces.length === 1 ? "至少保留一个地址标签" : "移除地址";
  const options = selected => state.tagEditorData.province_options.filter(name => name === selected || !provinces.includes(name)).map(name =>
    `<option value="${escapeHTML(name)}"${name === selected ? " selected" : ""}>${escapeHTML(name)}</option>`).join("");
  $("stock-province-list").innerHTML = provinces.map((name, index) => `<div class="stock-province-row">
    <select data-stock-province="${index}" aria-label="修改地址 ${escapeHTML(name)}" form="tag-editor-form">${options(name)}</select>
    <button type="button" class="icon-button" data-remove-stock-province="${index}" aria-label="移除地址 ${escapeHTML(name)}" title="${removeTitle}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button>
  </div>`).join("");
  $("add-stock-province").innerHTML = `<option value="">${provinces.length ? "添加地址" : "选择地址"}</option>${options()}`;
}

function editStockProvince(index, value) {
  const options = state.tagEditorData?.province_options;
  if (!options || !canEditTags() || state.stockEditorFinishing || state.tagBlacklistSaving) return;
  const provinces = [...stockProvinceDraftValues()];
  if (!value && provinces.length <= 1) return;
  if (value && (!options.includes(value) || provinces.includes(value))) return;
  provinces.splice(index ?? provinces.length, 1, ...(value ? [value] : []));
  state.stockProvinceDraft = provinces;
  renderStockProvinceEditor();
  updateTagEditorControls();
  const focusIndex = Math.min(index ?? provinces.length - 1, provinces.length - 1);
  ($("stock-province-list").querySelector(`[data-stock-province="${focusIndex}"]`) || $("add-stock-province")).focus();
}

function addTagDraft() {
  if (!state.tagEditorData || state.stockEditorFinishing || state.tagBlacklistSaving) return false;
  const input = $("tag-new"), entered = input.value.trim();
  const parts = tagEditorParts(entered);
  const value = parts.map(part => state.tagSuggestionCatalog?.tags.find(tag => tag.name.toLocaleLowerCase() === part.toLocaleLowerCase())?.name || part).join("/");
  input.setCustomValidity("");
  if (!value) return false;
  const limit = Math.max(20, state.tagEditorData?.tags?.length || 0, defaultEditorTags(state.tagEditorData).length + (state.tagEditorData?.merge_defaults ? 20 : 0));
  if (parts.some(part => !part || part.length > 30)) input.setCustomValidity("斜杠前后需填写标签名称，每级 1 至 30 个字符。");
  else if (state.tagDraft.length >= limit) input.setCustomValidity(`每只股票最多保留 ${limit} 个标签。`);
  else if (state.tagDraft.some(tag => tagEditorParts(tag).at(-1).toLocaleLowerCase() === parts.at(-1).toLocaleLowerCase())) input.setCustomValidity("这个标签已存在。");
  if (!input.reportValidity()) return false;
  state.tagDraft.push(value);
  input.value = "";
  updateAddTagButton();
  renderTagEditor();
  input.focus();
  return true;
}

function refreshSavedStockCards(cards, data) {
  for (const card of cards) {
    const region = card.querySelector(".matrix-tier-region");
    if (region) region.innerHTML = stockCardRegionTag(data);
    const tags = card.querySelector(".matrix-tier-tag-values") || card.querySelector(".stock-tags");
    if (!tags) continue;
    const highlighted = new Set([...tags.querySelectorAll(".stock-sector-tag")].map(tag => tag.textContent.toLocaleLowerCase()));
    tags.innerHTML = stockCardTagsHTML(data, false, !region, highlighted);
  }
}

async function saveTagEditor({tagsChanged = true, provinceOverrides} = {}) {
  const tab = state.tab, date = $("trade-date").value;
  const minuteDate = state.intradayDate, minutePane = state.intradayPane;
  const editor = state.tagEditorData;
  const payload = {code: editor.code};
  if (tagsChanged) Object.assign(payload, {tags: state.tagDraft, revision: editor.revision, tag_alias_revision: editor.tag_alias_revision});
  if (provinceOverrides !== undefined) Object.assign(payload, {province_overrides: provinceOverrides, previous_province_overrides: editor.province_overrides});
  $("tag-editor-error").hidden = true;
  let data;
  try {
    data = await request("/api/stock-tags", "tags-save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    if (!data) throw new Error("股票资料未确认保存，请重试。");
  } catch (error) {
    $("tag-editor-error").textContent = error.message;
    $("tag-editor-error").hidden = false;
    return;
  }
  if (tagsChanged) state.tagSuggestionCatalog = null;
  const position = {left: window.scrollX, top: window.scrollY, behavior: "instant"};
  const scrollLeft = tab === "date" ? $("date-table-area").querySelector(".industry-board")?.scrollLeft : null;
  closeStockEditor();
  if (scrollLeft != null) {
    const board = $("date-table-area").querySelector(".industry-board");
    if (board) board.scrollLeft = scrollLeft;
  }
  window.scrollTo(position);

  const profile = {};
  if (tagsChanged) profile.tags = data.tags;
  if (data.registered_provinces !== undefined) profile.registered_provinces = data.registered_provinces;
  if (data.registered_province !== undefined) profile.registered_province = data.registered_province;
  updateStockProfileRows(data.code, profile);
  if (state.stockPreview?.code === data.code) {
    paintPreviewProfile(state.stockPreview);
    state.stockPreview.groupsReady = false;
    if (state.stockPreview.tab === "clues") showStockPreviewTab("clues");
  }
  if (tab === "date" && state.tab === tab) {
    refreshSavedStockCards($("date-view").querySelectorAll(`[data-card-code="${data.code}"]`), data);
  }

  void (tagsChanged ? refreshTagOrder() : Promise.resolve()).then(() => {
    if (state.tab !== tab) return;
    if (tab === "stock" && state.selectedStock?.code === data.code) {
      renderStockProfile(state.stockData?.stock || state.selectedStock);
      return;
    }
    if (tab === "intraday" && minutePane === "mainboard" && state.intradayDate === minuteDate && state.intradayPane === minutePane) {
      const timelineStock = state.minuteTimelineData?.pool?.find(row => row.code === data.code);
      if (tagsChanged && timelineStock) {
        const tags = $("minute-timeline-list").querySelector(`[data-day-stock="${data.code}"] .minute-timeline-tags`);
        if (tags) tags.outerHTML = minuteTimelineTagsHTML(timelineStock);
      }
      renderMinuteChartHeading();
      if (tagsChanged) return loadMinuteTagGroups();
      return;
    }
    if (tab === "seven") return loadSeven();
    if (tab === "validation") return window.ModelValidation.load();
    if (tab === "date" && $("trade-date").value === date && state.dateData) {
      const daily = state.dateData;
      if (tagsChanged) {
        daily.tag_board_counts = industryTagBoardCounts(daily.rows);
        if (["ok", "provisional"].includes(daily.data_status)) {
          daily.sector_pending = true;
          updateDateSector(daily, state.dateQuery, true);
        }
      }
      // Only group membership and sector similarity depend on this edit.
      const regroup = state.grouping === "industry" && tagsChanged || state.grouping === "region" && provinceOverrides !== undefined;
      if (regroup) {
        const board = $("date-table-area").querySelector(".industry-board");
        if (board) refreshIndustryOrder(board);
        else renderDateDetails();
      }
    }
  });
}

function noteLocalDate(value) {
  if (typeof value === "string") return value.slice(0, 10);
  return new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function stockNoteFields(id = null) {
  if (id === null) return {content: $("stock-note-content"), time: $("stock-note-time"), dateButton: $("add-stock-note-date"), dateTag: $("stock-note-date-tag"), removeDate: $("remove-stock-note-date")};
  const row = $("stock-note-history").querySelector(`[data-note-id="${id}"]`);
  return row ? stockNoteRowFields(row) : null;
}

function stockNoteRowFields(row) {
  return {content: row.querySelector("[data-note-content]"), time: row.querySelector("[data-note-time]"), dateButton: row.querySelector("[data-note-add-date]"), dateTag: row.querySelector("[data-note-date-tag]"), removeDate: row.querySelector("[data-note-remove-date]")};
}

function expandStockNoteDate(id = null) {
  if (!canEditNotes() || !state.noteEditorData || (state.noteSaving && !state.noteAutoSaving) || state.stockEditorFinishing) return;
  const fields = stockNoteFields(id);
  if (!fields) return;
  if (!fields.time.value) fields.time.value = noteLocalDate();
  updateStockNoteControls();
  fields.time.focus();
  if (id !== null) scheduleStockNoteAutosave();
}

function removeStockNoteDate(id = null) {
  if (!canEditNotes() || !state.noteEditorData || (state.noteSaving && !state.noteAutoSaving) || state.stockEditorFinishing) return;
  const fields = stockNoteFields(id);
  if (!fields) return;
  fields.time.value = "";
  updateStockNoteControls();
  fields.content.focus();
  if (id !== null) scheduleStockNoteAutosave();
}

function captureStockNoteDrafts() {
  const drafts = new Map();
  const entries = new Map(state.noteEditorData?.entries?.map(entry => [entry.id, entry]));
  $("stock-note-history").querySelectorAll("[data-note-id]").forEach(row => {
    const id = Number(row.dataset.noteId), entry = entries.get(id);
    const content = row.querySelector("[data-note-content]"), time = row.querySelector("[data-note-time]");
    const text = content.value.trim() ? content.value : "";
    if (entry && (text !== entry.content || time.value !== (entry.note_date ?? noteLocalDate(entry.occurred_at)))) {
      drafts.set(id, {content: text, time: time.value});
    }
  });
  state.noteDrafts = drafts;
}

function resizeStockNoteContents() {
  if (!$("tag-dialog").open) return;
  const fields = [$("stock-note-content"), ...$("stock-note-history").querySelectorAll("[data-note-content]")];
  fields.forEach(input => { input.style.height = "36px"; });
  const heights = fields.map(input => Math.max(36, (input.scrollHeight || 0) + 2));
  fields.forEach((input, index) => { input.style.height = `${heights[index]}px`; });
}

function renderStockNoteHistory() {
  const entries = state.noteEditorData?.entries || [];
  $("stock-note-history").innerHTML = entries.length ? entries.map((entry, index) => {
    const draft = state.noteDrafts?.get(entry.id) || {content: entry.content, time: entry.note_date ?? noteLocalDate(entry.occurred_at)};
    return `<div class="stock-note-node" data-note-id="${entry.id}"><div class="stock-note-node-body"><div class="stock-note-input"><button type="button" class="icon-button stock-note-date-button" data-note-add-date="${entry.id}" aria-label="为第 ${index + 1} 条备注设置日期" title="设置日期" aria-controls="stock-note-date-tag-${entry.id}"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="5" width="16" height="16" rx="2"/><path d="M8 3v4m8-4v4M4 11h16m-8 3v4m-2-2h4"/></svg></button><span class="stock-note-date-tag" id="stock-note-date-tag-${entry.id}" data-note-date-tag hidden><input id="stock-note-date-${entry.id}" type="date" data-note-time value="${escapeHTML(draft.time)}" aria-label="第 ${index + 1} 条备注日期（可选）"><button type="button" class="stock-note-date-remove" data-note-remove-date="${entry.id}" aria-label="移除第 ${index + 1} 条备注日期" title="移除日期"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 7 10 10M17 7 7 17"/></svg></button></span><textarea data-note-content maxlength="5000" rows="1" aria-label="第 ${index + 1} 条备注内容" placeholder="空备注">${escapeHTML(draft.content)}</textarea></div><div class="stock-note-node-actions"><button type="button" class="button secondary small stock-note-delete" data-delete-note="${entry.id}" aria-label="删除第 ${index + 1} 条备注">删除</button></div></div></div>`;
  }).join("") : "";
  $("stock-note-history").querySelectorAll("[data-note-content]").forEach((input, index) => {
    const entry = entries[index];
    input.value = state.noteDrafts?.get(entry.id)?.content ?? entry.content;
  });
}

function updateStockNoteControls({resize = true} = {}) {
  const busy = Boolean(state.noteSaving), lockInputs = Boolean((busy && !state.noteAutoSaving) || state.stockEditorFinishing), ready = Boolean(state.noteEditorData), editable = canEditNotes();
  const readOnly = !editable || Boolean(state.noteConflict);
  if (!state.stockEditorFinishing) captureStockNoteDrafts();
  $("stock-note-form").hidden = !editable;
  for (const row of [null, ...$("stock-note-history").querySelectorAll("[data-note-id]")]) {
    const fields = row ? stockNoteRowFields(row) : stockNoteFields();
    fields.content.disabled = fields.time.disabled = lockInputs || !ready;
    fields.content.readOnly = fields.time.readOnly = readOnly;
    const dated = Boolean(fields.time.value);
    fields.dateTag.hidden = !dated;
    fields.dateButton.hidden = !editable || dated;
    fields.dateButton.disabled = lockInputs || !ready || readOnly;
    fields.dateButton.setAttribute("aria-expanded", String(dated));
    fields.removeDate.hidden = !editable || !fields.time.value;
    fields.removeDate.disabled = lockInputs || !ready || readOnly;
    if (row) {
      const remove = row.querySelector("[data-delete-note]");
      remove.hidden = !editable;
      remove.disabled = busy || state.stockEditorFinishing || !ready || readOnly;
    }
  }
  $("save-stock-note").disabled = busy || state.stockEditorFinishing || !ready || readOnly || !$("stock-note-content").value.trim();
  $("save-stock-note").hidden = !editable;
  $("undo-stock-note").hidden = !editable || !state.noteUndoId;
  $("undo-stock-note").disabled = busy || state.stockEditorFinishing || !ready || readOnly;
  $("retry-stock-note").disabled = busy || state.stockEditorFinishing;
  $("stock-note-count").textContent = `${$("stock-note-content").value.length} / 5000`;
  if (resize) resizeStockNoteContents();
}

function hideShareholderTooltip() {
  clearTimeout(state.shareholderTimer);
  if ($("shareholder-info-dialog").open) $("shareholder-info-dialog").close();
  state.shareholderGeneration = (state.shareholderGeneration || 0) + 1;
  state.requests?.shareholders?.abort();
  state.requests?.["stock-market-values"]?.abort();
  state.requests?.subsidiaries?.abort();
  state.shareholderAnchor?.removeAttribute("aria-controls");
  state.shareholderAnchor?.setAttribute("aria-expanded", "false");
  state.shareholderAnchor = null;
  state.shareholderPinned = false;
  state.shareholderData = null;
  state.subsidiaryData = null;
  state.subsidiaryLoading = false;
  state.shareholderTab = "common";
  $("shareholder-tooltip").hidden = true;
}

function scheduleShareholderHide() {
  clearTimeout(state.shareholderTimer);
  if (!state.shareholderPinned) state.shareholderTimer = setTimeout(hideShareholderTooltip, 200);
}

const SHAREHOLDER_FILTER_GROUPS = [
  {id: "person", label: "个人", types: ["个人"]},
  {id: "company", label: "企业及其他", types: ["企业股东", "控股机构", "其他", "未分类", "控股主体"]},
  {id: "state", label: "国资及国家队", types: ["国资", "国家队"]},
  {id: "finance", label: "基金及金融机构", types: ["基金", "QFII", "保险", "社保", "券商", "信托", "AMC"]},
  {id: "clearing", label: "中央汇金及香港结算", types: ["中央汇金", "香港中央结算有限公司", "中金香港资管账户"]},
];

function shareholderTypeBlocked(type) {
  if (!state.shareholderBlockedTypes) {
    const entries = PersonalPreferences.read("shareholder_blocked_types") || [];
    state.shareholderBlockedTypes = new Map(entries);
    for (const split of ["香港中央结算有限公司", "企业股东", "AMC"]) {
      if (!state.shareholderBlockedTypes.has(split)) state.shareholderBlockedTypes.set(split, state.shareholderBlockedTypes.get("其他") ?? false);
    }
    if (!state.shareholderBlockedTypes.has("中央汇金")) state.shareholderBlockedTypes.set("中央汇金", state.shareholderBlockedTypes.get("国家队") ?? false);
    if (!state.shareholderBlockedTypes.has("中金香港资管账户")) state.shareholderBlockedTypes.set("中金香港资管账户", state.shareholderBlockedTypes.get("香港中央结算有限公司"));
  }
  return state.shareholderBlockedTypes.get(type) ?? ["基金", "QFII"].includes(type);
}

function filteredShareholderRows(data) {
  return data.rows.map(peer => {
    const holders = peer.holders.filter(holder => !shareholderTypeBlocked(holder.type));
    return {...peer, holders, shared_count: holders.length};
  }).filter(peer => peer.shared_count > 0)
    .sort((a, b) => Number(b.same_day_limit_up) - Number(a.same_day_limit_up) || b.shared_count - a.shared_count || a.code.localeCompare(b.code));
}

function updateShareholderTooltip() {
  const tooltip = $("shareholder-tooltip");
  tooltip.innerHTML = renderShareholderTooltip(state.shareholderData, state.shareholderLimit);
  for (const input of tooltip.querySelectorAll("[data-shareholder-block-group]")) {
    input.indeterminate = input.getAttribute("aria-checked") === "mixed";
  }
}

function renderShareholderMarketValues(values) {
  const items = [["total", "总市值"], ["circulating", "流通市值"], ["free_float", "自由流通市值"], ["actual_circulating", "实际流通市值"]];
  const date = values?.quote_at?.slice(0, 16).replace("T", " ") || values?.date;
  const hasValues = items.some(([key]) => values?.[key] != null);
  const note = !values ? "正在读取市值…" : !hasValues ? "该交易日暂无市值数据" :
    `行情 ${escapeHTML(date)}${values.free_float_date ? ` · 自由流通股本 ${escapeHTML(values.free_float_date)}` : ""}`;
  const actualNote = values?.actual_circulating_report_date ? ` · 股东报告期 ${escapeHTML(values.actual_circulating_report_date)} · 按最新披露估算` : "";
  const actualTitle = values?.actual_circulating_holding_ratio != null
    ? `流通市值 ×（1－十大流通股东占流通股本比例合计 ${values.actual_circulating_holding_ratio.toLocaleString("zh-CN", {maximumFractionDigits: 4})}%）；按最新披露资料估算，并非历史当日持仓`
    : "需要该日流通市值及完整的十大流通股东比例；股东报告期晚于行情日时暂缺";
  return `<div class="shareholder-market-grid">${items.map(([key, label]) => {
    const value = values?.[key];
    return `<div${key === "actual_circulating" ? ` title="${escapeHTML(actualTitle)}"` : ""}><span>${label}</span><strong>${value == null ? (key === "actual_circulating" && values ? "暂缺" : "—") : `${(value / 1e8).toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2})}<small>亿元</small>`}</strong></div>`;
  }).join("")}</div><p class="shareholder-market-note">${note}${actualNote}</p>`;
}

function renderShareholderTooltip(data, limit = 50) {
  const scopes = {total: "十大股东", float: "十大流通股东"};
  const ratioLabels = {total: "占总股本", float: "占总流通股本"};
  const ratioText = ratio => ratio == null ? "未披露" : `${ratio.toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 4})}%`;
  const kinds = {...scopes, controller: "控股股东", actual_controller: "实际控制人", parent_owner: "上层股东"};
  const relationText = relations => [...new Set(relations.map(r => kinds[r.kind]))].join(" / ");
  const holdingCell = report => {
    if (!report) return '<td><small>暂无该名单记录</small></td>';
    const shares = report.holding_shares;
    const shareLabel = shares == null ? "<strong>股数未披露</strong>" :
      `<strong title="${shares.toLocaleString("zh-CN")} 股">${Math.round(shares / 10_000).toLocaleString("zh-CN")} 万股</strong>`;
    return `<td><div class="shareholder-peer-figures">${shareLabel}<strong>${ratioText(report.holding_ratio)}</strong></div><small>${escapeHTML(report.date)}</small></td>`;
  };
  const controls = data.control_owners || [];
  const tab = state.shareholderTab || "common";
  const controlEmpty = data.control_status === "error" ? "暂未获取成功" : data.control_checked ? "暂无明确披露" : "正在获取";
  const profiles = data.profiles.filter(p => p.report_date);
  const rows = filteredShareholderRows(data);
  const groupOptions = SHAREHOLDER_FILTER_GROUPS.map(group => {
    const blocked = group.types.filter(shareholderTypeBlocked);
    const all = blocked.length === group.types.length, mixed = blocked.length > 0 && !all;
    const note = `${group.types.join("、")}；${blocked.length ? `已屏蔽：${blocked.join("、")}` : "当前全部显示"}`;
    return `<label title="${escapeHTML(note)}"><input type="checkbox" data-shareholder-block-group="${group.id}"${all ? " checked" : ""} aria-checked="${mixed ? "mixed" : all}"><span>${group.label}</span>${mixed ? '<small class="shareholder-filter-partial">部分</small>' : ""}</label>`;
  }).join("");
  const dayLabel = data.date_status === "unavailable" ? `${escapeHTML(data.date)} · 当日涨停数据尚未取得，暂不标记同涨停`
    : `${escapeHTML(data.date)} · ${data.date_status === "provisional" ? "盘中暂定" : "收盘确认"}${data.date_stale ? " · 涨停快照延迟" : ""}${data.date_fetched_at ? ` · ${escapeHTML(data.date_fetched_at.slice(11, 16))} 获取` : ""}`;
  const message = !profiles.length && !controls.length ? (data.status === "error" ? "股东资料暂未获取成功，稍后自动重试" : data.profiles.length === 2 ? "来源暂无可用股东资料" : "股东资料正在获取，请稍后再查看")
    : !data.rows.length ? "在已取得资料的股票中，暂未发现共同股东" : !rows.length ? "当前分类下的共同股东已全部屏蔽，可取消勾选后查看关联股票" : "";
  const common = `<div class="shareholder-filter"><div class="shareholder-filter-heading"><span>屏蔽分类</span><span>${rows.length} 只关联股票</span></div><div class="shareholder-filter-options" role="group" aria-label="屏蔽股东分类">${groupOptions}</div></div>
    ${rows.slice(0, limit).map(peer => `<div class="shareholder-peer${peer.same_day_limit_up ? " together" : ""}">
      <div class="shareholder-peer-title"><button type="button" class="stock-name-button" data-shareholder-peer="${escapeHTML(peer.code)}" data-peer-name="${escapeHTML(peer.name)}">${escapeHTML(peer.name)}</button><span class="row-stock-code">${escapeHTML(peer.code)}</span>${peer.same_day_limit_up ? '<span class="shareholder-together">当日同涨停</span>' : ""}<span class="shareholder-count">${peer.shared_count} ${peer.holders.some(h => h.relations?.length || h.own_relations?.some(r => !scopes[r.kind])) ? "项共同关系" : "位共同股东"}</span></div>
      <ul>${peer.holders.map(holder => {
        const own = holder.own_relations || [];
        const reports = Object.entries(scopes).map(([scope, label]) => {
          const ownReport = own.find(report => report.kind === scope);
          const peerReport = holder.reports.find(report => report.scope === scope);
          if (!ownReport && !peerReport) return "";
          return `<tr><th scope="row">${label}</th>${holdingCell(ownReport)}${holdingCell(peerReport)}</tr>`;
        }).join("");
        const ownRoles = relationText(own.filter(relation => !scopes[relation.kind]));
        const peerRoles = relationText(holder.relations || []);
        const roles = ownRoles || peerRoles ? `<tr><th scope="row">控制关系</th><td>${ownRoles || "—"}</td><td>${peerRoles || "—"}</td></tr>` : "";
        return `<li><div class="shareholder-peer-holder-title"><strong>${escapeHTML(holder.name)}</strong><small>${escapeHTML(holder.type)}</small></div>
          <table class="shareholder-peer-compare" aria-label="${escapeHTML(holder.name)}的资料对照"><thead><tr>
          <th scope="col" aria-label="名单类别"></th>
          <th scope="col"><strong>${escapeHTML(data.name || data.code)}</strong></th>
          <th scope="col"><strong>${escapeHTML(peer.name)}</strong></th>
          </tr></thead><tbody>${reports}${roles}</tbody></table></li>`;
      }).join("")}</ul></div>`).join("")}
    ${rows.length > limit ? `<button type="button" class="shareholder-more" data-shareholder-more>继续显示 · 已展示 ${limit} / ${rows.length} 只</button>` : ""}
    ${message ? `<p class="shareholder-message">${message}</p>` : ""}`;
  let holders = "";
  if (tab === "holders" || tab === "float") {
    const scope = tab === "float" ? "float" : "total";
    const profile = data.profiles.find(p => p.scope === scope), names = data.own_holders?.[scope] || [];
    const empty = data.status === "error" ? "资料暂未获取成功，稍后自动重试" : profile ? "来源暂无可用资料" : "资料正在获取，请稍后再查看";
    const disclosed = names.filter(holder => holder.holding_ratio != null);
    const ratio = disclosed.reduce((sum, holder) => sum + holder.holding_ratio, 0);
    const shareCounts = names.filter(holder => holder.holding_shares != null);
    const totalShares = shareCounts.reduce((sum, holder) => sum + holder.holding_shares, 0);
    const sharesComplete = shareCounts.length === names.length;
    const shareSummary = `<div class="shareholder-own-summary shareholder-own-shares-summary"><div>
      <span>${sharesComplete ? "合计持股数" : "已披露持股数合计"}</span>
      <small>${sharesComplete ? `${names.length} 位股东` : `${shareCounts.length} / ${names.length} 位股东已披露`}</small></div>
      <strong>${shareCounts.length ? `${totalShares.toLocaleString("zh-CN")} 股` : "暂无数据"}</strong></div>`;
    const ratiosComplete = disclosed.length === names.length;
    const ratioSummary = `<div class="shareholder-own-summary"><div>
      <span>${ratiosComplete ? "合计持股占比" : "已披露比例合计"}</span>
      <small>${ratiosComplete ? `${names.length} 位股东` : `${disclosed.length} / ${names.length} 位股东已披露`} · ${ratioLabels[scope]}</small></div>
      <strong>${disclosed.length ? ratioText(ratio) : "暂无数据"}</strong></div>`;
    holders = `<section class="shareholder-own-list"><div class="shareholder-own-heading"><h4>${scope === "total" ? "十大股东" : "十大流通股东"}</h4>${profile?.report_date ? `<span>报告期 ${escapeHTML(profile.report_date)}</span>` : ""}</div>
      ${names.length ? `<div class="shareholder-own-totals">${shareSummary}${ratioSummary}</div>
      <div class="shareholder-own-columns"><span>股东</span><span>持股数（股）</span><span>${ratioLabels[scope]}</span></div>
      <ul>${names.map(holder => `<li><div class="shareholder-own-identity"><span>${escapeHTML(holder.name)}</span><small>${escapeHTML(holder.type)}</small></div>
        <strong class="shareholder-own-quantity">${holder.holding_shares == null ? "未披露" : holder.holding_shares.toLocaleString("zh-CN")}</strong>
        <strong class="shareholder-own-ratio${holder.holding_ratio >= 5 ? " shareholder-own-ratio-highlight" : ""}">${ratioText(holder.holding_ratio)}</strong></li>`).join("")}</ul>` : `<p class="shareholder-list-empty">${empty}</p>`}</section>`;
  }
  let subsidiaries = "";
  if (tab === "subsidiaries") {
    const profile = state.subsidiaryData;
    subsidiaries = `<div class="shareholder-subsidiaries"><div class="subsidiary-stock"><span>对应股票</span><strong>${escapeHTML(data.name || data.code)}</strong><small>${escapeHTML(data.code)}</small></div><div class="subsidiary-list-heading"><h4>控股子公司</h4>${profile ? `<span>${profile.rows.length} 家</span>` : ""}</div>${profile?.rows.length ? `<ul>${profile.rows.map(company => `<li><div><strong>${escapeHTML(company.name)}</strong><small>${escapeHTML(company.relation)}${company.holding_ratio ? ` · 持股 ${escapeHTML(company.holding_ratio)}` : ""}</small></div><span class="subsidiary-business">${escapeHTML(company.business || "业务暂未披露")}</span></li>`).join("")}</ul>` : `<p class="shareholder-list-empty">${!profile ? "正在读取子公司资料…" : profile.status === "error" ? "子公司资料暂未获取成功，请稍后重新打开查看。" : profile.status === "empty" ? "子公司资料尚未获取。" : "来源暂未披露控股子公司名单。"}</p>`}${profile?.fetched_at ? `<p class="subsidiary-source">${profile.status === "error" ? "更新失败，展示已有资料 · " : ""}${profile.disclosure_date ? `公告 ${escapeHTML(profile.disclosure_date)} · ` : ""}${escapeHTML(profile.fetched_at.slice(0, 16).replace("T", " "))} 获取 · <a href="${escapeHTML(profile.source_url)}" target="_blank" rel="noopener noreferrer">资料来源</a></p>` : ""}</div>`;
  }
  return `<div class="shareholder-heading"><div class="shareholder-title"><strong id="shareholder-stock-title">${escapeHTML(data.name || data.code || "股东信息")}</strong><button type="button" class="shareholder-info-button" data-shareholder-info aria-label="共同股东说明" aria-haspopup="dialog"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/></svg></button></div><span class="shareholder-meta">${dayLabel}</span></div>
    <section class="shareholder-market-values" data-shareholder-market-values aria-label="本股市值">${renderShareholderMarketValues(data.market_values)}</section>
    <section class="shareholder-controls" aria-label="本股控股关系"><div class="shareholder-control-columns">${["controller", "actual_controller"].map(kind => `<div><h4>${kinds[kind]}</h4>${controls.some(owner => owner.kind === kind) ? controls.filter(owner => owner.kind === kind).map(owner => `<p>${escapeHTML(owner.name)}</p>`).join("") : `<p class="shareholder-list-empty">${controlEmpty}</p>`}</div>`).join("")}</div>${controls.filter(owner => owner.kind === "parent_owner").map(owner => `<div class="shareholder-parent-owner"><h4>上层股东</h4><p>${escapeHTML(owner.name)}</p>${owner.via_name ? `<small>经 ${escapeHTML(owner.via_name)}</small>` : ""}</div>`).join("")}</section>
    <div class="shareholder-tabs" role="tablist" aria-label="股东信息">${[["common", "共同股东"], ["float", "十大流通股东"], ["holders", "十大股东"], ["subsidiaries", "子公司"]].map(([key, label]) => `<button type="button" role="tab" id="shareholder-tab-${key}" data-shareholder-tab="${key}" aria-selected="${tab === key}" aria-controls="shareholder-panel" tabindex="${tab === key ? 0 : -1}">${label}</button>`).join("")}</div>
    <div id="shareholder-panel" role="tabpanel" aria-labelledby="shareholder-tab-${tab}">${tab === "subsidiaries" ? subsidiaries : tab === "holders" || tab === "float" ? holders : common}</div>`;
}

async function switchShareholderTab(tab) {
  if (!state.shareholderData || state.shareholderTab === tab) return;
  state.shareholderTab = tab;
  state.shareholderPinned = true;
  const load = tab === "subsidiaries" && !state.subsidiaryData && !state.subsidiaryLoading;
  if (load) state.subsidiaryLoading = true;
  const tooltip = $("shareholder-tooltip");
  updateShareholderTooltip();
  tooltip.scrollTop = 0;
  tooltip.querySelector(`[data-shareholder-tab="${tab}"]`).focus({preventScroll: true});
  clearTimeout(state.shareholderTimer);
  tooltip.style.maxHeight = `${Math.min(460, window.innerHeight - tooltip.getBoundingClientRect().top - 12)}px`;
  if (load) {
    const generation = state.shareholderGeneration, code = state.shareholderData.code;
    let data;
    try {
      data = await request(`/api/stock-subsidiaries?${new URLSearchParams({code})}`, "subsidiaries");
    } catch {
      data = {status: "error", rows: []};
    }
    if (!data || generation !== state.shareholderGeneration) return;
    state.subsidiaryData = data;
    state.subsidiaryLoading = false;
    if (state.shareholderTab === "subsidiaries") {
      const focused = document.activeElement?.closest("[data-shareholder-tab]")?.dataset.shareholderTab;
      updateShareholderTooltip();
      if (focused) tooltip.querySelector(`[data-shareholder-tab="${focused}"]`).focus({preventScroll: true});
    }
  }
}

function openShareholderInfo() {
  const data = state.shareholderData;
  if (!data) return;
  clearTimeout(state.shareholderTimer);
  state.shareholderPinned = true;
  const profiles = data.profiles.filter(p => p.report_date);
  const owners = data.control_owners || [];
  const sources = [...new Set(owners.map(owner => owner.source_url))];
  $("shareholder-info-content").innerHTML = `<p>${escapeHTML(data.source)} · 已取得 ${data.coverage} / ${data.requested} 只股票${data.status === "updating" ? " · 正在更新" : data.status === "error" ? " · 更新失败，保留已有缓存" : ""}</p>${profiles.length ? `<p>本股资料获取于 ${escapeHTML(profiles.map(p => p.fetched_at).sort()[0].slice(0, 16).replace("T", " "))}</p>` : ""}${data.control_status ? `<p>控股资料 · 已取得 ${data.control_coverage} / ${data.requested} 只股票${data.control_status === "updating" ? " · 正在更新" : data.control_status === "error" ? " · 更新失败，保留已有缓存" : ""}${owners.length ? `<br>本股控股资料获取于 ${escapeHTML(owners.map(owner => owner.fetched_at).sort()[0].slice(0, 16).replace("T", " "))}` : ""}</p><p>控股股东、实际控制人来自东方财富公司资料；上层股东仅补充有公开文件依据的关系，目前包含华通集团由青岛市国资委全资持有的关系。资料获取时间不代表控制权变更时间，筹划中的转让不作为已完成关系。</p>${sources.length ? `<p class="shareholder-control-sources">${sources.map((url, i) => `<a href="${escapeHTML(url)}" target="_blank" rel="noopener noreferrer">${url.includes("chinamoney.org.cn") ? "华通集团股权来源（第 35 页）" : `公司资料来源${sources.length > 2 ? ` ${i + 1}` : ""}`}</a>`).join(" · ")}</p>` : ""}` : ""}<p>${escapeHTML(data.scope_note)}</p>`;
  $("shareholder-info-content").innerHTML += '<p>屏蔽选项按五组展示，股东明细保留具体类别。企业及其他包含企业股东、控股机构及尚未确认身份的其他主体；企业股东按披露的组织形式区分，AMC 按已核对的机构名单识别。中央汇金及香港结算组包含中央汇金投资、中央汇金资管、香港中央结算及中国国际金融香港资产管理有限公司-CICCFT3(R)账户，按完整名称识别。显示“部分”表示保留此前的分类选择，勾选后整组屏蔽，取消后整组显示。</p>';
  $("shareholder-info-content").innerHTML += '<p>总市值和流通市值取东方财富的所选交易日行情。自由流通市值用该行情股价乘以通达信自由流通股本，股本日期单独标注。实际流通市值＝流通市值 ×（1－十大流通股东占流通股本比例合计），按本地最新披露名单估算，标明股东报告期，不代表历史当日实时持仓；缺少完整的十位股东比例、行情或股东报告期晚于行情日时暂缺。持股数按两份名单各自报告期的披露值合计，部分缺失时标注已披露人数。</p>';
  $("shareholder-info-dialog").showModal();
}

function positionShareholderTooltip(button) {
  const tooltip = $("shareholder-tooltip"), anchor = button.getBoundingClientRect();
  const below = window.innerHeight - anchor.bottom - 20, above = anchor.top - 20;
  tooltip.style.maxHeight = `${Math.min(460, Math.max(80, above, below))}px`;
  const bounds = tooltip.getBoundingClientRect();
  tooltip.style.left = `${Math.max(12, Math.min(anchor.left, window.innerWidth - bounds.width - 12))}px`;
  const top = below >= bounds.height ? anchor.bottom + 6 : anchor.top - bounds.height - 6;
  tooltip.style.top = `${Math.max(12, Math.min(top, window.innerHeight - bounds.height - 12))}px`;
}

function shareholderQueryDate(button) {
  return button.dataset.shareholderDate || $("trade-date").value;
}

async function loadShareholderMarketValues(data, button, day) {
  let values;
  try {
    values = await request(`/api/stock-market-values?${new URLSearchParams({code: data.code, date: data.date})}`, "stock-market-values");
  } catch {
    values = null;
  }
  if (state.shareholderData !== data || day !== shareholderQueryDate(button)) return;
  data.market_values = values || {};
  $("shareholder-tooltip").querySelector("[data-shareholder-market-values]").innerHTML = renderShareholderMarketValues(data.market_values);
}

async function showShareholderTooltip(button, pin = false) {
  clearTimeout(state.shareholderTimer);
  const code = button.dataset.shareholderCode, day = shareholderQueryDate(button);
  if (!/^[0-9]{6}$/.test(code || "") || (state.shareholderPinned && !pin)) return;
  if (state.shareholderAnchor === button) {
    if (pin) state.shareholderPinned = true;
    return;
  }
  hideShareholderTooltip();
  const generation = state.shareholderGeneration, tooltip = $("shareholder-tooltip");
  state.shareholderAnchor = button;
  state.shareholderPinned = pin;
  button.setAttribute("aria-controls", "shareholder-tooltip");
  button.setAttribute("aria-expanded", "true");
  tooltip.innerHTML = '<p class="shareholder-message">正在读取股东关联…</p>';
  tooltip.scrollTop = 0;
  tooltip.hidden = false;
  positionShareholderTooltip(button);
  try {
    const data = await request(`/api/stock-shareholders?${new URLSearchParams({code, date: day})}`, "shareholders");
    if (!data || day !== shareholderQueryDate(button) || generation !== state.shareholderGeneration || state.shareholderAnchor !== button || !button.isConnected) return;
    state.shareholderData = data;
    state.shareholderLimit = 50;
    updateShareholderTooltip();
    positionShareholderTooltip(button);
    void loadShareholderMarketValues(data, button, day);
  } catch {
    if (generation !== state.shareholderGeneration || state.shareholderAnchor !== button || !button.isConnected) return;
    tooltip.innerHTML = '<p class="shareholder-message">股东关联暂时无法读取，请移开后重新查看。</p>';
    positionShareholderTooltip(button);
  }
}

function toggleShareholderTooltip(button) {
  if (state.shareholderAnchor === button && state.shareholderPinned) {
    hideShareholderTooltip();
    return;
  }
  return showShareholderTooltip(button, true);
}

function hideStockNoteTooltip() {
  clearTimeout(state.noteTooltipTimer);
  state.noteTooltipGeneration = (state.noteTooltipGeneration || 0) + 1;
  state.requests?.["stock-note-tooltip"]?.abort();
  state.noteTooltipAnchor?.removeAttribute("aria-describedby");
  state.noteTooltipAnchor = null;
  $("stock-note-tooltip").hidden = true;
}

function scheduleStockNoteTooltipHide() {
  clearTimeout(state.noteTooltipTimer);
  state.noteTooltipTimer = setTimeout(hideStockNoteTooltip, 150);
}

function renderStockNoteTooltip(entries) {
  return '<div role="list">' + entries.map(entry => {
    const day = entry.note_date ?? String(entry.occurred_at || "").slice(0, 10);
    return `<div class="stock-note-tooltip-entry" role="listitem">${day ? `<time datetime="${escapeHTML(day)}">${escapeHTML(day)}</time>` : ""}<div class="stock-note-tooltip-content">${escapeHTML(entry.content || "（空备注）")}</div></div>`;
  }).join("") + '</div>';
}

async function openStockNoteReader(code) {
  hideStockNoteTooltip();
  const title = $("stock-note-reader-title"), body = $("stock-note-reader-body");
  title.textContent = `${code} · 备注`;
  body.textContent = "正在读取全部备注…";
  $("stock-note-reader").showModal();
  body.scrollTop = 0;
  try {
    const data = await request(`/api/stock-note?${new URLSearchParams({code})}`, "stock-note-reader");
    if (!data) return;
    title.textContent = `${data.name} · ${data.entries.length} 条备注`;
    body.innerHTML = data.entries.length ? renderStockNoteTooltip(data.entries) : "暂无备注";
  } catch {
    body.textContent = "暂时无法读取备注，请关闭后重试。";
  }
}

function positionStockNoteTooltip(button) {
  const tooltip = $("stock-note-tooltip");
  const anchor = button.getBoundingClientRect();
  const below = window.innerHeight - anchor.bottom - 20, above = anchor.top - 20;
  tooltip.style.maxHeight = `${Math.min(360, Math.max(80, above, below))}px`;
  const bounds = tooltip.getBoundingClientRect();
  tooltip.style.left = `${Math.max(12, Math.min(anchor.left, window.innerWidth - bounds.width - 12))}px`;
  const top = below >= bounds.height ? anchor.bottom + 8 : anchor.top - bounds.height - 8;
  tooltip.style.top = `${Math.max(12, Math.min(top, window.innerHeight - bounds.height - 12))}px`;
}

async function showStockNoteTooltip(button) {
  clearTimeout(state.noteTooltipTimer);
  const code = button.dataset?.notePreviewCode || button.dataset?.editStockNote;
  if (!/^[0-9]{6}$/.test(code || "") || state.noteTooltipAnchor === button) return;
  hideStockNoteTooltip();
  const generation = state.noteTooltipGeneration;
  const tooltip = $("stock-note-tooltip");
  state.noteTooltipAnchor = button;
  button.setAttribute("aria-describedby", "stock-note-tooltip");
  tooltip.innerHTML = '<p class="stock-note-tooltip-message">正在读取全部备注…</p>';
  tooltip.scrollTop = 0;
  tooltip.hidden = !button.classList.contains("has-note");
  if (!tooltip.hidden) positionStockNoteTooltip(button);
  try {
    const data = await request(`/api/stock-note?${new URLSearchParams({code})}`, "stock-note-tooltip");
    if (!data || state.noteTooltipGeneration !== generation || state.noteTooltipAnchor !== button || button.isConnected === false) return;
    if (!data.entries?.length) { hideStockNoteTooltip(); return; }
    tooltip.innerHTML = renderStockNoteTooltip(data.entries);
    tooltip.hidden = false;
    positionStockNoteTooltip(button);
  } catch {
    if (state.noteTooltipGeneration !== generation || state.noteTooltipAnchor !== button || button.isConnected === false) return;
    tooltip.innerHTML = '<p class="stock-note-tooltip-message">历史备注暂时无法读取，请点击备注后重试。</p>';
    tooltip.hidden = false;
    positionStockNoteTooltip(button);
  }
}

function openStockEditor(code, focusNotes = false) {
  const dialog = $("tag-dialog");
  if (dialog.open) return;
  $("tag-dialog-title").textContent = canEditTags() || canEditNotes() || canEditBlacklist() ? "编辑股票资料" : "查看股票资料";
  $("tag-stock-label").textContent = code;
  const tags = loadEditorTags(code);
  const notes = loadEditorNotes(code, focusNotes);
  dialog.showModal();
  if (state.noteEditorData) {
    resizeStockNoteContents();
    if (focusNotes && canEditNotes()) $("stock-note-content").focus();
  }
  $("stock-editor-body").scrollTop = 0;
  return Promise.all([tags, notes]);
}

async function loadEditorNotes(code, focusNotes = false) {
  if (state.noteSaving || state.stockEditorFinishing) return;
  if (state.noteConflict && !window.confirm("重新读取会放弃尚未保存的备注。已复制要保留的内容，确认重新读取吗？")) return;
  state.noteConflict = null;
  clearTimeout(state.noteAutosaveTimer);
  hideStockNoteTooltip();
  const generation = (state.noteGeneration || 0) + 1;
  state.noteGeneration = generation;
  state.noteEditingCode = code;
  state.noteEditorData = null;
  state.noteDrafts = new Map();
  state.noteUndoId = null;
  state.noteComposing = false;
  $("stock-note-content").value = "";
  $("stock-note-time").value = "";
  $("stock-note-history").innerHTML = "";
  $("stock-note-feedback").textContent = "正在读取备注…";
  $("stock-note-error").hidden = true;
  $("retry-stock-note").hidden = true;
  updateStockNoteControls();
  const isCurrent = () => state.noteGeneration === generation && $("tag-dialog").open;
  const display = data => {
    state.noteEditorData = data;
    $("tag-stock-label").textContent = `${data.name} · ${data.code}`;
    renderStockNoteHistory();
    $("stock-note-feedback").textContent = canEditNotes() ? "" : "当前为只读模式。";
    updateStockNoteControls();
    updateTagEditorControls();
  };
  let cached;
  try {
    const options = {
      reuse: true,
      onCached: $("tag-dialog").open ? null : snapshot => { cached = snapshot; display(snapshot); },
      onReadRetry: attempt => {
        if (!cached && isCurrent()) $("stock-note-feedback").textContent = `正在自动重试读取备注（${attempt}/2）…`;
      },
    };
    const data = await request(`/api/stock-note?${new URLSearchParams({code})}`, "stock-note", options);
    if (!data || !isCurrent()) return;
    // A recheck can finish after typing, autosave or a delete. Keep the
    // revision the user actually edited and let the normal save check it.
    if (cached && (state.noteEditorData !== cached || data.revision === cached.revision ||
        state.noteConflict || state.noteSaving || state.noteComposing || state.stockEditorFinishing ||
        state.noteDrafts.size || $("stock-note-content").value || $("stock-note-time").value ||
        document.activeElement?.closest("[data-note-id]"))) return;
    display(data);
    if (!cached && focusNotes && canEditNotes()) $("stock-note-content").focus();
  } catch (error) {
    if (!isCurrent()) return;
    if (cached) {
      if (state.noteEditorData === cached && !state.noteSaving && !state.noteConflict && $("stock-note-error").hidden) {
        $("stock-note-feedback").textContent = "暂时无法核对最新备注，当前显示上次读取的内容。";
      }
      return;
    }
    $("stock-note-feedback").textContent = "";
    $("stock-note-error").textContent = `备注读取失败。${error.message}`;
    $("stock-note-error").hidden = false;
    $("retry-stock-note").hidden = false;
  }
}

function closeStockEditor() {
  if (state.noteSaving || state.tagBlacklistSaving) return;
  clearTimeout(state.noteAutosaveTimer);
  state.noteGeneration = (state.noteGeneration || 0) + 1;
  state.requests["stock-note"]?.abort();
  state.noteEditorData = null;
  state.noteConflict = null;
  state.noteDrafts = new Map();
  state.noteUndoId = null;
  state.tagEditingCode = null;
  state.tagEditorData = null;
  state.requests.tags?.abort();
  state.requests["tag-editor-catalog"]?.abort();
  hideTagSuggestions();
  $("tag-dialog").close();
}

function updateStockProfileRows(code, changes) {
  const rows = [...(state.dateData?.rows || []), ...(state.dateData?.suspended_rows || []),
    ...(state.dateDown?.data?.rows || []), ...(state.dateBroken?.data?.rows || []), ...dateLeaderRows(),
    ...(state.intradayData?.rows || []), ...(state.sevenData?.rows || []), state.minuteComparisons?.get(code)?.data?.stock,
    state.minuteMatchDetails?.get(code)?.stock, state.minuteTimelineData?.pool?.find(row => row.code === code),
    state.stockData?.stock, state.selectedStock, state.stockPreview?.row];
  for (const row of rows) {
    if (row?.code === code) Object.assign(row, changes);
  }
  if (typeof intradayComparisonUI !== "undefined") intradayComparisonUI.updateStockProfile(code, changes);
}

function applyStockNoteEditorUpdate(data, entryId, keepInputs = false) {
  const history = $("stock-note-history");
  const scrollTop = state.stockEditorFinishing ? 0 : history.scrollTop;
  const noteCount = data.entries.length;
  updateStockProfileRows(data.code, {note: data.content, note_count: noteCount});
  document.querySelectorAll(`[data-note-code="${data.code}"]`).forEach(element => {
    element.innerHTML = renderStockNote({code: data.code, name: data.name, note: data.content, note_count: noteCount},
      element.dataset?.notePlaceholder, element.dataset?.notePreview !== undefined);
  });
  if (state.stockPreview?.code === data.code) {
    state.stockPreview.noteEntries = data.entries;
    paintPreviewProfile(state.stockPreview);
  }
  state.noteEditorData = data;
  if (keepInputs) captureStockNoteDrafts();
  else { state.noteDrafts.delete(entryId); renderStockNoteHistory(); }
  if (!state.stockEditorFinishing) history.scrollTop = entryId === null ? 0 : scrollTop;
}

function scheduleStockNoteAutosave(event) {
  clearTimeout(state.noteAutosaveTimer);
  if (state.noteConflict) return;
  updateStockNoteControls();
  if (!canEditNotes() || !state.noteEditorData || !$("tag-dialog").open || state.stockEditorFinishing || state.noteComposing || event?.isComposing || !state.noteDrafts.size) return;
  $("stock-note-feedback").textContent = "有修改待保存…";
  state.noteAutosaveTimer = setTimeout(flushStockNoteDrafts, 500);
}

function flushStockNoteDrafts() {
  clearTimeout(state.noteAutosaveTimer);
  if (state.noteFlushPromise) return state.noteFlushPromise;
  const generation = state.noteGeneration;
  const run = async () => {
    if (state.noteSaving && !(await state.noteWritePromise)) return false;
    if (!canEditNotes() || !state.noteEditorData || !$("tag-dialog").open || state.noteComposing || generation !== state.noteGeneration) return false;
    if (!state.stockEditorFinishing) captureStockNoteDrafts();
    while (state.noteDrafts.size) {
      const id = state.noteDrafts.keys().next().value;
      if (!(await saveStockNoteEditor({preventDefault() {}}, id, true))) return false;
      if (generation !== state.noteGeneration || !$("tag-dialog").open || state.noteComposing) return false;
    }
    return true;
  };
  const promise = run();
  state.noteFlushPromise = promise;
  promise.finally(() => { if (state.noteFlushPromise === promise) state.noteFlushPromise = null; });
  return promise;
}

async function finishStockEditor(saveTags = false) {
  if (state.stockEditorFinishing || state.tagBlacklistSaving || state.noteComposing) return;
  if (state.noteConflict) {
    if (saveTags || !window.confirm("关闭将放弃尚未保存的修改。确认关闭吗？")) return;
    const reload = state.noteConflict === "archive";
    closeStockEditor();
    if (reload) location.reload();
    return;
  }
  const tags = saveTags && canEditTags() && state.tagEditorData;
  if (tags) {
    if ($("tag-new").value.trim() && !addTagDraft()) return;
    if (!$("tag-editor-form").reportValidity()) return;
  }
  const tagsChanged = tags && (state.tagDraft.length !== tags.tags.length || state.tagDraft.some((tag, index) => tag !== tags.tags[index]));
  const provinceChanged = tags?.province_overrides !== undefined && JSON.stringify(state.stockProvinceDraft) !== JSON.stringify(tags.province_overrides);
  const notes = canEditNotes() && state.noteEditorData;
  if (notes) {
    captureStockNoteDrafts();
    for (const id of [...state.noteDrafts.keys(), ...($("stock-note-content").value.trim() ? [null] : [])]) {
      const fields = stockNoteFields(id);
      if (!fields.time.reportValidity() || !fields.content.reportValidity()) return;
    }
  }
  const pendingNotes = notes && (state.noteSaving || state.noteFlushPromise || state.noteDrafts.size || $("stock-note-content").value.trim());
  if (!pendingNotes && !tagsChanged && !provinceChanged) return closeStockEditor();
  state.stockEditorFinishing = true;
  updateTagEditorControls();
  updateStockNoteControls({resize: false});
  try {
    if (pendingNotes) {
      if (!(await flushStockNoteDrafts())) return;
      if ($("stock-note-content").value.trim() && !(await saveStockNoteEditor({preventDefault() {}}, null))) return;
    }
    if (tagsChanged || provinceChanged) await saveTagEditor({tagsChanged, provinceOverrides: provinceChanged ? state.stockProvinceDraft : undefined});
    else closeStockEditor();
  } finally {
    state.stockEditorFinishing = false;
    if ($("tag-dialog").open) {
      updateTagEditorControls();
      updateStockNoteControls();
    }
  }
}

function saveStockNoteEditor(event, entryId = null, autosave = false) {
  if (state.noteSaving || state.noteConflict) { event.preventDefault(); return Promise.resolve(false); }
  clearTimeout(state.noteAutosaveTimer);
  return state.noteWritePromise = persistStockNoteEditor(event, entryId, autosave);
}

function writeStockNoteEditor(payload) {
  return request("/api/stock-note", "stock-note-save", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({code: state.noteEditorData.code, revision: state.noteEditorData.revision, ...payload})});
}

function showStockNoteWriteError(error) {
  const conflict = error.status === 409;
  if (conflict) {
    clearTimeout(state.noteAutosaveTimer);
    state.noteConflict = error.storageChanged ? "archive" : "revision";
    $("retry-stock-note").hidden = error.storageChanged;
    updateTagEditorControls();
  }
  $("stock-note-feedback").textContent = conflict ? "输入内容已保留。请先复制要保留的修改。" : "未能保存，输入内容已保留。可点击底部保存重试。";
  $("stock-note-error").textContent = error.message;
  $("stock-note-error").hidden = false;
}

function reloadChangedArchive() {
  if (!$("tag-dialog").open) return location.reload();
  showStockNoteWriteError({status: 409, storageChanged: true, message: "数据目录已切换。关闭编辑窗口后将刷新页面。"});
  updateStockNoteControls();
}

async function persistStockNoteEditor(event, entryId, autosave) {
  event.preventDefault();
  if (!canEditNotes() || !state.noteEditorData || !$("tag-dialog").open) return false;
  const fields = stockNoteFields(entryId);
  if (!fields || !fields.time.reportValidity() || !fields.content.reportValidity()) return false;
  if (entryId === null && !fields.content.value.trim()) return false;
  // The footer already validated and locked all inputs before flushing them.
  if (!state.stockEditorFinishing) captureStockNoteDrafts();
  if (entryId !== null && !state.noteDrafts.has(entryId)) return true;
  const content = fields.content.value, note_date = fields.time.value;
  state.noteSaving = true;
  state.noteAutoSaving = autosave;
  $("stock-note-error").hidden = true;
  $("stock-note-feedback").textContent = "正在保存…";
  if (!state.stockEditorFinishing) updateStockNoteControls({resize: false});
  try {
    const data = await writeStockNoteEditor({entry_id: entryId, content, note_date, new_entry: entryId === null});
    if (!data) throw new Error("备注未确认保存，请重试。");
    applyStockNoteEditorUpdate(data, entryId, entryId !== null);
    if (entryId === null) {
      $("stock-note-content").value = "";
      $("stock-note-time").value = "";
    }
    $("stock-note-feedback").textContent = entryId === null ? "已添加备注，可继续输入。" : "该条备注已保存。";
    return true;
  } catch (error) {
    showStockNoteWriteError(error);
    return false;
  } finally {
    state.noteSaving = false;
    state.noteAutoSaving = false;
    if (!state.stockEditorFinishing) updateStockNoteControls();
    if (!autosave && !state.stockEditorFinishing && $("stock-note-error").hidden) stockNoteFields(entryId)?.content.focus();
    if (!autosave && $("stock-note-error").hidden && state.noteDrafts.size) scheduleStockNoteAutosave();
  }
}

function changeStockNoteEntryEditor(event, entryId, action) {
  if (state.noteSaving || state.stockEditorFinishing || state.noteConflict) { event.preventDefault(); return Promise.resolve(false); }
  clearTimeout(state.noteAutosaveTimer);
  return state.noteWritePromise = persistStockNoteEntryChange(event, entryId, action);
}

async function persistStockNoteEntryChange(event, entryId, action) {
  event.preventDefault();
  if (!canEditNotes() || !state.noteEditorData || state.noteSaving) return;
  captureStockNoteDrafts();
  state.noteSaving = true;
  $("stock-note-error").hidden = true;
  updateStockNoteControls();
  try {
    const data = await writeStockNoteEditor({entry_id: entryId, action});
    if (!data) throw new Error("备注操作未确认完成，请重试。");
    applyStockNoteEditorUpdate(data, entryId);
    state.noteUndoId = action === "delete" ? entryId : null;
    $("stock-note-feedback").textContent = action === "delete" ? "已删除该条备注，可撤销删除。" : "已恢复该条备注。";
    return true;
  } catch (error) {
    showStockNoteWriteError(error);
    return false;
  } finally {
    state.noteSaving = false;
    updateStockNoteControls();
    if ($("stock-note-error").hidden && state.noteDrafts.size) scheduleStockNoteAutosave();
  }
}

function stockNoteKeydown(event) {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229 || !event.target.matches("textarea")) return;
  const row = event.target.closest("[data-note-id]");
  return saveStockNoteEditor(event, row ? Number(row.dataset.noteId) : null);
}

function renderTable(rows, mode) {
  const dateMode = mode === "date";
  const heads = dateMode ? ["股票", "连板", "行业"] : ["交易日期", "当日高度"];
  const rowHTML = rows.map((row) => {
    const boards = Number(row.boards) || 0;
    const badge = `<span class="board-badge ${boards >= 5 ? "high" : boards <= 1 ? "first" : ""}">${boards ? `${boards} 板` : "—"}</span>`;
    return dateMode
      ? `<tr><td><button class="stock-name-button" data-stock-code="${escapeHTML(row.code)}" data-stock-name="${escapeHTML(row.name)}">${escapeHTML(textValue(row.name))}</button><div class="row-stock-code">${escapeHTML(textValue(row.code))}</div></td><td>${badge}</td><td><span class="industry-text">${escapeHTML(textValue(row.industry))}</span></td></tr>`
      : `<tr><td><button class="stock-name-button" data-history-date="${escapeHTML(row.date)}">${escapeHTML(dateLabel(row.date))}</button></td><td>${badge}</td></tr>`;
  }).join("");
  return `<table class="${dateMode ? "date-table" : "stock-table"}"><caption class="sr-only">${dateMode ? "当日涨停股票明细" : "个股逐日涨停记录"}</caption><thead><tr>${heads.map((head) => `<th scope="col">${head}</th>`).join("")}</tr></thead><tbody>${rowHTML}</tbody></table>`;
}

function hideSuggestions() { $("stock-suggestions").hidden = true; $("stock-search").setAttribute("aria-expanded", "false"); $("stock-search").removeAttribute("aria-activedescendant"); state.suggestionIndex = -1; }
function showSuggestions(rows, query) {
  state.suggestions = rows;
  state.suggestionsQuery = query;
  state.suggestionIndex = -1;
  $("stock-suggestions").innerHTML = rows.length ? rows.slice(0, 15).map((stock, index) => `<li role="presentation"><button type="button" role="option" aria-selected="false" id="suggestion-${index}" data-suggestion="${index}"><span class="suggestion-code">${escapeHTML(stock.code)}</span><span>${escapeHTML(stock.name)}</span></button>${renderShareholderIcon(stock)}<span class="suggestion-market">${escapeHTML(marketValue(stock.market))}</span></li>`).join("") : '<li role="presentation" class="suggestion-message">未找到已收录的股票，请尝试名称、代码或首字母。</li>';
  $("stock-suggestions").hidden = false;
  $("stock-search").setAttribute("aria-expanded", "true");
}
async function searchStocks() {
  const query = $("stock-search").value.trim();
  const current = () => (state.tab === "date" || state.tab === "stock") && !state.selectedStock && $("stock-search").value.trim() === query;
  if (!current()) return;
  if (!query) { hideSuggestions(); return; }
  try {
    const data = await request(`/api/stocks?${new URLSearchParams({ q: query })}`, "search");
    if (!data || !current()) return;
    showSuggestions(data.rows || [], query);
  } catch {
    if (!current()) return;
    $("stock-suggestions").innerHTML = '<li role="presentation" class="suggestion-message">暂时无法检索股票，仍可输入完整代码查询。</li>';
    $("stock-suggestions").hidden = false;
    $("stock-search").setAttribute("aria-expanded", "true");
  }
}
function chooseStock(stock, query = true) {
  if (query) {
    state.requests.search?.abort();
    state.requests["stock-resolve"]?.abort();
    hideSuggestions();
    return openStockPreview(stock);
  }
  state.selectedStock = { code: String(stock.code), name: stock.name || "", market: stock.market || "" };
  state.requests.search?.abort();
  state.requests["stock-resolve"]?.abort();
  $("stock-search").value = stock.name ? `${stock.name} ${stock.code}` : stock.code;
  hideSuggestions();
  setView("stock");
}
async function loadStock({remember = true, quiet = false, preview = false} = {}) {
  let stock = state.selectedStock;
  if (!stock) {
    const raw = $("stock-search").value.trim();
    if (/^\d{6}$/.test(raw)) stock = { code: raw, name: "" };
    else if (raw) {
      try {
        let rows = state.suggestionsQuery === raw ? state.suggestions : null;
        if (!rows) {
          const data = await request(`/api/stocks?${new URLSearchParams({ q: raw })}`, "stock-resolve");
          if (!data || $("stock-search").value.trim() !== raw) return;
          rows = data.rows || [];
        }
        const initials = raw.replace(/\s+/g, "").toUpperCase();
        const exact = rows.filter(item => item.name === raw || item.initials === initials);
        stock = exact.length === 1 ? exact[0] : rows.length === 1 ? rows[0] : null;
        if (!stock) showSuggestions(rows, raw);
      } catch (error) { showError(error, loadStock); return; }
    }
  }
  if (!stock) { $("stock-search").setCustomValidity("请输入股票名称、代码或首字母；多个结果时请选择对应股票。"); $("stock-search").reportValidity(); return; }
  $("stock-search").setCustomValidity("");
  if (preview) { hideSuggestions(); return openStockPreview(stock); }
  const keepVisible = state.stockRenderKey === stockRelationKey(stock.code);
  state.selectedStock = stock;
  const generation = (state.stockGeneration || 0) + 1;
  state.stockGeneration = generation;
  hideSuggestions();
  clearError();
  setView("stock", false);
  loadShareholderAlerts();
  $("stock-results").hidden = false;
  $("stock-code-label").textContent = stock.code;
  if (!quiet && !keepVisible) {
    $("stock-name-label").textContent = stock.name || "查询中";
    renderStockProfile(stock, true);
  }
  if (!keepVisible) {
    state.stockRenderKey = null;
    state.requests.relations?.abort();
    state.relationsRequest = (state.relationsRequest || 0) + 1;
    state.relationsLoading = false;
    state.requests.comparison?.abort();
    state.comparisonCache = new Map();
    state.comparisonLoading = "";
    state.relationships = null;
    state.relationPeers = [];
  }
  if (!quiet && !keepVisible) {
    $("stock-cycles").innerHTML = '<div class="empty-inline">正在整理连板周期…</div>';
    $("stock-chart").innerHTML = '<div class="empty-inline">正在读取高度轨迹…</div>';
  }
  if (state.stockData?.stock?.code !== stock.code) {
    state.relationPeerCode = "";
    state.relationQuery = "";
  }
  if (!keepVisible) $("stock-relations").setAttribute("aria-busy", "true");
  if (!quiet && !keepVisible) {
    $("relations-range").textContent = "正在整理同期竞争和同日涨停记录…";
    $("competition-results").innerHTML = loadingHTML();
    setStats("stock-stats");
  }

  $("stock-query-button").disabled = true;
  updateURL();
  try {
    const params = new URLSearchParams({ code: stock.code });
    const data = await request(`/api/stock?${params}`, "stock", {reuse: true});
    if (!data || state.stockGeneration !== generation || state.tab !== "stock") return;
    if (!keepVisible || data !== state.stockData) {
      state.stockData = data;
      renderStock(data);
      state.stockRenderKey = stockRelationKey(stock.code);
    } else if (state.relationExcludeLatest && !state.relationships && !state.relationsLoading) loadRelationHistory();
    else loadPeerComparison();
    if (remember && data.rows?.length && data.stock?.name !== "尚未收录") rememberStock(data.stock);
  } catch (error) {
    if (state.stockGeneration !== generation || state.tab !== "stock") return;
    showError(error, loadStock);
    if (quiet || keepVisible) return;
    $("stock-cycles").innerHTML = "";
    $("stock-chart").innerHTML = '<div class="empty-inline">查询失败，暂无轨迹数据</div>';
    $("relations-range").textContent = "关联记录暂时无法读取";
    $("competition-results").innerHTML = emptyHTML("未能加载竞争记录", "请重新加载个股历史。");
    $("stock-name-label").textContent = stock.name || stock.code;
  } finally { if (state.stockGeneration === generation) { $("stock-relations").setAttribute("aria-busy", String(!!state.relationsLoading)); $("stock-query-button").disabled = false; } }
}

function stockRelationKey(code) {
  return `${code}|${state.relationExcludeST}|${state.relationExcludeGEM}|${state.relationExcludeBSE}|${state.relationExcludeLatest}`;
}

function renderStockProfile(stock, loading = false) {
  renderStockHeaderNote(stock, loading);
  $("stock-shareholder-icon").innerHTML = renderShareholderIcon(stock);
  $("stock-initials-label").textContent = loading ? "…" : nameInitials(stock) || "—";
  $("stock-blacklist-label").hidden = loading || stock.blacklisted !== true;
  $("stock-province-label").textContent = loading ? "…" : regionLabel(stock);
  const tags = stockTags(stock);
  $("stock-industry-tags").innerHTML = loading ? '<span class="stock-tag-empty">正在读取标签…</span>'
    : tags.map(tag => `<span class="stock-tag">${escapeHTML(tag)}</span>`).join("") || '<span class="stock-tag-empty">暂无标签</span>';
  $("edit-stock-profile-tags").hidden = !canEditTags();
  $("edit-stock-profile-tags").disabled = !canEditTags() || loading || stock.name === "尚未收录";
  $("edit-stock-profile-tags").setAttribute("aria-label", `编辑${stock.name || stock.code}行业标签`);
}

function renderStock(data) {
  const rows = data.rows || [];
  const stock = data.stock || state.selectedStock;
  state.selectedStock = stock;
  $("stock-code-label").textContent = textValue(stock.code);
  $("stock-name-label").textContent = textValue(stock.name);
  renderStockProfile(stock);
  $("stock-search").value = `${stock.name || ""} ${stock.code}`.trim();
  setStats("stock-stats", data.stats || {});
  if (state.relationExcludeLatest) loadRelationHistory();
  else renderRelationships(data.relationships);

  $("stock-chart").innerHTML = rows.length ? renderChart(rows) : '<div class="empty-inline">暂无已收录的涨停轨迹</div>';
  $("cycle-competition-scope").textContent = data.relationships?.competition?.scope_note || "";
  $("stock-cycles").innerHTML = renderStockCycles(data);
  if (data.cycle_verification_pending) {
    clearTimeout(state.metaPoll); state.metaPoll = setTimeout(refreshMeta, 3000);
  }
  updateURL();
}

function relationStockButton(row) {
  return `<button type="button" class="stock-name-button relation-stock-name" data-relation-code="${escapeHTML(row.code)}" data-relation-name="${escapeHTML(row.name)}" title="查看${escapeHTML(row.name)}的股票详情">${escapeHTML(row.name)}</button>`;
}

function relationDateButton(day, label = dateLabel(day)) {
  return `<button type="button" class="relation-date" data-relation-date="${escapeHTML(day)}">${escapeHTML(label)}</button>`;
}

function renderRelationships(data, {background = false} = {}) {
  if (background && state.comparisonCache) {
    for (const peerCode of state.comparisonCache.keys()) {
      if (peerCode !== state.relationPeerCode) state.comparisonCache.delete(peerCode);
    }
  }
  state.relationships = data || null;
  state.relationPeers = mergeRelationPeers(data, state.selectedStock?.code);
  $("relations-range").textContent = data ? `${state.relationExcludeLatest ? "历史数据" : "全部数据"} · ${data.range_end < data.range_start ? "暂无可用历史交易日" : `${dateLabel(data.range_start)} — ${dateLabel(data.range_end)}`} · 本票 ${numberValue(data.target_limit_days)} 个涨停日${state.relationExcludeLatest ? ` · 已剔除 ${dateLabel(state.meta?.latest_date)}` : ""}` : "暂无关联记录";
  renderCompetition({background});
}

async function loadRelationHistory({background = false} = {}) {
  const code = state.selectedStock?.code;
  if (!code || state.tab !== "stock") return;
  const generation = (state.relationsRequest || 0) + 1;
  state.relationsRequest = generation;
  state.requests.relations?.abort();
  if (!background) {
    state.requests.comparison?.abort();
    state.comparisonCache = new Map();
    state.comparisonLoading = "";
  }
  state.relationsLoading = false;
  clearError();
  if (!state.relationExcludeLatest) {
    renderRelationships(state.stockData?.relationships);
    $("stock-relations").setAttribute("aria-busy", "false");
    return;
  }
  state.relationsLoading = true;
  $("stock-relations").setAttribute("aria-busy", "true");
  if (!background) {
    state.relationships = null;
    state.relationPeers = [];
    $("relations-range").textContent = "正在剔除最新交易日并重新统计历史关联…";
    $("competition-results").innerHTML = loadingHTML();
  }
  try {
    const data = await request(`/api/stock?${new URLSearchParams({code, exclude_latest: "1"})}`, "relations", {reuse: true});
    if (!data || state.relationsRequest !== generation || state.selectedStock?.code !== code || state.tab !== "stock" || !state.relationExcludeLatest) return;
    renderRelationships(data.relationships, {background});
  } catch (error) {
    if (state.relationsRequest !== generation || state.selectedStock?.code !== code || state.tab !== "stock") return;
    if (background) {
      showError(error, () => loadRelationHistory({background: true}));
      return;
    }
    $("relations-range").textContent = "历史关联暂时无法读取";
    $("competition-results").innerHTML = emptyHTML("未能加载历史关联", "请重新加载后查看。");
    showError(error, loadRelationHistory);
  } finally {
    if (state.relationsRequest === generation && state.selectedStock?.code === code && state.tab === "stock") {
      state.relationsLoading = false;
      $("stock-relations").setAttribute("aria-busy", "false");
    }
  }
}

function verificationBadge(label = "待行情核实") {
  return `<span class="verification-label" title="按涨停池比较：目前只确认一方晋级、另一方未入池；未入池不等于未涨停，仍需用完整行情核实。">${escapeHTML(label)}</span>`;
}

function renderRoundPeer(peer) {
  const tags = stockTags(peer);
  const location = regionLabel(peer);
  const tagTitle = "当前股票标签";
  const active = latestLimitUp(peer);
  const badge = active && peer.blacklisted ? renderStockBlacklistBadge() : "";
  return `<button type="button" class="round-peer${active ? " latest-limit-up" : ""}${peer.blacklisted ? " blacklisted-stock" : ""}${peer.is_target ? " round-target" : ""}" data-promotion="${escapeHTML(peer.promotion_status || "")}" data-relation-code="${escapeHTML(peer.code)}" data-relation-name="${escapeHTML(peer.name)}"><span class="round-peer-heading"><strong>${escapeHTML(peer.name)}</strong><small>${escapeHTML(peer.code)}</small>${peer.is_target ? '<span class="round-target-label">本票</span>' : ""}${badge}</span><span class="round-peer-profile"><span class="round-peer-location">${escapeHTML(location)}</span>${tags.length ? tags.map(tag => `<span class="round-peer-industry" title="${escapeHTML(tagTitle)}">${escapeHTML(tag)}</span>`).join("") : `<span class="round-peer-industry empty">${peer.tags_customized ? "暂无标签" : "行业待补充"}</span>`}</span></button>`;
}

function renderCompetitionRounds(data) {
  const rounds = data.rounds || [];
  if (!rounds.length) return "";
  const segments = [];
  rounds.forEach(round => {
    const segment = segments.at(-1);
    const followingDate = round.next_date || round.next_trading_date;
    if (round.outcome === "no_peers" && segment?.first.outcome === "no_peers"
        && Number(round.boards) + 1 === Number(segment.first.boards)
        && followingDate === segment.first.date) {
      segment.first = round;
      segment.count += 1;
    } else segments.push({ first: round, last: round, count: 1 });
  });
  const labels = { win: "胜出 1 轮", loss: "落后 1 轮", together: "共同晋级", cutoff: "待后续结果", missing: "数据待补", no_peers: "无同级对手", unresolved: "未形成单方胜负" };
  const items = segments.map(({ first: round, last, count }) => {
    const next = last.next_date || last.next_trading_date;
    const dateRange = `${dateLabel(round.date)} → ${next ? dateLabel(next) : "下一交易日"}`;
    let description = "";
    if (round.outcome === "win") description = `本票晋级 ${round.boards + 1} 板，本批次胜出记 1 轮，涉及 ${round.wins.length} 只对手。`;
    else if (round.outcome === "loss") description = `本票次日未入池，同梯队有 ${round.losses.length} 只对手晋级 ${round.boards + 1} 板，本批次落后记 1 轮。`;
    else if (round.outcome === "cutoff") description = `${round.boards} 进 ${round.boards + 1} 的结果${next ? `需查看 ${dateLabel(next)}` : "尚未收录"}，超出当前数据收录范围，暂不计胜负。`;
    else if (round.outcome === "missing") description = `${dateLabel(next)} 的涨停池数据未确认，暂不计胜负。`;
    else if (round.outcome === "together") description = `本票与 ${round.together_count} 只同梯队股票共同晋级 ${round.boards + 1} 板，未形成单方胜负。`;
    else if (round.outcome !== "no_peers") description = "没有形成可归入单方晋级的胜负记录；共同未入池或板数异常不计胜负。";
    const heading = `<header class="competition-round-heading"><strong>${round.boards} 进 ${last.boards + 1}</strong><div class="competition-round-context"><span class="competition-round-date" title="${escapeHTML(dateRange)}">${escapeHTML(dateRange)}</span>${description ? `<span class="competition-round-description">${escapeHTML(description)}${round.wins.length || round.losses.length ? verificationBadge() : ""}</span>` : ""}</div><span class="competition-round-status status-${escapeHTML(round.outcome)}">${escapeHTML(labels[round.outcome] || "待确认")}</span></header>`;
    if (round.outcome === "no_peers") return `<article class="competition-round competition-round-compact" data-round-date="${escapeHTML(round.date)}" data-round-height="${round.boards}" data-round-count="${count}">${heading}</article>`;
    const cohort = round.cohort || [...round.wins, ...round.losses];
    const order = members => prioritizeLatest([...members].sort((a,b) => Number(!!b.is_target) - Number(!!a.is_target) || String(a.code).localeCompare(String(b.code))));
    const advanced = order(cohort.filter(peer => peer.promotion_status === "advanced"));
    const others = order(cohort.filter(peer => peer.promotion_status !== "advanced"));
    const group = (members, label, kind) => members.length ? `<section class="round-cohort-group" data-cohort-group="${kind}" aria-label="${escapeHTML(label)}"><h5>${escapeHTML(label)} <span>${numberValue(members.length)} 只</span></h5><div class="round-cohort-grid">${members.map(renderRoundPeer).join("")}</div></section>` : "";
    const groups = advanced.length
      ? group(advanced, `晋级 ${round.boards + 1} 板`, "advanced") + group(others, "同梯队其他股票", "others")
      : `<div class="round-cohort-grid">${others.map(renderRoundPeer).join("")}</div>`;
    const advancement = round.status === "compared" ? `已晋级 ${numberValue(advanced.length)} 只` : "晋级结果待确认";
    const opponentLists = cohort.length ? `<div class="round-opponents"><span>同梯队 ${numberValue(cohort.length)} 只 · ${advancement}</span>${groups}</div>` : "";
    return `<article class="competition-round" data-round-date="${escapeHTML(round.date)}" data-round-height="${round.boards}">${heading}<div class="competition-round-body">${opponentLists}<div class="competition-round-actions">${relationDateButton(round.date, "查看起始日涨停明细")}${round.next_date ? relationDateButton(round.next_date, "查看次日涨停明细") : ""}</div></div></article>`;
  }).join("");
  return `<section class="competition-rounds" aria-label="逐轮竞争"><div class="competition-rounds-heading"><h4>逐轮竞争</h4><span>共 ${numberValue(rounds.length)} 轮${segments.length < rounds.length ? ` · 合并展示 ${numberValue(segments.length)} 条` : ""} · 区域内滚动查看</span></div><div class="relation-scroll competition-rounds-scroll" role="region" aria-label="全部逐轮竞争记录" tabindex="0">${items}</div></section>`;
}

function renderStockCycles(data) {
  const cycles = data.cycles || [];
  const rounds = data.relationships?.competition?.rounds || [];
  const pending = data.cycle_verification_pending ? '<div class="empty-inline" role="status">正在核验历史停牌资料，完成后自动更新周期…</div>' : "";
  return pending + (cycles.length ? cycles.map(cycle => {
    const uncertain = cycle.clipped || cycle.start_known === false;
    const status = uncertain ? "周期边界待确认" : cycle.ongoing ? "" : cycle.end_known === true ? "已结束" : "后续状态待确认";
    const statusHTML = status ? `<span class="cycle-status ${cycle.ongoing ? "ongoing" : ""}" title="${escapeHTML(status)}">${escapeHTML(status)}</span>` : "";
    const count = Math.min(24, (cycle.dates || []).length || Number(cycle.boards) || 1);
    const dates = new Set(cycle.dates || []);
    const cycleRounds = rounds.filter(round => dates.size ? dates.has(round.date) : round.date >= cycle.start && round.date <= cycle.end);
    return `<article class="cycle-card cycle-with-rounds" data-cycle-start="${escapeHTML(cycle.start)}"><div class="cycle-summary"><div class="cycle-head"><strong>${numberValue(cycle.boards)}<small>板</small></strong>${statusHTML}</div><div class="cycle-date">${escapeHTML(dateLabel(cycle.start))}<span>→</span>${escapeHTML(dateLabel(cycle.end))}</div><button type="button" class="button secondary cycle-day-button" data-cycle-day="${escapeHTML(cycle.start)}" data-cycle-start-known="${cycle.start_known === false ? "0" : "1"}"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10"/></svg>当天梯队数据</button><p class="cycle-height-label">周期内已收录的最高高度</p><div class="cycle-steps" aria-hidden="true">${Array.from({ length: count }, (_, index) => `<span class="cycle-step" style="height:${Math.min(28, 7 + index * (20 / count))}px"></span>`).join("")}</div>${cycle.note ? `<p class="cycle-note">${escapeHTML(cycle.note)}</p>` : ""}</div>${renderCompetitionRounds({rounds: cycleRounds}) || '<p class="cycle-rounds-empty">该周期暂无已收录的竞争记录。</p>'}</article>`;
  }).join("") : emptyHTML("暂无连板周期", "已收录数据中没有这只股票的涨停周期。"));
}

function openCycleDayDialog(day, startKnown = true, similarityContext = "") {
  state.cycleDayPool = "up";
  $("cycle-day-date").value = day;
  $("cycle-day-context").textContent = similarityContext || `${state.selectedStock?.name || ""} · ${startKnown ? "默认首板日" : "首板日期未完整收录，默认首个已收录日"}：${dateLabel(day)}`;
  $("cycle-day-exclude-st").checked = true;
  $("cycle-day-exclude-gem").checked = true;
  $("cycle-day-exclude-bse").checked = true;
  $("cycle-day-dialog").showModal();
  return loadCycleDay();
}

async function loadCycleDay() {
  const dialog = $("cycle-day-dialog"), input = $("cycle-day-date"), day = input.value;
  const dates = state.meta?.query_dates || state.meta?.dates || [];
  globalThis.TradingCalendar?.sync(input, dates);
  if (!dates.includes(day) || !input.reportValidity()) return;
  const query = new URLSearchParams({
    date: day, sector: "0",
    exclude_st: $("cycle-day-exclude-st").checked ? "1" : "0",
    exclude_gem: $("cycle-day-exclude-gem").checked ? "1" : "0",
    exclude_bse: $("cycle-day-exclude-bse").checked ? "1" : "0"
  });
  const pool = state.cycleDayPool;
  const broken = pool === "broken", down = pool === "down";
  const label = broken ? "炸板" : down ? "跌停" : "涨停";
  const path = broken ? "/api/date/limit-broken" : down ? "/api/date/limit-down" : "/api/date";
  if (broken) query.set("refresh", "1");
  for (const button of $("cycle-day-pool-switch").querySelectorAll("button")) {
    const key = button.dataset.cycleDayPool;
    button.hidden = key !== "up" && !state.meta.capabilities?.[`limit_${key}`];
    button.setAttribute("aria-pressed", String(key === pool));
  }
  $("cycle-day-prev").disabled = !dates.some(date => date < day);
  $("cycle-day-next").disabled = !dates.some(date => date > day);
  state.cycleDayLadder = null;
  const status = $("cycle-day-status");
  status.textContent = `正在读取${label}数据…`;
  $("cycle-day-results").innerHTML = loadingHTML();
  $("cycle-day-results").setAttribute("aria-busy", "true");
  $("cycle-day-results").scrollTop = 0;
  const pending = request(`${path}?${query}`, "cycle-day");
  const controller = state.requests["cycle-day"];
  const isCurrent = () => dialog.open && input.value === day && state.requests["cycle-day"] === controller;
  try {
    const data = await pending;
    if (!data || !isCurrent()) return;
    const groups = new Map();
    const rows = [...(data.rows || [])].sort(broken ? compareStockBrokenTime
      : (a, b) => b.boards - a.boards || compareStockFirstTime(a, b));
    for (const row of rows) {
      const height = broken ? 0 : Number(row.boards) || 0;
      if (!groups.has(height)) groups.set(height, []);
      groups.get(height).push(row);
    }
    const tiers = groups.size - Number(groups.has(0));
    const scope = down && data.source_excludes_st && query.get("exclude_st") === "0" ? "非 ST 跌停" : label;
    const suffix = tiers ? ` · ${tiers} 个梯队` : "";
    status.textContent = `${data.provisional ? "盘中暂定" : "当日"}${scope} ${numberValue(rows.length)} 只${suffix}`;
    if (rows.length) {
      query.delete("refresh");
      state.cycleDayLadder = {day, pool, groups, data, query: String(query)};
      void globalThis.loadStrongLinkAlerts?.(state.cycleDayLadder);
      renderCycleDayGroups();
      return;
    }
    const screened = query.get("exclude_st") === "1" || query.get("exclude_gem") === "1" || query.get("exclude_bse") === "1";
    const noStocks = screened ? `当前筛选下暂无${scope}股票` : `当日暂无${scope}记录`;
    const available = pool === "up" ? data.data_status === "ok" || (screened && data.provisional) : data.stats?.total != null;
    if (!available) status.textContent = `暂无可用${label}数据`;
    $("cycle-day-results").innerHTML = emptyHTML(available ? noStocks : "当日数据尚未收录",
      (!available && data.coverage_note) || (screened ? "可调整筛选或选择其他交易日查看。" : "请选择其他交易日查看。"), "calendar");
  } catch (error) {
    if (!isCurrent()) return;
    status.textContent = `${label}数据暂时无法读取，请重试。`;
    $("cycle-day-results").innerHTML = `${emptyHTML("读取失败", error.message)}<button type="button" class="button secondary small" data-cycle-day-retry>重新加载</button>`;
  } finally {
    if (isCurrent()) $("cycle-day-results").setAttribute("aria-busy", "false");
  }
}

function renderCycleDayGroups() {
  const ladder = state.cycleDayLadder;
  const {day, groups} = ladder;
  const compact = state.cycleDayMode === "compact";
  const highlightLatest = ladder.pool === "up";
  const pool = stockCardLimitPool();
  const limits = day !== pool.date ? pool.limits : null;
  $("cycle-day-results").innerHTML = [...groups].map(([boards, stocks]) => {
    const title = ladder.pool === "broken" ? "炸板" : !boards ? "板数待核实"
      : boards === 1 && ladder.pool === "up" ? "首板" : `${numberValue(boards)} 板`;
    const cards = compact
      ? `<div class="round-cohort-grid date-compact-board">${stocks.map(row => renderCompactStock(row, {limits, detailDate: day, highlightLatest})).join("")}</div>`
      : `<ul class="cycle-day-stocks">${stocks.map(row => renderStockCard(row, {detailDate: day, highlightLatest})).join("")}</ul>`;
    return `<section class="cycle-day-group${compact ? " round-opponents" : ""}" aria-label="${title.replace(" ", "")}股票"><h3>${title}<span>${numberValue(stocks.length)} 只</span></h3>${cards}</section>`;
  }).join("");
}

function containRelationWheel(event) {
  const comparison = event.target.closest?.(".peer-comparison-records");
  if (event.ctrlKey && comparison && (event.deltaY || event.deltaX)) {
    const distance = Math.abs(event.deltaY || 0) >= Math.abs(event.deltaX || 0) ? event.deltaY : event.deltaX;
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? comparison.clientWidth : 1;
    comparison.scrollLeft = Math.max(0, Math.min(comparison.scrollWidth - comparison.clientWidth, comparison.scrollLeft + distance * unit));
    event.preventDefault();
    return;
  }
  if (event.ctrlKey || !event.deltaY) return;
  const scroller = event.target.closest?.(".relation-scroll");
  if (!scroller) return;
  const bottom = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
  if (event.deltaY < 0 && scroller.scrollTop <= 0 || event.deltaY > 0 && scroller.scrollTop >= bottom - 1) event.preventDefault();
}

function mergeRelationPeers(data, targetCode = "") {
  const peers = new Map();
  const get = row => {
    const code = String(row.code || "");
    if (!/^\d{6}$/.test(code) || code === targetCode) return null;
    if (!peers.has(code)) peers.set(code, {code, name: row.name || code, market: row.market || "", wins: [], losses: [], commonDates: []});
    const peer = peers.get(code);
    for (const key of ["name", "initials", "industry", "tags", "tags_customized", "registered_province", "registered_provinces"]) {
      if (row[key] !== undefined) peer[key] = row[key];
    }
    return peer;
  };
  for (const key of ["wins", "losses"]) (data?.competition?.[key] || []).forEach(row => {
    const peer = get(row);
    if (peer) peer[key] = [...new Map([...peer[key], ...(row.rounds || [])].map(round => [`${round.date}|${round.next_date}|${round.boards}`, {...round}])).values()];
  });
  (data?.cooccurrences?.rows || []).forEach(row => {
    const peer = get(row);
    if (!peer) return;
    peer.name = row.name || peer.name;
    peer.commonDates = [...new Map([...peer.commonDates, ...(row.dates || [])].map(day => [day.date, {...day}])).values()];
  });
  const rows = [...peers.values()].map(peer => ({...peer, winCount: peer.wins.length, lossCount: peer.losses.length,
    commonCount: peer.commonDates.length,
    lastDate: [...peer.commonDates.map(day => day.date), ...peer.wins.map(round => round.next_date || round.date), ...peer.losses.map(round => round.next_date || round.date)].sort().at(-1) || ""}));
  return prioritizeLatest(rows.sort((a,b) => b.commonCount - a.commonCount || b.lastDate.localeCompare(a.lastDate) || a.code.localeCompare(b.code)));
}

function peerComparisonEntries(peer) {
  const entries = new Map();
  const get = date => {
    if (!entries.has(date)) entries.set(date, {date, common: null, wins: [], losses: []});
    return entries.get(date);
  };
  peer.commonDates.forEach(day => { get(day.date).common = day; });
  for (const key of ["wins", "losses"]) peer[key].forEach(round => get(round.date)[key].push(round));
  return [...entries.values()].sort((a,b) => String(b.date).localeCompare(String(a.date)));
}

function comparisonRunHTML(stock, observations, days, commonDates, kind) {
  const name = stock.name || "本票";
  const byDate = new Map(observations.map(row => [row.date, row]));
  const max = Math.max(0, ...observations.map(row => Number(row.boards) || 0));
  const nodes = days.map((day, index) => {
    const row = byDate.get(day);
    if (!row) return '<span class="comparison-node-empty" aria-hidden="true"></span>';
    const previous = byDate.get(days[index - 1]);
    const connected = previous && row.boards === previous.boards + 1;
    return `<button type="button" class="comparison-node ${commonDates.has(day) ? "shared-day" : ""} ${connected ? "connected" : ""}" data-relation-date="${escapeHTML(day)}" title="${escapeHTML(name)} · ${escapeHTML(dateLabel(day))} · ${row.boards} 板" aria-label="${escapeHTML(name)} ${escapeHTML(dateLabel(day))}，${row.boards} 板，查看当日全部股票"><time datetime="${escapeHTML(day)}">${escapeHTML(dateLabel(day).slice(5))}</time><strong>${numberValue(row.boards)}<small>板</small></strong></button>`;
  }).join("");
  const leaderLabel = kind === "leader" ? `<span class="comparison-leader-label" title="当前两票之外，在对比日期内有涨停记录的股票；按相交的连续涨停周期最高板选取，并列时依次按周期内较近的涨停日期、股票代码选取。仅使用已收录数据。">同期最高板</span>` : "";
  const range = kind === "leader" ? `<span class="comparison-leader-range" title="相交的已收录连续涨停周期">${escapeHTML(dateLabel(stock.start))} — ${escapeHTML(dateLabel(stock.end))}</span>` : "";
  return `<div class="comparison-run comparison-run-${kind}"><div class="comparison-run-name">${leaderLabel}${relationStockButton(stock)}<span>${numberValue(observations.length)} 个涨停日 · 最高 ${max} 板</span>${range}</div>${nodes}</div>`;
}

function comparisonSegmentsHTML(peer, detail) {
  if (!detail) return '<div class="loading-state">正在整理双方完整连板周期…</div>';
  if (detail.error) return `<div class="comparison-load-error"><p>${escapeHTML(detail.error)}</p><button type="button" class="button secondary small" data-retry-comparison>重新加载</button></div>`;
  const entries = peerComparisonEntries(peer);
  const targetName = state.selectedStock?.name || "本票";
  const maxDays = Math.max(0, ...detail.segments.map(segment => new Set([...segment.target_dates, ...segment.peer_dates, ...(segment.leader?.dates || [])].map(row => row.date)).size));
  const records = detail.segments.map(segment => {
    const leader = segment.leader;
    const days = [...new Set([...segment.target_dates, ...segment.peer_dates, ...(leader?.dates || [])].map(row => row.date))].sort();
    const commonDates = new Set(segment.common_dates);
    const outcomes = entries.filter(entry => entry.date >= segment.start && entry.date <= segment.end).flatMap(entry =>
      ["wins", "losses"].flatMap(key => entry[key].map(round => `<div class="peer-outcome ${key}"><span class="peer-outcome-date">${relationDateButton(round.date)} → ${round.next_date ? relationDateButton(round.next_date) : "待收录"}</span><p>${key === "wins" ? `本票晋级 ${round.boards + 1} 板，对方未入池。` : `对方晋级 ${round.boards + 1} 板，本票未入池。`}${verificationBadge()}</p></div>`))).join("");
    return `<article class="peer-comparison-record" data-comparison-start="${escapeHTML(segment.start)}" data-comparison-end="${escapeHTML(segment.end)}"><header><span class="comparison-period">${relationDateButton(segment.start)}${segment.start !== segment.end ? `<span>—</span>${relationDateButton(segment.end)}` : ""}</span><span class="peer-record-kind">同涨 ${numberValue(commonDates.size)} 天</span></header><div class="comparison-timeline-section" role="group" aria-label="${escapeHTML(dateLabel(segment.start))} 起涨停节点对比"><div class="comparison-timeline" style="--comparison-days:${days.length}">${comparisonRunHTML(state.selectedStock || {name: targetName}, segment.target_dates, days, commonDates, "target")}${comparisonRunHTML(peer, segment.peer_dates, days, commonDates, "peer")}${leader ? comparisonRunHTML(leader, leader.dates, days, new Set(), "leader") : ""}</div></div>${segment.leader === null ? '<p class="comparison-leader-empty">该周期暂无其他已收录的涨停股票。</p>' : ""}${outcomes}</article>`;
  }).join("");
  return records ? `<div class="peer-comparison-content" style="--comparison-max-days:${maxDays}">${records}</div>` : '<p class="relation-picker-empty">暂无已收录的共同涨停周期。</p>';
}

async function loadPeerComparison({retry = false, refresh = false} = {}) {
  const code = state.selectedStock?.code, peerCode = state.relationPeerCode;
  if (!code || !peerCode || state.tab !== "stock") return;
  const cache = state.comparisonCache || (state.comparisonCache = new Map());
  const key = `${code}|${peerCode}`;
  if (!retry && ((!refresh && cache.has(peerCode)) || state.comparisonLoading === key)) return;
  const previous = cache.get(peerCode);
  if (retry) cache.delete(peerCode);
  state.comparisonLoading = key;
  if (retry) renderPeerDetail(state.relationPeers.find(peer => peer.code === peerCode));
  const generation = (state.comparisonRequest || 0) + 1;
  state.comparisonRequest = generation;
  try {
    const data = await request(`/api/comparison?${new URLSearchParams({code, peer: peerCode,
      exclude_st: state.relationExcludeST ? "1" : "0", exclude_gem: state.relationExcludeGEM ? "1" : "0", exclude_bse: state.relationExcludeBSE ? "1" : "0",
      exclude_latest: state.relationExcludeLatest ? "1" : "0"})}`, "comparison", {reuse: true});
    if (!data || state.comparisonCache !== cache || state.comparisonRequest !== generation) return;
    cache.set(peerCode, data);
  } catch (error) {
    if (state.comparisonCache === cache && state.comparisonRequest === generation && !previous?.segments) cache.set(peerCode, {error: error.message});
  } finally {
    if (state.comparisonRequest === generation && state.comparisonCache === cache) state.comparisonLoading = "";
    if (state.tab === "stock" && state.selectedStock?.code === code && state.relationPeerCode === peerCode && state.comparisonCache === cache && state.comparisonRequest === generation && cache.get(peerCode) !== previous) {
      renderPeerDetail(state.relationPeers.find(peer => peer.code === peerCode), refresh);
    }
  }
}

const relationSortLabels = {winCount: "赢", lossCount: "输", commonCount: "同涨"};

function setRelationSort(key) {
  if (!Object.hasOwn(relationSortLabels, key)) return false;
  state.relationSortDirection = state.relationSort === key && state.relationSortDirection === "desc" ? "asc" : "desc";
  state.relationSort = key;
  return true;
}

function relationSortButtonsHTML() {
  return Object.entries(relationSortLabels).map(([key, label]) => {
    const active = (state.relationSort || "commonCount") === key;
    const ascending = active && state.relationSortDirection === "asc";
    const description = active ? `当前${ascending ? "升序" : "降序"}，点击${ascending ? "降序" : "升序"}` : "点击降序";
    return `<button type="button" data-relation-sort="${key}" aria-pressed="${active}" aria-label="按${label}排序，${description}" title="按${label}的次数排序，${description}">${label}<span aria-hidden="true">${active ? ascending ? "↑" : "↓" : "↕"}</span></button>`;
  }).join("");
}

function relationSortNote() {
  return `最新日涨停优先 · ${relationSortLabels[state.relationSort] || "同涨"}次数${state.relationSortDirection === "asc" ? "升序" : "降序"}`;
}

function filteredRelationPeers() {
  const query = (state.relationQuery || "").trim().toLocaleLowerCase();
  const key = Object.hasOwn(relationSortLabels, state.relationSort) ? state.relationSort : "commonCount";
  const direction = state.relationSortDirection === "asc" ? 1 : -1;
  const rows = (state.relationPeers || []).filter(peer =>
    (!state.relationExcludeST || !/^\*?ST/i.test(String(peer.name || "").replace(/\s+/g, "")))
    && (!state.relationExcludeGEM || !/^(300|301)/.test(String(peer.code)))
    && (!state.relationExcludeBSE || !/^(?:4|8|92)/.test(peer.code))
    && (!query || `${peer.name} ${peer.code} ${nameInitials(peer)}`.toLocaleLowerCase().includes(query)));
  return prioritizeLatest(rows.sort((a, b) => direction * (a[key] - b[key]) || b.lastDate.localeCompare(a.lastDate) || a.code.localeCompare(b.code)));
}

function setRelationFilters({replace = false} = {}) {
  const excludeLatest = $("relation-exclude-latest").checked === true;
  const latestChanged = excludeLatest !== !!state.relationExcludeLatest;
  state.relationExcludeST = $("relation-exclude-st").checked;
  state.relationExcludeGEM = $("relation-exclude-gem").checked;
  state.relationExcludeBSE = $("relation-exclude-bse").checked;
  state.relationExcludeLatest = excludeLatest;
  if (state.stockRenderKey && state.selectedStock?.code === state.stockData?.stock?.code) state.stockRenderKey = stockRelationKey(state.selectedStock.code);
  state.requests.comparison?.abort();
  state.comparisonCache = new Map();
  state.comparisonLoading = "";
  if (latestChanged && state.stockData?.stock?.code === state.selectedStock?.code) loadRelationHistory();
  else if (state.relationships) renderPeerSelection({resetScroll: true});
  updateURL({replace});
}

function relationPeerRowsHTML(rows) {
  return rows.map(peer => {
    const selected = peer.code === state.relationPeerCode;
    return `<button type="button" class="relation-peer-choice ${latestLimitUp(peer) ? "latest-limit-up" : ""} ${selected ? "selected" : ""}" data-select-peer="${escapeHTML(peer.code)}" aria-pressed="${selected}" tabindex="${selected ? "0" : "-1"}"><span class="peer-choice-heading"><strong>${escapeHTML(peer.name)}</strong><small>${escapeHTML(peer.code)}</small>${latestLimitBadge(peer)}</span><span class="peer-choice-metrics"><span class="${peer.winCount ? "has-wins" : ""}">赢 ${numberValue(peer.winCount)}</span><span class="${peer.lossCount ? "has-losses" : ""}">输 ${numberValue(peer.lossCount)}</span><span>同涨 ${numberValue(peer.commonCount)}</span></span></button>`;
  }).join("") || '<p class="relation-picker-empty">没有匹配的股票</p>';
}

function peerComparisonHTML(peer) {
  if (!peer) return emptyHTML("暂无对比记录", state.relationQuery ? "换个股票名称、代码或首字母试试。" : state.relationExcludeST || state.relationExcludeGEM || state.relationExcludeBSE ? "当前筛选下没有关联股票，可取消勾选后查看。" : "已收录数据中暂无与其他股票的关联记录。");
  const targetName = state.selectedStock?.name || "本票";
  const entries = peerComparisonEntries(peer);
  const detail = state.comparisonCache?.get(peer.code);
  const records = comparisonSegmentsHTML(peer, detail);
  return `<header class="peer-detail-heading"><div><h4>${relationStockButton(peer)}<small>${escapeHTML(peer.code)}</small><small class="peer-stock-initials" title="股票名称首字母">${escapeHTML(nameInitials(peer) || "—")}</small><small class="peer-stock-location">${escapeHTML(regionLabel(peer))}</small>${latestLimitBadge(peer)}</h4><div class="peer-detail-profile"><p>与 ${escapeHTML(targetName)} 的历史对比</p><div class="stock-tags" aria-label="${escapeHTML(peer.name)}行业标签">${stockTags(peer).map(tag => `<span class="stock-tag">${escapeHTML(tag)}</span>`).join("") || '<span class="stock-tag-empty">暂无标签</span>'}</div></div></div></header><div class="peer-comparison-totals"><div class="wins"><span>本票胜出</span><strong>${numberValue(peer.winCount)}<small>轮</small></strong></div><div class="losses"><span>本票落后</span><strong>${numberValue(peer.lossCount)}<small>轮</small></strong></div><div><span>同日涨停</span><strong>${numberValue(peer.commonCount)}<small>次</small></strong></div></div><div class="peer-records-heading">对比记录 · ${detail?.segments ? `${numberValue(detail.segments.length)} 组周期` : `${numberValue(entries.length)} 个关联日`}<span class="peer-scroll-hint"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v6"/><circle cx="12" cy="7" r=".8" fill="currentColor" stroke="none"/></svg>Ctrl＋滚轮横向浏览</span></div><div class="relation-scroll peer-comparison-records" role="region" aria-label="与${escapeHTML(peer.name)}的对比记录" tabindex="0">${records}</div>`;
}

function renderComparisonWorkspace() {
  const rows = filteredRelationPeers();
  if (!rows.some(peer => peer.code === state.relationPeerCode)) state.relationPeerCode = rows[0]?.code || "";
  const selected = rows.find(peer => peer.code === state.relationPeerCode);
  state.peerListHTML = relationPeerRowsHTML(rows);
  state.peerDetailHTML = peerComparisonHTML(selected);
  return `<section class="relation-workspace" aria-label="股票关联对比"><aside class="relation-peer-sidebar" aria-label="关联股票"><header><h4>关联股票</h4><span id="relation-peer-count">${numberValue(rows.length)} 只</span></header><label class="relation-peer-filter"><span class="sr-only">筛选关联股票</span><input id="relation-peer-search" type="search" placeholder="股票名称 / 代码 / 首字母" autocomplete="off" value="${escapeHTML(state.relationQuery || "")}"></label><div id="relation-peer-sort" class="relation-peer-sort" role="group" aria-label="关联股票排序">${relationSortButtonsHTML()}</div><p id="relation-sort-note" class="relation-picker-note">${relationSortNote()}</p><div id="relation-peer-list" class="relation-scroll relation-peer-list" role="region" aria-label="去重后的关联股票列表" tabindex="0">${state.peerListHTML}</div></aside><div id="relation-peer-detail" class="relation-peer-main" aria-live="polite">${state.peerDetailHTML}</div></section>`;
}

function renderPeerDetail(peer, keepScroll = false) {
  const panel = $("relation-peer-detail");
  const html = peerComparisonHTML(peer);
  if (keepScroll && state.peerDetailHTML === html) return;
  const records = keepScroll && panel.querySelector(".peer-comparison-records");
  const top = records?.scrollTop, left = records?.scrollLeft;
  panel.innerHTML = html;
  state.peerDetailHTML = html;
  if (records && peer) {
    const next = panel.querySelector(".peer-comparison-records");
    next.scrollTop = top;
    next.scrollLeft = left;
  }
}

function renderPeerSelection({resetScroll = false, refreshComparison = false} = {}) {
  const previousPeer = state.relationPeerCode;
  const rows = filteredRelationPeers();
  if (!rows.some(peer => peer.code === state.relationPeerCode)) state.relationPeerCode = rows[0]?.code || "";
  const list = $("relation-peer-list");
  const scrollTop = list.scrollTop;
  const hadFocus = list.contains(document.activeElement);
  const html = relationPeerRowsHTML(rows);
  if (!refreshComparison || state.peerListHTML !== html) {
    list.innerHTML = html;
    state.peerListHTML = html;
  }
  list.scrollTop = resetScroll ? 0 : scrollTop;
  $("relation-peer-count").textContent = `${numberValue(rows.length)} 只`;
  renderPeerDetail(rows.find(peer => peer.code === state.relationPeerCode), refreshComparison && previousPeer === state.relationPeerCode);
  if (hadFocus) list.querySelector('[aria-pressed="true"]')?.focus({preventScroll: true});
  loadPeerComparison({refresh: refreshComparison});
}

function renderCompetition({background = false} = {}) {
  const data = state.relationships?.competition;
  $("relations-summary-note").hidden = !data;
  $("relations-summary-note").innerHTML = data ? ` · 汇总胜出、落后与同日涨停记录，关联股票去重展示。${latestPriorityNote()}` : "";
  if (!data) { $("competition-results").innerHTML = emptyHTML("暂无历史关联", "请选择股票查看。"); return; }
  if (background && $("relation-peer-list")) {
    renderPeerSelection({refreshComparison: true});
  } else {
    $("competition-results").innerHTML = renderComparisonWorkspace();
    loadPeerComparison();
  }
}

function renderChart(rows) {
  const ordered = [...rows].sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const width = Math.max(680, ordered.length * 30 + 70), height = 184, left = 32, top = 24, bottom = 134;
  const max = Math.max(1, ...ordered.map((row) => Number(row.boards) || 0));
  const chartWidth = width - left - 20, barSlot = chartWidth / ordered.length, barWidth = Math.min(24, barSlot * .57);
  const ticks = [...new Set([0, Math.ceil(max / 2), max])];
  const grid = ticks.map((tick) => { const y = bottom - tick / max * (bottom - top); return `<line class="grid-line" x1="${left}" y1="${y}" x2="${width - 10}" y2="${y}"/><text x="${left - 9}" y="${y + 3}" text-anchor="end">${tick}</text>`; }).join("");
  const bars = ordered.map((row, index) => {
    const board = Number(row.boards) || 0, x = left + barSlot * index + (barSlot - barWidth) / 2, barHeight = Math.max(2, board / max * (bottom - top));
    const label = index % Math.ceil(ordered.length / 8) === 0 || index === ordered.length - 1;
    const center = x + barWidth / 2;
    const tooltipX = Math.max(left, Math.min(width - 182, center - 84));
    return `<a href="?date=${escapeHTML(row.date)}" data-relation-date="${escapeHTML(row.date)}" aria-label="${escapeHTML(dateLabel(row.date))}，${board} 板，查看当日全部股票"><title>${escapeHTML(row.date)}：${board} 板</title><rect x="${x.toFixed(2)}" y="${(bottom - barHeight).toFixed(2)}" width="${barWidth.toFixed(2)}" height="${barHeight.toFixed(2)}" rx="2" fill="${board === max ? "#d94236" : "#efcdbb"}"/>${ordered.length <= 24 ? `<text class="bar-label" x="${center.toFixed(2)}" y="${(bottom - barHeight - 5).toFixed(2)}" text-anchor="middle">${board}</text>` : ""}${label ? `<text x="${center.toFixed(2)}" y="155" text-anchor="middle">${escapeHTML(String(row.date).slice(0, 7).replace("-", "."))}</text><text x="${center.toFixed(2)}" y="170" text-anchor="middle">${escapeHTML(String(row.date).slice(8))}日</text>` : ""}<g class="chart-hover-label" transform="translate(${tooltipX.toFixed(2)} 0)" aria-hidden="true"><rect width="168" height="25" rx="4"/><text x="84" y="17" text-anchor="middle">${escapeHTML(dateLabel(row.date))} · ${board} 板</text></g></a>`;
  }).join("");
  return `<svg viewBox="0 0 ${width} ${height}" style="min-width:${width}px" role="group" aria-label="${ordered.length} 个涨停交易日的连板高度，最高 ${max} 板">${grid}${bars}</svg>`;
}

function returnToDate() {
  state.selectedStock = null;
  state.suggestions = [];
  state.suggestionsQuery = "";
  $("stock-search").value = "";
  $("stock-search").setCustomValidity("");
  hideSuggestions();
  loadDate();
}

function runQuery() {
  if (!$("stock-search").value.trim()) return returnToDate();
  loadStock({preview:true});
}

function changeQueryDate() {
  updateDateNavigation();
  returnToDate();
}

function minutePinnedCodes() {
  return new Set([...(state.minuteCompareCodes || []), ...(state.minuteHiddenCodes || [])]);
}

function minuteRows(search = $("minute-compare-search").value) {
  const query = (search || "").trim().toUpperCase();
  const extraRows = [...(state.minuteMatchDetails?.values() || [])]
    .filter(detail => detail.date === state.intradayDate)
    .map(({stock, status}) => ({...stock, status}));
  const rows = [...(state.intradayData?.rows || []), ...extraRows].filter(row =>
    !query || row.code === state.minuteChartFocusCode || `${row.code} ${row.name} ${row.initials || ""}`.toUpperCase().includes(query))
    .sort((a, b) => String(a.code).localeCompare(String(b.code)));
  const selected = query ? new Set() : minutePinnedCodes();
  // Keep hidden and visible stocks in the same pinned group.
  return prioritizeLatest(rows, true).sort((a, b) => Number(selected.has(b.code)) - Number(selected.has(a.code)) || Number(b.boards) - Number(a.boards) || Number(b.stock_type === "broken") - Number(a.stock_type === "broken"));
}

function minuteSectorProvider(row) {
  return {tdx: "通达信", ths: "同花顺"}[row?.provider] || row?.source || "";
}

function minuteSectorCategory(row) {
  return {industry: "行业指数", concept: "概念指数"}[row?.category] || "";
}

function renderMinuteSectorList() {
  const catalog = state.minuteSectorCatalog;
  if (!catalog) return;
  const query = $("minute-sector-search").value.trim().toUpperCase();
  const terms = query.split(/\s+/);
  const choices = [...catalog.rows].sort((a, b) => b.stock_count - a.stock_count || a.name.localeCompare(b.name, "zh-CN") || a.code.localeCompare(b.code));
  const rows = choices.filter(row => {
    const text = [row.name, row.code, minuteSectorProvider(row), minuteSectorCategory(row), ...(row.aliases || [])].join(" ").toUpperCase();
    return terms.every(term => text.includes(term));
  });
  $("minute-sector-count").textContent = catalog.status === "error" ? "—" : query ? `${rows.length} / ${choices.length}` : String(choices.length);
  const renderRow = row => {
    const code = escapeHTML(row.code), name = escapeHTML(row.name);
    const metadata = [row.code, minuteSectorCategory(row), `覆盖 ${row.stock_count} 只`].filter(Boolean).join(" · ");
    return `<label class="minute-stock-row minute-sector-row" data-sector-row="sector:${code}">
      <input type="checkbox" data-minute-sector="${code}" aria-label="对比板块 ${name}">
      <span class="minute-stock-row-name"><span data-sector-name>${name}</span><small>${escapeHTML(metadata)}<span data-sector-status></span></small></span>
    </label>`;
  };
  $("minute-sector-list").innerHTML = catalog.status === "error"
    ? emptyHTML("板块目录读取失败", catalog.note) + '<button type="button" class="button secondary small" data-sector-retry>重新读取</button>'
    : rows.map(renderRow).join("") ||
      emptyHTML(query ? "没有匹配的板块" : "暂无关联板块", query ? "可按名称或指数代码搜索。" : "所选股票暂无可用的同花顺板块指数。");
  updateMinuteSectorSelection();
}

function updateMinuteSectorSelection() {
  const codes = state.minuteSectorCodes || [];
  $("minute-sector-clear").disabled = !codes.length;
  $("minute-sector-selected").textContent = `已选 ${codes.length} 个`;
  $("minute-sector-list").querySelectorAll("[data-minute-sector]").forEach(input => {
    const code = input.dataset.minuteSector, index = codes.indexOf(code);
    const row = input.closest("label"), entry = state.minuteSectorComparisons?.get(code);
    input.checked = index >= 0;
    row.style.setProperty("--compare-color", input.checked ? minuteCompareStyle((state.minuteCompareCodes?.length || 0) + index).color : "var(--color-accent-700)");
    row.querySelector("[data-sector-status]").textContent = !input.checked ? "" : entry?.loading ? " · 读取中" : entry?.error ? " · 读取失败" : entry?.data?.points?.length ? " · 已叠加" : " · 暂无分时";
  });
}

async function loadMinuteSector(code) {
  const day = state.intradayDate, comparisons = state.minuteSectorComparisons;
  const previous = comparisons.get(code);
  if (previous?.loading) return;
  const member = state.minuteSectorCatalog?.rows.find(row => row.code === code);
  if (!member) return;
  const entry = {name: member?.name || previous?.name || code, member, data: previous?.data, loading: true};
  comparisons.set(code, entry);
  const current = () => state.tab === "intraday" && state.intradayDate === day && state.minuteSectorComparisons === comparisons && comparisons.get(code) === entry;
  refreshMinuteComparisonChart();
  try {
    const detail = await request(`/api/intraday/sector?${new URLSearchParams({date: day, code})}`, `minute-sector-${code}`);
    if (!current() || !detail) return;
    if (detail.date !== day || detail.stock.code !== code) throw new Error("板块分时与所选交易日或指数不符");
    if (detail.points.length || !entry.data?.points.length) {
      entry.data = {...detail, kind: "sector", stock: {...member, ...detail.stock, code: `sector:${code}`}};
    }
    if (detail.status === "error") entry.error = detail.note || "板块分时读取失败";
  } catch (error) {
    if (current()) entry.error = error.message;
  } finally {
    if (current()) { entry.loading = false; entry.checkedAt = Date.now(); refreshMinuteComparisonChart(); }
  }
}

async function loadMinuteSectorCatalog() {
  const generation = state.intradayGeneration, day = state.intradayDate, codes = state.minuteCompareCodes || [];
  const stockKey = codes.join(",");
  const requestScope = state.minuteSectorRequestScope = {};
  state.minuteSectorCatalog = null;
  $("minute-sector-panel").hidden = !stockKey;
  if (!stockKey) {
    state.requests["minute-sector-catalog"]?.abort();
    clearMinuteSectors();
    $("minute-sector-search").value = "";
    return;
  }
  $("minute-sector-count").textContent = "—";
  $("minute-sector-note").hidden = true;
  $("minute-sector-list").innerHTML = loadingHTML();
  updateMinuteSectorSelection();
  const current = () => state.tab === "intraday" && generation === state.intradayGeneration && state.minuteSectorRequestScope === requestScope;
  state.minuteSectorCodes ||= [];
  try {
    const catalog = await request(`/api/intraday/sectors?${new URLSearchParams({date: day, codes: stockKey})}`, "minute-sector-catalog");
    if (!catalog || !current()) return;
    if (catalog.codes.join(",") !== stockKey || catalog.date !== day) throw new Error("关联板块与所选股票或交易日不符。");
    if (catalog.status === "error") throw new Error(catalog.note || "关联板块暂未取得。");
    state.minuteSectorCatalog = catalog;
    const available = new Set(catalog.rows.map(row => row.code));
    for (const code of state.minuteSectorCodes) {
      if (available.has(code)) continue;
      state.requests[`minute-sector-${code}`]?.abort();
      state.minuteSectorComparisons.delete(code);
    }
    state.minuteSectorCodes = state.minuteSectorCodes.filter(sector => available.has(sector));
  } catch (error) {
    if (!current()) return;
    state.minuteSectorCatalog = {rows: [], status: "error", note: error.message};
  }
  const {status, note} = state.minuteSectorCatalog;
  $("minute-sector-note").textContent = status === "error" ? "" : note || "";
  $("minute-sector-note").hidden = !note || status === "error";
  renderMinuteSectorList();
  updateURL({replace: true});
  refreshMinuteComparisonChart();
  await Promise.all(state.minuteSectorCodes.filter(code => !state.minuteSectorComparisons.has(code)).map(loadMinuteSector));
}

function clearMinuteSectors() {
  for (const code of state.minuteSectorCodes || []) state.requests[`minute-sector-${code}`]?.abort();
  state.minuteSectorCodes = [];
  state.minuteSectorComparisons = new Map();
}

function minuteDates() {
  return state.meta?.minute_dates || [...new Set(state.intradayData?.dates || [])].sort();
}

function updateMinuteDateNavigation() {
  const dates = minuteDates(), day = state.intradayDate || "", input = $("minute-date");
  input.value = day;
  input.min = dates[0] || "";
  input.max = dates.at(-1) || "";
  input.disabled = !dates.length;
  globalThis.TradingCalendar?.sync(input, dates);
  $("minute-prev-date").disabled = !dates.some(value => value < day);
  $("minute-next-date").disabled = !dates.some(value => value > day);
  $("minute-latest-date").disabled = !dates.length;
}

function changeMinuteDate(day = $("minute-date").value) {
  const input = $("minute-date");
  input.value = day;
  if (!day || input.checkValidity?.() === false) { input.reportValidity?.(); return; }
  if (!minuteDates().includes(day)) {
    input.setCustomValidity("请选择交易日，周末和休市日没有分时数据");
    input.reportValidity?.();
    input.setCustomValidity("");
    input.value = state.intradayDate || "";
    return;
  }
  if (day === state.intradayDate) return;
  state.intradayDate = day;
  updateMinuteDateNavigation();
  updateURL();
  return loadIntraday();
}

function navigateMinuteDate(direction) {
  const dates = minuteDates(), day = state.intradayDate || "";
  const target = direction === "latest" ? dates.at(-1) : direction === "previous" ? [...dates].reverse().find(value => value < day) : dates.find(value => value > day);
  if (target) return changeMinuteDate(target);
}

function renderMinuteProfile(stock, loading = false) {
  $("minute-stock-initials").textContent = loading ? "" : nameInitials(stock) || "—";
  $("minute-stock-market-cap").innerHTML = loading ? "" : stockCardMarketCapsHTML(state.minuteDateCards?.get(stock.code) || stock);
  $("minute-stock-blacklist").hidden = loading || stock.blacklisted !== true;
  $("minute-stock-tags").innerHTML = loading ? "" : stockCardTagsHTML(stock);
  const note = $("minute-stock-note");
  note.innerHTML = loading ? "" : renderStockNote(stock);
  if (loading) note.removeAttribute("data-note-code");
  else note.setAttribute("data-note-code", stock.code);
}

function minuteCompareStyle(index) {
  const colors = ["#ce6251", "#487da9", "#7e62a3", "#379286", "#b87935", "#b55a89", "#667f3c", "#6364b2", "#8b6e60"];
  return {color: colors[index % colors.length], dash: ["", "6 3", "2 3", "8 3 2 3"][Math.floor(index / colors.length) % 4]};
}

function renderMinuteTagGroups(groups, placeholder = groups.size ? "按标签批量勾选" : "当日暂无可选标签") {
  state.minuteTagGroups = groups;
  const select = $("minute-tag-group");
  const options = `<option value="">${placeholder}</option>` + [...groups].map(([name, codes]) =>
    `<option value="${escapeHTML(name)}">${escapeHTML(name)} · ${codes.length} 只</option>`).join("");
  if (select.innerHTML !== options) select.innerHTML = options;
  select.disabled = !groups.size;
}

async function loadMinuteTagGroups() {
  const day = state.intradayDate, generation = state.intradayGeneration;
  const current = () => state.tab === "intraday" && state.intradayDate === day && state.intradayGeneration === generation;
  if (!day) {
    renderMinuteTagGroups(new Map());
    return;
  }
  try {
    const data = await request(`/api/date?${new URLSearchParams({date: day, boards: "", exclude_st: "0", exclude_gem: "0", sector: "0"})}`, "minute-tag-groups");
    if (!data || !current()) return;
    const cards = [...(data.daily_leaders?.tail?.rows || []), ...data.rows];
    state.minuteDateCards = new Map(cards.map(row => [row.code, row]));
    if (minuteProfileStock()) renderMinuteChartHeading();
    const available = new Set(state.intradayData.rows.filter(row => row.boards > 0).map(row => row.code));
    const {columns, unknown} = buildIndustryColumns(data.rows, data.tag_board_counts);
    const groups = new Map();
    for (const {labels, stocks} of columns) {
      const codes = stocks.filter(row => available.has(row.code))
        .sort((a, b) => b.boards - a.boards || compareStockFirstTime(a, b)).map(row => row.code);
      if (!codes.length) continue;
      for (const name of labels) if (name !== unknown) groups.set(name, codes);
    }
    renderMinuteTagGroups(groups, !groups.size && !["ok", "provisional"].includes(data.data_status) ? "当日标签暂不可用" : undefined);
  } catch {
    if (current() && !state.minuteTagGroups?.size) renderMinuteTagGroups(new Map(), "当日标签暂未读取");
  }
}

function renderMinuteBoardGroups(rows, placeholder) {
  const groups = new Map();
  for (const {code, boards} of rows) {
    if (!(boards > 0)) continue;
    const key = String(boards);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(code);
  }
  state.minuteBoardGroups = groups;
  const select = $("minute-board-group");
  const emptyLabel = placeholder || (groups.size ? "按涨停梯队批量勾选" : "当日暂无涨停梯队");
  const options = `<option value="">${emptyLabel}</option>` + [...groups].sort(([a], [b]) => b - a).map(([boards, codes]) =>
    `<option value="${boards}">${boards === "1" ? "首板" : `${boards} 板`} · ${codes.length} 只</option>`).join("");
  if (select.innerHTML !== options) select.innerHTML = options;
  select.disabled = !groups.size;
}

async function checkMinuteGroup(group) {
  if (!group?.length) return;
  const codes = state.minuteCompareCodes ||= [];
  const added = group.filter(code => !codes.includes(code));
  codes.push(...added);
  group.forEach(code => state.minuteHiddenCodes?.delete(code));
  $("minute-compare-search").value = "";
  renderMinuteList();
  const sectors = added.length ? loadMinuteSectorCatalog() : null;
  updateURL();
  await Promise.all([loadMinuteComparisons(added), sectors]);
}

function renderMinuteList() {
  renderMinuteBoardGroups(state.intradayData?.rows || []);
  const rows = minuteRows(), limit = state.minuteListLimit || 150;
  const visible = rows.slice(0, limit), pinned = minutePinnedCodes();
  const list = $("minute-stock-list");
  visible.push(...rows.slice(limit).filter(row => pinned.has(row.code)));
  $("minute-stock-count").textContent = `${rows.length} / ${(state.intradayData?.total || 0) + (state.minuteMatchDetails?.size || 0)}`;
  list.innerHTML = visible.map(row => {
    const code = escapeHTML(row.code), name = escapeHTML(row.name);
    return `<div class="minute-stock-row minute-compare-row" data-compare-row="${code}">
      <div class="minute-compare-check">
        <input type="checkbox" id="minute-compare-${code}" data-minute-compare="${code}" aria-label="对比 ${name} ${code}">
        <div class="minute-stock-row-name">
          <a class="minute-compare-name" data-stock-detail-link href="${escapeHTML(stockDetailHref(state.intradayDate, row.code))}" target="_blank" rel="noopener noreferrer" title="${name} · 查看股票速览，按 Ctrl 或 ⌘ 点击在新标签页打开">${name}</a>
          <label for="minute-compare-${code}">
            <small>${code}${row.boards || row.stock_type === "broken" ? ` · <b${row.stock_type === "broken" ? ' class="minute-broken-type"' : ""}>${row.boards ? `${numberValue(row.boards)} 板` : "破板"}</b>` : ""}</small>
            <small class="minute-compare-status" data-minute-status="${code}">${row.status === "ok" ? "已采集" : row.status === "partial" ? "部分数据" : row.status === "halted" ? "全天停牌" : "按需采集"}</small>
          </label>
        </div>
      </div>
      <button type="button" class="minute-compare-remove" data-minute-remove="${code}" aria-label="移出${name}的对比" title="移出对比列表" hidden>移出</button>
    </div>`;
  }).join("") + (rows.length > visible.length ? `<span class="minute-more" data-minute-more>向下滚动自动加载（剩余 ${rows.length - visible.length} 只）</span>` : "") || emptyHTML("没有匹配的股票", "试试其他名称、代码或首字母。");
  updateMinuteCompareSelection();
}

function updateMinuteCompareSelection() {
  updateMinuteSectorSelection();
  const codes = state.minuteCompareCodes || [];
  // Keep checkbox nodes/focus intact; negative ranks leave the load-more hint last.
  const order = new Map(minuteRows().map((stock, index, rows) => [stock.code, index - rows.length]));
  const visible = codes.length;
  const total = visible + (state.minuteHiddenCodes?.size || 0);
  const background = state.intradayData?.provisional && minuteTimelineLiveBackground();
  $("minute-compare-count").textContent = String(total);
  $("minute-compare-visible-count").textContent = String(visible);
  $("minute-compare-clear").disabled = !total;
  $("minute-stock-list").querySelectorAll("[data-compare-row]").forEach(row => {
    const code = row.dataset.compareRow, index = codes.indexOf(code);
    const entry = state.minuteComparisons?.get(code), input = row.querySelector("input");
    const hidden = state.minuteHiddenCodes?.has(code);
    input.checked = index >= 0;
    row.querySelector("[data-minute-remove]").hidden = !input.checked && !hidden;
    row.classList.toggle("is-hidden", Boolean(hidden));
    row.style.order = String(order.get(code) ?? 0);
    row.classList.toggle("selected", input.checked);
    row.classList.toggle("is-chart-hovered", input.checked && code === state.minuteChartHoverCode);
    row.classList.toggle("is-chart-focused", input.checked && code === state.minuteChartFocusCode);
    row.style.setProperty("--compare-color", index >= 0 ? minuteCompareStyle(index).color : "#8b8795");
    const stock = state.intradayData?.rows.find(stock => stock.code === code);
    const status = stock?.status || state.minuteMatchDetails?.get(code)?.status;
    const waiting = background && stock?.boards;
    const partial = entry?.data?.points.length && entry.data.status === "partial";
    const retrying = state.meta?.capabilities?.edit_tags === true &&
      minuteArchiveIncomplete(entry?.data, state.intradayDate);
    row.querySelector(".minute-compare-status").textContent = hidden ? "已隐藏"
      : status === "halted" || entry?.data?.status === "halted" ? "全天停牌"
      : index < 0 ? (status === "ok" ? "已采集" : status === "partial" ? "部分数据" : waiting ? "待后台采集" : "按需采集")
      : entry?.loading ? (partial ? "正在补齐分时" : "读取中") : entry?.error && !retrying ? "读取失败"
      : partial ? (retrying ? "部分数据，待补齐" : "部分数据")
      : entry?.data?.points.length ? "已叠加" : retrying ? "待补采" : waiting ? "待后台采集" : "无数据";
  });
}

function minuteChartEntries() {
  const stocks = (state.minuteCompareCodes || []).map(code => {
    const entry = state.minuteComparisons?.get(code);
    const stock = entry?.data?.stock || state.intradayData?.rows.find(row => row.code === code) || state.minuteTimelineData?.pool?.find(row => row.code === code);
    return {entry, name: stock?.name || code};
  });
  const sectors = (state.minuteSectorCodes || []).flatMap(code => {
    const entry = state.minuteSectorComparisons?.get(code);
    return entry ? [{entry, name: entry.data?.stock.name || entry.name || code, sector: true}] : [];
  });
  return [...stocks, ...sectors].map((item, index) => {
    const {color, dash} = minuteCompareStyle(index);
    return {...item, color, dash: item.sector ? dash || "5 3" : dash};
  });
}

function minuteChartDetail(code) {
  return (code.startsWith("sector:") ? state.minuteSectorComparisons?.get(code.slice(7)) : state.minuteComparisons?.get(code))?.data;
}

function minuteVolumeAvailable(detail) {
  return detail.points.some(point => Number.isFinite(point.volume));
}

function renderMinuteCompareLegend(slot = null, clock = null) {
  const entries = minuteChartEntries(), legend = $("minute-compare-legend");
  legend.hidden = entries.length < 2 && !entries.some(item => item.sector);
  legend.innerHTML = legend.hidden ? "" : entries.map(({entry, name, sector, color, dash}) => {
    const detail = entry?.data, point = minutePointAt(detail, slot, clock);
    const pct = point && detail.previous_close > 0 ? (point.price / detail.previous_close - 1) * 100 : null;
    const volume = point ? minuteDisplayPoint(detail, point).volume : null;
    const status = entry?.loading ? "读取中…" : entry?.error ? "读取失败，请重选" : detail?.status === "halted" ? "全天停牌" : detail?.points.length ? "该分钟缺失" : "暂无分时";
    const value = pct === null ? status : `${pct >= 0 ? "+" : ""}${numberValue(pct, 2)}%${Number.isFinite(volume) ? ` · ${numberValue(volume / 100)} 手` : ""}`;
    const member = detail?.stock || entry?.member;
    const category = sector && (minuteSectorCategory(member) || "板块指数");
    const label = sector ? [name, minuteSectorProvider(member), `${category}${detail?.status === "partial" ? "（部分数据）" : ""}`].filter(Boolean).join(" · ") : name;
    const source = sector ? [detail?.source, detail?.note, entry?.error].filter(Boolean).join(" · ") : "";
    return `<span class="minute-compare-chip"${source ? ` title="${escapeHTML(source)}"` : ""}><svg viewBox="0 0 20 8" aria-hidden="true"><path d="M0 4H20" stroke="${color}"${dash ? ` stroke-dasharray="${dash}"` : ""}/></svg><span>${escapeHTML(label)}</span><span>${escapeHTML(value)}</span></span>`;
  }).join("");
  updateMinuteVolumeReadings(slot, clock);
}

function minutePointAt(detail, slot = null, clock = null) {
  if (clock === "09:25") return detail?.auction?.points?.at(-1);
  return slot === null ? detail?.points.at(-1) : detail?.points.find(point => clock ? point.time === clock : point.slot === slot);
}

function updateMinuteVolumeReadings(slot = null, clock = null) {
  $("minute-chart").querySelectorAll("[data-minute-volume-row]").forEach(row => {
    const detail = minuteChartDetail(row.dataset.minuteVolumeRow);
    const point = minutePointAt(detail, slot, clock);
    const auction = slot === 0 && !clock ? minutePointAt(detail, 0, "09:25") : null;
    const pointVolume = point ? minuteDisplayPoint(detail, point).volume : null;
    const volume = Number.isFinite(pointVolume) || auction ? (pointVolume ?? 0) + (auction?.volume || 0) : null;
    const stamp = clock || (slot === 0 ? minuteSlotLabel(0, Boolean(auction)) : point?.time || (slot !== null ? minuteSlotLabel(slot) : ""));
    row.querySelector("[data-volume-reading]").textContent = `${stamp ? `${stamp} · ` : ""}${volume === null ? "该分钟缺失" : `${numberValue(volume / 100)} 手`}`;
    const cursor = row.querySelector(".minute-volume-cursor");
    cursor.toggleAttribute("hidden", slot === null);
    if (slot !== null) {
      const xx = state.minuteChartScale.x(slot);
      cursor.setAttribute("x1", xx);
      cursor.setAttribute("x2", xx);
    }
  });
}

function refreshMinuteComparisonChart() {
  setMinuteChartHover();
  const chart = $("minute-chart"), entries = minuteChartEntries();
  const series = entries.flatMap(({entry, color, dash}) => entry?.data?.points.length && entry.data.previous_close > 0
      ? [{detail: entry.data, color, dash}] : []);
  if (state.minuteChartFocusCode && !series.some(({detail}) => detail.stock.code === state.minuteChartFocusCode)) setMinuteChartFocus();
  updateMinuteCompareSelection();
  renderMinuteChartHeading();
  const busy = entries.some(({entry}) => entry?.loading);
  chart.setAttribute("aria-busy", String(busy));
  if (series.length) {
    const refocus = document.activeElement?.matches?.(".minute-svg");
    chart.innerHTML = minuteChartHTML(series);
    if (state.minuteChartFocusCode) applyMinutePriceFocus();
    if (refocus) chart.querySelector(".minute-svg")?.focus({preventScroll: true});
    showMinuteSlot(state.minuteCursorSlot || 0);
    return;
  }
  state.minuteChartScale = null;
  $("minute-hover").textContent = "";
  renderMinuteCompareLegend();
  if (busy) chart.innerHTML = loadingHTML();
  else if (entries.length && entries.every(({entry}) => entry?.data?.status === "halted")) chart.innerHTML = emptyHTML("当日全天停牌", "所选股票当日没有成交记录。");
  else if (entries.length) chart.innerHTML = emptyHTML("暂无可用分时", entries.find(({entry}) => entry?.error)?.entry.error || "可重新勾选股票或板块指数，或刷新数据。");
  else if (state.minuteHiddenCodes?.size) chart.innerHTML = emptyHTML("分时已全部隐藏", "勾选左侧对比列表中的股票恢复显示，也可以选择板块指数。");
  else chart.innerHTML = emptyHTML("请选择股票或板块指数", "勾选股票或板块指数后可查看分时走势。");
}

async function loadMinuteComparisons(codes) {
  const comparisons = state.minuteComparisons ??= new Map();
  const queue = [];
  for (const code of codes) {
    const existing = comparisons.get(code);
    if (existing?.loading || (existing?.data?.points.length &&
        !(state.meta?.capabilities?.edit_tags === true && minuteArchiveIncomplete(existing.data, state.intradayDate)))) continue;
    const match = state.minuteMatchDetails?.get(code);
    let finish;
    const ready = new Promise(resolve => { finish = resolve; });
    const entry = {loading: true, ready, data: existing?.data || (match?.date === state.intradayDate ? match : null)};
    comparisons.set(code, entry);
    queue.push({code, entry, finish});
  }
  refreshMinuteComparisonChart();
  const worker = async () => {
    while (queue.length) {
      const {code, entry, finish} = queue.shift();
      try {
        if (state.tab === "intraday" && state.minuteComparisons === comparisons && comparisons.get(code) === entry) await loadMinuteComparison(code, entry);
      } finally {
        finish();
      }
    }
  };
  await Promise.all(Array.from({length: Math.min(3, queue.length)}, worker));
}

async function loadMinuteComparison(code, entry) {
  const day = state.intradayDate, generation = state.intradayGeneration;
  const current = () => state.tab === "intraday" && day === state.intradayDate && generation === state.intradayGeneration &&
    state.minuteComparisons.get(code) === entry && state.minuteCompareCodes.includes(code);
  try {
    const data = await requestMinuteData(day, code, `minute-compare-${code}`, current, {selected: true, onCache: cached => {
      if (cached.points.length || !entry.data?.points.length) {
        entry.data = cached;
        recordMinuteData(cached);
        refreshMinuteComparisonChart();
      }
    }});
    if (!current()) return;
    if (!data) throw new Error("分时读取已中断");
    if (data.points.length || !entry.data?.points.length) {
      entry.data = data;
      recordMinuteData(data);
    }
  } catch (error) {
    if (!current()) return;
    entry.error = error.message;
  } finally {
    if (current()) {
      entry.loading = false;
      refreshMinuteComparisonChart();
    }
  }
}

async function selectMinuteStock(code, selected) {
  if (!selected) return excludeMinuteStock(code, true);
  const available = state.intradayData?.rows.some(row => row.code === code) ||
    state.minuteMatchDetails?.get(code)?.date === state.intradayDate ||
    state.minuteTimelineData?.date === state.intradayDate && state.minuteTimelineData?.pool?.some(row => row.code === code);
  const codes = state.minuteCompareCodes ||= [];
  if (!available) return;
  if (codes.includes(code)) return state.minuteComparisons?.get(code)?.ready;
  state.minuteHiddenCodes?.delete(code);
  codes.push(code);
  const sectors = loadMinuteSectorCatalog();
  updateURL();
  await Promise.all([loadMinuteComparisons([code]), sectors]);
}

function clearMinuteStocks(update = true) {
  (state.minuteCompareCodes || []).forEach(code => state.requests[`minute-compare-${code}`]?.abort());
  state.minuteCompareCodes = [];
  state.minuteComparisons = new Map();
  state.minuteHiddenCodes = new Set();
  loadMinuteSectorCatalog();
  state.minuteCursorSlot = 0;
  setMinuteChartHover();
  if (update) {
    updateURL();
    refreshMinuteComparisonChart();
  }
}

function excludeMinuteStock(code, hide = false) {
  const hidden = state.minuteHiddenCodes ||= new Set();
  if (hide) hidden.add(code);
  else hidden.delete(code);
  const wasSelected = state.minuteCompareCodes?.includes(code);
  state.minuteCompareCodes = (state.minuteCompareCodes || []).filter(value => value !== code);
  const entry = state.minuteComparisons?.get(code);
  state.requests[`minute-compare-${code}`]?.abort();
  if (!hide || !entry?.data?.points.length) {
    state.minuteComparisons?.delete(code);
  } else if (entry.loading) {
    state.minuteComparisons.set(code, {loading: false, data: entry.data});
  }
  const sectors = wasSelected ? loadMinuteSectorCatalog() : null;
  updateURL();
  refreshMinuteComparisonChart();
  return sectors;
}

async function requestMinuteData(day, code, channel, current = () => true, {selected = false, onCache} = {}) {
  const matchedDetail = state.minuteMatchDetails?.get(code);
  if (matchedDetail?.date === day) {
    const liveCheck = !selected && state.meta?.live?.today === day && matchedDetail.status === "partial";
    if (state.meta?.capabilities?.edit_tags !== true || !(liveCheck || selected && minuteArchiveIncomplete(matchedDetail, day))) return matchedDetail;
    // A matched ST or Beijing stock is not accepted by the ordinary stock picker.
    if (!state.intradayData?.rows.some(row => row.code === code)) {
      onCache?.(matchedDetail);
      await request("/api/intraday/comparison/collect", channel, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: day, code})});
      if (!current()) return null;
      const detail = await request(`/api/intraday/stock?${new URLSearchParams({date: day, code, cached_match: "1"})}`, channel);
      if (!detail || !current()) return null;
      state.minuteMatchDetails.set(code, detail);
      return detail;
    }
  }
  let data = await request(`/api/intraday/stock?date=${encodeURIComponent(day)}&code=${encodeURIComponent(code)}`, channel);
  if (!current()) return null;
  if ((data?.needs_collection || data?.needs_refresh) && state.meta?.capabilities?.edit_tags === true) {
    const completeSelection = selected && minuteArchiveIncomplete(data, day);
    if (/^(?:00|60|300|301)/.test(code) && data?.stock?.boards) {
      if (data.provisional && !completeSelection && minuteTimelineLiveBackground(day)) return data;
      if (!data.provisional && !completeSelection && state.meta.minute_backfill_dates?.includes(day) &&
          (data.status !== "ok" || !data.needs_collection)) return data;
    }
    if (completeSelection) onCache?.(data);
    data = await request("/api/intraday/collect", channel, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: day, code})});
  }
  if (current() && matchedDetail?.date === day && data?.status === "ok") state.minuteMatchDetails.set(code, data);
  return data;
}

function minuteArchiveIncomplete(data, day) {
  if (data?.date === day && data.needs_collection && data.auction?.retryable) return true;
  const today = state.meta?.live?.today;
  const ended = data?.session_ended ?? (data && !data.provisional && (!today || day < today));
  return data?.date === day && ended &&
    (data.status === "partial" || data.status === "missing");
}

async function refreshMinuteBrokenPool() {
  if (!state.intradayData?.broken_pool?.needs_collection || state.meta?.capabilities?.edit_tags !== true) return;
  const day = state.intradayDate, generation = state.intradayGeneration;
  if (state.minuteBrokenRequest?.day === day && state.minuteBrokenRequest.generation === generation) return;
  const entry = state.minuteBrokenRequest = {day, generation};
  const current = () => state.tab === "intraday" && state.intradayDate === day && state.intradayGeneration === generation && state.minuteBrokenRequest === entry;
  try {
    const data = await request("/api/intraday/broken-pool", "minute-broken-pool", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: day})});
    if (!data || !current()) return;
    const list = $("minute-stock-list"), top = list.scrollTop, focused = document.activeElement?.dataset?.minuteCompare;
    state.intradayData = data;
    renderMinuteList();
    list.scrollTop = top;
    if (focused) list.querySelector(`[data-minute-compare="${focused}"]`)?.focus({preventScroll: true});
    const pool = data.broken_pool;
    const status = pool?.needs_collection
      ? (pool.fetched_at ? `炸板名单暂未更新，保留 ${pool.fetched_at.slice(11, 19)} 的记录。` : "暂未获取到当天的炸板名单。")
      : "已采集的数据可离线查看。";
    $("minute-scope").textContent = `${data.scope_note} ${status}`;
    const detail = minuteSingleDetail();
    const row = detail && data.rows.find(row => row.code === detail.stock.code);
    if (row && !detail.stock.boards) {
      detail.stock.stock_type = row.stock_type;
      renderMinuteChartHeading();
    }
  } catch (error) {
    if (current()) $("minute-scope").textContent = `${state.intradayData.scope_note} 破板名单暂未更新，保留已有缓存，可点击刷新数据重试。`;
  } finally {
    if (state.minuteBrokenRequest === entry) state.minuteBrokenRequest = null;
  }
}

function recordMinuteData(data) {
  if (data.date !== state.intradayDate || !state.intradayData) return;
  const rows = state.intradayData.rows, row = rows.find(r => r.code === data.stock.code);
  const changed = row && (row.status !== data.status || row.point_count !== data.points.length);
  if (row) { row.status = data.status; row.point_count = data.points.length; }
  state.intradayData.ready = rows.filter(r => r.status === "ok").length;
  state.intradayData.partial = rows.filter(r => r.status === "partial").length;
  $("minute-coverage").textContent = `主板及创业板 ${state.intradayData.total} 只 · 已缓存 ${state.intradayData.ready} 只完整分时${state.intradayData.partial ? ` · ${state.intradayData.partial} 只部分数据` : ""} · 未缓存按需采集`;
  if (!state.minuteHiddenCodes?.has(data.stock.code)) {
    const background = data.provisional && data.stock.boards && minuteTimelineLiveBackground(data.date);
    const status = data.status === "ok" ? "已采集" : data.status === "partial" ? "部分数据" : data.status === "halted" ? "全天停牌" : background ? "待后台采集" : "读取失败，可重选";
    $("minute-stock-list").querySelectorAll(`[data-minute-status="${data.stock.code}"]`).forEach(label => { label.textContent = status; });
  }
  if (changed && !state.minuteTimelineCollecting && !state.minuteLiveRefreshing && state.minuteTimelineData?.date === data.date && state.minuteTimelineData.pool?.some(stock => stock.code === data.stock.code)) loadMinuteTimeline({quiet: true});
}

async function refreshVisibleMinuteData() {
  const day = state.intradayDate;
  if (state.tab !== "intraday" || state.intradayPane === "compare" || document.hidden ||
      state.minuteLiveRefreshing || state.minuteTimelineCollecting || !day) return;
  const today = state.meta?.live?.enabled && day === state.meta.live.today;
  const backfill = minuteTimelineBackfillEnabled(day);
  if (state.meta?.capabilities?.edit_tags === true && state.minuteSectorCatalog) {
    // Follow the sector provider's own retry interval, even when stock charts are complete.
    const delay = today && state.meta.live.polling ? 55000 : 600000;
    for (const code of state.minuteSectorCodes || []) {
      const entry = state.minuteSectorComparisons.get(code);
      if (entry && !entry.loading && entry.data?.status !== "ok" && Date.now() - entry.checkedAt >= delay) loadMinuteSector(code);
    }
  }
  const timeline = state.minuteTimelineData?.date === day ? state.minuteTimelineData : null;
  const pendingBackfill = backfill && (!timeline?.coverage || timeline.provisional || minuteTimelinePending(timeline.coverage) > 0);
  const pendingSealTimes = today && timeline?.time_coverage?.missing;
  const selectedIncomplete = state.meta?.capabilities?.edit_tags === true ? (state.minuteCompareCodes || []).filter(code => {
    const entry = state.minuteComparisons?.get(code);
    const historical = !state.meta?.live?.today || day < state.meta.live.today;
    return !entry?.loading && (minuteArchiveIncomplete(entry?.data, day) || (historical && entry?.error && !entry.data));
  }) : [];
  const refreshPool = pendingBackfill || today && (!backfill || pendingSealTimes || state.minuteCompareCodes?.length);
  updateMinuteTimelineLiveStatus();
  if (!refreshPool && !selectedIncomplete.length) return;
  const refreshKey = `${day}|${$("minute-timeline-exclude-gem").checked !== false}`;
  if (state.minuteLiveRefreshKey === refreshKey && Date.now() - (state.minuteLiveRefreshedAt || 0) < 60000) return;
  const generation = state.intradayGeneration;
  const current = () => state.tab === "intraday" && state.intradayPane !== "compare" && !document.hidden && day === state.intradayDate && generation === state.intradayGeneration;
  const timelineEnabled = minuteTimelineLiveEnabled(), excludeGem = $("minute-timeline-exclude-gem").checked !== false;
  const collectPoolInPage = timelineEnabled && !minuteTimelineLiveBackground(day);
  const scopeCurrent = () => current() && (!(timelineEnabled || pendingBackfill) || excludeGem === ($("minute-timeline-exclude-gem").checked !== false));
  const status = collectPoolInPage ? {date: day, key: refreshKey, running: true, done: 0, total: 0, failed: 0} : null;
  if (status) { state.minuteTimelineLiveStatus = status; $("minute-timeline-progress").hidden = true; }
  state.minuteLiveRefreshing = true;
  state.minuteLiveRefreshKey = refreshKey;
  state.minuteLiveRefreshedAt = Date.now();
  updateMinuteTimelineControls();
  try {
    if (selectedIncomplete.length) await loadMinuteComparisons(selectedIncomplete);
    if (!refreshPool || !current()) return;
    const overview = await request(`/api/intraday?date=${encodeURIComponent(day)}&picker=1`, "minute-live-overview");
    if (!overview || !current()) return;
    state.intradayData = overview;
    loadMinuteTagGroups();
    state.minuteComparisons ||= new Map();
    updateMinuteDateNavigation();
    const listScroll = $("minute-stock-list").scrollTop;
    renderMinuteList();
    $("minute-stock-list").scrollTop = listScroll;
    if (overview.broken_pool?.needs_collection) refreshMinuteBrokenPool();
    if (collectPoolInPage) await loadMinuteTimeline({quiet: true});
    if (!scopeCurrent()) return;
    const pool = collectPoolInPage && state.minuteTimelineData?.date === day ? state.minuteTimelineData.pool || [] : [];
    const poolCodes = new Set(pool.map(stock => stock.code));
    const codes = new Set([...(today ? state.minuteCompareCodes || [] : []), ...poolCodes]);
    selectedIncomplete.forEach(code => codes.delete(code));
    const queue = [...codes];
    if (status) { status.total = queue.length; updateMinuteTimelineLiveStatus(); }
    const collect = async () => {
      while (queue.length && scopeCurrent()) {
        const code = queue.shift();
        const selected = () => scopeCurrent() && !state.minuteComparisons.get(code)?.loading &&
          (state.minuteCompareCodes?.includes(code) || poolCodes.has(code) && minuteTimelineLiveEnabled());
        try {
          if (!selected()) continue;
          const data = await requestMinuteData(day, code, `minute-live-${code}`, selected);
          if (!data || !selected()) continue;
          if (!data.points.length) { if (status) status.failed++; continue; }
          if (status && data.refresh_error) status.failed++;
          const existing = state.minuteComparisons.get(code)?.data;
          if (existing?.fetched_at && data.fetched_at < existing.fetched_at) continue;
          recordMinuteData(data);
          if (state.minuteCompareCodes?.includes(code)) state.minuteComparisons.set(code, {loading: false, data});
        } catch {
          if (selected()) {
            if (status) status.failed++;
          }
        } finally {
          if (status && scopeCurrent()) { status.done++; updateMinuteTimelineLiveStatus(); }
        }
      }
    };
    await Promise.all(Array.from({length: Math.min(3, queue.length)}, collect));
    if (scopeCurrent()) {
      refreshMinuteComparisonChart();
      if (!backfill || pendingBackfill || pendingSealTimes) await loadMinuteTimeline({quiet: true});
    }
  } catch {
    if (current()) $("minute-data-note").textContent += " · 自动刷新未完成，1 分钟后重试";
    if (status && current()) status.failed++;
  } finally {
    state.minuteLiveRefreshing = false;
    if (status) { status.running = false; status.checkedAt = new Date().toISOString(); }
    updateMinuteTimelineControls();
  }
}

function minuteTimelineLiveEnabled() {
  return state.tab === "intraday" && state.meta?.capabilities?.edit_tags === true &&
    state.meta?.live?.polling === true && state.intradayDate === state.meta.live.today && !minuteTimelineBackfillEnabled();
}

function minuteTimelineLiveBackground(day = state.intradayDate) {
  const live = state.meta?.live;
  return state.meta?.minute_live_background === true && live?.polling === true && day === live.today;
}

function minuteTimelineBackfillEnabled(day = state.intradayDate) {
  return state.meta?.capabilities?.edit_tags === true && state.meta.minute_backfill_dates?.includes(day) === true;
}

function minuteTimelinePending(coverage) {
  return coverage.total - coverage.analyzed + (coverage.partial || 0);
}

function updateMinuteTimelineLiveStatus() {
  const label = $("minute-timeline-live-status"), day = state.intradayDate, live = state.meta?.live;
  const backfill = minuteTimelineBackfillEnabled(day), today = live?.enabled && day === live.today;
  label.hidden = !(state.tab === "intraday" && state.meta?.capabilities?.edit_tags === true && (backfill || today));
  if (label.hidden) return;
  const timeline = state.minuteTimelineData?.date === day ? state.minuteTimelineData : null;
  if (backfill) {
    const coverage = timeline?.coverage;
    if (!coverage || timeline.provisional) {
      label.textContent = "后台自动补采 · 正在读取收盘涨停池的分时覆盖";
      return;
    }
    const pending = minuteTimelinePending(coverage);
    label.textContent = pending
      ? `后台自动补采 · 已完整缓存 ${coverage.total - pending} / ${coverage.total} 只 · ${pending} 只待补齐`
      : coverage.total ? `交易时段分时已补齐 · ${coverage.total} 只股票均有完整分时` : "收盘涨停池内没有待补采的股票";
    return;
  }
  const clock = new Date().toLocaleTimeString("en-GB", {timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
  if (minuteTimelineLiveBackground(day)) {
    const coverage = timeline?.coverage;
    const progress = coverage?.total ? ` · ${coverage.analyzed} / ${coverage.total} 只已有分时` : "";
    label.textContent = `后台每分钟自动采集${progress}${clock >= "15:00" ? " · 等待收盘涨停池确认" : ""}`;
    return;
  }
  if (clock >= "15:00") { label.textContent = "等待收盘涨停池确认 · 确认后后台自动补齐分时"; return; }
  if (!live.polling) { label.textContent = "等待当日交易数据 · 盘中每分钟自动获取"; return; }
  const key = `${day}|${$("minute-timeline-exclude-gem").checked !== false}`;
  const status = state.minuteTimelineLiveStatus?.key === key ? state.minuteTimelineLiveStatus : null;
  const stamp = status?.checkedAt ? new Date(status.checkedAt).toLocaleTimeString("zh-CN", {timeZone: "Asia/Shanghai", hour12: false}) : "";
  label.textContent = `盘中每分钟自动获取${status?.running ? ` · 正在更新 ${status.done} / ${status.total} 只` : stamp ? ` · 最近检查 ${stamp}${status.failed ? " · 部分未更新，下分钟重试" : ""}` : ""}`;
}

function minuteDisplayPoint(data, point) {
  const match = data.auction?.points?.find(p => p.time === "09:25");
  if (point.time === "09:30" && data.auction?.rounded_opening) return {...point, volume: 0, amount: 0};
  const opening = data.minute_grid === "tdx_interval_end"
    ? point.time === "09:31" && Math.round(point.open_price * 100) === Math.round(match?.price * 100)
    : point.time === "09:30";
  if (opening && match && point.volume >= match.volume && point.amount + 0.1 >= match.amount) {
    return {...point, volume: Math.max(0, point.volume - match.volume), amount: Math.max(0, point.amount - match.amount)};
  }
  return point;
}

function openMinuteMatchPair(day, source, peer) {
  clearMinuteStocks(false);
  state.minuteMatchDate = day;
  state.minuteCompareCodes = [...new Set([source, peer])];
  $("minute-compare-search").value = "";
  setIntradayPane("mainboard", false);
  const loading = loadIntraday({day});
  $("intraday-mainboard-tab").focus({preventScroll: true});
  $("intraday-tabs").scrollIntoView({block: "start"});
  return loading;
}

async function loadIntraday({day = state.intradayDate || ""} = {}) {
  stopMinuteTimelineCollection(false);
  state.requests["minute-tag-groups"]?.abort();
  state.minuteDateCards = null;
  renderMinuteTagGroups(new Map(), "正在读取当日标签…");
  renderMinuteBoardGroups([], "正在读取涨停梯队…");
  state.minuteMatchDetails = new Map();
  closeMinuteTimelineStockPickers();
  state.minuteTimelineData = null;
  $("minute-timeline-list").innerHTML = loadingHTML();
  $("minute-timeline-coverage").textContent = "正在读取当日股票节点…";
  updateMinuteTimelineControls();
  const generation = state.intradayGeneration = (state.intradayGeneration || 0) + 1;
  state.minuteCursorSlot = 0;
  state.minuteChartFocusCode = "";
  Object.keys(state.requests).filter(channel => channel.startsWith("minute-compare-") || channel.startsWith("minute-sector-")).forEach(channel => state.requests[channel]?.abort());
  state.minuteComparisons = new Map();
  state.minuteSectorComparisons = new Map();
  state.minuteSectorCatalog = null;
  $("minute-sector-panel").hidden = !state.minuteCompareCodes?.length;
  $("minute-sector-count").textContent = "—";
  $("minute-sector-note").hidden = true;
  $("minute-sector-note").textContent = "";
  $("minute-sector-list").innerHTML = loadingHTML();
  updateMinuteSectorSelection();
  state.minuteChartScale = null;
  $("minute-compare-clear").disabled = true;
  $("minute-compare-legend").hidden = true;
  state.intradayDate = day;
  updateMinuteDateNavigation();
  setView("intraday");
  setMinuteChartHover();
  $("minute-stock-list").setAttribute("aria-busy", "true");
  $("minute-stock-list").innerHTML = loadingHTML();
  $("minute-chart").innerHTML = loadingHTML();
  $("minute-chart").setAttribute("aria-busy", "true");
  $("minute-chart").setAttribute("data-loading-label", "正在读取分时…");
  $("minute-stock-history").disabled = false;
  $("minute-stock-title").textContent = "正在读取分时";
  $("minute-stock-shareholder-icon").innerHTML = "";
  $("minute-stock-code").textContent = "";
  renderMinuteProfile({}, true);
  $("minute-stock-boards").hidden = true;
  $("minute-quote").hidden = true;
  $("minute-stock-history").hidden = true;
  $("minute-data-note").hidden = true;
  $("minute-hover").textContent = "";
  $("minute-data-note").textContent = "";
  try {
    const data = await request(`/api/intraday?${day ? `date=${encodeURIComponent(day)}&` : ""}picker=1`, "intraday");
    if (!data || state.tab !== "intraday" || generation !== state.intradayGeneration) return;
    state.intradayData = data;
    state.intradayDate = data.date || "";
    updateMinuteDateNavigation();
    $("minute-coverage").textContent = `主板及创业板 ${data.total} 只 · 已缓存 ${data.ready} 只完整分时${data.partial ? ` · ${data.partial} 只部分数据` : ""} · 未缓存按需采集`;
    $("minute-scope").textContent = `${data.scope_note} 已采集的数据可离线查看。`;
    const catalogCodes = new Set(data.rows.map(row => row.code));
    const outsideCatalog = [...minutePinnedCodes()].filter(code => !catalogCodes.has(code));
    const waitForTimeline = outsideCatalog.length > 0;
    const needsGEMPool = $("minute-timeline-exclude-gem").checked !== false &&
      outsideCatalog.some(code => /^(300|301)/.test(code));
    // Validate linked chart selections without changing the timeline's local filter.
    const comparisonPool = needsGEMPool
      ? request(minuteTimelineURL(state.intradayDate, false), "minute-compare-pool").catch(() => null)
      : null;
    if (waitForTimeline) await loadMinuteTimeline();
    const unfiltered = await comparisonPool;
    if (state.tab !== "intraday" || generation !== state.intradayGeneration) return;
    const timelinePool = [...(state.minuteTimelineData?.pool || []), ...(unfiltered?.pool || [])];
    const availableCodes = new Set([...catalogCodes, ...timelinePool.map(row => row.code)]);
    if (state.minuteMatchDate === state.intradayDate) {
      // A match may be outside the ordinary mainboard picker, but already has dated minute data.
      const extraCodes = [...minutePinnedCodes()].filter(value => !catalogCodes.has(value));
      const details = await Promise.all(extraCodes.map(value =>
        request(`/api/intraday/stock?date=${encodeURIComponent(state.intradayDate)}&code=${encodeURIComponent(value)}&cached_match=1`, `minute-match-${value}`)
      ));
      if (state.tab !== "intraday" || generation !== state.intradayGeneration) return;
      for (const detail of details.filter(Boolean)) {
        state.minuteMatchDetails.set(detail.stock.code, detail);
        availableCodes.add(detail.stock.code);
      }
    }
    state.minuteCompareCodes = [...new Set(state.minuteCompareCodes || [])].filter(value => availableCodes.has(value));
    state.minuteHiddenCodes = new Set([...(state.minuteHiddenCodes || [])].filter(value => availableCodes.has(value)));
    const sectors = loadMinuteSectorCatalog();
    renderMinuteList();
    $("minute-stock-list").setAttribute("aria-busy", "false");
    loadMinuteTagGroups();
    updateURL({replace: true});
    const charts = loadMinuteComparisons(state.minuteCompareCodes || []);
    await Promise.all([charts, sectors, waitForTimeline ? null : loadMinuteTimeline()]);
  } catch (error) {
    if (state.tab === "intraday" && generation === state.intradayGeneration) {
      showError(error, () => loadIntraday({day}));
      $("minute-coverage").textContent = "本地分时数据暂未读取成功";
      renderMinuteTagGroups(new Map(), "当日标签暂未读取");
      renderMinuteBoardGroups([], "当日梯队暂未读取");
      $("minute-stock-list").innerHTML = emptyHTML("读取失败", "请点击重新加载。");
      if (!state.minuteSectorCatalog) $("minute-sector-list").innerHTML = emptyHTML("板块目录暂未读取", "请使用上方的刷新数据重试。");
      $("minute-stock-title").textContent = "读取失败";
      $("minute-chart").setAttribute("aria-busy", "false");
      $("minute-chart").innerHTML = emptyHTML("分时查询未完成", error.message);
    }
  } finally {
    if (generation === state.intradayGeneration) {
      $("minute-stock-list").setAttribute("aria-busy", "false");
      if (state.tab === "intraday" && state.intradayData?.date === state.intradayDate) refreshMinuteBrokenPool();
      if (minuteTimelineLiveEnabled()) refreshVisibleMinuteData();
    }
  }
}


function minuteSingleDetail() {
  const codes = state.minuteCompareCodes || [];
  return codes.length === 1 ? state.minuteComparisons?.get(codes[0])?.data : null;
}

function minuteProfileStock() {
  const codes = state.minuteCompareCodes || [];
  const hover = state.minuteChartHoverCode;
  const code = hover && !hover.startsWith("sector:") ? hover : state.minuteChartFocusCode || (codes.length === 1 ? codes[0] : "");
  return code && !code.startsWith("sector:") ?
    minuteChartDetail(code)?.stock || state.intradayData?.rows.find(row => row.code === code) : null;
}

function renderMinuteChartHeading() {
  const codes = state.minuteCompareCodes || [], focus = state.minuteChartFocusCode || "";
  const stock = minuteProfileStock();
  const sectors = state.minuteSectorCodes || [];
  const singleSector = !codes.length && sectors.length === 1;
  const sectorCode = focus.startsWith("sector:") ? focus.slice(7) : singleSector ? sectors[0] : "";
  const sector = sectorCode ? state.minuteSectorComparisons?.get(sectorCode) : null;
  const member = sector?.data?.stock || sector?.member;
  const singleStockDetail = minuteSingleDetail();
  const display = singleStockDetail || (singleSector ? sector?.data : null);
  const focusOnSector = Boolean(singleStockDetail && focus.startsWith("sector:"));
  $("minute-profile-hint").hidden = Boolean(stock || sectorCode);
  $("minute-stock-title").textContent = stock?.name || sector?.data?.stock.name || sector?.name || (!codes.length && sectors.length ? "板块指数分时" : "分时走势");
  const icon = $("minute-stock-shareholder-icon"), button = icon.firstElementChild;
  if (!stock) icon.innerHTML = "";
  else if (button?.dataset.shareholderCode !== stock.code || button.dataset.shareholderDate !== state.intradayDate) {
    icon.innerHTML = renderShareholderIcon(stock, state.intradayDate);
  }
  $("minute-stock-code").textContent = stock?.code || (sectorCode ? [sectorCode, minuteSectorProvider(member), minuteSectorCategory(member) || "板块指数"].filter(Boolean).join(" · ") : "");
  $("minute-stock-boards").hidden = !stock?.boards && stock?.stock_type !== "broken";
  $("minute-stock-boards").textContent = stock?.boards ? `${stock.boards} 板` : stock?.stock_type === "broken" ? "破板" : "";
  $("minute-stock-history").hidden = !stock || !minuteChartDetail(stock.code);
  renderMinuteProfile(stock || {}, !stock);
  const last = display?.points.at(-1);
  const quote = $("minute-quote");
  quote.hidden = !last;
  quote.classList.toggle("is-sector-focused", focusOnSector);
  if (last) {
    const pct = (last.price / display.previous_close - 1) * 100;
    const direction = pct >= 0 ? "minute-up" : "minute-down";
    const basis = display.reference_basis || (singleSector ? "该板块指数上一交易日收盘点位" : "当日收盘价和涨幅推算");
    const turnover = singleSector ? "" : `<small>成交 ${numberValue(display.points.reduce((sum, point) => sum + point.amount, 0) / 100000000, 2)} 亿元</small>`;
    quote.innerHTML = `<strong class="${direction}">${numberValue(last.price, 2)}${singleSector ? " 点" : ""}</strong><span class="${direction}">${minutePercentLabel(pct)}</span><small title="${escapeHTML(basis)}">昨收参考 ${numberValue(display.previous_close, 2)}</small>${turnover}`;
  }
  const note = $("minute-data-note");
  note.hidden = !display || focusOnSector;
  note.textContent = display ? [display.source || (singleSector ? minuteSectorProvider(member) : "本地分时档案"), display.note,
    display.reference_basis?.includes("未校正除权") ? "涨幅按前交易日分时收盘参考，除权日可能有差异" : "",
    display.fetched_at ? `采集于 ${display.fetched_at.slice(0, 19).replace("T", " ")}（北京时间）` : "",
    display.provisional && !display.session_ended ? "每分钟刷新，收盘前数据可能变化" : "",
    display.refresh_error ? "本次采集未完成，保留上次分时并自动重试" : ""].filter(Boolean).join(" · ") : "";
}

function setMinuteChartHover(code = "") {
  if (code === (state.minuteChartHoverCode || "")) return;
  const previousStockCode = minuteProfileStock()?.code;
  const chart = $("minute-chart");
  for (const [container, attribute] of [
    [chart, "data-minute-price-code"], [chart, "data-minute-volume-row"], [$("minute-stock-list"), "data-compare-row"],
    [$("minute-sector-list"), "data-sector-row"]
  ]) {
    container.querySelectorAll(`[${attribute}].is-chart-hovered`).forEach(node => node.classList.remove("is-chart-hovered"));
    if (code) container.querySelector(`[${attribute}="${code}"]`)?.classList.add("is-chart-hovered");
  }
  state.minuteChartHoverCode = code;
  if (minuteProfileStock()?.code !== previousStockCode) renderMinuteChartHeading();
}

function applyMinutePriceFocus() {
  const layer = $("minute-chart").querySelector(".minute-price-lines");
  if (!layer) return;
  const groups = new Map([...layer.children].map(group => [group.dataset.minuteSeriesCode, group]));
  const focused = groups.get(state.minuteChartFocusCode);
  layer.classList.toggle("has-chart-focus", Boolean(focused));
  const ordered = [];
  for (const {detail} of state.minuteChartScale.priceSeries) {
    const group = groups.get(detail.stock.code);
    group.classList.toggle("is-chart-focused", group === focused);
    if (group !== focused) ordered.push(group);
  }
  if (focused) ordered.push(focused);
  layer.append(...ordered);
}

function setMinuteChartFocus(code = "") {
  if (code === (state.minuteChartFocusCode || "")) return;
  state.minuteChartFocusCode = code;
  applyMinutePriceFocus();
  renderMinuteChartHeading();
  const list = $("minute-stock-list");
  const rowSelector = `[data-compare-row="${code}"]`;
  list.style.removeProperty("--minute-focus-tail");
  if ($("minute-compare-search").value.trim()) renderMinuteList();
  else {
    list.querySelector(".is-chart-focused")?.classList.remove("is-chart-focused");
    list.querySelector(rowSelector)?.classList.add("is-chart-focused");
  }
  const row = code && list.querySelector(rowSelector);
  if (!row) return;
  const padding = parseFloat(getComputedStyle(list).paddingTop);
  const top = list.scrollTop + row.getBoundingClientRect().top - list.getBoundingClientRect().top - list.clientTop - padding;
  list.scrollTop = top;
  if (list.scrollTop < top - 1) {
    // A short filtered list needs enough room below its final row to align the selected stock.
    const remaining = list.lastElementChild.getBoundingClientRect().bottom - row.getBoundingClientRect().top;
    list.style.setProperty("--minute-focus-tail", `${Math.ceil(list.clientHeight - remaining)}px`);
    list.scrollTop = top;
  }
}

function minutePercentLabel(percent) {
  return `${percent > 0 ? "+" : ""}${numberValue(percent, 2)}%`;
}

function minuteSlotLabel(slot, hasStocks = true) {
  if (slot === 0) return hasStocks ? "09:25 / 09:30" : "09:30";
  if (slot === 120) return "11:30 / 13:00";
  const minute = slot < 120 ? 570 + slot : 660 + slot;
  return `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
}

function minutePriceHit(px, py, scaleX, scaleY) {
  const radius = 7, left = px - radius / scaleX, right = px + radius / scaleX;
  let hit = null, bestDistance = radius * radius;
  // Use the plotted segments, including the vertical connection at the open.
  for (const {detail, vertices} of state.minuteChartScale.priceSeries) {
    for (let index = 0; index < vertices.length; index++) {
      const end = vertices[index], start = end.move ? end : vertices[index - 1];
      if (start.x > right) break;
      if (end.x < left) continue;
      const ax = (start.x - px) * scaleX, ay = (start.y - py) * scaleY;
      const dx = (end.x - start.x) * scaleX, dy = (end.y - start.y) * scaleY;
      const lengthSquared = dx * dx + dy * dy;
      const progress = lengthSquared ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / lengthSquared)) : 1;
      const distance = (ax + dx * progress) ** 2 + (ay + dy * progress) ** 2;
      if (distance < bestDistance || (distance === bestDistance && (!hit || hit.code !== state.minuteChartFocusCode))) {
        hit = {code: detail.stock.code, point: progress < 0.5 ? start : end};
        bestDistance = distance;
      }
    }
  }
  return hit;
}

function minuteChartPointer(event) {
  const svg = event.target.closest(".minute-svg,.minute-volume-svg"), scale = state.minuteChartScale;
  if (!svg || !scale) return null;
  const rect = svg.getBoundingClientRect(), px = (event.clientX - rect.left) / rect.width * 1000;
  const py = (event.clientY - rect.top) / rect.height * 335;
  const hit = svg.matches(".minute-svg") && py >= 21 && py <= 305 ? minutePriceHit(px, py, rect.width / 1000, rect.height / 335) : null;
  return {slot: hit?.point.slot ?? scale.slotAt(px), hit};
}

function minuteChartHTML(series) {
  const left = 70, right = 960, width = right - left;
  const x = slot => left + slot / 240 * width;
  const hasStocks = series.some(({detail}) => detail.kind !== "sector");
  const hasSectors = series.some(({detail}) => detail.kind === "sector");
  const percent = (price, detail) => (price / detail.previous_close - 1) * 100;
  const extent = series.reduce((largest, {detail}) => {
    const points = [...detail.points, ...(detail.auction?.points || [])];
    return points.reduce((max, point) => Math.max(max, Math.abs(percent(point.price, detail))), largest);
  }, 1) * 1.08;
  const y = change => 28 + (extent - change) / (2 * extent) * 270;
  const linePoints = detail => {
    const vertices = [];
    const opening = detail.auction?.points?.at(-1);
    let previous = null;
    if (opening) {
      vertices.push({x: x(0), y: y(percent(opening.price, detail)), slot: 0, time: "09:25", move: true});
      previous = 0;
    }
    for (const point of detail.points) {
      if (!Number.isFinite(point.price)) { previous = null; continue; }
      vertices.push({x: x(point.slot), y: y(percent(point.price, detail)), slot: point.slot, time: point.time, move: previous === null || point.slot - previous > 1});
      previous = point.slot;
    }
    return vertices;
  };
  const path = points => points.map(point => `${point.move ? "M" : "L"}${point.x.toFixed(2)},${point.y.toFixed(2)}`).join(" ");
  const priceSeries = series.map(item => ({...item, vertices: linePoints(item.detail)}));
  state.minuteChartScale = {x, slotAt: px => Math.max(0, Math.min(240, Math.round((px - left) / width * 240))), priceSeries, hasStocks};
  const axes = Array.from({length: 5}, (_, index) => {
    const pct = extent * (1 - index / 2), yy = y(pct);
    return `<line x1="${left}" y1="${yy}" x2="${right}" y2="${yy}" class="${index === 2 ? "minute-reference" : "minute-grid"}"/><text x="60" y="${yy + 4}" text-anchor="end">${minutePercentLabel(pct)}</text>`;
  }).join("");
  const sharedScale = state.minuteVolumeScale !== "individual";
  const volumes = series.filter(({detail}) => minuteVolumeAvailable(detail)).map(({detail, color}) => {
    const points = detail.points.map(point => minuteDisplayPoint(detail, point)).filter(point => Number.isFinite(point.volume));
    const auction = minutePointAt(detail, 0, "09:25");
    const opening = points[0]?.slot === 0 ? points[0].volume : 0;
    return {detail, color, points, auction, opening, maximum: points.reduce((max, point) => Math.max(max, point.volume), Math.max(1, opening + (auction?.volume || 0)))};
  });
  const commonMax = volumes.reduce((max, item) => Math.max(max, item.maximum), 1);
  const volume = volumes.map(({detail, color, points, auction, opening, maximum}) => {
    const stock = detail.stock, kind = detail.kind === "sector" ? minuteSectorCategory(stock) || "板块指数" : stock.code;
    const maxVolume = sharedScale ? commonMax : maximum;
    const height = value => value / maxVolume * 86;
    const bar = (slot, value, base = 0, auction = false) => `<rect x="${(x(slot) - 1.4).toFixed(2)}" y="${(94 - height(value + base)).toFixed(2)}" width="2.8" height="${height(value).toFixed(2)}" class="${auction ? "minute-auction-volume" : "minute-volume-bar"}" data-volume-code="${escapeHTML(stock.code)}" style="fill:${color}"/>`;
    const bars = points.map(point => bar(point.slot, point.volume)).join("");
    const match = auction ? bar(0, auction.volume, opening, true) : "";
    const last = minuteDisplayPoint(detail, detail.points.at(-1));
    const reading = Number.isFinite(last.volume) ? `${numberValue(last.volume / 100)} 手` : "该分钟缺失";
    return `<div class="minute-volume-row" data-minute-volume-row="${escapeHTML(stock.code)}" data-volume-max="${maxVolume}" style="--volume-color:${color}">
      <div class="minute-volume-heading"><span class="minute-volume-stock" title="${escapeHTML(stock.name)} ${escapeHTML(kind)}"><i style="background:${color}"></i>${escapeHTML(stock.name)}<small>${escapeHTML(kind)}</small></span><span data-volume-reading>${escapeHTML(last.time)} · ${reading}</span></div>
      <div class="minute-volume-limit">刻度上限 ${numberValue(maxVolume / 100)} 手</div>
      <svg viewBox="0 0 1000 100" preserveAspectRatio="none" class="minute-volume-svg" role="img" aria-label="${escapeHTML(stock.name)} ${escapeHTML(kind)}的分钟成交量，${sharedScale ? "统一" : "各自"}刻度">
        <line x1="${left}" x2="${right}" y1="94" y2="94" class="minute-grid"/><line x1="${x(120)}" x2="${x(120)}" y1="0" y2="94" class="minute-grid"/>${bars}${match}<line class="minute-volume-cursor" x1="${left}" x2="${left}" y1="0" y2="94" hidden/>
      </svg></div>`;
  }).join("");
  const lines = priceSeries.map(({detail, color, dash, vertices}) => {
    const code = escapeHTML(detail.stock.code);
    return `<g data-minute-series-code="${code}"><path d="${path(vertices)}" class="minute-compare-line" data-minute-price-code="${code}" stroke="${color}"${dash ? ` stroke-dasharray="${dash}"` : ""}/></g>`;
  }).join("");
  const ticks = [0, 60, 120, 180, 240].map(slot => `<text x="${x(slot)}" y="324" text-anchor="middle">${minuteSlotLabel(slot, hasStocks)}</text>`).join("");
  const volumeChart = volume ? `<div class="minute-volume-toolbar"><span>成交量 / 手</span>${volumes.length > 1 ? `<div class="minute-volume-modes" role="group" aria-label="成交量刻度"><button type="button" data-minute-volume-scale="shared" aria-pressed="${sharedScale}" title="相同柱高代表相同手数">统一刻度</button><button type="button" data-minute-volume-scale="individual" aria-pressed="${!sharedScale}" title="各行独立缩放，便于查看量能变化，柱高不直接比较手数">各自刻度</button></div>` : ""}</div>${volume}<div class="minute-volume-times" aria-hidden="true">${[0, 120, 240].map(slot => `<span style="left:${x(slot) / 10}%">${minuteSlotLabel(slot, hasStocks)}</span>`).join("")}</div>` : "";
  const reference = hasSectors ? hasStocks ? "各股票和板块指数的" : "各板块指数的" : "各股";
  return `<svg viewBox="0 0 1000 335" class="minute-svg" tabindex="0" role="img" aria-label="${escapeHTML(series.map(item => item.detail.stock.name).join("、"))} 分时涨跌幅，按${reference}昨收计算。${hasStocks ? "09:25 与 09:30 共用开盘坐标。" : ""}使用左右方向键查看分钟。">
    ${axes}
    <line x1="${x(120)}" y1="28" x2="${x(120)}" y2="298" class="minute-grid"/><g class="minute-price-lines">${lines}</g>${ticks}
    <g id="minute-crosshair" hidden><line id="minute-cursor-line" y1="28" y2="306"/><g id="minute-cursor-time"><rect id="minute-cursor-badge" y="306" height="27" rx="4"/><text id="minute-cursor-time-text" x="0" y="324" text-anchor="middle"></text></g></g>
  </svg>${volumeChart}`;
}

function showMinuteSlot(slot, hit = null) {
  if (!$("minute-crosshair")) return;
  state.minuteCursorSlot = slot;
  const code = hit?.code || "", clock = hit?.point.time || null;
  setMinuteChartHover(code);
  const detail = code && minuteChartDetail(code);
  const point = detail && minutePointAt(detail, slot, clock);
  const time = clock || minuteSlotLabel(slot, state.minuteChartScale.hasStocks);
  const cursor = $("minute-cursor-time-text");
  cursor.textContent = time;
  $("minute-crosshair").removeAttribute("hidden");
  const x = state.minuteChartScale.x(slot);
  const half = cursor.getComputedTextLength() / 2 + 10;
  $("minute-cursor-line").setAttribute("x1", x);
  $("minute-cursor-line").setAttribute("x2", x);
  $("minute-cursor-time").setAttribute("transform", `translate(${Math.max(half + 2, Math.min(998 - half, x))} 0)`);
  $("minute-cursor-badge").setAttribute("x", -half);
  $("minute-cursor-badge").setAttribute("width", half * 2);
  const readout = $("minute-hover");
  if (point) {
    const display = minuteDisplayPoint(detail, point), sector = detail.kind === "sector";
    const pct = minutePercentLabel((point.price / detail.previous_close - 1) * 100);
    const volume = Number.isFinite(display.volume) ? `${clock === "09:25" ? "撮合量" : "成交量"} ${numberValue(display.volume / 100)} 手` : "";
    const amount = !sector && Number.isFinite(display.amount) ? `成交额 ${numberValue(display.amount / 10000, 2)} 万元` : "";
    readout.textContent = [detail.stock.name, time, `${sector ? "点位" : "价格"} ${numberValue(display.price, 2)}`, `涨跌幅 ${pct}`, volume, amount].filter(Boolean).join("　");
  } else readout.textContent = "";
  renderMinuteCompareLegend(slot, clock);
}

function minuteTimelineViewSnapshot(list) {
  const view = list.ownerDocument?.defaultView, nodes = [...list.querySelectorAll("[data-interaction-id]")];
  const anchor = view && nodes.find(node => { const box = node.getBoundingClientRect(); return box.bottom > 0 && box.top < view.innerHeight; });
  return {view, scrollY: view?.scrollY, scrollLeft: list.querySelector(".minute-day-scroll")?.scrollLeft || 0, anchorId: anchor?.dataset.interactionId, top: anchor?.getBoundingClientRect().top,
    focusId: list.ownerDocument?.activeElement?.closest(".minute-day-node")?.dataset.dayNode,
    open: new Set(nodes.filter(node => (node.matches?.(".minute-interaction-evidence") ? node : node.querySelector(".minute-interaction-evidence"))?.open).map(node => node.dataset.interactionId))};
}

function restoreMinuteTimelineView(list, snapshot) {
  const nodes = [...list.querySelectorAll("[data-interaction-id]")];
  nodes.forEach(node => { const details = node.matches?.(".minute-interaction-evidence") ? node : node.querySelector(".minute-interaction-evidence"); if (details) details.open = snapshot.open.has(node.dataset.interactionId); });
  const anchor = nodes.find(node => node.dataset.interactionId === snapshot.anchorId);
  const scroller = list.querySelector(".minute-day-scroll");
  if (scroller) scroller.scrollLeft = snapshot.scrollLeft || 0;
  if (snapshot.focusId) [...list.querySelectorAll(".minute-day-node")].find(node => node.dataset.dayNode === snapshot.focusId)?.focus({preventScroll: true});
  if (snapshot.view) snapshot.view.scrollTo({top: anchor ? snapshot.view.scrollY + anchor.getBoundingClientRect().top - snapshot.top : snapshot.scrollY, behavior: "instant"});
}

function renderMinuteTimeline({preserve = false} = {}) {
  const data = state.minuteTimelineData, list = $("minute-timeline-list");
  if (!data || data.date !== state.intradayDate) return;
  const snapshot = preserve ? minuteTimelineViewSnapshot(list) : null;
  const model = minuteTimelineDayModel(data, {group: $("minute-timeline-group").value || "all", kind: $("minute-timeline-kind").value || "all",
    exclude: state.minuteTimelineExcludeCodes || [], sort: state.minuteTimelineSort || "boards"});
  state.minuteTimelineDayModel = model;
  if (state.minuteTimelineSelectedDate !== data.date || !model.nodes.has(state.minuteTimelineSelectedNode)) state.minuteTimelineSelectedNode = null;
  if (state.minuteTimelineSelectedDate !== data.date || !model.rows.some(row => row.stock.code === state.minuteTimelineLocateCode)) state.minuteTimelineLocateCode = null;
  if (!state.minuteTimelineSelectedNode && state.minuteTimelineLocateCode) {
    const row = model.rows.find(row => row.stock.code === state.minuteTimelineLocateCode);
    state.minuteTimelineSelectedNode = (row.events.find(event => event.kind === "seal") || row.events[0])?.id || null;
  }
  state.minuteTimelineSelectedDate = data.date;
  const excludedCodes = new Set((data.pool || data.events || []).filter(stock => (state.minuteTimelineExcludeCodes || []).includes(stock.code)).map(stock => stock.code));
  const coverage = data.coverage || {total: 0, analyzed: 0, missing: 0, partial: 0};
  const gaps = minuteTimelineEvidenceGaps(data);
  $("minute-timeline-coverage").textContent = `${dateLabel(data.date)} · ${data.provisional ? "盘中暂定涨停池" : "当日收盘涨停池"} ${coverage.total} 只 · 已分析分时 ${coverage.analyzed} 只${coverage.partial ? `（${coverage.partial} 只不完整）` : ""} · 展示 ${model.rows.length} 只股票 · ${model.nodes.size} 个自身节点${excludedCodes.size ? ` · 已排除 ${excludedCodes.size} 只` : ""}${coverage.missing ? ` · ${coverage.missing} 只缺分时` : ""}${gaps.length ? ` · ${gaps.join(" · ")}` : ""}`;
  const scope = data.scope || {start_time: "09:30", exclude_st: true, exclude_gem: true};
  $("minute-timeline-scope").textContent = `09:25 起 · ST 固定屏蔽 · ${scope.exclude_gem ? "已屏蔽创业板" : "已纳入创业板"}`;
  const pitch = state.minuteTimelinePitch || 120;
  const ticks = Array.from({length: 242}, (_, slot) => {
    const label = slot === 121 ? "11:30 / 13:00" : minuteTimelineDayClock(slot);
    const seconds = pitch >= 360 ? [10, 20, 30, 40, 50] : [15, 30, 45];
    return `<span class="minute-day-tick${slot === 241 ? " is-last" : ""}" style="left:${slot * pitch}px"><time>${label}</time></span>${slot > 0 && slot < 241 ? seconds.map(second => `<span class="minute-day-second" aria-hidden="true" style="left:${(slot + second / 60) * pitch}px">${second}″</span>`).join("") : ""}`;
  }).join("");
  const evidence = [...model.nodes.values()].sort(minuteTimelineEventOrder).map(event => `<button type="button" class="minute-interaction-evidence-row" data-day-node="${escapeHTML(event.id)}"><time>${escapeHTML(event.time)}</time><strong>${escapeHTML(event.name)}</strong><span>${escapeHTML(event.label)}</span><small>${event.precision === "source" ? "来源时间" : "分钟观察"}${minuteTimelineMetric(event) ? ` · ${escapeHTML(minuteTimelineMetric(event))}` : ""}</small></button>`).join("");
  state.minuteTimelineGuideObserver?.disconnect();
  list.innerHTML = model.rows.length ? `<div class="minute-day-toolbar"><div class="minute-day-legend"><span class="day-seal">封板 / 回封</span><span class="day-break">开板</span><span class="day-volume-before">涨停前放量</span><span class="day-volume-after">涨停后放量</span><span class="day-volume-at">涨停当分钟放量</span><span class="day-rapid_up">快速涨幅</span><span class="day-rapid_down">快速跌幅</span></div><div class="minute-day-navigation"><button type="button" data-day-pan="-1" aria-label="时间轴向前查看">←</button><span id="minute-day-visible-time">09:25 起</span><button type="button" data-day-pan="1" aria-label="时间轴向后查看">→</button><label>定位时间<input id="minute-day-jump-time" type="time" min="09:25" max="15:00" step="1" value="09:25:00" aria-label="时间轴定位时间"></label><button type="button" data-day-jump>跳转</button></div><div class="minute-day-zoom" role="group" aria-label="时间轴刻度">${[[60, "紧凑"], [120, "分钟"], [360, "秒序"]].map(([value, label]) => `<button type="button" data-day-zoom="${value}" aria-pressed="${pitch === value}" title="每分钟 ${value} 像素">${label}</button>`).join("")}</div></div><div id="minute-day-selection" class="minute-day-selection" aria-live="polite"></div><div class="minute-day-chart" data-pitch="${pitch}" style="--day-track-width:${241 * pitch}px"><div class="minute-day-header-wrap"><div class="minute-day-pan-row"><span>横向滑动 →</span><div class="minute-day-pan" tabindex="0" role="region" aria-label="时间轴横向滚动条"><div></div></div></div><div class="minute-day-axis"><div class="minute-day-axis-title"><label for="minute-day-sort">股票排序 <small>左侧冻结</small></label><select id="minute-day-sort" aria-label="股票行排序"><option value="boards"${state.minuteTimelineSort !== "first_time" ? " selected" : ""}>连板高度</option><option value="first_time"${state.minuteTimelineSort === "first_time" ? " selected" : ""}>首次涨停时间</option></select></div><div class="minute-day-ruler-scroll"><div class="minute-day-axis-track"><div class="minute-day-axis-guides" aria-hidden="true"></div><span class="minute-day-axis-active-guide" hidden aria-hidden="true"></span><span class="minute-day-axis-selected-column" hidden aria-hidden="true"></span>${ticks}<time class="minute-day-axis-cursor" hidden></time></div></div></div></div><div class="minute-day-scroll" tabindex="0" role="region" aria-label="股票自身节点时间轴，左右移动查看分钟和秒序"><div class="minute-day-board"><div class="minute-day-guides" aria-hidden="true"></div><span class="minute-day-active-guide" hidden aria-hidden="true"></span><span class="minute-day-selected-column" hidden aria-hidden="true"></span>${model.rows.map(row => minuteTimelineLaneHTML(row, pitch)).join("")}</div></div></div><details class="minute-interaction-evidence minute-day-evidence" data-interaction-id="day-evidence"><summary>查看全天 ${model.nodes.size} 条分时记录</summary>${evidence}</details>` : emptyHTML(coverage.total ? "当前筛选下暂无股票节点" : "该日暂无已确认的涨停池", coverage.missing ? "可补齐当日分时，识别各股自己的封板、开板和放量节点。" : "可调整股票范围、节点类型或包含／排除股票。");
  toggleMinuteTimelineTags();
  renderMinuteTimelineStockPickers();
  updateMinuteTimelineControls();
  renderMinuteTimelineSelection();
  list.querySelectorAll(".minute-day-scroll, .minute-day-pan").forEach(scroller => scroller.addEventListener("scroll", () => syncMinuteTimelineScroll(scroller), {passive: true}));
  if (snapshot) restoreMinuteTimelineView(list, snapshot);
  syncMinuteTimelineScroll(list.querySelector(".minute-day-scroll"));
  updateMinuteTimelineGuides();
  const board = list.querySelector(".minute-day-board");
  if (board && typeof ResizeObserver === "function") {
    state.minuteTimelineGuideObserver = new ResizeObserver(updateMinuteTimelineGuides);
    state.minuteTimelineGuideObserver.observe(board);
    board.querySelectorAll(".minute-day-lane").forEach(row => state.minuteTimelineGuideObserver.observe(row));
  }
}

function updateMinuteTimelineGuides() {
  const list = $("minute-timeline-list"), board = list.querySelector(".minute-day-board");
  if (!board) return;
  const guides = board.querySelector(".minute-day-guides"), axis = list.querySelector(".minute-day-axis-guides");
  if (!guides || !axis) return;
  const top = board.getBoundingClientRect().top, positions = new Map();
  board.querySelectorAll(".minute-day-node").forEach(button => {
    const x = Number.parseFloat(button.style.getPropertyValue("--node-x"));
    const height = Math.max(0, button.getBoundingClientRect().top - top);
    if (Number.isFinite(x)) positions.set(x, Math.max(positions.get(x) || 0, height));
  });
  // Equal timestamps share a guide; each node still meets it at its own height.
  guides.innerHTML = [...positions].map(([x, height]) => `<span class="minute-day-guide" style="--guide-x:${x}px;height:${height}px"></span>`).join("");
  axis.innerHTML = [...positions.keys()].map(x => `<span class="minute-day-axis-guide" style="left:${x}px"></span>`).join("");
  highlightMinuteTimelineGuide();
}

function highlightMinuteTimelineGuide(id) {
  const list = $("minute-timeline-list"), board = list.querySelector(".minute-day-board");
  if (!board) return;
  id ||= list.querySelector(".minute-day-node:hover")?.dataset.dayNode ||
    list.ownerDocument?.activeElement?.closest(".minute-day-node")?.dataset.dayNode || state.minuteTimelineSelectedNode;
  const guide = board.querySelector(".minute-day-active-guide"), axis = list.querySelector(".minute-day-axis-active-guide");
  if (!guide || !axis) return;
  const button = [...board.querySelectorAll(".minute-day-node")].find(node => node.dataset.dayNode === id);
  guide.hidden = axis.hidden = !button;
  if (!button) return;
  const x = button.style.getPropertyValue("--node-x");
  guide.style.setProperty("--guide-x", x);
  guide.style.height = `${Math.max(0, button.getBoundingClientRect().top - board.getBoundingClientRect().top)}px`;
  axis.style.left = x;
}

function minuteTimelineRegularEvent(event) {
  if (!/^\d{2}:[0-5]\d(?::[0-5]\d)?$/.test(event?.time || "")) return false;
  const parts = event.time.split(":").map(Number), seconds = parts[0] * 3600 + parts[1] * 60 + (parts[2] || 0);
  return seconds >= 34200 && seconds <= 41400 || seconds >= 46800 && seconds <= 54000;
}

function minuteTimelineDayModel(data, {group = "all", kind = "all", exclude = [], sort = "boards"} = {}) {
  const excluded = new Set(exclude), seals = ["seal", "relock", "last_seal"];
  const raw = data.events || (data.interactions || []).flatMap(row => row.events || []);
  const profiles = new Map((data.pool || raw).filter(stock => Number.isInteger(stock.boards) && stock.boards >= 1).map(stock => [stock.code, stock]));
  const stocks = new Map([...profiles].filter(([code, stock]) => !excluded.has(code) &&
    (group === "all" || (group === "first" ? stock.boards === 1 : stock.boards >= 2))).map(([code, stock]) => [code, {stock, firstSeal: minuteTimelineFirstSeal(stock, raw), events: []}]));
  // Pool clocks are usable even when the minute cache omitted the opening seal.
  const firstSeals = [...stocks.values()].filter(row => row.firstSeal && !row.firstSeal.observed).map(({stock, firstSeal}) => {
    const original = raw.find(event => event.code === stock.code && event.kind === "seal" &&
      minuteTimelineClock(event) === minuteTimelineClock(firstSeal) && event.precision === "source");
    return {...original, code: stock.code, name: stock.name, boards: stock.boards, kind: "seal", label: "首次封板", time: firstSeal.time, precision: "source",
      detail: original?.detail || `${stock.clock_source || "当日涨停池"}提供的首次封板时间`};
  });
  const nodes = new Map(), seen = new Set();
  [...firstSeals, ...raw].forEach(event => {
    const openingSeal = event.kind === "seal" && event.precision === "source" && /^09:25(?::[0-5]\d)?$/.test(event.time || "");
    if (!stocks.has(event.code) || ![...seals, "break", "volume", "rapid_up", "rapid_down"].includes(event.kind) || !(openingSeal || minuteTimelineRegularEvent(event)) ||
        kind !== "all" && !(kind === "seal" ? seals.includes(event.kind) : kind.startsWith("volume_") ? event.kind === "volume" && event.volume_phase === kind.slice(7) : kind === event.kind)) return;
    const id = `${event.code}-${event.kind}-${event.time}`;
    const key = `${event.code}-${event.kind}-${minuteTimelineClock(event)}`;
    if (seen.has(key)) return;
    seen.add(key);
    const {related, links, ...own} = event;
    const node = {...own, id, boards: stocks.get(event.code).stock.boards};
    nodes.set(id, node); stocks.get(event.code).events.push(node);
  });
  const rows = [...stocks.values()].map(row => ({...row, events: row.events.sort(minuteTimelineEventOrder)}))
    .filter(row => kind === "all" || row.events.length)
    .sort((a, b) => (sort === "first_time" ? Number(!a.firstSeal) - Number(!b.firstSeal) ||
      (a.firstSeal ? minuteTimelineClock(a.firstSeal) : "").localeCompare(b.firstSeal ? minuteTimelineClock(b.firstSeal) : "") : 0) ||
      b.stock.boards - a.stock.boards || a.stock.code.localeCompare(b.stock.code));
  return {nodes, rows};
}

function minuteTimelineFirstSeal(stock, events) {
  const valid = time => typeof time === "string" && /^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$/.test(time) &&
    (time.startsWith("09:25") || minuteTimelineRegularEvent({time}));
  if (valid(stock.first_time)) return {time: stock.first_time, observed: false};
  const event = events.filter(event => event.code === stock.code && event.kind === "seal" && valid(event.time))
    .sort(minuteTimelineEventOrder)[0];
  return event ? {time: event.time, observed: event.precision !== "source"} : null;
}

function changeMinuteTimelineSort(value) {
  const list = $("minute-timeline-list"), snapshot = minuteTimelineViewSnapshot(list);
  state.minuteTimelineSort = value === "first_time" ? "first_time" : "boards";
  renderMinuteTimeline();
  restoreMinuteTimelineView(list, {...snapshot, anchorId: null, focusId: null});
  syncMinuteTimelineScroll(list.querySelector(".minute-day-scroll"));
  const chart = list.querySelector(".minute-day-chart");
  if (snapshot.view && chart && chart.getBoundingClientRect().top < 0) {
    snapshot.view.scrollTo({top: snapshot.view.scrollY + chart.getBoundingClientRect().top, behavior: "instant"});
  }
  $("minute-day-sort")?.focus({preventScroll: true});
}

function minuteTimelineDayPosition(clock) {
  const parts = clock.split(":").map(Number), minute = parts[0] * 60 + parts[1] + (parts[2] || 0) / 60;
  // The auction is a single point; normal minute spacing starts at 09:30.
  return minute < 570 ? 0 : Math.max(0, Math.min(100, (minute >= 780 ? minute - 780 + 121 : minute - 570 + 1) / 241 * 100));
}

function minuteTimelineDayClock(slot) {
  if (slot < 1) return "09:25";
  const minute = Math.floor(slot) + (slot < 121 ? 569 : 659);
  return `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
}

function minuteTimelineLaneLayout(row, pitch) {
  const tracks = [];
  const events = row.events.map(event => {
    const x = Math.round(minuteTimelineDayPosition(event.time) / 100 * 241 * pitch * 1e6) / 1e6;
    const left = Math.min(x, 241 * pitch - 120);
    let track = tracks.findIndex(end => left >= end);
    if (track < 0) track = tracks.length;
    tracks[track] = left + 126;
    return {event, x, left, track};
  });
  return {events, height: Math.max(84, tracks.length * 56 + 16)};
}

function minuteTimelineLaneHTML(row, pitch) {
  const stock = row.stock, layout = minuteTimelineLaneLayout(row, pitch);
  const nodes = layout.events.map(({event, x, left, track}) => {
    const type = ["seal", "relock", "last_seal"].includes(event.kind) ? "seal" : event.kind === "volume" && event.volume_phase ? `volume day-volume-${event.volume_phase}` : event.kind;
    const label = `${event.name} ${event.time} ${event.label}${event.precision !== "source" ? "，分钟观察" : ""}`;
    return `<button type="button" class="minute-day-node day-${type}" data-day-node="${escapeHTML(event.id)}" data-day-code="${escapeHTML(event.code)}" style="--node-x:${x}px;--node-left:${left}px;--node-track:${track};--node-offset:${x - left}px" aria-pressed="false" aria-label="${escapeHTML(label)}" title="${escapeHTML(event.detail || label)}${minuteTimelineMetric(event) ? ` · ${escapeHTML(minuteTimelineMetric(event))}` : ""}"><time>${escapeHTML(event.time)}</time><span>${escapeHTML(event.label)}</span>${event.precision !== "source" ? '<small>分钟观察</small>' : ""}</button>`;
  }).join("");
  return `<article class="minute-day-lane" data-interaction-id="stock-${escapeHTML(stock.code)}" data-day-stock="${escapeHTML(stock.code)}" style="--lane-height:${layout.height}px"><div class="minute-day-stock"><button type="button" data-timeline-code="${escapeHTML(stock.code)}" data-timeline-time="${escapeHTML(row.events[0]?.time || "09:30")}"><strong>${escapeHTML(stock.name)}</strong><span class="minute-day-board-count">${numberValue(stock.boards)} 板</span></button><small>${escapeHTML(stock.code)} · ${row.events.length} 个节点</small>${state.minuteTimelineSort === "first_time" ? `<small class="minute-day-first-seal">${row.firstSeal ? `${row.firstSeal.observed ? "涨停价出现" : "首次涨停"} <time>${escapeHTML(row.firstSeal.time)}</time>${row.firstSeal.observed ? "（分钟观察）" : ""}` : "首次涨停时间缺失"}</small>` : ""}${minuteTimelineTagsHTML(stock)}</div><div class="minute-day-lane-track">${nodes || '<span class="minute-day-no-events">尚无可显示节点</span>'}</div></article>`;
}

function renderMinuteTimelineSelection() {
  const model = state.minuteTimelineDayModel, panel = $("minute-day-selection"), list = $("minute-timeline-list");
  if (!panel || !model) return;
  const selected = model.nodes.get(state.minuteTimelineSelectedNode);
  const chart = list.querySelector(".minute-day-chart");
  if (chart) {
    chart.dataset.selected = String(!!selected);
    const x = selected ? Math.round(minuteTimelineDayPosition(selected.time) / 100 * 241 * (state.minuteTimelinePitch || 120) * 1e6) / 1e6 : 0;
    chart.style.setProperty("--day-selected-x", `${x}px`);
    chart.querySelectorAll(".minute-day-selected-column, .minute-day-axis-selected-column").forEach(marker => {marker.hidden = !selected;});
    const cursor = chart.querySelector(".minute-day-axis-cursor");
    if (cursor) { cursor.hidden = !selected; cursor.textContent = selected?.time || ""; }
  }
  list.querySelectorAll(".minute-day-node").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.dayNode === selected?.id)));
  const stock = model.rows.find(row => row.stock.code === (selected?.code || state.minuteTimelineLocateCode))?.stock;
  list.querySelectorAll(".minute-day-lane").forEach(lane => lane.classList.toggle("is-selected", lane.dataset.dayStock === stock?.code));
  panel.innerHTML = selected ? `<div class="minute-day-selected-heading"><div><time>${escapeHTML(selected.time)}</time><strong>${escapeHTML(selected.name)}</strong><span>${escapeHTML(selected.label)}</span><small>${selected.precision === "source" ? "来源时间" : "分钟观察"}${minuteTimelineMetric(selected) ? ` · ${escapeHTML(minuteTimelineMetric(selected))}` : ""}</small></div><div><button type="button" data-timeline-code="${escapeHTML(selected.code)}" data-timeline-time="${escapeHTML(selected.time)}">查看该股分时 ↗</button><button type="button" data-day-clear>清除选择</button></div></div>` : stock ? `<div class="minute-day-selected-heading"><div><strong>${escapeHTML(stock.name)}</strong><small>尚无可显示节点</small></div><button type="button" data-day-clear>清除选择</button></div>` : '<p class="minute-day-hint">每行只显示本股票的节点；左右滑动查看全天，名称列固定。已有秒数按实际位置排列，分钟观察保留原精度。</p>';
  renderMinuteTimelineStockPicker("locate");
  highlightMinuteTimelineGuide();
}

function selectMinuteTimelineDayNode(id) {
  if (!state.minuteTimelineDayModel?.nodes.has(id)) return;
  state.minuteTimelineSelectedNode = id;
  state.minuteTimelineLocateCode = state.minuteTimelineDayModel.nodes.get(id).code;
  renderMinuteTimelineSelection();
}

function syncMinuteTimelineScroll(source) {
  if (!source) return;
  const list = $("minute-timeline-list"), left = source.scrollLeft;
  list.querySelectorAll(".minute-day-scroll, .minute-day-pan, .minute-day-ruler-scroll").forEach(scroller => {if (Math.abs(scroller.scrollLeft - left) > 1) scroller.scrollLeft = left;});
  const pitch = state.minuteTimelinePitch || 120, labelWidth = list.querySelector(".minute-day-stock")?.offsetWidth || 170;
  const body = list.querySelector(".minute-day-scroll");
  $("minute-day-visible-time").textContent = `${minuteTimelineDayClock(left / pitch)} — ${minuteTimelineDayClock(Math.min(241, (left + Math.max(0, (body?.clientWidth || 0) - labelWidth - 32)) / pitch))}`;
}

function panMinuteTimelineDay(direction) {
  const scroller = $("minute-timeline-list").querySelector(".minute-day-scroll");
  if (!scroller) return;
  const labelWidth = scroller.querySelector(".minute-day-stock")?.offsetWidth || 170;
  scroller.scrollLeft += direction * Math.max(120, scroller.clientWidth - labelWidth - 32);
  syncMinuteTimelineScroll(scroller);
}

function jumpMinuteTimelineDay() {
  const input = $("minute-day-jump-time"), clock = input.value;
  if (!minuteTimelineRegularEvent({time: clock}) && !/^09:25(?::[0-5]\d)?$/.test(clock)) { input.setCustomValidity("请输入 09:25、09:30—11:30 或 13:00—15:00 内的时间"); input.reportValidity(); return; }
  input.setCustomValidity("");
  const scroller = $("minute-timeline-list").querySelector(".minute-day-scroll");
  if (scroller) { scroller.scrollLeft = minuteTimelineDayPosition(clock) / 100 * 241 * (state.minuteTimelinePitch || 120); syncMinuteTimelineScroll(scroller); }
}

function zoomMinuteTimelineDay(value) {
  if (![60, 120, 360].includes(value)) return;
  const scroller = $("minute-timeline-list").querySelector(".minute-day-scroll"), previous = state.minuteTimelinePitch || 120;
  const leftSlot = (scroller?.scrollLeft || 0) / previous;
  state.minuteTimelinePitch = value;
  renderMinuteTimeline({preserve: true});
  const next = $("minute-timeline-list").querySelector(".minute-day-scroll");
  if (next) {next.scrollLeft = leftSlot * value; syncMinuteTimelineScroll(next);}
}

function minuteTimelinePickerStocks() {
  const data = state.minuteTimelineData, labels = state.minuteTimelineStockLabels ||= {};
  const source = data?.date === state.intradayDate ? data.pool || data.events || [] : [];
  const current = new Map(source.map(stock => [stock.code, stock]));
  current.forEach(stock => { labels[stock.code] = {code: stock.code, name: stock.name, boards: stock.boards, initials: stock.initials || ""}; });
  const codes = new Set([...current.keys(), ...(state.minuteTimelineExcludeCodes || [])]);
  return [...codes].map(code => ({...(labels[code] || {code, name: code, boards: 0}), inPool: current.has(code)}))
    .sort((a, b) => Number(b.inPool) - Number(a.inPool) || (b.boards || 0) - (a.boards || 0) || a.code.localeCompare(b.code));
}

function renderMinuteTimelineStockPickers() {
  const stocks = minuteTimelinePickerStocks();
  ["locate", "exclude"].forEach(kind => renderMinuteTimelineStockPicker(kind, stocks));
}

function renderMinuteTimelineStockPicker(kind, stocks = minuteTimelinePickerStocks()) {
  const locate = kind === "locate", label = locate ? "定位" : "排除";
  if (locate) {
    const visible = new Set((state.minuteTimelineDayModel?.rows || []).map(row => row.stock.code));
    stocks = stocks.filter(stock => visible.has(stock.code));
  }
  const codes = new Set(locate ? state.minuteTimelineLocateCode ? [state.minuteTimelineLocateCode] : [] : state.minuteTimelineExcludeCodes || []);
  const selected = stocks.filter(stock => codes.has(stock.code));
  const names = selected.map(stock => stock.name).join("、");
  $("minute-timeline-" + kind + "-summary").textContent = codes.size ? locate ? names : `${selected.slice(0, 2).map(stock => stock.name).join("、")}${codes.size > 2 ? "等" : ""}（${codes.size} 只）` : locate ? "选择股票定位（单选）" : "不排除股票（可多选）";
  $("minute-timeline-" + kind + "-toggle").title = codes.size ? names : locate ? "选择一只股票，跳转并选中其时间轴节点" : "选择要排除的股票，可多选";
  $("minute-timeline-" + kind + "-count").textContent = `已选 ${codes.size} 只`;
  $("minute-timeline-" + kind + "-clear").disabled = !codes.size;
  const query = $(locate ? "minute-timeline-search" : "minute-timeline-exclude").value.trim().toUpperCase();
  const matches = stocks.filter(stock => !query || `${stock.code} ${stock.name} ${stock.initials}`.toUpperCase().includes(query));
  const list = $("minute-timeline-" + kind + "-options"), key = JSON.stringify(matches);
  const keys = state.minuteTimelinePickerKeys ||= {};
  if (keys[kind] !== key) {
    list.innerHTML = matches.map(stock => `<label class="minute-stock-option"><input type="${locate ? "radio" : "checkbox"}"${locate ? ' name="minute-timeline-locate-stock"' : ""} data-timeline-stock="${escapeHTML(stock.code)}" data-timeline-stock-mode="${kind}" aria-label="${label} ${escapeHTML(stock.name)} ${escapeHTML(stock.code)}"${codes.has(stock.code) ? " checked" : ""}><span><span>${escapeHTML(stock.name)}</span><small>${escapeHTML(stock.code)} · ${stock.inPool ? stock.boards ? `${numberValue(stock.boards)} 板` : "当日涨停池" : "当日池外"}</small></span></label>`).join("") || `<p class="minute-stock-picker-empty">${query ? "没有匹配的股票" : "当日暂无可选股票"}</p>`;
    list.scrollTop = 0;
    keys[kind] = key;
  }
  list.querySelectorAll("[data-timeline-stock]").forEach(input => { input.checked = codes.has(input.dataset.timelineStock); });
}

function changeMinuteTimelineStockSelection(kind, code, selected) {
  if (!["locate", "exclude"].includes(kind) || !/^\d{6}$/.test(code)) return;
  if (kind === "locate") {
    const row = state.minuteTimelineDayModel?.rows.find(row => row.stock.code === code);
    if (!row) return;
    const node = row.events.find(event => event.kind === "seal") || row.events[0];
    state.minuteTimelineLocateCode = code;
    state.minuteTimelineSelectedNode = node?.id || null;
    closeMinuteTimelineStockPickers();
    renderMinuteTimelineSelection();
    const list = $("minute-timeline-list"), scroller = list.querySelector(".minute-day-scroll");
    const lane = [...list.querySelectorAll(".minute-day-lane")].find(lane => lane.dataset.dayStock === code);
    const target = node ? [...(lane?.querySelectorAll(".minute-day-node") || [])].find(button => button.dataset.dayNode === node.id) : lane?.querySelector("button");
    if (node && scroller) {
      const width = scroller.clientWidth - (lane?.querySelector(".minute-day-stock")?.offsetWidth || 170) - 32;
      scroller.scrollLeft = Math.max(0, minuteTimelineDayPosition(node.time) / 100 * 241 * (state.minuteTimelinePitch || 120) - width / 3);
      syncMinuteTimelineScroll(scroller);
    }
    target?.focus({preventScroll: true});
    (target || lane)?.scrollIntoView({block: "center", inline: "nearest", behavior: "instant"});
    return;
  }
  const codes = new Set(state.minuteTimelineExcludeCodes || []);
  if (selected) codes.add(code); else codes.delete(code);
  state.minuteTimelineExcludeCodes = [...codes];
  renderMinuteTimeline();
}

function clearMinuteTimelineStockSelection(kind) {
  if (kind === "locate") {
    state.minuteTimelineLocateCode = null; state.minuteTimelineSelectedNode = null;
    renderMinuteTimelineSelection();
  } else {
    state.minuteTimelineExcludeCodes = [];
    renderMinuteTimeline();
  }
}

function closeMinuteTimelineStockPickers() {
  ["locate", "exclude"].forEach(kind => {
    $("minute-timeline-" + kind + "-popup").hidden = true;
    $("minute-timeline-" + kind + "-toggle").setAttribute("aria-expanded", "false");
  });
  state.minuteTimelinePickerOpen = null;
}

function toggleMinuteTimelineStockPicker(kind) {
  const open = $("minute-timeline-" + kind + "-popup").hidden;
  closeMinuteTimelineStockPickers();
  if (!open) return;
  $(kind === "locate" ? "minute-timeline-search" : "minute-timeline-exclude").value = "";
  renderMinuteTimelineStockPicker(kind);
  $("minute-timeline-" + kind + "-popup").hidden = false;
  $("minute-timeline-" + kind + "-toggle").setAttribute("aria-expanded", "true");
  state.minuteTimelinePickerOpen = kind;
  $(kind === "locate" ? "minute-timeline-search" : "minute-timeline-exclude").focus();
}

function minuteTimelineMetric(event) {
  if (["rapid_up", "rapid_down"].includes(event.kind)) return `${event.change_pp >= 0 ? "+" : ""}${numberValue(event.change_pp, 2)} 个百分点 · ${event.start_time} → ${event.time} · ${event.duration_minutes} 分钟`;
  return event.kind === "volume" ? `${numberValue(event.volume / 100)} 手 · ${numberValue(event.ratio, 1)} 倍` : event.price ? `${numberValue(event.price, 2)} 元` : "";
}

function minuteTimelineClock(event) {
  return event.time.length === 5 ? `${event.time}:00` : event.time;
}

function minuteTimelineEventOrder(a, b) {
  return minuteTimelineClock(a).localeCompare(minuteTimelineClock(b)) || a.code.localeCompare(b.code) || a.id.localeCompare(b.id);
}

function toggleMinuteTimelineTags() {
  $("minute-timeline-list").setAttribute("data-show-tags", String($("minute-timeline-show-tags").checked === true));
}

function minuteTimelineTagsHTML(stock) {
  const profile = state.minuteTimelineData?.pool?.find(row => row.code === stock.code) || stock;
  return `<span class="stock-tags minute-timeline-tags" aria-label="${escapeHTML(stock.name)}标签">${stockTags(profile).map(tag => `<span class="stock-tag">${escapeHTML(tag)}</span>`).join("") || '<span class="stock-tag-empty">暂无标签</span>'}</span>`;
}

function updateMinuteTimelineControls() {
  const busy = !!state.minuteTimelineCollecting, editable = state.meta?.capabilities?.edit_tags === true;
  const data = state.minuteTimelineData?.date === state.intradayDate ? state.minuteTimelineData : null;
  const coverage = data?.coverage, pending = data?.jobs?.length || 0;
  const evidence = minuteTimelineEvidenceGaps(data);
  const collect = $("minute-timeline-collect"), stop = $("minute-timeline-stop");
  const gap = $("minute-timeline-data-gap");
  gap.hidden = !editable || busy || coverage?.analyzed !== 0 || !pending;
  if (!gap.hidden) {
    gap.textContent = minuteTimelineLiveBackground() || minuteTimelineBackfillEnabled() ? "后台采集分时中，数据到达后会自动更新节点。"
      : state.minuteLiveRefreshing ? "正在获取当日分时…" : "当日暂无分时数据，可点击「补齐当日分时」重新获取。";
  }
  collect.hidden = !editable;
  collect.disabled = busy || state.minuteLiveRefreshing || !(pending || evidence.length);
  collect.title = evidence.length ? evidence.join(" · ") : pending ? "" :
    coverage?.total ? "当前范围内的分时、首封时间和榜单所需竞价已齐" : "暂无可补齐的股票数据";
  stop.hidden = !busy;
  $("minute-timeline-refresh").disabled = busy;
  $("minute-timeline-multiple").disabled = busy;
  $("minute-timeline-exclude-gem").disabled = busy || state.minuteTimelineData?.date !== state.intradayDate;
  ["locate", "exclude"].forEach(kind => { $("minute-timeline-" + kind + "-toggle").disabled = state.minuteTimelineData?.date !== state.intradayDate; });
  if (!busy) {
    const auctions = data?.jobs?.filter(job => job.auction_only) || [];
    const label = !pending && evidence.length ? "补齐首封及竞价" : !auctions.length ? "补齐当日分时"
      : auctions.length === pending ? "补齐开盘竞价" : "补齐分时和竞价";
    collect.textContent = `${label}${pending ? `（${pending} 只）` : ""}`;
    if (auctions.length) collect.title = [`待核验 09:25 开盘竞价 · ${auctions.map(job => job.name || job.code).join("、")}`, ...evidence].join(" · ");
  }
  updateMinuteTimelineLiveStatus();
}

function minuteTimelineURL(day, excludeGEM) {
  const params = new URLSearchParams({date: day, window: "2", multiple: $("minute-timeline-multiple").value || "10",
    exclude_gem: excludeGEM ? "1" : "0"});
  return `/api/intraday/timeline?${params}`;
}

function minuteTimelineEvidenceGaps(data) {
  const coverage = data?.time_coverage;
  return [
    coverage?.missing ? `${coverage.missing} 只缺首次封板时间` : "",
    coverage?.auction_missing ? `${coverage.auction_missing} 只缺 09:25 竞价` : "",
  ].filter(Boolean);
}

async function loadMinuteTimeline({quiet = false, refreshTimes = false} = {}) {
  const day = state.intradayDate;
  const generation = state.minuteTimelineGeneration = (state.minuteTimelineGeneration || 0) + 1;
  const current = () => generation === state.minuteTimelineGeneration && state.intradayDate === day && state.tab === "intraday";
  if (!day) return;
  $("minute-timeline-list").setAttribute("aria-busy", "true");
  if (!quiet || state.minuteTimelineData?.date !== day) {
    $("minute-timeline-list").innerHTML = loadingHTML();
    $("minute-timeline-coverage").textContent = "正在读取当日股票节点…";
  }
  try {
    const url = minuteTimelineURL(day, $("minute-timeline-exclude-gem").checked !== false);
    const data = await request(url, "minute-timeline");
    if (!data || !current()) return;
    const sameDay = state.minuteTimelineData?.date === day;
    state.minuteTimelineData = data;
    renderMinuteTimeline({preserve: quiet && sameDay});
    if (state.meta?.capabilities?.edit_tags === true && !minuteTimelineLiveBackground(day) && !minuteTimelineBackfillEnabled(day) && data.coverage?.total > 0 && data.coverage.analyzed === 0 && data.jobs?.length && !state.minuteTimelineCollecting && !state.minuteLiveRefreshing) {
      const autoRequested = state.minuteTimelineAutoRequested ||= new Set();
      const scopeKey = `${day}|${$("minute-timeline-exclude-gem").checked !== false}`;
      if (refreshTimes || !autoRequested.has(scopeKey)) {
        autoRequested.add(scopeKey);
        collectMinuteTimeline({includeEvidence: false});
        return;
      }
    }
    const attempted = state.minuteTimelineTimesRequested ||= new Map();
    const today = day === state.meta?.live?.today;
    const retryDue = !attempted.has(day) || Date.now() - attempted.get(day) >= (today ? 60000 : 300000);
    if (state.meta?.capabilities?.edit_tags === true && data.time_coverage?.missing && (refreshTimes || retryDue)) {
      attempted.set(day, Date.now());
      try {
        const force = refreshTimes || (!today && data.time_coverage.cached);
        await request("/api/intraday/timeline/times", "minute-timeline-times", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: day, force})});
        if (!current()) return;
        const enriched = await request(url, "minute-timeline");
        if (!enriched || !current()) return;
        state.minuteTimelineData = enriched;
        renderMinuteTimeline({preserve: true});
      } catch (error) {
        if (current() && refreshTimes) {
          $("minute-timeline-progress").hidden = false;
          $("minute-timeline-progress").textContent = `秒级封板时间暂未补齐：${error.message}；分钟记录按原精度展示。`;
        }
      }
    }
  } catch (error) {
    if (!current()) return;
    $("minute-timeline-coverage").textContent = `节点读取失败：${error.message}`;
    if (!quiet || state.minuteTimelineData?.date !== day) $("minute-timeline-list").innerHTML = emptyHTML("时间轴暂未读取成功", "请点击刷新节点重试。");
  } finally {
    if (current()) $("minute-timeline-list").setAttribute("aria-busy", "false");
  }
}

async function changeMinuteTimelineGemFilter() {
  rememberStockFilter("timeline_gem", $("minute-timeline-exclude-gem").checked);
  await loadMinuteTimeline();
}

function stopMinuteTimelineCollection(refresh = true) {
  const busy = state.minuteTimelineCollecting;
  state.minuteTimelineCollectGeneration = (state.minuteTimelineCollectGeneration || 0) + 1;
  state.minuteTimelineCollecting = false;
  state.minuteTimelineGeneration = (state.minuteTimelineGeneration || 0) + 1;
  state.requests["minute-timeline"]?.abort();
  state.requests["minute-timeline-times"]?.abort();
  Object.keys(state.requests).filter(channel => channel.startsWith("timeline-collect-")).forEach(channel => state.requests[channel]?.abort());
  updateMinuteTimelineControls();
  $("minute-timeline-progress").hidden = !busy || !refresh;
  if (busy && refresh) {
    $("minute-timeline-progress").textContent = "已停止启动新请求，已取得的数据保留在当天缓存。";
    if (state.tab === "intraday") loadMinuteTimeline({quiet: true});
  }
}

async function collectMinuteTimeline({includeEvidence = true} = {}) {
  if (state.minuteTimelineCollecting || state.minuteLiveRefreshing || state.meta?.capabilities?.edit_tags !== true) return;
  const day = state.intradayDate, data = state.minuteTimelineData?.date === day ? state.minuteTimelineData : null;
  const jobs = data?.jobs || [];
  const needsEvidence = includeEvidence && minuteTimelineEvidenceGaps(data).length > 0;
  if (!jobs.length && !needsEvidence) return;
  const generation = state.minuteTimelineCollectGeneration = (state.minuteTimelineCollectGeneration || 0) + 1;
  const current = () => generation === state.minuteTimelineCollectGeneration && state.intradayDate === day && state.tab === "intraday";
  state.minuteTimelineCollecting = true;
  $("minute-timeline-progress").hidden = false;
  let next = 0, done = 0, failed = 0, auctionGaps = 0, chartChanged = false;
  const progress = () => {
    const status = `正在补齐 ${dateLabel(day)}，${done} / ${jobs.length} 只`;
    $("minute-timeline-progress").textContent = status + (failed ? ` · ${failed} 只未取得完整分时` : "")
      + (auctionGaps ? ` · ${auctionGaps} 只未取得开盘竞价` : "");
  };
  updateMinuteTimelineControls();
  if (jobs.length) progress();
  await Promise.all(Array.from({length: Math.min(3, jobs.length)}, async (_, worker) => {
    while (current() && next < jobs.length) {
      const job = jobs[next++];
      try {
        const data = await request("/api/intraday/collect", `timeline-collect-${worker}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: day, code: job.code, force: job.force})});
        if (!current()) return;
        if (!data?.points?.length || data.status !== "ok") failed++;
        else if (data.auction && data.auction.status !== "match_only") auctionGaps++;
        if (data?.stock) recordMinuteData(data);
        const entry = state.minuteComparisons?.get(job.code);
        if (entry && !entry.loading && data?.status === "ok" && (entry.data?.status !== "ok" ||
            data.auction?.status === "match_only" && entry.data.auction?.status !== "match_only")) {
          entry.data = data;
          entry.error = "";
          chartChanged = true;
        }
      } catch {
        if (!current()) return;
        if (job.auction_only) auctionGaps++;
        else failed++;
      }
      done++; progress();
    }
  }));
  if (!current()) return;
  const progressLabel = $("minute-timeline-progress");
  if (needsEvidence) {
    progressLabel.textContent = "正在补齐首次封板时间与 09:25 竞价…";
    (state.minuteTimelineTimesRequested ||= new Map()).set(day, Date.now());
    try {
      await request("/api/intraday/timeline/times", "timeline-collect-evidence", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({date: day, auctions: true})});
    } catch {
      // Reread coverage below so an upstream failure still shows the actual gaps.
    }
  }
  if (!current()) return;
  const summary = jobs.length ? [`分时处理完成，已核对 ${done} 只股票${failed ? `，其中 ${failed} 只仍不完整` : ""}`] : [];
  if (auctionGaps) summary.push(`${auctionGaps} 只未取得开盘竞价`);
  if (!needsEvidence) progressLabel.textContent = summary.join(" · ");
  await loadMinuteTimeline({quiet: true});
  if (!current()) return;
  state.minuteTimelineCollecting = false;
  if (chartChanged) refreshMinuteComparisonChart();
  updateMinuteTimelineControls();
  if (needsEvidence) {
    const remaining = minuteTimelineEvidenceGaps(state.minuteTimelineData);
    summary.push(remaining.length ? `来源暂未补齐：${remaining.join("、")}` : "首次封板时间与榜单所需竞价已齐");
    progressLabel.textContent = summary.join(" · ");
  }
}

async function openMinuteTimelineNode(code, clock, peer = "") {
  const day = state.intradayDate, dateGeneration = state.intradayGeneration;
  const generation = state.minuteTimelineNavigation = (state.minuteTimelineNavigation || 0) + 1;
  if (peer && peer !== code) {
    clearMinuteStocks(false);
    state.minuteCompareCodes = [code, peer];
    loadMinuteSectorCatalog();
    updateURL();
    await loadMinuteComparisons([code, peer]);
  } else await selectMinuteStock(code, true);
  if (generation !== state.minuteTimelineNavigation || day !== state.intradayDate || dateGeneration !== state.intradayGeneration ||
      state.tab !== "intraday" || !state.minuteCompareCodes?.includes(code)) return;
  const detail = state.minuteComparisons?.get(code)?.data;
  if (!detail?.points.length) return;
  const minute = value => Number(value.slice(0, 2)) * 60 + Number(value.slice(3, 5));
  const target = minute(clock) + Number(clock.slice(6, 8) || 0) / 60;
  const auction = clock.startsWith("09:25") && minutePointAt(detail, 0, "09:25");
  const point = auction ? {...auction, slot: 0} :
    detail.points.reduce((nearest, next) => Math.abs(minute(next.time) - target) < Math.abs(minute(nearest.time) - target) ? next : nearest);
  const chart = $("minute-chart");
  chart.querySelector(".minute-svg")?.focus({preventScroll: true});
  showMinuteSlot(point.slot, {code, point});
  chart.scrollIntoView?.({block: "center", behavior: "smooth"});
}

function applySearchDefaultSort(value) {
  const sort = value === "subgroup" ? "subgroup" : "time";
  const changed = state.searchDefaultSort !== sort;
  state.searchDefaultSort = sort;
  $("search-default-sort").querySelectorAll("[data-search-default-sort]").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.searchDefaultSort === sort));
  });
  if (!changed) return;
  state.industrySortOverrides?.clear();
  if (state.tab !== "date" || state.grouping !== "industry") return;
  refreshIndustryOrder($("date-table-area").querySelector(".industry-board"));
}

async function loadStorageSettings() {
  await Promise.all([
    state.meta.capabilities?.local_storage && loadDirectorySetting("storage"),
    state.meta.capabilities?.local_ebk_export && loadDirectorySetting("ebk"),
  ]);
}

async function loadDirectorySetting(key, choose = false) {
  const exportDirectory = key === "ebk";
  const route = exportDirectory ? "/api/settings/industry-ebk" : "/api/settings/storage";
  const pending = key + "DirectoryPending";
  if (state[pending]) return;
  state[pending] = true;
  const button = $(key + "-directory"), path = $(key + "-path"), status = $(key + "-status");
  button.disabled = true;
  status.classList.remove("error");
  status.textContent = choose ? "正在打开文件夹选择窗口…" : "正在读取文件夹位置…";
  const options = choose ? {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({choose: true}),
  } : {};
  try {
    if (choose && !exportDirectory && !await PersonalPreferences.flush()) throw new Error("个人设置尚未保存，请重试后再切换文件夹。");
    let result = await request(route, key, options);
    let waited = false;
    while (result?.status === "choosing" || result?.status === "switching") {
      waited = true;
      path.textContent = result.directory;
      status.textContent = result.status === "choosing" ? "请在系统窗口选择文件夹。" : "正在切换数据目录，请稍候…";
      await new Promise(resolve => setTimeout(resolve, 600));
      result = await request(route, key);
    }
    if (!result) return;
    path.textContent = result.directory;
    if (result.status === "error") throw new Error(result.error);
    status.textContent = result.status === "saved" ? (exportDirectory ? "导出位置已保存。" : "数据目录已切换。") : "";
    if (!exportDirectory && waited && result.status === "saved") location.reload();
  } catch (error) {
    status.classList.add("error");
    status.textContent = error.message;
  } finally {
    state[pending] = false;
    button.disabled = false;
    if (choose && state.tab === "settings") button.focus({preventScroll: true});
  }
}

function validSiteLink(value) {
  if (typeof value !== "string" || value.length > 2048 || !/^https?:\/\//i.test(value) || /[\u0000-\u0020\u007f\\]/.test(value) || /^https?:\/\/[^/?#]*@/i.test(value)) return "";
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && url.hostname && !url.username && !url.password ? url.href : "";
  } catch { return ""; }
}

function renderSiteLinks(links) {
  document.querySelectorAll("[data-site-link]").forEach(link => {
    const url = validSiteLink(links[link.dataset.siteLink]);
    if (url) { link.href = url; link.removeAttribute("aria-disabled"); }
    else { link.removeAttribute("href"); link.setAttribute("aria-disabled", "true"); }
  });
}

async function loadSiteLinks() {
  const generation = (state.siteLinksRequest || 0) + 1;
  state.siteLinksRequest = generation;
  try {
    const data = await request("/api/site-links", "site-links");
    if (state.siteLinksRequest === generation && data?.links && typeof data.links === "object" && !Array.isArray(data.links)) renderSiteLinks(data.links);
  } catch { /* Keep the current links while their configuration is unavailable. */ }
}

async function openAnnouncement() {
  const dialog = $("announcement-dialog");
  if (!dialog.open) dialog.showModal();
  const generation = (state.announcementRequest || 0) + 1;
  state.announcementRequest = generation;
  $("announcement-title").textContent = "公告";
  $("announcement-content").textContent = "正在读取公告…";
  $("announcement-content").classList.remove("empty");
  $("announcement-updated").hidden = true;
  $("announcement-history-list").innerHTML = "";
  $("announcement-history-status").textContent = "正在读取更新记录…";
  $("announcement-history-status").hidden = false;
  $("retry-announcement").hidden = true;
  try {
    const data = await request("/api/announcement", "announcement");
    if (!data || state.announcementRequest !== generation || !dialog.open) return;
    renderAnnouncement(data.announcement || {}, data.history);
  } catch {
    if (state.announcementRequest !== generation || !dialog.open) return;
    $("announcement-content").textContent = "公告暂时无法读取，请稍后重试。";
    $("announcement-history-status").textContent = "更新记录暂时无法读取。";
    $("retry-announcement").hidden = false;
  }
}

function renderAnnouncement(notice, history = []) {
  const enabled = notice.enabled === true && typeof notice.content === "string" && notice.content.trim();
  $("announcement-title").textContent = enabled && typeof notice.title === "string" && notice.title.trim() ? notice.title : "公告";
  $("announcement-content").textContent = enabled ? notice.content : "暂无公告";
  $("announcement-content").classList.toggle("empty", !enabled);
  $("announcement-updated").hidden = !enabled || !notice.updated_at;
  $("announcement-updated").textContent = enabled && notice.updated_at ? `更新于 ${String(notice.updated_at).replace("T", " ").slice(0, 16)}` : "";
  $("retry-announcement").hidden = true;
  $("announcement-history-list").innerHTML = history.map(entry=>`<article class="announcement-history-entry"><div><strong>${escapeHTML(entry.version)}</strong><time>${escapeHTML(entry.date)}</time></div><p>${escapeHTML(entry.content)}</p></article>`).join("");
  $("announcement-history-status").textContent = history.length ? "" : "暂无历史更新记录";
  $("announcement-history-status").hidden = history.length > 0;
}

async function maybeAutoAnnouncement() {
  if (document.hidden || document.querySelector("dialog[open]")) return;
  if (!state.autoAnnouncementChecked && !state.autoAnnouncementPending) {
    // Manual reading and HEAD/GET requests never consume the IP's automatic popup.
    const generation = state.announcementRequest || 0;
    state.autoAnnouncementPending = true;
    try {
      const result = await request("/api/announcement/popup", "announcement-auto", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"
      });
      if (!result) return;
      state.autoAnnouncementChecked = result.cached === true && !result.checking;
      const pinned = result.announcement?.enabled === true && typeof result.announcement.content === "string" && result.announcement.content.trim();
      const updates = Array.isArray(result.history) && result.history.length > 0;
      if (result.show === true && (pinned || updates) &&
          generation === (state.announcementRequest || 0)) state.pendingAnnouncement = result;
    } catch {
      // A failed automatic check must not open an error dialog over the query page.
    } finally { state.autoAnnouncementPending = false; }
  }
  if (!state.pendingAnnouncement || document.hidden || document.querySelector("dialog[open]")) return;
  renderAnnouncement(state.pendingAnnouncement.announcement, state.pendingAnnouncement.history);
  $("announcement-dialog").showModal();
  state.pendingAnnouncement = null;
}


$("announcement-button").addEventListener("click", openAnnouncement);
$("retry-announcement").addEventListener("click", openAnnouncement);
["close-announcement", "confirm-announcement"].forEach(id => $(id).addEventListener("click", () => $("announcement-dialog").close()));
$("announcement-dialog").addEventListener("close", () => { state.requests.announcement?.abort(); });
$("nav-settings").addEventListener("click", () => {
  if (state.tab !== "settings") {
    setView("settings");
    loadStorageSettings();
  }
  $("main").scrollIntoView({block: "start"});
});
$("search-default-sort").addEventListener("click", event => {
  const button = event.target.closest("[data-search-default-sort]");
  if (!button || button.dataset.searchDefaultSort === state.searchDefaultSort) return;
  applySearchDefaultSort(button.dataset.searchDefaultSort);
  PersonalPreferences.write(SEARCH_DEFAULT_SORT_KEY, state.searchDefaultSort);
});
$("storage-directory").addEventListener("click", () => loadDirectorySetting("storage", true));
$("ebk-directory").addEventListener("click", () => loadDirectorySetting("ebk", true));
$("retry-button").addEventListener("click", () => state.retry?.());
$("trade-date").addEventListener("change", changeQueryDate);
$("latest-date").addEventListener("click", () => { $("trade-date").value = state.meta?.search_dates?.at(-1) || ""; changeQueryDate(); });
["prev-date", "next-date"].forEach((id) => $(id).addEventListener("click", () => {
  const dates = state.meta?.search_dates || [], current = $("trade-date").value;
  const target = id === "prev-date" ? dates.findLast(date => date < current) : dates.find(date => date > current);
  if (target) { $("trade-date").value = target; changeQueryDate(); }
}));
$("nav-search").addEventListener("click", () => {
  if (!["date", "stock"].includes(state.tab)) { if (state.selectedStock) loadStock({remember: false}); else loadDate(); }
  $("search-workspace").scrollIntoView({ block: "center" }); $("stock-search").focus();
});
$("nav-blacklist").addEventListener("click", () => { loadBlacklist(); $("main").scrollIntoView({block: "start"}); });
$("nav-tags").addEventListener("click", () => { loadTagManager(); $("main").scrollIntoView({block: "start"}); });
bindTagManager();
bindTagBatch();
$("nav-intraday").addEventListener("click", () => { if (state.intradayPane === "compare") setView("intraday"); else loadIntraday(); $("main").scrollIntoView({block: "start"}); });
$("intraday-tabs").addEventListener("click", event => {
  const button = event.target.closest("[data-intraday-pane]");
  if (!button) return;
  setIntradayPane(button.dataset.intradayPane);
  if (state.intradayPane === "mainboard" && state.intradayData?.date !== state.intradayDate) loadIntraday();
});
$("intraday-tabs").addEventListener("keydown", event => {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const pane = event.key === "Home" ? "mainboard" : event.key === "End" ? "compare" : state.intradayPane === "compare" ? "mainboard" : "compare";
  $(pane === "compare" ? "intraday-comparison-tab" : "intraday-mainboard-tab").click();
  $(pane === "compare" ? "intraday-comparison-tab" : "intraday-mainboard-tab").focus();
});
$("nav-validation").addEventListener("click", () => {
  setView("validation");
  window.ModelValidation.load();
  $("main").scrollIntoView({block: "start"});
});
$("nav-seven").addEventListener("click", () => { loadSeven(); $("main").scrollIntoView({block: "start"}); });
$("nav-abnormal").addEventListener("click", () => {
  if (state.tab !== "abnormal") {
    abnormalPage.restore(new URLSearchParams());
    setView("abnormal");
    abnormalPage.load();
  }
  $("main").scrollIntoView({block: "start"});
});
abnormalPage.bind();
for (const id of ["seven-year-tabs", "seven-display-tabs"]) $(id).addEventListener("click", event => {
  const tab = event.target.closest('[role="tab"]');
  if (!tab || tab.getAttribute("aria-selected") === "true") return;
  for (const button of event.currentTarget.children) {
    button.setAttribute("aria-selected", String(button === tab));
    button.tabIndex = button === tab ? 0 : -1;
  }
  $(tab.getAttribute("aria-controls")).setAttribute("aria-labelledby", tab.id);
  if (id === "seven-year-tabs") {
    state.sevenYear = tab.dataset.year;
    $("seven-scroll").scrollLeft = 0;
  } else {
    $("seven-scroll").classList.toggle("is-compact", tab.id === "seven-compact-tab");
  }
  if (state.sevenQuery) renderSevenYear();
});
for (const id of ["seven-year-tabs", "seven-display-tabs"]) $(id).addEventListener("keydown", event => {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const tabs = [...event.currentTarget.children];
  const step = event.key === "ArrowRight" ? 1 : -1;
  const target = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs.at(-1)
    : tabs[(tabs.indexOf(event.target) + step + tabs.length) % tabs.length];
  target.focus();
  target.click();
});
for (const [param, id] of SEVEN_FILTERS) $(id).addEventListener("change", event => {
  rememberStockFilter(param, event.target.checked);
  loadSeven();
});
for (const [id, label] of [["seven-types-disclosure", "板型占比"], ["seven-types-toggle", "收盘破板和待核实"]]) $(id).addEventListener("click", event => {
  const button = event.currentTarget, panel = $(button.getAttribute("aria-controls"));
  panel.hidden = !panel.hidden;
  button.setAttribute("aria-expanded", String(!panel.hidden));
  button.textContent = (panel.hidden ? "展开" : "收起") + label;
});
$("seven-scrollbar").addEventListener("scroll", event => { $("seven-scroll").scrollLeft = event.target.scrollLeft; });
$("seven-scroll").addEventListener("scroll", event => { $("seven-scrollbar").scrollLeft = event.target.scrollLeft; });
window.addEventListener("resize", updateSevenScrollbar);
bindSevenSearch();
$("seven-runs").addEventListener("click", event => {
  const stock = event.target.closest("[data-seven-code]");
  if (stock) {
    openStockPreview({code: stock.dataset.sevenCode, name: stock.textContent}, stock.dataset.previewDate);
  }
});
$("minute-date").addEventListener("change", () => changeMinuteDate());
$("minute-prev-date").addEventListener("click", () => navigateMinuteDate("previous"));
$("minute-next-date").addEventListener("click", () => navigateMinuteDate("next"));
$("minute-latest-date").addEventListener("click", () => navigateMinuteDate("latest"));
$("minute-refresh").addEventListener("click", () => loadIntraday());
$("minute-timeline-refresh").addEventListener("click", () => loadMinuteTimeline({refreshTimes: true}));
$("minute-timeline-exclude-gem").addEventListener("change", changeMinuteTimelineGemFilter);
$("minute-timeline-show-tags").addEventListener("change", toggleMinuteTimelineTags);
$("minute-timeline-collect").addEventListener("click", collectMinuteTimeline);
$("minute-timeline-stop").addEventListener("click", () => stopMinuteTimelineCollection());
$("minute-timeline-multiple").addEventListener("change", () => loadMinuteTimeline());
["minute-timeline-group", "minute-timeline-kind"].forEach(id => $(id).addEventListener("change", () => renderMinuteTimeline()));
["locate", "exclude"].forEach(kind => {
  $("minute-timeline-" + kind + "-toggle").addEventListener("click", () => toggleMinuteTimelineStockPicker(kind));
  $(kind === "locate" ? "minute-timeline-search" : "minute-timeline-exclude").addEventListener("input", () => renderMinuteTimelineStockPicker(kind));
  $("minute-timeline-" + kind + "-clear").addEventListener("click", () => clearMinuteTimelineStockSelection(kind));
  $("minute-timeline-" + kind + "-options").addEventListener("change", event => {
    const input = event.target.closest("[data-timeline-stock]");
    if (input) changeMinuteTimelineStockSelection(kind, input.dataset.timelineStock, input.checked);
  });
  if (kind === "locate") $("minute-timeline-locate-options").addEventListener("click", event => {
    const input = event.target.closest("[data-timeline-stock]");
    if (input?.dataset.timelineStock === state.minuteTimelineLocateCode) changeMinuteTimelineStockSelection(kind, input.dataset.timelineStock, true);
  });
});
document.addEventListener("click", event => { if (state.minuteTimelinePickerOpen && !event.target.closest("[data-timeline-stock-picker]")) closeMinuteTimelineStockPickers(); });
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && state.minuteTimelinePickerOpen) {
    const kind = state.minuteTimelinePickerOpen;
    closeMinuteTimelineStockPickers();
    $("minute-timeline-" + kind + "-toggle").focus();
    event.preventDefault();
  }
});
$("minute-timeline-list").addEventListener("change", event => {
  if (event.target.id === "minute-day-sort") changeMinuteTimelineSort(event.target.value);
});
$("minute-timeline-list").addEventListener("click", event => {
  const node = event.target.closest("[data-day-node]");
  if (node) { selectMinuteTimelineDayNode(node.dataset.dayNode); return; }
  const zoom = event.target.closest("[data-day-zoom]");
  if (zoom) { zoomMinuteTimelineDay(Number(zoom.dataset.dayZoom)); return; }
  const pan = event.target.closest("[data-day-pan]");
  if (pan) { panMinuteTimelineDay(Number(pan.dataset.dayPan)); return; }
  if (event.target.closest("[data-day-jump]")) { jumpMinuteTimelineDay(); return; }
  if (event.target.closest("[data-day-clear]")) {
    const previous = state.minuteTimelineSelectedNode;
    state.minuteTimelineSelectedNode = null; state.minuteTimelineLocateCode = null; renderMinuteTimelineSelection();
    [...$("minute-timeline-list").querySelectorAll(".minute-day-node")].find(button => button.dataset.dayNode === previous)?.focus({preventScroll: true});
    return;
  }
  const button = event.target.closest("[data-timeline-code]");
  if (button) openMinuteTimelineNode(button.dataset.timelineCode, button.dataset.timelineTime, button.dataset.timelinePeer || "");
});
["pointerover", "focusin"].forEach(type => $("minute-timeline-list").addEventListener(type, event => {
  const button = event.target.closest(".minute-day-node");
  if (button) highlightMinuteTimelineGuide(button.dataset.dayNode);
}));
["pointerout", "focusout"].forEach(type => $("minute-timeline-list").addEventListener(type, event => {
  if (event.target.closest(".minute-day-node") && !event.relatedTarget?.closest?.(".minute-day-node")) highlightMinuteTimelineGuide();
}));
$("minute-timeline-list").addEventListener("keydown", event => {
  const button = event.target.closest(".minute-day-node"), model = state.minuteTimelineDayModel;
  if (!button || !model || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
  const rows = model.rows.filter(row => row.events.length);
  const selected = model.nodes.get(button.dataset.dayNode), rowIndex = rows.findIndex(row => row.stock.code === selected?.code);
  if (rowIndex < 0) return;
  event.preventDefault();
  let row = rows[rowIndex], target;
  if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    row = rows[Math.max(0, Math.min(rows.length - 1, rowIndex + (event.key === "ArrowUp" ? -1 : 1)))];
    target = row.events.reduce((best, node) => Math.abs(minuteTimelineDayPosition(node.time) - minuteTimelineDayPosition(selected.time)) < Math.abs(minuteTimelineDayPosition(best.time) - minuteTimelineDayPosition(selected.time)) ? node : best);
  } else {
    const index = row.events.findIndex(node => node.id === selected.id);
    target = row.events[event.key === "Home" ? 0 : event.key === "End" ? row.events.length - 1 : Math.max(0, Math.min(row.events.length - 1, index + (event.key === "ArrowLeft" ? -1 : 1)))];
  }
  selectMinuteTimelineDayNode(target.id);
  const next = [...$("minute-timeline-list").querySelectorAll(".minute-day-node")].find(node => node.dataset.dayNode === target.id);
  next?.focus({preventScroll: true});
  next?.scrollIntoView({block: "nearest", inline: "nearest"});
});
$("minute-sector-search").addEventListener("input", renderMinuteSectorList);
$("minute-sector-list").addEventListener("change", event => {
  const code = event.target.dataset.minuteSector;
  if (!state.minuteSectorCatalog?.rows.some(row => row.code === code)) return;
  if (event.target.checked) {
    if (state.minuteSectorCodes.includes(code)) return;
    state.minuteSectorCodes.push(code);
    updateURL();
    return loadMinuteSector(code);
  }
  state.requests[`minute-sector-${code}`]?.abort();
  state.minuteSectorComparisons.delete(code);
  state.minuteSectorCodes = state.minuteSectorCodes.filter(selected => selected !== code);
  updateURL();
  refreshMinuteComparisonChart();
});
$("minute-sector-list").addEventListener("click", event => {
  if (event.target.closest("[data-sector-retry]")) return loadMinuteSectorCatalog();
});
$("minute-sector-clear").addEventListener("click", () => {
  clearMinuteSectors();
  renderMinuteSectorList();
  updateURL();
  refreshMinuteComparisonChart();
});
$("minute-stock-list").addEventListener("change", event => {
  const input = event.target.closest("[data-minute-compare]");
  if (input) selectMinuteStock(input.dataset.minuteCompare, input.checked);
});
$("minute-stock-list").addEventListener("click", event => {
  const button = event.target.closest("[data-minute-remove]");
  if (!button) return;
  excludeMinuteStock(button.dataset.minuteRemove);
  button.closest("[data-compare-row]").querySelector("input").focus({preventScroll: true});
});
$("minute-compare-clear").addEventListener("click", () => clearMinuteStocks());
[["minute-tag-group", "minuteTagGroups"], ["minute-board-group", "minuteBoardGroups"]].forEach(([id, groups]) => {
  $(id).addEventListener("change", event => {
    const codes = state[groups]?.get(event.target.value);
    event.target.value = "";
    return checkMinuteGroup(codes);
  });
});
$("minute-compare-search").addEventListener("input", () => {
  state.minuteListLimit = 150;
  renderMinuteList();
});
$("minute-search-clear").addEventListener("click", () => {
  const search = $("minute-compare-search");
  search.value = "";
  search.dispatchEvent(new Event("input", {bubbles: true}));
  search.focus();
});
$("minute-stock-list").addEventListener("scroll", () => {
  const list = $("minute-stock-list");
  if (list.scrollHeight - list.scrollTop - list.clientHeight > 80 || !list.querySelector("[data-minute-more]")) return;
  const top = list.scrollTop, focusedCode = list.querySelector("[data-minute-compare]:focus")?.dataset.minuteCompare;
  state.minuteListLimit = (state.minuteListLimit || 150) + 150;
  renderMinuteList();
  list.scrollTop = top;
  if (focusedCode) list.querySelector(`[data-minute-compare="${focusedCode}"]`)?.focus({preventScroll: true});
}, {passive: true});
$("minute-stock-list").addEventListener("keydown", event => {
  const input = event.target.closest("[data-minute-compare]");
  if (!input || !["ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  const rows = minuteRows();
  if (!rows.length) return;
  event.preventDefault();
  const current = rows.findIndex(row => row.code === input.dataset.minuteCompare);
  const step = {ArrowDown: 2, ArrowUp: -2, ArrowLeft: -1, ArrowRight: 1}[event.key];
  const index = event.key === "Home" ? 0 : event.key === "End" ? rows.length - 1 : Math.max(0, Math.min(rows.length - 1, current + step));
  if (index >= (state.minuteListLimit || 150)) { state.minuteListLimit = index + 1; renderMinuteList(); }
  const next = $("minute-stock-list").querySelector(`[data-minute-compare="${rows[index].code}"]`);
  next?.focus({preventScroll: true});
  next?.scrollIntoView({block: "nearest"});
});
$("minute-stock-history").addEventListener("click", () => {
  const stock = minuteProfileStock();
  if (stock) openStockPreview(stock, state.intradayDate);
});
$("minute-chart").addEventListener("pointermove", event => {
  const cursor = minuteChartPointer(event);
  if (cursor) showMinuteSlot(cursor.slot, cursor.hit);
});
$("minute-chart").addEventListener("pointerout", event => {
  const svg = event.target.closest(".minute-svg");
  if (svg && !svg.contains(event.relatedTarget) && state.minuteChartHoverCode) showMinuteSlot(state.minuteCursorSlot || 0);
});
$("minute-chart").addEventListener("click", event => {
  const button = event.target.closest("[data-minute-volume-scale]");
  if (button) {
    state.minuteVolumeScale = button.dataset.minuteVolumeScale;
    refreshMinuteComparisonChart();
    $("minute-chart").querySelector(`[data-minute-volume-scale="${state.minuteVolumeScale}"]`)?.focus({preventScroll: true});
    return;
  }
  if (!event.target.closest(".minute-svg")) return;
  const cursor = minuteChartPointer(event);
  if (!cursor) return;
  const hit = cursor.hit?.code === state.minuteChartFocusCode ? null : cursor.hit;
  setMinuteChartFocus(hit?.code);
  showMinuteSlot(cursor.slot, hit);
});
$("minute-chart").addEventListener("focusin", event => {
  if (event.target.matches(".minute-svg") && $("minute-crosshair")?.hasAttribute("hidden")) showMinuteSlot(state.minuteCursorSlot || 0);
});
$("minute-chart").addEventListener("keydown", event => {
  if (!event.target.matches(".minute-svg") || !state.minuteChartScale) return;
  if (event.key === "Escape" && state.minuteChartFocusCode) {
    event.preventDefault();
    setMinuteChartFocus();
    showMinuteSlot(state.minuteCursorSlot || 0);
    return;
  }
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const slot = event.key === "Home" ? 0 : event.key === "End" ? 240 : (state.minuteCursorSlot || 0) + (event.key === "ArrowRight" ? 1 : -1);
  showMinuteSlot(Math.max(0, Math.min(240, slot)));
});
$("blacklist-refresh").addEventListener("click", loadBlacklist);
$("blacklist-add-form").addEventListener("submit", event => { event.preventDefault(); changeBlacklist("add"); });
$("blacklist-search").addEventListener("input", () => {
  state.blacklistSelected = null;
  state.blacklistSuggestions = [];
  state.requests["blacklist-search"]?.abort();
  hideBlacklistSuggestions();
  blacklistError();
  $("blacklist-feedback").textContent = "";
});
$("blacklist-search").addEventListener("input", debounce(searchBlacklistStocks));
$("blacklist-search").addEventListener("keydown", event => {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === "Escape") { hideBlacklistSuggestions(); return; }
  const rows = state.blacklistSuggestions || [];
  if ($("blacklist-suggestions").hidden || !rows.length) return;
  if (["ArrowDown", "ArrowUp"].includes(event.key)) {
    event.preventDefault();
    const forward = event.key === "ArrowDown";
    const index = state.blacklistSuggestionIndex;
    state.blacklistSuggestionIndex = index < 0 ? (forward ? 0 : rows.length - 1) : (index + (forward ? 1 : -1) + rows.length) % rows.length;
    $("blacklist-suggestions").querySelectorAll("[role=option]").forEach((button, index) => { const active = index === state.blacklistSuggestionIndex; button.classList.toggle("focused", active); button.setAttribute("aria-selected", String(active)); });
    $("blacklist-search").setAttribute("aria-activedescendant", `blacklist-suggestion-${state.blacklistSuggestionIndex}`);
    $("blacklist-suggestions").querySelector('[aria-selected="true"]')?.scrollIntoView({block: "nearest"});
  } else if (event.key === "Enter" && state.blacklistSuggestionIndex >= 0) { event.preventDefault(); selectBlacklistStock(rows[state.blacklistSuggestionIndex]); }
});
$("blacklist-suggestions").addEventListener("click", event => { const button = event.target.closest("[data-blacklist-suggestion]"); if (button) selectBlacklistStock(state.blacklistSuggestions[Number(button.dataset.blacklistSuggestion)]); });
$("blacklist-table-area").addEventListener("click", event => {
  const remove = event.target.closest("[data-blacklist-remove]");
  if (remove) { changeBlacklist("remove", remove.dataset.blacklistRemove); return; }
  const stock = event.target.closest("[data-blacklist-code]");
  if (stock) chooseStock({code: stock.dataset.blacklistCode, name: stock.dataset.blacklistName});
});
document.addEventListener("click", event => { if (!event.target.closest("#blacklist-add-form")) hideBlacklistSuggestions(); });
$("back-to-date").addEventListener("click", returnToDate);
$("edit-stock-profile-tags").addEventListener("click", () => {
  if (state.selectedStock) openStockEditor(state.selectedStock.code);
});
$("historical-similarity-view").addEventListener("click", event => {
  const day = event.currentTarget.value;
  if (day) openCycleDayDialog(day, true, `${dateLabel($("trade-date").value)} 的个股最相似日 · ${dateLabel(day)}`);
});
$("historical-sector-similarity-view").addEventListener("click", event => {
  const day = event.currentTarget.value;
  if (day) openCycleDayDialog(day, true, `${dateLabel($("trade-date").value)} 的板块最相似日 · ${dateLabel(day)}`);
});
$("date-highlights").addEventListener("click", async event => {
  const option = event.target.closest("[data-leader-board]");
  if (option) {
    const controls = option.closest("[data-leader-key]");
    const key = controls.dataset.leaderKey, board = option.dataset.leaderBoard;
    const boards = state.dateLeaderBoards ||= {};
    if ((boards[key] || "first") === board) return;
    boards[key] = board;
    for (const button of controls.querySelectorAll("[data-leader-board]")) {
      button.setAttribute("aria-pressed", String(button === option));
    }
    renderDateLeaders(state.dateQuery ? state.dateData : null, undefined, [key]);
    return;
  }
  const edit = event.target.closest("[data-edit-stock-tags]");
  if (edit) { openStockEditor(edit.dataset.editStockTags); return; }
  const retry = event.target.closest("[data-closing-retry]");
  if (retry) {
    retry.disabled = true;
    const data = state.dateData;
    try {
      await request("/api/intraday/closing-speed", "date-closing", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({date: data.date, retry: true})});
      await refreshClosingSpeed(data);
    } catch (error) { retry.title = error.message; }
    finally { retry.disabled = false; }
    return;
  }
  const button = event.target.closest("[data-stock-code]");
  if (button) chooseStock({code: button.dataset.stockCode});
});
$("date-table-area").addEventListener("input", editTierNote);
$("date-table-area").addEventListener("focusin", event => state.fillCard?.(event.target));
$("date-table-area").addEventListener("compositionend", editTierNote);
$("date-table-area").addEventListener("focusout", event => {
  if (event.target.dataset.tierNote) void saveTierNote(event.target.dataset.tierNote);
  if (state.tierRefreshPending && !event.currentTarget.contains(event.relatedTarget)) {
    setTimeout(() => { if (state.tierRefreshPending && state.tab === "date") renderDateDetails(); }, 0);
  }
});
window.addEventListener("pagehide", () => {
  for (const key of state.tierNoteDrafts?.keys() || []) void saveTierNote(key);
});
$("date-table-area").addEventListener("click", (event) => { const button = event.target.closest("[data-stock-code]"); if (button) chooseStock({ code: button.dataset.stockCode, name: button.dataset.stockName }); });
$("date-table-area").addEventListener("click", (event) => {
  const trigger = event.target.closest("[data-export-industry-ebk]");
  if (trigger) { openIndustryEbkExport(); return; }
  const defer = event.target.closest("[data-defer-industry]");
  if (defer) { toggleDeferredIndustryColumn(defer); return; }
  const sort = event.target.closest("[data-industry-sort]");
  if (sort) { toggleIndustryCellSort(sort); return; }
  const above = event.target.closest("[data-above-column]");
  if (above) {
    const cell = $("date-table-area").querySelector(`.board-height-section[data-board-height="${above.dataset.aboveHeight}"] .matrix-cell[data-matrix-column="${above.dataset.aboveColumn}"]`);
    const top = $("date-results-panel").querySelector(".results-heading").getBoundingClientRect().bottom;
    const heading = cell.closest(".board-height-section").querySelector(".board-height-heading");
    const target = window.scrollY + heading.getBoundingClientRect().top - top - 8;
    const focusTarget = cell.querySelector(".stock-name-button") || cell;
    if (focusTarget === cell) cell.tabIndex = -1;
    focusTarget.focus({preventScroll: true});
    window.scrollTo({top: target, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
    return;
  }
  const button = event.target.closest("[data-industry-scroll]");
  const board = $("date-table-area").querySelector(".industry-board");
  if (button && board) board.scrollBy({ left: Number(button.dataset.industryScroll) * (board.clientWidth - 25), behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
});
for (const type of ["pointerover", "pointerout"]) {
  $("date-table-area").addEventListener(type, event => {
    if (event.pointerType === "touch") return;
    const code = event.target.closest("[data-card-code]")?.dataset.cardCode;
    const related = event.relatedTarget?.closest?.("[data-card-code]");
    const area = event.currentTarget;
    if (!code || (related?.dataset.cardCode === code && area.contains(related))) return;
    for (const card of area.querySelectorAll(`[data-card-code="${CSS.escape(code)}"]`)) {
      card.classList.toggle("stock-card-hovered", type === "pointerover");
    }
  });
}
document.querySelectorAll("[data-grouping]").forEach(button => button.addEventListener("click", () => {
  if (state.grouping === button.dataset.grouping) return;
  state.grouping = button.dataset.grouping;
  if ((state.dateDetail || "up") === "up" && state.dateData && state.dateQuery === String(getDateQuery())) renderDate(state.dateData);
  else renderDateDetails();
  updateURL();
}));
$("industry-layout-switch").addEventListener("click", event => {
  const button = event.target.closest("[data-industry-layout]");
  if (!button || button.dataset.industryLayout === state.industryLayout) return;
  state.industryLayout = button.dataset.industryLayout;
  renderDateDetails();
  updateURL();
});
$("date-detail-mode-switch").addEventListener("click", event => {
  const button = event.target.closest("[data-date-detail-mode]");
  if (!button || button.dataset.dateDetailMode === (state.dateDetailMode || "detailed")) return;
  state.dateDetailMode = button.dataset.dateDetailMode;
  renderDateDetails();
});
$("date-detail-tabs").addEventListener("click", event => {
  const button = event.target.closest("[data-date-detail]");
  if (!button || (state.dateDetail || "up") === button.dataset.dateDetail) return;
  state.dateDetail = button.dataset.dateDetail;
  for (const tab of $("date-detail-tabs").querySelectorAll("[data-date-detail]")) {
    const active = tab === button;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
  }
  $("date-detail-panel").setAttribute("aria-labelledby", button.id);
  if (state.dateDetail === "broken" && $("trade-date").value) {
    // Reopening the tab retries immediately, even before the next background poll.
    void loadDateBroken(String(getDateQuery()), Boolean(currentDateBroken()?.retryAt));
  }
  renderDateDetails();
});
$("date-detail-tabs").addEventListener("keydown", event => {
  const tab = event.target.closest("[data-date-detail]");
  if (!tab || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const tabs = [...event.currentTarget.querySelectorAll("[data-date-detail]:not([hidden])")];
  const step = event.key === "ArrowRight" ? 1 : -1;
  const next = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs.at(-1)
    : tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length];
  next.focus();
  next.click();
});
for (const [param, field, id] of STOCK_FILTERS) {
  $(id).addEventListener("change", event => {
    rememberStockFilter(param, event.target.checked);
    if (param.startsWith("relation_")) setRelationFilters();
    else {
      state[field] = event.target.checked;
      loadDate({quiet: true});
    }
  });
}
$("date-table-area").addEventListener("click", event => {
  const button = event.target.closest("[data-edit-stock-tags]");
  if (button) openStockEditor(button.dataset.editStockTags);
});
["close-tags", "cancel-tags"].forEach(id => $(id).addEventListener("click", () => finishStockEditor()));
document.addEventListener("pointerover", event => {
  if (event.pointerType === "touch") return;
  const target = event.target.closest("[data-edit-stock-note], [data-edit-stock-tags]");
  if (!target || target.contains(event.relatedTarget)) return;
  const {editStockNote, editStockTags} = target.dataset;
  const code = editStockNote || editStockTags;
  if (!code) return;
  clearTimeout(state.editorPrefetchTimer);
  state.editorPrefetchTimer = setTimeout(() => {
    if ($("tag-dialog").open || !target.matches(":hover")) return;
    if (canEditTags() || canEditBlacklist()) void request(`/api/stock-tags?code=${code}`, "tags", {prefetch: true}).catch(() => {});
    if (!editStockNote) void request(`/api/stock-note?code=${code}`, "stock-note", {prefetch: true}).catch(() => {});
  }, 60);
});
$("tag-blacklist").addEventListener("change", changeTagBlacklist);
$("tag-editor-list").addEventListener("click", event => {
  const button = event.target.closest("[data-remove-tag]");
  if (button) { state.tagDraft.splice(Number(button.dataset.removeTag), 1); renderTagEditor(); }
});
$("tag-new").addEventListener("input", onTagSuggestionInput);
$("tag-new").addEventListener("focus", () => { state.tagSuggestionsActive = true; renderTagSuggestions(); });
$("tag-new").addEventListener("keydown", onTagSuggestionKeydown);
$("tag-new").addEventListener("blur", event => { if (!$("tag-new-suggestions").contains(event.relatedTarget)) hideTagSuggestions(); });
$("tag-new-suggestions").addEventListener("mousedown", event => event.preventDefault());
$("tag-new-suggestions").addEventListener("click", event => { const button = event.target.closest("[data-existing-tag-index]"); if (button) chooseExistingTag(Number(button.dataset.existingTagIndex)); });
$("tag-dialog").addEventListener("scroll", positionTagSuggestions, true);
window.addEventListener("resize", positionTagSuggestions);
document.addEventListener("pointerdown", event => { if (!event.target.closest(".tag-new-picker")) hideTagSuggestions(); });
$("add-tag").addEventListener("click", () => { if (state.tagEditorData) addTagDraft(); });
$("tag-editor-form").addEventListener("submit", event => { event.preventDefault(); finishStockEditor(true); });
$("retry-stock-tags").addEventListener("click", () => loadEditorTags(state.tagEditingCode));
$("add-stock-province").addEventListener("change", event => { if (event.target.value) editStockProvince(undefined, event.target.value); });
$("stock-province-list").addEventListener("change", event => {
  if (event.target.matches("[data-stock-province]")) editStockProvince(Number(event.target.dataset.stockProvince), event.target.value);
});
$("stock-province-list").addEventListener("click", event => {
  const remove = event.target.closest("[data-remove-stock-province]");
  if (remove) editStockProvince(Number(remove.dataset.removeStockProvince));
});
$("retry-stock-note").addEventListener("click", () => loadEditorNotes(state.noteEditingCode, true));
$("stock-note-content").addEventListener("input", updateStockNoteControls);
$("stock-note-time").addEventListener("input", updateStockNoteControls);
$("add-stock-note-date").addEventListener("click", () => expandStockNoteDate());
$("remove-stock-note-date").addEventListener("click", () => removeStockNoteDate());
$("stock-editor-notes").addEventListener("keydown", stockNoteKeydown);
$("stock-note-history").addEventListener("input", scheduleStockNoteAutosave);
$("stock-note-history").addEventListener("change", scheduleStockNoteAutosave);
$("stock-editor-notes").addEventListener("compositionstart", () => { state.noteComposing = true; clearTimeout(state.noteAutosaveTimer); });
$("stock-editor-notes").addEventListener("compositionend", event => {
  state.noteComposing = false;
  if (event.target.closest("[data-note-id]")) scheduleStockNoteAutosave();
});
$("stock-note-history").addEventListener("click", event => {
  const date = event.target.closest("[data-note-add-date]");
  if (date) expandStockNoteDate(Number(date.dataset.noteAddDate));
  const removeDate = event.target.closest("[data-note-remove-date]");
  if (removeDate) removeStockNoteDate(Number(removeDate.dataset.noteRemoveDate));
  const remove = event.target.closest("[data-delete-note]");
  if (remove) changeStockNoteEntryEditor(event, Number(remove.dataset.deleteNote), "delete");
});
$("undo-stock-note").addEventListener("click", event => { if (state.noteUndoId) changeStockNoteEntryEditor(event, state.noteUndoId, "restore"); });
for (const container of [$("date-table-area"), $("date-highlights"), $("stock-profile-note"), $("minute-stock-note"), $("seven-runs"), $("intraday-comparison-demo")]) {
  container.addEventListener("click", event => {
    const preview = event.target.closest("[data-note-preview-code]");
    if (preview) return openStockNoteReader(preview.dataset.notePreviewCode);
    const button = event.target.closest("[data-edit-stock-note]");
    if (button) openStockEditor(button.dataset.editStockNote, true);
  });
  for (const name of ["pointerover", "focusin"]) container.addEventListener(name, event => {
    const button = event.target.closest(".stock-note-button");
    if (button && !button.contains(event.relatedTarget)) showStockNoteTooltip(button);
  });
  for (const name of ["pointerout", "focusout"]) container.addEventListener(name, event => {
    const button = event.target.closest(".stock-note-button");
    if (button && !button.contains(event.relatedTarget)) scheduleStockNoteTooltipHide();
  });
  new MutationObserver(() => {
    if (state.noteTooltipAnchor && !state.noteTooltipAnchor.isConnected) hideStockNoteTooltip();
  }).observe(container, {childList: true, subtree: true});
}
for (const name of ["pointerenter", "focusin"]) $("stock-note-tooltip").addEventListener(name, () => clearTimeout(state.noteTooltipTimer));
for (const name of ["pointerleave", "focusout"]) $("stock-note-tooltip").addEventListener(name, scheduleStockNoteTooltipHide);
document.addEventListener("scroll", event => { if (!$("stock-note-tooltip").contains(event.target)) hideStockNoteTooltip(); }, true);
document.addEventListener("keydown", event => { if (event.key === "Escape") hideStockNoteTooltip(); });
window.addEventListener("resize", hideStockNoteTooltip);
window.addEventListener("resize", resizeStockNoteContents);
for (const name of ["pointerover", "focusin"]) document.addEventListener(name, event => {
  const button = event.target.closest("[data-shareholder-code]");
  if (button && !button.contains(event.relatedTarget)) showShareholderTooltip(button);
});
for (const name of ["pointerout", "focusout"]) document.addEventListener(name, event => {
  const button = event.target.closest("[data-shareholder-code]");
  if (button && !button.contains(event.relatedTarget)) scheduleShareholderHide();
});
document.addEventListener("click", event => {
  const icon = event.target.closest("[data-shareholder-code]");
  if (icon) { event.preventDefault(); toggleShareholderTooltip(icon); return; }
  if (event.target.closest("[data-shareholder-info]")) { openShareholderInfo(); return; }
  if (event.target.closest("#shareholder-info-dialog")) return;
  const tab = event.target.closest("[data-shareholder-tab]");
  if (tab) { switchShareholderTab(tab.dataset.shareholderTab); return; }
  if (event.target.closest("[data-shareholder-more]") && state.shareholderData) {
    state.shareholderLimit += 50;
    const tooltip = $("shareholder-tooltip"), top = tooltip.scrollTop;
    updateShareholderTooltip();
    tooltip.scrollTop = top;
    tooltip.focus({preventScroll: true});
    clearTimeout(state.shareholderTimer);
    return;
  }
  const peer = event.target.closest("[data-shareholder-peer]");
  if (peer) {
    hideShareholderTooltip();
    chooseStock({code: peer.dataset.shareholderPeer, name: peer.dataset.peerName});
  } else if (!event.target.closest("#shareholder-tooltip")) hideShareholderTooltip();
});
for (const name of ["pointerenter", "focusin"]) $("shareholder-tooltip").addEventListener(name, () => clearTimeout(state.shareholderTimer));
for (const name of ["pointerleave", "focusout"]) $("shareholder-tooltip").addEventListener(name, scheduleShareholderHide);
$("shareholder-tooltip").addEventListener("change", event => {
  const input = event.target.closest("[data-shareholder-block-group]");
  if (!input || !state.shareholderData) return;
  const tooltip = $("shareholder-tooltip"), group = SHAREHOLDER_FILTER_GROUPS.find(item => item.id === input.dataset.shareholderBlockGroup);
  for (const type of group.types) state.shareholderBlockedTypes.set(type, input.checked);
  syncShareholderAlertIcons();
  PersonalPreferences.write("shareholder_blocked_types", [...state.shareholderBlockedTypes]);
  state.shareholderLimit = 50;
  updateShareholderTooltip();
  tooltip.scrollTop = 0;
  [...tooltip.querySelectorAll("[data-shareholder-block-group]")].find(item => item.dataset.shareholderBlockGroup === group.id)?.focus({preventScroll: true});
  clearTimeout(state.shareholderTimer);
  tooltip.style.maxHeight = `${Math.min(460, window.innerHeight - tooltip.getBoundingClientRect().top - 12)}px`;
});
document.addEventListener("scroll", event => { if (!$("shareholder-tooltip").contains(event.target) && !$("shareholder-info-dialog").contains(event.target)) hideShareholderTooltip(); }, true);
document.addEventListener("keydown", event => {
  const tab = event.target.closest("[data-shareholder-tab]");
  if (tab && ["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
    event.preventDefault();
    const tabs = ["common", "float", "holders", "subsidiaries"], index = tabs.indexOf(tab.dataset.shareholderTab);
    switchShareholderTab(event.key === "Home" ? tabs[0] : event.key === "End" ? tabs.at(-1) : tabs[(index + (event.key === "ArrowLeft" ? tabs.length - 1 : 1)) % tabs.length]);
    return;
  }
  if (event.key === "Escape" && $("shareholder-info-dialog").open) {
    event.preventDefault();
    $("shareholder-info-dialog").close();
    return;
  }
  const icon = event.target.closest("[data-shareholder-code]");
  if (icon && event.key === "ArrowDown") {
    event.preventDefault();
    showShareholderTooltip(icon).then(() => {
      if (state.shareholderAnchor === icon) $("shareholder-tooltip").focus({preventScroll: true});
    });
  }
  if (event.key === "Escape" && state.shareholderAnchor) {
    const anchor = state.shareholderAnchor;
    hideShareholderTooltip();
    // Restoring focus must not trigger a new popup.
    anchor.focus({preventScroll: true});
    hideShareholderTooltip();
  }
});
window.addEventListener("resize", hideShareholderTooltip);
$("close-shareholder-info").addEventListener("click", () => $("shareholder-info-dialog").close());
new MutationObserver(() => {
  if (state.shareholderAnchor && (!state.shareholderAnchor.isConnected || state.shareholderAnchor.getClientRects().length === 0)) hideShareholderTooltip();
}).observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"]});
$("stock-note-form").addEventListener("submit", saveStockNoteEditor);
$("tag-dialog").addEventListener("cancel", event => { event.preventDefault(); finishStockEditor(); });
$("date-table-area").addEventListener("scroll", updateIndustryNavigation, true);
function fillPendingCards() {
  for (const card of $("date-table-area").querySelectorAll("[data-pending-card]")) state.fillCard(card);
}
window.addEventListener("beforeprint", fillPendingCards);
window.addEventListener("keydown", event => {
  if (state.tab === "date" && (event.key === "F3" || (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f")) fillPendingCards();
});
window.addEventListener("scroll", updateIndustryAboveHints, {passive: true});
window.addEventListener("resize", debounce(updateIndustryNavigation, 100));
document.addEventListener("wheel", containRelationWheel, {passive: false});
$("relation-height").addEventListener("input", event => {
  const height = Number(event.target.value);
  if (height >= 600 && height <= 1600) applyRelationHeight(height);
});
$("relation-height").addEventListener("change", event => applyRelationHeight(event.target.value));
$("reset-relation-height").addEventListener("click", () => applyRelationHeight(880));
$("stock-query-form").addEventListener("submit", (event) => { event.preventDefault(); runQuery(); });
$("stock-search").addEventListener("input", () => {
  $("stock-search").setCustomValidity("");
  state.selectedStock = null;
  state.suggestions = [];
  state.suggestionsQuery = "";
  state.requests.search?.abort();
  state.requests["stock-resolve"]?.abort();
  state.requests.stock?.abort();
  state.stockGeneration = (state.stockGeneration || 0) + 1;
  hideSuggestions();
  $("stock-query-button").disabled = false;
  if (!$("stock-search").value.trim()) returnToDate();
});
$("stock-search").addEventListener("input", debounce(searchStocks));
$("stock-search").addEventListener("keydown", (event) => {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === "Escape") { hideSuggestions(); return; }
  if (["ArrowDown", "ArrowUp"].includes(event.key) && !$("stock-suggestions").hidden && state.suggestions.length) {
    event.preventDefault();
    const count = Math.min(15, state.suggestions.length), index = state.suggestionIndex;
    const forward = event.key === "ArrowDown";
    state.suggestionIndex = index < 0 ? (forward ? 0 : count - 1) : (index + (forward ? 1 : -1) + count) % count;
    $("stock-suggestions").querySelectorAll("[role=option]").forEach((button, index) => { button.classList.toggle("focused", index === state.suggestionIndex); button.setAttribute("aria-selected", String(index === state.suggestionIndex)); });
    $("stock-search").setAttribute("aria-activedescendant", `suggestion-${state.suggestionIndex}`); $("stock-suggestions").querySelector(`#suggestion-${state.suggestionIndex}`)?.scrollIntoView({ block: "nearest" });
  } else if (event.key === "Enter" && state.suggestionIndex >= 0 && !$("stock-suggestions").hidden) { event.preventDefault(); chooseStock(state.suggestions[state.suggestionIndex]); }
});
$("stock-suggestions").addEventListener("click", (event) => { const button = event.target.closest("[data-suggestion]"); if (button) chooseStock(state.suggestions[Number(button.dataset.suggestion)]); });
$("recent-stock-list").addEventListener("click", event => {
  const button = event.target.closest("[data-recent-code]");
  if (button) chooseStock({code: button.dataset.recentCode, name: button.dataset.recentName});
});
window.addEventListener("storage", event => {
  PersonalPreferences.handleStorageChange(event);
  if (!PersonalPreferences.local && (event.key === "limit-up-archive.recent-stocks.v1" || event.key === null)) {
    state.recentStocks = readRecentStocks();
    renderRecentStocks();
  }
});
document.addEventListener("click", (event) => { if (!event.target.closest(".stock-picker, #shareholder-tooltip, #shareholder-info-dialog")) hideSuggestions(); });
$("stock-relations").addEventListener("input", event => {
  if (event.target.id !== "relation-peer-search") return;
  state.relationQuery = event.target.value;
  renderPeerSelection();
});
$("stock-relations").addEventListener("keydown", event => {
  const button = event.target.closest("[data-select-peer]");
  if (!button || !["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  const rows = filteredRelationPeers();
  if (!rows.length) return;
  event.preventDefault();
  const current = rows.findIndex(peer => peer.code === state.relationPeerCode);
  const index = event.key === "Home" ? 0 : event.key === "End" ? rows.length - 1 : Math.max(0, Math.min(rows.length - 1, current + (event.key === "ArrowDown" ? 1 : -1)));
  state.relationPeerCode = rows[index].code;
  renderPeerSelection();
  $("relation-peer-list").querySelector('[aria-pressed="true"]')?.scrollIntoView({block: "nearest"});
});
function handleRelationClick(event) {
  const ladder = event.target.closest("[data-cycle-day]");
  if (ladder) { openCycleDayDialog(ladder.dataset.cycleDay, ladder.dataset.cycleStartKnown !== "0"); return; }
  if (!state.relationships) return;
  if (event.target.closest("[data-retry-comparison]")) { loadPeerComparison({retry: true}); return; }
  const sort = event.target.closest("[data-relation-sort]");
  if (sort && setRelationSort(sort.dataset.relationSort)) {
    $("relation-peer-sort").innerHTML = relationSortButtonsHTML();
    $("relation-sort-note").textContent = relationSortNote();
    renderPeerSelection({resetScroll: true});
    $("relation-peer-sort").querySelector('[aria-pressed="true"]')?.focus({preventScroll: true});
    return;
  }
  const peer = event.target.closest("[data-select-peer]");
  if (peer) { state.relationPeerCode = peer.dataset.selectPeer; renderPeerSelection(); return; }
  const stock = event.target.closest("[data-relation-code]");
  if (stock) {
    chooseStock({ code: stock.dataset.relationCode, name: stock.dataset.relationName });
    $("search-workspace").scrollIntoView({ block: "start" });
    return;
  }
  const day = event.target.closest("[data-relation-date]");
  if (day) { event.preventDefault(); $("trade-date").value = day.dataset.relationDate; returnToDate(); $("search-workspace").scrollIntoView({ block: "start" }); }
}
$("stock-relations").addEventListener("click", handleRelationClick);
$("stock-cycles").addEventListener("click", handleRelationClick);
$("stock-chart").addEventListener("click", handleRelationClick);
$("close-cycle-day").addEventListener("click", () => $("cycle-day-dialog").close());
$("cycle-day-pool-switch").addEventListener("click", event => {
  const pool = event.target.closest("[data-cycle-day-pool]")?.dataset.cycleDayPool;
  if (!pool || pool === state.cycleDayPool) return;
  state.cycleDayPool = pool;
  loadCycleDay();
});
$("cycle-day-mode-switch").addEventListener("click", event => {
  const mode = event.target.closest("[data-cycle-day-mode]")?.dataset.cycleDayMode;
  if (!mode || mode === (state.cycleDayMode || "detailed")) return;
  state.cycleDayMode = mode;
  for (const button of event.currentTarget.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.cycleDayMode === mode));
  }
  if (state.cycleDayLadder) renderCycleDayGroups();
});
$("cycle-day-date").addEventListener("change", loadCycleDay);
$("cycle-day-exclude-st").addEventListener("change", loadCycleDay);
$("cycle-day-exclude-gem").addEventListener("change", loadCycleDay);
$("cycle-day-exclude-bse").addEventListener("change", loadCycleDay);
for (const [id, direction] of [["cycle-day-prev", -1], ["cycle-day-next", 1]]) {
  $(id).addEventListener("click", () => {
    const dates = state.meta?.query_dates || state.meta?.dates || [];
    const day = $("cycle-day-date").value;
    const next = direction < 0 ? dates.filter(date => date < day).at(-1) : dates.find(date => date > day);
    if (next) { $("cycle-day-date").value = next; loadCycleDay(); }
  });
}
$("cycle-day-results").addEventListener("click", event => { if (event.target.closest("[data-cycle-day-retry]")) loadCycleDay(); });
$("cycle-day-dialog").addEventListener("close", () => {
  state.requests["cycle-day"]?.abort();
  state.cycleDayLadder = null;
});

async function restoreFromURL({remember = false} = {}) {
  state.requests.search?.abort();
  state.requests["stock-resolve"]?.abort();
  state.stockGeneration = (state.stockGeneration || 0) + 1;
  state.suggestions = [];
  state.suggestionsQuery = "";
  hideSuggestions();
  $("stock-search").setCustomValidity("");
  const params = new URLSearchParams(location.search);
  const requestedDate = params.get("date");
  const archiveDates = state.meta.search_dates || state.meta.query_dates || state.meta.dates;
  const resolveDate = dates => (requestedDate ? dates.findLast(day => day <= requestedDate) || dates[0] : dates.at(-1)) || "";
  const viewParam = params.get("view");
  const view = viewParam === "777" ? "seven" : ["tags", "intraday", "blacklist", "validation"].includes(viewParam) ||
    viewParam === "settings" && (state.meta.capabilities?.local_storage || state.meta.capabilities?.local_ebk_export || state.meta.capabilities?.personal_preferences) ||
    viewParam === "abnormal" && state.meta.capabilities?.abnormal ? viewParam : params.get("code") ? "stock" : "date";
  const tradeDate = $("trade-date");
  if (requestedDate || !tradeDate.value || ["date", "stock", "intraday", "abnormal"].includes(view)) {
    tradeDate.value = resolveDate(archiveDates);
  }
  const layout = params.get("layout");
  if (view === "date" || layout !== null) {
    const grouping = layout === "horizontal" ? params.get("grouping") : layout;
    state.grouping = ["region", "pinyin", "code"].includes(grouping) ? grouping : "industry";
    state.industryLayout = layout === "horizontal" ? "horizontal" : "vertical";
  }
  for (const [param, field, id, defaultChecked] of STOCK_FILTERS) {
    $(id).checked = state[field] = readStockFilter(param, params.get(param), defaultChecked);
  }
  for (const [param, id] of [...SEVEN_FILTERS, ["timeline_gem", "minute-timeline-exclude-gem"]]) {
    // Earlier URLs used 1 to opt out of exclusion.
    const legacy = params.get(param);
    $(id).checked = readStockFilter(param, legacy === "1" ? "0" : legacy === "0" ? "1" : null, true);
  }
  if (view === "tags") state.tagManagerName = params.get("tag") || "";
  if (view === "abnormal") abnormalPage.restore(params, resolveDate(state.meta.query_dates || state.meta.dates));
  if (view === "intraday") {
    state.intradayPane = params.get("minute_tab") === "compare" ? "compare" : "mainboard";
    state.intradayDate = resolveDate(state.meta.minute_dates || archiveDates);
    state.minuteMatchDate = params.get("minute_match") === "1" ? state.intradayDate : null;
    // Old links store their first selection in minute_code.
    state.minuteSectorCodes = [...new Set((params.get("minute_sectors") || "").toUpperCase().split(",").filter(code => /^(?:TDX|THS)\d{6}$/.test(code)))];
    const visible = new Set([params.get("minute_code"), ...(params.get("minute_compare") || "").split(",")].filter(code => /^\d{6}$/.test(code)));
    state.minuteHiddenCodes = new Set((params.get("minute_hidden") || "").split(",").filter(code => /^\d{6}$/.test(code) && !visible.has(code)));
    state.minuteCompareCodes = [...visible];
    $("minute-compare-search").value = "";
  }
  state.selectedStock = view === "stock" ? {code: params.get("code"), name: ""} : null;
  $("stock-search").value = state.selectedStock?.code || "";
  updateDateNavigation();
  setView(view, false);
  // Initial loads and history traversal may normalize a URL, but never add a visit.
  updateURL({replace: true});
  if (view === "intraday") { if (state.intradayPane !== "compare") await loadIntraday(); }
  else if (view === "validation") {
    window.ModelValidation.restore(params);
    setView("validation");
    await window.ModelValidation.load();
  }
  else if (view === "seven") await loadSeven();
  else if (view === "tags") await loadTagManager();
  else if (view === "blacklist") await loadBlacklist();
  else if (view === "settings") await loadStorageSettings();
  else if (view === "abnormal") await abnormalPage.load();
  else if (view === "stock") await loadStock({remember});
  else await loadDate({restorePreview: remember});
}

function applyPersonalPreferences(keys) {
  if (keys.includes("deferred_industry_columns") && state.tab === "date" && state.grouping === "industry") {
    refreshIndustryOrder($("date-table-area").querySelector(".industry-board"));
  }
  if (keys.includes(SEARCH_DEFAULT_SORT_KEY)) applySearchDefaultSort(PersonalPreferences.read(SEARCH_DEFAULT_SORT_KEY));
  if (keys.includes(RELATION_HEIGHT_KEY)) applyRelationHeight(readRelationHeight(), false);
  if (keys.includes(RECENT_STOCKS_KEY)) {
    state.recentStocks = readRecentStocks();
    renderRecentStocks();
  }
  if (keys.includes(RECENT_TREND_TARGETS_KEY)) globalThis.intradayComparisonUI?.refreshRecentTargets();
  if (keys.includes("shareholder_blocked_types")) {
    state.shareholderBlockedTypes = null;
    syncShareholderAlertIcons();
    if (state.shareholderData) updateShareholderTooltip();
  }
  for (const filter of STOCK_FILTERS) {
    if (keys.includes(filter[0])) applySharedStockFilter(filter, readStockFilter(filter[0], null, filter[3]));
  }
  for (const [param, id] of SEVEN_FILTERS) {
    if (keys.includes(param)) $(id).checked = readStockFilter(param, null, true);
  }
  if (state.tab === "seven" && SEVEN_FILTERS.some(([key]) => keys.includes(key))) loadSeven();
  if (keys.includes("compare_bse") && state.tab === "intraday" && state.intradayPane === "compare") globalThis.intradayComparisonUI?.syncContext();
  if (keys.includes("timeline_gem")) {
    $("minute-timeline-exclude-gem").checked = readStockFilter("timeline_gem", null, true);
    if (state.tab === "intraday" && state.intradayPane !== "compare") loadMinuteTimeline();
  }
  if (keys.some(key => key.startsWith("abnormal_"))) abnormalPage.refreshFilters();
}

async function initialize() {
  clearTimeout(state.startupRetry);
  $("latest-date").disabled = true;
  $("stock-query-button").disabled = true;
  $("date-subtitle").textContent = "正在读取交易日…";
  $("date-table-area").setAttribute("aria-busy", "true");
  $("date-table-area").innerHTML = loadingHTML();
  for (const id of ["trade-date", "minute-date", "cycle-day-date", "abnormal-date"]) globalThis.TradingCalendar?.sync($(id), []);
  try {
    clearError();
    const meta = await request("/api/meta", "meta");
    if (!meta) return;
    await PersonalPreferences.initialize(meta.capabilities?.personal_preferences, applyPersonalPreferences, renderPreferenceStatus, () => reloadChangedArchive());
    state.meta = meta;
    applyPersonalPreferences([SEARCH_DEFAULT_SORT_KEY, RELATION_HEIGHT_KEY, RECENT_STOCKS_KEY, RECENT_TREND_TARGETS_KEY, "shareholder_blocked_types"]);
    // Older versions kept a few complete query responses (including stock notes) on this origin.
    if (meta.capabilities?.personal_preferences && typeof caches !== "undefined") {
      await caches.delete("lianban-query-v1").catch(() => {});
    }
    renderMeta(meta);
    await restoreFromURL({remember: true});
    if (state.tab !== "date") restoreStockPreview();
  } catch (error) {
    $("date-table-area").setAttribute("aria-busy", "false");
    if (error.preference) {
      renderPreferenceStatus(error, initialize);
      $("date-subtitle").textContent = "正在等待个人设置…";
      if (error.temporary) state.startupRetry = setTimeout(initialize, 5000);
      return;
    }
    showError(error, initialize);
    if (!state.meta) {
      $("date-subtitle").textContent = "交易日列表暂未加载，5 秒后自动重试。";
      $("date-table-area").innerHTML = emptyHTML("正在等待本地服务响应", "连接恢复后将自动显示交易日和行情。", "calendar");
      state.startupRetry = setTimeout(initialize, 5000);
    } else {
      $("date-table-area").innerHTML = emptyHTML("页面暂未加载完成", "请点击上方「重新加载」。", "calendar");
    }
  }
}

function updateBackToTop() {
  $("back-to-top").hidden = window.scrollY < window.innerHeight;
}

$("back-to-top").addEventListener("click", () => {
  window.scrollTo({top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
});
window.addEventListener("scroll", updateBackToTop, {passive: true});
window.addEventListener("resize", updateBackToTop);
window.addEventListener("pageshow", updateBackToTop);
updateBackToTop();

window.addEventListener("popstate", () => { if (state.meta) return restoreFromURL(); });
window.addEventListener("storage", syncStockFilter);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.meta) { refreshMeta(); PersonalPreferences.refresh(); }
});
new ResizeObserver(updateQueryStickyOffset).observe($("stock-sticky"));
// A comparison with several volume charts can grow past the normal chart height.
const minuteWorkspace = $("minute-chart").closest(".minute-workspace");
let minuteWorkspaceWidth = 0;
new ResizeObserver(([{contentRect: {width}}]) => {
  if (!width) return;
  if (!$("minute-sector-panel").hidden) {
    const height = $("minute-chart").parentElement.getBoundingClientRect().height;
    minuteWorkspace.style.setProperty("--minute-last-chart-height", `${height}px`);
  } else if (width !== minuteWorkspaceWidth) {
    minuteWorkspace.style.removeProperty("--minute-last-chart-height");
  }
  minuteWorkspaceWidth = width;
}).observe(minuteWorkspace);
loadSiteLinks();
initialize();
// Expose font readiness for local preview checks without changing page content.
document.fonts.ready.then(() => {
  const loaded = [...document.fonts].filter(face => face.family.replaceAll('"', "") === "Noto Sans SC" && face.status === "loaded");
  document.documentElement.dataset.uiFont = loaded.length ? "Noto Sans SC" : "fallback";
  document.documentElement.dataset.uiFontWeights = loaded.map(face => face.weight).join(",");
});

setInterval(maybeAutoAnnouncement, 5000);
setInterval(() => { state.autoAnnouncementChecked = false; maybeAutoAnnouncement(); }, 300000);
document.addEventListener("visibilitychange", maybeAutoAnnouncement);
setTimeout(maybeAutoAnnouncement, 1500);

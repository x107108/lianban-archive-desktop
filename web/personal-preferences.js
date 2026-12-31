"use strict";

// The old browser key names remain necessary for migration and for read-only sites.
globalThis.PersonalPreferences = (() => {
  const filterKeys = [
    "exclude_st", "exclude_gem", "exclude_star", "exclude_bse", "relation_exclude_st", "relation_exclude_gem", "relation_exclude_bse", "relation_exclude_latest",
    "seven_st", "seven_gem", "seven_bse", "timeline_gem", "compare_bse", "abnormal_st", "abnormal_gem", "abnormal_bse", "abnormal_star", "abnormal_fund",
  ];
  const instantKeys = ["deferred_industry_columns"];
  const browserKeys = {
    recent_stocks: "limit-up-archive.recent-stocks.v1",
    recent_trend_targets: "limit-up-archive.recent-trend-targets.v1",
    search_default_sort: "limit-up-archive.search-default-sort.v1",
    deferred_industry_columns: "limit-up-archive.deferred-industry-columns.v1",
    relation_height: "limit-up-archive.relation-height.v1",
    stock_preview_tab: "limit-up-archive.stock-preview-tab.v1",
    stock_preview_clue_tab: "limit-up-archive.stock-preview-clue-tab.v1",
    stock_preview_holder_tab: "limit-up-archive.stock-preview-holder-tab.v1",
    shareholder_blocked_types: "limit-up-archive.shareholder-blocked-types.v1",
    ...Object.fromEntries(filterKeys.map(key => [key, "limit-up-archive.stock-filter." + key])),
  };
  const endpoint = "/api/settings/preferences";
  const reconnectDelays = [1000, 2000, 4000, 5000];
  let mode = "loading", storageId, channel, changed, syncStatus, archiveChanged;
  let saved = {}, pending = new Map(), queue = Promise.resolve();
  let retryTimer, retryCount = 0;

  function normalizeRecentStocks(items) {
    const seen = new Set();
    return (Array.isArray(items) ? items : []).filter(stock => {
      if (!stock || typeof stock.code !== "string" || !/^\d{6}$/.test(stock.code) || typeof stock.name !== "string" || !stock.name.trim() || stock.name.length > 80 || seen.has(stock.code)) return false;
      seen.add(stock.code);
      return true;
    }).slice(0, 10).map(stock => ({code: stock.code, name: stock.name.trim()}));
  }

  function browserRaw(key) {
    try { return localStorage.getItem(key); }
    catch { return null; }
  }

  function scopedStorageKey(key) {
    return mode === "local" && storageId ? `${browserKeys[key]}.${storageId}` : browserKeys[key];
  }

  function decode(key, raw) {
    if (raw == null) return undefined;
    if (filterKeys.includes(key)) {
      const bit = raw.split(":", 1)[0];
      return bit === "1" ? true : bit === "0" ? false : undefined;
    }
    if (key === "relation_height") {
      const height = Number(raw);
      return raw.trim() && Number.isFinite(height) ? Math.min(1600, Math.max(600, Math.round(height))) : undefined;
    }
    try {
      const value = JSON.parse(raw);
      if (key.startsWith("stock_preview_")) return typeof value === "string" ? value : undefined;
      if (key === "search_default_sort") return value === "time" || value === "subgroup" ? value : undefined;
      if (key === "deferred_industry_columns") {
        return value && typeof value === "object" && !Array.isArray(value) && Object.entries(value).every(([scope, labels]) =>
          /^\d{4}-\d{2}-\d{2}\/(up|broken|down)$/.test(scope) && Array.isArray(labels) &&
          labels.every(label => typeof label === "string" && label.trim())) ? value : undefined;
      }
      if (!Array.isArray(value)) return undefined;
      if (key === "shareholder_blocked_types") {
        return value.filter(pair => Array.isArray(pair) && pair.length === 2 && typeof pair[0] === "string" && pair[0].trim() && typeof pair[1] === "boolean");
      }
      return normalizeRecentStocks(value);
    } catch { return undefined; }
  }

  function read(key) {
    if (mode === "browser") return decode(key, browserRaw(browserKeys[key]));
    if (instantKeys.includes(key) && storageId) {
      const cached = decode(key, browserRaw(scopedStorageKey(key)));
      if (cached !== undefined) return cached;
    }
    return pending.has(key) ? pending.get(key) : saved[key];
  }

  function handleStorageChange(event) {
    for (const key of ["search_default_sort", "deferred_industry_columns"]) {
      if (event.key === scopedStorageKey(key) || event.key === null) changed?.([key]);
    }
  }

  async function request(body) {
    let response;
    try {
      response = await fetch(endpoint, {cache: "no-store", ...(body && {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body), keepalive: true,
      })});
      const result = await response.json();
      if (!response.ok) throw new Error(result?.error || "未能读写本地个人设置");
      return result;
    } catch (error) {
      const temporary = error.name === "TypeError" || [502, 503, 504].includes(response?.status);
      const action = body ? "个人设置尚未保存" : "个人设置暂未同步";
      const message = temporary ? action + "，连接恢复后将自动重试。" :
        error.name === "SyntaxError" ? action + "，本地服务返回的数据格式异常。" : error.message;
      throw Object.assign(new Error(message), {preference: true, temporary, status: response?.status});
    }
  }

  // Serialize changes within this tab. Each write carries the identity of the opened archive.
  function enqueue(operation, retry) {
    queue = queue.then(operation).then(() => true, error => {
      // A background read must never replace a pending save or its retry.
      if (retry === refresh && pending.size) return false;
      clearTimeout(retryTimer);
      if (error.temporary) {
        const delay = reconnectDelays[retryCount++];
        retryTimer = setTimeout(retry, delay ?? 30000);
        if (retry === refresh && delay) return false;
      }
      syncStatus?.(error, retry);
      return false;
    });
    return queue;
  }

  function accept(snapshot, written = {}) {
    if (snapshot.storage_id !== storageId) { archiveChanged(); return; }
    const before = {...saved, ...Object.fromEntries(pending)};
    for (const key of instantKeys) before[key] = read(key);
    for (const [key, value] of Object.entries(written)) {
      if (pending.get(key) === value) pending.delete(key);
    }
    saved = snapshot.values;
    if (!pending.size) {
      clearTimeout(retryTimer);
      retryCount = 0;
      syncStatus?.(null);
    }
    const keys = Object.keys(browserKeys).filter(key => JSON.stringify(before[key]) !== JSON.stringify(read(key)));
    if (keys.length) changed?.(keys);
  }

  function flush() {
    return enqueue(async () => {
      if (!pending.size || !storageId) return;
      const values = Object.fromEntries(pending);
      accept(await request({storage_id: storageId, values}), values);
      channel?.postMessage(storageId);
    }, flush);
  }

  function write(key, value) {
    if (mode === "browser") {
      const raw = filterKeys.includes(key) ? (value ? "1:" : "0:") + Date.now() : JSON.stringify(value);
      try { localStorage.setItem(browserKeys[key], raw); } catch {}
      return;
    }
    // A new tab can open before the archive has acknowledged the write.
    if (instantKeys.includes(key) && storageId) {
      try { localStorage.setItem(scopedStorageKey(key), JSON.stringify(value)); } catch {}
    }
    pending.set(key, value);
    if (storageId) return flush();
  }

  function refresh() {
    if (mode !== "local" || !storageId) return;
    return enqueue(async () => accept(await request()), refresh);
  }

  async function initialize(local, onChange, onSyncStatus, onArchiveChanged = () => location.reload()) {
    changed = onChange;
    syncStatus = onSyncStatus;
    archiveChanged = onArchiveChanged;
    if (!local) {
      mode = "browser";
      for (const [key, value] of pending) write(key, value);
      pending.clear();
      return;
    }
    mode = "local";
    let snapshot = await request();
    const rawValues = {}, legacyValues = {};
    for (const key of Object.keys(browserKeys)) {
      const raw = browserRaw(browserKeys[key]), value = decode(key, raw);
      if (value !== undefined) { rawValues[key] = raw; legacyValues[key] = value; }
    }
    const migrated = Object.keys(legacyValues).length > 0;
    if (migrated) {
      snapshot = await request({storage_id: snapshot.storage_id, migrate: true, values: legacyValues});
      for (const [key, raw] of Object.entries(rawValues)) {
        if (Object.hasOwn(snapshot.values, key) && browserRaw(browserKeys[key]) === raw) {
          try { localStorage.removeItem(browserKeys[key]); } catch {}
        }
      }
    }
    saved = snapshot.values;
    storageId = snapshot.storage_id;
    if (typeof BroadcastChannel === "function") {
      channel?.close();
      channel = new BroadcastChannel("lianban-personal-preferences");
      channel.onmessage = event => { if (event.data === storageId) refresh(); };
      if (migrated) channel.postMessage(storageId);
    }
    if (pending.size) await flush();
    else syncStatus?.(null);
  }

  return {initialize, read, write, refresh, flush, handleStorageChange, normalizeRecentStocks, get local() {return mode === "local";}};
})();

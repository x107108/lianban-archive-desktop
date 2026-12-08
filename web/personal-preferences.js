"use strict";

// The old browser key names remain necessary for migration and for read-only sites.
globalThis.PersonalPreferences = (() => {
  const filterKeys = [
    "exclude_st", "exclude_gem", "exclude_star", "exclude_bse", "relation_exclude_st", "relation_exclude_gem", "relation_exclude_bse", "relation_exclude_latest",
    "seven_st", "seven_gem", "seven_bse", "timeline_gem", "compare_bse", "abnormal_st", "abnormal_gem", "abnormal_bse", "abnormal_star", "abnormal_fund",
  ];
  const browserKeys = {
    recent_stocks: "limit-up-archive.recent-stocks.v1",
    recent_trend_targets: "limit-up-archive.recent-trend-targets.v1",
    relation_height: "limit-up-archive.relation-height.v1",
    shareholder_blocked_types: "limit-up-archive.shareholder-blocked-types.v1",
    ...Object.fromEntries(filterKeys.map(key => [key, "limit-up-archive.stock-filter." + key])),
  };
  const endpoint = "/api/settings/preferences";
  let mode = "loading", storageId, channel, changed, failed;
  let saved = {}, pending = new Map(), queue = Promise.resolve();

  function normalizeRecentStocks(items) {
    const seen = new Set();
    return (Array.isArray(items) ? items : []).filter(stock => {
      if (!stock || typeof stock.code !== "string" || !/^\d{6}$/.test(stock.code) || typeof stock.name !== "string" || !stock.name.trim() || stock.name.length > 80 || seen.has(stock.code)) return false;
      seen.add(stock.code);
      return true;
    }).slice(0, 10).map(stock => ({code: stock.code, name: stock.name.trim()}));
  }

  function legacyRaw(key) {
    try { return localStorage.getItem(browserKeys[key]); }
    catch { return null; }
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
      const list = JSON.parse(raw);
      if (!Array.isArray(list)) return undefined;
      if (key === "shareholder_blocked_types") {
        return list.filter(pair => Array.isArray(pair) && pair.length === 2 && typeof pair[0] === "string" && pair[0].trim() && typeof pair[1] === "boolean");
      }
      return normalizeRecentStocks(list);
    } catch { return undefined; }
  }

  function read(key) {
    if (mode === "browser") return decode(key, legacyRaw(key));
    return pending.has(key) ? pending.get(key) : saved[key];
  }

  async function request(body) {
    const response = await fetch(endpoint, {cache: "no-store", ...(body && {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body), keepalive: true,
    })});
    const result = await response.json();
    if (!response.ok) throw new Error(result?.error || "未能读写本地个人设置");
    return result;
  }

  // Serialize changes within this tab. Each write carries the identity of the opened archive.
  function enqueue(operation, retry) {
    queue = queue.then(operation).then(() => true, error => {
      failed?.(error, retry);
      return false;
    });
    return queue;
  }

  function accept(snapshot, written = {}) {
    if (snapshot.storage_id !== storageId) { location.reload(); return; }
    const before = {...saved, ...Object.fromEntries(pending)};
    for (const [key, value] of Object.entries(written)) {
      if (pending.get(key) === value) pending.delete(key);
    }
    saved = snapshot.values;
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
    pending.set(key, value);
    if (storageId) return flush();
  }

  function refresh() {
    if (mode !== "local" || !storageId) return;
    return enqueue(async () => accept(await request()), refresh);
  }

  async function initialize(local, onChange, onError) {
    changed = onChange;
    failed = onError;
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
      const raw = legacyRaw(key), value = decode(key, raw);
      if (value !== undefined) { rawValues[key] = raw; legacyValues[key] = value; }
    }
    const migrated = Object.keys(legacyValues).length > 0;
    if (migrated) {
      snapshot = await request({storage_id: snapshot.storage_id, migrate: true, values: legacyValues});
      for (const [key, raw] of Object.entries(rawValues)) {
        if (Object.hasOwn(snapshot.values, key) && legacyRaw(key) === raw) {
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
  }

  return {initialize, read, write, refresh, flush, normalizeRecentStocks, get local() {return mode === "local";}};
})();

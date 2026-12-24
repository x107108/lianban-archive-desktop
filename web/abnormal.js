"use strict";

const abnormalPage = (() => {
  const panes = ["metrics", "confirmed", "watch", "suspended"];
  const quoteBatchSize = 12;
  const distanceLimit = 50;
  const refreshInterval = 30 * 60 * 1000;
  const filters = [
    ["abnormal-exclude-st", "abnormal_st"],
    ["abnormal-exclude-gem", "abnormal_gem"],
    ["abnormal-exclude-star", "abnormal_star"],
    ["abnormal-exclude-fund", "abnormal_fund"],
    ["abnormal-exclude-bse", "abnormal_bse"],
  ];
  const shFundPrefixes = new Set([
    "500", "501", "502", "510", "511", "512", "513", "515", "516", "517", "518", "519",
    "526", "530", "551", "560", "561", "562", "563", "565", "566", "567", "581", "587", "588", "589",
  ]);
  const model = {date: "", pane: "metrics", query: "", showDistant: false, quotes: new Map()};
  let refreshTimer, suspensionPoll, refreshDue = false, loadGeneration = 0, quoteGeneration = 0;

  const dates = () => state.meta?.query_dates || [];
  const paneId = pane => "abnormal-" + pane;
  const tabId = pane => "abnormal-tab-" + pane;
  const missing = "—";
  const signed = value => value == null ? missing : (value > 0 ? "+" : "") + numberValue(value, 2) + "%";
  const price = value => value == null ? missing : "¥" + numberValue(value, 2);
  const range = (start, end) => start && end ? start + " 至 " + end : missing;
  const tone = value => value > 0 ? "abnormal-positive" : value < 0 ? "abnormal-negative" : "";
  const cell = (content, classes = "") => '<td class="' + classes + '">' + content + "</td>";
  const emptyRow = (message, columns = 6) => '<tr><td class="abnormal-empty" colspan="' + columns + '">' + escapeHTML(message) + "</td></tr>";
  const note = value => value ? "<small>" + escapeHTML(value) + "</small>" : "";

  function sourceLink(url, title) {
    return url?.startsWith("https://") ?
      '<a href="' + escapeHTML(url) + '" target="_blank" rel="noopener noreferrer">' + escapeHTML(title) + "</a>" : missing;
  }

  function security(row, sub = "", name = row.name) {
    const period = row.monitor_period;
    const dates = period ? `<span class="abnormal-flag-period">${escapeHTML(range(period.start, period.end))}</span>` : "";
    const mark = row.monitored ? `<span class="abnormal-flag">重点监控${dates}</span>` : "";
    const href = escapeHTML(stockDetailHref(model.date, row.code));
    const link = `<a data-stock-detail-link href="${href}">${escapeHTML(name || row.code)}</a>`;
    return cell("<strong>" + link + "</strong>" + mark +
      note(sub ? row.code + " · " + sub : row.code), "abnormal-security");
  }

  function dateField() {
    const input = $("abnormal-date"), known = dates();
    input.min = known[0] || "";
    input.max = known.at(-1) || "";
    input.value = model.date;
    globalThis.TradingCalendar?.sync(input, known);
    $("abnormal-previous").disabled = !known.some(day => day < model.date);
    $("abnormal-next").disabled = !known.some(day => day > model.date);
  }

  function selectPane(pane) {
    model.pane = panes.includes(pane) ? pane : "metrics";
    $("abnormal-search-form").hidden = model.pane !== "metrics";
    for (const key of panes) {
      const active = key === model.pane;
      const tab = $(tabId(key));
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      $(paneId(key)).hidden = !active;
    }
  }

  function restore(params, date = params.get("date") || dates().at(-1) || "") {
    model.date = date;
    model.query = "";
    model.showDistant = false;
    $("abnormal-search").value = "";
    for (const [id, param] of filters) $(id).checked = readStockFilter(param, params.get(param), true);
    dateField();
    selectPane(params.get("abnormal_tab"));
  }

  function urlParams(params) {
    params.set("view", "abnormal");
    if (model.date) params.set("date", model.date);
    if (model.pane !== "metrics") params.set("abnormal_tab", model.pane);
  }

  function renderDisclosures(data) {
    const {confirmed, confirmed_dates: sessions, unavailable_sources: unavailable} = data;
    const rows = filterRows(confirmed);
    const notes = [range(sessions.at(-1), sessions[0]), rows.length + " 条披露"];
    notes.push(data.disclosure_pending ? "待 09:00 更新" : "交易日披露次日 09:00 更新");
    if (unavailable.length) notes.push("部分数据暂缺（" + unavailable.join("、") + "）");
    if (data.disclosure_missing_dates?.length) notes.push(data.disclosure_missing_dates.length + " 个交易日的披露未收录");
    $("abnormal-confirmed-status").textContent = notes.join(" · ");
    $("abnormal-confirmed-rows").innerHTML = rows.map(row => "<tr>" + security(row) +
      cell(escapeHTML(row.date)) + cell(escapeHTML(row.reason)) + cell(signed(row.deviation_pct), tone(row.deviation_pct)) +
      cell(escapeHTML(range(row.start_date, row.end_date))) +
      cell(sourceLink(row.source_url, row.exchange === "SSE" ? "上交所" : "深交所")) + "</tr>").join("") ||
      emptyRow(confirmed.length ? "当前筛选下暂无严重异动记录。" :
        unavailable.length ? "暂未取得这段期间的严重异动记录。" :
        data.disclosure_pending ? "待 09:00 更新，此前暂无已保存的披露。" :
        data.disclosure_missing_dates?.length ? "这段期间暂无已保存的披露。" : "这段期间暂无严重异动披露。");
  }

  function renderWatch(watch) {
    const rows = filterRows(watch.rows);
    if (watch.fetched_at) {
      const notes = [watch.pending ? "待 09:00 更新" : "每日 09:00 更新", rows.length + " 条"];
      if (watch.snapshot_date) notes.push("名单日期 " + escapeHTML(watch.snapshot_date));
      if (watch.unavailable) notes.push("最近一次取数失败");
      else if (!watch.pending && watch.snapshot_date && watch.snapshot_date < watch.query_date) notes.push("显示此前最近快照");
      notes.push(escapeHTML(watch.fetched_at.slice(0, 16).replace("T", " ")) + " 获取",
        sourceLink(watch.source_url, "东方财富证券"));
      $("abnormal-watch-status").innerHTML = notes.join(" · ");
    } else {
      $("abnormal-watch-status").textContent = watch.pending ? "重点监控名单待 09:00 更新。" :
        watch.historical_missing ? "所选日期及此前暂无已保存的重点监控名单。" : "东方财富证券监控名单暂不可用。";
    }
    const exchanges = {SH: "上交所", SZ: "深交所", BJ: "北交所"};
    $("abnormal-watch-rows").innerHTML = rows.map(row => "<tr>" + security(row) +
      cell(escapeHTML(exchanges[row.market] || row.market)) + cell(escapeHTML(row.start)) +
      cell(escapeHTML(row.end)) + "</tr>").join("") ||
      emptyRow(watch.rows.length ? "当前筛选下暂无重点监控记录。" :
        watch.fetched_at ? "已保存的名单为空。" : "暂无已保存的重点监控名单。", 4);
  }

  function renderSuspensions(data) {
    const rows = filterRows(data.rows);
    const timeLabel = value => value ? value.slice(0, 16).replace("T", " ") : missing;
    const messages = {updating: "正在获取停牌数据", error: "停牌来源暂不可用", missing: "该日停牌数据未收录"};
    const notes = [escapeHTML(data.date), "全天停牌"];
    if (data.fetched_at) {
      notes.push(rows.length + " 条", escapeHTML(timeLabel(data.fetched_at)) + " 获取");
    }
    if (messages[data.status]) notes.push(messages[data.status]);
    notes.push(sourceLink(data.source_url, "东方财富"));
    $("abnormal-suspended-status").innerHTML = notes.join(" · ");
    $("abnormal-suspended-rows").innerHTML = rows.map(row => "<tr>" + security(row) +
      cell(escapeHTML(timeLabel(row.start))) + cell(escapeHTML(timeLabel(row.end))) +
      cell(escapeHTML(row.resume || "待定")) + cell(escapeHTML(row.reason || missing)) + "</tr>").join("") ||
      emptyRow(data.rows.length ? "当前筛选下暂无全天停牌记录。" : data.fetched_at ? "来源未列出该日全天停牌记录。" :
        (messages[data.status] || messages.missing) + "。", 5);
  }

  function matchingCandidates() {
    const rows = model.data?.candidates || [];
    const query = model.query.toLowerCase();
    if (!query) return rows;
    const matches = rows.filter(row => row.code.includes(query) || row.name.toLowerCase().includes(query));
    return matches.length || !/^\d{6}$/.test(query) ? matches : [{code: query, source: "指定证券"}];
  }

  function isFund({code, market, exchange}) {
    // The exchanges can assign the same number to different security types.
    const venue = market || exchange;
    const shanghai = shFundPrefixes.has(code.slice(0, 3)) || /^(?:5058|5060|508[067]|520[5-9])/.test(code);
    const shenzhen = (/^(?:15[0189]|1[67]|184)/.test(code) && code !== "159900") ||
      (code >= "180101" && code <= "180999") || (code >= "181001" && code <= "181999");
    return ((!venue || venue === "SH" || venue === "SSE") && shanghai) ||
      ((!venue || venue === "SZ" || venue === "SZSE") && shenzhen);
  }

  function filterRows(rows) {
    const excludeST = $("abnormal-exclude-st").checked;
    const excludeGEM = $("abnormal-exclude-gem").checked;
    const excludeSTAR = $("abnormal-exclude-star").checked;
    const excludeFund = $("abnormal-exclude-fund").checked;
    const excludeBSE = $("abnormal-exclude-bse").checked;
    return rows.filter(row => {
      if (excludeGEM && /^(?:300|301)/.test(row.code)) return false;
      if (excludeSTAR && row.code.startsWith("68")) return false;
      if (excludeFund && isFund(row)) return false;
      const venue = row.market || row.exchange;
      if (excludeBSE && (venue ? ["BJ", "BSE", "北交所"].includes(venue) : /^(?:4|8|92)/.test(row.code))) return false;
      const quote = model.quotes.get(row.code);
      const name = row.name || quote?.name || quote?.current_name || "";
      return !excludeST || !/^\*?ST/i.test(name.replace(/\s/g, ""));
    });
  }

  function deviationCell(record) {
    const value = record?.value;
    const start = record?.start_date;
    return cell('<strong class="' + tone(value) + '">' + signed(value) + "</strong>" + note(start && "起自 " + start));
  }

  function triggerCell(trigger, showChange = false) {
    if (trigger?.price == null) return cell(missing);
    const detail = [escapeHTML(trigger.rule)];
    if (showChange) detail.push(signed(trigger.pct));
    if (trigger.reached) detail.push("行情已达");
    else if (trigger.space != null) {
      const distance = numberValue(Math.abs(trigger.space), 2);
      detail.push(`距 <strong class="abnormal-positive">${distance}</strong> 个百分点`);
    }
    if (trigger.within_limit === false) detail.push("超出涨跌停范围");
    return cell(`<strong>${price(trigger.price)}</strong><small>${detail.join(" · ")}</small>`);
  }

  function renderMetrics(retained = 0) {
    const status = $("abnormal-metrics-status");
    if (!model.data) {
      status.textContent = "上涨触发 · 正在读取候选股票";
      return;
    }
    const matches = matchingCandidates(), rows = filterRows(matches);
    const ranked = rows.flatMap(row => {
      const item = model.quotes.get(row.code);
      if (!item) return [];
      const trigger = item.today;
      const distance = trigger?.price == null ? null : trigger.reached ? 0 :
        trigger.space == null ? null : Math.abs(trigger.space);
      return [{row, item, distance}];
    }).sort((a, b) => (a.distance ?? Infinity) - (b.distance ?? Infinity));
    const visible = model.query || model.showDistant ? ranked : ranked.filter(({row, distance}) =>
      row.monitored || distance == null || distance <= distanceLimit);
    const collapsed = ranked.length - visible.length;
    const loading = ranked.length < rows.length;
    const errorCount = visible.filter(({item}) => item.error).length;
    const report = visible.map(({row, item}) => {
      if (item.error) return "<tr>" + security(row, row.source) + '<td colspan="5">' + note(item.error) + "</td></tr>";
      const when = item.is_closed ? "收盘" : item.as_of?.slice(11, 16);
      const quote = '<strong title="' + escapeHTML(item.source) + '">' + price(item.price) + '</strong><small class="' + tone(item.pct_change) + '">' +
        signed(item.pct_change) + (when ? " · " + escapeHTML(when) : "") + "</small>";
      const reset = item.official_reset_checked ? "" : " · 重置待核实";
      return "<tr>" + security(row, (item.benchmark_name || row.source) + reset, row.name || item.name || item.current_name) +
        cell(quote) + deviationCell(item.deviations?.["10"]) + deviationCell(item.deviations?.["30"]) +
        triggerCell(item.today, true) + triggerCell(item.next) + "</tr>";
    });
    $("abnormal-metrics-rows").innerHTML = report.join("") || emptyRow(loading ? "正在获取行情并测算距当日触发价的点数。" :
      collapsed ? `点击「查看更多」展开距当日触发价超过 ${distanceLimit} 个百分点的股票。` :
      matches.length ? "匹配的股票已被屏蔽，可取消勾选后查看。" :
      model.query ? "未在候选中找到该名称，可输入六位股票代码直接测算。" : "该日暂无候选。可输入六位股票代码测算。");
    const feed = model.data?.candidate_unavailable?.length ? " · 部分异动追踪数据暂缺" : "";
    status.textContent = "上涨触发 · " + model.date + " · 显示 " + visible.length + " / " + rows.length + " 只" +
      (collapsed ? " · 已收起 " + collapsed + " 只" : "") +
      (loading ? " · 正在测算" : "") + (errorCount ? " · " + errorCount + " 只行情暂缺" : "") +
      (retained ? " · " + retained + " 只刷新暂缺，保留原行情" : "") + feed;
    $("abnormal-more").hidden = !collapsed;
    $("abnormal-more").disabled = loading;
  }

  async function loadQuotes({refresh = false, updateExisting = false} = {}) {
    const generation = ++quoteGeneration;
    if (!updateExisting || model.pane !== "metrics") renderMetrics();
    if (model.pane !== "metrics") return;
    const day = model.date, quotes = model.quotes;
    const codes = filterRows(matchingCandidates()).map(row => row.code);
    if (updateExisting) {
      const requested = new Set(codes);
      for (const code of quotes.keys()) if (!requested.has(code)) quotes.delete(code);
    }
    const pending = codes.filter(code => updateExisting || !quotes.has(code));
    let retained = 0;
    const current = () => generation === quoteGeneration && state.tab === "abnormal";
    while (pending.length && model.pane === "metrics") {
      if (document.hidden) {
        refreshDue = true;
        return;
      }
      const wanted = pending.splice(0, quoteBatchSize);
      let rows;
      try {
        const query = new URLSearchParams({date: day, codes: wanted.join(",")});
        if (refresh) query.set("refresh", "1");
        const data = await request("/api/abnormal/metrics?" + query, "abnormal-metrics");
        if (!data || !current()) return;
        rows = data.rows;
      } catch (error) {
        if (!current()) return;
        rows = wanted.map(code => ({code, error: error.message}));
      }
      for (const row of rows) {
        const previous = quotes.get(row.code);
        if (row.error && previous && !previous.error) retained++;
        else quotes.set(row.code, row);
      }
      if (!updateExisting) renderMetrics();
    }
    if (updateExisting) renderMetrics(retained);
  }

  function cancelLoads() {
    refreshDue = false;
    loadGeneration++;
    quoteGeneration++;
    clearTimeout(suspensionPoll);
    state.requests.abnormal?.abort();
    state.requests["abnormal-metrics"]?.abort();
  }

  function stopRefreshTimer() {
    if (refreshTimer === undefined) return;
    clearInterval(refreshTimer);
    refreshTimer = undefined;
  }

  function leave() {
    cancelLoads();
    stopRefreshTimer();
  }

  function refreshVisible() {
    if (document.hidden) refreshDue = true;
    else load();
  }

  function syncRefreshTimer() {
    if (!model.date || model.date !== state.meta?.live?.today) {
      stopRefreshTimer();
    } else if (refreshTimer === undefined) {
      refreshTimer = setInterval(() => {
        if (!$("abnormal-refresh").disabled) refreshVisible();
      }, refreshInterval);
    }
  }

  async function load({refresh = false} = {}) {
    cancelLoads();
    const day = model.date, generation = loadGeneration;
    const suspended = model.pane === "suspended";
    const sameDay = (suspended ? model.suspensions : model.data)?.date === day;
    syncRefreshTimer();
    $("abnormal-error").hidden = true;
    $("abnormal-refresh").disabled = true;
    if (!sameDay && suspended) {
      model.suspensions = null;
      $("abnormal-suspended-status").textContent = "正在读取停牌数据";
      $("abnormal-suspended-rows").replaceChildren();
    } else if (!sameDay) {
      model.data = null;
      model.quotes = new Map();
      renderMetrics();
      $("abnormal-confirmed-status").textContent = "正在读取交易所披露";
      $("abnormal-watch-status").textContent = "正在读取重点监控名单";
      for (const key of ["metrics", "confirmed", "watch"]) $(paneId(key) + "-rows").replaceChildren();
      $("abnormal-more").hidden = true;
    }
    try {
      const query = new URLSearchParams({date: day});
      if (refresh && !suspended) query.set("refresh", "1");
      const endpoint = suspended ? "/api/abnormal/suspensions?" : "/api/abnormal?";
      const data = await request(endpoint + query, "abnormal");
      if (!data || generation !== loadGeneration) return;
      model.date = data.date;
      syncRefreshTimer();
      dateField();
      updateURL({replace: true});
      if (suspended) {
        model.suspensions = data;
        renderSuspensions(data);
        // A third date can be waiting for either of the two collection slots.
        if (data.status === "updating" || data.status === "missing") suspensionPoll = setTimeout(refreshVisible, 2000);
        return;
      }
      model.data = data;
      renderDisclosures(data);
      renderWatch(data.monitor);
      await loadQuotes({refresh, updateExisting: sameDay});
    } catch (error) {
      if (generation !== loadGeneration) return;
      $("abnormal-error").textContent = error.message;
      $("abnormal-error").hidden = false;
    } finally {
      if (generation === loadGeneration) {
        $("abnormal-refresh").disabled = false;
      }
    }
  }

  function changeDate(day) {
    if (!dates().includes(day) || day === model.date) { dateField(); return; }
    model.date = day;
    model.showDistant = false;
    dateField();
    updateURL();
    load();
  }

  function bind() {
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && state.tab === "abnormal" && refreshDue) load();
    });
    $("abnormal-tabs").addEventListener("click", event => {
      const button = event.target.closest("[data-pane]");
      if (!button) return;
      const wasSuspended = model.pane === "suspended";
      selectPane(button.dataset.pane);
      updateURL();
      if (model.pane === "suspended" || (wasSuspended && model.data?.date !== model.date)) {
        load();
        return;
      }
      if (wasSuspended) {
        cancelLoads();
        $("abnormal-error").hidden = true;
        $("abnormal-refresh").disabled = false;
      }
      if (model.data && model.pane === "metrics") loadQuotes({updateExisting: model.date === state.meta?.live?.today});
    });
    $("abnormal-tabs").addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const index = panes.indexOf(model.pane);
      const next = event.key === "Home" ? 0 : event.key === "End" ? panes.length - 1 :
        (index + (event.key === "ArrowRight" ? 1 : -1) + panes.length) % panes.length;
      const tab = $(tabId(panes[next]));
      tab.click();
      tab.focus();
    });
    $("abnormal-refresh").addEventListener("click", () => load({refresh: true}));
    $("abnormal-date").addEventListener("change", event => changeDate(event.target.value));
    $("abnormal-previous").addEventListener("click", () => changeDate(dates().filter(day => day < model.date).at(-1)));
    $("abnormal-next").addEventListener("click", () => changeDate(dates().find(day => day > model.date)));
    for (const [id, param] of filters) $(id).addEventListener("change", event => {
      rememberStockFilter(param, event.target.checked);
      renderFilters();
    });
    $("abnormal-more").addEventListener("click", () => { model.showDistant = true; renderMetrics(); });
    $("abnormal-search-form").addEventListener("submit", event => {
      event.preventDefault();
      model.query = $("abnormal-search").value.trim();
      model.showDistant = false;
      if (model.data) loadQuotes();
    });
  }

  function renderFilters() {
    model.showDistant = false;
    if (model.suspensions?.date === model.date) renderSuspensions(model.suspensions);
    if (!model.data) return;
    renderDisclosures(model.data);
    renderWatch(model.data.monitor);
    if (model.pane === "metrics") loadQuotes();
  }
  function refreshFilters() {
    for (const [id, param] of filters) $(id).checked = readStockFilter(param, null, true);
    if (state.tab === "abnormal") renderFilters();
  }
  return {bind, restore, leave, load, urlParams, updateDateField: dateField, refreshFilters};
})();

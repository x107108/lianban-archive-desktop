const STOCK_PREVIEW_HOLDER_TAB_KEY = "stock_preview_holder_tab";
const SHAREHOLDER_TABS = [["common", "共同股东"], ["float", "十大流通股东"], ["holders", "十大股东"], ["subsidiaries", "子公司"]];
const SHAREHOLDER_SCOPES = {total: "十大股东", float: "十大流通股东"};
const SHAREHOLDER_RATIO_LABELS = {total: "占总股本", float: "占总流通股本"};
const SHAREHOLDER_CONTROL_LABELS = {controller: "控股股东", actual_controller: "实际控制人", parent_owner: "上层股东"};

function shareholderRatioText(ratio) {
  return ratio == null ? "未披露" : `${ratio.toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 4})}%`;
}

function shareholderURL(code, date, limit) {
  const params = new URLSearchParams({code, date});
  if (state.meta?.capabilities?.personal_preferences) {
    const blocked = SHAREHOLDER_FILTER_GROUPS.flatMap(group => group.types).filter(shareholderTypeBlocked);
    params.set("limit", limit);
    if (blocked.length) params.set("blocked", blocked.join(","));
  }
  return `/api/stock-shareholders?${params}`;
}

async function readStockMarketValues(code, date, channel, onCached) {
  try {
    const values = await request(`/api/stock-market-values?${new URLSearchParams({code, date})}`, channel,
      {reconnect: true, reuse: Boolean(onCached), onCached, priority: "low"});
    return values?.date === date ? values : {};
  } catch {
    return {};
  }
}

function actualCirculatingTitle(values) {
  if (values?.actual_circulating == null) return "需要该日流通市值及完整的十大流通股东比例，股东报告期晚于行情日时暂缺";
  const ratio = values.actual_circulating_holding_ratio.toLocaleString("zh-CN", {maximumFractionDigits: 4});
  return `流通市值 ×（1－十大流通股东占流通股本比例合计 ${ratio}%） · 股东报告期 ${values.actual_circulating_report_date} · 按最新披露估算，历史持仓可能不同`;
}

function renderShareholderSubsidiaries(data, profile, compact = false) {
  const heading = compact ? "" : `<div class="subsidiary-stock"><span>对应股票</span><strong>${escapeHTML(data.name || data.code)}</strong><small>${escapeHTML(data.code)}</small></div>
    <div class="subsidiary-list-heading"><h4>控股子公司</h4>${profile ? `<span>${profile.rows.length} 家</span>` : ""}</div>`;
  const empty = !profile ? "正在读取子公司资料…" : profile.status === "error" ? "子公司资料暂未获取成功，请稍后重试。" :
    profile.status === "empty" ? "子公司资料尚未获取。" : "来源暂未披露控股子公司名单。";
  const list = profile?.rows.length ? `<ul>${profile.rows.map(company => `<li>
    <div><strong>${escapeHTML(company.name)}</strong><small>${escapeHTML(company.relation)}${company.holding_ratio ? ` · 持股 ${escapeHTML(company.holding_ratio)}` : ""}</small></div>
    <span class="subsidiary-business">${escapeHTML(company.business || "业务暂未披露")}</span></li>`).join("")}</ul>` :
    `<p class="shareholder-list-empty" role="status">${empty}</p>`;
  const source = profile?.fetched_at ? `<p class="subsidiary-source">${profile.status === "error" ? "更新失败，展示已有资料 · " : ""}${profile.disclosure_date ? `公告 ${escapeHTML(profile.disclosure_date)} · ` : ""}${escapeHTML(profile.fetched_at.slice(0, 16).replace("T", " "))} 获取 · <a href="${escapeHTML(profile.source_url)}" target="_blank" rel="noopener noreferrer">资料来源</a></p>` : "";
  return `<div class="shareholder-subsidiaries">${heading}${list}${source}</div>`;
}

function renderPreviewControls(data, {compact = false} = {}) {
  const owners = data?.control_owners || [];
  const empty = data?.control_status === "error" ? "暂未获取成功" : data?.control_checked ? "暂无明确披露" : "正在获取";
  const title = value => compact ? ` title="${escapeHTML(value)}"` : "";
  return `<section class="shareholder-controls" aria-label="本股控股关系"><div class="shareholder-control-columns">${["controller", "actual_controller"].map(kind => {
    const label = SHAREHOLDER_CONTROL_LABELS[kind];
    const names = owners.filter(owner => owner.kind === kind).map(owner => {
      return compact && owner.has_other_stocks ? renderStockOwnerLink(owner.name, kind)
        : `<p${title(owner.name)}>${escapeHTML(owner.name)}</p>`;
    }).join("");
    return `<div><h4>${label}</h4>${names || `<p class="shareholder-list-empty">${empty}</p>`}</div>`;
  }).join("")}</div>${owners.filter(owner => owner.kind === "parent_owner").map(owner => `<div class="shareholder-parent-owner"><h4>上层股东</h4>${owner.has_other_stocks ? renderStockOwnerLink(owner.name, owner.kind) : `<p${title(owner.name)}>${escapeHTML(owner.name)}</p>`}${owner.via_name ? `<small${title(`经 ${owner.via_name}`)}>经 ${escapeHTML(owner.via_name)}</small>` : ""}</div>`).join("")}</section>`;
}

function renderStockOwnerLink(ownerName, role) {
  const name = escapeHTML(ownerName);
  return `<button type="button" class="stock-name-button stock-preview-owner-link" data-stock-preview-owner="${name}" data-stock-preview-owner-role="${role}" title="${name}" aria-label="查看${name}的其他持股及控制关系" aria-haspopup="dialog">${name}</button>`;
}

function renderStockOwnerStocks(data, day) {
  if (!data.rows.length) return '<p class="stock-owner-stocks-state text-body-2-regular" role="status">本地披露资料中暂无其他关联股票。</p>';
  const withHoldings = data.rows.filter(stock => stock.reports.length || stock.indirect).length;
  const holdings = reports => reports.map(report => {
    const {scope, report_date: reportDate, holding_ratio: ratio, holding_shares: shares} = report;
    return `<li class="stock-owner-stock-report">
      <div class="stock-owner-stock-report-heading"><strong class="text-body-2-medium">${SHAREHOLDER_SCOPES[scope]}</strong><time class="text-caption-1-medium" dir="ltr" datetime="${escapeHTML(reportDate)}">${escapeHTML(reportDate)}</time></div>
      <div class="shareholder-peer-figures text-caption-1-medium">${ratio == null ? "<span>持股比例未披露</span>" : `<span><strong>${shareholderRatioText(ratio)}</strong> ${SHAREHOLDER_RATIO_LABELS[scope]}</span>`}
        <span>${shares == null ? "股数未披露" : `${numberValue(shares)} 股`}</span>
      </div></li>`;
  }).join("");
  return `<p class="stock-owner-stocks-caption text-caption-1-medium" role="status">共 ${data.rows.length} 只 · 有持股记录 ${withHoldings} 只 · 仅有控制关系 ${data.rows.length - withHoldings} 只</p>
    <ul class="stock-owner-stocks-list">${data.rows.map(stock => {
      const roles = stock.relations.map(({kind, via_name: via}) => {
        const label = SHAREHOLDER_CONTROL_LABELS[kind];
        return `<li class="stock-owner-stock-relation"><span class="text-caption-1-medium">${label}</span>${via ? `<span>经 ${escapeHTML(via)}</span>` : ""}</li>`;
      }).join("");
      return `<li class="shareholder-peer"><div class="shareholder-peer-title">
        <button type="button" class="stock-name-button" data-open-stock-preview="${escapeHTML(stock.code)}" data-preview-date="${escapeHTML(day)}">${escapeHTML(stock.name)}</button>
        <bdi class="row-stock-code text-caption-1-medium" dir="ltr">${escapeHTML(stock.code)}</bdi>
      </div><ul class="stock-owner-stock-records">
        ${stock.aliases ? `<li class="stock-owner-stock-relation"><span>同一机构编号</span><span>${escapeHTML(stock.aliases.join(" / "))}</span></li>` : ""}
        ${roles}
        ${stock.reports.length ? `<li class="stock-owner-stock-relation"><span>直接持股</span></li>${holdings(stock.reports)}` : ""}
        ${stock.indirect ? `<li class="stock-owner-stock-relation"><span>间接参股</span><span>由 ${escapeHTML(stock.indirect.via_name)} 持有</span><a href="${escapeHTML(stock.indirect.source_url)}" target="_blank" rel="noopener noreferrer">关系依据</a></li>${holdings(stock.indirect.reports)}` : ""}
      </ul></li>`;
    }).join("")}</ul>
    <p class="stock-owner-stocks-caption text-caption-1-medium">${escapeHTML(data.scope_note)}</p>`;
}

async function openStockOwnerStocks(trigger) {
  const fromTooltip = trigger.closest("#shareholder-tooltip");
  const stock = fromTooltip ? state.shareholderData : state.stockPreview;
  if (!stock) return;
  const code = stock.code, day = fromTooltip ? stock.date : stock.day;
  const {stockPreviewOwner: name, stockPreviewOwnerRole: role} = trigger.dataset;
  const params = new URLSearchParams({code, name});
  if (SHAREHOLDER_SCOPES[role]) params.set("scope", role);
  const dialog = $("stock-owner-stocks-dialog"), results = $("stock-owner-stocks-results");
  const selection = {code, name, trigger};
  state.stockOwnerStocks = selection;
  $("stock-owner-stocks-title").textContent = name;
  $("stock-owner-stocks-role").textContent = "其他关联股票 · 持股及控制关系";
  results.innerHTML = '<p class="stock-owner-stocks-state text-body-2-regular" role="status">正在读取关联股票…</p>';
  results.scrollTop = 0;
  if (!dialog.open) dialog.showModal();
  let data;
  try {
    data = await request(`/api/stock-owner-stocks?${params}`, "stock-owner-stocks");
  } catch {
    data = null;
  }
  if (state.stockOwnerStocks !== selection || !dialog.open) return;
  results.innerHTML = data ? renderStockOwnerStocks(data, day) : '<p class="stock-owner-stocks-state text-body-2-regular" role="status">暂时无法读取关联股票，请重新打开查看。</p>';
}

function renderStockPreviewHolderTabs(tab) {
  return `<div class="stock-preview-tabs stock-preview-holder-tabs" role="tablist" aria-label="股东分类">${SHAREHOLDER_TABS.map(([key, label]) => `<button type="button" role="tab" id="stock-preview-holder-tab-${key}" data-stock-preview-holder-tab="${key}" aria-selected="${tab === key}" aria-controls="stock-preview-holder-panel" tabindex="${tab === key ? 0 : -1}">${label}</button>`).join("")}</div>`;
}

function renderPreviewHolderContent(data, limit = 50, {previewTab, refreshing = false, refreshError = false, subsidiaries} = {}) {
  const scopes = SHAREHOLDER_SCOPES;
  const ratioLabels = SHAREHOLDER_RATIO_LABELS;
  const ratioText = shareholderRatioText;
  const kinds = {...scopes, ...SHAREHOLDER_CONTROL_LABELS};
  const relationText = relations => [...new Set(relations.map(r => kinds[r.kind]))].join(" / ");
  const holdingCell = report => {
    if (!report) return '<td><small>暂无该名单记录</small></td>';
    const shares = report.holding_shares;
    const shareLabel = shares == null ? "<strong>股数未披露</strong>" :
      `<strong title="${shares.toLocaleString("zh-CN")} 股">${Math.round(shares / 10_000).toLocaleString("zh-CN")} 万股</strong>`;
    return `<td><div class="shareholder-peer-figures">${shareLabel}<strong>${ratioText(report.holding_ratio)}</strong></div><small>${escapeHTML(report.date)}</small></td>`;
  };
  const tab = previewTab || state.shareholderTab || "common";
  const profiles = data?.profiles.filter(p => p.report_date) ?? [];
  function commonHolders() {
    const rows = data.filtered_total == null ? filteredShareholderRows(data) : data.rows;
    const count = data.filtered_total ?? rows.length;
    const visible = rows.slice(0, limit);
    const groupOptions = SHAREHOLDER_FILTER_GROUPS.map(group => {
      const blocked = group.types.filter(shareholderTypeBlocked);
      const all = blocked.length === group.types.length, mixed = blocked.length > 0 && !all;
      const note = `${group.types.join("、")}；${blocked.length ? `已屏蔽：${blocked.join("、")}` : "当前全部显示"}`;
      return `<label title="${escapeHTML(note)}"><input type="checkbox" data-shareholder-block-group="${group.id}"${all ? " checked" : ""} aria-checked="${mixed ? "mixed" : all}"><span>${group.label}</span>${mixed ? '<small class="shareholder-filter-partial">部分</small>' : ""}</label>`;
    }).join("");
    const message = !profiles.length && !data.control_owners?.length ? (data.status === "error" ? "股东资料暂未获取成功，稍后自动重试" : data.profiles.length === 2 ? "来源暂无可用股东资料" : "股东资料正在获取，请稍后再查看")
      : !data.rows.length && !data.total ? "在已取得资料的股票中，暂未发现共同股东" : !rows.length ? "当前分类下的共同股东已全部屏蔽，可取消勾选后查看关联股票" : "";
    return `<div class="shareholder-filter"><div class="shareholder-filter-heading"><span>屏蔽分类</span><span>${count} 只关联股票</span></div><div class="shareholder-filter-options" role="group" aria-label="屏蔽股东分类">${groupOptions}</div></div>
      ${visible.map(peer => `<div class="shareholder-peer${peer.same_day_limit_up ? " together" : ""}">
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
          return `<li><div class="shareholder-peer-holder-title"><strong>${renderStockOwnerLink(own[0].name, own[0].kind)}</strong>${!previewTab || holder.name !== holder.type ? `<small>${escapeHTML(holder.type)}</small>` : ""}</div>
            <table class="shareholder-peer-compare" aria-label="${escapeHTML(holder.name)}的资料对照"><thead><tr>
            <th scope="col" aria-label="名单类别"></th>
            <th scope="col"><strong>${escapeHTML(data.name || data.code)}</strong></th>
            <th scope="col"><strong>${escapeHTML(peer.name)}</strong></th>
            </tr></thead><tbody>${reports}${roles}</tbody></table></li>`;
        }).join("")}</ul></div>`).join("")}
      ${count > visible.length ? `<button type="button" class="shareholder-more" data-shareholder-more>继续显示 · 已展示 ${visible.length} / ${count} 只</button>` : ""}
      ${message ? `<p class="shareholder-message">${message}</p>` : ""}`;
  }
  function ownHolders(scope) {
    const profile = data.profiles.find(p => p.scope === scope), names = data.own_holders?.[scope] || [];
    const empty = data.status === "error" ? "资料暂未获取成功，稍后自动重试" : profile ? "来源暂无可用资料" : "资料正在获取，请稍后再查看";
    const disclosed = names.filter(holder => holder.holding_ratio != null);
    const ratio = disclosed.reduce((sum, holder) => sum + holder.holding_ratio, 0);
    const shareCounts = names.filter(holder => holder.holding_shares != null);
    const totalShares = shareCounts.reduce((sum, holder) => sum + holder.holding_shares, 0);
    const sharesComplete = shareCounts.length === names.length;
    const shareSummary = `<div class="shareholder-own-summary shareholder-own-shares-summary"><div>
      <span>${sharesComplete ? "合计持股数" : "已披露持股数合计"}${previewTab ? "（股）" : ""}</span>
      <small>${sharesComplete ? `${names.length} 位股东` : `${shareCounts.length} / ${names.length} 位股东已披露`}</small></div>
      <strong>${shareCounts.length ? `${totalShares.toLocaleString("zh-CN")}${previewTab ? "" : " 股"}` : "暂无数据"}</strong></div>`;
    const ratiosComplete = disclosed.length === names.length;
    const ratioCount = ratiosComplete ? `${names.length} 位股东` : `${disclosed.length} / ${names.length} 位股东已披露`;
    const ratioSummary = `<div class="shareholder-own-summary${previewTab ? " stock-preview-holder-ratio-summary" : ""}"><div>
      <span>${ratiosComplete ? "合计持股占比" : "已披露比例合计"}</span>
      <small>${ratiosComplete && previewTab ? "" : `${ratioCount} · `}${ratioLabels[scope]}</small></div>
      <strong>${disclosed.length ? ratioText(ratio) : "暂无数据"}</strong></div>`;
    const rows = names.map(holder => {
      const label = holder.has_other_stocks ? renderStockOwnerLink(holder.name, scope) : `<span>${escapeHTML(holder.name)}</span>`;
      const name = `<div class="shareholder-own-identity">${label}${!previewTab || holder.name !== holder.type ? `<small>${escapeHTML(holder.type)}</small>` : ""}</div>`;
      const quantity = `<strong class="shareholder-own-quantity">${holder.holding_shares == null ? "未披露" : holder.holding_shares.toLocaleString("zh-CN")}</strong>`;
      const ratio = `<strong class="shareholder-own-ratio${holder.holding_ratio >= 5 ? " shareholder-own-ratio-highlight" : ""}">${ratioText(holder.holding_ratio)}</strong>`;
      return previewTab ? `<tr role="row"><th scope="row" role="rowheader">${name}</th>
        <td role="cell"><span class="stock-preview-holder-cell-label" aria-hidden="true">持股数（股）</span>${quantity}</td>
        <td role="cell"><span class="stock-preview-holder-cell-label" aria-hidden="true">${ratioLabels[scope]}</span>${ratio}</td></tr>` : `<li>${name}${quantity}${ratio}</li>`;
    }).join("");
    const holdings = previewTab ? `<table class="stock-preview-holder-table" role="table" aria-label="${scopes[scope]}明细"><thead role="rowgroup"><tr role="row">
      <th scope="col" role="columnheader">股东</th><th scope="col" role="columnheader">持股数（股）</th><th scope="col" role="columnheader">${ratioLabels[scope]}</th>
    </tr></thead><tbody role="rowgroup">${rows}</tbody></table>` : `<div class="shareholder-own-columns"><span>股东</span><span>持股数（股）</span><span>${ratioLabels[scope]}</span></div><ul>${rows}</ul>`;
    return `<section class="shareholder-own-list">${previewTab ? "" : `<div class="shareholder-own-heading"><h4>${scopes[scope]}</h4>${profile?.report_date ? `<span>报告期 ${escapeHTML(profile.report_date)}</span>` : ""}</div>`}
      ${names.length ? `<div class="shareholder-own-totals">${shareSummary}${ratioSummary}</div>${holdings}` : `<p class="shareholder-list-empty">${empty}</p>`}</section>`;
  }
  const ownScope = tab === "float" ? "float" : tab === "holders" ? "total" : null;
  const isSubsidiaries = tab === "subsidiaries";
  const content = isSubsidiaries ? renderShareholderSubsidiaries(data, previewTab ? subsidiaries : state.subsidiaryData, Boolean(previewTab)) : ownScope ? ownHolders(ownScope) : commonHolders();
  if (previewTab) {
    const notice = isSubsidiaries ? (refreshing && subsidiaries ? "正在更新子公司资料…" : "") :
      refreshing ? "正在读取最新股东资料…" : refreshError ? "本次读取失败，显示已有记录" :
      data.status === "error" && profiles.length ? "部分股东资料暂未更新，显示已有记录" :
      data.status === "updating" || data.control_status === "updating" ? "资料正在更新，可稍后重新读取" : "";
    const reportDate = profiles.find(profile => profile.scope === ownScope)?.report_date;
    const comparison = tab === "common" && data.date
      ? `${escapeHTML(data.date)} · ${data.date_status === "unavailable" ? "暂无当日涨停数据" : "同涨停对照"} · 股东按最新披露` : "";
    const title = isSubsidiaries ? "控股子公司" : ownScope ? scopes[ownScope] : "共同股东";
    const count = isSubsidiaries && subsidiaries?.rows.length ? `<span class="text-caption-1-medium">${subsidiaries.rows.length} 家</span>` : "";
    const stamp = profiles.map(p => p.fetched_at).filter(Boolean).sort().at(-1);
    const attribution = isSubsidiaries ? "" : `<p class="preview-asof">${escapeHTML(data.source || "股东披露")}${stamp ? " · 读取于 " + escapeHTML(stamp.slice(0,16).replace("T"," ")) : ""}</p>`;
    return `${renderStockPreviewHolderTabs(tab)}
      <div id="stock-preview-holder-panel" class="stock-preview-section stock-preview-holder-card" role="tabpanel" aria-labelledby="stock-preview-holder-tab-${tab}" tabindex="0">
        <div class="stock-preview-holder-heading"><div><h4>${title}${count}</h4>${reportDate ? `<p class="text-caption-1-medium">报告期 <time dir="ltr" datetime="${escapeHTML(reportDate)}">${escapeHTML(reportDate)}</time></p>` : ""}
          ${comparison ? `<p class="text-caption-1-medium">${comparison}</p>` : ""}</div>
          <button type="button" class="button small secondary" data-stock-preview-holders-retry${refreshing ? " disabled" : ""}>重新读取</button></div>
        ${notice ? `<p class="stock-preview-holder-notice text-caption-1-medium" role="status">${notice}</p>` : ""}${content}${attribution}</div>`;
  }
}
function switchStockPreviewHolderTab(tab) {
  const preview = state.stockPreview;
  if (!preview?.shareholders || preview.shareholders.tab === tab) return;
  preview.shareholders.tab = tab;
  PersonalPreferences.write(STOCK_PREVIEW_HOLDER_TAB_KEY, tab);
  void updateStockPreviewShareholders(preview);
  $("stock-preview-holders").querySelector(`[data-stock-preview-holder-tab="${tab}"]`)?.focus({preventScroll: true});
}

function paintStockPreviewShareholders(selected) {
  if (selected !== state.stockPreview) return;
  const panel = $("stock-preview-holders");
  if (!panel) return;
  const body = $("stock-preview-body");
  const scrollTop = !panel.hidden && panel.firstElementChild ? reserveStockPreviewScrollRoom(body, panel) : null;
  const {data, limit, tab, loading, refreshError, subsidiaries} = selected.shareholders;
  if (!data && tab !== "subsidiaries") {
    panel.innerHTML = `${renderStockPreviewHolderTabs(tab)}
      <div id="stock-preview-holder-panel" class="stock-preview-section stock-preview-holder-card stock-preview-holder-state" role="tabpanel" aria-labelledby="stock-preview-holder-tab-${tab}">
      <p class="text-body-2-regular" role="status">${loading ? "正在读取股东资料…" : "股东资料暂时无法读取。"}</p>
      ${loading ? "" : '<button type="button" class="button small secondary" data-stock-preview-holders-retry>重试</button>'}</div>`;
  } else {
    panel.innerHTML = renderPreviewHolderContent(data, limit, {
      previewTab: tab, refreshing: tab === "subsidiaries" ? subsidiaries?.loading : loading,
      refreshError, subsidiaries: subsidiaries?.data,
    });
    for (const input of panel.querySelectorAll("[data-shareholder-block-group]")) {
      input.indeterminate = input.getAttribute("aria-checked") === "mixed";
    }
  }
  if (scrollTop !== null) body.scrollTop = scrollTop;
}

async function updateStockPreviewShareholders(selected, refresh = false) {
  if (selected.tab !== "holders" || !$("stock-preview-holders")) return;
  const {code, day} = selected;
  const details = selected.shareholders ||= {data: null, limit: 50, tab: PersonalPreferences.read(STOCK_PREVIEW_HOLDER_TAB_KEY) ?? "common"};
  const isSubsidiaries = details.tab === "subsidiaries";
  const section = isSubsidiaries ? (details.subsidiaries ||= {}) : details;
  const url = isSubsidiaries ? `/api/stock-subsidiaries?${new URLSearchParams({code})}` : shareholderURL(code, day, details.limit);
  if (section.url === url && (section.loading || (!refresh && (section.data || section.refreshError)))) return paintStockPreviewShareholders(selected);
  const oldPage = section.url !== url && details.limit === 50 && section.data?.filtered_total != null ? section.data : null;
  section.url = url;
  section.loading = true;
  paintStockPreviewShareholders(selected);
  const options = {reuse: !refresh, onCached: cached => {
    section.data = cached;
    paintStockPreviewShareholders(selected);
  }};
  let data;
  try {
    data = await request(url, isSubsidiaries ? "stock-preview-subsidiaries" : "stock-preview-shareholders", options);
  } catch { /* Show the retry action without provider error details. */ }
  if (section.url !== url) return;
  section.refreshError = !data;
  if (data?.status === "error" && section.data && !oldPage && !(isSubsidiaries ? data.rows?.length : data.profiles?.some(item => item.report_date))) {
    section.refreshError = true;
    if (isSubsidiaries) section.data.status = "error";
  } else if (data) section.data = data;
  else if (isSubsidiaries) section.data = {rows: [], ...section.data, status: "error"};
  else if (section.data === oldPage) section.data = null; // Old filters no longer describe these rows.
  section.loading = false;
  if (state.stockPreview !== selected || isSubsidiaries !== (details.tab === "subsidiaries")) return;
  const focusedTab = document.activeElement?.dataset.stockPreviewHolderTab;
  const group = document.activeElement?.closest?.("#stock-preview-holders [data-shareholder-block-group]")?.dataset.shareholderBlockGroup;
  paintStockPreviewShareholders(selected);
  if (focusedTab) $("stock-preview-holders").querySelector(`[data-stock-preview-holder-tab="${focusedTab}"]`)?.focus({preventScroll: true});
  if (group) $("stock-preview-holders").querySelector(`[data-shareholder-block-group="${group}"]`)?.focus({preventScroll: true});
}

function reserveStockPreviewScrollRoom(body, panel) {
  // A short replacement panel still needs enough height for the current viewport.
  const scrollTop = body.scrollTop;
  const visibleTop = panel.getBoundingClientRect().top - body.getBoundingClientRect().top;
  panel.style.minBlockSize = scrollTop > 0 ? `${Math.max(0, body.clientHeight - visibleTop)}px` : "";
  return scrollTop;
}

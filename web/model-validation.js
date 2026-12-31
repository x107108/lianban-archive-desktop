(() => {
  const mount = document.getElementById("model-validation-view");
  if (!mount) return;

  const periods = ["20", "60", "120", "250", "all"];
  const pageSize = 12;
  const percentage = rate => rate == null ? "—" : (100 * rate).toFixed(2) + "%";
  const count = rows => rows.filter(row => row.result === "hit").length;
  const judged = row => row.result === "hit" || row.result === "miss";
  const rate = rows => rows.length ? count(rows) / rows.length : null;
  const select = selector => mount.querySelector(selector);
  const preset = "afternoon-first";
  let key = preset, period = "60", data, bucket = "", result = "", page = 0;

  function ruleText() {
    const condition = key.startsWith("morning") ? "09:25 成交价低于涨停价至少 3 分，09:30–11:30 首封" : "13:00–15:00 首封";
    return `沪深主板非 ST · ${condition}，按首封时间取前三。`;
  }

  function methodology() {
    let text = "按收盘涨停池排名，同秒按代码排序，不足三只按实际入选数。缺少首封时间或排名所需竞价时跳过当日。次一交易日板数恰好增加一板算晋级，未入池算未晋级，板数冲突归入资料不足。";
    text += "每例与同日、同板数、未入选的其他沪深主板非 ST 股票对照。先计算每例的对照晋级率，再按样本等权平均。差值仅使用有有效对照的样本。";
    return `<details class="mv-method"><summary>统计口径</summary><p>${text}</p>
      <p>只使用已归档的收盘涨停池和已核验的补充资料。待观察、资料不足和单列的已确认停牌不计入分母。未入池仅表示该日档案未收录其涨停。样本比例不代表收益率。</p></details>`;
  }

  function filters() {
    const options = Object.entries(data.presets);
    const gaps = [];
    if (data.skipped) gaps.push(`${data.skipped} 日榜单资料不全，已跳过`);
    if (data.days > data.confirmed) gaps.push(`${data.days - data.confirmed} 日涨停池缺档`);
    return `<div class="mv-heading"><h2>榜单与区间</h2>
        <span>${data.days ? dateLabel(data.start) + " – " + dateLabel(data.end) : "暂无交易日"}</span>
      </div>
      <div class="mv-filters">
        <select aria-label="验证榜单" data-model>${options.map(([id, name]) =>
          `<option value="${id}" ${id === key ? "selected" : ""}>${escapeHTML(name)}</option>`).join("")}</select>
        <select aria-label="验证区间" data-period>${periods.map(p =>
          `<option value="${p}" ${p === period ? "selected" : ""}>${p === "all" ? "全部交易日" : "近 " + p + " 个交易日"}</option>`).join("")}</select>
        <button type="button" class="button secondary small" data-refresh>刷新</button>
      </div>
      <div class="mv-context"><span>${escapeHTML(ruleText())}${gaps.length ? ` <strong>${gaps.join(" · ")}</strong>` : ""}</span>
        ${methodology()}</div>`;
  }

  function groupOf(row) {
    return `第 ${row.rank} 名`;
  }

  function overview() {
    const rows = data.samples;
    const valid = rows.filter(judged);
    const groups = [1, 2, 3].map(rank => [`第 ${rank} 名`, valid.filter(row => row.rank === rank)]);
    const comparable = valid.filter(row => row.peer_count);
    let comparison = "暂无同日同板数对照";
    if (comparable.length) {
      const average = comparable.reduce((sum, row) => sum + row.peer_hits / row.peer_count, 0) / comparable.length;
      const gap = ((rate(comparable) - average) * 100).toFixed(2);
      comparison = `同梯队 ${percentage(average)} <b>${gap > 0 ? "+" : ""}${gap} 个百分点</b>`;
      if (comparable.length !== valid.length) comparison += `<br>可比 ${comparable.length} 例，晋级率 ${percentage(rate(comparable))}`;
    }
    return `<div class="mv-overview">
      <div class="mv-main">
        <div class="mv-key"><h3>次日晋级率</h3><span>共 ${rows.length} 例</span></div>
        <div class="mv-rate">${percentage(rate(valid))}</div>
        <div>晋级 <b>${count(valid)}</b> / 已判定 <b>${valid.length}</b> · 未计入 ${rows.length - valid.length}</div>
        ${comparison ? `<div class="mv-baseline">${comparison}</div>` : ""}
      </div>
      <div class="mv-distribution">
        <div class="mv-key"><h3>按榜单名次</h3><span>点击筛选 · 晋级 / 已判定</span></div>
        <div class="mv-bars">${groups.map(([label, set]) => `<button type="button" data-bucket="${label}"
          aria-pressed="${bucket === label}" title="筛选${label}的样本" ${!rows.some(s => groupOf(s) === label) ? "disabled" : ""}>
          <span>${label}</span><span class="mv-track"><i style="width:${(rate(set) || 0) * 100}%"></i></span>
          <b>${percentage(rate(set))}</b><span>${count(set)} / ${set.length}</span></button>`).join("")}</div>
      </div></div>`;
  }

  function sampleRow(row, label) {
    const link = day => day ? `<a href="/?date=${day}" target="_blank" rel="noopener" title="新标签页查看当日梯队">${dateLabel(day)}</a>` : "—";
    const peerInfo = row.peer_count && judged(row) ? `<details class="mv-preview-peers"><summary>同梯队晋级 ${row.peer_hits} / ${row.peer_count}</summary>
        <div>${row.peers.map(peer => `<button type="button" class="mv-stock" data-stock-code="${peer.code}" data-preview-date="${row.date}" data-stock-name="${escapeHTML(peer.name)}">${escapeHTML(peer.name)}<small>${peer.code} · ${peer.hit ? "晋级" : "未晋级"}</small></button>`).join("")}</div></details>` : "";
    const name = escapeHTML(row.name);
    return `<tr><td>${link(row.date)}</td><td><button type="button" class="mv-stock" data-preview-date="${row.date}" data-stock-code="${row.code}"
      data-stock-name="${name}" title="查看 ${name} 的股票速览">${name}<small>${row.code}</small></button></td>
      <td>${escapeHTML(row.evidence)}${peerInfo}</td>
      <td>${link(row.check_date)}</td>
      <td><b data-outcome="${row.result}">${label}</b><small>${escapeHTML(row.detail)}</small></td></tr>`;
  }

  function renderSamples() {
    const rows = data.samples.filter(row => !bucket || groupOf(row) === bucket);
    const filtered = rows.filter(row => !result || row.result === result);
    const pages = Math.ceil(filtered.length / pageSize);
    page = Math.min(page, Math.max(0, pages - 1));
    const outcomes = {"": "全部", hit: "已晋级", miss: "未晋级",
      pending: "待观察", missing: "资料不足", suspended: "停牌"};
    select(".mv-samples").innerHTML = `<div class="mv-heading"><h3>样本明细</h3>
      ${bucket ? `<button type="button" data-bucket="" aria-label="清除分组">${bucket} ×</button>` : ""}
      <div class="mv-results" role="group" aria-label="筛选验证结果">
        ${Object.entries(outcomes).map(([value, label]) => {
          const n = value ? rows.filter(row => row.result === value).length : rows.length;
          return n || !value ? `<button type="button" data-result="${value}" aria-pressed="${value === result}">${label} ${n}</button>` : "";
        }).join("")}
      </div></div>
      <div class="mv-scroll"><table><thead><tr><th>入选日期</th><th>股票</th><th>入选依据</th><th>核对日期</th><th>验证结果</th></tr></thead>
      <tbody>${filtered.slice(page * pageSize, (page + 1) * pageSize).map(row => sampleRow(row, outcomes[row.result])).join("")}</tbody>
      </table></div>
      ${pages > 1 ? `<div class="mv-pages"><span>共 ${filtered.length} 例</span>
        <button class="button secondary small" data-page="-1" ${page ? "" : "disabled"}>上一页</button>
        <span>${page + 1} / ${pages}</span><button class="button secondary small" data-page="1" ${page + 1 === pages ? "disabled" : ""}>下一页</button></div>` : ""}`;
  }

  async function load() {
    mount.setAttribute("aria-busy", "true");
    mount.innerHTML = `<p role="status">正在核对历史样本…</p>`;
    try {
      const response = await request("/api/model-validation?" + new URLSearchParams({model: key, period}), "validation", {reuse: true});
      if (!response) return;
      data = response;
      result = bucket = "";
      page = 0;
      const empty = !data.confirmed ? "暂无已确认的交易日。" : "这个区间没有符合条件的样本，可切换榜单或扩大区间。";
      mount.innerHTML = filters() + (data.samples.length ? overview() + '<div class="mv-samples"></div>' : `<p role="status">${empty}</p>`);
      if (data.samples.length) renderSamples();
    } catch (error) {
      mount.innerHTML = `<p role="alert">${escapeHTML(error.message)} <button class="button secondary small" data-refresh>重试</button>
        <button class="button secondary small" data-source="reset">返回内置榜单</button></p>`;
    } finally {
      mount.setAttribute("aria-busy", "false");
    }
  }

  function change(model, range) {
    key = model;
    period = range;
    updateURL({replace: true});
    void load();
  }

  mount.addEventListener("change", event => {
    if (event.target.matches("[data-model]")) change(event.target.value, period);
    if (event.target.matches("[data-period]")) change(key, event.target.value);
  });
  mount.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button) return;
    const action = button.dataset;
    if ("refresh" in action) return void load();
    if (action.source === "reset") return change(preset, "60");
    if (action.stockCode) return openStockPreview({code: action.stockCode, name: action.stockName}, action.previewDate);
    if ("bucket" in action) {
      bucket = action.bucket === bucket ? "" : action.bucket;
      for (const bar of mount.querySelectorAll(".mv-bars button")) bar.setAttribute("aria-pressed", String(bar.dataset.bucket === bucket));
      result = "";
      page = 0;
    } else if ("result" in action) {
      result = action.result;
      page = 0;
    } else if ("page" in action) {
      page += Number(action.page);
    } else return;
    renderSamples();
    if (action.page) select(".mv-samples").scrollIntoView({block: "start"});
    if ("result" in action) select('[data-result][aria-pressed="true"]').focus({preventScroll: true});
  });

  window.ModelValidation = {
    load,
    leave() { state.requests.validation?.abort(); },
    urlParams(params) {
      if (key !== preset) params.set("validation_model", key);
      if (period !== "60") params.set("validation_period", period);
    },
    restore(params) {
      key = params.get("validation_model") || preset;
      period = params.get("validation_period") || "60";
    },
  };
})();

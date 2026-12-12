/* Shared desktop release inbox. Existing query code and personal data stay independent. */
(() => {
  'use strict';
  const READ_KEY = 'lianban-desktop-read-release';
  const releasePrefix = 'https://github.com/x107108/lianban-archive-desktop/releases/tag/v';
  const versionPattern = /^20\d{2}\.\d{2}\.\d{2}(?:\.\d{1,6})?$/;
  const endpoint = '/__desktop__/updates';
  const stages = {
    checking: '正在确认最新正式版…',
    downloading: '正在下载更新包…',
    verifying: '正在校验更新包…',
    installing: '正在安装新版…',
    restarting: '正在重启共享版…',
  };

  function isUnread(notice, readId) { return Boolean(notice && notice.id !== readId); }
  function isOfficialNotice(notice) {
    return Boolean(notice && versionPattern.test(notice.version) && notice.url === releasePrefix + notice.version);
  }
  function isUpgraded(current, previous, target) {
    if (![current, previous, target].every(value => versionPattern.test(value))) return false;
    const [now, before, expected] = [current, previous, target].map(value =>
      value.split('.').length === 3 ? value + '.0' : value);
    return now.localeCompare(before, 'en', {numeric: true}) > 0
      && now.localeCompare(expected, 'en', {numeric: true}) >= 0;
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { isUnread, isOfficialNotice, isUpgraded };
    return;
  }
  const topbar = document.querySelector('.topbar-right');
  if (!topbar) return;
  const element = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  let readId = '';
  try { readId = localStorage.getItem(READ_KEY) || ''; } catch (_) {}
  let state = { current_version: '', notice: null, checking: true, checked_at: null, unavailable: false };
  let busy = false;
  let timer;
  let remindAt = 0;
  let remindedId = '';
  let upgrade = null;
  let failure = '';
  let reloadPending = false;

  const button = element('button', 'text-button update-inbox-button', '站内信');
  button.type = 'button';
  button.setAttribute('aria-haspopup', 'dialog');
  button.setAttribute('aria-controls', 'update-inbox');
  const badge = element('span', 'update-unread-dot');
  badge.setAttribute('aria-hidden', 'true');
  badge.hidden = true;
  button.append(badge);
  topbar.prepend(button);

  const banner = element('section', 'update-banner');
  banner.hidden = true;
  banner.setAttribute('role', 'status');
  const bannerText = element('span');
  const bannerAction = element('button', 'text-button', '查看更新');
  bannerAction.type = 'button';
  banner.append(bannerText, bannerAction);
  document.querySelector('.intro').after(banner);

  const dialog = element('dialog', 'update-dialog');
  dialog.id = 'update-inbox';
  dialog.setAttribute('aria-labelledby', 'update-inbox-title');
  const heading = element('div', 'update-heading');
  const title = element('h2', '', '站内信');
  title.id = 'update-inbox-title';
  const close = element('button', 'icon-button', '×');
  close.type = 'button';
  close.setAttribute('aria-label', '关闭站内信');
  heading.append(title, close);
  const current = element('p', 'update-current');
  const status = element('p', 'update-status');
  status.setAttribute('role', 'status');
  const card = element('article', 'update-notice');
  const noticeTitle = element('h3');
  const date = element('p', 'update-date');
  const notes = element('p', 'update-notes');
  const download = element('button', 'button primary', '立即更新');
  download.type = 'button';
  const progress = element('progress', 'update-progress');
  progress.setAttribute('aria-label', '更新进度');
  const hint = element('p', 'update-hint');
  card.append(noticeTitle, date, notes, progress, download, hint);
  const check = element('button', 'button secondary', '检查更新');
  check.type = 'button';
  const footer = element('div', 'update-footer');
  const later = element('button', 'button secondary', '稍后提醒');
  later.type = 'button';
  later.hidden = true;
  footer.append(check, later);
  dialog.append(heading, current, status, card, footer);
  document.body.append(dialog);

  function markRead() {
    if (!state.notice) return;
    readId = state.notice.id;
    try { localStorage.setItem(READ_KEY, readId); } catch (_) {}
  }
  function renderProgress() {
    const {state: phase, downloaded, total} = state.install;
    noticeTitle.textContent = upgrade.target ? '共享版 v' + upgrade.target : '共享版';
    hint.textContent = '请勿关闭程序。新版启动后，本页将自动刷新。';
    if (phase !== 'downloading' || upgrade.disconnected) {
      progress.removeAttribute('value');
      status.textContent = upgrade.disconnected ? '正在重新连接本地服务，确认安装版本…' : stages[phase];
      return;
    }
    const mb = bytes => (bytes / 1048576).toFixed(1) + ' MB';
    let summary = '已下载 ' + mb(downloaded);
    if (total) {
      progress.max = total;
      progress.value = downloaded;
      summary += ' / ' + mb(total) + '（' + Math.floor(downloaded * 100 / total) + '%）';
    } else progress.removeAttribute('value');
    status.textContent = summary;
  }
  function render() {
    const notice = state.notice;
    const unread = isUnread(notice, readId);
    badge.hidden = !unread;
    button.setAttribute('aria-label', unread ? '站内信，1 条未读更新' : '站内信');
    banner.hidden = dialog.open || (!notice && !state.unavailable && !upgrade && !failure);
    banner.classList.toggle('unavailable', state.unavailable || Boolean(failure));
    bannerText.textContent = upgrade ? '正在更新共享版…' : failure || (state.unavailable
      ? '更新检查未成功，暂时无法确认是否有新版，请重试。'
      : state.checking ? '正在检查最新版本…'
      : notice ? '发现新版本 v' + notice.version + '，升级提醒会保留到更新完成。' : '');
    bannerAction.textContent = notice || upgrade ? '查看更新' : '重试检查';
    title.textContent = upgrade ? '正在更新共享版' : notice ? '发现新版本' : '站内信';
    close.hidden = Boolean(notice || upgrade);
    later.hidden = !notice;
    later.disabled = Boolean(upgrade);
    current.textContent = state.current_version ? '当前版本 ' + state.current_version : '正在读取版本信息';
    check.disabled = Boolean(upgrade) || busy || state.checking;
    check.textContent = busy || state.checking ? '正在检查…' : '检查更新';
    status.classList.toggle('has-error', Boolean(failure));
    card.hidden = !notice && !upgrade;
    download.disabled = check.disabled;
    date.hidden = notes.hidden = download.hidden = footer.hidden = Boolean(upgrade);
    progress.hidden = !upgrade;
    if (upgrade) return renderProgress();
    status.textContent = failure || (state.checking ? '正在检查新版本…'
      : state.unavailable ? '暂时无法确认最新版本。已有消息仍可查看，网站可继续正常使用。'
      : notice ? '点击“立即更新”，程序会自动下载、校验、安装并重启。'
      : state.checked_at ? '本次检查未发现比当前安装版本更新的正式版本。' : '暂时无法检查更新，请稍后重试。');
    download.textContent = failure ? '重试更新' : '立即更新';
    hint.textContent = '更新会保留你的标签、黑名单和备注。选择稍后提醒，约 10 分钟后或下次打开页面时再提示。';
    if (notice) {
      noticeTitle.textContent = notice.title;
      date.textContent = '版本 ' + notice.version
        + (notice.published_at ? ' · ' + notice.published_at.slice(0, 10) : '');
      notes.textContent = notice.notes;
    }
  }
  function openInbox() {
    if (!dialog.open) dialog.showModal();
    render();
    checkUpdates(true);
  }
  function showUpdatePrompt() {
    const openDialog = document.querySelector('dialog[open]');
    if (openDialog && openDialog !== dialog) return;
    if (reloadPending) return window.location.reload();
    if (dialog.open || document.visibilityState === 'hidden') return;
    if (!upgrade && (!state.notice || state.checking || state.unavailable
        || (state.notice.id === remindedId && Date.now() < remindAt))) return;
    dialog.showModal();
    render();
  }
  function acknowledgeUpdate() {
    if (upgrade || !state.notice) return;
    markRead();
    remindedId = state.notice.id;
    remindAt = Date.now() + 10 * 60 * 1000;
    dialog.close();
    render();
  }
  function acceptSnapshot(next) {
    if (!isOfficialNotice(next.notice)) next.notice = null;
    if (next.notice?.id !== state.notice?.id) failure = '';
    state = next;
    const install = next.install;
    if (install?.state === 'failed') {
      failure = install.error || '更新未完成，请重试。';
    } else if (stages[install?.state]) {
      upgrade ||= {from: next.current_version, target: next.notice?.version};
      if (install.version) upgrade.target = install.version;
      upgrade.disconnected = false;
      failure = '';
      return;
    } else if (upgrade) {
      // A successful connection alone does not mean the new program started.
      reloadPending = isUpgraded(next.current_version, upgrade.from, upgrade.target);
      if (!reloadPending) failure = '未能确认新版已启动，请重新检查更新。';
    }
    upgrade = null;
  }
  async function checkUpdates(manual, start = false) {
    if (busy || reloadPending || (start && (upgrade || !state.notice || state.checking))) return;
    clearTimeout(timer);
    if (start) {
      markRead();
      upgrade = {from: state.current_version, target: state.notice.version};
      state.install = {state: 'checking'};
      failure = '';
    }
    busy = true;
    render();
    try {
      const request = {cache: 'no-store', signal: AbortSignal.timeout(8000)};
      const response = start
        ? await fetch(endpoint + '/install', {...request, method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'})
        : await fetch(endpoint + (manual && !upgrade ? '?check=1' : ''), request);
      const result = await response.json();
      if (response.ok) acceptSnapshot(result);
      else if (start) {
        upgrade = null;
        failure = result.error || '无法启动更新，请重试。';
      } else throw new Error('Unavailable');
    } catch (_) {
      if (upgrade) {
        // The old server can exit between any two polls, including during installation.
        upgrade.disconnected ||= Date.now();
        if (Date.now() - upgrade.disconnected >= 120000) {
          upgrade = null;
          failure = '连接本地服务超时，未能确认更新结果。请重新启动共享版并检查版本。';
        }
      } else { state.checking = false; state.unavailable = true; }
    } finally { busy = false; render(); }
    showUpdatePrompt();
    const delay = upgrade ? 1000 : state.checking ? 1500 : 60 * 1000;
    timer = setTimeout(() => checkUpdates(false), remindAt > Date.now() ? Math.min(delay, remindAt - Date.now()) : delay);
  }
  button.addEventListener('click', openInbox);
  bannerAction.addEventListener('click', openInbox);
  close.addEventListener('click', () => dialog.close());
  later.addEventListener('click', acknowledgeUpdate);
  download.addEventListener('click', () => checkUpdates(false, true));
  dialog.addEventListener('cancel', event => { if (state.notice || upgrade) event.preventDefault(); });
  dialog.addEventListener('close', () => { render(); button.focus(); });
  check.addEventListener('click', () => checkUpdates(true));
  window.addEventListener('storage', event => {
    if (event.key === READ_KEY) { readId = event.newValue || ''; render(); }
  });
  document.addEventListener('close', showUpdatePrompt, true);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') { showUpdatePrompt(); checkUpdates(true); }
  });
  window.addEventListener('online', () => checkUpdates(true));
  window.addEventListener('focus', () => { if (document.visibilityState !== 'hidden') checkUpdates(true); });
  checkUpdates(true);
})();

"""Public release notices; no credentials or personal database access."""
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
import json
import re
import threading
import time
import urllib.request

REPOSITORY = 'https://github.com/x107108/lianban-archive-desktop'
FEED_URL = 'https://raw.githubusercontent.com/x107108/lianban-archive-desktop/main/updates/latest.json'
FALLBACK_FEED_URL = 'https://api.github.com/repos/x107108/lianban-archive-desktop/contents/updates/latest.json?ref=main'
LATEST_CHECKSUM_URL = REPOSITORY + '/releases/latest/download/SHA256SUMS.txt'
VERSION_PATTERN = r'20[0-9]{2}\.[0-9]{2}\.[0-9]{2}(?:\.[0-9]{1,6})?'
PACKAGE_SUFFIXES = {'.zip', '-macos-arm64.tar.gz', '-macos-x86_64.tar.gz'}
CHECK_INTERVAL = 300
FAILURE_INTERVAL = 60
MANUAL_INTERVAL = 30


def version_key(value):
    if not isinstance(value, str) or not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError('Invalid release version')
    parts = tuple(int(part) for part in value.split('.'))
    date(*parts[:3])
    return (*parts[:3], parts[3] if len(parts) == 4 else 0)


def normalize_notice(value, *, allow_undated=False):
    if not isinstance(value, dict):
        raise ValueError('Invalid release notice')
    version = value.get('version')
    version_key(version)
    title, notes, published = (value.get(key) for key in ('title', 'notes', 'published_at'))
    if not isinstance(title, str) or not title.strip() or len(title) > 120:
        raise ValueError('Invalid notice title')
    if not isinstance(notes, str) or len(notes) > 5000:
        raise ValueError('Invalid notice text')
    if published is not None or not allow_undated:
        if not isinstance(published, str) or len(published) > 40:
            raise ValueError('Invalid publication time')
        stamp = datetime.fromisoformat(published.replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('Publication time needs a timezone')
    return {'id': 'release:' + version, 'version': version, 'title': title.strip(),
            'notes': notes, 'published_at': published,
            'url': REPOSITORY + '/releases/tag/v' + version}


@contextmanager
def public_response(url, accept, timeout):
    request = urllib.request.Request(url,
        headers={'User-Agent': 'Lianban-Desktop-Update-Notice/3',
                 'Accept': accept, 'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        # GitHub redirects release assets to its HTTPS download servers.
        final = urlsplit(getattr(response, 'url', url))
        host = final.hostname or ''
        if final.scheme != 'https' or not (host in ('github.com', 'api.github.com')
                                          or host.endswith('.githubusercontent.com')):
            raise ValueError('更新地址异常，已停止下载。')
        yield response


def _read_public(url, accept):
    separator = '&' if '?' in url else '?'
    with public_response(url + separator + 'check=' + str(int(time.time())), accept, timeout=5) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError('Release response is too large')
    return raw


def latest_packages():
    manifest = _read_public(LATEST_CHECKSUM_URL, 'text/plain').decode('ascii')
    packages = re.findall(
        rf'(?m)^([0-9a-fA-F]{{64}})[ \t]+\*?lianban-archive-desktop-v({VERSION_PATTERN})'
        r'(\.zip|-macos-(?:arm64|x86_64)\.tar\.gz)[ \t]*\r?$',
        manifest,
    )
    versions = {version for _, version, _ in packages}
    hashes = {suffix: digest.lower() for digest, _, suffix in packages}
    if len(packages) != len(PACKAGE_SUFFIXES) or hashes.keys() != PACKAGE_SUFFIXES or len(versions) != 1:
        raise ValueError('The latest official checksums do not describe one complete shared release')
    version = versions.pop()
    version_key(version)
    return version, hashes


def fetch_notice():
    # The checksum link tracks GitHub's latest stable release independently of
    # the REST API quota and the main-branch cache.
    notices = []
    last_error = None
    for url in (FEED_URL, FALLBACK_FEED_URL):
        try:
            notices.append(normalize_notice(json.loads(_read_public(url, 'application/vnd.github.raw+json'))))
        except (OSError, ValueError) as error:
            last_error = error
    try:
        latest, _ = latest_packages()
    except (OSError, ValueError) as error:
        last_error = error
    else:
        if all(notice['version'] != latest for notice in notices):
            notices.append(normalize_notice({
                'version': latest, 'title': '共享版更新',
                'notes': '最新正式版已可下载。点击“立即更新”即可下载并安装。',
                'published_at': None,
            }, allow_undated=True))
    if not notices:
        raise last_error
    return max(notices, key=lambda notice: version_key(notice['version']))


class NoticeService:
    def __init__(self, current_version, cache_path, fetcher=None, clock=time.time):
        version_key(current_version)
        self.current_version = current_version
        self.cache_path = Path(cache_path)
        self.fetcher = fetch_notice if fetcher is None else lambda: normalize_notice(fetcher())
        self.clock = clock
        self.lock = threading.Lock()
        self.worker = None
        self.notice = None
        self.checked_at = None
        self.last_attempt = None
        self.error = False
        try:
            cache = json.loads(self.cache_path.read_text(encoding='utf-8'))
            self.notice = normalize_notice(cache['notice'], allow_undated=True)
            stamp = cache['checked_at']
            if type(stamp) not in (int, float) or not 0 < stamp <= self.clock():
                raise ValueError('Invalid cache time')
            # Keep the last confirmed message available while checking on startup.
            self.checked_at = stamp
        except (OSError, ValueError, KeyError, TypeError):
            self.notice = None

    def refresh(self, force=False):
        with self.lock:
            now = self.clock()
            interval = MANUAL_INTERVAL if force else FAILURE_INTERVAL if self.error else CHECK_INTERVAL
            if self.worker and self.worker.is_alive():
                return
            if self.last_attempt is not None and now - self.last_attempt < interval:
                return
            self.last_attempt = now
            self.worker = threading.Thread(target=self._check, daemon=True)
            self.worker.start()

    def _check(self):
        try:
            notice = self.fetcher()
            checked_at = self.clock()
            with self.lock:
                if self.notice:
                    saved = version_key(self.notice['version'])
                    fetched = version_key(notice['version'])
                    if fetched < saved:
                        self.error = True
                        return
                    if fetched == saved and not notice['published_at']:
                        notice = self.notice
                self.notice, self.checked_at, self.error = notice, checked_at, False
            try:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self.cache_path.with_suffix('.tmp')
                temporary.write_text(json.dumps({'notice': notice, 'checked_at': checked_at},
                                                ensure_ascii=False), encoding='utf-8')
                temporary.replace(self.cache_path)
            except OSError:
                pass
        except Exception:
            # A failed network check must never interrupt local queries or discard a good notice.
            with self.lock:
                self.error = True

    def snapshot(self, force=False):
        self.refresh(force=force)
        with self.lock:
            checking = bool(self.worker and self.worker.is_alive())
            newer = self.notice and version_key(self.notice['version']) > version_key(self.current_version)
            return {'current_version': self.current_version, 'checking': checking,
                    'checked_at': self.checked_at, 'unavailable': self.error,
                    'notice': dict(self.notice) if newer else None}

"""Launch the shared application with per-copy lifecycle management."""
from pathlib import Path
import argparse
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import sys
import threading
from urllib.parse import unquote, urlsplit
from http.server import SimpleHTTPRequestHandler
from update_notices import NoticeService
from desktop_update import DesktopUpdate
from shared_announcements import AnnouncementService

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
PROJECT_KEY = hashlib.sha256(str(ROOT).casefold().encode('utf-8')).hexdigest()

def serve(port, no_updates=False):
    import app
    import abnormal_daily
    import archive_repair_seed
    import published_tags
    import shareholder_seed
    import suspension_seed
    import seven_seed
    session_file = ROOT/'data/desktop-session.json'
    session = {'pid': os.getpid(), 'port': port, 'project_key': PROJECT_KEY,
               'instance_id': secrets.token_hex(16), 'token': secrets.token_hex(32), 'state': 'starting'}
    session_file.write_text(json.dumps(session), encoding='utf-8')
    version = json.loads((ROOT/'VERSION.json').read_text(encoding='utf-8'))['version']
    session['version'] = version
    installer = DesktopUpdate(ROOT, version)
    notices = NoticeService(version, ROOT/'data/update-notice-cache.json')
    notices.refresh()
    announcements = AnnouncementService(ROOT/"data/shared-announcements.json")
    announcements.refresh()

    class DesktopHandler(app.LocalHandler):
        def send_head(self):
            path = urlsplit(self.path).path
            if path in ('/', '/index.html', '/updates.js', '/updates.css', '/migration.js', '/migration.css'):
                filename = 'index.html' if path in ('/', '/index.html') else path[1:]
                raw = (ROOT/'web'/filename).read_bytes()
                if filename == 'index.html':
                    extension = ('<link rel="stylesheet" href="/updates.css?v=' + version + '">'
                                 '<script src="/updates.js?v=' + version + '" defer></script>'
                                 '<link rel="stylesheet" href="/migration.css?v=' + version + '">'
                                 '<script src="/migration.js?v=' + version + '" defer></script>')
                    raw = raw.replace(b'</head>', extension.encode('utf-8') + b'</head>', 1)
                content_type = {'index.html':'text/html', 'updates.js':'text/javascript',
                                'updates.css':'text/css', 'realtime.js':'text/javascript',
                                'migration.js':'text/javascript', 'migration.css':'text/css'}[filename]
                self.send_response(200)
                self.send_header('Content-Type', content_type + '; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                return io.BytesIO(raw)
            return super().send_head()

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == '/api/announcement':
                return self.reply(announcements.snapshot())
            if parsed.path == '/__desktop__/updates':
                return self.reply({**notices.snapshot(force=parsed.query == 'check=1'), 'install': installer.snapshot()})
            if parsed.path == '/__desktop__/status':
                return self.reply({k:v for k,v in session.items() if k!='token'})
            if parsed.path in ('/updates.js', '/updates.css', '/realtime.js', '/migration.js', '/migration.css'):
                return SimpleHTTPRequestHandler.do_GET(self)
            return super().do_GET()

        def do_POST(self):
            if urlsplit(self.path).path == '/__desktop__/updates/install':
                if not self.is_local_request() or not self.headers.get('Origin'):
                    return self.reply({'error': '请从本机共享版页面更新。'}, 403)
                if self.headers.get_content_type() != 'application/json':
                    return self.reply({'error': '更新请求格式错误。'}, 415)
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 64 or json.loads(self.rfile.read(length)) != {}:
                        raise ValueError
                except ValueError:
                    return self.reply({'error': '更新请求不接受自定义下载地址或版本。'}, 400)
                info = notices.snapshot()
                if not info['notice']:
                    return self.reply({'error': '暂未找到可安装的新版，请重新检查。'}, 409)
                installer.start(self.server, info['notice']['version'])
                return self.reply({**info, 'install': installer.snapshot()}, 202)

            if urlsplit(self.path).path == '/api/announcement/popup':
                if self.headers.get('Origin') != 'http://' + self.headers.get('Host', ''):
                    return self.reply({'error': '请在本共享版页面操作。'}, 403)
                return self.reply(announcements.snapshot(claim=True))

            if urlsplit(self.path).path in ('/__desktop__/personal-data/preview', '/__desktop__/personal-data/import'):
                import personal_data
                if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                    return self.reply({'error': '请选择 JSON 迁移文件。'}, 415)
                origin = self.headers.get('Origin')
                if origin and origin != 'http://' + self.headers.get('Host', ''):
                    return self.reply({'error': '请在本共享版页面操作。'}, 403)
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= personal_data.MAX_BYTES:
                        return self.reply({'error': '迁移文件不能超过 20 MB。'}, 413)
                    data = personal_data.validate(json.loads(self.rfile.read(length)))
                    with self.server.data_request() as allowed:
                        if not allowed:
                            return self.reply({'error': '正在切换数据目录，请稍后重试。'}, 503)
                        archive = self.server.db_path
                        if urlsplit(self.path).path.endswith('/preview'):
                            return self.reply({**personal_data.summary(data), 'directory': str(archive.parent)})
                        preview_directory = self.headers.get('X-Migration-Directory')
                        if preview_directory is not None and unquote(preview_directory) != str(archive.parent):
                            return self.reply({'error': '数据目录已切换，请重新选择迁移文件并核对目标文件夹。'}, 409)
                        return self.reply(personal_data.import_data(archive, data))
                except (ValueError, TypeError, KeyError, OverflowError) as exc:
                    return self.reply({'error': str(exc) or '迁移文件格式无效。'}, 400)
                except (OSError, sqlite3.Error):
                    return self.reply({'error': '无法备份或写入当前数据文件夹，请检查可用空间和权限后重试。'}, 500)
            if urlsplit(self.path).path == '/__desktop__/shutdown':
                supplied = self.headers.get('X-Desktop-Token', '')
                if not hmac.compare_digest(supplied, session['token']):
                    return self.reply({'error':'Invalid launcher token'}, 403)
                self.reply({'stopping':True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            return super().do_POST()

    class DesktopServer(app.LocalServer):
        request_handler = DesktopHandler

        def pause_for_update(self):
            # Use the same write barrier as a change of data directory.
            with self._condition:
                if self._storage_status in ('choosing', 'switching'):
                    raise ValueError('正在切换数据目录，请完成后再更新。')
                self._storage_status = 'switching'
                self._condition.wait_for(lambda: not self._active_requests)
            self.stop_data_services(wait=True)

        def resume_after_update(self):
            with self._condition:
                self.start_data_services()
                self._storage_status = 'ready'

        def initialize_storage(self, path):
            archive_repair_seed.apply(path)
            published_tags.apply(path)
            published_tags.initialize_catalog(path)
            shareholder_seed.apply(path)
            suspension_seed.apply(path)
            seven_seed.apply(path)
            return super().initialize_storage(path)

    class OfflineRefresher:
        def __init__(self, *args, **kwargs): pass
        def maybe_refresh(self, *args, **kwargs): pass
        def start(self): pass
        def stop(self): pass
        def wait(self): pass
        def maybe_refresh_cycles(self, *args): return False
        cycles_updating = False
    # Published labels remain the default; provider refreshes cannot replace them.
    app.concept_tags.Refresher = OfflineRefresher
    if no_updates:
        app.industry.Refresher = OfflineRefresher
        app.registration.Refresher = OfflineRefresher
        app.suspension.Refresher = OfflineRefresher
        app.live_update.Refresher = OfflineRefresher
        app.live_pool.Refresher = OfflineRefresher
        app.intraday_backfill.Refresher = OfflineRefresher
        app.leader_refresh.Refresher = OfflineRefresher
        app.shareholders.Refresher = OfflineRefresher
        app.control_owners.Refresher = OfflineRefresher
        app.seal_monitor.Refresher = OfflineRefresher
        abnormal_daily.Refresher = OfflineRefresher
        app.convertible_bonds.refresh = lambda *args, **kwargs: None
    while True:
        server = DesktopServer(port, app.db.local_db_path(), app.db.STORAGE_CONFIG)
        session['state'] = 'running'
        session_file.write_text(json.dumps(session), encoding='utf-8')
        try:
            app.run_server(server)
        finally:
            session['state'] = 'stopped'
            session_file.write_text(json.dumps(session), encoding='utf-8')
        # Only release the listening port after the new runtime and backups are ready.
        if not installer.ready or installer.restart(port, no_updates):
            break

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['serve'])
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-updates', action='store_true', help='Offline acceptance testing only')
    options = parser.parse_args()
    serve(options.port, options.no_updates)

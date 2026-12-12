"""Install a verified shared release beside this copy and switch on successful startup."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from urllib.request import urlopen

from backup_db import snapshot
from update_package import PROJECT, prepare_package

PRODUCT = 'x107108/' + PROJECT


def installation(root):
    """Recognize an online install or a previous self-update, otherwise stay in this copy."""
    if root.parent.parent.name != 'versions':
        return root, None
    base = root.parents[2]
    if sys.platform == 'win32' and (base / 'installer-owner.json').is_file():
        owner = json.loads((base / 'installer-owner.json').read_text(encoding='utf-8-sig'))
        marker = base / 'active-install.json'
        record = json.loads(marker.read_text(encoding='utf-8-sig'))
        if owner.get('product') != PRODUCT or record.get('product') != PRODUCT:
            raise ValueError('安装目录标识不匹配，已取消更新。')
        active = record['root']
    elif sys.platform == 'darwin' and (base / 'managed-project.txt').is_file():
        marker = base / 'active.txt'
        if (base / 'managed-project.txt').read_text().strip() != PROJECT + '-macos':
            raise ValueError('安装目录标识不匹配，已取消更新。')
        active = marker.read_text().strip()
    elif re.fullmatch(r'lb-[0-9a-f]{12}', root.parent.name):
        return base, None
    else:
        return root, None
    if (base / active).resolve() != root:
        raise ValueError('此目录不是当前使用的版本，请从最新安装目录启动。')
    return base, marker


def install_runtime(root):
    """Use the package's own offline installer, including its manifest verification."""
    env = os.environ.copy()
    flags = 0
    if sys.platform == 'win32':
        ps = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0'
        env['PSModulePath'] = str(ps / 'Modules')
        args = [ps / 'powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                '-File', root / 'launcher.ps1', '-Action', 'install', '-NoBrowser']
        flags = subprocess.CREATE_NO_WINDOW
    else:
        args = [root / 'launcher-macos.command', 'install']
    with (root.parent / 'install.log').open('wb') as log:
        subprocess.run(args, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=300, creationflags=flags)


def preserve_data(root, new, archive):
    # Keep the selected folder, including its intraday caches and query preferences.
    # Only the new copy's storage pointer is written. Never replace a user's database.
    from local_storage import save_directory

    backups = new.parent / 'backups'
    snapshot(archive, backups / archive.name)
    prefs = archive.with_name('personal-preferences.sqlite3')
    if prefs.is_file():
        snapshot(prefs, backups / prefs.name)
    save_directory(new / '.lianban-storage.json', archive.parent)
    for name in ('.lianban-ebk.json', 'data/shared-announcements.json'):
        if (root / name).is_file():
            shutil.copyfile(root / name, new / name)


def start_release(root, port, offline):
    # Use exactly the previous port so open tabs can reconnect to the same origin.
    if sys.platform == 'win32':
        active = json.loads((root / '.runtime/active.json').read_text(encoding='utf-8-sig'))
        python = (root / active['python']).resolve()
        if not python.is_relative_to(root / '.runtime'):
            raise ValueError('新版运行环境路径无效。')
    else:
        python = root / '.runtime/macos/python/bin/python3'
    args = [python, root / 'desktop.py', 'serve', '--port', str(port)]
    if offline:
        args.append('--no-updates')
    with (root / 'data/server.log').open('ab') as out, (root / 'data/server-error.log').open('ab') as err:
        return subprocess.Popen(args, cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                start_new_session=sys.platform != 'win32',
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def activate(root, new, version, digest, port, offline):
    base, marker = installation(root)
    relative = new.relative_to(base)
    pointer = root / '.runtime/next-version.txt'
    temporary = pointer.with_suffix('.tmp')
    temporary.write_text(Path(os.path.relpath(new, root)).as_posix(), encoding='ascii')
    if marker:
        pending = new.parent / 'active.tmp'
        if marker.name == 'active-install.json':
            pending.write_text(json.dumps({'product': PRODUCT, 'root': str(relative),
                                           'version': version, 'sha256': digest}), encoding='utf-8')
        else:
            pending.write_text(str(relative) + '\n', encoding='utf-8')
    process = start_release(new, port, offline)
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and process.poll() is None:
            time.sleep(.25)
            try:
                with urlopen(f'http://127.0.0.1:{port}/__desktop__/status', timeout=2) as response:
                    status = json.load(response)
                if status.get('pid') == process.pid and status.get('state') == 'running' and status.get('version') == version:
                    break
            except (OSError, ValueError):
                continue
        else:
            raise RuntimeError('新版未能在原端口启动。')
        temporary.replace(pointer)
        if marker:
            try:
                pending.replace(marker)
            except OSError:
                pointer.replace(temporary)
                raise
    except Exception:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        raise


class DesktopUpdate:
    def __init__(self, root, version):
        self.root = root
        self.version = version
        self.lock = threading.Lock()
        self.status = {'state': 'idle'}
        self.ready = None

    def snapshot(self):
        with self.lock:
            return dict(self.status)

    def progress(self, **changes):
        with self.lock:
            self.status.update(changes)

    def start(self, server, offered_version):
        with self.lock:
            if self.status['state'] not in ('idle', 'failed'):
                return
            self.status = {'state': 'checking', 'version': offered_version, 'downloaded': 0, 'total': 0}
            threading.Thread(target=self.prepare, args=(server, offered_version),
                             daemon=True, name='desktop-update').start()

    def prepare(self, server, offered_version):
        try:
            base, _ = installation(self.root)
            stage = base / 'versions' / ('lb-' + uuid.uuid4().hex[:12])
            stage.mkdir(parents=True)
            version, digest = prepare_package(self.version, offered_version, stage, self.progress)
            new = stage / PROJECT
            self.progress(state='installing', version=version)
            install_runtime(new)
            server.pause_for_update()
            try:
                preserve_data(self.root, new, server.db_path)
            except Exception:
                server.resume_after_update()
                raise
            self.ready = new, version, digest
            self.progress(state='restarting')
            server.shutdown()
        except Exception as exc:
            traceback.print_exc()
            if isinstance(exc, ValueError) or (isinstance(exc, OSError) and exc.errno is None):
                error = str(exc)
            elif isinstance(exc, subprocess.SubprocessError):
                error = '新版安装校验未通过，请检查安装目录和剩余空间后重试。'
            else:
                error = '无法准备新版或备份数据，请检查数据目录、写入权限和剩余空间。'
            self.progress(state='failed', error=error)

    def restart(self, port, offline):
        new, version, digest = self.ready
        self.ready = None
        try:
            activate(self.root, new, version, digest, port, offline)
            return True
        except Exception:
            traceback.print_exc()
            self.progress(state='failed', error='新版启动失败，已恢复原版本，请重试。')
            return False

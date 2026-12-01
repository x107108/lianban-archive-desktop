"""Activate a downloaded Mac release, retaining the previous copy and snapshot."""
from contextlib import closing
from pathlib import Path
import argparse
import json
import sqlite3
import subprocess
import sys
import uuid
from backup_db import snapshot

ROOT = Path(__file__).resolve().parent
STORAGE_CONFIG = '.lianban-storage.json'


def active_archive(install):
    config = install / STORAGE_CONFIG
    if not config.is_file():
        return install / 'data/archive.sqlite3', None
    directory = json.loads(config.read_text(encoding='utf-8')).get('directory', '')
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        raise ValueError('原安装的数据目录设置无效。')
    archive = Path(directory) / 'archive.sqlite3'
    if not archive.is_file():
        raise ValueError('原安装的数据目录不可用，请连接原数据目录后再升级。')
    return archive, config


def main(base, no_browser=False):
    base = base.resolve()
    marker = base / 'managed-project.txt'
    if not marker.exists() or marker.read_text().strip() != 'lianban-archive-desktop-macos':
        raise RuntimeError('不能接管未识别的安装目录。')
    active = base / 'active.txt'
    old = (base / active.read_text().strip()).resolve() if active.exists() else None
    if old and (not old.is_relative_to(base / 'versions') or not (old / 'BUNDLE.json').is_file()):
        raise RuntimeError('原安装记录无效，旧文件已保留。')
    def run(root, action, *extra):
        return subprocess.run([str(root / 'launcher-macos.command'), action, *extra], cwd=root, check=True)
    version = json.loads((ROOT / 'VERSION.json').read_text())['version']
    extra = ['--no-browser'] if no_browser else []
    if old and json.loads((old / 'VERSION.json').read_text())['version'] == version:
        run(old, 'verify')
        run(old, 'start', *extra)
        print('已复用当前版本：' + str(old))
        return
    run(ROOT, 'verify')
    was_running = False
    if old:
        source_archive, source_config = active_archive(old)
        # Ask the old interpreter about its own copy, not the new ROOT.
        python = old / '.runtime/macos/python/bin/python3'
        result = subprocess.run([str(python), '-c', 'import launcher_macos; print(bool(launcher_macos.session()))'],
                                cwd=old, check=True, capture_output=True, text=True)
        was_running = result.stdout.strip() == 'True'
        run(old, 'stop')
    try:
        if old and source_archive.is_file():
            snapshots = base / 'snapshots'
            snapshots.mkdir(exist_ok=True)
            snapshot_id = 'before-' + version + '-' + uuid.uuid4().hex
            for database in (source_archive, source_archive.with_name('personal-preferences.sqlite3')):
                if not database.is_file():
                    continue
                prefix = '' if database == source_archive else 'personal-preferences-'
                backup = snapshot(database, snapshots / (prefix + snapshot_id + '.sqlite3'))
                if not source_config:
                    (ROOT / 'data').mkdir(exist_ok=True)
                    with closing(sqlite3.connect(backup.as_uri() + '?mode=ro', uri=True)) as source, closing(sqlite3.connect(ROOT / 'data' / database.name)) as target:
                        source.backup(target)
            if source_config:
                (ROOT / STORAGE_CONFIG).write_bytes(source_config.read_bytes())
        run(ROOT, 'install')
        run(ROOT, 'start', *extra)
    except (OSError, sqlite3.Error, RuntimeError, subprocess.CalledProcessError):
        run(ROOT, 'stop')
        if old and was_running:
            run(old, 'start', *extra)
        raise
    temporary = base / ('active-' + uuid.uuid4().hex + '.txt')
    temporary.write_text(str(ROOT.relative_to(base)) + '\n')
    temporary.replace(active)
    for name, action in (('启动连板档案.command', 'start'), ('停止连板档案.command', 'stop')):
        path = base / name
        path.write_text('#!/bin/bash\nset -e\ncd -- "$(dirname -- "$0")"\n'
                        'active="$(cat active.txt)"\nexec "./$active/launcher-macos.command" ' + action + ' "$@"\n')
        path.chmod(0o755)
    print('安装目录：' + str(ROOT))
    print('以后请使用此处的启停入口：' + str(base))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('base', type=Path)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    main(args.base, args.no_browser)

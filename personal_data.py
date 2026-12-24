"""Import explicitly exported personal records, never a publisher's private DB."""
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import hashlib
import json
import re
import sqlite3
import uuid

import database as db
import local_preferences

MAX_BYTES = 20 * 1024 * 1024


def validate(data):
    if not isinstance(data, dict) or data.get('format') != 'lianban-personal-data' or data.get('version') != 1:
        raise ValueError('请选择连板档案导出的个人数据文件。')
    def label(value):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 30 or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('文件中的标签格式无效。')
        return value.strip()
    def labels(values):
        if not isinstance(values, list) or len(values) > 100:
            raise ValueError('文件中的标签数量无效。')
        clean = [label(v) for v in values]
        return list({v.casefold(): v for v in clean}.values())
    def stamp(value):
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError('文件中的备注时间无效。')
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=db.TZ)).astimezone(db.TZ).isoformat(timespec='seconds')
    rows, nodes = data.get('stocks'), data.get('hierarchy', [])
    if not isinstance(rows, list) or len(rows) > 15000 or not isinstance(nodes, list) or len(nodes) > 10000:
        raise ValueError('文件中的股票或标签层级数量无效。')
    clean, codes = [], set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('code'), str) or not re.fullmatch(r'[0-9]{6}', row['code']) or row['code'] in codes:
            raise ValueError('文件中的股票代码无效或重复。')
        codes.add(row['code'])
        name = row.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError('文件中的股票名称无效。')
        item = {'code': row['code'], 'name': name.strip()}
        if 'tags' in row:
            if not isinstance(row['tags'], dict):
                raise ValueError('文件中的标签格式无效。')
            item['tags'] = {'values': labels(row['tags'].get('values')), 'source': labels(row['tags'].get('source', []))}
        if 'provinces' in row:
            regions = row['provinces']
            if (not isinstance(regions, list) or not regions or any(name not in db.PROVINCES for name in regions)
                    or len(set(regions)) != len(regions)):
                raise ValueError('文件中的自定义省份无效或重复。')
            item['provinces'] = regions
        if 'blacklisted' in row:
            if type(row['blacklisted']) is not bool:
                raise ValueError('文件中的黑名单格式无效。')
            item['blacklisted'] = row['blacklisted']
        if 'notes' in row:
            if not isinstance(row['notes'], list) or len(row['notes']) > 10000:
                raise ValueError('文件中的备注数量无效。')
            item['notes'] = []
            for note in row['notes']:
                if not isinstance(note, dict) or not isinstance(note.get('content'), str) or len(note['content']) > 5000 or any(ord(c) < 32 and c not in '\n\r\t' or ord(c) == 127 for c in note['content']):
                    raise ValueError('文件中的备注内容无效。')
                note_date = note.get('note_date', note.get('occurred_at', '')[:10])
                if not isinstance(note_date, str) or note_date and date.fromisoformat(note_date).isoformat() != note_date:
                    raise ValueError('文件中的备注日期无效。')
                item['notes'].append({'content': note['content'].replace('\r\n', '\n').replace('\r', '\n'),
                    'occurred_at': stamp(note.get('occurred_at')), 'updated_at': stamp(note.get('updated_at', note.get('occurred_at'))),
                    'note_date': note_date, 'deleted_at': stamp(note['deleted_at']) if note.get('deleted_at') else None})
        clean.append(item)
    hierarchy = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError('标签层级格式无效。')
        name, parent = label(node.get('name')), label(node['parent']) if node.get('parent') else ''
        if name.casefold() in hierarchy:
            raise ValueError('文件中存在重复的标签层级。')
        hierarchy[name.casefold()] = {'name': name, 'parent': parent}
    for node in hierarchy.values():
        seen, parent = {node['name'].casefold()}, node['parent'].casefold()
        while parent:
            if parent in seen or parent not in hierarchy:
                raise ValueError('标签层级存在循环或缺少父级。')
            seen.add(parent)
            parent = hierarchy[parent]['parent'].casefold()
    legacy = data.get('preferences', {})
    shareholder_key = 'limit-up-archive.shareholder-blocked-types.v1'
    if not isinstance(legacy, dict) or set(legacy) - {shareholder_key}:
        raise ValueError('文件中的浏览器偏好格式无效。')
    preferences = data.get('personal_preferences', {})
    local_preferences.validate(preferences)
    if shareholder_key in legacy:
        raw = legacy[shareholder_key]
        if not isinstance(raw, str) or len(raw) > 2000:
            raise ValueError('文件中的股东屏蔽选择无效。')
        selection = json.loads(raw)
        if isinstance(selection, list) and all(isinstance(name, str) for name in selection):
            selected = dict.fromkeys(selection, True)
            for name in ('基金', '其他', 'QFII'):
                selected.setdefault(name, False)
            selection = [list(pair) for pair in selected.items()]
        old_preferences = {'shareholder_blocked_types': selection}
        local_preferences.validate(old_preferences)
        preferences = {**old_preferences, **preferences}
    return {'format': 'lianban-personal-data', 'version': 1, 'stocks': clean,
            'hierarchy': list(hierarchy.values()), 'preferences': legacy, 'personal_preferences': preferences}


def summary(data):
    return {'stocks': len(data['stocks']), 'tag_stocks': sum('tags' in r for r in data['stocks']),
            'region_stocks': sum('provinces' in r for r in data['stocks']),
            'notes': sum(len(r.get('notes', [])) for r in data['stocks']),
            'blacklist': sum(r.get('blacklisted', False) for r in data['stocks']), 'hierarchy': len(data['hierarchy']),
            'preference_groups': len(data['personal_preferences'])}


def import_data(path, data):
    # Preserve the archive import marker written by older desktop versions.
    records = {key: value for key, value in data.items() if key != 'personal_preferences'}
    digest = hashlib.sha256(json.dumps(records, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    preferences = data['personal_preferences']
    path = Path(path).resolve()
    with closing(db.connect(path)) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS personal_data_imports(digest TEXT PRIMARY KEY, imported_at TEXT NOT NULL)')
        already_imported = conn.execute('SELECT 1 FROM personal_data_imports WHERE digest=?', (digest,)).fetchone()
        missing = set(preferences)
        if preferences:
            conn.execute('ATTACH DATABASE ? AS personal', (str(path.with_name('personal-preferences.sqlite3')),))
            conn.execute('CREATE TABLE IF NOT EXISTS personal.preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            missing.difference_update(row[0] for row in conn.execute('SELECT key FROM personal.preferences'))
        if already_imported and not missing:
            return {**summary(data), 'already_imported': True, 'added_preferences': 0}
        backup = path.parent / 'backups' / ('before-personal-import-' + uuid.uuid4().hex + '.sqlite3')
        backup.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(backup)) as target:
            conn.backup(target)
        if missing:
            preferences_backup = backup.with_stem(backup.stem + '-preferences')
            with closing(sqlite3.connect(preferences_backup)) as target:
                conn.backup(target, name='personal')
        counts = {'added_tags': 0, 'added_notes': 0, 'added_blacklist': 0, 'added_regions': 0, 'hierarchy_conflicts': 0}
        result = {**summary(data), 'backup': str(backup), 'already_imported': False, 'added_preferences': 0}
        now = db.now_iso()
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            if missing:
                result['added_preferences'] = conn.executemany(
                    'INSERT OR IGNORE INTO personal.preferences (key,value) VALUES (?,?)',
                    [(key, json.dumps(preferences[key], ensure_ascii=False)) for key in sorted(missing)]).rowcount
            if conn.execute('SELECT 1 FROM personal_data_imports WHERE digest=?', (digest,)).fetchone():
                return {**result, **counts}
            for row in data['stocks']:
                code = row['code']
                conn.execute('INSERT OR IGNORE INTO stocks VALUES (?,?,?,?)', (code, row['name'], db.market_for(code), now[:10]))
                if 'tags' in row:
                    current = db.get_stock_tags(conn, code)
                    existing = conn.execute('SELECT tags_json FROM stock_tag_overrides WHERE code=?', (code,)).fetchone()
                    local = json.loads(existing[0]) if existing and existing[0] is not None else []
                    combined = list({v.casefold(): v for v in row['tags']['values'] + local}.values())
                    hidden = list(current['excluded_tags'])
                    selected = {v.casefold() for v in combined}
                    hidden += [v for v in row['tags']['source'] if v.casefold() not in selected]
                    hidden = [v for v in dict.fromkeys(hidden) if v.casefold() not in selected]
                    counts['added_tags'] += len(selected - {v.casefold() for v in current['tags']})
                    conn.execute('INSERT INTO stock_tag_overrides VALUES (?,?,?,?) ON CONFLICT(code) DO UPDATE SET tags_json=excluded.tags_json,revision=excluded.revision,updated_at=excluded.updated_at',
                                 (code, json.dumps(combined, ensure_ascii=False), current['revision'] + 1, now))
                    conn.execute('INSERT INTO stock_tag_exclusions VALUES (?,?) ON CONFLICT(code) DO UPDATE SET tags_json=excluded.tags_json', (code, json.dumps(hidden, ensure_ascii=False)))
                if 'provinces' in row:
                    regions = row['provinces']
                    counts['added_regions'] += conn.execute(
                        'INSERT OR IGNORE INTO stock_region_overrides(code,province,extra_provinces_json) VALUES (?,?,?)',
                        (code, regions[0], json.dumps(regions[1:], ensure_ascii=False))).rowcount
                changed = False
                for note in row.get('notes', []):
                    exists = conn.execute("SELECT 1 FROM stock_note_entries e LEFT JOIN stock_note_options o ON o.entry_id=e.id WHERE e.code=? AND e.content=? AND e.occurred_at=? AND COALESCE(o.note_date,substr(e.occurred_at,1,10))=? AND COALESCE(o.deleted_at,'')=?",
                                          (code, note['content'], note['occurred_at'], note['note_date'], note['deleted_at'] or '')).fetchone()
                    if exists:
                        continue
                    inserted = conn.execute('INSERT INTO stock_note_entries(code,occurred_at,content,updated_at) VALUES (?,?,?,?)', (code, note['occurred_at'], note['content'], note['updated_at']))
                    conn.execute('INSERT INTO stock_note_options VALUES (?,?,?)', (inserted.lastrowid, note['note_date'], note['deleted_at']))
                    counts['added_notes'] += 1
                    changed = True
                if changed:
                    conn.execute('INSERT INTO stock_notes VALUES (?,?,1,?) ON CONFLICT(code) DO UPDATE SET content=excluded.content,revision=stock_notes.revision+1,updated_at=excluded.updated_at',
                                 (code, db.latest_stock_note_content(conn, code), now))
                if row.get('blacklisted'):
                    counts['added_blacklist'] += conn.execute('INSERT OR IGNORE INTO stock_blacklist VALUES (?,?)', (code, now)).rowcount
            existing_nodes = {r['tag_key']: r['parent_key'] for r in conn.execute('SELECT * FROM tag_nodes')}
            new_nodes = {n['name'].casefold(): n for n in data['hierarchy'] if n['name'].casefold() not in existing_nodes}
            parents = {**existing_nodes, **{k: n['parent'].casefold() or None for k, n in new_nodes.items()}}
            for key, node in new_nodes.items():
                seen, parent = {key}, parents[key]
                while parent:
                    if parent in seen:
                        raise ValueError('与本机标签合并后会形成循环，已取消导入；请先调整同名标签的父级。')
                    seen.add(parent)
                    parent = parents.get(parent)
                conn.execute('INSERT INTO tag_nodes VALUES (?,?,?)', (key, node['name'], node['parent'].casefold() or None))
            counts['hierarchy_conflicts'] = sum(n['name'].casefold() in existing_nodes and (existing_nodes[n['name'].casefold()] or '') != n['parent'].casefold() for n in data['hierarchy'])
            revision = db.tag_alias_revision(conn) + 1
            conn.execute("INSERT INTO settings VALUES ('tag_alias_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(revision),))
            conn.execute('INSERT INTO personal_data_imports VALUES (?,?)', (digest, now))
        return {**result, **counts}

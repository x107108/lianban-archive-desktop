from contextlib import closing
from pathlib import Path
import copy
import json
import sqlite3
import unittest
import uuid

import database as db
import local_preferences
import personal_data


def fixture():
    return {'format': 'lianban-personal-data', 'version': 1,
      'stocks': [{'code': '000001', 'name': '样本', 'tags': {'values': ['自选'], 'source': ['默认']},
        'notes': [{'content': '线上备注\n第二行', 'occurred_at': '2026-11-02T10:00:00.123Z', 'updated_at': '2026-11-02T11:00:00.000Z', 'note_date': ''}], 'blacklisted': True}],
      'hierarchy': [{'name': '研究', 'parent': ''}, {'name': '自选', 'parent': '研究'}],
      'preferences': {'limit-up-archive.shareholder-blocked-types.v1': '["基金"]'}}


class PersonalDataTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).parent / 'test-data' / ('migration-' + uuid.uuid4().hex) / 'archive.sqlite3'
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, '2026-11-02', [{'code': '000001', 'name': '样本', 'boards': 1}], 'synthetic')
            db.save_stock_tags(conn, '000001', ['本机标签'], 0)
            db.save_stock_note(conn, '000001', '本机备注', 0)

    def test_merge_keeps_local_data_history_dates_and_snapshot(self):
        result = personal_data.import_data(self.path, personal_data.validate(fixture()))
        self.assertEqual(result['added_notes'], 1)
        self.assertEqual(result['added_blacklist'], 1)
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(set(db.get_stock_tags(conn, '000001')['tags']), {'自选', '本机标签'})
            notes = db.get_stock_note(conn, '000001')['entries']
            self.assertEqual({n['content'] for n in notes}, {'本机备注', '线上备注\n第二行'})
            self.assertEqual(next(n['note_date'] for n in notes if n['content'].startswith('线上')), '')
            self.assertEqual(conn.execute("SELECT parent_key FROM tag_nodes WHERE tag_key='自选'").fetchone()[0], '研究')
            facts = conn.execute('SELECT COUNT(*) FROM events').fetchone()[0]
        backup = self.path.parent / 'backups' / Path(result['backup']).name
        with closing(sqlite3.connect(backup)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM stock_note_entries').fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM events').fetchone()[0], facts)

    def test_repeated_file_and_changed_export_do_not_duplicate_notes(self):
        clean = personal_data.validate(fixture())
        personal_data.import_data(self.path, clean)
        self.assertTrue(personal_data.import_data(self.path, clean)['already_imported'])
        changed = fixture()
        changed['stocks'][0]['tags']['values'].append('新标签')
        self.assertEqual(personal_data.import_data(self.path, personal_data.validate(changed))['added_notes'], 0)

    def test_multi_province_transfer_keeps_existing_manual_choices(self):
        data = fixture()
        data['stocks'][0]['provinces'] = ['广西壮族自治区', '浙江省']
        data['stocks'].append({'code': '000002', 'name': '第二只', 'provinces': ['重庆市']})
        with closing(db.connect(self.path)) as conn, conn:
            db.save_stock_region_overrides(conn, '000001', ['上海市'], None)
        result = personal_data.import_data(self.path, personal_data.validate(data))
        self.assertEqual((result['region_stocks'], result['added_regions']), (2, 1))
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(db.get_stock_tags(conn, '000001')['registered_provinces'], ['上海市'])
            self.assertEqual(db.get_stock_tags(conn, '000002')['registered_provinces'], ['重庆市'])
        self.assertTrue(personal_data.import_data(self.path, personal_data.validate(data))['already_imported'])
        for invalid in ([], ['北京市', '北京市'], ['北京市海淀区'], '天津市', [123]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                data['stocks'][0]['provinces'] = invalid
                personal_data.validate(data)

    def test_extended_file_uses_the_selected_folder_and_preserves_existing_values(self):
        data = fixture()
        stock = {'code': '000001', 'name': '样本'}
        data['personal_preferences'] = {
            'recent_stocks': [stock], 'recent_trend_targets': [], 'exclude_st': False,
            'relation_height': 950, 'shareholder_blocked_types': [['基金', False], ['QFII', True]],
        }
        clean = personal_data.validate(data)
        local_preferences.preferences(self.path, {'exclude_st': True})
        result = personal_data.import_data(self.path, clean)
        self.assertEqual(result['preference_groups'], 5)
        self.assertEqual(result['added_preferences'], 4)
        self.assertEqual(local_preferences.preferences(self.path), {**data['personal_preferences'], 'exclude_st': True})
        backup = Path(result['backup'])
        self.assertEqual(backup.parent, self.path.parent.resolve() / 'backups')
        with closing(sqlite3.connect(backup.with_stem(backup.stem + '-preferences'))) as snapshot:
            self.assertEqual(snapshot.execute('SELECT key,value FROM preferences').fetchall(), [('exclude_st', 'true')])
        self.assertTrue(personal_data.import_data(self.path, clean)['already_imported'])

    def test_existing_v1_archive_still_imports_missing_preferences(self):
        clean = personal_data.validate(fixture())
        personal_data.import_data(self.path, {**clean, 'personal_preferences': {}})
        result = personal_data.import_data(self.path, clean)
        self.assertEqual((result['added_notes'], result['added_preferences']), (0, 1))
        self.assertEqual(dict(local_preferences.preferences(self.path)['shareholder_blocked_types']),
                         {'基金': True, '其他': False, 'QFII': False})
        data = fixture()
        data['preferences']['limit-up-archive.shareholder-blocked-types.v1'] = '[["基金",false],["其他",true]]'
        self.assertEqual(personal_data.validate(data)['personal_preferences']['shareholder_blocked_types'],
                         [['基金', False], ['其他', True]])

    def test_failed_stock_merge_rolls_back_preferences_and_records_together(self):
        with closing(db.connect(self.path)) as conn:
            conn.execute("""CREATE TRIGGER fail_import BEFORE INSERT ON stock_blacklist
                            BEGIN SELECT RAISE(ABORT, 'synthetic write error'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            personal_data.import_data(self.path, personal_data.validate(fixture()))
        self.assertEqual(local_preferences.preferences(self.path), {})
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM personal_data_imports').fetchone()[0], 0)
            self.assertEqual(len(db.get_stock_note(conn, '000001')['entries']), 1)

    def test_corrupt_and_cyclic_payloads_rejected(self):
        for mutate in (lambda d: d.update(format='wrong'), lambda d: d['stocks'][0].update(code='../../'),
                       lambda d: d['hierarchy'][0].update(parent='自选'),
                       lambda d: d['stocks'][0]['notes'][0].update(note_date='2026-02-30'),
                       lambda d: d['stocks'][0]['notes'][0].update(content='bad\x00text'),
                       lambda d: d.update(personal_preferences={'unknown_key': 123}),
                       lambda d: d.update(personal_preferences={'exclude_st': '1'}),
                       lambda d: d['preferences'].update({'limit-up-archive.shareholder-blocked-types.v1': '[["基金",1]]'})):
            data = fixture()
            mutate(data)
            with self.assertRaises(ValueError): personal_data.validate(data)

    def test_deleted_history_unknown_stock_and_local_hierarchy_conflict(self):
        data = fixture()
        data['stocks'][0]['code'] = '999999'
        data['stocks'][0]['notes'][0]['deleted_at'] = '2026-11-02T12:00:00Z'
        with closing(db.connect(self.path)) as conn:
            with conn: conn.execute("INSERT INTO tag_nodes VALUES ('自选','自选',NULL)")
        result = personal_data.import_data(self.path, personal_data.validate(data))
        self.assertEqual(result['hierarchy_conflicts'], 1)
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(db.get_stock_note(conn, '999999')['entries'], [])
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM stock_note_entries WHERE code=?', ('999999',)).fetchone()[0], 1)


if __name__ == '__main__': unittest.main()

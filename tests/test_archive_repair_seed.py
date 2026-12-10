import json
from contextlib import closing
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

import archive_repair_seed as repair
import database as db


class ArchiveRepairSeedTests(TestCase):
    def setUp(self):
        self.path = Path(__file__).parent / "test-data" / f"archive-repair-{uuid4().hex}" / "archive.sqlite3"

    def test_old_install_seed_can_load_verified_day_offline(self):
        old = "2026-11-24"
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, old, [{"code": "000030", "name": "旧日记录", "boards": 1}], "synthetic")
            db.set_settings(conn, range_end=old, calendar_dates=[old])
        self.assertTrue(repair.apply(self.path))
        self.assertFalse(repair.apply(self.path))
        resource = json.loads(repair.RESOURCE.read_text(encoding="utf-8"))
        self.assertEqual(len(resource["rows"]), 60)
        self.assertTrue(all(set(row) == {"code", "name", "boards", "close", "pct_change"}
                            for row in resource["rows"]))
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(db.archive_dates(conn, db.get_settings(conn)), [old, repair.DAY])
            rows = conn.execute("SELECT code,name,boards,close,pct_change FROM events WHERE date=? ORDER BY code",
                                (repair.DAY,))
            self.assertEqual([dict(row) for row in rows], resource["rows"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events WHERE date=? AND limit_up_reason IS NOT NULL",
                                          (repair.DAY,)).fetchone()[0], 0)
            day = conn.execute("SELECT status,source,count,raw_path FROM days WHERE date=?", (repair.DAY,)).fetchone()
            self.assertEqual(tuple(day), ("ok", repair.CLS_SOURCE, 60, None))

    def test_failed_date_is_recovered_without_replacing_later_data_or_personal_records(self):
        later = "2026-12-11"
        code = "000030"
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, later, [{"code": code, "name": "已有新记录", "boards": 2}], "synthetic")
            db.save_day(conn, repair.DAY, [], "synthetic failure", status="failed")
            db.set_settings(conn, range_end=later, calendar_dates=[later], missing_dates=[repair.DAY],
                            auto_update_pending=["2026-12-09", repair.DAY])
            db.save_stock_tags(conn, code, ["保留标签"], 0)
            db.save_stock_note(conn, code, "保留备注", 0)
            db.save_blacklist(conn, code, "add")
        self.assertTrue(repair.apply(self.path))
        with closing(db.connect(self.path)) as conn:
            settings = db.get_settings(conn)
            self.assertEqual(settings["range_end"], later)
            self.assertEqual(settings["missing_dates"], [])
            self.assertEqual(settings["auto_update_pending"], ["2026-12-09"])
            self.assertEqual(db.get_stock_tags(conn, code)["tags"], ["保留标签"])
            self.assertEqual(conn.execute("SELECT content FROM stock_notes WHERE code=?", (code,)).fetchone()[0],
                             "保留备注")
            self.assertIsNotNone(conn.execute("SELECT 1 FROM stock_blacklist WHERE code=?", (code,)).fetchone())
            self.assertEqual(conn.execute("SELECT name FROM events WHERE date=?", (later,)).fetchone()[0], "已有新记录")

    def test_confirmed_date_remains_authoritative(self):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, repair.DAY, [{"code": "000030", "name": "已确认的记录", "boards": 2}], "earlier archive")
        self.assertFalse(repair.apply(self.path))
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT source FROM days WHERE date=?", (repair.DAY,)).fetchone()[0],
                             "earlier archive")
            self.assertEqual(conn.execute("SELECT name FROM events WHERE date=?", (repair.DAY,)).fetchone()[0],
                             "已确认的记录")

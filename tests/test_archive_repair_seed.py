import json
from contextlib import closing
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

import archive_repair_seed as repair
import database as db
import intraday
import intraday_timeline as timeline
import leader_auctions


class ArchiveRepairSeedTests(TestCase):
    def setUp(self):
        self.path = Path(__file__).parent / "test-data" / f"archive-repair-{uuid4().hex}" / "archive.sqlite3"

    def test_old_install_seed_can_load_verified_day_offline(self):
        old = "2026-10-27"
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
            meta = db.meta(conn)
            self.assertEqual(len(meta["dates"]), 38)
            self.assertEqual(meta["dates"][:2], [old, "2026-10-28"])
            self.assertEqual(meta["latest_date"], "2026-12-17")
            self.assertEqual(sum(day.startswith("2026-11") for day in meta["dates"]), 21)
            self.assertEqual(sum(day.startswith("2026-12") for day in meta["dates"]), 13)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events WHERE date>='2026-12-01'").fetchone()[0], 802)
            self.assertEqual(meta["coverage"]["records"], 2849)
            rows = conn.execute("SELECT code,name,boards,close,pct_change FROM events WHERE date=? ORDER BY code",
                                (repair.DAY,))
            self.assertEqual([dict(row) for row in rows], resource["rows"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events WHERE date=? AND limit_up_reason IS NOT NULL",
                                          (repair.DAY,)).fetchone()[0], 0)
            day = conn.execute("SELECT status,source,count,raw_path FROM days WHERE date=?", (repair.DAY,)).fetchone()
            self.assertEqual(tuple(day), ("ok", repair.CLS_SOURCE, 60, None))

    def test_failed_date_is_recovered_without_replacing_later_data_or_personal_records(self):
        later = "2026-12-18"
        code = "000030"
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, later, [{"code": code, "name": "已有新记录", "boards": 2}], "synthetic")
            db.save_day(conn, repair.DAY, [], "synthetic failure", status="failed")
            db.save_day(conn, "2026-12-09", [], "failed archive", status="failed")
            db.set_settings(conn, range_end=later, calendar_dates=[later], missing_dates=[repair.DAY, "2026-12-09"],
                            auto_update_pending=["2026-10-27", "2026-12-09", repair.DAY])
            db.save_stock_tags(conn, code, ["保留标签"], 0)
            db.save_stock_note(conn, code, "保留备注", 0)
            db.save_blacklist(conn, code, "add")
        self.assertTrue(repair.apply(self.path))
        with closing(db.connect(self.path)) as conn:
            settings = db.get_settings(conn)
            self.assertEqual(settings["range_end"], later)
            self.assertEqual(settings["missing_dates"], [])
            self.assertEqual(settings["auto_update_pending"], ["2026-10-27"])
            self.assertNotIn("auto_update_calendar_through", settings)
            self.assertEqual(conn.execute("SELECT count FROM days WHERE date='2026-12-09'").fetchone()[0], 55)
            self.assertEqual(db.get_stock_tags(conn, code)["tags"], ["保留标签"])
            self.assertEqual(conn.execute("SELECT content FROM stock_notes WHERE code=?", (code,)).fetchone()[0],
                             "保留备注")
            self.assertIsNotNone(conn.execute("SELECT 1 FROM stock_blacklist WHERE code=?", (code,)).fetchone())
            self.assertEqual(conn.execute("SELECT name FROM events WHERE date=?", (later,)).fetchone()[0], "已有新记录")

    def test_packaged_ranking_evidence_supplements_an_already_restored_archive(self):
        payload = json.loads(repair.RESOURCE.read_text(encoding="utf-8"))
        proof = json.loads(repair.LEADERS_RESOURCE.read_text(encoding="utf-8"))
        self.assertEqual((len(proof["clocks"]), len(proof["auctions"])), (59, 47))
        self.assertTrue(all(set(row) == {"close", "first_time", "last_time"} for row in proof["clocks"].values()))
        self.assertTrue(all(set(row) == {"price", "volume", "source"} for row in proof["auctions"].values()))
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, repair.DAY, payload["rows"], repair.CLS_SOURCE)
        self.assertTrue(repair.apply(self.path))
        rows = [dict(row) for row in payload["rows"] if not db.is_st_name(row["name"])
                and db.market_for(row["code"]) not in ("创业板", "科创板", "北交所")]
        leader = timeline.date_leaders(self.path, repair.DAY, rows, free_float={"stocks": {}, "exact_date": True})
        for group, morning, afternoon in (
                (leader, ["002148", "603166", "002642"], ["000030", "002570", "603027"]),
                (leader["consecutive"], ["603370", "603316", "603203"], ["601579"])):
            for name, codes in (("morning", morning), ("afternoon", afternoon)):
                self.assertEqual([row["code"] for row in group[name]["rows"]], codes)
                self.assertEqual(group[name]["missing"], 0)
        # A second launch fills only gaps, preserving an existing same-price
        # verified source clock and its confirmed auction record.
        code = "002148"
        path = intraday.store_path(self.path)
        with closing(intraday.connect(path)) as cache, cache:
            clocks = json.loads(cache.execute("SELECT stocks_json FROM seal_times WHERE date=?", (repair.DAY,)).fetchone()[0])
            clocks[code].update(first_time="09:30:01", clock_source="existing")
            clocks["603166"].update(first_time=None, last_time="09:45:00")
            clocks["002642"].update(first_time=None, last_time="09:30:00")
            cache.execute("UPDATE seal_times SET stocks_json=? WHERE date=?", (json.dumps(clocks), repair.DAY))
            cache.execute("UPDATE auctions SET points_json=?,source=? WHERE date=? AND code=?",
                          (json.dumps([{"time": "09:25", "price": 8.79, "volume": 100}]), "existing", repair.DAY, code))
        self.assertFalse(repair.apply(self.path))
        clocks = timeline.cached_seal_times(self.path, repair.DAY)["stocks"]
        self.assertEqual(clocks[code]["clock_source"], "existing")
        self.assertEqual(clocks["603166"]["last_time"], "09:45:00")
        self.assertEqual(clocks["002642"]["last_time"], proof["clocks"]["002642"]["last_time"])
        self.assertEqual(leader_auctions.cached_prices(self.path, repair.DAY)[code], 8.79)

    def test_confirmed_date_remains_authoritative(self):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, repair.DAY, [{"code": "000030", "name": "已确认的记录", "boards": 2}], "earlier archive")
            db.save_day(conn, "2026-12-15", [{"code": "000030", "name": "个人原有档案", "boards": 3}], "prior")
        self.assertTrue(repair.apply(self.path))
        self.assertFalse(repair.apply(self.path))
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(tuple(conn.execute("SELECT count,source FROM days WHERE date='2026-12-15'").fetchone()),
                             (1, "prior"))
            self.assertEqual(conn.execute("SELECT source FROM days WHERE date=?", (repair.DAY,)).fetchone()[0],
                             "earlier archive")
            self.assertEqual(conn.execute("SELECT name FROM events WHERE date=?", (repair.DAY,)).fetchone()[0],
                             "已确认的记录")

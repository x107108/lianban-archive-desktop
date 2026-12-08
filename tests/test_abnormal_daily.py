from contextlib import closing
from datetime import datetime
from pathlib import Path
import os
from tempfile import mkstemp
import unittest
from unittest.mock import patch

import abnormal
import abnormal_daily
import database as db


TODAY = "2026-12-01"
PRIOR = "2026-11-30"
NEXT = "2026-12-02"
EARLIER = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", PRIOR]
OLDER = "2026-11-23"
WATCH_ROW = {"code": "002771", "name": "真视通", "market": "SZ", "start": PRIOR, "end": NEXT, "url": None}


def report(day):
    return {"events": [{"code": "002771", "name": "真视通", "date": day, "reason": "10日100%",
                        "deviation_pct": 101.1, "start_date": "2026-11-18", "end_date": day,
                        "exchange": "SZSE", "source_url": "https://www.szse.cn/"}],
            "unavailable_sources": []}


class AbnormalDailyTests(unittest.TestCase):
    def setUp(self):
        handle, name = mkstemp(prefix="abnormal-daily-", suffix=".sqlite3")
        os.close(handle)
        self.path = Path(name)
        self.addCleanup(self.path.unlink, missing_ok=True)
        with closing(db.connect(self.path)) as conn:
            db.set_settings(conn, calendar_dates=[OLDER, *EARLIER], live_calendar_date=TODAY, live_is_trading_day=True)
            for day in (OLDER, *EARLIER):
                db.save_day(conn, day, [], "fixture")
        confirmed = patch.object(abnormal_daily.abnormal_events, "fetch_confirmed_report", side_effect=report)
        monitor = patch.object(abnormal_daily.abnormal_feed, "fetch_monitor", return_value=[WATCH_ROW])
        self.fetch_confirmed = confirmed.start()
        self.fetch_monitor = monitor.start()
        self.addCleanup(confirmed.stop)
        self.addCleanup(monitor.stop)

    def refresh(self, stamp):
        abnormal_daily.refresh(self.path, now=datetime.fromisoformat(stamp))

    def test_nothing_is_fetched_before_nine_beijing_time(self):
        for stamp in (f"{TODAY}T00:59:59+00:00", f"{NEXT}T08:59:59+08:00", "2026-12-05T08:59:59+08:00"):
            with self.subTest(stamp=stamp):
                self.refresh(stamp)
        self.fetch_confirmed.assert_not_called()
        self.fetch_monitor.assert_not_called()

    def test_collects_once_at_nine_with_five_previous_trading_day_reports(self):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, TODAY, [], "fixture")
        self.refresh(f"{TODAY}T01:00:00+00:00")
        self.assertEqual(self.fetch_confirmed.call_count, 5)
        self.fetch_monitor.assert_called_once_with()
        self.refresh(f"{TODAY}T19:00:00+08:00")
        self.assertCountEqual([call.args[0] for call in self.fetch_confirmed.call_args_list], EARLIER)
        self.fetch_monitor.assert_called_once_with()
        with closing(db.connect(self.path)) as conn:
            saved = conn.execute("SELECT date, kind FROM abnormal_daily_snapshots ORDER BY date, kind").fetchall()
        self.assertEqual([tuple(row) for row in saved], [(day, "confirmed") for day in EARLIER] + [(TODAY, "monitor")])

    def test_late_startup_on_weekend_captures_monitor_once_each_calendar_day(self):
        self.refresh("2026-12-05T11:45:00+08:00")
        self.fetch_monitor.assert_called_once_with()
        self.refresh("2026-12-05T19:00:00+08:00")
        self.refresh("2026-12-06T09:00:00+08:00")
        self.assertCountEqual([call.args[0] for call in self.fetch_confirmed.call_args_list], EARLIER)
        self.assertEqual(self.fetch_monitor.call_count, 2)
        with closing(db.connect(self.path)) as conn:
            dates = conn.execute("SELECT date FROM abnormal_daily_snapshots WHERE kind='monitor' ORDER BY date").fetchall()
        self.assertEqual([row[0] for row in dates], ["2026-12-05", "2026-12-06"])

    def test_page_refresh_reads_persisted_exchange_and_monitor_snapshots_only(self):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, TODAY, [], "fixture")
        with patch.object(abnormal, "_candidates", return_value=[]), \
             patch.object(db, "now_iso", return_value=f"{TODAY}T08:55:00+08:00") as clock:
            before = abnormal.overview(self.path, TODAY, refresh=True)
            self.assertTrue(before["disclosure_pending"])
            self.assertEqual(before["confirmed_dates"], list(reversed(EARLIER)))
            self.assertEqual(before["confirmed"], [])
            self.assertEqual(before["monitor"]["rows"], [])
            self.assertTrue(before["monitor"]["pending"])
            self.fetch_confirmed.assert_not_called()
            self.fetch_monitor.assert_not_called()

            clock.return_value = f"{TODAY}T09:05:00+08:00"
            self.refresh(f"{TODAY}T09:05:00+08:00")
            calls = self.fetch_confirmed.call_count, self.fetch_monitor.call_count
            for manual in (False, True, True):
                saved = abnormal.overview(self.path, TODAY, refresh=manual)
                self.assertFalse(saved["disclosure_pending"])
                self.assertEqual(saved["confirmed_dates"], list(reversed(EARLIER)))
                self.assertIn(report(PRIOR)["events"][0], saved["confirmed"])
                self.assertNotIn(TODAY, {row["date"] for row in saved["confirmed"]})
                self.assertEqual(saved["monitor"]["snapshot_date"], TODAY)
                self.assertEqual(saved["monitor"]["rows"], [WATCH_ROW])
                self.assertFalse(saved["monitor"]["pending"])
            self.assertEqual((self.fetch_confirmed.call_count, self.fetch_monitor.call_count), calls)

    def test_monitor_uses_latest_saved_snapshot_on_or_before_the_selected_date(self):
        empty_date, past_date = EARLIER[-3:-1]
        past_row = {**WATCH_ROW, "code": "600123", "name": "历史样本", "market": "SH",
                    "start": empty_date, "end": past_date}
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, TODAY, [], "fixture")
        self.fetch_monitor.side_effect = [[], [past_row], [WATCH_ROW]]
        with patch.object(abnormal, "_candidates", return_value=[]), patch.object(db, "now_iso") as clock:
            for date in (empty_date, past_date, TODAY):
                clock.return_value = f"{date}T09:05:00+08:00"
                self.refresh(clock.return_value)

            cases = (
                (TODAY, TODAY, [WATCH_ROW]),
                (PRIOR, past_date, [past_row]),
                (past_date, past_date, [past_row]),
                (empty_date, empty_date, []),
                (OLDER, None, []),
            )
            for selected, snapshot_date, rows in cases:
                with self.subTest(selected=selected):
                    data = abnormal.overview(self.path, selected, refresh=True)
                    watch = data["monitor"]
                    self.assertEqual(watch["query_date"], selected)
                    self.assertEqual(watch["snapshot_date"], snapshot_date)
                    self.assertEqual(watch["rows"], rows)
                    self.assertEqual(watch["historical_missing"], snapshot_date is None)
                    self.assertFalse(watch["pending"])
                    self.assertFalse(watch["unavailable"])
                    monitored = {row["code"] for row in data["candidates"] if row["monitored"]}
                    self.assertEqual(monitored, {WATCH_ROW["code"]} if selected == TODAY else
                                     {past_row["code"]} if selected == past_date else set())
                    periods = {row["code"]: row["monitor_period"] for row in data["candidates"] if row["monitor_period"]}
                    self.assertEqual(periods, {row["code"]: {"start": row["start"], "end": row["end"]}
                                               for row in rows if row["code"] in monitored})
        self.assertEqual(self.fetch_monitor.call_count, 3)

    def test_new_session_failure_preserves_last_successful_monitor_snapshot(self):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, TODAY, [], "fixture")
            db.save_day(conn, NEXT, [], "fixture")
        self.fetch_monitor.side_effect = [[WATCH_ROW], OSError("monitor source unavailable")]
        self.refresh(f"{TODAY}T09:05:00+08:00")
        self.refresh(f"{NEXT}T09:05:00+08:00")
        self.refresh(f"{NEXT}T10:00:00+08:00")
        self.assertEqual(self.fetch_monitor.call_count, 2)
        self.assertCountEqual([call.args[0] for call in self.fetch_confirmed.call_args_list], [*EARLIER, TODAY])
        with patch.object(abnormal, "_candidates", return_value=[]), \
             patch.object(db, "now_iso", return_value=f"{NEXT}T10:05:00+08:00"):
            saved = abnormal.overview(self.path, NEXT, refresh=True)
            historic = abnormal.overview(self.path, TODAY, refresh=True)
        self.assertEqual(saved["monitor"]["snapshot_date"], TODAY)
        self.assertEqual(saved["monitor"]["rows"], [WATCH_ROW])
        self.assertFalse(saved["monitor"]["pending"])
        self.assertTrue(saved["monitor"]["unavailable"])
        self.assertFalse(historic["monitor"]["unavailable"])
        self.assertEqual(self.fetch_monitor.call_count, 2)

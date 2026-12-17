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
        confirmed = patch.object(abnormal_daily.abnormal_events, "fetch_confirmed_report", side_effect=lambda day, **options: report(day))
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

    def test_partial_report_retries_only_missing_sources_after_recent_window_rolls(self):
        day = EARLIER[0]
        main, star, shenzhen = abnormal_daily.abnormal_events.CONFIRMED_SOURCES
        previous = report(day)["events"][0]
        recovered = {**previous, "code": "600123", "name": "测试样本", "exchange": "SSE"}

        def fetch(date, *, sources):
            if date != day:
                return report(date)
            if shenzhen in sources:
                return {"events": [previous], "unavailable_sources": [main, star]}
            if main in sources:
                return {"events": [recovered], "unavailable_sources": [star]}
            return {"events": [], "unavailable_sources": []}

        self.fetch_confirmed.side_effect = fetch
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, TODAY, [], "fixture")
        self.refresh(f"{TODAY}T09:00:00+08:00")
        self.refresh(f"{TODAY}T09:10:00+08:00")
        def requested():
            return [call.kwargs["sources"] for call in self.fetch_confirmed.call_args_list if call.args == (day,)]

        self.assertEqual(requested(), [[main, star, shenzhen]])

        self.refresh(f"{NEXT}T00:05:00+08:00")
        self.assertEqual(self.fetch_monitor.call_count, 1, "only previous disclosure attempts continue before 09:00")
        self.assertNotIn(TODAY, [call.args[0] for call in self.fetch_confirmed.call_args_list])
        with closing(db.connect(self.path)) as conn:
            self.assertNotIn(day, abnormal_daily.recent_sessions(conn, NEXT))
            partial = abnormal_daily.snapshots(conn, [day], NEXT, query_date=day)
        self.assertEqual(partial["confirmed"], [previous, recovered])
        self.assertEqual(partial["unavailable_sources"], [star])
        self.assertEqual(requested(), [[main, star, shenzhen], [main, star]])

        self.refresh(f"{NEXT}T00:20:00+08:00")
        self.refresh(f"{NEXT}T10:00:00+08:00")
        with closing(db.connect(self.path)) as conn:
            saved = abnormal_daily.snapshots(conn, [day], NEXT, query_date=day)
        self.assertEqual(saved["confirmed"], [previous, recovered])
        self.assertEqual(saved["unavailable_sources"], [])
        self.assertEqual(requested(), [[main, star, shenzhen], [main, star], [star]])
        self.assertEqual(self.fetch_monitor.call_count, 2)

    def test_interrupted_disclosures_stay_pending_and_recover_in_bounded_batches(self):
        dates = [f"2026-11-{day:02d}" for day in (5, 6, 9, 10, 11, 12, 13, 16)]
        with closing(db.connect(self.path)) as conn, conn:
            conn.executemany("INSERT INTO abnormal_daily_snapshots(date,kind) VALUES (?,'confirmed')", [(day,) for day in dates])
        self.refresh(f"{TODAY}T09:00:00+08:00")
        self.assertCountEqual([call.args[0] for call in self.fetch_confirmed.call_args_list], EARLIER)

        self.fetch_confirmed.side_effect = OSError("disclosures unavailable")
        self.fetch_confirmed.reset_mock()
        self.refresh(f"{TODAY}T09:05:00+08:00")
        attempted = [call.args[0] for call in self.fetch_confirmed.call_args_list]
        self.assertEqual(attempted, list(reversed(dates))[:5])
        with closing(db.connect(self.path)) as conn:
            failed = abnormal_daily.snapshots(conn, attempted, TODAY, query_date=attempted[0])
        self.assertEqual(failed["disclosure_missing_dates"], attempted)
        self.assertEqual(failed["confirmed"], [])

        self.fetch_confirmed.side_effect = lambda day, **options: report(day)
        self.fetch_confirmed.reset_mock()
        self.refresh(f"{TODAY}T09:10:00+08:00")
        self.assertCountEqual([call.args[0] for call in self.fetch_confirmed.call_args_list], set(dates) - set(attempted))
        self.fetch_confirmed.reset_mock()
        self.refresh(f"{TODAY}T09:20:00+08:00")
        self.assertCountEqual([call.args[0] for call in self.fetch_confirmed.call_args_list], attempted)
        with closing(db.connect(self.path)) as conn:
            saved = abnormal_daily.snapshots(conn, dates, TODAY, query_date=dates[-1])
        self.assertEqual(saved["disclosure_missing_dates"], [])
        self.assertCountEqual(saved["confirmed"], [report(day)["events"][0] for day in dates])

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
        recovered_row = {**WATCH_ROW, "name": "恢复后的名单"}
        self.fetch_monitor.side_effect = [[WATCH_ROW], OSError("monitor source unavailable"), [recovered_row]]
        self.refresh(f"{TODAY}T09:05:00+08:00")
        self.refresh(f"{NEXT}T09:05:00+08:00")
        self.refresh(f"{NEXT}T09:15:00+08:00")
        self.assertEqual(self.fetch_monitor.call_count, 2)
        self.assertCountEqual([call.args[0] for call in self.fetch_confirmed.call_args_list], [*EARLIER, TODAY])
        with patch.object(abnormal, "_candidates", return_value=[]), \
             patch.object(db, "now_iso", return_value=f"{NEXT}T09:15:00+08:00"):
            saved = abnormal.overview(self.path, NEXT, refresh=True)
            historic = abnormal.overview(self.path, TODAY, refresh=True)
        self.assertEqual(saved["monitor"]["snapshot_date"], TODAY)
        self.assertEqual(saved["monitor"]["rows"], [WATCH_ROW])
        self.assertFalse(saved["monitor"]["pending"])
        self.assertTrue(saved["monitor"]["unavailable"])
        self.assertFalse(historic["monitor"]["unavailable"])
        self.refresh(f"{NEXT}T09:20:00+08:00")
        self.refresh(f"{NEXT}T10:00:00+08:00")
        self.assertEqual(self.fetch_monitor.call_count, 3)
        with closing(db.connect(self.path)) as conn:
            latest = abnormal_daily.snapshots(conn, [], NEXT, query_date=NEXT)["monitor"]
            historic = abnormal_daily.snapshots(conn, [], NEXT, query_date=TODAY)["monitor"]
        self.assertEqual(latest["rows"], [recovered_row])
        self.assertEqual(latest["snapshot_date"], NEXT)
        self.assertFalse(latest["unavailable"])
        self.assertEqual(historic["rows"], [WATCH_ROW])


class AbnormalDisclosureFeedTests(unittest.TestCase):
    def test_exchange_subset_skips_successful_feeds(self):
        events = abnormal_daily.abnormal_events
        with patch.object(events, "_sse", return_value=[]) as shanghai, patch.object(events, "_szse") as shenzhen:
            result = events.fetch_confirmed_report(PRIOR, sources=["上交所科创板"])
        shanghai.assert_called_once_with(PRIOR, star=True)
        shenzhen.assert_not_called()
        self.assertEqual(result, {"events": [], "unavailable_sources": []})

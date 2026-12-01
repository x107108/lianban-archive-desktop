"""Regression coverage for TDX closing seals and the local-only badge."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4
import unittest

import app
import database as db
import seal_monitor as monitor
from intraday_timeline import clock_seconds


def observe(session, clock, quantity=100, *, symbol="sh600001", price=11, received=None):
    second = clock_seconds(clock)
    take = SimpleNamespace(
        full_code=symbol, update_time_raw=int(clock.replace(":", "")),
        last_price=price, open_price=price,
        buy_levels=[SimpleNamespace(price=price, volume=quantity)],
        sell_levels=[] if quantity else [SimpleNamespace(price=price, volume=50)],
    )
    session.observe(take, received if received is not None else second)


class HorizontalSealTests(unittest.TestCase):
    def test_diagnostics_distinguish_first_watch_from_gap_restart(self):
        session = monitor.Session()
        late = "sh600001"
        interrupted = "sh600002"
        session.add_candidates([interrupted], clock_seconds("14:55:00"), "live_pool")
        session.add_candidates([late, interrupted], clock_seconds("14:56:30"), "tdx_discovery")
        observe(session, "14:55:05", symbol=interrupted)
        observe(session, "14:56:35", symbol=late)
        observe(session, "14:56:35", symbol=interrupted)
        for symbol in (late, interrupted):
            observe(session, "14:56:50", symbol=symbol)
            observe(session, "15:00:00", symbol=symbol)
        snapshot = session.diagnostic_snapshot()
        self.assertEqual(snapshot[late]["first_watch_at"], clock_seconds("14:56:30"))
        self.assertEqual(snapshot[late]["first_quote_at"], clock_seconds("14:56:35"))
        self.assertEqual(snapshot[late]["final_run_reason"], "first_quote")
        self.assertEqual(snapshot[late]["gap_count"], 0)
        self.assertEqual(snapshot[interrupted]["first_watch_source"], "live_pool")
        self.assertEqual(snapshot[interrupted]["final_run_reason"], "sampling_gap")
        self.assertEqual(snapshot[interrupted]["gap_count"], 1)
        self.assertEqual(snapshot[interrupted]["last_gap"]["market_seconds"], 90)
        self.assertEqual(snapshot[interrupted]["final_run_start_at"], clock_seconds("14:56:35"))
        self.assertEqual(set(session.closing_results()), {"600001", "600002"})

    def test_diagnostics_log_graceful_stop_and_close_without_counting_lunch(self):
        session = monitor.Session()
        symbol = "sh600001"
        session.add_candidates([symbol, "sh600002"], clock_seconds("11:29:55"), "live_pool")
        observe(session, "11:29:59")
        observe(session, "13:00:05")
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "archive.sqlite3"
            day = "2026-11-30"
            monitor.write_diagnostics(archive, day, session, "session_stopped")
            monitor.write_diagnostics(archive, day, session, "session_end")
            log = archive.with_name(f"seal-sampling-{day}.log")
            entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([entry["reason"] for entry in entries], ["session_stopped", "session_end"])
        self.assertEqual(entries[0]["stocks"][symbol]["gap_count"], 0)
        self.assertIsNone(entries[0]["stocks"]["sh600002"]["last_quote_at"])

    def test_reseal_uses_last_run_and_preserves_ten_percent_boundary(self):
        session = monitor.Session()
        observe(session, "14:56:10", 500)
        observe(session, "14:56:20", 0)
        observe(session, "14:56:30", 95)
        observe(session, "14:56:45", 100)
        observe(session, "14:56:55", 105)
        observe(session, "14:59:50", 900)  # Indicative close-auction book.
        observe(session, "15:00:00", 100)
        final = session.closing_results()["600001"]
        self.assertEqual(final["start"], clock_seconds("14:56:30"))
        self.assertEqual(final["variation_pct"], 10)
        rows = [{"code": "600001", "close": 11}, {"code": "600001", "close": 11, "last_time": "14:56:10"}]
        monitor.attach_results(rows, {"600001": final})
        self.assertIn("horizontal_seal", rows[0])
        self.assertNotIn("horizontal_seal", rows[1])

    def test_no_result_for_open_board_wide_range_missing_close_or_unobserved_gap(self):
        for label, snapshots in {
            "break": [("14:56:35", 0), ("14:56:45", 100), ("14:56:55", 100), ("15:00:00", 0)],
            "variation": [("14:56:35", 0), ("14:56:45", 89), ("14:56:55", 100), ("15:00:00", 100)],
            "missing close": [("14:56:35", 0), ("14:56:45", 100), ("14:56:56", 100)],
            "gap": [("14:56:12", 0), ("14:56:16", 100), ("15:00:00", 100)],
        }.items():
            with self.subTest(label=label):
                session = monitor.Session()
                for clock, quantity in snapshots:
                    observe(session, clock, quantity)
                self.assertEqual(session.closing_results(), {})

    def test_missing_start_has_no_badge_unless_archive_time_confirms_it(self):
        session = monitor.Session()
        observe(session, "14:56:50")
        observe(session, "15:00:00")
        results = session.closing_results()
        rows = [
            {"code": "600001", "close": 11},
            {"code": "600001", "close": 11, "last_time": "14:56:48"},
            {"code": "600001", "close": 11, "last_time": "14:56:30"},
            {"code": "600001", "close": 11, "last_time": "14:56:29"},
            {"code": "600001", "close": 11, "last_time": "14:56:51"},
            {"code": "600001", "close": 10.99, "last_time": "14:56:48"},
        ]
        monitor.attach_results(rows, results)
        self.assertEqual(["horizontal_seal" in row for row in rows], [False, True, True, False, False, False])
        self.assertEqual(rows[2]["horizontal_seal"]["start"], "14:56:50")

    def test_actual_opening_match_and_midday_are_separate_from_missing_data(self):
        session = monitor.Session()
        observe(session, "09:25:03")
        observe(session, "09:30:02")
        self.assertTrue(session.runs["sh600001"].observed_start)
        self.assertEqual(len(session.runs["sh600001"].volumes), 2)
        session = monitor.Session()
        observe(session, "11:29:55", 0)
        observe(session, "11:29:59")
        observe(session, "13:00:05")
        self.assertEqual(len(session.runs["sh600001"].volumes), 2)
        observe(session, "13:00:06", 0, received=clock_seconds("13:00:31"))
        self.assertEqual(len(session.runs["sh600001"].volumes), 2)

    def test_close_confirmation_prunes_non_winners_and_local_route_adds_badge(self):
        root = Path(__file__).parent / "test-data" / ("seals-" + uuid4().hex)
        root.mkdir(parents=True)
        path = root / "archive.sqlite3"
        day = "2026-11-27"
        route = "/api/date?date=" + day
        self.assertIsNone(monitor.read_results(path, day))
        row = {"date": day, "code": "600001", "name": "测试股份", "boards": 1,
               "market": "沪市主板", "close": 11, "pct_change": 10, "last_time": "13:00:00"}
        late_tail = {**row, "code": "605033", "name": "美邦股份", "close": 16.89,
                     "last_time": "10:54:37"}
        with closing(db.connect(path)) as archive:
            db.set_settings(archive, range_start=day, range_end=day)
            db.save_day(archive, day, [row, {**row, "code": "600003", "close": 12}, late_tail], "test")
        old_etag = app.query_etag(path, route)
        record = {"price": 1100, "start": 46800, "observed_start": True, "variation_pct": 5}
        records = {code: record for code in ("600001", "600002", "600003")}
        records["605033"] = {"price": 1689, "start": clock_seconds("14:55:59"),
                             "observed_start": False, "variation_pct": 7.16}
        with closing(monitor.connect(path)) as conn, conn:
            conn.execute("INSERT INTO seal_days (date, records) VALUES (?, ?)", (day, json.dumps(records)))
        self.assertNotEqual(app.query_etag(path, route), old_etag)
        monitor.prune_confirmed(path)
        self.assertEqual(set(monitor.read_results(path, day)), {"600001", "605033"})
        local = app.read_api(SimpleNamespace(db_path=path), route)["rows"]
        public = app.read_api(SimpleNamespace(db_path=path, read_only=True), route)["rows"]
        self.assertEqual([row["code"] for row in local if "horizontal_seal" in row], ["600001"])
        self.assertTrue(all("horizontal_seal" not in row for row in public))

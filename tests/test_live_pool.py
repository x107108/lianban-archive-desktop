"""Provisional/closing isolation, minute scheduling, failures and cache progression."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import unittest

import app
import database as db
import intraday
import intraday_sources
import intraday_timeline
import leader_auctions
import leader_refresh
import live_pool
import provider


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        moment = cls.fromisoformat("2026-10-27T10:00:00+08:00")
        return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)


class LivePoolTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent / "test-data" / ("live-pool-" + uuid4().hex)
        self.root.mkdir(parents=True)
        self.path = self.root / "archive.sqlite3"
        self.now = Clock.now(db.TZ)
        self.day = self.now.date().isoformat()
        self.previous = "2026-10-26"
        self.clock = patch.object(live_pool, "datetime", Clock)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.minute_clock = patch.object(intraday, "datetime", Clock)
        self.minute_clock.start()
        self.addCleanup(self.minute_clock.stop)
        self.row = {"date": self.day, "code": "600001", "name": "测试股份", "boards": 2,
                    "market": "沪市主板", "close": 11, "pct_change": 10,
                    "first_time": "09:40:00", "last_time": "09:40:00", "source": provider.CLS_SOURCE}
        with closing(db.connect(self.path)) as conn:
            db.set_settings(conn, range_start=self.previous, range_end=self.previous, calendar_dates=[self.previous])
            db.save_day(conn, self.previous, [{**self.row, "date": self.previous, "boards": 1}], provider.SOURCE)

    def result(self, rows=None):
        return provider.DayResult(self.day, [self.row] if rows is None else rows, "ok", "synthetic", "test.json", provider.CLS_SOURCE)

    def save(self, rows=None):
        with closing(db.connect(self.path)) as conn:
            return live_pool.save_snapshot(conn, self.result(rows), now=self.now)

    def test_morning_worker_fills_live_clocks_then_matches_and_recovers_closing_changes(self):
        self.save([{**self.row, "first_time": None, "last_time": None}])

        def fetch_match(day, symbols):
            tick = SimpleNamespace(is_opening_match=True, trade_datetime=datetime.fromisoformat(day + "T09:25:00"),
                                   price=10.50, volume=8)
            return {symbol: (tick, leader_auctions.SOURCE) for symbol in symbols}

        def supplement(path, day, *, force):
            self.assertEqual((path, day, force), (self.path, self.day, True))
            with closing(intraday.connect(intraday.store_path(path))) as conn, conn:
                conn.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)",
                             (day, json.dumps({"600001": self.row}), "分秒测试", db.now_iso(), ""))

        first_scan = leader_refresh.Refresher(self.path)
        with patch.object(leader_refresh, "datetime", Clock), \
                patch.object(intraday_timeline, "collect_seal_times", side_effect=supplement) as clocks, \
                patch.object(leader_auctions, "_fetch", side_effect=fetch_match) as fetch:
            # Run the actual worker for one pass, including the previous close.
            with patch.object(first_scan._stopping, "wait", side_effect=lambda timeout: first_scan.stop()):
                first_scan.start()
                first_scan.join(timeout=5)
                self.assertFalse(first_scan.is_alive())
            self.assertEqual(leader_auctions.cached_prices(self.path, self.day), {"600001": 10.50})
            self.assertEqual(leader_auctions.cached_prices(self.path, self.previous), {"600001": 10.50})
            self.assertEqual(clocks.call_count, 1)
            self.assertEqual(fetch.call_count, 2)

            # A second instance must resume using cached evidence. A later confirmed
            # pool may include a new stock even if its session date is unchanged.
            restarted = leader_refresh.Refresher(self.path)
            restarted.refresh()
            self.assertEqual(fetch.call_count, 2)
            with closing(db.connect(self.path)) as conn:
                db.save_day(conn, self.day, [self.row, {**self.row, "code": "600002", "first_time": "09:30:09"}],
                            self.row["source"])
            restarted.refresh()
            restarted.refresh()
            self.assertEqual(fetch.call_count, 3)
            self.assertEqual(list(fetch.call_args.args[1]), ["sh600002"])
            self.assertEqual(clocks.call_count, 1)

    def test_background_auction_failure_retries_without_refetching_known_clocks(self):
        worker = leader_refresh.Refresher(self.path)
        with patch.object(leader_refresh, "datetime", Clock), \
                patch.object(intraday_timeline, "collect_seal_times") as clocks, \
                patch.object(leader_auctions, "_fetch", return_value={}) as fetch, \
                patch.object(leader_auctions, "_public_matches", return_value=[]), \
                patch.object(leader_auctions, "monotonic", return_value=0) as auction_time, \
                patch.object(leader_refresh, "monotonic", return_value=0) as worker_time:
            worker.refresh()
            worker_time.return_value = auction_time.return_value = 60
            worker.refresh()
            self.assertEqual(fetch.call_count, 1)
            worker_time.return_value = auction_time.return_value = 301
            worker.refresh()
            self.assertEqual(fetch.call_count, 2)
            clocks.assert_not_called()

    def test_leader_worker_resumes_older_unfinished_and_backfilled_dates_after_restart(self):
        seeded = "2026-10-20"
        excluded = "2026-10-19"
        repaired = "2026-10-18"
        later = ("2026-10-28", "2026-10-29", "2026-10-30")
        current = self.now
        with patch.object(db, "now_iso", return_value="2026-10-20T15:30:00+08:00"):
            with closing(db.connect(self.path)) as conn:
                for day in (seeded, excluded):
                    db.save_day(conn, day, [{**self.row, "date": day}], provider.SOURCE)
                with conn:
                    conn.execute("UPDATE days SET fetched_at=? WHERE date=?",
                                 ("2026-10-26T15:30:00+08:00", self.previous))

        def simulate_collection(path, day, *, supplement_times):
            self.assertTrue(supplement_times)
            return [], int(day == self.previous and current == self.now)

        with patch.object(leader_refresh, "datetime", SimpleNamespace(now=lambda tz: current)), \
                patch.object(db, "now_iso", side_effect=lambda: current.isoformat(timespec="seconds")), \
                patch.object(intraday_timeline, "leader_auction_candidates", side_effect=simulate_collection) as attempt:
            worker = leader_refresh.Refresher(self.path)
            worker.refresh()
            self.assertEqual([call.args[1] for call in attempt.call_args_list], [self.previous, seeded])
            # Archive catch-up can add newer trading dates or an older missing day.
            current = datetime.fromisoformat("2026-10-30T16:00:00+08:00")
            with closing(db.connect(self.path)) as conn:
                for day in (*later, repaired):
                    db.save_day(conn, day, [{**self.row, "date": day}], provider.SOURCE)

            attempt.reset_mock()
            resumed = leader_refresh.Refresher(self.path)
            resumed.refresh()
            self.assertEqual([call.args[1] for call in attempt.call_args_list], list(reversed(later)))
            resumed.refresh()
            retried = [call.args[1] for call in attempt.call_args_list[3:]]
            self.assertEqual(retried, [self.previous, seeded, repaired])
            resumed.refresh()
            self.assertEqual(attempt.call_count, 6)

    def test_post_close_gaps_remain_scheduled_across_service_restart_and_new_sessions(self):
        older = "2026-10-23"
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, older, [{**self.row, "date": older}], provider.SOURCE)
            db.set_settings(conn, calendar_dates=[older, self.previous, self.day])
        worker = leader_refresh.Refresher(self.path)
        with patch.object(worker, "collect_closing_day", side_effect=lambda day, confirmed: day != older) as collect, \
                patch.object(leader_refresh, "monotonic", return_value=0) as timer:
            worker.refresh_closing(self.previous)
            self.assertEqual([call.args for call in collect.call_args_list], [(self.previous, True), (older, True)])
            timer.return_value = 299
            worker.refresh_closing(self.previous)
            self.assertEqual(collect.call_count, 2)

        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, self.day, [self.row], provider.SOURCE)
        restarted = leader_refresh.Refresher(self.path)
        with patch.object(restarted, "collect_closing_day", return_value=True) as collect:
            restarted.refresh_closing(self.day)
            self.assertEqual([call.args for call in collect.call_args_list], [(self.day, True), (older, True)])
            restarted.refresh_closing(self.day)
            self.assertEqual(collect.call_count, 2)

    def test_post_close_retry_retains_completed_sources_and_continues_after_one_fails(self):
        worker = leader_refresh.Refresher(self.path)
        with patch.object(leader_refresh.limit_down, "snapshot", return_value={"status": "ok"}) as down, \
                patch.object(intraday, "broken_pool_view", return_value={"fetched_at": None}) as broken, \
                patch.object(leader_refresh.intraday_sources, "fetch_broken_pool", side_effect=ValueError("not ready")) as fetch, \
                patch.object(intraday_timeline, "leader_auction_candidates", return_value=([], 0)), \
                patch.object(leader_refresh, "closing_market_values", return_value=True) as values, \
                patch.object(leader_refresh.closing_speed, "cached", return_value={"scope": "all_a_shares", "status": "ok"}), \
                self.assertLogs(level="WARNING"):
            self.assertFalse(worker.collect_closing_day(self.previous, True))
            fetch.assert_called_once_with(self.path, self.previous)
            values.assert_called_once_with(self.path, self.previous, None)
            broken.return_value = {"fetched_at": self.previous + "T15:35:00+08:00"}
            self.assertTrue(worker.collect_closing_day(self.previous, True))
            self.assertEqual(fetch.call_count, 1)
            self.assertFalse(worker.collect_closing_day(self.previous, False))
            self.assertEqual(down.call_count, 3)

    def test_post_close_clock_collection_can_fill_missing_last_seal_from_dated_fallback(self):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, self.previous, [{**self.row, "date": self.previous, "last_time": None}], provider.SOURCE)
        fallback = provider.DayResult(self.previous, [{**self.row, "date": self.previous}], "ok", "", "", provider.EASTMONEY_SEAL_SOURCE)
        with patch.object(provider, "_historical_day", side_effect=provider.ProviderError("unavailable")), \
                patch.object(provider, "fetch_eastmoney_seal_times", return_value=fallback) as eastmoney:
            self.assertEqual(intraday_timeline.leader_auction_candidates(self.path, self.previous, supplement_times=True, after_close=True),
                             (["600001"], 0))
        eastmoney.assert_called_once()

    def test_search_date_opens_for_news_at_0900_without_confirming_a_session(self):
        before = Clock.fromisoformat(self.day + "T00:59:42+00:00")
        opening = Clock.fromisoformat(self.day + "T01:00:00+00:00")
        with closing(db.connect(self.path)) as conn:
            early = live_pool.metadata(conn, now=before)
            self.assertNotIn("news_date", early)
            self.assertAlmostEqual(early["news_opens_in_ms"], 18000, delta=1)
            weekend = Clock.fromisoformat("2026-10-31T09:00:00+08:00")
            self.assertNotIn("news_date", live_pool.metadata(conn, now=weekend))
        with patch.object(Clock, "now", return_value=opening):
            meta = app.read_api(SimpleNamespace(db_path=self.path), "/api/meta")
            self.assertEqual(meta["live"]["news_date"], self.day)
            self.assertEqual(meta["live"]["dates"], [])
            self.assertIsNone(meta["live"]["date"])
            self.assertFalse(meta["live"]["polling"])
            self.assertNotIn(self.day, meta["minute_dates"])
            self.assertEqual(meta["dates"], [self.previous])
            self.assertEqual(meta["latest_date"], self.previous)
        with patch.object(provider, "trading_dates") as calendar, patch.object(provider, "fetch_live_day") as fetch:
            live_pool.refresh(self.path, now=opening)
            calendar.assert_not_called()
            fetch.assert_not_called()
        self.save()
        with closing(db.connect(self.path)) as conn:
            self.assertNotIn("news_date", live_pool.metadata(conn))

    def test_snapshot_replaces_opened_stocks_without_entering_history_or_changing_edits(self):
        with closing(db.connect(self.path)) as conn:
            before = db.meta(conn)
            db.save_stock_tags(conn, "600001", ["自定义"], 0)
            db.save_stock_note(conn, "600001", "保留备注", 0)
            history = db.stock_view(conn, "600001", self.previous, self.previous)
        self.save()
        self.save([{**self.row, "code": "600002", "boards": 1}])
        with closing(db.connect(self.path)) as conn:
            after = db.meta(conn)
            pool = live_pool.snapshot(conn, self.day)
            self.assertEqual([r["code"] for r in pool["records"]], ["600002"])
            self.assertEqual((after["coverage"], after["latest_date"], after["archive_updated_at"]),
                             (before["coverage"], before["latest_date"], before["archive_updated_at"]))
            self.assertEqual(db.stock_view(conn, "600001", self.previous, self.previous)["relationships"], history["relationships"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events WHERE date=?", (self.day,)).fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM days WHERE date=?", (self.day,)).fetchone()[0], 0)
            self.assertIn("自定义", db.get_stock_tags(conn, "600001")["tags"])
            self.assertEqual(db.get_stock_note(conn, "600001")["content"], "保留备注")

    def test_planned_closure_never_opens_a_news_only_date_or_polls_for_quotes(self):
        with closing(db.connect(self.path)) as conn, patch.object(provider, "trading_dates") as index, \
                patch.object(provider, "fetch_live_day") as quotes:
            for day in ("2027-01-01", "2027-02-08", "2027-02-14", "2027-10-01"):
                for hour in (8, 9, 10, 16):
                    now = Clock.fromisoformat(f"{day}T{hour:02}:15:00+08:00")
                    meta = live_pool.metadata(conn, now=now)
                    self.assertNotIn("news_opens_in_ms", meta)
                    self.assertNotIn("news_date", meta)
                    self.assertEqual(meta["dates"], [])
                    self.assertFalse(live_pool.minute_refresh_due(day, None, now=now))
                    live_pool.refresh(self.path, now=now)
            index.assert_not_called()
            quotes.assert_not_called()
            reopen = Clock.fromisoformat("2027-02-15T09:00:00+08:00")
            meta = live_pool.metadata(conn, now=reopen)
            self.assertEqual(meta["news_date"], "2027-02-15")
            self.assertEqual(meta["dates"], [])

    def test_local_routes_show_provisional_date_but_public_and_history_stay_confirmed(self):
        self.save()
        local, public = SimpleNamespace(db_path=self.path), SimpleNamespace(db_path=self.path, read_only=True)
        with patch("requests.get", side_effect=AssertionError("GET must remain offline")):
            meta = app.read_api(local, "/api/meta")
            date = app.read_api(local, "/api/date?date=" + self.day)
            self.assertEqual(meta["latest_date"], self.previous)
            self.assertEqual(meta["live"]["date"], self.day)
            self.assertEqual(meta["live"]["limit_ups"], [{"code": "600001", "boards": 2}])
            self.assertEqual(meta["latest_limit_ups"], [{"code": "600001", "boards": 1}])
            self.assertEqual(date["data_status"], "provisional")
            self.assertEqual(date["stats"]["total"], 1)
            self.assertEqual(date["rows"][0]["boards"], 2)
            self.assertNotIn("live", app.read_api(public, "/api/meta"))
            self.assertEqual(app.read_api(public, "/api/date?date=" + self.day)["data_status"], "missing")
            self.assertEqual(app.read_api(local, "/api/stock?code=600001")["stats"]["limit_days"], 1)
            overview = app.read_api(local, "/api/intraday?date=" + self.day)
            self.assertTrue(overview["provisional"])
            self.assertEqual(overview["rows"][0]["boards"], 2)
            stock = app.read_api(local, f"/api/intraday/stock?date={self.day}&code=600001")
            self.assertTrue(stock["needs_refresh"])
            timeline = app.read_api(local, "/api/intraday/timeline?date=" + self.day)
            self.assertTrue(timeline["provisional"])
            self.assertEqual(timeline["pool"][0]["code"], "600001")

    def test_invalid_replacement_is_atomic_and_wrong_dates_are_rejected(self):
        self.save()
        for rows in [[self.row, self.row], [{**self.row, "date": self.previous}], [{**self.row, "boards": 0}]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.save(rows)
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(live_pool.snapshot(conn, self.day)["records"][0]["boards"], 2)
            with self.assertRaises(ValueError):
                live_pool.save_snapshot(conn, provider.DayResult(self.previous, [self.row], "ok", "", ""), now=self.now)

    def test_close_supersedes_snapshot_and_counts_the_day_once(self):
        self.save()
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, self.day, [{**self.row, "boards": 3}], provider.CLS_SOURCE)
            db.set_settings(conn, range_end=self.day)
            self.assertIsNone(live_pool.snapshot(conn, self.day))
            self.assertFalse(live_pool.save_snapshot(conn, self.result(), now=self.now))
            self.assertNotIn(self.day, live_pool.metadata(conn)["dates"])
            self.assertEqual(db.meta(conn)["coverage"]["records"], 2)
        view = app.read_api(SimpleNamespace(db_path=self.path), "/api/date?date=" + self.day)
        self.assertFalse(view["provisional"])
        self.assertNotIn("live", view, "a confirmed close no longer reports a provisional pool waiting for updates")
        self.assertEqual(view["rows"][0]["boards"], 3)
        meta = app.read_api(SimpleNamespace(db_path=self.path), "/api/meta")
        self.assertEqual(meta["latest_date"], self.day)
        self.assertEqual(meta["latest_limit_ups"], [{"code": "600001", "boards": 3}])
        self.assertEqual(meta["live"]["limit_ups"], [])

    def run_refresh(self, result=None, *, dates=None, error=None):
        with patch.object(provider, "trading_dates", return_value=(dates or [self.previous, self.day], "calendar.json")) as calendar, \
             patch.object(provider, "fetch_live_day", return_value=result or self.result(), side_effect=error) as fetch:
            live_pool.refresh(self.path, now=self.now)
        return calendar, fetch

    def test_minute_refresh_uses_cached_calendar_and_has_no_dependency_on_archive_worker(self):
        calendar, fetch = self.run_refresh()
        calendar.assert_called_once()
        fetch.assert_called_once()
        calendar, fetch = self.run_refresh(self.result([{**self.row, "boards": 3}]))
        calendar.assert_not_called()
        fetch.assert_called_once()
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(live_pool.snapshot(conn, self.day)["records"][0]["boards"], 3)

    def test_holiday_and_outside_session_never_fetch_pool(self):
        _, fetch = self.run_refresh(dates=[self.previous])
        fetch.assert_not_called()
        with patch.object(provider, "fetch_live_day") as fetch, patch.object(provider, "trading_dates") as calendar:
            for time in ["08:59:00", "15:30:00", "23:00:00"]:
                live_pool.refresh(self.path, now=Clock.fromisoformat(f"{self.day}T{time}+08:00"))
            fetch.assert_not_called()
            calendar.assert_not_called()

    def test_empty_and_failure_keep_last_success_and_expose_state(self):
        self.save()
        self.run_refresh(provider.DayResult(self.day, [], "empty", "waiting", "empty.json"))
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(live_pool.metadata(conn)["status"], "waiting")
            self.assertEqual(live_pool.metadata(conn)["count"], 1)
        self.run_refresh(error=provider.ProviderError("offline"))
        with closing(db.connect(self.path)) as conn:
            meta = live_pool.metadata(conn)
            self.assertEqual(meta["status"], "error")
            self.assertEqual(meta["count"], 1)
            self.assertEqual(meta["error"], "offline")
            self.assertEqual(meta["fetched_at"], self.now.isoformat(timespec="seconds"))

    def test_verified_live_pool_confirms_session_during_calendar_outage(self):
        with patch.object(provider, "trading_dates", side_effect=provider.ProviderError("calendar offline")), \
                patch.object(provider, "fetch_live_day", return_value=self.result()):
            self.assertEqual(live_pool.refresh(self.path, now=self.now), self.day)
        with closing(db.connect(self.path)) as conn:
            meta = live_pool.metadata(conn)
            self.assertTrue(meta["polling"])
            self.assertEqual(meta["date"], self.day)
            self.assertEqual(meta["count"], 1)
            self.assertIsNone(meta["error"])
            self.assertEqual(db.meta(conn)["latest_date"], self.previous)
        calendar, fetch = self.run_refresh()
        calendar.assert_not_called()
        fetch.assert_called_once()

    def test_calendar_failure_retries_instead_of_marking_holiday(self):
        for result in [self.result([]), self.result([{**self.row, "date": self.previous}])]:
            with patch.object(provider, "trading_dates", side_effect=provider.ProviderError("calendar offline")), \
                    patch.object(provider, "fetch_live_day", return_value=result):
                self.assertIsNone(live_pool.refresh(self.path, now=self.now))
            with closing(db.connect(self.path)) as conn:
                self.assertNotIn("live_calendar_date", db.get_settings(conn))
                self.assertEqual(live_pool.metadata(conn)["dates"], [])
        calendar, fetch = self.run_refresh()
        calendar.assert_called_once()
        fetch.assert_called_once()

    def test_not_yet_published_index_bar_is_rechecked_next_minute(self):
        _, fetch = self.run_refresh(dates=[self.previous])
        fetch.assert_not_called()
        calendar, fetch = self.run_refresh()
        calendar.assert_called_once()
        fetch.assert_called_once()

    def test_scheduler_and_minute_refresh_cutoffs_use_shanghai_time(self):
        self.assertEqual(live_pool.next_check_at(Clock.fromisoformat("2026-10-27T01:30:37+00:00")).isoformat(), "2026-10-27T09:31:00+08:00")
        self.assertEqual(live_pool.next_check_at(Clock.fromisoformat("2026-10-27T23:59:59+08:00")).isoformat(), "2026-10-28T00:00:00+08:00")
        self.assertTrue(live_pool.minute_refresh_due(self.day, "2026-10-27T09:59:00+08:00", now=self.now))
        self.assertFalse(live_pool.minute_refresh_due(self.day, "2026-10-27T09:59:30+08:00", now=self.now))
        self.assertFalse(live_pool.minute_refresh_due(self.previous, None, now=self.now))
        after = Clock.fromisoformat("2026-10-27T16:00:00+08:00")
        self.assertTrue(live_pool.minute_refresh_due(self.day, "2026-10-27T14:59:00+08:00", now=after))
        self.assertFalse(live_pool.minute_refresh_due(self.day, "2026-10-27T15:01:00+08:00", now=after))

    def test_current_minute_cache_advances_without_truncation_and_deduplicates_collection(self):
        self.save()
        points = [{"time": "09:30", "price": 11, "volume": 100, "amount": 1100}]
        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            with patch.object(db, "now_iso", return_value="2026-10-27T09:58:00+08:00"):
                intraday.save_session(conn, self.row, points, "synthetic", "old.json")
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", (self.day, "600001", "unavailable", "[]", "", "synthetic", "", ""))
            conn.commit()
        payload = {"code": 0, "data": {"sh600001": {"data": [{"date": "20261027", "data": ["0930 11 100 1100", "0931 11 200 2200"]}]}}}
        with patch.object(intraday_sources, "fetch_json", return_value=(payload, "new.json")) as fetch, patch.object(db, "now_iso", return_value=self.now.isoformat()):
            detail = intraday_sources.collect_requested(self.path, self.day, "600001")
            self.assertEqual(len(detail["points"]), 2)
            intraday_sources.collect_requested(self.path, self.day, "600001")
            fetch.assert_called_once()
        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            self.assertFalse(intraday.save_session(conn, self.row, points, "synthetic", "truncated.json"))
        self.assertEqual(len(intraday.stock_view(self.path, self.day, "600001", include_live=True)["points"]), 2)

    def test_failed_minute_refresh_preserves_series_and_backs_off_until_next_minute(self):
        self.save()
        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            with patch.object(db, "now_iso", return_value="2026-10-27T09:58:00+08:00"):
                intraday.save_session(conn, self.row, [{"time": "09:30", "price": 11, "volume": 100, "amount": 1100}], "synthetic", "old.json")
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", (self.day, "600001", "unavailable", "[]", "", "synthetic", "", ""))
            conn.commit()
        with patch.object(intraday_sources, "fetch_json", side_effect=ValueError("offline")) as fetch, patch.object(db, "now_iso", return_value=self.now.isoformat()):
            detail = intraday_sources.collect_requested(self.path, self.day, "600001")
            self.assertEqual(len(detail["points"]), 1)
            self.assertIn("offline", detail["refresh_error"])
            self.assertFalse(detail["needs_refresh"])
            intraday_sources.collect_requested(self.path, self.day, "600001")
            fetch.assert_called_once()


class LiveProviderTests(unittest.TestCase):
    def test_intraday_uses_current_date_and_does_not_use_history_endpoint(self):
        now = datetime.fromisoformat("2026-10-27T10:00:00+08:00")
        row = {"secu_code": "sh600001", "secu_name": "测试", "last_px": 11, "change": .1,
               "time": "2026-10-27 09:40:00", "num_stocks": 1, "limit_up_days": 2}
        response = SimpleNamespace(json=lambda: {"code": 200, "data": [row]})
        with patch.object(provider, "_get", return_value=response) as get, patch.object(provider, "_save_raw", return_value="test.json"):
            result = provider.fetch_live_day("2026-10-27", now=now)
            self.assertEqual(result.source, provider.CLS_SOURCE)
            self.assertEqual(get.call_args.kwargs["attempts"], 1)
            get.assert_called_once()
            with self.assertRaises(provider.ProviderError):
                provider.fetch_live_day("2026-10-26", now=now)
            get.assert_called_once()


if __name__ == "__main__":
    unittest.main()

"""Automatic closing-pool updates; synthetic fixtures, no network or file cleanup."""
from contextlib import nullcontext
from datetime import datetime
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as db
import live_pool
import live_update
import provider
import registration


class LiveUpdateTests(unittest.TestCase):
    def setUp(self):
        self.online_dates = self.enterContext(patch.object(provider, "online_archive_dates", return_value=([], False)))
        self.conn = db.connect(":memory:")
        db.set_settings(self.conn, range_start="2026-10-13", range_end="2026-10-13",
                        calendar_dates=["2026-10-13"])
        self.row = {"date": "2026-10-13", "code": "000001", "name": "测试股份", "boards": 1,
                    "market": "深市主板", "industry": None, "close": 10.0, "pct_change": 10.0,
                    "turnover": None, "first_time": "09:30:00", "last_time": "14:00:00",
                    "open_times": 0, "limit_up_reason": "", "source": provider.SOURCE}
        with patch.object(db, "now_iso", return_value="2026-10-13T16:00:00+08:00"):
            db.save_day(self.conn, "2026-10-13", [self.row], provider.SOURCE)
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.return_value = False

    def tearDown(self):
        self.conn.close()

    def result(self, day, *, empty=False, boards=1):
        return provider.DayResult(day, [] if empty else [{**self.row, "date": day, "boards": boards}],
                                  "empty" if empty else "ok", "synthetic", "synthetic.json")

    def run_refresh(self, calendar, responses, now="2026-10-15T16:00:00+08:00", *, calendar_error=None):
        def fetch_result(day, **kwargs):
            result = responses[day]
            if isinstance(result, provider.ProviderError):
                raise result
            return result

        with patch.object(live_update.db, "connect", return_value=self.conn), \
             patch.object(live_update, "closing", side_effect=nullcontext), \
             patch.object(provider, "trading_dates", return_value=(calendar, "calendar.json"), side_effect=calendar_error) as dates, \
             patch.object(provider, "fetch_day", side_effect=fetch_result) as fetch:
            live_update.refresh(":memory:", now=datetime.fromisoformat(now), stop=self.stop)
        return dates, fetch

    def test_today_is_eligible_only_after_close_in_shanghai(self):
        for moment in ["2026-10-15T15:10:00+08:00", "2026-10-15T15:29:59+08:00"]:
            self.assertEqual(live_update.target_day(datetime.fromisoformat(moment)), "2026-10-14")
        self.assertEqual(live_update.target_day(datetime.fromisoformat("2026-10-15T07:30:00+00:00")), "2026-10-15")

    def test_holiday_and_reopening_before_close_keep_the_last_session(self):
        for instant, target in (("2027-01-01T16:00", "2026-12-31"), ("2027-01-04T15:29", "2026-12-31"),
                                ("2027-02-10T15:30", "2027-02-04"), ("2027-02-15T15:30", "2027-02-15")):
            self.assertEqual(live_update.target_day(datetime.fromisoformat(instant + "+08:00")), target)

    def test_background_calendar_is_checked_before_the_first_archive_poll(self):
        worker = live_update.Refresher(":memory:")
        calls = []
        def archive(*args, **kwargs):
            calls.append("archive")
            if calls.count("archive") == 2:
                worker.stop()

        now = datetime.fromisoformat("2026-12-30T16:01:00+08:00")
        with patch.object(live_update, "datetime", wraps=datetime) as clock, \
                patch.object(live_update.exchange_calendar, "refresh", side_effect=lambda conn, day: calls.append(day)), \
                patch.object(live_update, "refresh", side_effect=archive), patch.object(worker._stop, "wait"):
            clock.now.return_value = now
            worker._run()
        self.assertEqual(calls, [now.date(), "archive", "archive"])

    def test_checks_align_to_1530_after_restart_and_handle_midnight(self):
        cases = [("2026-10-15T15:26:42+08:00", "2026-10-15T15:30:00+08:00"),
                 ("2026-10-15T07:29:59+00:00", "2026-10-15T15:30:00+08:00"),
                 ("2026-10-15T15:30:00+08:00", "2026-10-15T15:35:00+08:00"),
                 ("2026-10-15T23:58:00+08:00", "2026-10-16T00:00:00+08:00")]
        for moment, expected in cases:
            self.assertEqual(live_update.next_check_at(datetime.fromisoformat(moment)).isoformat(), expected)

    def test_1530_rechecks_today_if_a_snapshot_was_saved_before_cutoff(self):
        day = "2026-10-15"
        with patch.object(db, "now_iso", return_value="2026-10-15T15:15:00+08:00"):
            db.save_day(self.conn, day, self.result(day).records, provider.SOURCE)
        db.set_settings(self.conn, calendar_dates=["2026-10-13", day],
                        auto_update_day_checks={"2026-10-13": "2026-10-15T15:29:00+08:00",
                                                day: "2026-10-15T15:15:00+08:00"})
        _, fetch = self.run_refresh(["2026-10-13", day],
                                   {day: self.result(day, boards=2)}, now="2026-10-15T15:30:00+08:00")
        self.assertEqual(fetch.call_args_list[0].args[0], day)
        self.assertEqual(db.date_view(self.conn, day)["rows"][0]["boards"], 2)
        self.assertEqual(db.meta(self.conn)["auto_update_time"], "15:30")

    def test_latest_session_is_fetched_before_old_gaps(self):
        _, fetch = self.run_refresh(["2026-10-13", "2026-10-14", "2026-10-15"],
                                   {day: self.result(day) for day in ["2026-10-14", "2026-10-15"]},
                                   now="2026-10-15T15:30:00+08:00")
        self.assertEqual([call.args[0] for call in fetch.call_args_list], ["2026-10-15", "2026-10-14"])

    def test_new_dates_expand_archive_and_old_gaps_are_retried(self):
        self.run_refresh(["2026-10-13", "2026-10-14", "2026-10-15"],
                         {day: self.result(day) for day in ["2026-10-14", "2026-10-15"]})
        meta = db.meta(self.conn)
        self.assertEqual(meta["latest_date"], "2026-10-15")
        self.assertEqual(meta["coverage"]["days"], 3)
        self.assertEqual(meta["auto_update_status"], "current")
        self.assertEqual(meta["calendar_dates"], ["2026-10-13", "2026-10-14", "2026-10-15"])

    def test_first_calendar_refresh_finds_gap_before_individual_archive_repairs(self):
        # Earlier installers had a November seed and a separate December 10 repair.
        seed, gap = "2026-11-24", "2026-11-25"
        repaired = ["2026-12-10", "2026-12-15", "2026-12-17"]
        for day in [seed, *repaired]:
            db.save_day(self.conn, day, self.result(day).records, provider.CLS_SOURCE)
        db.set_settings(self.conn, range_start=seed, range_end=repaired[-1], calendar_dates=[seed, *repaired])
        days = [seed, gap, "2026-12-01", "2026-12-02", *repaired]
        responses = {day: self.result(day) for day in days[1:4]}
        responses[gap] = self.result(gap, empty=True)
        dates, fetch = self.run_refresh(days, responses, now="2026-12-18T10:00:00+08:00")
        self.assertEqual(dates.call_args.args, (seed, repaired[-1]))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], days[1:4][::-1])
        self.assertEqual(db.meta(self.conn)["auto_update_pending"], [gap])

        # A failed pool still retries when its date is outside the next calendar query.
        dates, fetch = self.run_refresh(repaired, {gap: self.result(gap)}, now="2026-12-18T10:05:00+08:00")
        self.assertEqual(dates.call_args.args, ("2026-12-10", repaired[-1]))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [gap])
        self.assertEqual(db.meta(self.conn)["dates"], days)
        self.assertEqual(db.meta(self.conn)["auto_update_pending"], [])

    def test_holiday_still_catches_up_a_seed_ahead_of_calendar_progress(self):
        gap, latest = "2026-12-30", "2026-12-31"
        db.save_day(self.conn, latest, self.result(latest).records, provider.CLS_SOURCE)
        db.set_settings(self.conn, calendar_dates=["2026-10-13", latest], auto_update_calendar_through="2026-10-13")
        index, fetch = self.run_refresh(["2026-10-13", gap, latest], {gap: self.result(gap)},
                                        now="2027-01-01T16:00:00+08:00")
        self.assertEqual(index.call_args.args, ("2026-10-13", latest))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [gap])
        self.assertEqual(db.get_settings(self.conn)["auto_update_calendar_through"], latest)

    def test_long_calendar_outage_does_not_advance_past_gaps_when_live_close_arrives(self):
        seed, gap, live = "2026-10-13", "2026-10-14", "2026-11-03"
        self.run_refresh([seed], {seed: self.result(seed)})
        live_pool.save_snapshot(self.conn, self.result(live), now=datetime.fromisoformat(live + "T10:00:00+08:00"))
        self.run_refresh([], {seed: self.result(seed), live: self.result(live)}, now=live + "T15:30:00+08:00",
                         calendar_error=provider.ProviderError("calendar offline"))
        meta = db.meta(self.conn)
        self.assertEqual(meta["latest_date"], live)
        self.assertEqual(meta["auto_update_calendar_through"], seed)
        self.assertEqual(meta["calendar_dates"], [seed, live])

        dates, fetch = self.run_refresh([seed, gap, live], {gap: self.result(gap)}, now=live + "T15:35:00+08:00")
        self.assertEqual(dates.call_args.args, (seed, live))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [gap])
        self.assertEqual(db.meta(self.conn)["auto_update_calendar_through"], live)

    def test_calendar_progress_only_covers_successful_chunks_and_returned_dates(self):
        seed, confirmed = "2026-10-13", "2027-10-12"
        dates, _ = self.run_refresh([], {seed: self.result(seed), confirmed: self.result(confirmed)},
                                    now="2028-03-15T16:00:00+08:00", calendar_error=[
                                        ([seed, confirmed], "first.json"),
                                        provider.ProviderError("truncated calendar")])
        self.assertEqual([call.args for call in dates.call_args_list],
                         [(seed, "2027-10-13"), ("2027-10-13", "2028-03-15")])
        self.assertEqual(db.meta(self.conn)["auto_update_calendar_through"], confirmed)
        self.assertIn("truncated calendar", db.meta(self.conn)["auto_update_error"])
        dates, _ = self.run_refresh([confirmed], {}, now="2028-03-15T16:05:00+08:00")
        self.assertEqual(dates.call_args.args, ("2027-10-05", "2028-03-15"))
        self.assertEqual(db.meta(self.conn)["auto_update_calendar_through"], confirmed)

    def test_unpublished_today_is_waiting_not_an_empty_confirmed_day(self):
        self.run_refresh(["2026-10-13", "2026-10-14", "2026-10-15"],
                         {"2026-10-14": self.result("2026-10-14"), "2026-10-15": self.result("2026-10-15", empty=True)})
        meta = db.meta(self.conn)
        self.assertEqual(meta["latest_date"], "2026-10-14")
        self.assertEqual(meta["auto_update_status"], "waiting")
        self.assertEqual(meta["missing_dates"], ["2026-10-15"])
        self.assertEqual(db.date_view(self.conn, "2026-10-15")["data_status"], "empty")
        self.assertEqual(meta["coverage"]["status"], "partial")

    def test_pending_session_retries_until_a_confirmed_snapshot_arrives(self):
        day = "2026-10-15"
        calendar = ["2026-10-13", day]
        db.set_settings(self.conn, auto_update_day_checks={"2026-10-13": "2026-10-15T15:25:00+08:00"})
        for minute, update_status, day_status, result in (
            (30, "waiting", "empty", self.result(day, empty=True)),
            (35, "error", "failed", provider.ProviderError("pool unavailable")),
            (40, "current", "ok", self.result(day)),
        ):
            with self.subTest(minute=minute):
                _, fetch = self.run_refresh(calendar, {day: result}, now=f"2026-10-15T15:{minute}:00+08:00")
                self.assertEqual([call.args[0] for call in fetch.call_args_list], [day])
                meta = db.meta(self.conn)
                self.assertEqual(meta["auto_update_status"], update_status)
                self.assertEqual(meta["auto_update_pending"], [] if day_status == "ok" else [day])
                self.assertEqual(db.date_view(self.conn, day)["data_status"], day_status)

    def test_calendar_outage_retries_confirmed_gaps_without_guessing_new_sessions(self):
        confirmed, gap, target = "2026-10-13", "2026-10-14", "2026-10-15"
        db.set_settings(self.conn, calendar_dates=[confirmed, gap], calendar_raw_path="cached_calendar.json",
                        auto_update_day_checks={confirmed: "2026-10-15T15:55:00+08:00"})
        _, fetch = self.run_refresh([], {gap: self.result(gap)}, calendar_error=provider.ProviderError("calendar offline"))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [gap])
        meta = db.meta(self.conn)
        self.assertEqual(meta["latest_date"], gap)
        self.assertEqual(meta["range_end"], gap)
        self.assertEqual(meta["calendar_dates"], [confirmed, gap])
        self.assertEqual(meta["calendar_raw_path"], "cached_calendar.json")
        self.assertEqual(meta["auto_update_expected"], gap)
        self.assertEqual(meta["auto_update_pending"], [])
        self.assertEqual(meta["auto_update_status"], "error")
        self.assertIn("calendar offline", meta["auto_update_error"])
        self.assertEqual(db.date_view(self.conn, target)["data_status"], "missing")

        _, fetch = self.run_refresh([confirmed, gap, target], {target: self.result(target)}, now="2026-10-15T16:05:00+08:00")
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [target])
        self.assertEqual(db.meta(self.conn)["latest_date"], target)
        self.assertEqual(db.meta(self.conn)["auto_update_status"], "current")

    def test_online_calendar_supplies_missing_dates_during_outage_but_not_a_watermark(self):
        gap = "2026-10-14"
        self.online_dates.return_value = [gap], False
        db.set_settings(self.conn, auto_update_day_checks={"2026-10-13": "2026-10-15T15:59:00+08:00"})
        _, fetch = self.run_refresh([], {gap: self.result(gap)}, calendar_error=provider.ProviderError("offline"))
        self.online_dates.assert_called_once_with("2026-10-13", "2026-10-15")
        self.assertTrue(fetch.call_args.kwargs["allow_archive"])
        meta = db.meta(self.conn)
        self.assertEqual(meta["latest_date"], gap)
        self.assertNotIn("auto_update_calendar_through", meta)
        self.assertEqual(meta["coverage_status"], "partial")

    def test_web_fallback_only_for_absent_days_never_replaces_successful_history(self):
        _, fetch = self.run_refresh(["2026-10-13", "2026-10-14"],
                                    {d: self.result(d) for d in ("2026-10-13", "2026-10-14")})
        self.assertEqual([(c.args[0], c.kwargs["allow_archive"]) for c in fetch.call_args_list],
                         [("2026-10-14", True), ("2026-10-13", False)])

    def test_calendar_outage_uses_live_session_date_but_fetches_a_separate_close(self):
        day = "2026-10-15"
        live_pool.save_snapshot(self.conn, self.result(day), now=datetime.fromisoformat(day + "T10:00:00+08:00"))
        db.set_settings(self.conn, auto_update_day_checks={"2026-10-13": day + "T15:26:00+08:00"})
        _, fetch = self.run_refresh([], {}, now=day + "T15:29:00+08:00",
                                    calendar_error=provider.ProviderError("calendar offline"))
        fetch.assert_not_called()
        self.assertNotIn(day, db.get_settings(self.conn)["calendar_dates"])
        _, fetch = self.run_refresh([], {day: self.result(day, boards=2)}, now=day + "T15:30:00+08:00",
                                    calendar_error=provider.ProviderError("calendar offline"))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [day])
        self.assertEqual(db.meta(self.conn)["latest_date"], day)
        self.assertEqual(db.date_view(self.conn, day)["rows"][0]["boards"], 2)

    def test_before_close_does_not_fetch_today_even_when_calendar_contains_it(self):
        _, fetch = self.run_refresh(["2026-10-13", "2026-10-14"],
                                   {day: self.result(day) for day in ["2026-10-13", "2026-10-14"]},
                                   now="2026-10-15T15:29:59+08:00")
        self.assertNotIn("2026-10-15", [call.args[0] for call in fetch.call_args_list])
        self.assertEqual(db.meta(self.conn)["latest_date"], "2026-10-14")

    def test_weekend_does_not_create_fake_missing_weekdays(self):
        self.run_refresh(["2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16"],
                         {day: self.result(day) for day in ["2026-10-14", "2026-10-15", "2026-10-16"]},
                         now="2026-10-18T16:00:00+08:00")
        meta = db.meta(self.conn)
        self.assertEqual(meta["latest_date"], "2026-10-16")
        self.assertEqual(meta["missing_dates"], [])

    def test_closed_exchange_skips_current_index_but_retries_old_gaps(self):
        gap, latest = "2026-12-30", "2026-12-31"
        db.save_day(self.conn, latest, self.result(latest).records, provider.CLS_SOURCE)
        db.set_settings(self.conn, calendar_dates=["2026-10-13", gap, latest], auto_update_calendar_through=latest)
        index, fetch = self.run_refresh([], {gap: self.result(gap)}, now="2027-01-01T16:00:00+08:00")
        index.assert_not_called()
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [gap])
        meta = db.meta(self.conn)
        self.assertEqual((meta["auto_update_target"], meta["latest_date"]), (latest, latest))
        self.assertEqual(meta["auto_update_status"], "current")

    def test_unchanged_snapshot_does_not_rewrite_facts_or_check_again_in_five_minutes(self):
        before = db.meta(self.conn)["archive_updated_at"]
        self.run_refresh(["2026-10-13"], {"2026-10-13": self.result("2026-10-13")})
        self.assertEqual(db.meta(self.conn)["archive_updated_at"], before)
        _, fetch = self.run_refresh(["2026-10-13"], {}, now="2026-10-15T16:05:00+08:00")
        fetch.assert_not_called()

    def test_source_correction_changes_snapshot_without_changing_custom_tags(self):
        db.save_stock_tags(self.conn, "000001", ["自定义标签"], 0)
        self.run_refresh(["2026-10-13"], {"2026-10-13": self.result("2026-10-13", boards=2)})
        row = db.date_view(self.conn, "2026-10-13")["rows"][0]
        self.assertEqual(row["boards"], 2)
        self.assertEqual(row["tags"], ["自定义标签"])

    def test_network_failure_retries_and_preserves_confirmed_snapshot(self):
        with patch.object(live_update.db, "connect", return_value=self.conn), \
             patch.object(live_update, "closing", side_effect=nullcontext), \
             patch.object(provider, "trading_dates", return_value=(["2026-10-13"], "calendar.json")), \
             patch.object(provider, "fetch_day", side_effect=provider.ProviderError("offline")):
            live_update.refresh(":memory:", now=datetime.fromisoformat("2026-10-15T16:00:00+08:00"), stop=self.stop)
        self.assertEqual(db.date_view(self.conn, "2026-10-13")["data_status"], "ok")
        self.assertEqual(db.meta(self.conn)["auto_update_status"], "error")
        self.assertIn("offline", db.meta(self.conn)["auto_update_error"])

    def test_after_midnight_repairs_newest_gap_without_replacing_confirmed_xgb_day(self):
        day, previous = "2026-10-14", "2026-10-13"
        cls = SimpleNamespace(json=lambda: {"code": 200, "data": [{
            "secu_code": "sz000001", "secu_name": "测试股份", "last_px": 11,
            "change": .1, "time": day + " 14:59:59", "num_stocks": 1, "limit_up_days": 2,
        }]})
        with patch.object(live_update.db, "connect", return_value=self.conn), \
             patch.object(live_update, "closing", side_effect=nullcontext), \
             patch.object(provider, "trading_dates", return_value=([previous, day], "calendar.json")), \
             patch.object(provider, "_get", side_effect=[provider.ProviderError("XGB timeout"), cls,
                                                          provider.ProviderError("confirmed XGB timeout")]) as fetch, \
             patch.object(provider, "_save_raw", return_value="cls.json"):
            live_update.refresh(":memory:", now=datetime.fromisoformat("2026-10-15T00:40:00+08:00"), stop=self.stop)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [provider.POOL_URL, provider.CLS_POOL_URL, provider.POOL_URL])
        repaired = db.date_view(self.conn, day)
        self.assertEqual((repaired["data_status"], repaired["source"], repaired["stats"]["max_boards"]),
                         ("ok", provider.CLS_SOURCE, 2))
        confirmed = db.date_view(self.conn, previous)
        self.assertEqual((confirmed["data_status"], confirmed["source"], confirmed["stats"]["max_boards"]),
                         ("ok", provider.SOURCE, 1))

    def test_new_stocks_refresh_registration_even_if_existing_cache_is_fresh(self):
        db.set_settings(self.conn, registration_fetched_at=db.now_iso(), registration_requested=0)
        refresher = registration.Refresher(":memory:")
        with patch("industry.db.connect", return_value=self.conn), patch("industry.closing", side_effect=nullcontext), \
             patch("industry.threading.Thread") as worker:
            refresher.maybe_refresh()
        worker.assert_called_once()

    def test_cls_snapshot_source_is_preserved_and_exposed_by_date_api(self):
        row = {**self.row, "date": "2026-10-15", "boards": 11, "source": provider.CLS_SOURCE}
        result = provider.DayResult("2026-10-15", [row], "ok", "synthetic", "cls.json", provider.CLS_SOURCE)
        self.run_refresh(["2026-10-13", "2026-10-15"],
                         {"2026-10-15": result, "2026-10-13": self.result("2026-10-13")},
                         now="2026-10-15T15:30:00+08:00")
        view = db.date_view(self.conn, "2026-10-15")
        self.assertEqual(view["source"], provider.CLS_SOURCE)
        self.assertEqual(view["rows"][0]["source"], provider.CLS_SOURCE)
        self.assertEqual(view["stats"]["max_boards"], 11)
        # An outage must not revise 11 boards into another feed's 1 board.
        self.run_refresh(["2026-10-13", "2026-10-15"],
                         {"2026-10-15": self.result("2026-10-15", boards=1), "2026-10-13": self.result("2026-10-13")},
                         now="2026-10-15T16:35:00+08:00")
        self.assertEqual(db.date_view(self.conn, "2026-10-15")["stats"]["max_boards"], 11)

    def test_yesterdays_cls_snapshot_is_not_overwritten_by_historical_provider(self):
        day = "2026-10-15"
        with patch.object(db, "now_iso", return_value="2026-10-15T15:30:00+08:00"):
            db.save_day(self.conn, day, [{**self.row, "date": day, "boards": 11}], provider.CLS_SOURCE)
        _, fetch = self.run_refresh(["2026-10-13", day], {"2026-10-13": self.result("2026-10-13")},
                                   now="2026-10-16T15:00:00+08:00")
        self.assertNotIn(day, [call.args[0] for call in fetch.call_args_list])
        self.assertEqual(db.date_view(self.conn, day)["stats"]["max_boards"], 11)


if __name__ == "__main__":
    unittest.main()

"""Closed-day minute jobs survive restarts and honor local cache coverage."""

from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from unittest import TestCase
from unittest.mock import call, patch
from uuid import uuid4

import database as db
import intraday
import intraday_backfill
import intraday_sources
import live_pool
import provider


TODAY = "2026-12-09"
PREVIOUS = "2026-12-08"
AFTER_CLOSE = datetime.fromisoformat(f"{TODAY}T15:01:00+08:00")


class IntradayBackfillTests(TestCase):
    def setUp(self):
        self.path = Path(__file__).parent / "test-data" / f"intraday-backfill-{uuid4().hex}" / "archive.sqlite3"
        self.save_day(PREVIOUS, [("600010", "昨日样本")])

    def save_day(self, day, stocks, status="ok"):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, day, [
                {"code": code, "name": name, "boards": 1, "close": 11, "pct_change": 10}
                for code, name in stocks
            ], "synthetic", status=status)

    def store_complete_session(self, day, code):
        minutes = [*range(570, 691), *range(781, 901)]
        points = [{"time": f"{minute // 60:02}:{minute % 60:02}", "price": 11, "volume": 100, "amount": 1100}
                  for minute in minutes]
        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            intraday.save_session(conn, {"code": code, "date": day, "close": 11, "pct_change": 10},
                                  points, "synthetic", "")

    def test_candidates_are_recent_confirmed_trading_dates_and_today_waits_for_close(self):
        for day in (TODAY, "2026-12-07", "2026-12-04", "2026-12-03", "2026-12-02", "2026-11-24"):
            self.save_day(day, [])
        self.save_day("2026-12-05", [], status="failed")
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(intraday_backfill.candidate_dates(conn, now=AFTER_CLOSE),
                             [TODAY, PREVIOUS, "2026-12-07", "2026-12-04", "2026-12-03"])
            self.assertEqual(intraday_backfill.candidate_dates(conn, now=AFTER_CLOSE.replace(hour=14)),
                             [PREVIOUS, "2026-12-07", "2026-12-04", "2026-12-03", "2026-12-02"])
            self.assertEqual(intraday_backfill.candidate_dates(
                conn, now=datetime.fromisoformat("2026-12-25T17:00:00+08:00")), [])

    def test_backfill_uses_saved_completeness_and_retries_after_the_closing_attempt(self):
        self.save_day(TODAY, [
            ("600001", "完整样本"), ("600002", "盘中部分"), ("600003", "盘后部分"),
            ("600004", "盘后失败"), ("600005", "盘中失败"), ("600006", "*ST样本"),
            ("300001", "创业样本"), ("688001", "科创样本"),
        ])
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            conn.executemany("INSERT INTO sessions VALUES (?,?, 'synthetic',?, '',?, '',10,'[]')", [
                (TODAY, "600001", "ok", f"{TODAY}T15:00:00+08:00"),
                (TODAY, "600002", "partial", f"{TODAY}T14:59:00+08:00"),
                (TODAY, "600003", "partial", f"{TODAY}T15:00:00+08:00"),
            ])
            conn.executemany("INSERT INTO attempts VALUES (?,?,?, 'synthetic failure')", [
                (TODAY, "600004", f"{TODAY}T15:00:00+08:00"),
                (TODAY, "600005", f"{TODAY}T14:59:00+08:00"),
            ])

        with patch("intraday_sources.collect_requested") as collect:
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE)
            expected = [call(self.path, day, code, backfill=True) for day, code in (
                (TODAY, "600002"), (TODAY, "600005"), (TODAY, "300001"), (PREVIOUS, "600010"),
            )]
            collect.assert_has_calls(expected, any_order=True)
            self.assertEqual(collect.call_count, len(expected))
            collect.reset_mock()

            intraday_backfill.refresh(self.path, now=AFTER_CLOSE.replace(minute=5))
            expected.extend(call(self.path, TODAY, code, backfill=True) for code in ("600003", "600004"))
            collect.assert_has_calls(expected, any_order=True)
            self.assertEqual(collect.call_count, len(expected))

    def test_background_finishes_a_former_live_limit_up_after_it_leaves_the_closing_pool(self):
        self.save_day(TODAY, [])
        self.store_complete_session(PREVIOUS, "600010")
        stock = {"date": TODAY, "code": "600002", "name": "收盘炸板", "boards": 1, "close": 11, "pct_change": 10}
        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            with patch.object(db, "now_iso", return_value=f"{TODAY}T10:00:00+08:00"):
                intraday.save_session(conn, stock, [{"time": "09:30", "price": 11, "volume": 100, "amount": 1100}], "live", "")
        bars = [{"time": f"{m // 60:02}:{m % 60:02}", "price": 10.5, "volume": 100, "amount": 1050}
                for m in (*range(570, 691), *range(781, 901))]
        def fetch(events, raw_dir, **kwargs):
            event, = events
            self.assertNotIn("close", event, "the provisional limit price was not the final price")
            self.assertEqual((event["date"], event["code"], event["previous_close"], event["boards"]), (TODAY, "600002", 10, 0))
            return [(event, bars, "fixture", "")], []
        with patch("collect_intraday.fetch_stock", side_effect=fetch) as request:
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE)
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE)
        request.assert_called_once()
        self.assertEqual(intraday._cached(self.path, day=TODAY)[0][TODAY, "600002"]["status"], "ok")

    def test_recheck_early_completed_nonleader_once_and_retry_failures_after_restart(self):
        self.save_day(TODAY, [])
        self.store_complete_session(PREVIOUS, "600010")
        event = {"date": TODAY, "code": "003030", "name": "祖名股份", "boards": 0,
                 "close": 25.19, "pct_change": -4.84}
        bars = [{"time": f"{m // 60:02}:{m % 60:02}", "price": 25.19, "volume": 0, "amount": 0}
                for m in (*range(570, 691), *range(781, 901))]
        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            with patch.object(db, "now_iso", return_value=f"{TODAY}T15:00:02+08:00"):
                intraday.save_session(conn, event, bars, "腾讯财经分时", "early.json")
        verified = {**bars[-1], "price": 25.71, "volume": 71700, "amount": 1843407}
        def fetch(events, raw_dir, **kwargs):
            self.assertNotIn("close", events[0])
            return [(events[0], bars[:-1] + [verified], "腾讯财经分时", "checked.json")], []

        with patch("collect_intraday.fetch_stock", side_effect=OSError("断线")) as request:
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE)
            request.assert_not_called()
            with patch.object(db, "now_iso", return_value=f"{TODAY}T15:05:01+08:00"):
                intraday_backfill.refresh(self.path, now=AFTER_CLOSE.replace(minute=5, second=1))
            request.assert_called_once()
            self.assertEqual(intraday._cached(self.path, day=TODAY, detail=True)[0][TODAY, "003030"]["raw_path"], "early.json")
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE.replace(minute=6))
            request.assert_called_once()
        with patch("collect_intraday.fetch_stock", side_effect=fetch) as request:
            for minute in (11, 12):
                intraday_backfill.refresh(self.path, now=AFTER_CLOSE.replace(minute=minute))
            request.assert_called_once()
        row = intraday._cached(self.path, day=TODAY, detail=True)[0][TODAY, "003030"]
        self.assertEqual((row["status"], row["raw_path"]), ("ok", "checked.json"))

    def test_enrolled_gaps_survive_restart_and_age_out_only_after_complete(self):
        other_old_day = "2026-11-20"
        self.save_day(other_old_day, [("600007", "从未进入队列")])
        with patch("intraday_sources.collect_requested") as collect:
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE)
            collect.assert_called_once_with(self.path, PREVIOUS, "600010", backfill=True)
            collect.reset_mock()

            for day in ("2026-12-25", "2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21"):
                self.save_day(day, [])
            self.save_day(TODAY, [("600008", "离线期间新增归档")])
            later = datetime.fromisoformat("2026-12-25T16:00:00+08:00")
            with closing(db.connect(self.path)) as conn:
                self.assertEqual(intraday_backfill.candidate_dates(conn, now=later), [
                    "2026-12-25", "2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21", TODAY, PREVIOUS,
                ])
            # Each pass builds its queue from the saved database, as after restarting the service.
            intraday_backfill.refresh(self.path, now=later)
            self.assertCountEqual(collect.call_args_list, [
                call(self.path, TODAY, "600008", backfill=True),
                call(self.path, PREVIOUS, "600010", backfill=True),
            ])
            collect.reset_mock()

            self.store_complete_session(PREVIOUS, "600010")
            self.store_complete_session(TODAY, "600008")
            intraday_backfill.refresh(self.path, now=later + timedelta(minutes=1))
            collect.assert_not_called()
            with closing(db.connect(self.path)) as conn:
                self.assertEqual(db.get_settings(conn)[intraday_backfill.PENDING_DATES_KEY], [])

    def test_provisional_close_keeps_pending_until_confirmed_pool_is_complete(self):
        self.save_day(PREVIOUS, [])
        stock = {"code": "600001", "name": "盘中样本", "boards": 1, "close": 11, "pct_change": 10}
        with closing(db.connect(self.path)) as conn:
            result = provider.DayResult(TODAY, [stock], "ok", "synthetic", "test.json", provider.CLS_SOURCE)
            live_pool.save_snapshot(conn, result, now=AFTER_CLOSE.replace(hour=14))
        with patch("intraday_sources.collect_requested") as collect:
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE)
            collect.assert_not_called()  # The regular live worker is active until 15:30.
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE.replace(minute=31))
            collect.assert_called_once_with(self.path, TODAY, "600001", backfill=True)
            collect.reset_mock()

            self.store_complete_session(TODAY, "600001")
            next_day = datetime.fromisoformat("2026-12-10T08:00:00+08:00")
            intraday_backfill.refresh(self.path, now=next_day)
            collect.assert_not_called()
            with closing(db.connect(self.path)) as conn:
                self.assertEqual(db.get_settings(conn)[intraday_backfill.PENDING_DATES_KEY], [TODAY])

            self.save_day(TODAY, [("600001", "盘中样本"), ("600002", "收盘新增")])
            intraday_backfill.refresh(self.path, now=next_day)
            collect.assert_called_once_with(self.path, TODAY, "600002", backfill=True)
            collect.reset_mock()
            self.store_complete_session(TODAY, "600002")
            intraday_backfill.refresh(self.path, now=next_day)
            collect.assert_not_called()
            with closing(db.connect(self.path)) as conn:
                self.assertEqual(db.get_settings(conn)[intraday_backfill.PENDING_DATES_KEY], [])

    def test_service_starts_a_backfill_pass_and_stops_launching_jobs(self):
        worker = intraday_backfill.Refresher(self.path)
        with patch.object(worker._stopping, "wait", side_effect=lambda timeout: worker.stop()), \
                patch("intraday_backfill.refresh") as refresh:
            worker.start()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            refresh.assert_called_once_with(self.path, live=False, stop=worker._stopping)

        stop = Event()
        stop.set()
        with patch("intraday_sources.collect_requested") as collect:
            intraday_backfill.refresh(self.path, now=AFTER_CLOSE, stop=stop)
            collect.assert_not_called()

    def test_live_minutes_store_only_points_and_leave_existing_manual_archives_intact(self):
        raw_dir = self.path.parent / "intraday_raw"
        raw_dir.mkdir()
        prior = raw_dir / "prior.json"
        prior.write_bytes(b"existing")
        event = {"date": TODAY, "code": "600001", "name": "分时样本", "boards": 1, "close": 11, "pct_change": 10}
        session = {"date": TODAY.replace("-", ""), "data": ["0930 11 1 1100", "0931 11 2 2200"]}
        with patch("requests.get") as fetch:
            fetch.return_value.content = b"fixture"
            fetch.return_value.json.return_value = {"code": 0, "data": {"sh600001": {"data": [session]}}}
            intraday_sources._save_minutes(self.path, event, historical=False, live_minute=True)
            session["data"].append("0932 11 3 3300")
            intraday_sources._save_minutes(self.path, event, historical=False, live_minute=True)
            self.assertEqual(list(raw_dir.iterdir()), [prior])
            with closing(intraday.connect(intraday.store_path(self.path))) as conn:
                saved = conn.execute("SELECT raw_path,json_array_length(points_json) FROM sessions").fetchone()
                self.assertEqual(tuple(saved), ("", 3))
            intraday_sources._save_minutes(self.path, event, historical=False, live_minute=False)
        self.assertEqual(prior.read_bytes(), b"existing")
        manual, = raw_dir.glob("minute_*.json")
        self.assertEqual(manual.read_bytes(), b"fixture")

    def test_live_worker_collects_and_retries_each_minute_without_page_requests(self):
        tick = datetime.fromisoformat(f"{TODAY}T10:00:00+08:00")
        stocks = [{"code": code, "name": name, "boards": 1, "close": 11, "pct_change": 10}
                  for code, name in (("600001", "主板样本"), ("300001", "创业板样本"),
                                     ("600002", "ST 样本"), ("688001", "科创板样本"))]
        with closing(db.connect(self.path)) as conn:
            result = provider.DayResult(TODAY, stocks, "ok", "synthetic", "test.json", provider.CLS_SOURCE)
            live_pool.save_snapshot(conn, result, now=tick)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return tick.astimezone(tz) if tz else tick.replace(tzinfo=None)

        def fetch(url, params, raw_dir, label):
            if url == intraday_sources.AUCTION_URL:
                return [], "auction.json"
            self.assertIsNone(raw_dir)
            symbol = params["code"]
            if tick.minute == 0 and symbol == "sz300001":
                raise ValueError("synthetic outage")
            bars = ["0930 11 1 1100", "0931 11 2 2200"]
            if tick.minute:
                bars.append("0932 11 3 3300")
            return {"code": 0, "data": {symbol: {"data": [{"date": TODAY.replace("-", ""), "data": bars}]}}}, "minute.json"

        worker = intraday_backfill.Refresher(self.path, live=True)
        def next_tick(timeout):
            nonlocal tick
            if tick.minute == 1:
                worker.stop()
            else:
                tick = tick.replace(second=0) + timedelta(minutes=1)

        # Deliberately put the last mainboard response just before the tick.
        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            with patch.object(db, "now_iso", return_value=f"{TODAY}T09:59:58+08:00"):
                intraday.save_session(conn, {**stocks[0], "date": TODAY},
                                      [{"time": "09:30", "price": 11, "volume": 100, "amount": 1100}], "synthetic", "")
        with patch.object(intraday_backfill, "datetime", Clock), patch.object(intraday, "datetime", Clock), \
                patch.object(live_pool, "datetime", Clock), patch.object(db, "now_iso", side_effect=lambda: tick.isoformat()), \
                patch.object(intraday_sources, "fetch_json", side_effect=fetch) as request, \
                patch("intraday_backfill.limit_broken.refresh_pool", return_value=False) as refresh_broken, \
                patch.object(worker._stopping, "wait", side_effect=next_tick):
            worker.start()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(refresh_broken.call_count, 2)
            refresh_broken.assert_called_with(self.path, TODAY)
            self.assertCountEqual([args[1]["code"] for args, _ in request.call_args_list if args[0] == intraday.TENCENT_URL],
                                  ["sh600001", "sz300001", "sh600001", "sz300001"])
            request.reset_mock()
            intraday_sources.collect_requested(self.path, TODAY, "600001", live_minute=True)
            intraday_backfill.refresh(self.path, live=True, now=tick)
            # A finalized pool transfers to the separate closing runner.
            self.save_day(TODAY, [("600001", "主板样本"), ("300001", "创业板样本")])
            intraday_backfill.refresh(self.path, live=True, now=tick + timedelta(minutes=1))
            intraday_backfill.refresh(self.path, live=True, now=AFTER_CLOSE.replace(hour=16))
            request.assert_not_called()

        with closing(intraday.connect(intraday.store_path(self.path))) as conn:
            sessions = conn.execute("SELECT code, status, json_array_length(points_json), fetched_at FROM sessions ORDER BY code").fetchall()
            self.assertEqual([tuple(row) for row in sessions],
                             [("300001", "partial", 3, tick.isoformat()), ("600001", "partial", 3, tick.isoformat())])
            self.assertEqual(conn.execute("SELECT count(*) FROM attempts").fetchone()[0], 0)

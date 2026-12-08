from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
import database as db
import historical_free_float as history
import intraday
import intraday_timeline as timeline
import live_pool
import market_values as mv

DAY = "2026-11-26"


class HistoricalFreeFloatTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent / "test-data" / ("historical-free-float-" + uuid4().hex)
        self.root.mkdir(parents=True)
        self.archive = self.root / "archive.sqlite3"

    def test_partial_day_snapshot_triggers_backfill_and_persists_retry_state(self):
        # Afternoon seals isolate the share-count retry from morning auction collection.
        stocks = [{"code": code, "name": "样本", "boards": 1, "close": 10, "first_time": "13:01:00"}
                  for code in ("000001", "000002")]
        stocks.append({**stocks[0], "code": "000003", "boards": 2})
        with closing(db.connect(self.archive)) as conn:
            db.save_day(conn, DAY, stocks, "fixture")
        with closing(intraday.connect(intraday.store_path(self.archive))) as conn, conn:
            conn.execute("INSERT INTO free_float_snapshots VALUES (?,?,?,?)", (DAY, '{"600999":10}', "fixture", db.now_iso()))
            conn.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)", (DAY, json.dumps({row["code"]: row for row in stocks}), "fixture", db.now_iso(), ""))
        self.assertTrue(timeline.date_leaders(self.archive, DAY, stocks)["needs_collection"], "one unrelated dated share count is not complete coverage")
        shares = {"000001": {"shares_10k": 100, "date": "2026-09-30", "basis": "report", "announced_date": "2026-10-28", "source": history.SOURCE}}
        shares["000003"] = {**shares["000001"], "shares_10k": 80}
        with patch.object(history, "fetch", return_value=(shares, {"000002": "股本变更"})) as fetch:
            mv.collect_free_float_shares(self.archive, DAY)
            self.assertTrue(mv.collect_free_float_shares(self.archive, DAY)["cached"])
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual({stock["code"] for stock in fetch.call_args.args[2]}, {"000001", "000002", "000003"})
        ranked = timeline.date_leaders(self.archive, DAY, stocks)
        self.assertEqual(ranked["micro"]["rows"][0]["code"], "000001")
        self.assertEqual(ranked["micro"]["rows"][0]["free_float_basis"], "report")
        self.assertEqual(ranked["micro"]["missing"], 1)
        self.assertEqual(ranked["consecutive"]["micro"]["rows"][0]["code"], "000003")
        self.assertFalse(ranked["needs_collection"], "unavailable data waits ten minutes, not another page refresh")
        with closing(intraday.connect(intraday.store_path(self.archive))) as conn:
            fetched_at = datetime.fromisoformat(conn.execute("SELECT fetched_at FROM free_float_history WHERE date=?", (DAY,)).fetchone()[0])
        self.assertEqual(datetime.fromisoformat(ranked["micro"]["retry_at"]) - fetched_at, timedelta(minutes=10))
        with patch.object(mv, "datetime", wraps=datetime) as clock:
            clock.now.return_value = fetched_at + timedelta(minutes=10) - timedelta(seconds=1)
            self.assertFalse(mv.cached_free_float_shares(self.archive, DAY)["retry_due"])
            clock.now.return_value += timedelta(seconds=1)
            self.assertTrue(timeline.date_leaders(self.archive, DAY, stocks)["micro"]["needs_collection"], "retry becomes due at ten minutes")
        etag = app.query_etag(self.archive, "/api/date?date=" + DAY)
        mv.cached_free_float_shares(self.archive, DAY)
        self.assertEqual(app.query_etag(self.archive, "/api/date?date=" + DAY), etag)
        self.assertNotIn("000001", mv.cached_free_float_shares(self.archive, "2026-11-25")["stocks"])
        with closing(intraday.connect(intraday.store_path(self.archive))) as conn, conn:
            conn.execute("UPDATE free_float_history SET fetched_at='2020-01-01T00:00:00+08:00'")
        with patch.object(history, "fetch", side_effect=ValueError("source unavailable")) as fetch:
            mv.collect_free_float_shares(self.archive, DAY)
            self.assertTrue(mv.collect_free_float_shares(self.archive, DAY)["cached"])
            self.assertEqual(fetch.call_count, 1)
        cached = mv.cached_free_float_shares(self.archive, DAY)
        self.assertEqual(cached["stocks"]["000001"], shares["000001"], "a failed retry keeps verified history")
        self.assertIn("暂时不可用", cached["note"])
        self.assertIn("10 分钟后自动重试", cached["note"])

    def test_confirmed_same_day_prefers_snapshot_then_retries_only_uncovered_reports(self):
        stocks = [{"code": code, "name": "样本", "boards": 1, "close": 10, "first_time": "09:31:00"}
                  for code in ("000001", "000002", "000003")]
        with closing(db.connect(self.archive)) as conn:
            db.save_day(conn, DAY, stocks, "fixture")
        snapshot = {(0, "000001"): (DAY, 50)}
        report_share = {"shares_10k": 100, "date": "2026-09-30", "basis": "report",
                        "announced_date": "2026-10-28", "source": history.SOURCE}
        start = datetime.fromisoformat(f"{DAY}T15:00:00+08:00")

        with patch.object(mv, "datetime", wraps=datetime) as clock, \
                patch.object(db, "now_iso", side_effect=lambda: clock.now.return_value.isoformat()), \
                patch.object(mv, "free_float_snapshot", return_value=snapshot) as bulk, \
                patch.object(history, "fetch", side_effect=[
                    ({"000002": report_share}, {"000003": "资料缺失"}),
                    ({"000003": report_share}, {}),
                ]) as fetch:
            clock.now.return_value = start
            self.assertFalse(mv.collect_free_float_shares(self.archive, DAY)["cached"])
            bulk.assert_called_once()
            fetch.assert_called_once()
            self.assertEqual({row["code"] for row in fetch.call_args.args[2]}, {"000002", "000003"})
            ranked = timeline.date_leaders(self.archive, DAY, stocks)["micro"]
            self.assertEqual([(row["code"], row["free_float_basis"]) for row in ranked["rows"]],
                             [("000001", "snapshot"), ("000002", "report")])
            self.assertEqual(ranked["missing"], 1)
            self.assertEqual(datetime.fromisoformat(ranked["retry_at"]), start + timedelta(minutes=10))
            self.assertFalse(ranked["needs_collection"])

            clock.now.return_value = start + timedelta(minutes=9, seconds=59)
            self.assertTrue(mv.collect_free_float_shares(self.archive, DAY)["cached"])
            bulk.assert_called_once()
            fetch.assert_called_once()

            clock.now.return_value = start + timedelta(minutes=10)
            self.assertTrue(timeline.date_leaders(self.archive, DAY, stocks)["micro"]["needs_collection"])
            self.assertFalse(mv.collect_free_float_shares(self.archive, DAY)["cached"])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual([row["code"] for row in fetch.call_args.args[2]], ["000003"])
            self.assertTrue(mv.collect_free_float_shares(self.archive, DAY)["cached"])

        ranked = timeline.date_leaders(self.archive, DAY, stocks)["micro"]
        self.assertEqual(ranked["missing"], 0)
        self.assertEqual({row["code"] for row in ranked["rows"]}, {"000001", "000002", "000003"})

    def test_same_day_provisional_pool_and_preclose_do_not_use_reports(self):
        stocks = [{"code": code, "name": "样本", "boards": 1, "close": 10}
                  for code in ("000001", "000002")]
        provisional = SimpleNamespace(date=DAY, status="ok", records=stocks, source="fixture", raw_path=None)
        snapshot = {(0, "000001"): (DAY, 50)}
        with closing(db.connect(self.archive)) as conn:
            self.assertTrue(live_pool.save_snapshot(conn, provisional, now=datetime.fromisoformat(f"{DAY}T14:55:00+08:00")))

        with patch.object(mv, "datetime", wraps=datetime) as clock, \
                patch.object(db, "now_iso", side_effect=lambda: clock.now.return_value.isoformat()), \
                patch.object(mv, "free_float_snapshot", return_value=snapshot) as bulk, \
                patch.object(history, "fetch") as fetch:
            clock.now.return_value = datetime.fromisoformat(f"{DAY}T15:10:00+08:00")
            mv.collect_free_float_shares(self.archive, DAY)
            bulk.assert_called_once()
            fetch.assert_not_called()
            self.assertIn("000001", mv.cached_free_float_shares(self.archive, DAY)["stocks"])

            clock.now.return_value = datetime.fromisoformat(f"{DAY}T14:59:00+08:00")
            with closing(db.connect(self.archive)) as conn:
                db.save_day(conn, DAY, stocks, "fixture")
            mv.collect_free_float_shares(self.archive, DAY)
            fetch.assert_not_called()
            self.assertNotIn("000002", mv.cached_free_float_shares(self.archive, DAY)["stocks"])

if __name__ == "__main__":
    unittest.main()

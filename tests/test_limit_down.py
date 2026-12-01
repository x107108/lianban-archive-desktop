"""The display preserves dated limit-down observations and source streaks."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import requests

import limit_down
import provider


DAY = "2026-11-26"
NOW = datetime.fromisoformat("2026-11-30T13:35:11+08:00")


def history_row(day=DAY, **fields):
    stamp = int(datetime.fromisoformat(day + "T09:25:00+08:00").timestamp())
    return {"symbol": "603391.SS", "stock_chi_name": "力聚热能", "limit_down_days": 2,
            "price": 36, "change_percent": -0.1, "first_limit_down": stamp,
            "last_limit_down": stamp, **fields}


def market_payload(count, when=NOW):
    return {"code": 20000, "data": [{"limit_down_count": count, "timestamp": int(when.replace(second=0).timestamp())}]}


class LimitDownTests(unittest.TestCase):
    def setUp(self):
        limit_down._live.cache_clear()
        self.addCleanup(limit_down._live.cache_clear)

    def test_historical_query_retains_the_native_streak_and_uses_local_cache(self):
        with TemporaryDirectory() as folder, patch.object(limit_down, "_read", return_value={
            "code": 20000, "data": [history_row()],
        }) as fetch:
            archive = Path(folder) / "archive.sqlite3"
            result = limit_down.snapshot(archive, DAY, now=NOW)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["source"], limit_down.HISTORY_SOURCE)
            row, = result["records"]
            self.assertEqual((row["code"], row["boards"], row["first_time"], row["pct_change"]), (
                "603391", 2, "09:25:00", -10.0))
            self.assertEqual(limit_down.snapshot(archive, DAY, now=NOW), result)
            self.assertTrue((archive.parent / "raw" / "limit_down" / (DAY + ".json")).is_file())
        fetch.assert_called_once_with(provider.POOL_URL, {"pool_name": "limit_down", "date": DAY},
                                      "https://xuangubao.cn/")

    def test_history_distinguishes_explicit_zero_from_missing_and_wrong_date(self):
        for payload, status in [
            ({"code": 20000, "data": []}, "ok"),
            ({"code": 20000, "data": None}, "missing"),
            ({"code": 20000, "data": [], "date": "20261127"}, "failed"),
            ({"code": 20000, "data": [history_row(day="2026-11-27")]}, "failed"),
            ({"code": 20000, "data": [history_row(), history_row()]}, "failed"),
        ]:
            with self.subTest(status=status, payload=payload), patch.object(limit_down, "_read", return_value=payload):
                result = limit_down.snapshot(":memory:", DAY, now=NOW)
                self.assertEqual((result["status"], result["records"]), (status, []))

    def test_intraday_requires_matching_trade_date_and_declared_total(self):
        day = "2026-11-30"
        for qdate, count, rows, status in [
            (20261130, 0, [], "provisional"),
            (20261127, 0, [], "missing"),
            (20261130, 1, [], "failed"),
        ]:
            limit_down._live.cache_clear()
            with self.subTest(qdate=qdate, count=count), patch.object(limit_down, "_read", return_value={
                "rc": 0, "data": {"tc": count, "qdate": qdate, "pool": rows},
            }) as fetch:
                self.assertEqual(limit_down.snapshot(":memory:", day, now=NOW)["status"], status)
                self.assertEqual(fetch.call_args.args[0], limit_down.LIVE_URL)
                self.assertEqual(fetch.call_count, 2)

    def test_live_streak_price_and_last_seal_are_preserved_and_refresh_next_minute(self):
        day = "2026-11-30"
        row = {"c": "002888", "n": "惠威科技", "p": 21420, "zdp": -10.0, "days": 4, "lbt": 92953}
        payload = {"rc": 0, "data": {"tc": 1, "qdate": 20261130, "pool": [row]}}
        with patch.object(limit_down, "_read", return_value=payload) as fetch:
            first = limit_down.snapshot(":memory:", day, now=NOW)
            self.assertEqual(first["source"], limit_down.LIVE_SOURCE)
            self.assertTrue(first["source_excludes_st"])
            entry, = first["records"]
            self.assertEqual((entry["boards"], entry["close"], entry["first_time"], entry["last_time"]),
                             (4, 21.42, None, "09:29:53"))
            self.assertEqual(limit_down.snapshot(":memory:", day, now=NOW.replace(second=55)), first)
            self.assertEqual(fetch.call_count, 3)
            row.pop("days")
            second = limit_down.snapshot(":memory:", day, now=NOW.replace(minute=36))
            self.assertIsNone(second["records"][0]["boards"])
            self.assertEqual(fetch.call_count, 6)

    def test_live_first_seal_requires_matching_day_price_and_timeline(self):
        day = "2026-11-30"

        def stamp(clock):
            return int(datetime.fromisoformat(f"{day}T{clock}+08:00").timestamp())

        codes = ["002771", "603960", "002122", "002548", "600671"]
        detail = {"rc": 0, "data": {"tc": len(codes), "qdate": 20261130, "pool": [
            {"c": code, "n": f"测试股{code}", "p": 36000, "zdp": -10.0, "days": 4, "lbt": 95928}
            for code in codes
        ]}}
        supplemental = {"code": 20000, "data": [
            history_row(day, symbol="002771.SZ", last_limit_down=stamp("09:59:30")),
            history_row(DAY, symbol="603960.SS"),
            history_row(day, symbol="002122.SZ", price=35.99),
            history_row(day, symbol="002548.SZ", first_limit_down=stamp("10:00:00"),
                        last_limit_down=stamp("10:01:00")),
            history_row(day, symbol="600671.SS", last_limit_down=stamp("13:36:30")),
            history_row(day, symbol="000826.SZ"),
        ]}
        with patch.object(limit_down, "_read", side_effect=[market_payload(7), detail, supplemental]) as fetch:
            result = limit_down.snapshot(":memory:", day, now=NOW)
            self.assertEqual((result["source"], result["market_count"]), (limit_down.LIVE_SOURCE, 7))
            self.assertEqual([(row["code"], row["first_time"], row["last_time"]) for row in result["records"]], [
                ("002771", "09:25:00", "09:59:28"),
                *((code, None, "09:59:28") for code in codes[1:]),
            ])
            self.assertIn("首次跌停时间由选股宝补充", result["note"])
            fetch.assert_called_with(provider.POOL_URL, {"pool_name": "limit_down"}, "https://xuangubao.cn/")

    def test_fresh_market_total_survives_a_detail_source_failure(self):
        for count in (0, 3):
            limit_down._live.cache_clear()
            with self.subTest(count=count), patch.object(limit_down, "_read", side_effect=[
                market_payload(count), requests.Timeout("detail timeout"),
            ]):
                result = limit_down.snapshot(":memory:", "2026-11-30", now=NOW)
                self.assertEqual(result["status"], "provisional")
                self.assertEqual(result["source"], limit_down.MARKET_SOURCE)
                self.assertEqual(result["fetched_at"], "2026-11-30T13:35:00+08:00")
                self.assertEqual(result["market_count"], count)
                self.assertEqual(result.get("records_available", True), count == 0)
                self.assertEqual(result["records"], [])

    def test_market_zero_never_suppresses_a_newly_returned_stock(self):
        detail = {"rc": 0, "data": {"tc": 1, "qdate": 20261130, "pool": [
            {"c": "002888", "n": "惠威科技", "p": 21420, "zdp": -10.0, "days": 4},
        ]}}
        with patch.object(limit_down, "_read", side_effect=[market_payload(0), detail, requests.Timeout()]):
            result = limit_down.snapshot(":memory:", "2026-11-30", now=NOW)
            self.assertEqual(result["source"], limit_down.LIVE_SOURCE)
            self.assertIsNone(result.get("market_count"))
            self.assertEqual(len(result["records"]), 1)

    def test_stale_or_previous_market_total_does_not_certify_empty_pool(self):
        for when in (NOW.replace(minute=31), NOW.replace(day=27)):
            limit_down._live.cache_clear()
            with self.subTest(when=when), patch.object(limit_down, "_read", side_effect=[
                market_payload(0, when), {"rc": 0, "data": {"tc": 0, "qdate": 20261130, "pool": []}},
            ]):
                result = limit_down.snapshot(":memory:", "2026-11-30", now=NOW)
                self.assertTrue(result["source_excludes_st"])
                self.assertIsNone(result.get("market_count"))

    def test_verified_close_supersedes_intraday_and_weekend_stays_closed(self):
        day = "2026-11-30"
        with patch.object(limit_down, "_read", return_value={
            "code": 20000, "data": [history_row(day=day)],
        }) as fetch:
            self.assertEqual(limit_down.snapshot(":memory:", day, now=NOW.replace(hour=15))["status"], "ok")
            self.assertEqual(limit_down.snapshot(":memory:", "2026-11-29", now=NOW)["status"], "closed")
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[0], provider.POOL_URL)

    def test_today_retains_verified_market_total_when_closing_archive_is_unavailable(self):
        day = "2026-11-30"
        close = NOW.replace(hour=15, minute=0)
        with patch.object(limit_down, "_read", side_effect=[
            requests.Timeout("history timeout"), market_payload(0, close), requests.Timeout("detail timeout"),
        ]):
            result = limit_down.snapshot(":memory:", day, now=NOW.replace(hour=15))
        self.assertEqual((result["status"], result["market_count"]), ("provisional", 0))


if __name__ == "__main__":
    unittest.main()

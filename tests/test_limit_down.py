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


def ths_payload(day=DAY, **overrides):
    stamp = str(history_row(day)["first_limit_down"])
    data = {"date": day.replace("-", ""), "page": {"total": 1, "page": 1},
            "limit_up_count": {"today": {"num": 4}}, "limit_down_count": {"today": {"num": 1}},
            "info": [{"code": "603391", "name": "力聚热能", "change_tag": "LIMIT_DOWN", "latest": 36,
                      "change_rate": -10, "first_limit_down_time": stamp, "last_limit_down_time": stamp}]}
    return {"status_code": 0, "data": {**data, **overrides}}


class LimitDownTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(limit_down, "_xgb_retry_at", 0))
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

    def test_timeout_switches_immediately_skips_disconnected_host_and_recovers_primary(self):
        with TemporaryDirectory() as folder, patch.object(limit_down, "_read", side_effect=[
            requests.Timeout(), ths_payload(), ths_payload("2026-11-27"), {"code": 20000, "data": [history_row()]},
        ]) as fetch, patch.object(limit_down, "monotonic", return_value=100) as clock:
            archive = Path(folder) / "archive.sqlite3"
            fallback = limit_down.snapshot(archive, DAY, now=NOW)
            self.assertEqual((fallback["status"], fallback["source"]), ("partial", limit_down.THS_SOURCE))
            row, = fallback["records"]
            self.assertEqual((row["date"], row["close"], row["first_time"], row["boards"]), (DAY, 36, "09:25:00", None))
            self.assertEqual(limit_down.snapshot(archive, DAY, now=NOW), fallback)
            self.assertEqual(limit_down.snapshot(archive, "2026-11-27", now=NOW)["source"], limit_down.THS_SOURCE)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [provider.POOL_URL, limit_down.THS_URL, limit_down.THS_URL])
            clock.return_value = 161
            primary = limit_down.snapshot(archive, DAY, now=NOW)
            self.assertEqual((primary["status"], primary["records"][0]["boards"]), ("ok", 2))
            self.assertEqual(limit_down.snapshot(archive, DAY, now=NOW, cache_only=True), primary)
            self.assertEqual(fetch.call_count, 4)

    def test_backup_rejects_wrong_dates_and_truncated_or_unproven_empty_pools(self):
        for payload in (ths_payload("2026-11-27"), ths_payload(info=[]),
                        ths_payload(page={"total": 0, "page": 0}, info=[], limit_up_count={"today": {"num": 0}},
                                    limit_down_count={"today": {"num": 0}})):
            with self.subTest(payload=payload), patch.object(limit_down, "_xgb_retry_at", 0), patch.object(
                limit_down, "_read", side_effect=[requests.ConnectionError(), payload],
            ) as fetch:
                result = limit_down.snapshot(":memory:", DAY, now=NOW)
                self.assertEqual((result["status"], result["records"]), ("failed", []))
                self.assertEqual(fetch.call_count, 2)

    def test_missing_down_tag_uses_dated_fallback_only_for_history(self):
        payload = ths_payload()
        payload["data"]["info"][0].pop("change_tag")
        checked_at = NOW.isoformat()
        with patch.object(limit_down, "_read", return_value=payload), patch.object(limit_down, "_older_history") as dated:
            self.assertIs(limit_down._backup(DAY, checked_at), dated.return_value)
            with self.assertRaises(provider.ProviderError):
                limit_down._backup(DAY, checked_at, live=True)
            dated.assert_called_once_with(DAY, checked_at)

    def test_older_history_checks_tdx_date_types_and_total(self):
        from unittest.mock import Mock
        def reply(columns, *rows):
            table = {"ColName": columns, "Count": len(rows), "Content": list(rows)}
            return Mock(**{"json.return_value": {"ErrorCode": 0, "ResultSets": [table]}})

        compact = DAY.replace("-", "")
        cols = ["ZQDM", "ZQJC", "rqex", "ztlb", "sshy"]
        stock = ["600001", "样本", compact, 0, "制造"]
        detail = reply(cols, stock, ["000001", "炸板股", compact, 3, "银行"])
        overview = reply(["N001", "N006"], [DAY, 3])
        reject = {"status_code": -1, "status_msg": "date参数不合法"}
        with patch.object(limit_down, "_read", return_value=reject), patch.object(limit_down.requests, "post", side_effect=[overview, detail]):
            snap = limit_down._backup(DAY, NOW.isoformat())
        self.assertEqual([r["code"] for r in snap["records"]], ["600001"])
        self.assertEqual(snap["market_count"], 3)
        self.assertTrue(snap["source_excludes_st"])
        self.assertIsNone(snap["records"][0]["boards"])
        for pair in ([reply(["N001", "N006"], ["1999-01-01", 3]), detail],
                     [reply(["N001", "N006"], [DAY, 0]), detail],
                     [overview, reply(cols, stock, stock)],
                     [overview, reply(cols, ["600001", "样本", "19990101", 0, "制造"])]):
            with patch.object(limit_down.requests, "post", side_effect=pair), self.assertRaises(provider.ProviderError):
                limit_down._older_history(DAY, NOW.isoformat())

    def test_backup_checks_each_pages_date_and_declared_total(self):
        template = ths_payload()["data"]["info"][0]
        counts = {"today": {"num": 201}}
        first = ths_payload(page={"total": 201, "page": 1}, limit_down_count=counts,
                            info=[{**template, "code": f"{i:06d}"} for i in range(1, 201)])
        second = ths_payload(page={"total": 201, "page": 2}, limit_down_count=counts,
                             info=[{**template, "code": "000201"}])
        with patch.object(limit_down, "_read", side_effect=[first, second]) as fetch:
            self.assertEqual(len(limit_down._backup(DAY, NOW.isoformat())["records"]), 201)
        self.assertEqual([call.args[1]["page"] for call in fetch.call_args_list], [1, 2])
        second["data"]["date"] = "20261127"
        with patch.object(limit_down, "_read", side_effect=[first, second]):
            with self.assertRaises(provider.ProviderError):
                limit_down._backup(DAY, NOW.isoformat())

    def test_dated_backup_can_confirm_zero_when_the_trading_day_has_limit_ups(self):
        with patch.object(limit_down, "_read", return_value=ths_payload(
            page={"total": 0, "page": 0}, info=[], limit_down_count={"today": {"num": 0}},
        )):
            result = limit_down._backup(DAY, NOW.isoformat())
        self.assertEqual((result["status"], result["records"]), ("partial", []))

    def test_intraday_connection_failure_switches_directly_to_ths(self):
        day = NOW.date().isoformat()
        with patch.object(limit_down, "_read", side_effect=[requests.ConnectionError(), ths_payload(day)]) as fetch:
            result = limit_down.snapshot(":memory:", day, now=NOW)
        self.assertEqual((result["status"], result["source"]), ("provisional", limit_down.THS_SOURCE))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [limit_down.MARKET_URL, limit_down.THS_URL])

    def test_intraday_pool_disconnect_also_switches_to_ths(self):
        day = NOW.date().isoformat()
        detail = {"rc": 0, "data": {"tc": 1, "qdate": 20261130, "pool": [
            {"c": "603391", "n": "力聚热能", "p": 36000, "zdp": -10, "days": 2, "lbt": 92500},
        ]}}
        with patch.object(limit_down, "_read", side_effect=[
            market_payload(4), detail, requests.Timeout(), ths_payload(day),
        ]) as fetch:
            result = limit_down.snapshot(":memory:", day, now=NOW)
        self.assertEqual(result["source"], limit_down.THS_SOURCE)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [
            limit_down.MARKET_URL, limit_down.LIVE_URL, provider.POOL_URL, limit_down.THS_URL,
        ])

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
        with patch.object(limit_down, "_read", side_effect=[market_payload(0), detail, requests.Timeout(), ths_payload(DAY)]):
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

    def test_exchange_holiday_skips_live_and_historical_limit_down_quotes(self):
        now = datetime.fromisoformat("2027-02-08T10:00:00+08:00")
        with patch.object(limit_down, "_read", side_effect=AssertionError("unexpected holiday quote")):
            for day in ("2027-01-01", "2027-02-08"):
                with self.subTest(day=day):
                    self.assertEqual(limit_down.snapshot(":memory:", day, now=now)["status"], "closed")

    def test_today_falls_back_to_ths_when_closing_archive_host_is_unavailable(self):
        day = "2026-11-30"
        with patch.object(limit_down, "_read", side_effect=[requests.Timeout("history timeout"), ths_payload(day)]) as fetch:
            result = limit_down.snapshot(":memory:", day, now=NOW.replace(hour=15))
        self.assertEqual((result["status"], result["source"]), ("partial", limit_down.THS_SOURCE))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [provider.POOL_URL, limit_down.THS_URL])


if __name__ == "__main__":
    unittest.main()

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

import abnormal_quotes as quotes


DATES = [f"2026-11-{day}" for day in (16, 17, 18, 19, 20, 23, 24, 25, 26, 27, 30)] + ["2026-12-01"]
STOCK = ["10.80", "11.88", "13.07", "14.38", "15.82", "17.40", "17.33", "18.73", "19.60", "21.10", "21.84", "19.66"]
INDEX = ["2147.26", "2127.97", "2120.94", "2089.84", "2013.80", "2060.86", "2056.25", "1985.21", "1981.39", "2123.72", "2197.00", "2172.93"]
STAMP = datetime(2026, 12, 1, 11, 40, tzinfo=quotes.TZ)


def series(symbol, selected):
    stock = symbol == "sz002771"
    prices = STOCK if stock else INDEX
    bars = {day: quotes.Bar(Decimal(price), True, False)
            for day, price in zip(DATES, prices) if day <= selected}
    snapshot = quotes.Quote("真视通" if stock else "深证A指", STAMP, Decimal(prices[-1]), Decimal(prices[-2]),
                            Decimal("24.02") if stock else None, Decimal("19.66") if stock else None)
    return bars, snapshot


class AbnormalQuoteTests(unittest.TestCase):
    def test_discounted_price_and_next_window_reproduce_observed_snapshot(self):
        with patch.object(quotes, "fetch_series", side_effect=series) as provider:
            cache = {}
            result = quotes.fetch_metrics("002771", "2026-12-01", now=STAMP, benchmark_cache=cache)
            quotes.fetch_metrics("002771", "2026-12-01", now=STAMP, benchmark_cache=cache)
        self.assertEqual(provider.call_count, 3)
        self.assertEqual(result["benchmark_code"], "399107")
        self.assertFalse(result["is_closed"])
        self.assertEqual(result["name"], "真视通")
        self.assertEqual(result["today"]["price"], 24.02)
        self.assertEqual(result["today"]["pct"], 9.98)
        self.assertEqual(result["today"]["space"], 19.96)
        self.assertTrue(result["today"]["within_limit"])
        self.assertEqual(result["next"]["price"], 26.47)
        self.assertEqual(result["next"]["pct"], 34.64)
        self.assertEqual(result["next"]["space"], 34.64)
        self.assertEqual(result["next"]["start_date"], "2026-11-19")

    def test_next_session_change_and_distance_use_the_quoted_price(self):
        for start, days, limit, base, index_base, close, expected_price, expected_change in [
                ("2026-11-27", 30, 200, "11.24", "1981.3865", "33.04", 34.29, 3.78),  # 电科网安
                ("2026-12-21", 10, 100, "5.07", "2129.2305", "7.82", 10.03, 28.26),  # 粤宏远Ａ
                ("2026-12-30", 10, -50, "10.01", "2081.3615", "10.00", 5.00, -50.00)]:
            with self.subTest(days=days, limit=limit):
                result = quotes.trigger(
                    [(start, Decimal(base), Decimal(index_base))],
                    days, limit, price=Decimal(close), reference=Decimal(close),
                    index_price=Decimal("2081.3615"), bound=None, next_session=True)
                self.assertEqual(result["price"], expected_price)
                self.assertEqual(result["pct"], expected_change)
                self.assertEqual(result["space"], expected_change)
                self.assertIsNone(result["reached"])

    def test_historical_session_ignores_current_quote_prices(self):
        with patch.object(quotes, "fetch_series", side_effect=series):
            result = quotes.fetch_metrics("002771", "2026-11-30", now=STAMP)
        self.assertTrue(result["is_closed"])
        self.assertEqual(result["price"], 21.84)
        self.assertEqual(result["previous_close"], 21.1)
        self.assertEqual(result["benchmark_price"], 2197)
        self.assertIsNone(result["name"])
        self.assertIsNone(result["today"]["within_limit"])

    def test_reset_applies_only_to_its_window_direction_and_following_sessions(self):
        with patch.object(quotes, "fetch_series", side_effect=series):
            unreset = quotes.fetch_metrics("002771", "2026-12-01", now=STAMP)
            reset = quotes.fetch_metrics("002771", "2026-12-01", now=STAMP, reset_after={
                "10_up": ["2026-11-23", "2026-12-01"], "same_up": "2026-11-24"})
        changed = reset["deviations"]["10"]
        self.assertEqual(changed["today_up"]["start_date"], "2026-11-25")
        self.assertIsNone(changed["next_up"]["start_date"])
        self.assertEqual(changed["next_up"]["space"], 100)
        self.assertEqual(changed["today_down"], unreset["deviations"]["10"]["today_down"])
        self.assertEqual(reset["deviations"]["30"], unreset["deviations"]["30"])

    def test_market_benchmarks_cover_stock_boards_only(self):
        self.assertEqual(quotes.benchmark_for("600519")[0], "sh000002")
        self.assertEqual(quotes.benchmark_for("688001")[0], "sh000688")
        self.assertEqual(quotes.benchmark_for("300949")[0], "sz399102")
        self.assertFalse(quotes.can_measure("123273"))
        self.assertFalse(quotes.can_measure("920162"))

    def test_primary_without_selected_session_uses_dated_backup_for_stock_and_index(self):
        for symbol in ("sz002771", "sz399107"):
            complete, _ = series(symbol, "2026-11-30")
            incomplete, quote = series(symbol, "2026-11-27")
            with self.subTest(symbol=symbol), patch.object(quotes, "datetime", wraps=datetime) as clock, \
                 patch.object(quotes, "tencent_series", side_effect=[(incomplete, quote), (complete, quote)]), \
                 patch.object(quotes, "fallback_daily", return_value=complete) as fallback:
                clock.now.return_value = STAMP
                self.assertEqual(quotes.fetch_series(symbol, "2026-11-30"), (complete, None))
                self.assertEqual(fallback.call_args.args[-1], "2026-11-30")
                self.assertEqual(quotes.fetch_series(symbol, "2026-11-30"), (complete, quote))
                fallback.assert_called_once()

    def test_missing_session_is_not_cached_by_daily_fallback(self):
        rows = [{"day": "2026-11-27", "close": "2000", "volume": "123"}]
        response = SimpleNamespace(json=lambda: rows, raise_for_status=lambda: None)
        self.addCleanup(quotes.fallback_daily.cache_clear)
        with patch.object(quotes.requests, "get", return_value=response) as request:
            args = ("sh000688", "2026-11-01", "2026-11-30")
            with self.assertRaises(ValueError):
                quotes.fallback_daily(*args)
            rows.append({"day": "2026-11-30", "close": "2010", "volume": "234"})
            self.assertEqual(quotes.fallback_daily(*args)["2026-11-30"].close, 2010)
            self.assertEqual(request.call_count, 2)

    def test_blocked_kline_uses_historical_source_and_independent_dated_quote(self):
        fields = [""] * 49
        for index, value in {1: "真视通", 2: "002771", 3: "19.66", 4: "21.84", 30: "20261201114000",
                             36: "38511", 47: "24.02", 48: "19.66"}.items():
            fields[index] = value
        body = ('v_sz002771="' + "~".join(fields) + '";').encode("gb18030")
        daily = quotes.Bar(Decimal("21.84"), True, False, Decimal("21.10"), "BaoStock 日线")
        response = SimpleNamespace(content=body, raise_for_status=lambda: None)
        with patch.object(quotes, "datetime", wraps=datetime) as clock, \
             patch.object(quotes, "tencent_series", side_effect=requests.HTTPError("501")), \
             patch.object(quotes, "fallback_daily", return_value={"2026-11-30": daily}) as fallback, \
             patch.object(quotes.requests, "get", return_value=response) as request:
            clock.now.return_value = STAMP
            bars, snapshot = quotes.fetch_series("sz002771", "2026-12-01")
            self.assertEqual(bars["2026-12-01"].close, Decimal("19.66"))
            self.assertEqual(snapshot.stamp, STAMP)
            self.assertEqual(snapshot.limit_up, Decimal("24.02"))
            self.assertEqual(fallback.call_args.args[-1], "2026-11-30")
            history, quote = quotes.fetch_series("sz002771", "2026-11-30")
            self.assertEqual(history, {"2026-11-30": daily})
            self.assertIsNone(quote)
            self.assertEqual(request.call_count, 1)
            response.content = body.replace(b"20261201", b"20261130")
            with self.assertRaises(ValueError):
                quotes.fetch_series("sz002771", "2026-12-01")

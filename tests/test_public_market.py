"""Public market boundary tests for the true trading date and exact close prices."""
from struct import pack
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import public_market as market
import tdx_minutes


DAY = "2026-11-27"


def session(day, *minutes):
    return {"date": day.replace("-", ""), "data": minutes}


def directory_row(security, name, day=DAY):
    return {"SECUCODE": security, "SECURITY_NAME_ABBR": name, "TRADE_DATE": day + " 00:00:00"}


def quote(symbol, *, day=DAY, code=None, kind="GP-A", buy="10.09", quantity="14400", sell="0", sell_quantity="0"):
    fields = ["0"] * 62
    for index, value in {2: code or symbol[2:], 3: "10.09", 5: "10.02", 9: buy, 10: quantity, 19: sell,
                         20: sell_quantity, 30: day.replace("-", "") + "150001", 61: kind}.items():
        fields[index] = value
    return 'v_' + symbol + '="' + '~'.join(fields) + '";'


def wire_integer(number):
    remaining = abs(number)
    byte = (remaining & 63) | (64 if number < 0 else 0)
    remaining >>= 6
    digits = [byte | (128 if remaining else 0)]
    while remaining:
        byte = remaining & 127
        remaining >>= 7
        digits.append(byte | (128 if remaining else 0))
    return bytes(digits)


class PublicMarketTests(unittest.TestCase):
    def test_exact_minute_price_pair_and_selected_session(self):
        actual_day = session(DAY, "1457 3.1 0", "1459 3.29 200", "1500 3.4 100")
        newer_day = session("2026-12-01", "1459 9 100", "1500 10 100")
        with patch.object(market, "_minute_sessions", return_value=[newer_day, actual_day]) as provider:
            result = market.tencent_close_prices("sz000850", DAY)
        provider.assert_called_once_with("sz000850")
        self.assertEqual(result, {"start_price": 3.29, "close": 3.4})
        self.assertAlmostEqual((result["close"] / result["start_price"] - 1) * 100, 3.3434650456)

        invalid = [
            [newer_day],
            [actual_day, actual_day],
            [session(DAY, "1457 3 100", "1500 3.4 100")],
            [session(DAY, "1459 3 100", "1459 3.2 100", "1500 3.4 100")],
            [session(DAY, "1459 0 100", "1500 3.4 100")],
            [session(DAY, "1459 3 100", "1500 nan 100")],
        ]
        for reply in invalid:
            with self.subTest(reply=reply), patch.object(market, "_minute_sessions", return_value=reply):
                with self.assertRaises(ValueError):
                    market.tencent_close_prices("sz000850", DAY)

    def test_requires_the_requested_tencent_instrument_and_reports_rate_limit(self):
        payload = {"code": 0, "data": {"sz000001": {"data": [session(DAY, "1459 3 100", "1500 4 100")]}}}
        response = SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)
        client = SimpleNamespace(get=lambda *_args, **_kwargs: response)
        with patch.object(market._minute_http, "session", client, create=True), \
                patch.object(market, "_next_minute_request", 0):
            with self.assertRaisesRegex(ValueError, "该股票"):
                market.tencent_close_prices("sz000850", DAY)
            response.status_code = 429
            with self.assertRaises(market.RateLimited):
                market.tencent_close_prices("sz000850", DAY)

    def test_tdx_full_minute_session_decodes_signed_and_multibyte_steps(self):
        changes = [350, -40] + [0] * 236 + [19, 11]
        records = b"".join(wire_integer(change) + wire_integer(0) + wire_integer(200) for change in changes)
        payload = pack("<H", 240) + bytes(4) + records
        self.assertEqual(tdx_minutes.decode_prices(payload), {"start_price": 3.29, "close": 3.4})
        for invalid in (pack("<H", 239) + payload[2:], payload[:-1], payload + b"\x00"):
            with self.subTest(length=len(invalid)), self.assertRaises(ValueError):
                tdx_minutes.decode_prices(invalid)

    def test_close_auction_zero_volume_requires_a_post_close_recheck(self):
        payload = pack("<H", 240) + bytes(4) + wire_integer(329) + bytes(2 + 239 * 3)
        tencent = session(DAY, "1459 3.29 200", "1500 3.29 200")
        with patch.object(market.db, "now_iso", return_value=DAY + "T15:00:01+08:00") as clock, \
                patch.object(tdx_minutes, "_history", return_value=payload), \
                patch.object(market, "minute_dates", return_value={DAY.replace("-", "")}), \
                patch.object(market, "_minute_sessions", return_value=[tencent]) as fallback:
            with self.assertRaisesRegex(ValueError, "待盘后复核"):
                market.close_prices("sz000850", DAY)
            fallback.assert_called_once()
            tencent["data"] = ["1459 3.29 200", "1500 3.4 201"]
            self.assertEqual(market.close_prices("sz000850", DAY)["close"], 3.4)
            clock.return_value = DAY + "T15:05:00+08:00"
            self.assertEqual(market.close_prices("sz000850", DAY)["close"], 3.29)

    def test_composite_source_prefers_dated_tdx_and_bounds_tencent_fallback(self):
        prices = {"start_price": 3.29, "close": 3.4}
        with patch.object(tdx_minutes, "close_prices", return_value=prices) as primary, \
                patch.object(market, "minute_dates", return_value={DAY.replace("-", "")}) as recent, \
                patch.object(market, "tencent_close_prices", return_value=prices) as fallback:
            self.assertTrue(market.historical_minutes_available(DAY))
            primary.assert_called_once_with("sh000001", DAY)
            self.assertEqual(market.close_prices("sz000850", DAY), prices)
            recent.assert_not_called()
            fallback.assert_not_called()
            primary.side_effect = OSError("TDX unavailable")
            self.assertFalse(market.historical_minutes_available(DAY))
            self.assertEqual(market.close_prices("sz000850", DAY), prices)
            fallback.assert_called_once_with("sz000850", DAY)
            with self.assertRaises(OSError):
                market.close_prices("sz000850", "2026-10-01")
            fallback.assert_called_once()

    def test_requests_dated_shanghai_shenzhen_and_beijing_a_shares(self):
        rows = [
            directory_row("000001.SZ", "*ST旧名"),
            directory_row("301001.SZ", "创业股"),
            directory_row("688001.SH", "科创股"),
            directory_row("830799.BJ", "老北交股"),
            directory_row("920001.BJ", "新北交股"),
            directory_row("159915.SZ", "基金"),
            directory_row("200002.SZ", "B股"),
            directory_row("900901.SH", "B股"),
        ]
        payload = {"success": True, "result": {"count": len(rows), "pages": 1, "data": rows}}
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)
        with patch.object(market.requests, "Session") as factory:
            client = factory.return_value.__enter__.return_value
            client.get.return_value = response
            result = market.stock_directory(DAY)
            self.assertEqual(set(result), {"000001", "301001", "688001", "830799", "920001"})
            self.assertEqual(result["000001"], {"code": "000001", "name": "*ST旧名", "symbol": "sz000001"})
            self.assertEqual(result["830799"]["symbol"], "bj830799")
            self.assertIn(DAY, client.get.call_args.kwargs["params"]["filter"])
            rows[0] = directory_row("000001.SZ", "后来名称", "2026-12-01")
            with self.assertRaisesRegex(ValueError, "目录日期"):
                market.stock_directory(DAY)

    def test_order_book_decoder_checks_day_identity_stock_type_and_liquidity(self):
        raw = "\n".join((
            quote("sz000001"),
            quote("sh600001", day="2026-12-01"),
            quote("sh600002", code="600001"),
            quote("sh600003", kind="ETF"),
            quote("sh600004", buy="nan"),
            quote("sh600005", quantity="-1"),
            quote("bj920001", kind="GP", sell="10.09", sell_quantity="250"),
            quote("sz000888"),  # Not in the requested watch list.
        ))
        requested = ["sz000001", "sh600001", "sh600002", "sh600003", "sh600004", "sh600005", "bj920001"]
        selected = list(market.decode_depth(raw, requested, DAY))
        self.assertEqual([row.full_code for row in selected], ["sz000001", "bj920001"])
        closed, open_book = selected
        self.assertEqual((closed.update_time_raw, closed.last_price, closed.open_price), (150001, 10.09, 10.02))
        self.assertEqual(closed.buy_levels, (market.Level(10.09, 14400),))
        self.assertEqual(closed.sell_levels, ())
        self.assertEqual(open_book.sell_levels, (market.Level(10.09, 250),))


if __name__ == "__main__":
    unittest.main()

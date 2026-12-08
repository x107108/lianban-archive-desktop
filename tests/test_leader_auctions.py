from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import database as db
import intraday
import leader_auctions as auctions


DAY = "2026-12-02"


def tick(price=6.07, lots=25206, at=DAY + "T09:25:00", match=True):
    return SimpleNamespace(price=price, volume=lots, trade_datetime=datetime.fromisoformat(at), is_opening_match=match)


class LeaderAuctionsTests(unittest.TestCase):
    def setUp(self):
        self.archive = Path(__file__).parent / "test-data" / uuid4().hex / "archive.sqlite3"
        self.path = intraday.store_path(self.archive)

    def save(self, code, price, *, day=DAY, time="09:25", volume=100, status="match_only"):
        points = [{"time": time, "price": price, "volume": volume}]
        with closing(intraday.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, status, json.dumps(points), "已有记录", "原来源", "", ""))

    def test_read_only_missing_database_and_legacy_database(self):
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {})
        self.assertFalse(self.path.exists())
        self.path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("CREATE TABLE unrelated(value)")
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {})

    def test_only_dated_executions_are_written_and_lots_become_shares(self):
        self.save("600000", 8)
        self.save("000721", None, status="unavailable")
        self.save("002527", 10.29, day="2026-12-01")
        ticks = {"sz000721": tick(), "sz002527": tick(at="2026-12-01T09:25:00"),
                 "sh600001": tick(match=False), "sh600002": None, "sh600003": tick(lots=0),
                 "sh600004": tick(at=DAY + "T09:30:00")}
        codes = [symbol[2:] for symbol in ticks] + ["600000", "000721"]
        with patch.object(auctions, "_fetch", return_value={s: (t, auctions.SOURCE) for s, t in ticks.items()}) as fetch:
            self.assertEqual(auctions.collect(self.archive, DAY, codes), 1)
            self.assertEqual(auctions.collect(self.archive, DAY, codes), 0)
            fetch.assert_called_once()
            self.assertEqual(set(fetch.call_args.args[1]), set(ticks))
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {"600000": 8, "000721": 6.07})
        actual = intraday.auction_view(self.archive, DAY, "000721")
        self.assertEqual(actual["points"], [{"time": "09:25", "price": 6.07, "volume": 2520600, "amount": 15300042.0}])
        self.assertEqual(actual["source"], auctions.SOURCE)
        self.assertEqual(intraday.auction_view(self.archive, DAY, "600000")["source"], "原来源")
        self.assertEqual(intraday.auction_view(self.archive, DAY, "002527")["status"], "unchecked")

    def test_concurrent_match_from_another_source_survives(self):
        self.save("000001", 0)
        self.save("000002", 7, volume=0)
        self.save("000003", 7, time="09:30")
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {})

        def while_fetching(day, symbols):
            self.assertEqual(auctions.collect(self.archive, day, ["000721"]), 0)
            self.save("000721", 6.08)
            return {symbol: (tick(), auctions.SOURCE) for symbol in symbols}

        with patch.object(auctions, "_fetch", side_effect=while_fetching):
            self.assertEqual(auctions.collect(self.archive, DAY, ["000001", "000721"]), 1)
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {"000001": 6.07, "000721": 6.08})

    def test_temporary_failure_remains_unknown_and_can_retry(self):
        with patch.object(auctions, "_fetch", side_effect=[{}, {"sz000721": (tick(), auctions.SOURCE)}]) as fetch:
            with patch.object(auctions, "monotonic", return_value=100):
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
                self.assertEqual(auctions.cached_prices(self.archive, DAY), {})
            with patch.object(auctions, "monotonic", return_value=401):
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 1)
            self.assertEqual(fetch.call_count, 2)

    def test_live_tick_needs_same_symbol_dated_bar_and_matching_unadjusted_open(self):
        now = datetime.now(db.TZ)
        day = now.date().isoformat()
        symbol = "sz000721"
        live_tick = SimpleNamespace(is_opening_match=True, time_label="09:25", trade_datetime=None,
                                    price=6.07, price_milli=6070, volume=200)
        with patch("eltdx.TdxClient") as factory:
            client = factory.return_value.__enter__.return_value
            client.trades.opening_match_today.return_value = live_tick
            client.trades.opening_match_history.return_value = None
            client.bars.get.return_value = SimpleNamespace(full_code=symbol, bars=[SimpleNamespace(time=now, open_price_milli=6070)])
            self.assertEqual(auctions.collect(self.archive, day, ["000721"]), 1)
            self.assertEqual(auctions.cached_prices(self.archive, day), {"000721": 6.07})
            self.assertEqual(intraday.auction_view(self.archive, day, "000721")["source"], auctions.LIVE_SOURCE)
            client.bars.get.assert_called_once_with(symbol, period="day", count=1, adjust="none")
            client.trades.opening_match_history.assert_not_called()
            for code, date, price in ((symbol, now - timedelta(days=1), 6070), ("sz000722", now, 6070), (symbol, now, 6000)):
                client.bars.get.return_value = SimpleNamespace(full_code=code, bars=[SimpleNamespace(time=date, open_price_milli=price)])
                self.assertEqual(auctions._fetch(day, [symbol])[symbol], (None, auctions.SOURCE))
            live_tick.is_opening_match = False
            client.trades.opening_match_history.return_value = tick(at=day + "T09:25:00")
            self.assertEqual(auctions._fetch(day, [symbol])[symbol][1], auctions.SOURCE)
            client.trades.opening_match_today.reset_mock()
            auctions._fetch((now - timedelta(days=1)).date().isoformat(), [symbol])
            client.trades.opening_match_today.assert_not_called()


if __name__ == "__main__":
    unittest.main()

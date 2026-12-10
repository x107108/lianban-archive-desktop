from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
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

    @patch.object(auctions, "_public_matches", return_value=[])
    def test_only_dated_executions_are_written_and_lots_become_shares(self, public_matches):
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
        self.assertNotIn("sz000721", public_matches.call_args.args[-1])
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

    @patch.object(auctions, "_public_matches", return_value=[])
    def test_temporary_failure_remains_unknown_and_can_retry(self, public_matches):
        with patch.object(auctions, "_fetch", side_effect=[{}, {"sz000721": (tick(), auctions.SOURCE)}]) as fetch:
            with patch.object(auctions, "monotonic", return_value=100):
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
                self.assertEqual(auctions.cached_prices(self.archive, DAY), {})
            with patch.object(auctions, "monotonic", return_value=401):
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 1)
            self.assertEqual(fetch.call_count, 2)
        public_matches.assert_called_once()

    @patch.object(auctions, "_public_matches", return_value=[])
    def test_explicit_retry_bypasses_previous_failure_without_duplicate_fetch(self, public_matches):
        def fetch(day, symbols):
            self.assertEqual(auctions.collect(self.archive, day, ["000721"], retry=True), 0)
            if public_matches.called:
                return {"sz000721": (tick(), auctions.SOURCE)}
            return {}

        with patch.object(auctions, "_fetch", side_effect=fetch) as source, \
                patch.object(auctions, "monotonic", return_value=100):
            self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
            self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
            self.assertEqual(auctions.collect(self.archive, DAY, ["000721"], retry=True), 1)
            self.assertEqual(source.call_count, 2)

    def test_bundled_public_fallback_requires_dated_open_and_actual_match(self):
        cases = {
            "sz000001": ("09:25:00", "100", DAY, "6.07", "sz000001"),
            "sz000002": ("09:30:00", "100", DAY, "6.07", "sz000002"),
            "sz000003": ("09:25:00", "0", DAY, "6.07", "sz000003"),
            "sz000004": ("09:25:00", "100", "2026-12-01", "6.07", "sz000004"),
            "sz000005": ("09:25:00", "100", DAY, "6.08", "sz000005"),
            "sz000006": ("09:25:00", "100", DAY, "6.07", "sz999999"),
            "sh600001": ("09:25:02", "700", DAY, "6.07", "sh600001"),
            "sh600002": ("09:24:59", "100", DAY, "6.07", "sh600002"),
            "sh600003": ("09:26:00", "100", DAY, "6.07", "sh600003"),
        }

        def trades(url, params, raw_dir, label):
            self.assertEqual(params["day"], DAY)
            symbol = params["symbol"]
            clock, volume, *_ = cases[symbol]
            return [{"symbol": symbol, "ticktime": clock, "price": "6.07", "volume": volume}], "market.json"

        def opening(url, params, **kwargs):
            symbol, _, day, end, _, adjust = params["param"].split(",")
            self.assertEqual((day, end, adjust), (DAY, DAY, ""))
            _, _, source_day, price, source_symbol = cases[symbol]
            data = {"code": 0, "data": {source_symbol: {"day": [[source_day, price]]}}}
            return SimpleNamespace(json=lambda: data)

        with patch.object(auctions, "_fetch", side_effect=ImportError("optional connector absent")), \
                patch.object(auctions.intraday_sources, "fetch_json", side_effect=trades), \
                patch.object(auctions.intraday_sources, "fetch_tencent_auction", return_value=([], "")), \
                patch.object(auctions.provider, "_get", side_effect=opening):
            self.assertEqual(auctions.collect(self.archive, DAY, [symbol[2:] for symbol in cases]), 2)
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {"000001": 6.07, "600001": 6.07})
        data = intraday.auction_view(self.archive, DAY, "000001")
        self.assertEqual(data["source"], auctions.PUBLIC_SOURCE)
        self.assertEqual(data["points"], [{"time": "09:25", "price": 6.07, "volume": 100, "amount": 607}])
        data = intraday.auction_view(self.archive, DAY, "600001")
        self.assertEqual(data["source"], auctions.PUBLIC_SOURCE)
        self.assertEqual(data["points"], [{"time": "09:25", "price": 6.07, "volume": 700, "amount": 4249}])

    def test_tencent_backup_only_accepts_the_same_days_first_opening_trade(self):
        correct = "0/09:25:00/4.61/0.00/10/4610/S"
        same_day = DAY.replace("-", "")
        cases = {
            "sz000910": (same_day, [correct], "4.61"),
            "sz000911": ("20261201", [correct], "4.61"),
            "sz000912": (same_day, [correct.replace("09:25", "09:30")], "4.61"),
            "sz000913": (same_day, ["1" + correct[1:]], "4.61"),
            "sz000914": (same_day, [correct, correct], "4.61"),
            "sz000915": (same_day, [correct.replace("/4610/", "/7000/")], "4.61"),
            "sz000916": (same_day, [correct], "4.60"),
        }

        def sources(url, params, raw_dir, label, **kwargs):
            if url == auctions.intraday_sources.AUCTION_URL:
                return [], "sina.json"
            self.assertEqual(url, auctions.intraday_sources.TENCENT_OPENING_TRADE_URL)
            self.assertEqual((params["id"], params["limit"], kwargs["attempts"]), (0, 1, 1))
            date, rows, _ = cases[params["code"]]
            return {"code": 0, "data": {"date": date, "data": rows}}, "tencent.json"

        def opening(url, params, **kwargs):
            symbol = params["param"].split(",")[0]
            data = {"code": 0, "data": {symbol: {"day": [[DAY, cases[symbol][2]]]}}}
            return SimpleNamespace(json=lambda: data)

        with patch.object(auctions, "_fetch", side_effect=ImportError("optional connector absent")), \
                patch.object(auctions.intraday_sources, "fetch_json", side_effect=sources), \
                patch.object(auctions.provider, "_get", side_effect=opening):
            self.assertEqual(auctions.collect(self.archive, DAY, [symbol[2:] for symbol in cases]), 1)
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {"000910": 4.61})
        match = intraday.auction_view(self.archive, DAY, "000910")
        self.assertEqual(match["source"], auctions.TENCENT_SOURCE)
        self.assertEqual(match["points"], [{"time": "09:25", "price": 4.61, "volume": 1000, "amount": 4610}])

    def test_live_tick_needs_same_symbol_dated_bar_and_matching_unadjusted_open(self):
        now = datetime.now(db.TZ)
        day = now.date().isoformat()
        symbol = "sz000721"
        live_tick = SimpleNamespace(is_opening_match=True, time_label="09:25", trade_datetime=None,
                                    price=6.07, price_milli=6070, volume=200)
        factory = MagicMock()
        modules = {"eltdx": SimpleNamespace(TdxClient=factory),
                   "eltdx.exceptions": SimpleNamespace(EltdxError=RuntimeError)}
        with patch.dict("sys.modules", modules):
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

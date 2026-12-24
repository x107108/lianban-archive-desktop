from contextlib import closing
import io
import socket
import struct
import time
from datetime import datetime
from types import SimpleNamespace
from pathlib import Path
from uuid import uuid4
import unittest
import json
from unittest.mock import Mock, patch
import zipfile
import zlib

import database as db
import market_values as mv
import app
import intraday
import intraday_timeline
import provider
import shareholders
import tdx_report_files
from query_cache import QueryCache


class MarketValueTests(unittest.TestCase):
    def tearDown(self):
        mv.free_float_snapshot.cache_clear()

    def test_report_reader_handles_fragmented_compressed_data_and_validates_rows(self):
        rows = ["0|002578|0|0|20261124|0|0|0|0|0|0|50421.20",
                "1|600876|0|0|20261124|0|0|0|0|0|0|15227.47",
                "2|920001|0|0|20261124|0|0|0|0|0|0|100.25",
                "0|000001|0|0|invalid|0|0|0|0|0|0|100",
                "0|000002|0|0|20261124|0|0|0|0|0|0|nan",
                "0|000003|0|0|20261124|0|0|0|0|0|0|-1"]
        rows.extend([rows[0], "1|600111|0|0|20261124|0|0|0|0|0|0|100",
                     "1|600111|0|0|20261124|0|0|0|0|0|0|200", "1|600111|0|0|20261124|0|0|0|0|0|0|100",
                     "0|002222|0|0|20261124|0|0|0|0|0|0|100", "0|002222|0|0|20261123|0|0|0|0|0|0|100"])
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("tdxstat.cfg", "\r\n".join(rows).encode("gb18030"))
        data = archive.getvalue()
        responses = bytearray()
        for chunk in (data[:100], data[100:], b""):
            body = struct.pack("<I", len(chunk)) + chunk
            packed = zlib.compress(body)
            responses.extend(struct.pack("<IIIHH", 0, 0, 0, len(packed), len(body)) + packed)

        def receive(size):
            chunk = bytes(responses[:min(size, 7)])
            del responses[:len(chunk)]
            return chunk

        with patch.object(tdx_report_files.socket, "create_connection") as connect:
            stream = connect.return_value.__enter__.return_value
            stream.recv.side_effect = receive
            parsed = mv._read_tdx_stats("calc.tdx.com.cn", time.monotonic() + 6)
            self.assertEqual(parsed, {(0, "002578"): ("2026-11-24", 50421.2),
                                      (1, "600876"): ("2026-11-24", 15227.47),
                                      (2, "920001"): ("2026-11-24", 100.25)})
            self.assertEqual([struct.unpack_from("<I", call.args[0], 12)[0]
                              for call in stream.sendall.call_args_list], [0, 100, len(data)])

    def test_snapshot_falls_back_and_reuses_one_download_for_all_stocks(self):
        expected = {(0, "002578"): ("2026-11-24", 50421.2)}
        with patch.object(mv, "_read_tdx_stats", side_effect=[socket.timeout(), expected]) as read:
            self.assertEqual(mv.free_float_snapshot(-11), expected)
            self.assertEqual(mv.free_float_snapshot(-11), expected)
            self.assertEqual([c.args[0] for c in read.call_args_list],
                             ["calc.tdx.com.cn", "calc2.tdx.com.cn"])

    def test_unavailable_statistics_keep_other_market_values(self):
        with closing(db.connect(":memory:")) as conn:
            db.save_day(conn, "2026-11-24", [{"code": "002578", "name": "样本", "boards": 1}], "fixture")
            with patch.object(mv, "_read_tdx_stats", side_effect=OSError("offline")), \
                    patch.object(mv, "fetch_valuation", return_value=(5, 4000000000, 3000000000, None)):
                values = mv.stock_view(conn, "002578", "2026-11-24")
                self.assertEqual((values["total"], values["circulating"]), (4000000000, 3000000000))
                self.assertIsNone(values["free_float"])

    def test_future_or_excessive_free_float_is_not_shown(self):
        with closing(db.connect(":memory:")) as conn:
            db.save_day(conn, "2026-11-24", [{"code": "002578", "name": "样本", "boards": 1}], "fixture")
            with patch.object(mv, "fetch_valuation", return_value=(5, 4000000000, 3000000000, None)), \
                    patch.object(mv, "free_float_snapshot") as snapshot:
                for row in (("2026-11-25", 100), ("2026-11-24", 90000)):
                    snapshot.return_value = {(0, "002578"): row}
                    self.assertIsNone(mv.stock_view(conn, "002578", "2026-11-24")["free_float"])

    def test_broken_and_down_details_share_dated_caps_and_disclosures(self):
        archive = Path(__file__).parent / "test-data" / ("other-caps-" + uuid4().hex) / "archive.sqlite3"
        day, code = "2025-11-27", "002786"
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, "2025-11-26", [{"code": code, "name": "样本", "boards": 1}], "fixture")
            db.set_settings(conn, calendar_dates=["2025-11-26", day])
            holders = [{"code": code, "holder_key": str(i), "holder_name": f"股东{i}", "holder_type": "个人",
                        "report_date": "2025-09-30", "holding_ratio": 4.371, "holding_shares": 100} for i in range(10)]
            shareholders.save_batch(conn, [code], {"float": holders})
        stock = {"date": day, "code": code, "name": "样本", "close": 7.89, "boards": 0, "broken_time": None}
        stamp = day + "T15:35:00+08:00"
        with closing(intraday.connect(intraday.store_path(archive))) as minute, minute:
            minute.execute("INSERT INTO free_float_snapshots VALUES (?,?,?,?)",
                           ("2025-11-26", json.dumps({code: 30944.77}), "fixture", stamp))
            minute.execute("INSERT INTO broken_pools VALUES (?,?,?,?,?)",
                           (day, json.dumps([{**stock, "broken_count": 1}]), "fixture", stamp, "fixture"))
        cache = QueryCache(archive)
        cache.put(f"valuation:{code}:{day}", "eastmoney-close-v1", b"[7.89,3910378680,3880785262.5,null]")
        server = SimpleNamespace(db_path=archive, query_cache=cache)
        down = {"status": "ok", "records": [{**stock, "boards": 1}], "source": "fixture", "note": ""}
        with patch("limit_down.snapshot", return_value=down), patch.object(mv, "fetch_daily_market_caps") as fetch:
            for kind in ("broken", "down"):
                row, = app.read_api(server, f"/api/date/limit-{kind}?date={day}")["rows"]
                self.assertAlmostEqual(row["free_float_market_cap"], 7.89 * 30944.77 * 10000)
                self.assertEqual(row["free_float_date"], "2025-11-26")
                self.assertAlmostEqual(row["top10_float_holder_ratio"], 43.71)
            quotes = app.read_api(server, f"/api/date/market-caps?date={day}&codes={code}")["quotes"]
            self.assertEqual(quotes[code], {"close": 7.89, "total_market_cap": 3910378680})
            fetch.assert_not_called()

    def test_background_total_caps_retry_an_old_quote_if_the_price_does_not_match(self):
        day, code = "2026-12-10", "000030"
        cache = Mock()
        key = f"daily-market-cap:{code}:{day}"
        cache.get_many.return_value = {key: b'{"close":3.70,"total_market_cap":6200000000}'}
        right_quote = {code: {"close": 3.71, "total_market_cap": 6380498234.95}}
        with patch.object(db, "now_iso", return_value=day + "T16:00:00+08:00"), \
                patch.object(mv, "fetch_daily_market_caps", side_effect=[
                    {code: {"close": 3.69, "total_market_cap": 6290000000}}, right_quote, right_quote,
                ]):
            self.assertEqual(mv.date_market_caps(day, [code], cache=cache, closes={code: 3.71})["quotes"], {})
            cache.put_many.assert_not_called()
            self.assertEqual(mv.date_market_caps(day, [code], cache=cache, closes={code: 3.71})["quotes"], {})
            cache.put_many.assert_called_once()
            cache.put_many.side_effect = lambda entries, revision: setattr(cache.get_many, "return_value", entries)
            self.assertEqual(mv.date_market_caps(day, [code], cache=cache, closes={code: 3.71})["quotes"], right_quote)

    def test_date_market_caps_accept_only_requested_security_and_dated_finite_values(self):
        day = "2026-12-10"
        base = {"SECUCODE": "000030.SZ", "TRADE_DATE": day + " 00:00:00",
                "CLOSE_PRICE": 3.71, "TOTAL_MARKET_CAP": 6380498234.95}
        self.addCleanup(mv.fetch_daily_market_caps.cache_clear)
        with patch.object(mv.requests, "get") as get:
            get.return_value.json.return_value = {"success": True, "result": {"data": [
                base,
                {**base, "SECUCODE": "002570.SH"},
                {**base, "SECUCODE": "603027.SH", "TRADE_DATE": "2026-12-09"},
                {**base, "SECUCODE": "603391.SH", "TOTAL_MARKET_CAP": float("inf")},
                {**base, "SECUCODE": "600708.SH", "CLOSE_PRICE": True},
                {**base, "SECUCODE": "002146.SZ"},
                {**base, "SECUCODE": "002146.SZ", "TOTAL_MARKET_CAP": 4e9},
                {**base, "SECUCODE": "600001.SH"},
            ]}}
            codes = ("000030", "002570", "603027", "603391", "600708", "002146")
            self.assertEqual(mv.fetch_daily_market_caps(day, codes, -1), {
                "000030": {"close": 3.71, "total_market_cap": 6380498234.95},
            })
            params = get.call_args.kwargs["params"]
            self.assertIn("(TRADE_DATE='2026-12-10')", params["filter"])
            self.assertIn('"002570.SZ"', params["filter"])
            get.assert_called_once()

    def test_daily_market_caps_uses_one_bounded_local_editable_route(self):
        day = "2026-12-10"
        path = f"/api/date/market-caps?date={day}&codes="
        server = SimpleNamespace(db_path=":memory:")
        codes = [f"{i:06d}" for i in range(1, 102)]
        self.assertIsNone(app.read_api(SimpleNamespace(read_only=True), path + "000030"))
        with patch.object(mv, "date_market_caps", return_value={"date": day, "quotes": {}}) as load:
            for invalid in ("", "12345", "000030,60001x", ",".join(codes)):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    app.read_api(server, path + invalid)
            self.assertEqual(app.read_api(server, path + ",".join([*codes[:100], codes[0]])), {"date": day, "quotes": {}})
            load.assert_called_once_with(day, set(codes[:100]), cache=None)

    def test_daily_market_caps_retries_missing_and_reuses_verified_postclose_cache(self):
        folder = Path(__file__).parent / "test-data" / ("daily-market-caps-" + uuid4().hex)
        folder.mkdir(parents=True)
        archive = folder / "archive.sqlite3"
        day, code = "2026-12-10", "000030"
        self.addCleanup(mv.fetch_daily_market_caps.cache_clear)
        with patch.object(db, "now_iso", return_value=day + "T15:30:00+08:00"), \
                patch.object(mv.time, "monotonic", return_value=60) as clock, \
                patch.object(mv.requests, "get") as get:
            get.return_value.json.side_effect = [
                {"success": False},
                {"success": True, "result": {"data": [{
                    "SECUCODE": code + ".SZ", "TRADE_DATE": day, "CLOSE_PRICE": 3.71,
                    "TOTAL_MARKET_CAP": 6380498234.95,
                }]}},
            ]
            with self.assertRaises(ValueError):
                mv.date_market_caps("2026-12-11", [code], cache=QueryCache(archive))
            missing = {"date": day, "quotes": {}}
            self.assertEqual(mv.date_market_caps(day, [code], cache=QueryCache(archive)), missing)
            self.assertEqual(mv.date_market_caps(day, [code], cache=QueryCache(archive)), missing)
            get.assert_called_once()
            clock.return_value = 120
            saved = {"date": day, "quotes": {code: {"close": 3.71, "total_market_cap": 6380498234.95}}}
            self.assertEqual(mv.date_market_caps(day, [code], cache=QueryCache(archive)), saved)
            get.reset_mock()
            clock.return_value = 180
            mv.fetch_daily_market_caps.cache_clear()
            self.assertEqual(mv.date_market_caps(day, [code], cache=QueryCache(archive)), saved)
            get.assert_not_called()

    def test_date_cards_read_total_cap_from_original_archived_pool_without_network(self):
        root = Path(__file__).parent / "test-data" / ("pool-cap-" + uuid4().hex)
        (root / "raw").mkdir(parents=True)
        archive = root / "archive.sqlite3"
        day, code = "2025-11-27", "002578"
        raw_path = root / "raw" / "pool.json"
        stamp = int(datetime.fromisoformat(day + "T09:30:00+08:00").timestamp())
        raw = {"symbol": code + ".SZ", "stock_chi_name": "样本", "limit_up_days": 1,
               "price": 5, "change_percent": 0.1, "first_limit_up": stamp,
               "last_limit_up": stamp, "total_capital": 2e9}
        raw_path.write_text(json.dumps({"code": 20000, "data": [raw]}), encoding="utf-8")
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, day, [{"code": code, "name": "样本", "boards": 1, "close": 5}],
                        provider.SOURCE, raw_path=str(raw_path))
        with closing(intraday.connect(intraday.store_path(archive))) as minute, minute:
            minute.execute("INSERT INTO free_float_snapshots VALUES (?,?,?,?)",
                           (day, json.dumps({code: 20_000}), "fixture", db.now_iso()))
        with patch.object(provider, "_get", side_effect=AssertionError("GET must stay offline")):
            server = SimpleNamespace(db_path=archive)
            data = app.read_api(server, "/api/date?date=" + day)
            self.assertEqual(data["rows"][0]["total_market_cap"], 2e9)
            self.assertEqual(data["rows"][0]["free_float_market_cap"], 1e9)
            self.assertEqual(data["daily_leaders"]["micro"]["rows"][0]["free_float_market_cap"], 1e9)
            with closing(db.connect(archive)) as conn, conn:
                conn.execute("UPDATE events SET close=6 WHERE date=? AND code=?", (day, code))
            self.assertNotIn("total_market_cap", app.read_api(server, "/api/date?date=" + day)["rows"][0])

    def test_verified_history_and_dated_shares_are_reused_after_restart(self):
        root = Path(__file__).parent / "test-data" / ("historical-value-" + uuid4().hex)
        root.mkdir(parents=True)
        archive = root / "archive.sqlite3"
        day, code = "2025-11-27", "002578"
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, day, [{"code": code, "name": "样本", "boards": 1}], "fixture")
            with closing(intraday.connect(intraday.store_path(archive))) as minute, minute:
                minute.execute("INSERT INTO free_float_snapshots VALUES (?,?,?,?)",
                               (day, '{"002578":5000}', "fixture", db.now_iso()))
            with patch.object(mv, "fetch_valuation", side_effect=[(5, 2e9, None, None), (5, 2e9, 1e9, None)]) as quote, \
                 patch.object(mv, "free_float_snapshot") as shares:
                def load():
                    return mv.stock_view(conn, code, day, archive_path=archive, cache=QueryCache(archive))
                self.assertIsNone(load()["circulating"])
                confirmed = load()
                self.assertEqual(load(), confirmed)
                self.assertEqual(confirmed["free_float"], 250000000)
                self.assertEqual(quote.call_count, 2)
                shares.assert_not_called()

    def test_actual_circulating_uses_all_ten_float_ratios_without_rounding(self):
        with closing(db.connect(":memory:")) as conn:
            db.save_day(conn, "2026-11-27", [{"code": "002578", "name": "样本", "boards": 1}], "fixture")
            holders = [{"code": "002578", "holder_key": str(i), "holder_name": f"股东{i}", "holder_type": "个人",
                        "report_date": "2026-09-30", "holding_ratio": 6.1234567, "holding_shares": 100}
                       for i in range(10)]
            shareholders.save_batch(conn, ["002578"], {"float": holders, "total": [{**row, "holding_ratio": 1} for row in holders]})
            with patch.object(mv, "fetch_valuation", return_value=(10, 2e9, 1e9, None)), patch.object(mv, "free_float_snapshot", return_value={}):
                result = mv.stock_view(conn, "002578", "2026-11-27")
                self.assertAlmostEqual(result["actual_circulating"], 1e9 * (1 - 61.234567 / 100))
                self.assertAlmostEqual(result["actual_circulating_holding_ratio"], 61.234567)
                self.assertEqual(result["actual_circulating_report_date"], "2026-09-30")
                self.assertIsNone(result["free_float"], "this metric is independent of the vendor free-float shares")
                for ratio, expected in [(0, 1e9), (10, 0)]:
                    conn.execute("UPDATE stock_shareholders SET holding_ratio=? WHERE scope='float'", (ratio,))
                    self.assertEqual(mv.stock_view(conn, "002578", "2026-11-27")["actual_circulating"], expected)

    def test_actual_circulating_does_not_estimate_from_incomplete_or_future_holders(self):
        cases = ["missing_holder", "missing_ratio", "wrong_report", "future_report", "unverified", "over_100", "no_quote"]
        for case in cases:
            with self.subTest(case=case), closing(db.connect(":memory:")) as conn:
                db.save_day(conn, "2026-11-27", [{"code": "002578", "name": "样本", "boards": 1}], "fixture")
                holders = [{"code": "002578", "holder_key": str(i), "holder_name": f"股东{i}", "holder_type": "个人",
                            "report_date": "2026-09-30", "holding_ratio": 6, "holding_shares": 100} for i in range(10)]
                shareholders.save_batch(conn, ["002578"], {"float": holders})
                if case == "missing_holder":
                    conn.execute("DELETE FROM stock_shareholders WHERE holder_key='0'")
                elif case == "missing_ratio":
                    conn.execute("UPDATE stock_shareholders SET holding_ratio=NULL WHERE holder_key='0'")
                elif case == "wrong_report":
                    conn.execute("UPDATE stock_shareholders SET report_date='2026-06-30' WHERE holder_key='0'")
                elif case == "future_report":
                    conn.execute("UPDATE shareholder_profiles SET report_date='2026-12-31'")
                    conn.execute("UPDATE stock_shareholders SET report_date='2026-12-31'")
                elif case == "unverified":
                    conn.execute("UPDATE shareholder_profiles SET ratio_checked=0")
                elif case == "over_100":
                    conn.execute("UPDATE stock_shareholders SET holding_ratio=11")
                with patch.object(mv, "fetch_valuation", return_value=(10, 2e9, None if case == "no_quote" else 1e9, None)), \
                        patch.object(mv, "free_float_snapshot", return_value={}):
                    self.assertIsNone(mv.stock_view(conn, "002578", "2026-11-27")["actual_circulating"])

    def test_free_float_rank_snapshot_persists_and_avoids_repeated_source_fetches(self):
        root = Path(__file__).parent / "test-data" / ("float-snapshot-" + uuid4().hex)
        root.mkdir(parents=True)
        archive = root / "archive.sqlite3"
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, "2026-11-27", [{"code": "000001", "name": "样本", "boards": 1}], "fixture")
        etag = app.query_etag(archive, "/api/date?date=2026-11-27")
        snapshot = {(0, "000001"): ("2026-11-27", 5000),
                    (1, "600001"): ("2026-11-26", 6000)}
        with patch.object(db, "now_iso", return_value="2026-11-27T16:00:00+08:00"), patch.object(mv, "free_float_snapshot", return_value=snapshot) as fetch:
            mv.collect_free_float_shares(archive, "2026-11-27")
            self.assertTrue(mv.collect_free_float_shares(archive, "2026-11-27")["cached"])
            fetch.assert_called_once()
        self.assertNotEqual(app.query_etag(archive, "/api/date?date=2026-11-27"), etag)
        cached = mv.cached_free_float_shares(archive, "2026-11-27", "2026-11-26")
        self.assertEqual(cached["stocks"]["000001"], {"shares_10k": 5000, "date": "2026-11-27"})
        self.assertEqual(cached["stocks"]["600001"]["date"], "2026-11-26")
        intraday_timeline.cached_seal_times(archive, "2026-11-27")
        mv.cached_free_float_shares(archive, "2026-11-27", "2026-11-26")
        stable_etag = app.query_etag(archive, "/api/date?date=2026-11-27")
        intraday_timeline.cached_seal_times(archive, "2026-11-27")
        mv.cached_free_float_shares(archive, "2026-11-27", "2026-11-26")
        self.assertEqual(app.query_etag(archive, "/api/date?date=2026-11-27"), stable_etag, "reading both caches cannot invalidate the browser ETag")
        self.assertNotIn("000001", mv.cached_free_float_shares(archive, "2026-11-26", "2026-11-25")["stocks"], "future shares never leak into a historical ranking")
        self.assertEqual(mv.cached_free_float_shares(archive, "2026-11-30", "2026-11-28")["stocks"], {}, "overly old shares remain unknown")
        with patch.object(mv, "free_float_snapshot", return_value={}):
            mv.collect_free_float_shares(archive, "2026-11-25")
        self.assertEqual(mv.cached_free_float_shares(archive, "2026-11-27", "2026-11-26"), cached)
        supplement = {(0, "000002"): ("2026-11-27", 1000)}
        with patch.object(db, "now_iso", return_value="2026-11-30T10:30:00+08:00"), patch.object(mv, "free_float_snapshot", return_value=supplement) as fetch:
            self.assertFalse(mv.collect_free_float_shares(archive, "2026-11-30")["cached"])
            fetch.assert_called_once()
        updated = mv.cached_free_float_shares(archive, "2026-11-27", "2026-11-26")["stocks"]
        self.assertEqual(updated["000001"], cached["stocks"]["000001"])
        self.assertEqual(updated["000002"], {"shares_10k": 1000, "date": "2026-11-27"})

    def test_free_float_uses_dated_vendor_shares_and_selected_day_price(self):
        with closing(db.connect(":memory:")) as conn:
            for day in ("2026-11-06", "2026-11-09"):
                db.save_day(conn, day, [{"code": "002578", "name": "样本", "boards": 1}], "fixture")
            row = ("2026-11-06", 50421.2)
            with patch.object(mv, "fetch_valuation", return_value=(5.51, 5171852308.33, 4745005711.11, None)) as fetch, \
                    patch.object(mv, "free_float_snapshot", return_value={(0, "002578"): row}):
                result = mv.stock_view(conn, "002578", "2026-11-09")
                self.assertEqual(fetch.call_args.args[:2], ("002578", "2026-11-09"))
                self.assertEqual(result["free_float"], 2778208120)
                self.assertEqual(result["free_float_date"], "2026-11-06")
                self.assertIsNone(mv.stock_view(conn, "002578", "2026-11-05")["free_float"])
                row = ("2026-11-05", 50421.2)
                mv.free_float_snapshot.return_value = {(0, "002578"): row}
                result = mv.stock_view(conn, "002578", "2026-11-09")
                self.assertEqual(result["circulating"], 4745005711.11)
                self.assertIsNone(result["free_float"])
                fetch.reset_mock()
                read_only = mv.stock_view(conn, "002578", "2026-11-09", refresh=False)
                self.assertIsNone(read_only["total"])
                self.assertIsNone(read_only["actual_circulating"])
                fetch.assert_not_called()

    def test_valuation_does_not_accept_a_different_trade_date(self):
        with patch.object(mv.requests, "get") as get:
            get.return_value.json.return_value = {"success": True, "result": {"data": [{
                "SECUCODE": "002578.SZ", "TRADE_DATE": "2026-11-09", "CLOSE_PRICE": 5.51,
                "TOTAL_MARKET_CAP": 5171852308.33, "NOTLIMITED_MARKETCAP_A": 4745005711.11,
            }]}}
            self.assertEqual(mv.fetch_valuation("002578", "2026-11-06", -1), (None, None, None, None))
            self.assertIn("2026-11-06", get.call_args.kwargs["params"]["filter"])
        mv.fetch_valuation.cache_clear()

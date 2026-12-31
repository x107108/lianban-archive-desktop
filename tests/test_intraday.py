"""Wrong dates, partial sessions, cumulative volumes, offline reads and retries."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from struct import pack
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
import database as db
import intraday as minute
import intraday_comparison
import intraday_timeline
import intraday_sources as sources
import provider
import tdx_minutes
from collect_intraday import collect, fetch_stock


def event(day="2026-10-21"):
    return {"date": day, "code": "600001", "name": "分时测试", "boards": 1, "close": 11, "pct_change": 10}


def complete_points():
    clocks = [f"{total // 60:02}:{total % 60:02}" for total in [*range(570, 691), *range(781, 901)]]
    return [{"time": clock, "price": 11, "average": 10.5, "volume": 100, "amount": 1100} for clock in clocks]


class IntradayTests(unittest.TestCase):
    def setUp(self):
        # Retain test files rather than doing automatic bulk deletion.
        self.root = Path(__file__).parent / "test-data" / ("intraday-" + uuid4().hex)
        self.root.mkdir(parents=True)
        self.path = self.root / "archive.sqlite3"
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, "2026-10-21", [event()], "synthetic")
            db.save_day(conn, "2026-10-20", [event("2026-10-20")], "synthetic")

    def test_read_routes_are_offline_and_do_not_create_a_minute_database(self):
        with patch("requests.get", side_effect=AssertionError("no network on read")):
            result = app.read_api(SimpleNamespace(db_path=self.path), "/api/intraday?date=2026-10-21")
            self.assertEqual((result["total"], result["missing"]), (1, 1))
            self.assertFalse(minute.store_path(self.path).exists())
            detail = app.read_api(SimpleNamespace(db_path=self.path), "/api/intraday/stock?date=2026-10-21&code=600001")
            self.assertEqual((detail["status"], detail["points"]), ("missing", []))
            self.assertFalse(minute.store_path(self.path).exists())

    def test_tdx_minute_intervals_price_volume_lunch_and_opening(self):
        day, code = "2026-10-21", "600001"
        def packet():
            stamp = (2026 - 2004) * 2048 + 1021
            payload = bytearray(pack("<H", 240))
            for index, minute_of_day in enumerate([*range(571, 691), *range(781, 901)]):
                payload.extend(pack("<HH", stamp, minute_of_day))
                # Price deltas in thousandths. First bar opens at 10.50 and closes at 11.
                payload.extend(bytes.fromhex("84a401b407b40700") if not index else bytes(4))
                payload.extend(pack("<ff", 250, 2666))
            return payload

        def response(payload):
            return SimpleNamespace(content=b"{}", raise_for_status=lambda: None, json=lambda: payload)
        auction = [{"symbol": "sh600001", "ticktime": "09:25:00", "price": "10.50", "volume": "100"}]
        raw = packet()
        with (patch("requests.get", side_effect=[response({}), response({}), response(auction)]),
              patch.object(tdx_minutes, "_request", return_value=raw) as quote):
            detail = sources.collect_requested(self.path, day, code)
        self.assertEqual(quote.call_count, 1)
        self.assertEqual(quote.call_args.args[0][12:34], pack("<H6s5HI", 1, b"600001", 7, 1, 0, 240, 0, 20261021))
        self.assertEqual((detail["status"], detail["minute_grid"], len(detail["points"])), ("ok", minute.TDX_MINUTE_GRID, 240))
        self.assertEqual([detail["points"][i]["time"] for i in (0, 119, 120, -1)], ["09:31", "11:30", "13:01", "15:00"])
        self.assertEqual(detail["points"][0]["open_price"], 10.5)
        self.assertEqual(detail["points"][0]["volume"], 250)
        comparison, = intraday_comparison.view(self.path, day, code=code)["rows"]
        self.assertEqual(comparison["points"][0], ["09:31", 11, 1.5])
        with self.assertRaises(ValueError):
            sources.normalize_auction([{**auction[0], "price": "10.6"}], "sh600001", detail["points"])
        with patch.object(tdx_minutes, "_request", return_value=raw):
            with self.assertRaisesRegex(ValueError, "日期"):
                tdx_minutes.stock_minute_bars("sh600001", "2026-10-20")
        with patch.object(tdx_minutes, "_request", return_value=raw[:-1]):
            with self.assertRaisesRegex(ValueError, "不完整"):
                tdx_minutes.stock_minute_bars("sh600001", day)
        with patch.object(tdx_minutes, "_request", return_value=raw):
            from collect_intraday import fetch_tdx_history
            with self.assertRaisesRegex(ValueError, "收盘价"):
                fetch_tdx_history({**event(), "close": 10.99}, self.root)

    def test_complete_partial_duplicate_nan_and_closing_price_checks(self):
        self.assertEqual(minute.validate_points(complete_points(), event())[0], "ok")
        self.assertEqual(minute.validate_points(complete_points()[1:], event())[0], "partial")
        for field, value in (("price", float("nan")), ("volume", -1), ("amount", float("inf")), ("time", "15:30")):
            with self.subTest(field=field):
                points = complete_points()
                points[5][field] = value
                with self.assertRaises(ValueError):
                    minute.validate_points(points, event())
        duplicate = complete_points()
        duplicate.insert(4, deepcopy(duplicate[3]))
        with self.assertRaises(ValueError):
            minute.validate_points(duplicate, event())
        mismatch = complete_points()
        mismatch[-1]["price"] = 12
        with self.assertRaisesRegex(ValueError, "收盘价"):
            minute.validate_points(mismatch, event())

    def test_eastmoney_dates_units_and_per_day_previous_close(self):
        payload = {"rc": 0, "data": {"code": "600001", "preClose": 99, "trends": [
            "2026-10-20 15:00,0,12,12,12,7,8400,12",
            "2026-10-21 15:00,11,11,11,11,3,3300,11",
        ]}}
        points = minute.normalize_eastmoney(payload, event())
        self.assertEqual(len(points), 1)
        self.assertEqual((points[0]["time"], points[0]["volume"]), ("15:00", 300))
        self.assertEqual(minute.previous_close(event()), 10)
        wrong = deepcopy(payload)
        wrong["data"]["code"] = "600002"
        with self.assertRaises(ValueError):
            minute.normalize_eastmoney(wrong, event())
        with self.assertRaises(ValueError):
            minute.normalize_eastmoney(None, event())

    def test_tencent_cumulative_differences_and_after_hours_exclusion(self):
        payload = {"code": 0, "data": {"sh600001": {"data": [{"date": "20261021", "data": [
            "0930 10 2 2000", "0931 11 5 5300", "1500 11 8 8600", "1530 11 9 9700"]}]}}}
        points = minute.normalize_tencent(payload, event())
        self.assertEqual([p["volume"] for p in points], [200, 300, 300])
        self.assertEqual([p["amount"] for p in points], [2000, 3300, 3300])
        self.assertAlmostEqual(points[1]["average"], 10.6)
        with self.assertRaises(ValueError):
            minute.normalize_tencent(payload, event("2026-10-20"))
        payload["data"]["sh600001"]["data"][0]["data"][1] = "0931 11 1 1000"
        with self.assertRaises(ValueError):
            minute.normalize_tencent(payload, event())

    def test_preclose_tencent_placeholder_received_after_close_is_retried(self):
        bars = [f"{p['time'].replace(':', '')} 10 {i} {i * 1000}" for i, p in enumerate(complete_points(), 1)]
        bars[-1] = "1500 10 240 240000"
        quote = [""] * 31
        quote[3], quote[6], quote[30] = "10", "240", "20261021145924"
        payload = {"code": 0, "data": {"sh600001": {"qt": {"sh600001": quote},
                   "data": [{"date": "20261021", "data": bars}]}}}
        with patch.object(minute, "datetime", wraps=datetime) as clock, \
                closing(minute.connect(minute.store_path(self.path))) as conn:
            clock.now.return_value = datetime(2026, 10, 21, 15, 0, 2, tzinfo=db.TZ)
            points = minute.normalize_tencent(payload, event())
            self.assertEqual((len(points), points[-1]["time"]), (240, "14:59"))
            minute.save_session(conn, event(), points, "腾讯财经分时", "live.json")
            self.assertEqual(conn.execute("SELECT status FROM sessions").fetchone()[0], "partial")
            quote[3], quote[6], quote[30] = "11", "245", "20261021150002"
            bars[-1] = "1500 11 245 245500"
            points = minute.normalize_tencent(payload, event())
            self.assertTrue(minute.save_session(conn, event(), points, "腾讯财经分时", "closed.json"))
            self.assertEqual(conn.execute("SELECT status FROM sessions").fetchone()[0], "ok")
            self.assertEqual((points[-1]["price"], points[-1]["volume"]), (11, 500))

    def test_tencent_quote_only_checks_its_own_closing_session(self):
        quote = [""] * 31
        payload = {"code": 0, "data": {"sh600001": {"qt": {"sh600001": quote},
                   "data": [{"date": "20261021", "data": ["1459 11 8 8800", "1500 11 8 8800"]}]}}}
        for stamp, price, volume, last in [
                ("20261021150001", "12", "8", "14:59"),
                ("20261021150001", "11", "10", "14:59"),
                ("20261021150001", "11", "8", "15:00"),  # Genuine flat close.
                ("20261021153000", "11", "10", "15:00"),
                ("20261022145924", "12", "15", "15:00")]:
            with self.subTest(stamp=stamp, price=price, volume=volume):
                quote[3], quote[6], quote[30] = price, volume, stamp
                self.assertEqual(minute.normalize_tencent(payload, event())[-1]["time"], last)

    def test_preclose_clock_keeps_unstamped_final_slot_pending_only_for_today(self):
        with patch.object(minute, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 10, 21, 14, 59, 59, tzinfo=db.TZ)
            points = complete_points()
            self.assertEqual(minute.validate_points(points, event())[0], "partial")
            self.assertEqual(points[-1]["time"], "14:59")
            self.assertEqual(minute.validate_points(complete_points(), event("2026-10-20"))[0], "ok")

    def test_failed_or_partial_retry_preserves_a_complete_session_and_archive(self):
        with closing(db.connect(self.path)) as conn:
            before = [tuple(r) for r in conn.execute("SELECT * FROM events ORDER BY date")]
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            minute.save_session(conn, event(), complete_points(), "synthetic", "test.json")
            self.assertFalse(minute.save_session(conn, event(), complete_points()[1:], "partial", "partial.json"))
            minute.save_error(conn, "2026-10-21", "600001", "temporary outage")
        with patch("requests.get", side_effect=AssertionError("offline")):
            detail = minute.stock_view(self.path, "2026-10-21", "600001")
            self.assertEqual((detail["status"], len(detail["points"])), ("ok", 241))
            summary = minute.overview(self.path)
            self.assertEqual((summary["date"], summary["ready"]), ("2026-10-21", 1))
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(before, [tuple(r) for r in conn.execute("SELECT * FROM events ORDER BY date")])

    def test_invalid_queries_and_non_pool_stock_are_rejected(self):
        for day, code in (("2026-02-30", "600001"), ("2026-10-21", "../x"), ("2026-10-21", "600002")):
            with self.subTest(day=day, code=code), self.assertRaises(ValueError):
                minute.stock_view(self.path, day, code)

    def test_calendar_includes_uncached_trading_days_without_collecting_them(self):
        sources.save_catalog(self.path, [{"code": "600001", "name": "分时测试"}], 1)
        with closing(db.connect(self.path)) as conn:
            db.set_settings(conn, calendar_dates=["2026-10-16", "2026-10-19", "2026-10-20", "2026-10-21", "2099-01-01"])
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            minute.save_session(conn, event(), complete_points(), "synthetic", "cached.json")
        with patch("requests.get", side_effect=AssertionError("calendar browsing must stay offline")), patch.object(minute, "_cached", wraps=minute._cached) as cached:
            result = minute.overview(self.path, "2026-10-19")
        self.assertEqual(result["dates"], ["2026-10-21", "2026-10-20", "2026-10-19", "2026-10-16"])
        self.assertEqual((result["date"], result["ready"], result["missing"]), ("2026-10-19", 0, 1))
        cached.assert_called_once_with(self.path, day="2026-10-19")
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            self.assertEqual([r[0] for r in conn.execute("SELECT DISTINCT date FROM sessions")], ["2026-10-21"])

    def test_non_trading_and_future_dates_do_not_start_collection(self):
        with patch.object(sources, "fetch_json", side_effect=AssertionError("must not collect a non-trading date")) as fetch:
            for day in ("2026-10-18", "2099-01-01"):
                with self.subTest(day=day), self.assertRaisesRegex(ValueError, "交易日历"):
                    minute.overview(self.path, day)
                with self.subTest(day=day), self.assertRaisesRegex(ValueError, "交易日历"):
                    sources.collect_requested(self.path, day, "600001")
            fetch.assert_not_called()
        self.assertFalse(minute.store_path(self.path).exists())

    def test_unavailable_historical_date_reports_actual_source_window(self):
        payload = {"code": 0, "data": {"sh600001": {"data": [
            {"date": "20261020", "data": ["1500 11 1 1100"]},
            {"date": "20261021", "data": ["1500 11 1 1100"]}]}}}
        with self.assertRaisesRegex(ValueError, "未提供 2026-10-19.*2026-10-20 至 2026-10-21"):
            minute.normalize_tencent(payload, event("2026-10-19"))

    def test_current_profile_matches_daily_search_without_recollecting_minutes(self):
        with closing(db.connect(self.path)) as conn:
            db.save_stock_tags(conn, "600001", ["标签甲", "<行业>"], 0)
            db.save_stock_note(conn, "600001", "独立备注\n第二行", 0)
            db.save_blacklist(conn, "600001", "add")
            with conn:
                conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?)",
                             ("600001", "浙江省", "", "", "", "synthetic", db.now_iso()))
            expected = db.date_view(conn, "2026-10-21")["rows"][0]
        for actual in (minute.overview(self.path, "2026-10-21")["rows"][0],
                       minute.stock_view(self.path, "2026-10-21", "600001")["stock"]):
            for field in ("tags", "note", "initials", "registered_province"):
                self.assertEqual(actual[field], expected[field])
        self.assertTrue(minute.stock_view(self.path, "2026-10-21", "600001")["stock"]["blacklisted"])
        self.assertFalse(minute.store_path(self.path).exists())

    def test_collector_skips_complete_data_without_upstream_calls(self):
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            minute.save_session(conn, event(), complete_points(), "synthetic", "test.json")
        sources.save_catalog(self.path, [{"code": "600001", "name": "分时测试"}, {"code": "000001", "name": "非涨停股"}], 2)
        with patch("collect_intraday.fetch_stock", side_effect=AssertionError("must skip")):
            report = collect(self.path, ["2026-10-21"])
        self.assertEqual(report["days"][0]["ready"], 1)
        self.assertEqual(report["days"][0]["total"], 1, "the legacy collector report covers its pool, not the whole main-board directory")

    def test_failed_primary_uses_secondary_and_filters_unrequested_dates(self):
        import requests
        raw_dir = self.root / "raw"
        raw_dir.mkdir()
        bars = [f"{p['time'].replace(':', '')} 11 {i + 1} {(i + 1) * 1100}" for i, p in enumerate(complete_points())]
        payload = {"code": 0, "data": {"sh600001": {"data": [{"date": "20261021", "data": bars}]}}}
        response = SimpleNamespace(content=b"{}", raise_for_status=lambda: None, json=lambda: payload)
        with patch("requests.get", side_effect=[requests.ConnectionError(), requests.ConnectionError(), response]), patch("collect_intraday.time.sleep"):
            results, failures = fetch_stock([event(), event("2026-10-20")], raw_dir)
        self.assertEqual((len(results), results[0][0]["date"], results[0][2]), (1, "2026-10-21", "腾讯财经分时"))
        self.assertEqual({e["date"] for e, _ in failures}, {"2026-10-20"})

    def test_picker_directory_adds_mainboard_and_gem_non_limit_stocks_without_inventing_events(self):
        records = [{"code": code, "name": name} for code, name in [
            ("600001", "分时测试"), ("000001", "非涨停股"), ("300001", "创业样本"),
            ("301001", "创业样本二"), ("301002", "*ST创业样本"),
        ]]
        sources.save_catalog(self.path, records, len(records))
        server = SimpleNamespace(db_path=self.path)
        overview = app.read_api(server, "/api/intraday?date=2026-10-21")
        self.assertCountEqual([row["code"] for row in overview["rows"]], ["000001", "600001", "300001", "301001"])
        self.assertEqual(overview["total"], 4)
        self.assertTrue(overview["catalog_complete"])
        for code in ("000001", "300001", "301001"):
            with self.subTest(code=code):
                stock = app.read_api(server, f"/api/intraday/stock?date=2026-10-21&code={code}")
                self.assertEqual(stock["stock"]["boards"], 0)
                self.assertEqual(stock["stock"]["market"], db.market_for(code))
                self.assertEqual(stock["status"], "missing")
                self.assertTrue(stock["needs_collection"])
        with self.assertRaisesRegex(ValueError, "已剔除 ST"):
            minute.stock_view(self.path, "2026-10-21", "301002")
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)
        with self.assertRaises(ValueError):
            sources.save_catalog(self.path, [{"code": "688001", "name": "科创样本"}], 1)
        with self.assertRaises(ValueError):
            sources.save_catalog(self.path, [{"code": "000001", "name": "缺页"}], 2)
        self.assertEqual(len(minute.catalog(self.path)), len(records))

    def test_catalog_sync_accepts_tencent_mainboard_and_gem_security_types(self):
        mainboard = {f"sz{number:06d}" for number in range(1500)} | {f"sh{number:06d}" for number in range(600000, 601500)}
        gem = {f"sz{number:06d}" for number in [*range(300000, 300500), *range(301000, 301500)]}
        types = {**dict.fromkeys(mainboard, "GP-A"), **dict.fromkeys(gem, "GP-A-CYB"),
                 "sz009999": "GP-A-CYB", "sz301999": "GP-A"}

        def quotes(url, **_):
            lines = []
            for symbol in url.split("q=", 1)[1].split(","):
                if symbol in types:
                    fields = ["51", "分时样本", symbol[2:], *([""] * 27), types[symbol]]
                    lines.append(f'v_{symbol}="{"~".join(fields)}";')
            return SimpleNamespace(text="\n".join(lines) or 'v_pv_none="";', raise_for_status=lambda: None)

        with patch("requests.get", side_effect=quotes):
            result = sources.sync_catalog(self.path)
        expected = {symbol[2:] for symbol in mainboard | gem}
        self.assertEqual(result["total"], len(expected))
        self.assertEqual({row["code"] for row in minute.catalog(self.path)}, expected)

    def test_selected_day_broken_pool_is_cached_and_never_changes_closing_boards(self):
        sources.save_catalog(self.path, [{"code": "600001", "name": "分时测试"}, {"code": "000001", "name": "破板测试"}], 2)
        stamp = lambda clock: int(datetime.fromisoformat(f"2026-10-21T{clock}+08:00").timestamp())
        raw = {"symbol": "000001.SZ", "stock_chi_name": "破板测试", "price": 10.5, "change_percent": .05,
               "limit_up_days": 0, "first_limit_up": stamp("09:40:01"), "last_limit_up": stamp("09:40:01"),
               "last_break_limit_up": stamp("09:41:05"), "break_limit_up_times": 1}
        payload = {"code": 20000, "data": [raw, {**raw, "symbol": "600001.SS"},
                    {**raw, "symbol": "000002.SZ", "stock_chi_name": "*ST测试"}, {**raw, "symbol": "300001.SZ"}]}
        with patch.object(sources, "fetch_json", return_value=(payload, "synthetic.json")) as fetch:
            overview = sources.collect_broken_pool(self.path, "2026-10-21")
            self.assertEqual(fetch.call_args.args[1], {"pool_name": "limit_up_broken", "date": "2026-10-21"})
            sources.collect_broken_pool(self.path, "2026-10-21")
            self.assertEqual(fetch.call_count, 1, "confirmed historical metadata is reused without fetching more dates or minute data")
        rows = {r["code"]: r for r in overview["rows"]}
        self.assertEqual((rows["000001"]["stock_type"], rows["000001"]["boards"], rows["000001"]["status"]), ("broken", 0, "missing"))
        self.assertEqual((rows["600001"]["stock_type"], rows["600001"]["boards"]), ("limit_up", 1), "a confirmed close supersedes a broken snapshot")
        self.assertFalse(overview["broken_pool"]["needs_collection"])
        self.assertTrue(minute.broken_pool_view(self.path, "2026-10-20")["needs_collection"])
        with patch("requests.get", side_effect=AssertionError("GET must stay offline")):
            detail = app.read_api(SimpleNamespace(db_path=self.path), "/api/intraday/stock?date=2026-10-21&code=000001")
            app.read_api(SimpleNamespace(db_path=self.path), "/api/intraday?date=2026-10-21")
        self.assertEqual((detail["stock"]["stock_type"], detail["stock"]["first_time"]), ("broken", "09:40:01"))
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)

    def test_broken_pool_rejects_wrong_days_sealed_rows_and_empty_retries(self):
        sources.save_catalog(self.path, [{"code": "000001", "name": "破板测试"}], 1)
        stamp = int(datetime.fromisoformat("2026-10-21T09:40:01+08:00").timestamp())
        raw = {"symbol": "000001.SZ", "stock_chi_name": "破板测试", "price": 10.5, "change_percent": .05,
               "limit_up_days": 0, "first_limit_up": stamp, "last_limit_up": stamp, "last_break_limit_up": stamp+60, "break_limit_up_times": 1}
        valid = {"code": 20000, "data": [raw]}
        with patch.object(sources, "fetch_json", return_value=(valid, "valid.json")):
            sources.collect_broken_pool(self.path, "2026-10-21")
        cached = minute.broken_pool_view(self.path, "2026-10-21")
        for invalid in ({"code": 20000, "data": []}, {"code": 20000, "data": [{**raw, "first_limit_up": stamp-86400}]},
                        {"code": 20000, "data": [{**raw, "limit_up_days": 1}]}, {"code": 20000, "data": [raw, raw]}):
            with patch("live_pool.minute_refresh_due", return_value=True), patch.object(sources, "fetch_json", return_value=(invalid, "bad.json")):
                with self.assertRaises((ValueError, provider.ProviderError)):
                    sources.collect_broken_pool(self.path, "2026-10-21")
            self.assertEqual(minute.broken_pool_view(self.path, "2026-10-21"), cached, "invalid metadata cannot replace a verified day")

    def test_intraday_uses_dated_names_for_st_filtering_and_new_listings(self):
        rows = [event(), {**event(), "code": "600002", "name": "摘帽测试", "boards": 2},
                {**event(), "code": "600003", "name": " *st 测试 "},
                {**event(), "code": "600004", "name": "新入选主板"},
                {**event(), "code": "300001", "name": "创业板测试"}]
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, "2026-10-21", rows, "synthetic")
            db.save_day(conn, "2026-10-20", [event("2026-10-20"),
                                           {**event("2026-10-20"), "code": "600002", "name": "*ST测试"}], "synthetic")
        sources.save_catalog(self.path, [{"code": "600001", "name": "分时测试"},
                                        {"code": "600002", "name": "*ST目录旧简称"},
                                        {"code": "600003", "name": "当前普通股"},
                                        {"code": "000002", "name": "*ST目录股"}], 4)
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            for row in rows:
                minute.save_session(conn, row, complete_points(), "synthetic", "cached.json")
        overview = minute.overview(self.path, "2026-10-21")
        self.assertEqual([(row["code"], row["name"], row["boards"]) for row in overview["rows"]],
                         [("600001", "分时测试", 1), ("600002", "摘帽测试", 2), ("300001", "创业板测试", 1), ("600004", "新入选主板", 1)])
        self.assertEqual((overview["total"], overview["ready"], overview["missing"]), (4, 4, 0))
        self.assertEqual([row["code"] for row in minute.overview(self.path, "2026-10-20")["rows"]], ["600001", "600003"])
        detail = minute.stock_view(self.path, "2026-10-21", "600002")
        self.assertEqual((detail["stock"]["name"], detail["stock"]["boards"], detail["status"]), ("摘帽测试", 2, "ok"))
        with patch.object(sources, "fetch_json", side_effect=AssertionError("ST must not be collected")) as fetch:
            for day, code in (("2026-10-20", "600002"), ("2026-10-21", "600003"), ("2026-10-21", "000002")):
                with self.subTest(day=day, code=code), self.assertRaisesRegex(ValueError, "已剔除 ST"):
                    minute.stock_view(self.path, day, code)
                with self.subTest(day=day, code=code), self.assertRaisesRegex(ValueError, "已剔除 ST"):
                    sources.collect_requested(self.path, day, code, force=True)
            fetch.assert_not_called()
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 5)
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events WHERE date='2026-10-21'").fetchone()[0], 5)

    def test_archive_picker_includes_gem_and_filters_st_and_star_before_catalog_sync(self):
        rows = [event(), *[{**event(), "code": code, "name": name} for code, name in [
            ("600002", "ST测试"), ("300001", "创业样本"), ("301001", "创业样本二"),
            ("300002", "*ST创业样本"), ("688001", "科创样本"),
        ]]]
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, "2026-10-21", rows, "synthetic")
        overview = minute.overview(self.path, "2026-10-21")
        self.assertFalse(overview["catalog_complete"])
        self.assertCountEqual([row["code"] for row in overview["rows"]], ["600001", "300001", "301001"])
        with self.assertRaisesRegex(ValueError, "已剔除 ST"):
            minute.stock_view(self.path, "2026-10-21", "300002")

    def test_batch_collection_skips_st_by_selected_day_name(self):
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, "2026-10-21", [event(), {**event(), "code": "600002", "name": "*ST当日"},
                        {**event(), "code": "600003", "name": "历史普通股"}], "synthetic")
        sources.save_catalog(self.path, [{"code": "600001", "name": "分时测试"},
                                        {"code": "600002", "name": "当前普通股"},
                                        {"code": "600003", "name": " st 当前股"}], 3)
        with patch("collect_intraday.fetch_stock", return_value=([], [])) as fetch:
            report = collect(self.path, ["2026-10-21"], force=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual({r["code"] for call in fetch.call_args_list for r in call.args[0]}, {"600001", "600003"})
        self.assertEqual(report["days"][0]["total"], 2)

    def test_auction_is_independent_date_checked_match_and_never_copies_0930(self):
        payload = [{"symbol": "sh600001", "ticktime": "09:25:00", "price": "11", "volume": "100"}]
        points = complete_points()
        self.assertEqual(sources.normalize_auction(payload, "sh600001", points)[0]["volume"], 100)
        self.assertEqual(sources.normalize_auction([], "sh600001", points), [])
        payload[0]["price"] = "12"
        with self.assertRaises(ValueError):
            sources.normalize_auction(payload, "sh600001", points)
        payload[0]["price"], payload[0]["volume"] = "11", "10000"
        with self.assertRaises(ValueError):
            sources.normalize_auction(payload, "sh600001", points)

    def test_on_demand_collection_caches_non_limit_stocks_and_reference(self):
        requested_codes = ["000001", "300001", "301001"]
        records = [{"code": code, "name": "非涨停股"} for code in requested_codes]
        sources.save_catalog(self.path, records, len(records))
        bars = [f"{p['time'].replace(':', '')} 11 {i + 1} {(i + 1) * 1100}" for i, p in enumerate(complete_points())]
        for code in requested_codes:
            with self.subTest(code=code):
                symbol = f"sz{code}"
                payload = {"code": 0, "data": {symbol: {"data": [
                    {"date": "20261021", "data": bars}, {"date": "20261020", "data": ["1500 10 100 100000"]},
                ]}}}
                auction = [{"symbol": symbol, "ticktime": "09:25:00", "price": "11", "volume": "100"}]
                def reply(document):
                    return SimpleNamespace(content=b"{}", raise_for_status=lambda: None, json=lambda: document)
                with patch("requests.get", side_effect=[reply(payload), reply(auction)]) as fetch:
                    detail = sources.collect_requested(self.path, "2026-10-21", code)
                    self.assertEqual(fetch.call_count, 2)
                    self.assertEqual(fetch.call_args_list[0].kwargs["params"]["code"], symbol)
                self.assertEqual((detail["status"], detail["previous_close"], len(detail["points"])), ("ok", 10, 241))
                self.assertEqual(detail["auction"]["status"], "match_only")
                self.assertIn("未校正除权", detail["reference_basis"])
                with patch("requests.get", side_effect=AssertionError("cached reads must stay offline")):
                    self.assertEqual(sources.collect_requested(self.path, "2026-10-21", code)["status"], "ok")
        with closing(db.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            self.assertCountEqual([tuple(row) for row in conn.execute("SELECT date, code FROM sessions")],
                                  [("2026-10-21", code) for code in requested_codes],
                                  "other dates in an upstream response are not written to the cache")

    def test_failed_auction_does_not_destroy_complete_minutes(self):
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            minute.save_session(conn, event(), complete_points(), "synthetic", "existing.json")
        with patch.object(sources, "fetch_json", side_effect=ValueError("unavailable")):
            detail = sources.collect_requested(self.path, "2026-10-21", "600001")
        self.assertEqual((detail["status"], len(detail["points"])), ("ok", 241))
        self.assertEqual(detail["auction"]["points"], [])
        self.assertEqual(detail["auction"]["status"], "unavailable")


    def test_tencent_whole_lot_snapshot_keeps_exact_auction_and_clears_retry(self):
        day, code = "2026-10-21", "600001"
        points = complete_points()
        points[0].update(price=10.25, volume=7000600, amount=71756150, average=10.25)
        with closing(minute.connect(minute.store_path(self.path))) as conn, conn:
            minute.save_session(conn, event(), points, "腾讯财经分时", "existing.json")
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, "failed", "[]", "ValueError", "新浪财经", db.now_iso(), "old.json"))
        self.assertTrue(intraday_timeline.timeline(self.path, day)["jobs"][0]["auction_only"])
        match = [{"symbol": "sh600001", "ticktime": "09:25:00", "price": "10.250", "volume": "7000650"}]
        with patch.object(sources, "fetch_json", return_value=(match, "match.json")) as fetch:
            detail = sources.collect_requested(self.path, day, code)
            self.assertEqual(detail["auction"]["status"], "match_only")
            self.assertTrue(detail["auction"]["rounded_opening"])
            auction = detail["auction"]["points"][0]
            self.assertEqual((auction["volume"], auction["amount"]), (7000650, 71756662.5))
            self.assertEqual(detail["points"], points)
            self.assertFalse(detail["needs_collection"])
            sources.collect_requested(self.path, day, code)
            fetch.assert_called_once()
        self.assertEqual(intraday_timeline.timeline(self.path, day)["jobs"], [])
        comparison = intraday_comparison.view(self.path, day, code=code)
        self.assertEqual(comparison["rows"][0]["points"][0], ["09:30", 10.25, 0])

    def test_tencent_whole_lot_exception_rejects_conflicting_auction_evidence(self):
        for source, amount, price, volume in [
                ("东方财富分时", 71756150, 10.25, 7000650),
                ("腾讯财经分时", 71756150, 10.26, 7000650),
                ("腾讯财经分时", 71756150, 10.25, 7000700),
                ("腾讯财经分时", 71756000, 10.25, 7000650)]:
            with self.subTest(source=source, amount=amount, price=price, volume=volume):
                points = complete_points()
                points[0].update(price=10.25, volume=7000600, amount=amount, average=10.25)
                with closing(minute.connect(minute.store_path(self.path))) as conn:
                    minute.save_session(conn, event(), points, source, "existing.json")
                match = [{"symbol": "sh600001", "ticktime": "09:25:00", "price": price, "volume": volume}]
                with patch.object(sources, "fetch_json", return_value=(match, "match.json")):
                    detail = sources.collect_requested(self.path, "2026-10-21", "600001")
                self.assertEqual(detail["auction"]["points"], [])
                self.assertTrue(detail["auction"]["retryable"])

    def test_old_auction_timeout_retries_but_a_verified_empty_response_does_not_loop(self):
        day, code = "2026-10-21", "600001"
        with closing(minute.connect(minute.store_path(self.path))) as conn, conn:
            minute.save_session(conn, event(), complete_points(), "synthetic", "existing.json")
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, "unavailable", "[]", "竞价暂不可用：ReadTimeout", "新浪财经", db.now_iso(), ""))
        self.assertTrue(minute.stock_view(self.path, day, code)["needs_collection"])
        with patch.object(sources, "fetch_json", return_value=([], "empty.json")) as fetch:
            detail = sources.collect_requested(self.path, day, code)
            self.assertFalse(detail["needs_collection"])
            self.assertEqual(detail["auction"]["points"], [])
            sources.collect_requested(self.path, day, code)
            fetch.assert_called_once()

    def test_halted_stock_is_not_counted_or_collected_as_missing(self):
        day, code = "2026-10-21", "000002"
        sources.save_catalog(self.path, [{"code": code, "name": "停牌样例"}], 1)
        with closing(db.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO verified_suspension_days VALUES (?,?,?,?)", (day, code, "测试", db.now_iso()))
        with patch("collect_intraday.fetch_stock") as fetch:
            result = sources.collect_requested(self.path, day, code)
            self.assertEqual((result["status"], result["needs_collection"]), ("halted", False))
            self.assertIsNone(sources.ensure_minutes(self.path, day, result["stock"]))
            fetch.assert_not_called()
        overview = minute.overview(self.path, day)
        self.assertEqual((overview["halted"], overview["missing"]), (1, 1))

    def test_viewed_historical_non_limit_stock_upgrades_its_partial_session(self):
        day, code = "2026-10-21", "002786"
        sources.save_catalog(self.path, [{"code": code, "name": "非涨停股"}], 1)
        partial = {"date": day, "code": code, "boards": 0, "previous_close": 10, "reference_basis": "已核实的昨收"}
        with closing(minute.connect(minute.store_path(self.path))) as conn, conn:
            with patch.object(db, "now_iso", return_value=f"{day}T09:54:00+08:00"):
                minute.save_session(conn, partial, complete_points()[:25], "腾讯财经分时", "partial.json")
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, "unavailable", "[]", "", "", "", ""))
        cached = minute.stock_view(self.path, day, code, include_live=True)
        self.assertEqual((cached["status"], len(cached["points"]), cached["needs_collection"]), ("partial", 25, True))
        bars = [f"{p['time'].replace(':', '')} 11 {i + 1} {(i + 1) * 1100}" for i, p in enumerate(complete_points())]
        data = {"code": 0, "data": {"sz002786": {"data": [{"date": "20261021", "data": bars}]}}}
        response = SimpleNamespace(content=b"{}", raise_for_status=lambda: None, json=lambda: data)
        with patch("requests.get", return_value=response) as fetch:
            updated = sources.collect_requested(self.path, day, code)
            self.assertEqual(fetch.call_args.args[0], minute.TENCENT_URL)
            fetch.assert_called_once()
        self.assertEqual((updated["status"], updated["points"][-1]["time"], len(updated["points"])), ("ok", "15:00", 241))
        self.assertEqual((updated["previous_close"], updated["needs_collection"]), (10, False))

    def test_viewed_historical_retry_keeps_previous_data_and_throttles_failures(self):
        day, code = "2026-10-21", "600001"
        points = complete_points()[:25]
        with closing(minute.connect(minute.store_path(self.path))) as conn, conn:
            with patch.object(db, "now_iso", return_value=f"{day}T09:54:00+08:00"):
                minute.save_session(conn, event(), points, "existing", "partial.json")
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, "unavailable", "[]", "", "", "", ""))
        with patch("collect_intraday.fetch_stock", return_value=([], [(event(), "来源暂不可用")])) as fetch:
            detail = sources.collect_requested(self.path, day, code)
            self.assertEqual(sources.collect_requested(self.path, day, code), detail)
            fetch.assert_called_once()
        self.assertEqual((detail["status"], len(detail["points"]), detail["needs_collection"]), ("partial", 25, True))
        self.assertIn("来源暂不可用", detail["refresh_error"])

    def test_background_backfill_uses_secondary_source_for_incomplete_closing_series(self):
        day, code = "2026-10-21", "600001"
        points = complete_points()
        partial = [point for point in points if point["time"] < "11:30"] + [{**points[120], "time": "13:00"}]
        with closing(minute.connect(minute.store_path(self.path))) as conn:
            minute.save_session(conn, event(), partial, "synthetic", "existing.json")
        tencent = {"code": 0, "data": {"sh600001": {"data": [{"date": "20261021", "data": ["0930 11 1 1100"]}]}}}
        eastmoney = {"rc": 0, "data": {"code": code, "trends": [
            f"{day} {point['time']},11,11,11,11,1,1100,11" for point in points
        ]}}
        def response(payload):
            return SimpleNamespace(content=b"{}", raise_for_status=lambda: None, json=lambda: payload)
        with patch("requests.get", side_effect=[response(tencent), response(eastmoney), response([])]) as fetch:
            detail = sources.collect_requested(self.path, day, code, backfill=True)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [minute.TENCENT_URL, minute.EASTMONEY_URL, sources.AUCTION_URL])
        self.assertEqual((detail["status"], len(detail["points"]), detail["source"]), ("ok", 241, "东方财富分时"))
        with patch("requests.get", side_effect=AssertionError("complete series must not be fetched again")):
            self.assertEqual(sources.collect_requested(self.path, day, code, backfill=True)["status"], "ok")

    def test_background_backfill_records_failed_improvement_without_shrinking_cache(self):
        day, code = "2026-10-21", "600001"
        points = complete_points()[:30]
        with closing(minute.connect(minute.store_path(self.path))) as conn, conn:
            minute.save_session(conn, event(), points, "synthetic", "existing.json")
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", (day, code, "unavailable", "[]", "", "", "", ""))
        result = (event(), points[:20], "synthetic", "truncated.json")
        with patch("collect_intraday.fetch_stock", return_value=([result], [])):
            detail = sources.collect_requested(self.path, day, code, backfill=True)
        self.assertEqual([point["time"] for point in detail["points"]], [point["time"] for point in points])
        self.assertIn("保留已有数据", detail["refresh_error"])


if __name__ == "__main__":
    unittest.main()

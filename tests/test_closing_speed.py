from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import unittest

import app
import closing_speed as speed
import database as db
import live_pool
import provider
import public_market

DAY = "2026-11-27"


@contextmanager
def local_clock(when):
    with patch.object(speed, "datetime", wraps=datetime) as clock, patch("intraday.datetime", clock), \
         patch.object(live_pool, "datetime", clock), patch.object(db, "datetime", clock):
        clock.now.return_value = when
        yield clock


PRICES = {"start_price": 3.29, "close": 3.4}


def directory(*members):
    return {code: {"code": code, "name": name, "symbol": public_market.a_share_symbol(code)}
            for code, name in members}


@contextmanager
def source(days):
    with patch.object(public_market, "stock_directory", side_effect=days.__getitem__) as members, \
            patch.object(public_market, "minute_dates", return_value={day.replace("-", "") for day in days}), \
            patch.object(public_market, "historical_minutes_available", return_value=False), \
            patch.object(public_market, "close_prices", return_value=PRICES) as quote:
        yield members, quote


class ClosingSpeedTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parent / "test-data" / ("closing-speed-" + uuid4().hex)
        root.mkdir(parents=True)
        self.archive = root / "archive.sqlite3"
        self.conn = db.connect(self.archive)
        db.save_day(self.conn, DAY, [{"code": "000001", "name": "样本首板", "boards": 1}], "fixture")

    def tearDown(self):
        self.conn.close()

    def test_one_marketwide_rank_uses_cached_quotes_independently_of_the_limit_up_pool(self):
        stocks = {}
        archive_rows = []
        for code, name, boards, price, finish in [
                ("000850", "华茂股份", 0, 3.29, 3.4), ("603385", "惠达卫浴", 2, 4.24, 4.31),
                ("603948", "建业股份", 1, 20.9, 21.2), ("000777", "普通样本", 0, 10, 10.1),
                ("000003", "缺失样本", 1, None, None)]:
            stocks[code] = {"code": code, "name": name}
            if price is not None:
                stocks[code].update(start_price=price, close=finish)
            if boards:
                archive_rows.append({"code": code, "name": name, "boards": boards, "close": finish, "first_time": "09:42:00"})
        db.save_day(self.conn, DAY, archive_rows, "fixture")
        # The collector may know a stock that has never appeared in the limit-up archive.
        with self.conn:
            self.conn.execute("INSERT INTO stocks VALUES (?,?,?,?)", ("000850", "华茂股份", db.market_for("000850"), DAY))
        db.save_stock_tags(self.conn, "000850", ["纺织"], 0)
        db.save_stock_note(self.conn, "000850", "尾盘备注", 0)
        db.save_blacklist(self.conn, "000850", "add")
        with self.conn:
            self.conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?)", ("000850", "安徽省", "", "", "", "fixture", db.now_iso()))
            self.conn.execute("INSERT INTO convertible_bonds VALUES (?,?,?,?,?,?)", ("123001", "000850", "样本转债", "2026-01-01", None, "2030-01-01"))
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "partial", "stocks": stocks})
        before = app.query_etag(self.archive, "/api/date?date=" + DAY)
        server = SimpleNamespace(db_path=self.archive, read_only=True)
        result = app.read_api(server, f"/api/date?date={DAY}&sector=0")
        leaders = result["daily_leaders"]
        ranked = leaders["tail"]
        self.assertEqual([r["code"] for r in ranked["rows"]], ["000850", "603385", "603948"])
        self.assertNotIn("000850", {r["code"] for r in result["rows"]})
        self.assertNotIn("tail", leaders["consecutive"])
        self.assertTrue(ranked["rows"][0]["archived"], "a catalog entry can open stock details without any limit-up event")
        self.assertIsNone(ranked["rows"][0].get("first_time"))
        self.assertEqual(ranked["rows"][0]["market"], "深市主板")
        self.assertEqual(ranked["rows"][0]["tags"], ["纺织"])
        self.assertEqual(ranked["rows"][0]["note"], "尾盘备注")
        self.assertEqual(ranked["rows"][0]["registered_province"], "安徽省")
        self.assertEqual(ranked["rows"][0]["initials"], "HMGF")
        self.assertTrue(ranked["rows"][0]["blacklisted"])
        self.assertTrue(ranked["rows"][0]["has_convertible_bond"])
        self.assertEqual(ranked["rows"][0]["date"], DAY)
        self.assertEqual((ranked["rows"][1]["boards"], ranked["rows"][1]["first_time"]), (2, "09:42:00"))
        self.assertEqual((ranked["covered"], ranked["total"], ranked["missing"]), (4, 5, 1))
        self.assertEqual(ranked["status"], "partial")
        self.assertFalse(ranked["needs_collection"], "incomplete historical sources do not refetch on every page reload")
        filtered = app.read_api(server, f"/api/date?date={DAY}&sector=0&market=sh&boards=3&min_boards=2&exclude_st=1&exclude_gem=1&q=000003")
        self.assertEqual(filtered["rows"], [])
        self.assertEqual(filtered["daily_leaders"]["tail"]["rows"], ranked["rows"])
        self.assertEqual(app.query_etag(self.archive, "/api/date?date=" + DAY), before)
        stocks["000851"] = {"code": "000851", "name": "同涨速样本", "start_price": 23.03, "close": 23.8}
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "partial", "stocks": stocks})
        tied = app.read_api(server, f"/api/date?date={DAY}&sector=0")["daily_leaders"]["tail"]["rows"]
        self.assertEqual([r["code"] for r in tied[:2]], ["000850", "000851"])
        self.assertEqual(tied[0]["closing_speed_pct"], tied[1]["closing_speed_pct"], "scaled prices have exactly the same rate before the code tie-break")
        self.assertFalse(tied[1]["archived"], "a snapshot-only stock still ranks even before it can open a local profile")

        cached_day = "2026-11-26"
        speed.save(self.archive, cached_day, {"scope": speed.SCOPE, "status": "partial", "stocks": stocks})
        without_archive = app.read_api(server, f"/api/date?date={cached_day}&sector=0")
        self.assertEqual(without_archive["data_status"], "missing")
        self.assertEqual([r["code"] for r in without_archive["daily_leaders"]["tail"]["rows"]], ["000850", "000851", "603385"])

    def test_home_filters_apply_before_ranking_and_coverage_on_one_shared_cache(self):
        stocks = {}
        for code, name, close in [
                ("300002", "*ST创业样本", 15), ("000002", "ST主板样本", 14),
                ("301001", "创业样本", 13), ("688001", "科创样本", 12),
                ("920001", "北交样本", 11), ("000850", "主板样本", 10.5),
                ("300077", "缺分时创业样本", None), ("600099", "*ST缺分时", None),
                ("600088", "缺分时主板样本", None)]:
            stocks[code] = {"code": code, "name": name}
            if close is not None:
                stocks[code].update(start_price=10, close=close)
        snapshot = {"scope": speed.SCOPE, "status": "partial", "stocks": stocks}
        speed.save(self.archive, DAY, snapshot)
        server = SimpleNamespace(db_path=self.archive, read_only=True)
        base = f"/api/date?date={DAY}&sector=0"
        for st, gem, expected, coverage in [
                (0, 0, ["300002", "000002", "301001"], (6, 9, 3)),
                (1, 0, ["301001", "688001", "920001"], (4, 6, 2)),
                (0, 1, ["000002", "688001", "920001"], (4, 6, 2)),
                (1, 1, ["688001", "920001", "000850"], (3, 4, 1))]:
            with self.subTest(exclude_st=st, exclude_gem=gem):
                rank = app.read_api(server, f"{base}&exclude_st={st}&exclude_gem={gem}")["daily_leaders"]["tail"]
                self.assertEqual([row["code"] for row in rank["rows"]], expected)
                self.assertEqual((rank["covered"], rank["total"], rank["missing"]), coverage)
                self.assertFalse(rank["needs_collection"], "changing a display filter must not schedule another scan")
        default = app.read_api(server, base)["daily_leaders"]["tail"]
        self.assertEqual([row["code"] for row in default["rows"]], ["300002", "000002", "301001"])
        screened = app.read_api(server, base + "&exclude_st=1&exclude_gem=1&exclude_bse=1")["daily_leaders"]["tail"]
        self.assertEqual([row["code"] for row in screened["rows"]], ["688001", "000850"])
        self.assertEqual((screened["covered"], screened["total"], screened["missing"]), (2, 3, 1))
        screened = app.read_api(server, base + "&exclude_st=1&exclude_gem=1&exclude_star=1")["daily_leaders"]["tail"]
        self.assertEqual([row["code"] for row in screened["rows"]], ["920001", "000850"])
        self.assertEqual((screened["covered"], screened["total"], screened["missing"]), (2, 3, 1))
        self.assertEqual(speed.cached(self.archive, DAY), snapshot)

    def test_risk_names_and_coverage_use_each_sessions_dated_directory(self):
        today = "2026-12-01"
        close = datetime(2026, 12, 1, 15, 10, tzinfo=db.TZ)
        db.save_day(self.conn, DAY, [{"code": "000001", "name": "样本首板", "boards": 1},
                                    {"code": "830799", "name": "历史旧代码", "boards": 1}], "fixture")
        dated = {today: directory(("000001", "*ST新名称")),
                 DAY: directory(("000001", "样本首板"), ("830799", "历史旧代码"))}
        with local_clock(close), source(dated) as (members, quote):
            speed.collect(self.archive, today)
            speed.collect(self.archive, DAY)
            current = speed.view(self.conn, self.archive, today)
            self.assertEqual([row["name"] for row in current["rows"]], ["*ST新名称"])
            self.assertEqual(current["total"], 1, "a retired code from a previous session must not inflate today's coverage")
            self.assertEqual(speed.view(self.conn, self.archive, today, exclude_st=True)["total"], 0)
            historical = speed.view(self.conn, self.archive, DAY, exclude_st=True)
            self.assertEqual([row["name"] for row in historical["rows"]], ["样本首板", "历史旧代码"])
            self.assertEqual(historical["total"], 2)
            self.assertEqual([call.args for call in members.call_args_list], [(today,), (DAY,)])
            self.assertCountEqual([call.args for call in quote.call_args_list],
                                  [("sz000001", today), ("sz000001", DAY), ("bj830799", DAY)])

    def test_next_day_backfill_preserves_session_directory_and_only_fetches_missing_quote(self):
        close = datetime(2026, 12, 1, 15, 0, tzinfo=db.TZ)
        day = close.date().isoformat()
        db.save_day(self.conn, DAY, [{"code": "000001", "name": "摘戴帽前旧名", "boards": 1},
                                    {"code": "830799", "name": "已退市旧股", "boards": 1}], "fixture")
        dated = {day: directory(("000001", "*ST当日名"), ("301001", "当日正常股"))}
        with local_clock(close) as clock, source(dated) as (members, quote):
            def initial_price(symbol, _):
                if symbol == "sz000001":
                    raise ValueError("当天缺分时")
                return PRICES

            quote.side_effect = initial_price
            partial = speed.collect(self.archive, day)
            self.assertEqual((partial["catalog_as_of"], partial["status"]), (day, "partial"))
            self.assertCountEqual([call.args for call in quote.call_args_list],
                                  [("sz000001", day), ("sz301001", day)])

            clock.now.return_value = close + timedelta(days=1)
            members.reset_mock()
            quote.reset_mock(side_effect=True)
            complete = speed.collect(self.archive, day)
            members.assert_not_called()
            quote.assert_called_once_with("sz000001", day)
            self.assertEqual((complete["catalog_as_of"], complete["status"]), (day, "ok"))
            self.assertEqual({code: row["name"] for code, row in complete["stocks"].items()},
                             {"000001": "*ST当日名", "301001": "当日正常股"})
            self.assertEqual(complete["stocks"]["301001"], partial["stocks"]["301001"])
            filtered = speed.view(self.conn, self.archive, day, exclude_st=True)
            self.assertEqual([row["code"] for row in filtered["rows"]], ["301001"])
            self.assertEqual((filtered["covered"], filtered["total"]), (1, 1))

    def test_only_rising_prices_rank_and_all_observed_pairs_count_as_covered(self):
        quotes = {
            "000001": {"start_price": 300, "close": 300.01},
            "000002": {"start_price": 10, "close": 10},
            "000003": {"start_price": 10, "close": 9.99},
            "000004": {"error": "缺少分时"},
        }
        stocks = {code: {"code": code, "name": f"样本{code}", **quote} for code, quote in quotes.items()}
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "partial", "stocks": stocks})
        partial = speed.view(self.conn, self.archive, DAY)
        self.assertEqual([row["code"] for row in partial["rows"]], ["000001"])
        self.assertAlmostEqual(partial["rows"][0]["closing_speed_pct"], 1 / 300)
        self.assertEqual((partial["covered"], partial["missing"], partial["total"]), (3, 1, 4))

        known_flat_or_lower = {code: stocks[code] for code in ("000002", "000003")}
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "ok", "stocks": known_flat_or_lower})
        complete = speed.view(self.conn, self.archive, DAY)
        self.assertEqual(complete["rows"], [])
        self.assertEqual((complete["covered"], complete["missing"], complete["total"]), (2, 0, 2))

        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "error", "stocks": stocks, "error": "数据源暂未响应"})
        errored = speed.view(self.conn, self.archive, DAY)
        self.assertEqual(errored["status"], "error")
        self.assertEqual(errored["error"], "数据源暂未响应")
        self.assertEqual(errored["rows"], partial["rows"], "errors retain previously verified gains")
        self.assertFalse(errored["needs_collection"])

    def test_collection_retains_successes_retries_only_missing_and_then_stays_cached(self):
        db.save_day(self.conn, DAY, [{"code": code, "name": name, "boards": 1} for code, name in [
            ("000001", "样本首板"), ("830799", "历史北交样本"), ("900911", "沪市B股样本"),
            ("159919", "ETF样本")]], "fixture")
        dated = {DAY: directory(
            ("000001", "样本首板"), ("000850", "华茂股份"), ("603385", "惠达卫浴"),
            ("000002", "*ST样本"), ("300001", "创业样本"), ("688001", "科创样本"),
            ("920001", "北交样本"), ("830799", "历史北交样本"),
        )}
        with source(dated) as (members, quote):
            def initial_price(symbol, _):
                if symbol == "sh603385":
                    raise ValueError("分时日期不符")
                return PRICES

            quote.side_effect = initial_price
            first = speed.collect(self.archive, DAY)
            self.assertEqual(first["status"], "partial")
            self.assertIn("start_price", first["stocks"]["000850"])
            self.assertNotIn("start_price", first["stocks"]["603385"])
            self.assertIn("830799", first["stocks"], "the requested date's directory still includes an old listing")
            a_shares = {"sz000001", "sz000850", "sh603385", "sz000002", "sz300001", "sh688001", "bj920001", "bj830799"}
            self.assertCountEqual([call.args[0] for call in quote.call_args_list], a_shares)
            self.assertEqual(set(first["stocks"]), {symbol[2:] for symbol in a_shares})
            self.assertEqual(first["scope"], speed.SCOPE)
            quote.reset_mock(side_effect=True)
            complete = speed.collect(self.archive, DAY)
            self.assertEqual(complete["status"], "ok")
            quote.assert_called_once_with("sh603385", DAY)
            quote.reset_mock()
            self.assertEqual(speed.collect(self.archive, DAY)["status"], "ok")
            quote.assert_not_called()
            members.assert_called_once_with(DAY)

    def test_existing_ok_and_settled_partial_snapshots_expand_without_refetching_confirmed_prices(self):
        dated = {DAY: directory(("000850", "已缓存样本"), ("301001", "创业新增"),
                                ("000002", "ST新增"), ("000001", "样本首板"))}
        verified = {"code": "000850", "symbol": "sz000850", "name": "已缓存样本", "start_price": 7.19, "close": 7.83}
        close = datetime(2026, 11, 27, 15, 15, tzinfo=db.TZ)
        for old_status in ("ok", "partial"):
            with self.subTest(old_status=old_status), local_clock(close), source(dated) as (members, quote):
                old_stocks = {
                    "000850": verified,
                    "510300": {"code": "510300", "symbol": "sh510300", "name": "旧ETF样本", "start_price": 1, "close": 2},
                }
                if old_status == "partial":
                    old_stocks["000001"] = {"code": "000001", "symbol": "sz000001", "name": "样本首板", "error": "旧缺口"}
                speed.save(self.archive, DAY, {"status": old_status, "attempts": 3, "fetched_at": close.isoformat(), "stocks": old_stocks})
                before = speed.view(self.conn, self.archive, DAY)
                self.assertTrue(before["needs_collection"])
                self.assertTrue(before["scope_pending"])
                self.assertEqual(before["status"], "partial")
                self.assertEqual([row["code"] for row in before["rows"]], ["000850"])

                collector = speed.Collector(self.archive)
                if old_status == "ok":
                    self.assertEqual(collector.start(DAY)["status"], "collecting")
                else:
                    collector.check_scheduled()
                collector.wait()
                expanded = speed.cached(self.archive, DAY)
                self.assertEqual((expanded["status"], expanded["scope"], expanded["attempts"]), ("ok", speed.SCOPE, 1))
                self.assertEqual(expanded["stocks"]["000850"], verified)
                self.assertNotIn("510300", expanded["stocks"])
                self.assertFalse(speed.view(self.conn, self.archive, DAY)["scope_pending"])
                self.assertCountEqual([call.args for call in quote.call_args_list],
                                      [(symbol, DAY) for symbol in ("sz000001", "sz301001", "sz000002")])
                members.reset_mock()
                self.assertEqual(collector.start(DAY)["status"], "ok")
                collector.check_scheduled()
                collector.wait()
                members.assert_not_called()

    def test_restart_rechecks_only_unverified_minute_prices_from_the_legacy_cache(self):
        stocks = directory(("000850", "华茂股份"), ("000001", "样本首板"))
        stocks["000850"].update(start_price=3.29, close=3.29, source="腾讯财经分时")
        stocks["000001"].update(start_price=10, close=11, source="腾讯财经分时",
                                minute_checked_at=DAY + "T15:05:00+08:00")
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "ok", "stocks": stocks,
                                      "fetched_at": DAY + "T15:00:01+08:00", "catalog_as_of": DAY})
        early = speed.cached(self.archive, DAY)
        self.assertEqual(early["status"], "partial")
        self.assertNotIn("start_price", early["stocks"]["000850"])
        with local_clock(datetime.fromisoformat(DAY + "T15:06:00+08:00")), source({DAY: stocks}) as (members, quote):
            collector = speed.Collector(self.archive)
            collector.check_scheduled()
            collector.wait()
            members.assert_not_called()
            quote.assert_called_once_with("sz000850", DAY)
        settled = speed.cached(self.archive, DAY)
        self.assertEqual(settled["status"], "ok")
        self.assertEqual(settled["stocks"]["000850"]["close"], 3.4)
        self.assertEqual(settled["stocks"]["000001"]["close"], 11)

    def test_expired_source_window_keeps_confirmed_same_day_prices(self):
        dated = directory(("000001", "已确认样本"), ("301001", "缺失样本"))
        dated["000001"].update(PRICES)
        speed.save(self.archive, DAY, {
            "scope": speed.SCOPE, "status": "partial", "catalog_as_of": DAY, "stocks": dated,
        })
        with source({DAY: dated}) as (members, quote), \
                patch.object(public_market, "minute_dates", return_value={"20261201", "20261202"}):
            retained = speed.collect(self.archive, DAY)
        quote.assert_not_called()
        members.assert_not_called()
        self.assertEqual((retained["status"], retained["outside_source_window"]), ("partial", True))
        self.assertIn("回看范围", retained["error"])
        self.assertEqual(retained["stocks"], dated)
        visible = speed.view(self.conn, self.archive, DAY)
        self.assertEqual([row["code"] for row in visible["rows"]], ["000001"])
        self.assertEqual((visible["covered"], visible["total"]), (1, 2))

    def test_historical_source_covers_earlier_dates_and_matches_known_close(self):
        dated = directory(("000001", "历史样本"), ("301001", "收盘不符"))
        dated["000001"]["reference_close"] = PRICES["close"]
        dated["301001"]["reference_close"] = PRICES["close"] + .01
        with source({DAY: dated}) as (_, quote), \
                patch.object(public_market, "historical_minutes_available", return_value=True) as available, \
                patch.object(public_market, "minute_dates") as recent:
            historical = speed.collect(self.archive, DAY)
        available.assert_called_once_with(DAY)
        recent.assert_not_called()
        self.assertCountEqual([call.args for call in quote.call_args_list], [("sz000001", DAY), ("sz301001", DAY)])
        self.assertEqual((historical["status"], historical["outside_source_window"]), ("partial", False))
        self.assertEqual(historical["stocks"]["000001"]["close"], PRICES["close"])
        self.assertNotIn("start_price", historical["stocks"]["301001"])
        self.assertIn("收盘价不符", historical["stocks"]["301001"]["error"])

    def test_live_trading_day_can_start_at_close_before_archiving(self):
        day = "2026-12-01"
        close = datetime(2026, 12, 1, 15, 0, tzinfo=db.TZ)
        before_close = close.replace(hour=14, minute=59)
        collector = speed.Collector(self.archive)
        with local_clock(close) as clock, patch.object(speed, "collect") as collect:
            self.assertFalse(speed.view(self.conn, self.archive, day)["needs_collection"])
            with self.assertRaisesRegex(ValueError, "交易日"):
                collector.start(day)

            clock.now.return_value = before_close
            pool = provider.DayResult(day, [{"code": "000001", "name": "盘中样本", "boards": 1}], "ok", "", "fixture")
            self.assertTrue(live_pool.save_snapshot(self.conn, pool, now=before_close))
            waiting = speed.view(self.conn, self.archive, day)
            self.assertEqual(waiting["status"], "waiting")
            self.assertFalse(waiting["needs_collection"])
            with self.assertRaisesRegex(ValueError, "尚未收盘"):
                collector.start(day)
            collect.assert_not_called()

            clock.now.return_value = close
            self.assertTrue(speed.view(self.conn, self.archive, day)["needs_collection"])
            self.assertEqual(collector.start(day), {"date": day, "status": "collecting"})
            collector.wait()
            collect.assert_called_once_with(self.archive, day)

    def test_minute_worker_collects_at_close_without_browser_and_recovers_from_restart(self):
        close = datetime(2026, 12, 1, 15, 0, tzinfo=db.TZ)
        day = close.date().isoformat()
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "ok", "stocks": {}})
        db.set_settings(self.conn, live_calendar_date=day, live_is_trading_day=True)
        pool = provider.DayResult(day, [{"code": "000001", "name": "盘中样本", "boards": 1}], "ok", "", "fixture")
        quote_started, release_quote = Event(), Event()

        def delayed_price(_symbol, _day):
            quote_started.set()
            release_quote.wait(10)
            return PRICES

        dated = {day: directory(("000001", "盘中样本"))}
        with local_clock(close), patch.object(provider, "fetch_live_day", return_value=pool), source(dated) as (_, quote):
            quote.side_effect = delayed_price
            collector = speed.Collector(self.archive)
            worker = live_pool.Refresher(self.archive, on_tick=collector.check_scheduled)
            worker.start()
            try:
                self.assertTrue(quote_started.wait(5), "the minute worker must start the closing scan without a page request")
                self.assertEqual(collector.start(day, retry=True), {"date": day, "status": "collecting"})
                collector.check_scheduled()
                with self.assertRaises(ValueError):
                    collector.start(DAY)
            finally:
                release_quote.set()
                worker.stop()
                worker.wait()
                collector.wait()

            quote.assert_called_once_with("sz000001", day)
            self.assertEqual(speed.cached(self.archive, day)["status"], "ok")
            meta = app.read_api(SimpleNamespace(db_path=self.archive, closing_speed_collector=collector), "/api/meta")
            self.assertEqual(meta["closing_speed_update"], {"date": day, "fetched_at": close.isoformat()})
            ranked = speed.view(self.conn, self.archive, day)
            self.assertEqual([row["code"] for row in ranked["rows"]], ["000001"])
            self.assertGreater(ranked["rows"][0]["closing_speed_pct"], 0)
            with patch.object(speed, "collect") as repeated:
                restarted = speed.Collector(self.archive)
                restarted.check_scheduled()
                restarted.wait()
                repeated.assert_not_called()

    def test_schedule_uses_latest_closed_trading_day_when_service_missed_the_close(self):
        day = "2026-12-01"
        afternoon = datetime(2026, 12, 1, 14, 59, tzinfo=db.TZ)
        pool = provider.DayResult(day, [{"code": "000001", "name": "盘中样本", "boards": 1}], "ok", "", "fixture")
        live_pool.save_snapshot(self.conn, pool, now=afternoon)
        with local_clock(afternoon) as clock, patch.object(speed, "collect") as collect:
            collector = speed.Collector(self.archive)
            collector.check_scheduled()
            collector.wait()
            self.assertNotIn(day, [call.args[1] for call in collect.call_args_list])

            collect.reset_mock()
            morning = datetime(2026, 12, 2, 9, 30, tzinfo=db.TZ)
            clock.now.return_value = morning
            db.set_settings(self.conn, live_calendar_date="2026-12-02", live_is_trading_day=True)
            reopened = speed.Collector(self.archive)
            reopened.check_scheduled()
            reopened.wait()
            collect.assert_called_once_with(self.archive, day)

            collect.reset_mock()
            holiday = datetime(2027, 1, 1, 16, tzinfo=db.TZ)
            holiday_day = holiday.date().isoformat()
            clock.now.return_value = holiday
            db.set_settings(self.conn, live_calendar_date=holiday_day, live_is_trading_day=False)
            holiday_collector = speed.Collector(self.archive)
            holiday_collector.check_scheduled()
            holiday_collector.wait()
            self.assertNotIn(holiday_day, [call.args[1] for call in collect.call_args_list])

    def test_next_tick_picks_up_today_after_manual_historical_scan_finishes(self):
        close = datetime(2026, 12, 1, 15, 0, tzinfo=db.TZ)
        today = close.date().isoformat()
        db.set_settings(self.conn, live_calendar_date=today, live_is_trading_day=True)
        manual_started, release_manual = Event(), Event()

        def scan(path, day):
            if day == DAY:
                manual_started.set()
                release_manual.wait(10)
            speed.save(path, day, {"scope": speed.SCOPE, "status": "ok", "stocks": {}})

        with local_clock(close), patch.object(speed, "collect", side_effect=scan) as collect:
            collector = speed.Collector(self.archive)
            collector.start(DAY)
            try:
                self.assertTrue(manual_started.wait(5))
                collector.check_scheduled()
                collect.assert_called_once_with(self.archive, DAY)
            finally:
                release_manual.set()
                collector.wait()
            collector.check_scheduled()
            collector.wait()
            self.assertEqual([call.args[1] for call in collect.call_args_list], [DAY, today])

    def test_scheduled_retries_keep_backing_off_until_missing_quotes_arrive(self):
        close = datetime(2026, 12, 1, 15, 0, tzinfo=db.TZ)
        day = close.date().isoformat()
        db.set_settings(self.conn, live_calendar_date=day, live_is_trading_day=True)
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "ok", "stocks": {}})
        dated = directory(("000001", "有分时样本"), ("000850", "缺分时样本"))
        collector = speed.Collector(self.archive)

        def initial_price(symbol, _):
            if symbol == "sz000850":
                raise ValueError("无分时")
            return PRICES

        with local_clock(close) as clock, source({day: dated}) as (members, quote):
            members.side_effect = [OSError("行情断开"), dated]
            quote.side_effect = initial_price
            for seconds, attempts, status in [(0, 1, "error"), (299, 1, "error"), (300, 2, "partial"),
                                              (1199, 2, "partial"), (1200, 3, "partial"), (4799, 3, "partial"), (4800, 4, "partial")]:
                with self.subTest(seconds=seconds):
                    clock.now.return_value = close + timedelta(seconds=seconds)
                    collector.check_scheduled()
                    collector.wait()
                    cached = speed.cached(self.archive, day)
                    self.assertEqual((cached["attempts"], cached["status"]), (attempts, status))
                    self.assertEqual(members.call_count, min(attempts, 2))
            self.assertIn("start_price", cached["stocks"]["000001"])
            self.assertNotIn("start_price", cached["stocks"]["000850"])
            restarted = speed.Collector(self.archive)
            restarted.check_scheduled()
            restarted.wait()
            self.assertEqual(members.call_count, 2, "retries reuse the trading-date directory")

            quote.reset_mock(side_effect=True)
            restarted.start(day, retry=True)
            restarted.wait()
            quote.assert_called_once_with("sz000850", day)
            self.assertEqual(speed.cached(self.archive, day)["status"], "ok")

    def test_scheduled_catchup_prefers_new_day_and_rotates_due_snapshots_after_restart(self):
        first, missed, latest = "2026-11-30", "2026-12-01", "2026-12-02"
        historical = "2026-11-26"
        first_close = datetime.fromisoformat(first + "T15:00:00+08:00")
        latest_close = datetime.fromisoformat(latest + "T15:01:00+08:00")
        for day in (historical, first):
            db.save_day(self.conn, day, [{"code": "000001", "name": "样本", "boards": 1}], "fixture")
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "ok", "stocks": {}})
        # An old manually requested date never becomes a recurring background job.
        speed.save(self.archive, historical, {"scope": speed.SCOPE, "status": "partial", "attempts": 3,
                                             "catalog_as_of": first, "fetched_at": first_close.isoformat(), "stocks": {}})

        def scan(path, day):
            if day == first:
                speed.save(path, day, {"scope": speed.SCOPE, "status": "partial", "attempts": 3,
                                      "catalog_as_of": first, "fetched_at": db.now_iso(), "stocks": {}})
            else:
                speed.save(path, day, {"scope": speed.SCOPE, "status": "ok", "stocks": {}})

        with local_clock(first_close) as clock, patch.object(speed, "collect", side_effect=scan) as collect:
            collector = speed.Collector(self.archive)
            collector.check_scheduled()
            collector.wait()
            collect.assert_called_once_with(self.archive, first)

            for day in (missed, latest):
                db.save_day(self.conn, day, [{"code": "000001", "name": "样本", "boards": 1}], "fixture")
            clock.now.return_value = latest_close
            reopened = speed.Collector(self.archive)
            for _ in range(4):
                reopened.check_scheduled()
                reopened.wait()
            self.assertEqual([call.args[1] for call in collect.call_args_list], [first, latest, first, missed])

    def test_confirmed_suspension_is_not_counted_as_missing_minute_data(self):
        row = {"name": "停牌样本", "start": DAY + "T09:30:00", "end": DAY + "T15:00:00", "resume": None, "reason": "样本"}
        db.save_suspensions(self.conn, DAY, [{**row, "code": "000002", "full_day": True},
                                            {**row, "code": "000003", "full_day": False}], "fixture", [])
        members = directory(("000001", "样本"), ("000002", "停牌"), ("000003", "盘中停牌"))
        with source({DAY: members}) as (_, quote):
            snapshot = speed.collect(self.archive, DAY)
        self.assertEqual(snapshot["status"], "ok")
        self.assertEqual(set(snapshot["stocks"]), {"000001", "000003"})
        self.assertCountEqual([call.args[0] for call in quote.call_args_list], ["sz000001", "sz000003"])

    def test_market_value_rows_cover_every_displayed_filter_leader(self):
        codes = ("688001", "920001", "300001", "000004", "000005", "000006", "000007", "000008")
        stocks = {code: {"code": code, "name": "*ST样本" if code == "000004" else "样本", "start_price": 10, "close": 19 - index}
                  for index, code in enumerate(codes)}
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "ok", "stocks": stocks})
        rows = speed.market_value_rows(self.archive, DAY)
        self.assertCountEqual(rows, [{"code": code, "close": stocks[code]["close"]} for code in codes[:-1]])

    def test_no_preclose_ranking_and_unknown_date_cannot_start_scan(self):
        missing = speed.view(self.conn, self.archive, DAY)
        self.assertEqual(missing["status"], "missing")
        self.assertEqual(missing["rows"], [])
        self.assertTrue(missing["needs_collection"])
        self.assertFalse(speed.view(self.conn, self.archive, "2026-11-28")["needs_collection"])

        stocks = {"000850": {"code": "000850", "name": "华茂股份", "start_price": 3.29, "close": 3.4}}
        speed.save(self.archive, DAY, {"scope": speed.SCOPE, "status": "collecting", "stocks": stocks})
        with patch.object(speed, "datetime") as clock:
            clock.now.return_value = datetime(2026, 11, 27, 14, 59, tzinfo=db.TZ)
            waiting = speed.view(self.conn, self.archive, DAY)
            self.assertEqual(waiting["status"], "waiting")
            self.assertEqual(waiting["rows"], [])
            self.assertEqual((waiting["covered"], waiting["missing"], waiting["total"]), (0, 0, 0))
            self.assertFalse(waiting["needs_collection"])
            with self.assertRaisesRegex(ValueError, "尚未收盘"):
                speed.Collector(self.archive).start(DAY)
            clock.now.return_value = datetime(2026, 11, 27, 15, 0, tzinfo=db.TZ)
            collecting = speed.view(self.conn, self.archive, DAY)
            self.assertEqual(collecting["status"], "collecting")
            self.assertEqual([row["code"] for row in collecting["rows"]], ["000850"])
            self.assertTrue(collecting["needs_collection"])
        with self.assertRaisesRegex(ValueError, "交易日"):
            speed.Collector(self.archive).start("2026-11-28")


if __name__ == "__main__":
    unittest.main()

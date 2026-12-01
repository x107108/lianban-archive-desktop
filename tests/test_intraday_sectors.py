from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
import database as db
import intraday_sectors as sectors


DAY = "2026-11-27"
OLDER = "2024-10-08"
THS_INDUSTRY = {"code": "THS881281", "name": "电池", "provider": "ths", "category": "industry", "aliases": ["电池行业"]}
THS_CONCEPT = {"code": "THS885710", "name": "锂电池概念", "provider": "ths", "category": "concept", "aliases": ["锂电池"]}
TDX_BANK = {"code": "TDX880471", "name": "银行", "provider": "tdx", "category": "industry", "aliases": []}


def series(day, code="880471", price=101, clocks=None):
    day = datetime.fromisoformat(day).date()
    if clocks is None:
        clocks = [f"{minutes // 60:02d}:{minutes % 60:02d}"
                  for minutes in (*range(571, 691), *range(781, 901))]
    return SimpleNamespace(code=code, trading_date=day, prev_close=price - 2, points=[
        SimpleNamespace(time_label=clock, time=datetime.fromisoformat(f"{day}T{clock}:00+08:00"), price=price, volume=5)
        for clock in clocks])


class SectorMinuteTests(unittest.TestCase):
    def setUp(self):
        self.archive = Path(__file__).parent / "test-data" / ("sector-minutes-" + uuid4().hex) / "archive.sqlite3"
        self.local = SimpleNamespace(db_path=self.archive)
        self.read_only = SimpleNamespace(db_path=self.archive, read_only=True)
        self.tdx_catalog = self.enterContext(patch.object(sectors.tdx_minutes, "index_directory", return_value=[
            {key:TDX_BANK[key] for key in ("code", "name")}, {"code":"TDX880301", "name":"煤炭"}, {"code":"TDX880990", "name":"TDX 金融"}
        ]))
        self.tdx_history = self.enterContext(patch.object(sectors.tdx_minutes, "index_history"))
        self.ths_catalog = self.enterContext(patch("intraday_ths.catalog", return_value=[THS_CONCEPT, THS_INDUSTRY]))
        self.ths_as_of = self.enterContext(patch("intraday_ths.catalog_as_of", return_value=db.now_iso()[:10]))

    def test_provider_catalogue_and_scoped_routes(self):
        empty = app.read_api(self.read_only, f"/api/intraday/sectors?date={DAY}")
        self.assertEqual(empty["rows"], [])
        self.tdx_catalog.assert_not_called()
        self.ths_catalog.assert_not_called()
        with patch.object(sectors, "_cached", wraps=sectors._cached) as cache_reads:
            catalog = app.read_api(self.local, f"/api/intraday/sectors?date={DAY}")
        cache_reads.assert_called_once_with(self.archive, "catalog:THS")
        self.assertEqual(catalog["status"], "ok")
        self.assertEqual(catalog["source"], "同花顺板块指数")
        self.assertEqual(catalog["rows"], [THS_INDUSTRY, THS_CONCEPT])
        self.assertEqual(app.read_api(self.read_only, f"/api/intraday/sectors?date={OLDER}")["rows"], catalog["rows"])
        self.tdx_catalog.assert_not_called()
        self.ths_catalog.assert_called_once_with()
        with self.assertRaisesRegex(ValueError, "行业指数代码"):
            app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code=600519")
        with self.assertRaisesRegex(ValueError, "不在通达信行业指数目录"):
            app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code=TDX880904")
        self.tdx_catalog.assert_called_once_with()
        with self.assertRaisesRegex(ValueError, "不在同花顺板块指数目录"):
            app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code=THS885000")
        with self.assertRaises(ValueError):
            app.read_api(self.local, "/api/intraday/sectors?date=2026-02-30")

    def test_stock_catalogue_uses_exact_f10_codes_and_reuses_memberships_across_dates(self):
        def f10(url, **_):
            if url.endswith("field.html"):
                body = ('<title>行业股票(000716) 行业对比_F10</title>'
                        '<a href="http://index.10jqka.com.cn/list/field/0881281/">更多</a>')
            else:
                body = ('<title>行业股票(000716) 概念题材_F10</title><table class="gnContent">'
                        '<td class="gnName" clid="885710">不同的简称</td>'
                        '<td clid="885710" class="gnName">重复指数</td>'
                        '<td class="gnName" clid="886086">本地目录未收录</td>'
                        '<td class="gnStockList" cid="885711">只有题材页代码</td></table>')
            return SimpleNamespace(status_code=200, content=body.encode("gb18030"), raise_for_status=lambda: None)

        query = "/api/intraday/sectors?code=000716&date="
        with patch("intraday_ths.requests.get", side_effect=f10) as get:
            absent = app.read_api(self.read_only, query + DAY)
            self.assertEqual((absent["status"], absent["rows"]), ("missing", []))
            get.assert_not_called()
            latest = app.read_api(self.local, query + DAY)
            self.assertEqual((latest["date"], latest["code"]), (DAY, "000716"))
            self.assertEqual(latest["rows"], [THS_INDUSTRY, THS_CONCEPT])
            self.assertEqual(latest["status"], "partial")
            self.assertIn("1 个已确认的归属", latest["note"])
            self.assertIn("板块归属采用同花顺当前资料", latest["note"])
            for server in (self.local, self.read_only):
                old_date = app.read_api(server, query + OLDER)
                self.assertEqual(old_date["date"], OLDER)
                self.assertEqual(old_date["rows"], latest["rows"])
            self.assertCountEqual([call.args[0] for call in get.call_args_list], [
                "https://basic.10jqka.com.cn/000716/concept.html",
                "https://basic.10jqka.com.cn/000716/field.html",
            ])
            with self.assertRaisesRegex(ValueError, "六位股票代码"):
                app.read_api(self.local, f"/api/intraday/sectors?date={DAY}&code=THS881281")

    def test_stock_catalogue_keeps_stale_success_and_rejects_cross_stock_pages(self):
        def f10(url, **_):
            if url.endswith("field.html") and denied:
                return SimpleNamespace(status_code=403)
            body = ('<title>行业股票(000716) 行业对比_F10</title>'
                    '<a href="http://index.10jqka.com.cn/list/field/0881281/">更多</a>') if url.endswith("field.html") else (
                    '<title>行业股票(000716) 概念题材_F10</title><table class="gnContent">'
                    '<td class="gnName" clid="885710"></td></table>')
            return SimpleNamespace(status_code=200, content=body.encode("gb18030"), raise_for_status=lambda: None)

        denied = False
        query = f"/api/intraday/sectors?date={DAY}&code="
        with patch("intraday_ths.requests.get", side_effect=f10) as get, patch.object(db, "now_iso") as clock:
            clock.return_value = "2026-11-27T10:00:00+08:00"
            first = app.read_api(self.local, query + "000716")
            self.assertEqual(first["status"], "ok")
            self.assertEqual(first["rows"], [THS_INDUSTRY, THS_CONCEPT])

            denied = True
            clock.return_value = "2026-11-28T10:00:00+08:00"
            stale = app.read_api(self.local, query + "000716")
            self.assertEqual(stale["rows"], first["rows"])
            self.assertEqual(stale["status"], "partial")
            self.assertIn("行业访问受限，显示上次取得", stale["note"])
            self.assertEqual(app.read_api(self.local, query + "000716"), stale)
            self.assertEqual(get.call_count, 4)

            denied = False
            clock.return_value = "2026-11-28T10:11:00+08:00"
            retry = app.read_api(self.local, query + "000716")
            self.assertEqual(retry["status"], "ok")
            self.assertEqual(get.call_count, 5)
            self.assertTrue(get.call_args.args[0].endswith("/000716/field.html"))

            wrong_stock = app.read_api(self.local, query + "603711")
            self.assertEqual((wrong_stock["status"], wrong_stock["rows"]), ("error", []))
            self.assertEqual(get.call_count, 7)

    def test_batch_stock_catalogue_ranks_by_distinct_stock_count_and_reuses_cache(self):
        another_industry = {**THS_INDUSTRY, "code": "THS881133", "name": "饮料制造"}
        another_concept = {**THS_CONCEPT, "code": "THS885537", "name": "3D打印"}
        self.ths_catalog.return_value += [another_industry, another_concept]

        def memberships(code, category):
            if category == "industry":
                return [another_industry["code"] if code == "603711" else THS_INDUSTRY["code"]]
            return [THS_CONCEPT["code"]] * 2 + ([another_concept["code"]] if code == "000716" else [])

        query = "/api/intraday/sectors?codes=000716,603711,000716,002197&date="
        with patch("intraday_ths.stock_sector_codes", side_effect=memberships) as upstream:
            result = app.read_api(self.local, query + DAY)
            self.assertEqual((result["date"], result["status"]), (DAY, "ok"))
            self.assertEqual(result["codes"], ["000716", "603711", "002197"])
            self.assertEqual(result["rows"], [{**THS_CONCEPT, "stock_count": 3}, {**THS_INDUSTRY, "stock_count": 2},
                                              {**another_concept, "stock_count": 1}, {**another_industry, "stock_count": 1}])
            self.ths_catalog.assert_called_once_with(previous=())
            other = app.read_api(self.read_only, query + OLDER)
            self.assertEqual(other, {**result, "date": OLDER})
            self.assertEqual(upstream.call_count, 6)
            with self.assertRaisesRegex(ValueError, "六位股票代码"):
                app.read_api(self.local, f"/api/intraday/sectors?date={DAY}&codes=000716,THS885537")
            self.assertEqual(upstream.call_count, 6)

    def test_batch_stock_catalogue_reports_unavailable_memberships(self):
        def memberships(code, category):
            if code == "603711" or category == "concept":
                raise PermissionError("upstream limited")
            return [THS_INDUSTRY["code"]]

        query = f"/api/intraday/sectors?date={DAY}&codes="
        with patch("intraday_ths.stock_sector_codes", side_effect=memberships) as upstream:
            missing = app.read_api(self.read_only, query + "000716,603711")
            self.assertEqual((missing["status"], missing["rows"]), ("missing", []))
            upstream.assert_not_called()

            result = app.read_api(self.local, query + "000716,603711")
            self.assertEqual((result["status"], result["rows"]), ("partial", [{**THS_INDUSTRY, "stock_count": 1}]))
            self.assertIn("2 只股票", result["note"])
            self.assertIn("重合次数按可用资料计算", result["note"])
            failed = app.read_api(self.local, query + "603711")
            self.assertEqual((failed["status"], failed["rows"]), ("error", []))
            self.assertEqual(upstream.call_count, 4)

    def test_dates_prices_and_previous_close_use_only_the_selected_session(self):
        self.tdx_history.side_effect = [series(DAY, price=101), series(OLDER, price=95)]
        recent = app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code=TDX880471")
        older = app.read_api(self.local, f"/api/intraday/sector?date={OLDER}&code=TDX880471")
        for result, day, price in ((recent, DAY, 101), (older, OLDER, 95)):
            self.assertEqual(result["date"], day)
            self.assertEqual(result["stock"], TDX_BANK)
            self.assertEqual(result["previous_close"], price - 2)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(len(result["points"]), 240)
            self.assertEqual(result["points"][0], {"slot": 1, "time": "09:31", "price": price,
                                                   "volume": 500, "amount": None, "average": None})
            self.assertEqual((result["points"][120]["slot"], result["points"][120]["time"]), (121, "13:01"))
            self.assertEqual(result["points"][-1]["slot"], 240)
        self.assertEqual(app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code=TDX880471"), recent)
        self.assertEqual(app.read_api(self.read_only, f"/api/intraday/sector?date={OLDER}&code=TDX880471"), older)
        self.assertEqual([c.args for c in self.tdx_history.call_args_list], [("sh880471", DAY), ("sh880471", OLDER)])
        self.ths_catalog.assert_not_called()

    def test_ths_minutes_keep_the_selected_source_and_exact_date(self):
        points = sectors._points(series(DAY, price=301), DAY, "880471")
        valid = {"date": DAY, "points": points, "previous_close": 299, "status": "ok", "note": "同花顺测试分时"}
        unavailable = {"date": OLDER, "points": [], "previous_close": None, "status": "missing", "note": "同花顺暂无该历史交易日数据。"}
        failed = {**unavailable, "status": "error", "note": "同花顺板块分时暂时无法读取。"}
        code = THS_CONCEPT["code"]
        with patch("intraday_ths.minute_series", side_effect=[{**valid, "date": OLDER}, valid, unavailable, failed]) as get_minutes:
            result = app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code={code}")
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["points"], [])
            self.assertIsNone(sectors._cached(self.archive, f"{DAY}/{code}"))
            result = app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code={code}")
            self.assertEqual(result["stock"], THS_CONCEPT)
            self.assertEqual(result["source"], "同花顺板块指数")
            self.assertEqual(result["previous_close"], 299)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(len(result["points"]), 240)
            self.assertEqual(app.read_api(self.read_only, f"/api/intraday/sector?date={DAY}&code={code}"), result)
            older = app.read_api(self.local, f"/api/intraday/sector?date={OLDER}&code={code}")
            self.assertEqual(older["status"], "missing")
            self.assertEqual(older["note"], unavailable["note"])
            self.assertEqual(older["points"], [])
            self.assertIsNone(older["previous_close"])
            error = app.read_api(self.local, f"/api/intraday/sector?date={OLDER}&code={code}")
            self.assertEqual(error["status"], "error")
            self.assertEqual(error["note"], failed["note"])
            self.assertEqual([c.args for c in get_minutes.call_args_list], [(DAY, code), (DAY, code), (OLDER, code), (OLDER, code)])
        self.tdx_catalog.assert_not_called()
        self.tdx_history.assert_not_called()

    def test_tdx_legacy_cache_remains_usable_when_ths_fails(self):
        stamp = db.now_iso()
        old_stock = {"code": TDX_BANK["code"], "name": TDX_BANK["name"]}
        sectors._save(self.archive, "catalog", {"rows": [old_stock], "status": "ok", "fetched_at": stamp})
        sectors._save(self.archive, f"{DAY}/{TDX_BANK['code']}", {
            "date": DAY, "stock": old_stock, "points": sectors._points(series(DAY), DAY, "880471"),
            "status": "ok", "source": "通达信行业指数", "previous_close": 99, "fetched_at": stamp, "provisional": False})
        self.ths_catalog.side_effect = OSError("provider down")
        detail = sectors.detail(self.archive, DAY, TDX_BANK["code"])
        self.assertEqual(detail["stock"], TDX_BANK)
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(len(detail["points"]), 240)
        self.ths_catalog.assert_not_called()
        directory = sectors.catalog(self.archive, DAY)
        self.assertEqual(directory["status"], "error")
        self.assertEqual(directory["rows"], [])
        self.assertEqual(directory["source"], "同花顺板块指数")
        self.assertIn("同花顺", directory["note"])
        self.tdx_catalog.assert_not_called()
        self.tdx_history.assert_not_called()

    def test_partial_source_catalogue_keeps_available_rows_in_the_cache(self):
        self.ths_catalog.return_value = [THS_CONCEPT]
        with patch.object(db, "now_iso", return_value="2026-11-28T16:00:00+08:00"):
            first = sectors.catalog(self.archive, DAY)
        self.assertEqual(first["status"], "partial")
        self.assertIn(THS_CONCEPT, first["rows"])
        self.ths_catalog.side_effect = OSError("provider down")
        with patch.object(db, "now_iso", return_value="2026-11-29T16:00:00+08:00"):
            stale = sectors.catalog(self.archive, DAY)
        self.assertEqual(stale["status"], "partial")
        self.assertEqual(stale["rows"], first["rows"])
        self.assertIn("上次取得", stale["note"])
        self.assertEqual(sectors.catalog(self.archive, OLDER, refresh=False)["rows"], first["rows"])
        unavailable = sectors.detail(self.archive, DAY, THS_INDUSTRY["code"], refresh=False)
        self.assertEqual(unavailable["status"], "missing")
        self.assertEqual(unavailable["stock"]["provider"], "ths")
        self.assertNotIn("category", unavailable["stock"])

    def test_ths_directory_checks_upstream_daily_and_keeps_newer_cached_entries(self):
        self.ths_as_of.return_value = "2026-11-27"
        previous_stamp = "2026-11-28T16:00:00+08:00"
        new_concept = {**THS_CONCEPT, "code": "THS886032", "name": "固态电池"}
        previous = [THS_INDUSTRY, THS_CONCEPT, new_concept]
        sectors._save(self.archive, "catalog:THS", {"rows": previous, "status": "ok", "fetched_at": previous_stamp})
        self.ths_catalog.side_effect = [OSError("provider down"), previous]
        with patch.object(db, "now_iso", return_value="2026-11-29T16:00:00+08:00"):
            stale = sectors.catalog(self.archive, DAY)
            self.assertEqual(sectors.catalog(self.archive, DAY), stale)
        self.assertEqual(stale["status"], "partial")
        self.assertIn(new_concept, stale["rows"])
        cached = sectors._cached(self.archive, "catalog:THS")
        self.assertEqual(cached["fetched_at"], previous_stamp)
        self.assertEqual(cached["checked_at"], "2026-11-29T16:00:00+08:00")
        self.ths_catalog.assert_called_once_with(refresh=True, previous=previous)

        with patch.object(db, "now_iso", return_value="2026-11-30T16:00:00+08:00"):
            fresh = sectors.catalog(self.archive, DAY)
        self.assertEqual(fresh["status"], "ok")
        self.assertIn(new_concept, fresh["rows"])
        self.assertEqual(self.ths_catalog.call_count, 2)
        self.ths_catalog.assert_called_with(refresh=True, previous=previous)

    def test_wrong_date_missing_and_errors_do_not_borrow_a_different_day(self):
        self.tdx_history.side_effect = [series(OLDER), series(DAY, code="880301"), series(DAY, clocks=[]), OSError("provider down")]
        for expected in ("error", "error", "missing", "error"):
            data = sectors.detail(self.archive, DAY, "TDX880471")
            self.assertEqual(data["status"], expected)
            self.assertEqual(data["date"], DAY)
            self.assertEqual(data["points"], [])
            self.assertIsNone(data["previous_close"])
        self.assertEqual(self.tdx_history.call_count, 4)

    def test_live_partial_is_refreshed_whole_next_day(self):
        clock = datetime.fromisoformat(f"{DAY}T10:00:00+08:00")
        self.tdx_history.side_effect = [series(DAY, clocks=["09:31", "09:32"]), series(DAY)]
        with patch.object(sectors, "datetime", wraps=datetime) as source_clock, patch.object(db, "now_iso") as stamp:
            source_clock.now.return_value = clock
            stamp.return_value = clock.isoformat()
            partial = sectors.detail(self.archive, DAY, "TDX880471")
            self.assertEqual(partial["status"], "partial")
            self.assertTrue(partial["provisional"])
            self.assertEqual(sectors.detail(self.archive, DAY, "TDX880471"), partial)
            tomorrow = clock + timedelta(days=1)
            source_clock.now.return_value = tomorrow
            stamp.return_value = tomorrow.isoformat()
            final = sectors.detail(self.archive, DAY, "TDX880471")
            self.assertEqual(final["status"], "ok")
            self.assertFalse(final["provisional"])
            self.assertEqual(len(final["points"]), 240)

    def test_incomplete_postclose_history_retries_when_the_source_catches_up(self):
        close = datetime.fromisoformat(f"{DAY}T15:04:00+08:00")
        self.tdx_history.side_effect = [series(DAY, clocks=["09:31", "14:59"]), series(DAY, clocks=[]), series(DAY)]
        with patch.object(sectors, "datetime", wraps=datetime) as source_clock, patch.object(db, "now_iso") as stamp:
            source_clock.now.return_value = close
            stamp.return_value = close.isoformat()
            partial = sectors.detail(self.archive, DAY, "TDX880471")
            self.assertFalse(partial["provisional"])
            self.assertEqual(partial["status"], "partial")

            after_polling = close + timedelta(minutes=28)
            source_clock.now.return_value = after_polling
            stamp.return_value = after_polling.isoformat()
            retained = sectors.detail(self.archive, DAY, "TDX880471")
            self.assertEqual(retained["points"], partial["points"])
            self.assertEqual(retained["fetched_at"], partial["fetched_at"])
            self.assertEqual(sectors.detail(self.archive, DAY, "TDX880471"), retained)
            self.assertEqual(self.tdx_history.call_count, 2)

            source_clock.now.return_value += timedelta(minutes=10)
            stamp.return_value = source_clock.now.return_value.isoformat()
            final = sectors.detail(self.archive, DAY, "TDX880471")
            self.assertEqual(final["status"], "ok")
            self.assertEqual(len(final["points"]), 240)
            self.assertEqual(self.tdx_history.call_count, 3)

    def test_missing_tdx_provider_affects_only_legacy_minute_links(self):
        with patch.object(sectors.tdx_minutes, "index_directory", side_effect=OSError("provider unavailable")):
            directory = app.read_api(self.local, f"/api/intraday/sectors?date={DAY}")
            self.assertEqual(directory["rows"], [THS_INDUSTRY, THS_CONCEPT])
            self.assertEqual(directory["status"], "ok")
            self.assertNotIn("note", directory)
            detail = app.read_api(self.local, f"/api/intraday/sector?date={DAY}&code=TDX880471")
            self.assertEqual(detail["status"], "error")
            self.assertEqual(detail["points"], [])
            self.assertIn("目录暂时无法读取", detail["note"])
            self.assertIn("app_version", app.read_api(self.local, "/api/meta"))
        self.tdx_catalog.assert_not_called()


if __name__ == "__main__":
    unittest.main()

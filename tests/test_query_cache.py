"""Browser query caches must skip repeated work and observe committed local edits."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
import io
import json
from datetime import datetime
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import app
import app_version
import database as db
import intraday
import live_pool
from query_cache import QueryCache


class LocalQueryCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent / "test-data" / ("query-cache-" + uuid4().hex)
        self.root.mkdir(parents=True)
        self.path = self.root / "archive.sqlite3"
        self.conn = db.connect(self.path)
        db.set_settings(self.conn, range_start="2026-10-13", range_end="2026-11-24")
        db.save_day(self.conn, "2026-10-13", [{"code": "001229", "name": "测试股", "boards": 1}], "synthetic")
        self.server = SimpleNamespace(db_path=self.path)
        self.stock_path = "/api/stock?code=001229"

    def tearDown(self):
        self.conn.close()

    def request(self, path, etag="", *, payload=None):
        handler = object.__new__(app.Handler)
        handler.path, handler.server = path, self.server
        handler.headers, handler.wfile = {"If-None-Match": etag}, io.BytesIO()
        response = {"headers": {}}
        handler.send_response = lambda status: response.update(status=status)
        handler.send_header = lambda key, value: response["headers"].update({key: value})
        handler.end_headers = lambda: None
        if payload is None:
            handler.do_GET()
        else:
            body = json.dumps(payload).encode()
            handler.headers.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            handler.rfile = io.BytesIO(body)
            handler.do_POST()
        response["body"] = handler.wfile.getvalue()
        return response

    def test_history_survives_newer_quotes_but_observes_own_corrections(self):
        day, later = "2026-10-13", "2026-10-14"
        with closing(intraday.connect(intraday.store_path(self.path))) as minute:
            self.server.query_cache = app.initialize_archive(self.path)
            stock = "/api/stock?code=001229"
            chart = f"/api/intraday/stock?date={day}&code=001229"
            before = [app.query_etag(self.path, path) for path in (stock, chart)]
            with minute:
                minute.execute("INSERT INTO attempts VALUES (?,?,?,?)", (later, "001229", "checked", ""))
            db.set_settings(self.conn, live_update_checked_at="later", live_update_status="polling")
            with self.conn:
                self.conn.execute("INSERT INTO live_pools VALUES (?,?,?,?,?,?)", (later, "[]", "source", "stamp", "", ""))
            self.assertEqual([app.query_etag(self.path, path) for path in (stock, chart)], before)
            with minute:
                minute.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)", (day, "{}", "test", later, ""))
            self.assertNotEqual(app.query_etag(self.path, chart), before[1])
            self.assertEqual(app.query_etag(self.path, stock), before[0])
            db.save_stock_note(self.conn, "001229", "修订", 0)
            self.assertNotEqual(app.query_etag(self.path, stock), before[0])

    def test_batch_cache_matches_single_key_reads_and_isolates_versions(self):
        cache = QueryCache(self.path)
        quotes = {"key1": b"first", "key2": b"second"}
        cache.put_many(quotes, "v1")
        self.assertEqual(cache.get("key2", "v1"), b"second")
        self.assertEqual(cache.get_many(["key1", "key2", "missing"], "v1"), quotes)
        cache.put("key1", "v2", b"updated", retain=True)
        self.assertEqual(cache.get_many(quotes, "v1"), {"key2": b"second"})

    def test_summary_scans_survive_notes_and_progress_but_follow_their_own_inputs(self):
        self.server.query_cache = app.initialize_archive(self.path)
        with patch.object(app.tag_management, "catalog", wraps=app.tag_management.catalog) as catalog, \
                patch.object(db, "meta", wraps=db.meta) as summary:
            first = app.read_api(self.server, "/api/meta")
            db.save_stock_note(self.conn, "001229", "新增备注", 0)
            db.save_blacklist(self.conn, "001229", "add")
            db.set_settings(self.conn, concept_completed=100, auto_update_status="updating", site_links=["private"])
            latest = app.read_api(self.server, "/api/meta")
            self.assertEqual((latest["concept_completed"], latest["auto_update_status"]), (100, "updating"))
            self.assertNotIn("site_links", latest)
            self.assertEqual((summary.call_count, catalog.call_count), (1, 1))
            db.save_stock_tags(self.conn, "001229", ["新标签"], 0)
            edited = app.read_api(self.server, "/api/meta")
            self.assertNotEqual(edited["tag_catalog_revision"], first["tag_catalog_revision"])
            self.assertIn("新标签", edited["tag_order"])
            self.assertEqual((summary.call_count, catalog.call_count), (1, 2))
            db.set_settings(self.conn, range_start="2026-10-14")
            self.assertEqual(app.read_api(self.server, "/api/meta")["coverage"]["records"], 0)
            self.assertEqual((summary.call_count, catalog.call_count), (2, 2))
            db.save_day(self.conn, "2026-10-14", [{"code": "001229", "name": "测试股", "boards": 2}], "synthetic")
            self.assertEqual(app.read_api(self.server, "/api/meta")["latest_date"], "2026-10-14")
            self.assertEqual((summary.call_count, catalog.call_count), (3, 2))

    def test_refresh_reuses_large_browser_payload_without_recomputing(self):
        payload = {"rows": [], "large": "样本" * 200000}
        with patch.object(app, "read_api", return_value=payload) as read:
            first = self.request(self.stock_path)
            self.assertGreater(len(first["body"]), 512 * 1024)
            self.assertEqual(first["headers"]["Cache-Control"], "no-store")
            self.assertEqual(first["status"], 200)
            cached = self.request(self.stock_path, first["headers"]["ETag"])
            self.assertEqual(cached["status"], 304)
            self.assertEqual(cached["body"], b"")
            self.assertEqual(cached["headers"]["ETag"], first["headers"]["ETag"])
            self.assertEqual(read.call_count, 1)
            # If the browser evicted its body, an unconditional request still gets a full result.
            self.assertEqual(self.request(self.stock_path)["status"], 200)
            self.assertEqual(read.call_count, 2)

    def test_local_cache_survives_restart_and_invalidates_after_edits(self):
        self.server.query_cache = QueryCache(self.path)
        first = self.request(self.stock_path)
        self.server = SimpleNamespace(db_path=self.path, query_cache=QueryCache(self.path))
        with patch.object(app, "read_api", wraps=app.read_api) as read:
            repeated = self.request(self.stock_path)
            self.assertEqual(repeated, first)
            read.assert_not_called()
            db.save_stock_note(self.conn, "001229", "更新后的备注", 0)
            edited = self.request(self.stock_path, first["headers"]["ETag"])
            self.assertEqual(edited["status"], 200)
            self.assertEqual(json.loads(edited["body"])["stock"]["note"], "更新后的备注")
            read.assert_called_once()

    def test_board_filters_reuse_the_same_archive_pool_and_keep_rankings(self):
        self.server.query_cache = QueryCache(self.path)
        route = "/api/date?date=2026-10-13&exclude_st=1"
        with patch.object(db, "date_pool", wraps=db.date_pool) as read:
            full = json.loads(self.request(route)["body"])
            filtered = json.loads(self.request(route + "&boards=2")["body"])
            self.assertEqual(filtered["rows"], [])
            self.assertEqual(filtered["daily_leaders"], full["daily_leaders"])
            self.assertEqual(filtered["sector_similarity"], full["sector_similarity"])
            read.assert_called_once()

    def test_old_tier_note_form_migrates_known_dates_and_retains_unknown_height_notes(self):
        self.server.query_cache = QueryCache(self.path)
        day = "2026-10-13"
        route = "/api/date?date=" + day + "&sector=0"
        first = self.request(route)
        self.assertEqual(json.loads(first["body"])["tier_notes"], {})

        def save(**changes):
            payload = {"date": day, "direction": "up", "boards": 1, "content": "今日首板", **changes}
            return self.request("/api/tier-note", payload=payload)

        self.assertEqual(save()["status"], 200)
        self.assertEqual(save(boards=2, content="接力\r\n观察封单")["status"], 200)
        self.assertEqual(save(direction="down", content="跌停观察")["status"], 200)
        self.assertEqual(save(date="2026-10-14", content="次日记录")["status"], 200)
        with patch("limit_down.snapshot", return_value={"status": "ok", "records": [], "source": "fixture", "note": ""}):
            down = self.request("/api/date/limit-down?date=" + day)
        self.assertEqual(json.loads(down["body"])["tier_notes"], {"1": "跌停观察"})
        self.server.query_cache = QueryCache(self.path)
        updated = self.request(route, first["headers"]["ETag"])
        self.assertEqual(updated["status"], 200)
        self.assertEqual(json.loads(updated["body"])["tier_notes"], {"2": "接力\n观察封单"})
        self.assertEqual(json.loads(updated["body"])["first_board_notes"], {day: "今日首板"})
        for fields in ({"boards": True}, {"direction": "foo"}, {"date": "2026-02-30"}, {"content": None},
                       {"content": "不允许\x00字符"}, {"content": "长" * 5001}):
            self.assertEqual(save(**fields)["status"], 400)
        self.assertEqual(save(content="")["status"], 200)
        self.assertEqual(json.loads(self.request(route)["body"])["first_board_notes"], {})
        self.assertEqual(json.loads(self.request(route)["body"])["tier_notes"], {"2": "接力\n观察封单"})
        self.server.read_only = True
        self.assertEqual(save()["status"], 403)

    def test_first_board_notes_follow_the_streak_only_where_present(self):
        first, later = "2026-10-13", "2026-10-14"
        db.set_settings(self.conn, calendar_dates=[first, later])
        db.save_day(self.conn, later, [{"code": "001229", "name": "测试股", "boards": 2},
                                       {"code": "600001", "name": "另一股", "boards": 1}], "synthetic")
        self.server.query_cache = QueryCache(self.path)
        route = "/api/date?sector=0&date="
        cached = self.request(route + later)
        def save(day, content, direction="up"):
            return self.request("/api/tier-note", payload={"first_board_date": day, "direction": direction, "content": content})
        self.assertEqual(save(first, "123")["status"], 200)
        self.assertEqual(save(later, "另一梯队")["status"], 200)
        self.assertEqual(save(first, "跌停\r\n备注", "down")["status"], 200)
        self.assertEqual(json.loads(self.request(route + first)["body"])["first_board_notes"], {first: "123"})
        updated = self.request(route + later, cached["headers"]["ETag"])
        self.assertEqual(updated["status"], 200)
        self.assertEqual(json.loads(updated["body"])["first_board_notes"], {first: "123", later: "另一梯队"})
        self.assertEqual(json.loads(self.request(route + later + "&boards=2")["body"])["first_board_notes"], {first: "123"})
        with patch("limit_down.snapshot", return_value={"status": "ok", "source": "fixture", "note": "",
                                                       "records": [{"code": "001229", "name": "测试股", "boards": 2}]}):
            down = json.loads(self.request("/api/date/limit-down?date=" + later)["body"])
        self.assertEqual(down["first_board_notes"], {first: "跌停\n备注"})
        self.assertEqual(save(first, "")["status"], 200)
        self.assertEqual(json.loads(self.request(route + later)["body"])["first_board_notes"], {later: "另一梯队"})
        self.assertEqual(save(None, "无日期")["status"], 400)
        self.server.read_only = True
        self.assertEqual(save(first, "禁止写入")["status"], 403)
        self.assertNotIn("first_board_notes", json.loads(self.request(route + first)["body"]))

    def test_upgrade_preserves_distinct_older_text_and_unresolved_tiers(self):
        first, later = "2026-10-13", "2026-10-14"
        db.set_settings(self.conn, calendar_dates=[first, later])
        db.save_day(self.conn, later, [{"code": "001229", "name": "测试股", "boards": 2}], "synthetic")
        with self.conn:
            self.conn.execute("DELETE FROM settings WHERE key='first_board_note_storage'")
            self.conn.executemany("INSERT INTO tier_notes VALUES (?,?,?,?)",
                                  [(first, "up", 1, "早期原文"), (later, "up", 2, "后来原文"), (later, "up", 5, "待核实")])
        with closing(db.connect(self.path)) as migrated:
            self.assertEqual(migrated.execute("SELECT content FROM first_board_notes").fetchone()[0], "后来原文")
            self.assertEqual(dict(migrated.execute("SELECT boards,content FROM tier_notes")), {1: "早期原文", 5: "待核实"})
        self.request("/api/tier-note", payload={"date": first, "direction": "up", "boards": 1, "content": "另一条"})
        original = json.loads(self.request("/api/date?sector=0&date=" + first)["body"])
        self.assertEqual(original["tier_notes"], {"1": "另一条"})
        self.assertEqual(original["first_board_notes"], {first: "后来原文"})

    def test_mixed_first_dates_leave_the_old_note_attached_to_its_original_tier(self):
        day = "2026-10-15"
        db.set_settings(self.conn, calendar_dates=["2026-10-13", "2026-10-14", day])
        with self.conn:
            self.conn.execute("INSERT INTO verified_suspension_days VALUES ('2026-10-14','001229','fixture','fixture')")
        snapshot = {"status": "ok", "source": "fixture", "note": "",
                    "records": [{"code": code, "name": "测试股", "boards": 2} for code in ("001229", "600001")]}
        with patch("limit_down.snapshot", return_value=snapshot) as fetch:
            self.request("/api/tier-note", payload={"date": day, "direction": "down", "boards": 2, "content": "旧梯队"})
            fetch.assert_called_once_with(self.path, day, cache_only=True)
            for first in ("2026-10-13", "2026-10-14"):
                self.request("/api/tier-note", payload={"first_board_date": first, "direction": "down", "content": first})
            data = json.loads(self.request("/api/date/limit-down?date=" + day)["body"])
        self.assertEqual(data["tier_notes"], {"2": "旧梯队"})
        self.assertEqual(data["first_board_notes"], {"2026-10-13": "2026-10-13", "2026-10-14": "2026-10-14"})

    def test_date_sector_can_be_loaded_after_the_main_board(self):
        self.server.query_cache = QueryCache(self.path)
        query = "date=2026-10-13&exclude_st=1"
        full = json.loads(self.request("/api/date?" + query)["body"])
        brief = json.loads(self.request("/api/date?" + query + "&sector=0")["body"])
        self.assertIsNone(brief["sector_similarity"])
        self.assertTrue(brief.pop("sector_pending"))
        result = self.request("/api/date/sector?" + query)
        sector = json.loads(result["body"])
        self.assertEqual(sector["date"], full["date"])
        brief["sector_similarity"] = sector["sector_similarity"]
        self.assertEqual(brief, full)
        self.assertEqual(self.request("/api/date/sector?" + query, result["headers"]["ETag"])["status"], 304)

    def test_tier_note_preserves_content_when_another_window_already_saved(self):
        path = "/api/tier-note"
        payload = {"first_board_date": "2026-10-13", "direction": "up", "content": "第一条", "original": ""}
        self.assertEqual(self.request(path, payload=payload)["status"], 200)
        self.assertEqual(self.request(path, payload={**payload, "content": "旧窗口输入"})["status"], 409)
        self.assertEqual(self.request(path, payload={**payload, "original": 1})["status"], 400)
        self.assertEqual(self.conn.execute("SELECT content FROM first_board_notes").fetchone()[0], "第一条")
        status = self.request(path, payload={**payload, "content": "已核实", "original": "第一条"})["status"]
        self.assertEqual(status, 200)

    def test_concurrent_sector_reads_share_only_the_same_filters_and_revision(self):
        self.server.query_cache = QueryCache(self.path)
        route = "/api/date/sector?date=2026-10-13&exclude_st=1"
        started, joined, release = Event(), Event(), Event()
        date_pool = db.date_pool

        class ObservedFuture(Future):
            def result(self):
                joined.set()
                return super().result(timeout=5)

        def pause_first_read(*args, **kwargs):
            pool = date_pool(*args, **kwargs)
            if not started.is_set():
                started.set()
                self.assertTrue(release.wait(5))
            return pool

        with patch("query_cache.Future", ObservedFuture), patch.object(db, "date_pool", side_effect=pause_first_read) as read, \
                ThreadPoolExecutor(max_workers=3) as workers:
            first = workers.submit(app.read_api, self.server, route)
            try:
                self.assertTrue(started.wait(5))
                same = workers.submit(app.read_api, self.server, "/api/date/sector?exclude_st=1&date=2026-10-13")
                self.assertTrue(joined.wait(5))
                other = workers.submit(app.read_api, self.server, route + "&exclude_gem=1")
                self.assertEqual(other.result(timeout=5)["data_status"], "ok")
                db.save_day(self.conn, "2026-10-13", [], "correction")
                updated = workers.submit(app.read_api, self.server, route).result(timeout=5)
                self.assertEqual(updated["sector_similarity"]["pool_total"], 0)
            finally:
                release.set()
            self.assertEqual(first.result(), same.result())
            self.assertEqual(first.result()["sector_similarity"]["pool_total"], 1)
            self.assertEqual(app.read_api(self.server, route), updated)
            self.assertEqual(read.call_count, 3, "a stale completion must not replace the new cache entry")

    def test_failed_sector_reads_are_retryable(self):
        self.server.query_cache = QueryCache(self.path)
        route = "/api/date/sector?date=2026-10-13"
        failed = {"date": "2026-10-13", "data_status": "failed", "provisional": False, "sector_similarity": None}
        with patch.object(db, "date_pool", side_effect=[RuntimeError("temporary"), failed]):
            with self.assertRaisesRegex(RuntimeError, "temporary"):
                app.read_api(self.server, route)
            self.assertEqual(app.read_api(self.server, route), failed)
        self.assertEqual(app.read_api(self.server, route)["data_status"], "ok")

    def test_bse_filter_isolates_date_cache_and_historical_sector_counts(self):
        self.server.query_cache = QueryCache(self.path)
        def stock(code, sector):
            return {"code": code, "name": code, "boards": 1, "industry": sector}
        first = stock("600001", "主板行业")
        old = stock("836871", "北交行业")
        bj = stock("920871", "北交行业")
        db.save_day(self.conn, "2026-10-13", [first, old], "synthetic")
        db.save_day(self.conn, "2026-10-14", [first, bj, stock("430001", "北交行业")], "synthetic")
        route = "/api/date?date=2026-10-14"
        full = json.loads(self.request(route)["body"])
        filtered = json.loads(self.request(route + "&exclude_bse=1")["body"])
        self.assertEqual(full["stats"]["total"], 3)
        self.assertEqual([row["code"] for row in filtered["rows"]], ["600001"])
        self.assertEqual(filtered["historical_similarity"]["current_total"], 1)
        self.assertEqual(filtered["sector_similarity"]["match"]["similarity_pct"], 100)
        self.assertEqual(filtered["sector_similarity"]["match"]["common_count"], 1)
        self.assertEqual(filtered["sector_similarity"], json.loads(
            self.request("/api/date/sector?date=2026-10-14&exclude_bse=1")["body"])["sector_similarity"])
        self.assertEqual(full["stats"], json.loads(self.request(route + "&exclude_bse=0")["body"])["stats"])
        snapshot = {"status": "ok", "source": "fixture", "note": "", "records": [first, old, bj, stock("900001", "其他")]}
        with patch("limit_down.snapshot", return_value=snapshot):
            down = app.read_api(self.server, "/api/date/limit-down?date=2026-10-14&exclude_bse=1")
        self.assertEqual([r["code"] for r in down["rows"]], ["600001", "900001"])
        self.assertEqual(down["stats"]["total"], 2)

    def test_star_filter_isolates_date_cache_and_counts(self):
        self.server.query_cache = QueryCache(self.path)
        day = "2026-10-14"
        main = {"code": "600001", "name": "主板样本", "boards": 1, "industry": "主板行业"}
        star = {"code": "688001", "name": "科创样本", "boards": 1, "industry": "科创行业"}
        cdr = {**star, "code": "689001"}
        db.save_day(self.conn, "2026-10-13", [main, star], "synthetic")
        db.save_day(self.conn, day, [main, star, cdr], "synthetic")

        route = f"/api/date?date={day}"
        full = json.loads(self.request(route)["body"])
        filtered = json.loads(self.request(route + "&exclude_star=1")["body"])
        self.assertEqual(full["stats"]["total"], 3)
        self.assertEqual([row["code"] for row in filtered["rows"]], ["600001"])
        self.assertEqual(filtered["historical_similarity"]["current_total"], 1)
        self.assertEqual(filtered["sector_similarity"]["match"]["similarity_pct"], 100)
        self.assertEqual(filtered["sector_similarity"], json.loads(
            self.request(f"/api/date/sector?date={day}&exclude_star=1")["body"])["sector_similarity"])
        self.assertEqual(full["stats"], json.loads(self.request(route + "&exclude_star=0")["body"])["stats"])

        snapshot = {"status": "ok", "source": "fixture", "note": "", "records": [main, star, cdr]}
        with patch("limit_down.snapshot", return_value=snapshot):
            down = app.read_api(self.server, f"/api/date/limit-down?date={day}&exclude_star=1")
        self.assertEqual([row["code"] for row in down["rows"]], ["600001"])
        self.assertEqual(down["stats"]["total"], 1)

    def test_metadata_reuses_archive_work_but_rechecks_live_state(self):
        self.server.query_cache = QueryCache(self.path)
        with patch.object(db, "meta", wraps=db.meta) as read, \
             patch.object(live_pool, "metadata", return_value={"dates": [], "polling": True}) as live:
            first = self.request("/api/meta")
            live.return_value = {"dates": [], "polling": False}
            repeated = self.request("/api/meta")
            self.assertNotIn("ETag", repeated["headers"])
            self.assertTrue(json.loads(first["body"])["live"]["polling"])
            self.assertFalse(json.loads(repeated["body"])["live"]["polling"])
            read.assert_called_once()

    def test_meta_and_tag_autocomplete_reuse_the_same_inventory(self):
        self.server.query_cache = QueryCache(self.path)
        with patch.object(app.tag_management, "catalog", wraps=app.tag_management.catalog) as catalog:
            metadata = json.loads(self.request("/api/meta")["body"])
            suggestions = json.loads(self.request("/api/tags")["body"])
            self.assertEqual(metadata["tag_order"], [tag["name"] for tag in suggestions["tags"]])
            self.assertEqual(metadata["tag_catalog_revision"], suggestions["revision"])
            catalog.assert_called_once()

    def test_outside_trading_hours_idle_checks_leave_cached_history_valid(self):
        live_pool.refresh(self.path, now=datetime.fromisoformat("2026-11-29T10:00:00+08:00"))
        revision = app.query_etag(self.path, self.stock_path)
        live_pool.refresh(self.path, now=datetime.fromisoformat("2026-11-29T10:01:00+08:00"))
        self.assertEqual(app.query_etag(self.path, self.stock_path), revision)

    def test_tags_notes_blacklist_and_corrected_archive_invalidate_cache(self):
        mutations = [lambda: db.save_stock_tags(self.conn, "001229", ["自定义标签"], 0),
                     lambda: db.save_stock_note(self.conn, "001229", "新增备注", 0),
                     lambda: db.save_blacklist(self.conn, "001229", "add"),
                     lambda: db.save_day(self.conn, "2026-10-13", [{"code": "001229", "name": "更正股", "boards": 2}], "correction")]
        previous = self.request(self.stock_path)
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                mutate()
                current = self.request(self.stock_path, previous["headers"]["ETag"])
                self.assertEqual(current["status"], 200)
                self.assertNotEqual(current["headers"]["ETag"], previous["headers"]["ETag"])
                previous = current
        stock = json.loads(previous["body"])["stock"]
        self.assertEqual(stock["tags"], ["自定义标签"])
        self.assertEqual(stock["note"], "新增备注")
        self.assertTrue(stock["blacklisted"])
        self.assertEqual(json.loads(previous["body"])["rows"][0]["boards"], 2)

    def test_wal_commit_and_checkpoint_are_both_observed(self):
        old = app.query_etag(self.path, self.stock_path)
        with closing(db.connect(self.path)) as writer:
            db.set_settings(writer, suspension_revision=1)
        committed = app.query_etag(self.path, self.stock_path)
        self.assertNotEqual(old, committed, "a WAL commit invalidates the old browser copy before checkpoint")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertNotEqual(old, app.query_etag(self.path, self.stock_path))

    def test_date_cache_observes_separate_seal_time_database(self):
        route = "/api/date?date=2026-10-13"
        first = self.request(route)
        self.assertEqual(self.request(route, first["headers"]["ETag"])["status"], 304)
        with closing(intraday.connect(intraday.store_path(self.path))) as minute, minute:
            minute.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)", ("2026-10-13", "{}", "test", "2026-11-24", ""))
        fresh = self.request(route, first["headers"]["ETag"])
        self.assertEqual(fresh["status"], 200)
        self.assertTrue(json.loads(fresh["body"])["time_coverage"]["cached"])

    def test_seven_cache_survives_live_updates_and_eviction_but_detects_historical_edits(self):
        day = "2026-10-13"
        route = "/api/seven-boards?exclude_st=1&exclude_gem=1"
        db.save_day(self.conn, day, [{"code": "001229", "name": "测试股", "boards": 7}], "fixture")
        with closing(intraday.connect(intraday.store_path(self.path))) as minute, minute:
            minute.execute("INSERT INTO seven_minutes VALUES (?,?,?,?,?)", (day, "001229", 10, "[[1,10.1]]", 1))
        self.server.query_cache = app.initialize_archive(self.path)
        first = self.request(route)
        etag = first["headers"]["ETag"]
        self.assertEqual(json.loads(first["body"])["rows"][0]["days"][6]["points"], [[1, 10.1]])

        db.set_settings(self.conn, auto_update_checked_at="later", live_update_status="polling")
        with closing(intraday.connect(intraday.store_path(self.path))) as minute, minute:
            minute.execute("INSERT INTO attempts VALUES (?,?,?,?)", (day, "001229", "checked", ""))
            minute.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)",
                           ("2026-10-14", "001229", "test", "ok", "", "checked", "", 10, "[]"))
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.server.query_cache = app.initialize_archive(self.path)
        self.server.query_cache.max_queries = 1
        self.server.query_cache.put("first", "revision", b"1")
        self.server.query_cache.put("second", "revision", b"2")
        with patch.object(db, "now_iso", return_value="2026-12-01T12:00:00+08:00"), \
             patch.object(app.seven_boards, "view", wraps=app.seven_boards.view) as view:
            self.assertEqual(self.request("/api/seven-boards?unused=2&exclude_gem=1", etag)["status"], 304)
            self.assertEqual(self.request("/api/seven-boards"), first)
            view.assert_not_called()

        db.save_stock_note(self.conn, "001229", "已更新", 0)
        edited = self.request(route, etag)
        self.assertEqual(edited["status"], 200)
        self.assertEqual(json.loads(edited["body"])["rows"][0]["note"], "已更新")
        with closing(intraday.connect(intraday.store_path(self.path))) as minute, minute:
            minute.execute("UPDATE seven_minutes SET points_json=? WHERE date=?", ("[[1,10.3]]", day))
        corrected = self.request(route, edited["headers"]["ETag"])
        self.assertEqual(corrected["status"], 200)
        self.assertEqual(json.loads(corrected["body"])["rows"][0]["days"][6]["points"], [[1, 10.3]])

    def test_query_parameters_database_and_program_version_separate_validators(self):
        original = app.query_etag(self.path, self.stock_path)
        for route in ("/api/stock?code=002579", self.stock_path + "&exclude_latest=1",
                      "/api/comparison?code=001229&peer=002579&exclude_st=1"):
            self.assertNotEqual(original, app.query_etag(self.path, route))
        other = self.root / "other.sqlite3"
        with closing(db.connect(other)):
            self.assertNotEqual(original, app.query_etag(other, self.stock_path))
        with patch.object(app_version, "VERSION", "different-build"):
            self.assertNotEqual(original, app.query_etag(self.path, self.stock_path))
        self.assertIsNone(app.query_etag(self.path, "/api/meta"))
        self.assertIsNone(app.query_etag(":memory:", self.stock_path))

    def test_pending_provisional_missing_and_errors_are_not_cached(self):
        cases = [(self.stock_path, {"cycle_verification_pending": True}),
                 ("/api/date?date=2026-11-24", {"provisional": True, "data_status": "provisional"}),
                 ("/api/date?date=2026-10-13", {"data_status": "missing"}), ("/api/missing", None)]
        for route, data in cases:
            with self.subTest(route=route, data=data), patch.object(app, "read_api", return_value=data):
                response = self.request(route)
                self.assertEqual(response["headers"]["Cache-Control"], "no-store")
                self.assertNotIn("ETag", response["headers"])
        response = self.request("/api/stock?code=bad")
        self.assertEqual(response["status"], 400)
        self.assertEqual(response["headers"]["Cache-Control"], "no-store")

    def test_cache_hits_keep_suspension_verification_and_date_checks(self):
        refresher = Mock()
        refresher.maybe_refresh_cycles.return_value = False
        self.server.suspension_refresher = refresher
        for route in (self.stock_path, "/api/comparison?code=001229&peer=002579", "/api/date?date=2026-10-13"):
            with patch.object(app, "read_api", return_value={"data_status": "ok"}) as read:
                first = self.request(route)
                read.reset_mock()
                cached = self.request(route, first["headers"]["ETag"])
                self.assertEqual(cached["status"], 304)
                read.assert_not_called()
        self.assertIn(unittest.mock.call("001229"), refresher.maybe_refresh_cycles.call_args_list)
        self.assertIn(unittest.mock.call("002579"), refresher.maybe_refresh_cycles.call_args_list)
        refresher.maybe_refresh.assert_called_once_with("2026-10-13")
        refresher.maybe_refresh_cycles.return_value = True
        with patch.object(app, "read_api", return_value={"cycle_verification_pending": True}) as read:
            response = self.request(self.stock_path, app.query_etag(self.path, self.stock_path))
            self.assertEqual(response["status"], 200)
            self.assertNotIn("ETag", response["headers"])
            read.assert_called_once()

    def test_write_during_query_does_not_label_old_data_with_a_new_validator(self):
        self.server.query_cache = QueryCache(self.path)
        def read(*_):
            db.set_settings(self.conn, suspension_revision=2)
            return {"rows": []}
        old = app.query_etag(self.path, self.stock_path)
        with patch.object(app, "read_api", side_effect=read):
            first = self.request(self.stock_path)
        self.assertEqual(first["headers"]["ETag"], old)
        self.assertIsNone(self.server.query_cache.get(self.stock_path, old))
        with patch.object(app, "read_api", return_value={"rows": []}) as fresh:
            self.assertEqual(self.request(self.stock_path, old)["status"], 200)
            fresh.assert_called_once()

    def test_other_archive_pages_reuse_cached_results_without_cycle_side_effects(self):
        self.server.suspension_refresher = Mock()
        routes = ("/api/tags", "/api/tag-stocks?tag=测试", "/api/blacklist", "/api/stock-tags?code=001229",
                  "/api/stock-note?code=001229", "/api/announcement", "/api/site-links",
                  "/api/shareholder-alerts?date=2026-10-13", "/api/stock-shareholders?code=001229&date=2026-10-13",
                  "/api/seven-boards?exclude_st=1&exclude_gem=1")
        for route in routes:
            with self.subTest(route=route), patch.object(app, "read_api", return_value={"date_status": "confirmed"}) as read:
                first = self.request(route)
                cached = self.request(route, first["headers"]["ETag"])
                self.assertEqual(cached["status"], 304)
                self.assertEqual(read.call_count, 1)
        self.server.suspension_refresher.maybe_refresh_cycles.assert_not_called()
        self.server.suspension_refresher.maybe_refresh.assert_not_called()

    def test_editing_notes_and_tags_refreshes_management_pages(self):
        note_route = "/api/stock-note?code=001229"
        first = self.request(note_route)
        db.save_stock_note(self.conn, "001229", "更新后的备注", 0)
        current = self.request(note_route, first["headers"]["ETag"])
        self.assertEqual(current["status"], 200)
        self.assertEqual(json.loads(current["body"])["content"], "更新后的备注")
        tag_route = "/api/stock-tags?code=001229"
        first = self.request(tag_route)
        db.save_stock_tags(self.conn, "001229", ["新的标签"], 0)
        current = self.request(tag_route, first["headers"]["ETag"])
        self.assertEqual(current["status"], 200)
        self.assertEqual(json.loads(current["body"])["tags"], ["新的标签"])
        first = self.request("/api/blacklist")
        db.save_blacklist(self.conn, "001229", "add")
        current = self.request("/api/blacklist", first["headers"]["ETag"])
        self.assertEqual(current["status"], 200)
        self.assertEqual(json.loads(current["body"])["rows"][0]["code"], "001229")

    def test_historical_minute_pages_and_seven_board_results_observe_minute_wal(self):
        routes = ("/api/intraday?date=2026-10-13", "/api/intraday/stock?date=2026-10-13&code=001229",
                  "/api/intraday/timeline?date=2026-10-13&multiple=10", "/api/intraday/comparison?date=2026-10-13",
                  "/api/seven-boards?exclude_st=1")
        with patch.object(db, "now_iso", return_value="2026-11-24T18:00:00+08:00"):
            for route in routes:
                with self.subTest(route=route), patch.object(app, "read_api", return_value={"status": "ok", "jobs": []}) as read:
                    first = self.request(route)
                    self.assertEqual(self.request(route, first["headers"]["ETag"])["status"], 304)
                    with closing(intraday.connect(intraday.store_path(self.path))) as minute, minute:
                        minute.execute("INSERT OR REPLACE INTO seal_times VALUES (?,?,?,?,?)",
                                       ("2026-10-13", "{}", route, "2026-11-24", ""))
                    self.assertEqual(self.request(route, first["headers"]["ETag"])["status"], 200)
                    self.assertEqual(read.call_count, 2)
            self.assertNotEqual(app.query_etag(self.path, routes[2]),
                                app.query_etag(self.path, routes[2].replace("multiple=10", "multiple=20")))

    def test_today_and_future_minute_queries_always_make_live_refresh_decisions(self):
        with patch.object(db, "now_iso", return_value="2026-11-24T09:30:00+08:00"):
            for route in ("/api/intraday", "/api/intraday/stock", "/api/intraday/timeline", "/api/intraday/comparison"):
                for suffix in ("", "?date=2026-11-24", "?date=2026-11-25"):
                    with self.subTest(route=route + suffix):
                        self.assertIsNone(app.query_etag(self.path, route + suffix))
                        with patch.object(app, "read_api", return_value={"status": "ok"}) as read:
                            response = self.request(route + suffix, 'W/"previous"')
                            self.assertEqual(response["status"], 200)
                            self.assertNotIn("ETag", response["headers"])
                            read.assert_called_once()
            first = app.query_etag(self.path, self.stock_path)
        with patch.object(db, "now_iso", return_value="2026-11-25T00:00:00+08:00"):
            self.assertNotEqual(first, app.query_etag(self.path, self.stock_path), "day-dependent profile flags renew after midnight")

    def test_unfinished_and_failed_new_page_results_are_not_saved(self):
        cases = [("/api/intraday/stock?date=2026-10-13&code=001229", {"status": "partial"}),
                 ("/api/intraday/stock?date=2026-10-13&code=001229", {"status": "ok", "needs_collection": True}),
                 ("/api/intraday/timeline?date=2026-10-13", {"jobs": [{"code": "001229"}]}),
                 ("/api/intraday/timeline?date=2026-10-13", {"time_coverage": {"missing": 1}}),
                 ("/api/stock-shareholders?code=001229&date=2026-10-13", {"date_status": "provisional"}),
                 ("/api/stock-shareholders?code=001229&date=2026-10-13", {"date_status": "confirmed", "status": "updating"})]
        for route, data in cases:
            with self.subTest(route=route, data=data), patch.object(app, "read_api", return_value=data):
                response = self.request(route)
                self.assertNotIn("ETag", response["headers"])
                self.assertEqual(response["headers"]["Cache-Control"], "no-store")
        for route in ("/api/meta", "/api/stock-market-values?code=001229&date=2026-11-24", "/api/stock-subsidiaries?code=001229"):
            self.assertIsNone(app.query_etag(self.path, route), "existing clock-based data refreshes stay active")


if __name__ == "__main__":
    unittest.main()

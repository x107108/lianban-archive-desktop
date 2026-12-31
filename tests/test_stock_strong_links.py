"""Mutual stock links and private relationship notes persist in the archive."""
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
from backup_db import snapshot
import database as db
import intraday
import live_pool
import local_preferences
import tag_management
from provider import DayResult
import stock_strong_links as links


STOCK = "000818"
PEER = "002786"
OTHER = "601811"
ROUTE = app.STOCK_STRONG_LINKS_ROUTE


class StockStrongLinkTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent / "test-data" / ("stock-strong-links-" + uuid4().hex)
        self.root.mkdir(parents=True)
        self.path = self.root / "archive.sqlite3"
        self.conn = db.connect(self.path)
        self.addCleanup(self.conn.close)
        db.save_day(self.conn, "2026-12-11", [{"code": code, "name": name, "boards": 1}
                    for code, name in ((STOCK, "航锦科技"), (PEER, "银宝山新"), (OTHER, "新华文轩"))], "synthetic")

    def change(self, action, **fields):
        return links.mutate(self.conn, {"code": STOCK, "peer_code": PEER, "action": action, **fields})

    def test_preview_uses_this_archives_profile_and_selected_tabs(self):
        selected = {"stock_preview_tab": "clues", "stock_preview_clue_tab": "strong-links",
                    "stock_preview_holder_tab": "float"}
        local_preferences.preferences(self.path, selected)
        self.assertEqual(local_preferences.preferences(self.path), selected)
        self.assertEqual(local_preferences.preferences(self.root / "other" / "archive.sqlite3"), {})
        with self.assertRaises(ValueError):
            local_preferences.preferences(self.path, {"stock_preview_clue_tab": "interactions"})
        with self.assertRaises(ValueError):
            local_preferences.preferences(self.path, {"stock_preview_clue_tab": "cohort"})
        regions = ["广东省", "四川省"]
        profile = tag_management.save_stock_tag_edit(self.conn, {
            "code": STOCK, "tags": ["测试标签"], "revision": 0,
            "province_overrides": regions, "previous_province_overrides": None})
        db.save_blacklist(self.conn, STOCK, "add")
        db.save_stock_note(self.conn, STOCK, "前一条", 0, note_date="2026-12-10", new_entry=True)
        db.save_stock_note(self.conn, STOCK, "后一条", 1, note_date="2026-12-11", new_entry=True)
        with app.LocalServer(0, self.path) as server:
            info = app.read_api(server, "/api/stock-tags?code=" + STOCK)
            rows = app.read_api(server, "/api/date?date=2026-12-11&sector=0")["rows"]
            peer = next(row for row in rows if row["code"] == STOCK)
            self.assertEqual(profile["initials"], "HJKJ")
            for row in (info, peer):
                self.assertEqual((row["initials"], row["registered_provinces"]), ("HJKJ", regions))
                self.assertTrue(row["blacklisted"])
                self.assertIn("测试标签", row["tags"])
            entries = app.read_api(server, "/api/stock-note?code=" + STOCK)["entries"]
            self.assertEqual([(r["note_date"],r["content"]) for r in entries],
                             [("2026-12-11", "后一条"), ("2026-12-10", "前一条")])
            self.assertEqual(app.read_api(server, "/api/stock-note?code=" + PEER)["entries"], [])
            self.assertIsNone(app.read_api(server, "/api/stock-preview/interactions"))

    def test_dated_cards_keep_all_peers_and_only_use_selected_day_local_data(self):
        links.install(self.conn)
        self.change("add")
        self.change("add", peer_code=OTHER)
        self.change("add_note", content="关联信息")
        db.save_stock_note(self.conn, PEER, "个股私人备注", 0)
        db.save_stock_tags(self.conn, OTHER, ["关联股标签"], 0)
        db.save_blacklist(self.conn, OTHER, "add")
        with self.conn:
            db.save_stock_region_overrides(self.conn, OTHER, ["四川省", "广东省"], None)
            self.conn.execute("INSERT INTO convertible_bonds VALUES (?,?,?,?,?,?)",
                              ("123456", OTHER, "样本转债", "2026-12-09", None, "2026-12-11"))
        day = "2026-12-10"
        live = DayResult(day, [{"code": OTHER, "name": "新华文轩", "boards": 2,
                                "first_time": "10:01:00", "close": 7, "total_market_cap": 3e9}], "ok", "", "")
        live_pool.save_snapshot(self.conn, live, now=datetime.fromisoformat(day + "T10:05:00+08:00"))
        with closing(intraday.connect(intraday.store_path(self.path))) as minute, minute:
            seal = {PEER: {"first_time": "09:36:00", "close": 5, "total_market_cap": 2e9}}
            minute.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)", (day, json.dumps(seal), "synthetic", day, ""))
            minute.execute("INSERT INTO free_float_snapshots VALUES (?,?,?,?)",
                           (day, json.dumps({PEER: 10000}), "synthetic", day))
        path = f"{ROUTE}?code={STOCK}&date={day}"
        with app.LocalServer(0, self.path) as server, patch("requests.get", side_effect=AssertionError("offline")):
            first, second = app.read_api(server, path)["rows"]
            self.assertNotIn("boards", first)
            self.assertEqual((second["boards"], second["first_time"], second["total_market_cap"]), (2, "10:01:00", 3e9))
            db.save_day(self.conn, day, [{"code": PEER, "name": "银宝山新", "boards": 3, "close": 5}], "synthetic")
            result = app.read_api(server, path)
            self.assertEqual((result["date"], result["code"]), (day, STOCK))
            peer, other = result["rows"]
            self.assertEqual((peer["code"], peer["initials"], peer["notes"][0]["content"]), (PEER, "YBSX", "关联信息"))
            self.assertNotIn("note", peer)
            self.assertNotIn("note_count", peer)
            self.assertEqual((peer["boards"], peer["first_time"], peer["close"]), (3, "09:36:00", 5))
            self.assertEqual((peer["total_market_cap"], peer["free_float_market_cap"]), (2e9, 5e8))
            self.assertEqual(other["registered_provinces"], ["四川省", "广东省"])
            self.assertIn("关联股标签", other["tags"])
            self.assertTrue(other["blacklisted"] and other["has_convertible_bond"])
            self.assertTrue({"boards", "first_time", "close", "total_market_cap"}.isdisjoint(other))
            self.assertEqual(app.read_api(server, f"{ROUTE}?code={STOCK}"), links.view(self.conn, STOCK))

    def test_optional_market_caps_enrichment_does_not_change_cached_quotes(self):
        day = "2026-12-11"
        with closing(intraday.connect(intraday.store_path(self.path))) as minute, minute:
            history = {PEER: {"shares_10k": 10000, "date": "2026-09-30", "basis": "report", "announced_date": "2026-10-23"}}
            minute.execute("INSERT INTO free_float_history VALUES (?,?,?,?)", (day, json.dumps(history), db.now_iso(), ""))
            minute.execute("INSERT INTO free_float_snapshots VALUES (?,?,?,?)",
                           ("2026-12-14", json.dumps({OTHER: 10000}), "synthetic", day))
        path = f"/api/date/market-caps?date={day}&codes={PEER},{OTHER}"
        server = SimpleNamespace(db_path=self.path)
        quotes = {code: {"close": 5, "total_market_cap": 2e9} for code in (PEER, OTHER)}
        with patch("market_values.fetch_daily_market_caps", return_value=quotes):
            result = app.read_api(server, path + "&free_float=1")["quotes"]
            self.assertEqual(result[PEER], {"close": 5, "total_market_cap": 2e9, "free_float_market_cap": 5e8,
                                            "free_float_date": "2026-09-30", "free_float_basis": "report",
                                            "free_float_announced_date": "2026-10-23"})
            self.assertNotIn("free_float_market_cap", result[OTHER])
            self.assertEqual(app.read_api(server, path)["quotes"][PEER], {"close": 5, "total_market_cap": 2e9})

    def test_date_matches_group_bidirectional_peers_with_only_visible_pair_notes(self):
        links.install(self.conn)
        self.change("add")
        self.change("add", peer_code=OTHER)
        self.change("add_note", content="未注明日期")
        self.change("add_note", content="早前记录", note_date="2026-12-01")
        removed = self.change("add_note", peer_code=OTHER, content="已删")["rows"][1]["notes"][0]
        self.change("delete_note", peer_code=OTHER, note_id=removed["id"], revision=0)
        notes = [{"note_date": "2026-12-01", "content": "早前记录"}, {"note_date": "", "content": "未注明日期"}]
        self.assertEqual(links.date_matches(self.conn, "2026-12-11"), {"date": "2026-12-11", "matches": {
            STOCK: [{"code": PEER, "name": "银宝山新", "notes": notes},
                    {"code": OTHER, "name": "新华文轩", "notes": []}],
            PEER: [{"code": STOCK, "name": "航锦科技", "notes": notes}],
            OTHER: [{"code": STOCK, "name": "航锦科技", "notes": []}],
        }})
        self.change("remove", peer_code=OTHER, note_versions=[])
        self.assertNotIn(OTHER, links.date_matches(self.conn, "2026-12-11")["matches"])

    def test_date_matches_only_use_selected_days_pool_and_close_supersedes_live(self):
        links.install(self.conn)
        self.change("add")
        day = "2026-12-14"
        self.assertEqual(links.date_matches(self.conn, day), {"date": day, "matches": {}})
        live = DayResult(day, [{"code": PEER, "name": "银宝山新", "boards": 2}], "ok", "", "")
        live_pool.save_snapshot(self.conn, live, now=datetime.fromisoformat(day + "T10:00:00+08:00"))
        self.assertEqual(links.date_matches(self.conn, day)["matches"],
                         {STOCK: [{"code": PEER, "name": "银宝山新", "notes": []}]})
        db.save_day(self.conn, day, [{"code": STOCK, "name": "航锦科技", "boards": 2}], "synthetic")
        self.assertEqual(links.date_matches(self.conn, day)["matches"],
                         {PEER: [{"code": STOCK, "name": "航锦科技", "notes": []}]})

    def test_bidirectional_links_and_multiple_optional_date_notes_persist_in_backup(self):
        links.install(self.conn)
        self.assertEqual(links.view(self.conn, STOCK), {"code": STOCK, "rows": []})
        first = self.change("add")
        self.assertEqual(self.change("add", code=PEER, peer_code=STOCK)["rows"][0]["code"], STOCK)
        self.assertEqual(links.view(self.conn, STOCK), first)
        self.change("add", peer_code=OTHER)
        undated = self.change("add_note", content="联动待观察")["rows"][0]["notes"][0]
        dated = self.change("add_note", content="第一次核对\r\n第二行", note_date="2026-12-11", note_time="13:10")
        notes = dated["rows"][0]["notes"]
        self.assertEqual(notes[0], {"id": notes[0]["id"], "revision": 0, "content": "第一次核对\n第二行",
                                   "note_date": "2026-12-11"})
        self.assertEqual(notes[1], {"id": undated["id"], "revision": 0, "content": "联动待观察", "note_date": ""})
        self.assertEqual(links.view(self.conn, PEER)["rows"], [
            {"code": STOCK, "name": "航锦科技", "initials": "HJKJ", "notes": notes}])
        self.assertEqual(links.view(self.conn, OTHER)["rows"][0]["notes"], [])
        self.assertEqual(db.get_stock_note(self.conn, STOCK)["entries"], [])

        self.change("update_note", code=PEER, peer_code=STOCK, note_id=undated["id"], revision=0, content="更新", note_date="2026-12-10")
        expected = links.view(self.conn, STOCK)
        with closing(db.connect(snapshot(self.path, self.root / "backup.sqlite3"))) as copied:
            self.assertEqual(links.view(copied, STOCK), expected)
            self.assertEqual(links.view(copied, STOCK)["rows"][0]["notes"][1]["note_date"], "2026-12-10")
            self.assertEqual(copied.execute("SELECT note_time FROM stock_strong_link_notes WHERE id=?", (notes[0]["id"],)).fetchone()[0], "")
        self.change("delete_note", note_id=undated["id"], revision=1)
        self.assertEqual(len(links.view(self.conn, PEER)["rows"][0]["notes"]), 1)
        self.change("remove", code=PEER, peer_code=STOCK, note_versions=[[notes[0]["id"], 0]])
        self.assertEqual(links.view(self.conn, PEER)["rows"], [])
        self.assertEqual(links.view(self.conn, STOCK)["rows"][0]["code"], OTHER)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM stock_strong_link_notes").fetchone()[0], 0)

    def test_note_direction_is_independent_per_note_and_relative_to_the_viewed_stock(self):
        links.install(self.conn)
        self.change("add", code=PEER, peer_code=STOCK)
        first = self.change("add_note", content="甲", direction="guide")["rows"][0]["notes"][0]
        notes = self.change("add_note", content="乙", direction="guided")["rows"][0]["notes"]
        self.assertEqual([note["direction"] for note in notes], ["guided", "guide"])
        reverse = [{**notes[0], "direction": "guide"}, {**first, "direction": "guided"}]
        self.assertEqual(links.view(self.conn, PEER)["rows"][0]["notes"], reverse)
        alerts = links.date_matches(self.conn, "2026-12-11")["matches"]
        for code, expected in ((STOCK, notes), (PEER, reverse)):
            self.assertEqual(alerts[code][0]["notes"], [
                {key: note[key] for key in ("note_date", "content", "direction")} for note in expected])

        edited = self.change("update_note", code=PEER, peer_code=STOCK, note_id=first["id"], revision=0,
                             content="甲", direction="guide")
        self.assertEqual(edited["rows"][0]["notes"][1]["direction"], "guide")
        with self.assertRaises(db.NoteConflictError):
            self.change("update_note", note_id=first["id"], revision=0, content="旧方向", direction="guide")
        # A client without a direction field can still update the text without clearing the guide.
        updated = self.change("update_note", note_id=first["id"], revision=1, content="新内容")
        self.assertEqual(updated["rows"][0]["notes"], [
            notes[0], {**first, "direction": "guided", "revision": 2, "content": "新内容"}])
        removed = self.change("delete_note", note_id=first["id"], revision=2)
        restored = self.change("restore_note", code=PEER, peer_code=STOCK, note_id=first["id"],
                               revision=removed["undo_revision"])
        self.assertEqual(restored["rows"][0]["notes"][1]["direction"], "guide")
        self.assertEqual(links.view(self.conn, STOCK)["rows"][0]["notes"][1]["direction"], "guided")

    def test_mutual_direction_is_symmetric_and_survives_edits_and_undo(self):
        links.install(self.conn)
        self.change("add")
        note = self.change("add_note", direction="mutual")["rows"][0]["notes"][0]
        self.assertEqual((note["direction"], note["note_date"], note["content"]), ("mutual", "", ""))
        self.assertEqual(links.view(self.conn, PEER)["rows"][0]["notes"], [note])

        note_id = note["id"]
        self.change("update_note", code=PEER, peer_code=STOCK, note_id=note_id, revision=0,
                    content="", direction="guide")
        self.assertEqual(links.view(self.conn, STOCK)["rows"][0]["notes"][0]["direction"], "guided")
        self.change("update_note", note_id=note_id, revision=1, content="", direction="mutual")
        self.change("update_note", note_id=note_id, revision=2, content="共同涨停", note_date="2026-12-11")
        removed = self.change("delete_note", note_id=note_id, revision=3)
        self.change("restore_note", code=PEER, peer_code=STOCK, note_id=note_id, revision=removed["undo_revision"])
        alerts = links.date_matches(self.conn, "2026-12-11")["matches"]
        expected = {"direction": "mutual", "content": "共同涨停", "note_date": "2026-12-11"}
        for code in (STOCK, PEER):
            self.assertEqual(links.view(self.conn, code)["rows"][0]["notes"], [{**expected, "id": note_id, "revision": 5}])
            self.assertEqual(alerts[code][0]["notes"], [expected])

    def test_direction_without_text_is_shared_with_the_peer_and_alerts(self):
        links.install(self.conn)
        self.change("add")
        for fields in ({}, {"note_date": "2026-12-11"}, {"direction": "other"}, {"direction": "guided", "content": 0}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.change("add_note", **fields)
        for fields in ({}, {"content": ""}, {"content": " \t\n", "note_date": "2026-12-11"}):
            saved = self.change("add_note", direction="guided", **fields)["rows"][0]["notes"][0]
            self.assertEqual((saved["content"], saved["direction"], saved["note_date"]),
                             ("", "guided", fields.get("note_date", "")))
            self.assertEqual(links.view(self.conn, PEER)["rows"][0]["notes"][0], {**saved, "direction": "guide"})
        self.change("update_note", note_id=saved["id"], revision=0, content="补充说明", note_date="2026-12-11")
        self.change("update_note", code=PEER, peer_code=STOCK, note_id=saved["id"], revision=1,
                    content="", note_date="2026-12-11")
        self.assertEqual(links.view(self.conn, STOCK)["rows"][0]["notes"][0], {**saved, "revision": 2})
        alerts = links.date_matches(self.conn, "2026-12-11")["matches"]
        for code, direction in ((STOCK, "guided"), (PEER, "guide")):
            self.assertEqual(alerts[code][0]["notes"][0],
                             {"direction": direction, "note_date": "2026-12-11", "content": ""})

    def test_input_and_pair_validation_preserve_other_notes(self):
        links.install(self.conn)
        for peer in (STOCK, "900000", "../xxx"):
            with self.subTest(peer=peer), self.assertRaises(ValueError):
                self.change("add", peer_code=peer)
        with self.assertRaises(ValueError):
            self.change("add_note", content="没有对应关系")
        self.change("add")
        self.change("add", peer_code=OTHER)
        note = self.change("add_note", content="关联独有")["rows"][0]["notes"][0]
        for fields in ({"content": " "}, {"content": "x" * 5001}, {"content": "x\0"},
                       {"direction": "other"}, {"direction": None},
                       {"note_date": "2026-02-30"}, {"note_date": 0}, {"note_date": "2026-12-11T09:31:07"}):
            with self.subTest(fields=str(fields)[:85]), self.assertRaises(ValueError):
                self.change("add_note", **({"content": "合法文字"} | fields))
        with self.assertRaises(ValueError):
            self.change("delete_note", peer_code=OTHER, note_id=note["id"], revision=0)
        self.assertEqual(links.view(self.conn, PEER)["rows"][0]["notes"], [note])

    def test_two_editors_can_save_different_notes_but_cannot_overwrite_or_remove_new_work(self):
        links.install(self.conn)
        self.change("add")
        first = self.change("add_note", content="甲")["rows"][0]["notes"][0]
        with self.assertRaises(db.NoteConflictError):
            self.change("remove", note_versions=[])
        second = self.change("add_note", content="乙")["rows"][0]["notes"][0]
        self.change("update_note", note_id=second["id"], revision=0, content="乙窗口")
        self.change("update_note", code=PEER, peer_code=STOCK, note_id=first["id"], revision=0, content="甲窗口")
        for action in ("delete_note", "update_note"):
            with self.subTest(action=action), self.assertRaises(db.NoteConflictError):
                self.change(action, note_id=second["id"], revision=0, content="旧窗口")
        with self.assertRaises(db.NoteConflictError):
            self.change("remove", note_versions=[[second["id"], 0], [first["id"], 0]])
        notes = links.view(self.conn, PEER)["rows"][0]["notes"]
        self.assertEqual([(n["content"], n["revision"]) for n in notes], [("乙窗口", 1), ("甲窗口", 1)])
        self.change("remove", note_versions=[[n["id"], n["revision"]] for n in notes])
        self.assertEqual(links.view(self.conn, STOCK)["rows"], [])

    def test_existing_notes_can_be_undone_after_migration_without_changing_their_identity(self):
        self.conn.execute("""CREATE TABLE stock_strong_link_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            low_code TEXT NOT NULL, high_code TEXT NOT NULL, content TEXT NOT NULL,
            note_date TEXT NOT NULL, note_time TEXT NOT NULL
        )""")
        with self.conn:
            self.conn.execute("INSERT INTO stock_strong_link_notes VALUES (?,?,?,?,?,?)",
                              (7, STOCK, PEER, "旧日关联备注", "2026-09-01", "09:31:07"))
        links.install(self.conn)
        links.install(self.conn)
        self.change("add")
        self.change("add", peer_code=OTHER)
        original = links.view(self.conn, STOCK)["rows"][0]["notes"][0]
        self.assertEqual(original, {"id": 7, "revision": 0, "content": "旧日关联备注",
                                    "note_date": "2026-09-01"})
        deleted = self.change("delete_note", note_id=7, revision=0)
        self.assertEqual(links.view(self.conn, PEER)["rows"][0]["notes"], [])
        self.assertEqual(links.view(self.conn, STOCK)["rows"][0]["notes"], [])
        with self.assertRaises(ValueError):
            self.change("update_note", note_id=7, revision=1, content="误改")
        with self.assertRaises(ValueError):
            self.change("restore_note", peer_code=OTHER, note_id=7, revision=1)
        with closing(db.connect(snapshot(self.path, self.root / "deleted-backup.sqlite3"))) as copied:
            self.assertEqual(links.view(copied, STOCK)["rows"][0]["notes"], [])
            restored = links.mutate(copied, {"code": PEER, "peer_code": STOCK, "action": "restore_note",
                                             "note_id": 7, "revision": deleted["undo_revision"]})
            self.assertEqual(restored["rows"][0]["notes"], [{**original, "revision": 2}])
        self.change("restore_note", code=PEER, peer_code=STOCK, note_id=7, revision=1)
        self.assertEqual(links.view(self.conn, STOCK)["rows"][0]["notes"], [{**original, "revision": 2}])
        updated = self.change("update_note", note_id=7, revision=2, content=" ", note_date="2026-09-02", note_time="11:30")
        self.assertEqual(updated["rows"][0]["notes"], [{**original, "revision": 3, "content": "", "note_date": "2026-09-02"}])
        self.assertEqual(self.conn.execute("SELECT note_time FROM stock_strong_link_notes WHERE id=7").fetchone()[0], "09:31:07")
        self.change("update_note", note_id=7, revision=3, content="补记", direction="guided")
        self.assertEqual(links.view(self.conn, PEER)["rows"][0]["notes"][0]["direction"], "guide")
        self.change("delete_note", note_id=7, revision=4)
        with self.assertRaises(db.NoteConflictError):
            self.change("restore_note", note_id=7, revision=1)
        self.change("remove", note_versions=[])
        self.change("add")
        with self.assertRaises(ValueError):
            self.change("restore_note", note_id=7, revision=5)

    def test_local_http_roundtrip_and_same_origin_guard(self):
        server = app.LocalServer(0, self.path)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def request(method, path, data=None, **headers):
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as client:
                if data is not None:
                    headers.setdefault("Content-Type", "application/json")
                client.request(method, path, json.dumps(data).encode() if data is not None else None, headers)
                response = client.getresponse()
                return response.status, json.loads(response.read())

        try:
            self.assertTrue(request("GET", "/api/meta")[1]["capabilities"]["stock_strong_links"])
            self.assertEqual(request("GET", ROUTE + "?code=" + STOCK), (200, {"code": STOCK, "rows": []}))
            daily = ROUTE + "?date=2026-12-11"
            self.assertIsNone(app.read_api(object(), daily))
            self.assertEqual(request("GET", daily, Origin="http://example.invalid")[0], 403)
            self.assertEqual(request("GET", ROUTE + "?date=2026-02-30")[0], 400)
            data = {"code": STOCK, "peer_code": PEER, "action": "add"}
            self.assertEqual(request("POST", ROUTE, data, Origin="http://example.invalid")[0], 403)
            with patch.object(server, "storage_config", self.root / "storage.json"):
                self.assertEqual(request("POST", ROUTE, data, **{"X-Archive-Id": "old-directory"})[0], 409)
            with patch.object(server, "read_only", True, create=True):
                self.assertEqual(request("POST", ROUTE, data)[0], 403)
                self.assertEqual(request("GET", daily)[0], 404)
            self.assertEqual(request("GET", ROUTE + "?code=" + STOCK, Host="example.invalid")[0], 403)
            self.assertEqual(request("POST", ROUTE, data, **{"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(request("POST", ROUTE, [data])[0], 400)
            self.assertEqual(request("POST", ROUTE, {**data, "date": "2026-02-30"})[0], 400)
            self.assertEqual(links.view(self.conn, STOCK)["rows"], [])
            dated = request("POST", ROUTE, {**data, "date": "2026-12-11"})
            self.assertEqual(dated, request("GET", daily + "&code=" + STOCK))
            self.assertEqual(dated[1]["rows"][0]["boards"], 1)
            self.assertEqual(request("POST", ROUTE, data)[1]["rows"][0]["code"], PEER)
            note = {**data, "action": "add_note", "content": "关系记录", "note_date": "2026-12-11",
                    "note_time": "09:31:07", "direction": "guide"}
            status, result = request("POST", ROUTE, note)
            self.assertEqual(status, 200)
            saved = result["rows"][0]["notes"][0]
            self.assertEqual(saved, {"id": saved["id"], "revision": 0, "content": "关系记录",
                                     "note_date": "2026-12-11", "direction": "guide"})
            self.assertEqual(request("GET", ROUTE + "?code=" + PEER)[1]["rows"][0]["notes"],
                             [{**saved, "direction": "guided"}])
            self.assertEqual(request("GET", daily), (200, links.date_matches(self.conn, "2026-12-11")))
            self.assertEqual(request("POST", ROUTE, {**data, "action": "remove", "note_versions": []})[0], 409)
            change = {**data, "note_id": saved["id"], "revision": saved["revision"]}
            self.assertEqual(request("POST", ROUTE, {**change, "action": "delete_note"})[1]["rows"][0]["notes"], [])
            self.assertEqual(request("POST", ROUTE, {**change, "action": "restore_note", "revision": 1})[1]["rows"][0]["notes"], [{**saved, "revision": 2}])
            self.assertEqual(request("POST", ROUTE, {**change, "action": "update_note", "content": "旧窗口"})[0], 409)
        finally:
            server.shutdown()
            worker.join()
            server.server_close()

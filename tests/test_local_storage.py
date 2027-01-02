"""Directory changes carry committed website data and redirect all subsequent writes."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
import database as db
import intraday
import intraday_timeline
import local_storage


class LocalStorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent.resolve() / "test-data" / f"storage-{uuid4().hex}"
        self.source = self.root / "原数据" / db.DEFAULT_DB.name
        self.target = self.root / "新数据"
        self.config = self.root / ".lianban-storage.json"
        self.patch(db, "DEFAULT_DB", self.source)
        self.patch(db, "STORAGE_CONFIG", self.config)
        self.patch(app.industry.Refresher, "maybe_refresh")
        self.patch(app.suspension.Refresher, "maybe_refresh")
        self.patch(app.suspension.Refresher, "maybe_refresh_cycles")
        self.patch(app.live_update.Refresher, "start")
        self.patch(app.live_pool, "refresh")
        self.patch(app.intraday_backfill.Refresher, "run")
        self.patch(app.leader_refresh.Refresher, "run")
        self.patch(app.closing_speed, "collect")
        self.patch(app.seal_monitor.Refresher, "_run")
        self.patch(app.seven_boards, "collect")
        self.server = app.LocalServer(0, db.local_db_path(), self.config)
        self.server.start_data_services()
        worker = Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.stop_data_services, wait=True)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def patch(self, obj, name, value=None):
        manager = patch.object(obj, name) if value is None else patch.object(obj, name, value)
        self.addCleanup(manager.stop)
        return manager.start()

    def request(self, route="/api/settings/storage", data=None, **headers):
        body = None if data is None else json.dumps(data).encode()
        request = Request(f"http://127.0.0.1:{self.server.server_port}{route}", data=body,
                          headers={"Content-Type": "application/json", **headers})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def switch(self, directory):
        status, result = self.request(data={"directory": str(directory)})
        self.assertEqual(status, 202, result)
        return self.wait_for_storage(result)

    def wait_for_storage(self, result, route="/api/settings/storage"):
        deadline = monotonic() + 10
        while result["status"] in ("choosing", "switching") and monotonic() < deadline:
            sleep(.02)
            _, result = self.request(route)
        return result

    def test_ebk_location_defaults_to_desktop_and_persists_independently(self):
        route = "/api/settings/industry-ebk"
        self.assertEqual(self.request(route)[1]["directory"], str(local_storage.desktop_directory()))
        self.target.mkdir()
        with patch.object(local_storage, "pick_directory", return_value=str(self.target)) as picker:
            status, pending = self.request(route, {"choose": True})
            self.assertEqual((status, pending["status"]), (202, "choosing"))
            saved = self.wait_for_storage(pending, route)
        self.assertEqual(picker.call_args.args[1], "选择 EBK 导出文件夹")
        self.assertEqual((saved["status"], saved["directory"]), ("saved", str(self.target)))
        self.assertFalse(self.config.exists())
        self.assertEqual(self.server.db_path, self.source)
        with app.LocalServer(0, self.source, self.config) as restarted:
            self.assertEqual(restarted.ebk_directory, self.target)
        with patch.object(local_storage, "pick_directory", return_value=""):
            _, pending = self.request(route, {"choose": True})
            self.assertEqual(self.wait_for_storage(pending, route)["directory"], str(self.target))

    def test_ebk_location_rejects_non_folder_and_external_changes(self):
        route = "/api/settings/industry-ebk"
        self.assertEqual(self.request(route, {"directory": "relative"})[0], 400)
        self.assertEqual(self.request(route, {"directory": str(self.source)})[0], 400)
        self.assertEqual(self.request(route, {"directory": str(self.source.parent)}, Origin="https://other.example")[0], 403)
        self.assertFalse(self.server.ebk_config.exists())

    def test_picking_a_folder_switches_without_a_second_post(self):
        with patch.object(local_storage, "pick_directory", return_value=str(self.target)) as picker:
            status, pending = self.request(data={"choose": True})
            self.assertEqual((status, pending["status"]), (202, "choosing"))
            result = self.wait_for_storage(pending)
        picker.assert_called_once_with(self.source.parent)
        self.assertEqual((result["status"], result["directory"]), ("saved", str(self.target)))
        self.assertEqual(db.local_db_path().parent, self.target)

    def test_canceling_the_folder_dialog_keeps_the_active_archive(self):
        with patch.object(local_storage, "pick_directory", return_value=""):
            status, pending = self.request(data={"choose": True})
            self.assertEqual((status, pending["status"]), (202, "choosing"))
            result = self.wait_for_storage(pending)
        self.assertEqual((result["status"], result["directory"]), ("ready", str(self.source.parent)))
        self.assertFalse(self.config.exists())

    def test_moves_archive_wal_minute_database_and_raw_cache_before_redirecting_writes(self):
        _, settings = self.request()
        self.assertEqual(settings["directory"], str(self.source.parent))
        self.assertEqual(settings["default_directory"], str(self.source.parent))
        with closing(db.connect(self.source)) as conn:
            db.save_day(conn, "2026-11-27", [
                {"code": "000001", "name": "测试甲", "boards": 1},
                {"code": "600001", "name": "测试乙", "boards": 2},
            ], "synthetic")
            db.save_blacklist(conn, "000001", "add")
            db.save_stock_note(conn, "000001", "原备注", 0)
            db.save_stock_tags(conn, "000001", ["原标签"], 0)
            self.assertTrue(Path(str(self.source) + "-wal").is_file())
            minute = intraday.store_path(self.source)
            with closing(intraday.connect(minute)) as minutes, minutes:
                minutes.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)",
                                ("2026-11-27", "{}", "synthetic", db.now_iso(), "raw/source.json"))
            raw = self.source.parent / "raw" / "source.json"
            raw.parent.mkdir()
            raw.write_text("{}", encoding="utf-8")
            self.target.mkdir()
            result = self.switch(self.target)
            self.assertEqual(result["status"], "saved", result)
            self.assertEqual(result["directory"], str(self.target))
            active = self.target / self.source.name
            self.assertEqual(db.local_db_path(), active)
            self.assertEqual(self.server.query_cache.path.parent, self.target)
            self.assertEqual(self.server.closing_speed_collector.archive_path, active)
            self.assertEqual(self.server.seal_refresher.archive_path, active)
            self.assertEqual(self.server.archive_refresher.path, active)
            self.assertEqual(self.server.leader_refresher.path, active)
            self.assertEqual(self.server.minute_live_refresher.path, active)
            self.assertEqual(self.server.minute_backfill_refresher.path, active)
            self.assertTrue(self.server.minute_live_refresher.live)
            self.assertFalse(self.server.minute_backfill_refresher.live)
            self.assertEqual(intraday_timeline.cached_seal_times(active, "2026-11-27")["source"], "synthetic")
            self.assertEqual((self.target / "raw" / raw.name).read_text(encoding="utf-8"), "{}")
            self.assertEqual(self.request("/api/stock-note?code=000001")[1]["content"], "原备注")
            with closing(db.connect(active)) as copied:
                self.assertEqual(db.get_stock_note(copied, "000001")["content"], "原备注")
                self.assertEqual(db.get_stock_tags(copied, "000001")["tags"], ["原标签"])
            self.assertEqual(self.request("/api/blacklist")[1]["total"], 1)
            status, result = self.request("/api/blacklist", {"code": "600001", "action": "add"})
            self.assertEqual((status, result["total"]), (200, 2))
            self.assertEqual(db.get_blacklist(conn)["total"], 1)

    def test_stale_note_editor_cannot_write_to_another_archive_with_matching_entry_and_revision(self):
        self.target.mkdir()
        for path, content in ((self.source, "原目录备注"), (self.target / self.source.name, "新目录备注")):
            with closing(db.connect(path)) as conn:
                db.save_day(conn, "2026-12-11", [{"code": "000001", "name": "测试甲", "boards": 1},
                                                 {"code": "600001", "name": "测试乙", "boards": 1}], "synthetic")
                db.save_stock_note(conn, "000001", content, 0)
        old = {"X-Archive-Id": self.request("/api/meta")[1]["storage_id"]}
        route = "/api/stock-note"
        original = self.request(route + "?code=000001")[1]
        payload = {"code": "000001", "entry_id": original["latest_entry_id"],
                   "revision": original["revision"], "content": "旧窗口输入"}
        self.assertEqual(self.switch(self.target)["status"], "saved")
        current = self.request(route + "?code=000001")[1]
        self.assertEqual((current["latest_entry_id"], current["revision"]), (payload["entry_id"], payload["revision"]))
        for headers in (old, {}):
            status, rejected = self.request(route, payload, **headers)
            self.assertEqual(status, 409)
            self.assertTrue(rejected["storage_changed"])
        self.assertEqual(self.request(route + "?code=000001")[1]["content"], "新目录备注")
        with closing(db.connect(self.source)) as conn:
            self.assertEqual(db.get_stock_note(conn, "000001")["content"], "原目录备注")
        fresh = {"X-Archive-Id": self.request("/api/meta")[1]["storage_id"]}
        self.assertEqual(self.request(route, {**payload, "content": "新窗口输入"}, **fresh)[0], 200)

    def test_copied_preferences_follow_the_archive_and_each_folder_keeps_its_changes(self):
        route = "/api/settings/preferences"
        status, source = self.request(route)
        self.assertEqual(status, 200)
        status, _ = self.request(route, {"storage_id": source["storage_id"], "values": {"relation_height": 960}})
        self.assertEqual(status, 200)

        self.assertEqual(self.switch(self.target)["status"], "saved")
        status, copied = self.request(route)
        self.assertEqual((status, copied["values"]["relation_height"]), (200, 960))
        self.assertNotEqual(copied["storage_id"], source["storage_id"])
        status, _ = self.request(route, {"storage_id": source["storage_id"], "values": {"relation_height": 800}})
        self.assertEqual(status, 409)
        status, _ = self.request(route, {"storage_id": copied["storage_id"], "values": {"relation_height": 1200}})
        self.assertEqual(status, 200)

        self.assertEqual(self.switch(self.source.parent)["status"], "saved")
        self.assertEqual(self.request(route)[1]["values"]["relation_height"], 960)
        self.assertEqual(self.switch(self.target)["status"], "saved")
        self.assertEqual(self.request(route)[1]["values"]["relation_height"], 1200)

    def test_refuses_unrelated_or_incomplete_directories_and_keeps_the_current_archive(self):
        self.assertEqual(self.request(data={"directory": "relative"})[0], 400)
        self.assertEqual(self.request(data={"directory": str(self.source.parent / "nested")})[0], 400)
        self.assertEqual(self.request(data={"directory": str(self.target)}, Origin="https://other.example")[0], 403)
        self.target.mkdir()
        unrelated = self.target / self.source.name
        with closing(sqlite3.connect(unrelated)) as conn:
            conn.execute("CREATE TABLE unrelated (value)")
        result = self.switch(self.target)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["directory"], str(self.source.parent))
        self.assertFalse(self.config.exists())
        with closing(sqlite3.connect(unrelated)) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master").fetchall(), [("unrelated",)])
        (self.target / ".lianban-copying").touch()
        self.assertIn("未完成", self.switch(self.target)["error"])
        self.assertEqual(self.request("/api/meta")[0], 200)

    def test_opens_an_existing_archive_without_overwriting_its_data(self):
        with closing(db.connect(self.target / self.source.name)) as other:
            db.save_day(other, "2026-11-26", [{"code": "000002", "name": "已有", "boards": 1}], "synthetic")
            db.save_blacklist(other, "000002", "add")
        self.assertEqual(self.switch(self.target)["status"], "saved")
        self.assertEqual(self.request("/api/blacklist")[1]["rows"][0]["code"], "000002")
        self.assertEqual(self.switch(self.source.parent)["status"], "saved")
        self.assertEqual(self.request("/api/blacklist")[1]["total"], 0)

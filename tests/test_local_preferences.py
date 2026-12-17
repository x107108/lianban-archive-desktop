"""Verify local preference migration, concurrent histories, and archive isolation."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import app


class LocalPreferenceTests(unittest.TestCase):
    def setUp(self):
        self.archive = Path(__file__).parent.resolve() / "test-data" / uuid4().hex / "archive.sqlite3"
        self.server = app.LocalServer(0, self.archive)
        worker = Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def request(self, data=None, **headers):
        url = f"http://127.0.0.1:{self.server.server_port}/api/settings/preferences"
        req = Request(url, data=None if data is None else json.dumps(data).encode(),
                      headers={"Content-Type": "application/json", **headers})
        try:
            res = urlopen(req, timeout=5)
        except HTTPError as exc:
            res = exc
        with res:
            return res.status, json.load(res)

    def test_migration_preserves_existing_preferences_and_is_private(self):
        status, initially = self.request()
        self.assertEqual((status, initially["values"]), (200, {}))
        storage_id = initially["storage_id"]
        status, _ = self.request({"storage_id": storage_id, "values": {"exclude_st": False}})
        self.assertEqual(status, 200)
        migrated = {"exclude_st": True, "recent_stocks": [{"code": "000001", "name": "甲"}],
                    "relation_height": 970, "shareholder_blocked_types": [["保险", False]]}
        for _ in range(2):
            status, result = self.request({"storage_id": storage_id, "values": migrated, "migrate": True})
            self.assertEqual((status, result["values"]), (200, {**migrated, "exclude_st": False}))
        self.assertTrue(self.archive.with_name("personal-preferences.sqlite3").is_file())
        self.assertTrue(app.read_api(self.server, "/api/meta")["capabilities"]["personal_preferences"])
        public = SimpleNamespace(db_path=self.archive, read_only=True)
        self.assertIsNone(app.read_api(public, "/api/settings/preferences"))
        self.assertNotIn("personal_preferences", app.read_api(public, "/api/meta")["capabilities"])

    def test_market_filters_round_trip_independently(self):
        _, first = self.request()
        filters = {"exclude_bse": False, "relation_exclude_bse": True, "seven_bse": False,
                   "abnormal_bse": True, "compare_bse": False, "exclude_star": False, "abnormal_star": True}
        self.assertEqual(self.request({"storage_id": first["storage_id"], "values": filters})[0], 200)
        self.assertEqual(self.request()[1]["values"], filters)

    def test_deferred_industries_round_trip_by_date_and_list(self):
        _, first = self.request()
        key = "deferred_industry_columns"
        order = {"2026-12-14/up": ["中央国资", "汽车"], "2026-12-14/broken": ["能源"],
                 "2026-12-11/down": ["消费"]}
        body = {"storage_id": first["storage_id"], "values": {key: order}}
        self.assertEqual(self.request(body)[0], 200)
        for invalid in (["汽车"], {"2026-12-14/other": ["汽车"]}, {"2026-12-14/up": [1]}, {"up": ["能源"]}):
            self.assertEqual(self.request({**body, "values": {key: invalid}})[0], 400)
        self.assertEqual(self.request()[1]["values"][key], order)
        self.assertEqual(self.request({**body, "values": {key: {}}})[0], 200)
        self.assertEqual(self.request()[1]["values"][key], {})

    def test_search_default_sort_is_optional_and_validated(self):
        _, first = self.request()
        self.assertNotIn("search_default_sort", first["values"])
        for mode in ("subgroup", "time"):
            values = {"search_default_sort": mode}
            self.assertEqual(self.request({"storage_id": first["storage_id"], "values": values})[0], 200)
            self.assertEqual(self.request()[1]["values"], values)
        for invalid in ("unknown", ["time"], {"sort": "time"}, True, None):
            values = {"search_default_sort": invalid}
            self.assertEqual(self.request({"storage_id": first["storage_id"], "values": values})[0], 400)
        self.assertEqual(self.request()[1]["values"], {"search_default_sort": "time"})

    def test_validates_before_saving_and_refuses_stale_or_external_writes(self):
        _, state = self.request()
        body = {"storage_id": state["storage_id"], "values": {"relation_height": 800}}
        self.assertEqual(self.request({**body, "values": {"exclude_st": False, "relation_height": "880"}})[0], 400)
        self.assertEqual(self.request({**body, "storage_id": "old-directory"})[0], 409)
        self.assertEqual(self.request(body, Origin="https://another.example")[0], 403)
        self.assertEqual(self.request(None, Host="another.example")[0], 403)
        self.assertEqual(self.request()[1]["values"], {})

    def test_multiple_tabs_opening_stocks_preserve_both_visits(self):
        _, state = self.request()
        stocks = [{"code": "000001", "name": "甲"}, {"code": "000002", "name": "乙"}]
        def visit(stock):
            return self.request({"storage_id": state["storage_id"], "values": {"recent_stocks": [stock]}})[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(visit, stocks)), [200, 200])
        self.assertCountEqual(self.request()[1]["values"]["recent_stocks"], stocks)
        self.assertEqual(visit(stocks[0]), 200)
        self.assertEqual(self.request()[1]["values"]["recent_stocks"], stocks)

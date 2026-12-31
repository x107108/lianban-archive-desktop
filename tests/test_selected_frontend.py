"""Check the desktop frontend against an isolated archive."""
from contextlib import closing
import gzip
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4

import app
import database as db
import local_assets
import seal_monitor


class SelectedFrontendTests(unittest.TestCase):
    def test_page_preserves_script_order_and_compression(self):
        html = (app.WEB / "index.html").read_text(encoding="utf-8")
        assets = local_assets.page_assets(app.WEB, html)
        page = assets["/"][1].decode()
        self.assertIn('id="nav-validation"', page)
        self.assertIn('id="stock-view"', page)
        self.assertIn('id="stock-preview"', page)
        self.assertIn("NotoSansSC-Common.woff2", page)
        for key in ("/", "/archive.css", "/archive.js"):
            _, raw, zipped = assets[key]
            self.assertEqual(gzip.decompress(zipped), raw)
        script = assets["/archive.js"][1]
        self.assertIn((app.WEB / "model-validation.js").read_bytes(), script)
        self.assertLess(script.index((app.WEB / "ui-theme.js").read_bytes()),
                        script.index((app.WEB / "app.js").read_bytes()))
        self.assertIn((app.WEB / "intraday-compare.js").read_bytes(), script)
        for name in ("preview-groups.js", "stock-strong-links.js", "stock-preview-history.js",
                     "stock-preview-rounds.js", "preview-holders.js", "stock-preview.js"):
            self.assertIn((app.WEB / name).read_bytes(), script)
        self.assertIn((app.WEB / "stock-preview.css").read_bytes(), assets["/archive.css"][1])

    def test_standalone_rankings_and_dated_cache(self):
        path = Path(__file__).parent / "test-data" / ("selected-" + uuid4().hex) / "archive.sqlite3"
        day, following = "2026-12-07", "2026-12-08"
        with closing(db.connect(path)) as conn:
            db.set_settings(conn, range_start=day, range_end=following, calendar_dates=[day, following])
            for height, current in enumerate((day, following), 1):
                db.save_day(conn, current, [dict(name="样本", code="600001", boards=height,
                                                  first_time="13:01:00", close=11)], "synthetic")
        server = SimpleNamespace(db_path=path, read_only=True, realtime=True)
        result = app.read_api(server, "/api/model-validation?model=afternoon-first&period=60")
        self.assertEqual(len(result["presets"]), 4)
        self.assertEqual(result["samples"][0]["result"], "hit")
        self.assertNotIn("models", result)
        with self.assertRaises(ValueError):
            app.read_api(server, "/api/model-validation?model=custom-1")
        self.assertIn("tail", app.read_api(SimpleNamespace(db_path=path), "/api/date/closing-speed?date=" + day))
        route = "/api/date?date=" + day
        with closing(seal_monitor.connect(path)) as seals:
            before = app.query_etag(path, route)
            with seals:
                seals.execute("INSERT INTO seal_days(date,records) VALUES (?,?)", (following, "{}"))
            self.assertEqual(before, app.query_etag(path, route))
            with seals:
                seals.execute("INSERT INTO seal_days(date,records) VALUES (?,?)", (day, "{}"))
            self.assertNotEqual(before, app.query_etag(path, route))
        tag = app.query_etag(path, "/api/model-validation")
        path.with_name("first_seal_reviews.json").write_text("{}", encoding="utf-8")
        self.assertNotEqual(tag, app.query_etag(path, "/api/model-validation"))

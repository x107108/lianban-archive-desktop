"""Verify archive search broken-board data without calling upstream services."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import mkdtemp
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests

import app
import database as db
import intraday
import intraday_sources
import limit_broken


DAY = "2026-04-02"
OTHER_DAY = "2026-04-03"
CHECKED_AT = f"{DAY}T15:36:00+08:00"


def record(code="000001", name="测试银行", **fields):
    return {"date": DAY, "code": code, "name": name, "market": db.market_for(code), "boards": 0,
            "close": 18.23, "pct_change": 9.15, "stock_type": "broken", "first_time": "09:30:00",
            "broken_time": "10:05:12", **fields}


class BrokenDetailTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("requests.post", side_effect=requests.Timeout))
        self.archive = Path(mkdtemp(prefix="lianban-broken-")) / "archive.sqlite3"
        self.local = SimpleNamespace(db_path=self.archive)
        self.conn = db.connect(self.archive)
        self.addCleanup(self.conn.close)
        db.set_settings(self.conn, calendar_dates=[DAY, OTHER_DAY])

    def query(self, day=DAY, more=""):
        return app.read_api(self.local, f"/api/date/limit-broken?date={day}{more}")

    def seed(self, rows, checked_at=CHECKED_AT):
        with closing(intraday.connect(intraday.store_path(self.archive))) as collector, collector:
            collector.execute("INSERT INTO broken_pools VALUES (?,?,?,?,?)",
                              (DAY, json.dumps(rows), "选股宝", checked_at, "fixture"))

    def test_cached_pool_filters_and_enriches_without_fetching(self):
        rows = [record(), record("300001", "创业测试"), record("688001", "科创测试"),
                record("920001", "北交测试"), record("000002", "*ST测试"), record("000003", "已回封")]
        self.seed(rows)
        db.save_day(self.conn, DAY, [{**rows[-1], "boards": 1}], "test")
        db.save_day(self.conn, OTHER_DAY, [{**rows[0], "date": OTHER_DAY, "boards": 1}], "test")
        db.save_stock_tags(self.conn, "000001", ["验证标签"], 0)
        db.save_stock_note(self.conn, "000001", "验证备注", 0)
        db.save_blacklist(self.conn, "000001", "add")
        self.conn.commit()
        with patch("intraday_sources.fetch_broken_pool") as collect:
            result = self.query(more="&exclude_st=1&exclude_gem=1&exclude_star=1&exclude_bse=1")
            self.assertEqual((result["data_status"], result["stats"]["total"], result["needs_collection"]), ("ok", 1, False))
            row, = result["rows"]
            self.assertEqual((row["code"], row["first_time"], row["broken_time"], row["close"], row["pct_change"]),
                             ("000001", "09:30:00", "10:05:12", 18.23, 9.15))
            self.assertEqual(row["initials"], "CSYH")
            self.assertEqual(row["note"], "验证备注")
            self.assertTrue(row["archived"] and row["blacklisted"] and row["broken"])
            self.assertIn("验证标签", row["tags"])
            self.assertEqual({row["code"] for row in self.query()["rows"]}, {row["code"] for row in rows[:-1]})
            collect.assert_not_called()

    def test_missing_date_and_verified_filtered_zero_remain_distinct(self):
        self.seed([record("300001", "创业测试")])
        self.assertEqual(self.query(more="&exclude_gem=1")["stats"]["total"], 0)
        with patch("intraday_sources.fetch_broken_pool") as collect:
            missing = self.query(OTHER_DAY)
            self.assertEqual((missing["data_status"], missing["stats"]["total"], missing["needs_collection"]),
                             ("missing", None, True))
            unknown = self.query("2026-04-04", "&refresh=1")
            self.assertEqual((unknown["data_status"], unknown["stats"]["total"], unknown["needs_collection"]),
                             ("closed", None, False))
            collect.assert_not_called()

    def test_refresh_retains_unconfirmed_snapshot_on_failure(self):
        self.seed([record()], f"{DAY}T14:01:00+08:00")
        with (patch("intraday_sources.fetch_broken_pool", side_effect=requests.Timeout) as collect,
              patch("limit_broken._collect_fallback", return_value=None)):
            result = self.query(more="&refresh=1")
        collect.assert_called_once_with(self.archive, DAY)
        self.assertEqual((result["data_status"], result["stats"]["total"], result["stale"]), ("provisional", 1, True))

    def test_live_timeout_skips_primary_retry_and_rejects_wrong_day_backup(self):
        stamp = f"{DAY}T10:01:00+08:00"
        self.seed([record()], stamp)
        wrong_day = Mock()
        wrong_day.json.return_value = {"rc": 0, "data": {"qdate": OTHER_DAY.replace("-", "")}}
        with (patch.object(db, "now_iso", return_value=f"{DAY}T10:02:00+08:00"),
              patch("requests.get", side_effect=[requests.Timeout, wrong_day]) as get):
            result = self.query(more="&refresh=1")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["pool_name"], "limit_up_broken")
        self.assertEqual(get.call_args_list[1].args[0], limit_broken.EASTMONEY_URL)
        self.assertTrue(result["stale"])
        self.assertEqual((result["fetched_at"], result["rows"][0]["code"]), (stamp, "000001"))

    def test_live_backup_is_reused_until_due_then_primary_recovers(self):
        first = f"{DAY}T10:10:00+08:00"
        backup = [record("600001", broken_time=None), record("300001", broken_time=None)]
        with (patch.object(db, "now_iso", return_value=first) as clock,
              patch.object(intraday_sources, "fetch_broken_pool", side_effect=requests.Timeout) as primary,
              patch.object(limit_broken, "_eastmoney_rows", return_value=backup) as eastmoney):
            result = self.query(more="&refresh=1&exclude_gem=1")
            self.assertEqual((result["source"], result["stats"]["total"]), (limit_broken.EASTMONEY_SOURCE, 1))
            self.assertTrue(result["provisional"])
            self.assertFalse(result["needs_collection"] or result["stale"])
            self.assertIsNone(result["rows"][0]["broken_time"])
            self.assertFalse(intraday.broken_pool_view(self.archive, DAY)["rows"])
            self.assertEqual(intraday.minute_broken_pool(self.archive, DAY)["rows"], backup)
            clock.return_value = f"{DAY}T10:10:45+08:00"
            self.assertEqual(self.query(more="&refresh=1")["stats"]["total"], 2)
            primary.assert_called_once()
            eastmoney.assert_called_once()
            clock.return_value = f"{DAY}T10:11:00+08:00"
            primary.side_effect = lambda path, day: self.seed([record()], clock.return_value)
            recovered = self.query(more="&refresh=1")
            self.assertEqual(primary.call_count, 2)
            eastmoney.assert_called_once()
            self.assertEqual((recovered["source"], recovered["rows"][0]["code"]), ("选股宝", "000001"))
            self.assertEqual(self.query(), recovered)
            self.assertEqual(intraday.minute_broken_pool(self.archive, DAY)["source"], "选股宝")

    def test_live_outage_preserves_newest_same_day_snapshot_and_retries(self):
        self.seed([record()], f"{DAY}T10:01:00+08:00")
        stamp = f"{DAY}T10:03:00+08:00"
        with (patch.object(db, "now_iso", return_value=stamp) as clock,
              patch.object(intraday_sources, "fetch_broken_pool", side_effect=ValueError),
              patch.object(limit_broken, "_eastmoney_rows", return_value=[record("600001", broken_time=None)]) as em):
            previous = self.query(more="&refresh=1")
            self.assertEqual(previous["rows"][0]["code"], "600001")
            self.assertEqual(intraday.broken_pool_view(self.archive, DAY)["rows"][0]["code"], "000001")
            self.assertIsNone(self.query(OTHER_DAY)["stats"]["total"])
            clock.return_value = f"{DAY}T10:04:00+08:00"
            em.return_value = []
            stale = self.query(more="&refresh=1")
            self.assertTrue(stale["needs_collection"] and stale["stale"])
            self.assertEqual((stale["rows"], stale["fetched_at"]), (previous["rows"], stamp))
            self.assertEqual(self.query(), stale)
            em.return_value = [record("600002", broken_time=None)]
            updated = self.query(more="&refresh=1")
            self.assertEqual(updated["rows"][0]["code"], "600002")
            self.assertFalse(updated["stale"])
            clock.return_value = CHECKED_AT
            pending = intraday.minute_broken_pool(self.archive, DAY)
            self.assertTrue(pending["needs_collection"])
            self.assertEqual(pending["rows"][0]["code"], "600002")
            self.assertIsNone(pending["rows"][0]["close"])
            self.assertIsNone(pending["rows"][0]["pct_change"])

    def test_minute_collection_uses_backup_but_rechecks_live_quotes_at_close(self):
        stamp = f"{DAY}T14:59:40+08:00"
        with (patch.object(db, "now_iso", return_value=stamp) as clock,
              patch.object(intraday_sources, "fetch_broken_pool", side_effect=requests.Timeout),
              patch.object(limit_broken, "_eastmoney_rows", return_value=[record(broken_time=None)]) as backup):
            overview = intraday_sources.collect_broken_pool(self.archive, DAY)
            self.assertEqual(overview["broken_pool"]["source"], limit_broken.EASTMONEY_SOURCE)
            self.assertEqual(self.query()["fetched_at"], stamp)
            clock.return_value = f"{DAY}T15:01:00+08:00"
            stale = self.query(more="&refresh=1")
            self.assertTrue(stale["stale"] and stale["provisional"])
            backup.assert_called_once()
            clock.return_value = CHECKED_AT
            final = self.query(more="&refresh=1")
            self.assertFalse(final["provisional"] or final["needs_collection"])
            self.assertEqual(final["fetched_at"], CHECKED_AT)

    def test_eastmoney_quote_and_time_are_retained_on_matching_complete_response(self):
        quote = {"c": "600001", "n": "测试股", "p": 11000, "ztp": 11500, "zdp": 6.8, "fbt": 93407, "zbc": 2}
        response = Mock()
        response.json.return_value = {"rc": 0, "data": {"qdate": int(DAY.replace("-", "")), "tc": 1, "pool": [quote]}}
        with (patch("intraday_sources.fetch_broken_pool", side_effect=requests.Timeout),
              patch("limit_broken.requests.get", return_value=response)):
            result = self.query(more="&refresh=1")
            row, = result["rows"]
            self.assertEqual(result["source"], limit_broken.EASTMONEY_SOURCE)
            self.assertEqual((row["first_time"], row["broken_time"], row["close"], row["pct_change"], row["broken_count"]),
                             ("09:34:07", None, 11.0, 6.8, 2))

    def test_tdx_fallback_requires_the_same_day_and_preserves_unknown_fields(self):
        def reply(columns, *rows):
            table = {"ColName": columns, "Content": list(rows), "Count": len(rows)}
            return Mock(json=lambda: {"ErrorCode": 0, "ResultSets": [table]})
        overview = reply(["N001"], [DAY])
        columns = ["rqex", "ztlb", "ZQDM", "ZQJC", "sshy"]
        stock = [DAY.replace("-", ""), 3, "600001", "样本", "制造"]
        details = reply(columns, stock, [stock[0], 0, "600002", "跌停股", "制造"])
        with (patch.object(intraday_sources, "fetch_broken_pool", side_effect=requests.Timeout),
              patch.object(limit_broken, "_eastmoney_rows", return_value=[]),
              patch("requests.post", side_effect=[overview, details])):
            result = self.query(more="&refresh=1")
        self.assertEqual(result["source"], limit_broken.TDX_SOURCE)
        row, = result["rows"]
        self.assertEqual(row["code"], "600001")
        self.assertEqual((row["close"], row["broken_time"], row["first_time"]), (None, None, None))
        with patch("requests.post", side_effect=[overview, reply(columns, ["19990101", *stock[1:]])]):
            with self.assertRaises(limit_broken.provider.ProviderError):
                limit_broken._tdx_rows(DAY)

    def test_refresh_capability_is_local_and_filters_are_validated(self):
        readonly = SimpleNamespace(db_path=self.archive, read_only=True)
        self.assertTrue(app.read_api(self.local, "/api/meta")["capabilities"]["limit_broken"])
        self.assertFalse(app.read_api(readonly, "/api/meta")["capabilities"]["limit_broken"])
        self.assertIsNone(app.read_api(readonly, f"/api/date/limit-broken?date={DAY}&refresh=1"))
        for query in ("&refresh=2", "&exclude_gem=2"):
            with self.assertRaises(ValueError):
                self.query(more=query)


if __name__ == "__main__":
    unittest.main()

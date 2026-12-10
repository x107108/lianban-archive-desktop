from contextlib import closing
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import database as db
import intraday
import intraday_timeline as timeline
import provider
import app
import market_values as mv


DAY = "2026-11-27"


def stock(code, first="09:31:00", cap=2_000_000_000, **extra):
    return {"code": code, "name": "样本" + code, "boards": 1, "close": 11,
            "first_time": first, "last_time": first, "open_times": 0,
            "total_market_cap": cap, **extra}


class DateLeaderTests(unittest.TestCase):
    def rank(self, rows, supplements=None, archive="unused", auction_prices=None):
        cached = {"stocks": {r["code"]: dict(r) for r in rows}} if supplements is None else supplements
        if auction_prices is None:
            auction_prices = {r["code"]: r["close"] - 0.1 for r in rows}
        shares = {r["code"]: {"date": DAY, "shares_10k": r.get("free_float", 1_000_000_000) / r["close"] / 10000}
                  for r in rows if r.get("free_float", 1_000_000_000) is not None}
        before = deepcopy(rows)
        with patch.object(timeline, "cached_seal_times", return_value=cached), \
                patch.object(timeline.leader_auctions, "cached_prices", return_value=auction_prices), \
                patch.object(mv, "cached_free_float_shares", return_value={"stocks": shares, "exact_date": True}):
            result = timeline.date_leaders(archive, DAY, rows)
        self.assertEqual(rows, before)
        return result

    def test_rank_pool_keeps_effective_personal_tags(self):
        with closing(db.connect(":memory:")) as conn:
            db.save_day(conn, DAY, [stock("000001"), stock("000002", boards=4)], "fixture")
            db.save_stock_tags(conn, "000001", ["自定义标签"], 0)
            db.save_stock_note(conn, "000001", "完整备注", 0)
            db.save_blacklist(conn, "000001", "add")
            with conn:
                conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?)", ("000001", "安徽省", "", "", "", "fixture", db.now_iso()))
                conn.execute("INSERT INTO convertible_bonds VALUES (?,?,?,?,?,?)", ("123001", "000001", "样本转债", "2026-01-01", None, "2030-01-01"))
            result = db.date_view(conn, DAY, boards=4)
            self.assertEqual([row["code"] for row in result["rows"]], ["000002"])
            ranked = self.rank(result["leader_pool"])["morning"]["rows"][0]
            self.assertEqual(ranked["tags"], ["自定义标签"])
            self.assertEqual(ranked["note"], "完整备注")
            self.assertEqual(ranked["registered_province"], "安徽省")
            self.assertEqual(ranked["initials"], db.stock_initials(ranked["name"]))
            self.assertTrue(ranked["blacklisted"])
            self.assertTrue(ranked["has_convertible_bond"])
            self.assertEqual(ranked["date"], DAY)

    def test_morning_excludes_every_auction_seal_including_reopened_ones(self):
        rows = [stock("000001", "09:25:00"), stock("000002", "09:25:00", open_times=1),
                stock("000003", "09:30:00"), stock("000004", "11:30:00"),
                stock("000005", "13:00:00"), stock("000006", "09:31:00", last_time="14:00:00")]
        result = self.rank(rows)
        self.assertEqual([r["code"] for r in result["morning"]["rows"]], ["000003", "000006", "000004"])
        self.assertEqual([r["code"] for r in result["afternoon"]["rows"]], ["000005"])
        self.assertFalse(result["needs_collection"])

    def test_first_and_consecutive_ranks_count_missing_data_separately(self):
        rows = [stock("000001", "09:30:00", 100_000_000, boards=2, free_float=60_000_000),
                stock("000002", "13:00:00", 100_000_000, boards=3, free_float=70_000_000),
                stock("000003", None, None, boards=4, free_float=None), stock("000004", "09:31:00"),
                stock("000005", "13:01:00")]
        result = self.rank(rows)
        self.assertEqual([r["code"] for r in result["morning"]["rows"]], ["000004"])
        self.assertEqual([r["code"] for r in result["afternoon"]["rows"]], ["000005"])
        self.assertEqual([r["code"] for r in result["micro"]["rows"]], ["000004", "000005"])
        self.assertTrue(all(result[key]["missing"] == 0 for key in ("morning", "afternoon", "micro")))
        consecutive = result["consecutive"]
        self.assertEqual([r["code"] for r in consecutive["morning"]["rows"]], ["000001"])
        self.assertEqual([r["code"] for r in consecutive["afternoon"]["rows"]], ["000002"])
        self.assertEqual([r["code"] for r in consecutive["micro"]["rows"]], ["000001", "000002"])
        self.assertTrue(all(consecutive[key]["missing"] == 1 for key in ("morning", "afternoon", "micro")))
        empty = self.rank(rows[:3], supplements=None)
        self.assertTrue(all(not empty[key]["rows"] for key in ("morning", "afternoon", "micro")))

    def test_morning_requires_an_auction_price_at_least_three_ticks_below_limit(self):
        for boards in (1, 2):
            with self.subTest(boards=boards):
                rows = [stock("000721", "09:30:00", close=6.07, boards=boards),
                        stock("002527", "09:30:00", close=11.12, boards=boards),
                        stock("000003", "10:10:00", boards=boards),
                        stock("000004", "09:31:00", close=10.12, boards=boards),
                        stock("000005", "09:32:00", close=10.12, boards=boards),
                        stock("000006", "09:30:00", close=11.12, boards=boards)]
                result = self.rank(rows, auction_prices={"000721": 6.07, "002527": 11.11,
                                   "000004": 10.10, "000005": 10.09, "000006": 11.09})
                ranked = result if boards == 1 else result["consecutive"]
                self.assertEqual([row["code"] for row in ranked["morning"]["rows"]], ["000006", "000005"])
                self.assertEqual(ranked["morning"]["missing"], 1)
                self.assertEqual(ranked["morning"]["auction_missing"], 1)
                self.assertTrue(result["needs_collection"])
                self.assertEqual(ranked["afternoon"]["missing"], 0)
                self.assertEqual(ranked["micro"]["missing"], 0)

    def test_collects_only_that_days_morning_candidates_including_later_seals(self):
        root = Path(__file__).parent / "test-data" / ("leader-auctions-" + uuid4().hex)
        root.mkdir(parents=True)
        archive = root / "archive.sqlite3"
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, DAY, [stock("000001", "13:00:00"), stock("000002", "09:25:00"),
                        stock("000003", "11:30:00"), stock("000004", None), stock("000005", "09:30:00")], "fixture")
            db.save_day(conn, "2026-11-26", [stock("000006", "09:31:00")], "fixture")
        supplements = {"stocks": {"000004": stock("000004", "09:30:09")}, "source": "fixture"}
        with patch.object(timeline, "cached_seal_times", return_value=supplements), \
                patch.object(timeline.leader_auctions, "collect", return_value=3) as collect:
            self.assertEqual(timeline.collect_leader_auctions(archive, DAY), 3)
            collect.assert_called_once_with(archive, DAY, ["000005", "000004", "000003"], retry=False)

    def test_micro_ranks_by_free_float_value_without_a_total_value_threshold(self):
        rows = [stock("000009", "13:01:00", 10_000_000_000, free_float=600_000_000),
                stock("000008", "13:00:00", free_float=1_000_000_000),
                stock("000007", "13:00:00", free_float=900_000_000),
                stock("000006", "13:02:00", 9_000_000_000, free_float=500_000_000),
                stock("000005", "09:25:00", 10_000_000_000, free_float=700_000_000)]
        result = self.rank(rows)
        self.assertEqual([r["code"] for r in result["afternoon"]["rows"]], ["000007", "000008", "000009"])
        self.assertEqual([r["code"] for r in result["micro"]["rows"]], ["000006", "000009", "000005"])

    def test_missing_data_is_explicit_and_not_an_empty_confirmed_ranking(self):
        rows = [stock("000001", None), stock("000002", "09:25:00", open_times=None),
                stock("000003", cap=None, free_float=None), stock("000004", "12:00:00", free_float=None)]
        result = self.rank(rows)
        self.assertEqual(result["morning"]["missing"], 2)
        self.assertEqual(result["micro"]["missing"], 2)
        self.assertIn("000001", [r["code"] for r in result["micro"]["rows"]], "missing clocks do not hide a known free-float value")
        self.assertEqual(result["afternoon"]["rows"], [])
        self.assertFalse(result["needs_collection"], "already-checked unavailable source fields do not cause a fetch loop")

    def test_supplement_must_match_the_selected_day_close(self):
        rows = [stock("000001", first=None, cap=None, open_times=None)]
        cache = {"stocks": {"000001": stock("000001", "09:31:00", close=12)}, "source": provider.SOURCE}
        result = self.rank(rows, cache)
        self.assertEqual(result["morning"]["rows"], [])
        self.assertEqual(result["micro"]["rows"][0]["code"], "000001", "the dated share snapshot is independent of the clock supplement")
        self.assertTrue(result["needs_collection"])
        cache["stocks"]["000001"]["close"] = 11
        result = self.rank(rows, cache)
        self.assertEqual(result["micro"]["rows"][0]["first_time"], "09:31:00")
        self.assertEqual(result["micro"]["rows"][0]["clock_source"], provider.SOURCE)

    def test_st_and_gem_filters_apply_before_board_height_selection(self):
        with closing(db.connect(":memory:")) as conn:
            rows = [stock("000001", boards=1), stock("000002", boards=4),
                    stock("000003", name="*ST样本"), stock("300001")]
            db.save_day(conn, DAY, rows, "fixture")
            result = db.date_view(conn, DAY, boards=4, exclude_st=True, exclude_gem=True)
            self.assertEqual([r["code"] for r in result["rows"]], ["000002"])
            self.assertEqual([r["code"] for r in result["leader_pool"]], ["000002", "000001"])

    def test_old_cache_upgrades_from_saved_raw_without_network_and_is_reusable(self):
        root = Path(__file__).parent / "test-data" / ("date-leaders-" + uuid4().hex)
        (root / "raw").mkdir(parents=True)
        archive = root / "archive.sqlite3"
        raw_path = root / "raw" / "saved.json"
        stamp = int(datetime.fromisoformat(DAY + "T09:31:00+08:00").timestamp())
        payload = {"code": 20000, "data": [{"symbol": "000001.SZ", "stock_chi_name": "样本",
            "limit_up_days": 1, "price": 11, "change_percent": .1, "first_limit_up": stamp,
            "last_limit_up": stamp, "break_limit_up_times": 0, "total_capital": 2_000_000_000}]}
        raw_path.write_text(json.dumps(payload), encoding="utf8")
        with closing(db.connect(archive)) as conn:
            db.save_day(conn, DAY, [stock("000001")], "fixture")
        old = {"000001": {"close": 11, "first_time": "09:31:00", "last_time": "09:31:00"}}
        with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
            conn.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)", (DAY, json.dumps(old), provider.SOURCE,
                         db.now_iso(), str(raw_path.resolve())))
        etag = app.query_etag(archive, "/api/date?date=" + DAY)
        with patch.object(provider, "_historical_day") as history, patch.object(provider, "_get") as live:
            timeline.collect_seal_times(archive, DAY, details=True)
            self.assertTrue(timeline.collect_seal_times(archive, DAY, details=True)["cached"])
            history.assert_not_called()
            live.assert_not_called()
        self.assertNotEqual(app.query_etag(archive, "/api/date?date=" + DAY), etag)
        saved = timeline.cached_seal_times(archive, DAY)["stocks"]["000001"]
        self.assertEqual(saved["total_market_cap"], 2_000_000_000)
        self.assertEqual(saved["open_times"], 0)
        with patch.object(db, "now_iso", return_value=DAY + "T16:00:00+08:00"), patch.object(mv, "free_float_snapshot", return_value={(0, "000001"): (DAY, 14000)}):
            mv.collect_free_float_shares(archive, DAY)
        result = timeline.date_leaders(archive, DAY, [stock("000001", first=None, cap=None)])
        self.assertEqual(result["micro"]["rows"][0]["code"], "000001")

    def test_source_values_are_optional_validated_and_date_checked(self):
        stamp = int(datetime.fromisoformat(DAY + "T09:31:00+08:00").timestamp())
        raw = {"symbol": "000001.SZ", "stock_chi_name": "样本", "limit_up_days": 1, "price": 11,
               "change_percent": .1, "first_limit_up": stamp, "last_limit_up": stamp}
        for value in (None, 0, -1):
            rows, _ = provider.normalize_pool({"code": 20000, "data": [{**raw, "total_capital": value}]}, DAY)
            self.assertIsNone(rows[0]["total_market_cap"])
        for changes in ({"total_capital": True}, {"total_capital": "NaN"}, {"first_limit_up": stamp-86400}):
            with self.assertRaises(provider.ProviderError):
                provider.normalize_pool({"code": 20000, "data": [{**raw, **changes}]}, DAY)


if __name__ == "__main__":
    unittest.main()

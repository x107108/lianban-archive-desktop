"""Check first-seal evidence with isolated quotes, tapes and archive data."""
from contextlib import closing
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import database as db
import first_seal
import intraday
import intraday_timeline as timeline
import model_validation


DAY, CODE = "2026-12-04", "000001"


def stock(first="09:30:45", **changes):
    return {"code": CODE, "name": "测试股", "close": 11, "boards": 1, "first_time": first,
            "last_time": "13:55:27", "open_times": 1, "pct_change": 10, **changes}


class FirstSealTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).parent / "test-data" / uuid4().hex / "archive.sqlite3"
        self.now = self.enterContext(patch.object(db, "now_iso", return_value=DAY + "T14:00:00+08:00"))

    def test_dated_quote_and_verified_turnover_align_all_uses_of_first_seal(self):
        fields = [""] * 49
        fields[36] = "1000"
        fields[2], fields[5], fields[30] = CODE, "10.1", "20261204135959"
        fields[33], fields[34], fields[47], fields[48] = "11", "9", "11", "9"
        quote = Mock(content=('v_sz000001="' + "~".join(fields) + '";').encode())
        minutes = {"code": 0, "data": {"sz000001": {"data": [{"date": "20261204",
                   "data": ["0930 10.1 1000 1010000", "0931 9 1001 1010900", "1356 11 1002 1012000"]}]}}}

        def response(url, **kwargs):
            if "qt.gtimg" in url:
                return quote
            page = kwargs["params"]["p"]
            trades = "1/09:30:45/9/0/1/900/S|2/13:55:27/11/0/1/1100/B" if page == 0 else ""
            return Mock(content=("v_detail_data_sz000001=" + json.dumps([page, trades])).encode())

        with closing(db.connect(self.path)) as conn:
            db.set_settings(conn, range_start=DAY, range_end=DAY)
            db.save_day(conn, DAY, [stock()], "fixture")
        with patch.object(first_seal.requests, "get", side_effect=response), \
             patch.object(first_seal.intraday_sources, "fetch_json", return_value=(minutes, "")):
            self.assertEqual(timeline.leader_auction_candidates(self.path, DAY, supplement_times=True), ([], 0))
        checks = first_seal.read_checks(self.path, DAY)
        self.assertEqual(checks[CODE]["trades"], {"09:30:45": 9, "13:55:27": 11})
        self.assertEqual(checks[CODE]["receipt"], "13:55:27")
        row = stock()
        timeline.enrich_seal_times(self.path, DAY, [row])
        self.assertEqual((row["first_time"], row["disputed_first_time"]), ("13:55:27", "09:30:45"))
        ranks = timeline.date_leaders(self.path, DAY, [stock()], free_float={"stocks": {}, "exact_date": True})
        self.assertEqual(ranks["morning"]["rows"], [])
        self.assertEqual(ranks["afternoon"]["rows"][0]["first_time"], "13:55:27")
        self.assertEqual(intraday.stock_view(self.path, DAY, CODE)["stock"]["first_time"], "13:55:27")
        with closing(db.connect(self.path)) as conn:
            conn.execute("PRAGMA query_only=ON")
            data = model_validation.view(conn, self.path, "afternoon-first", "all")
            self.assertIn("13:55:27", data["samples"][0]["evidence"])
            self.assertEqual(conn.execute("SELECT first_time FROM events").fetchone()[0], "09:30:45")

    def test_historical_floor_trade_excluded_from_morning_in_all_views(self):
        day, code = "2026-12-31", "000573"
        self.now.return_value = "2027-01-01T10:00:00+08:00"
        raw = stock(code=code, close=7.82, last_time="14:13:00")
        with closing(db.connect(self.path)) as conn:
            db.set_settings(conn, range_start=day, range_end=day, calendar_dates=[day])
            db.save_day(conn, day, [raw], "fixture")
            # A fresh installation may have no minute database yet.
            samples = model_validation.view(conn, self.path, "afternoon-first", "20")["samples"]
            self.assertIn("13:55:27", samples[0]["evidence"])
            self.assertEqual(conn.execute("SELECT first_time FROM events").fetchone()[0], "09:30:45")
        self.assertEqual(intraday.overview(self.path, day)["rows"][0]["first_time"], "13:55:27")
        self.assertEqual(intraday.stock_view(self.path, day, code)["stock"]["first_time"], "13:55:27")
        result = timeline.rank_date_leaders([raw], None, {"exact_date": True, "stocks": {}},
                                            {code: 6.66}, archive_path=self.path, day=day)
        self.assertFalse(result["morning"]["rows"])
        corrected = result["afternoon"]["rows"][0]
        self.assertEqual((corrected["first_time"], corrected["last_time"]), ("13:55:27", "14:13:00"))
        self.assertEqual(raw["first_time"], "09:30:45")

    def test_historical_opening_review_keeps_minute_precision_and_requires_a_match_to_rank(self):
        day, code = "2026-12-29", "605255"
        self.now.return_value = "2027-01-01T10:00:00+08:00"
        raw = stock(None, code=code, close=27.10, last_time="14:52:02")
        clocks = {code: {"first_time": "09:25:02", "close": 27.10}}
        with closing(db.connect(self.path)) as conn:
            db.set_settings(conn, range_start=day, range_end=day, calendar_dates=[day])
            db.save_day(conn, day, [raw], "fixture")
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            conn.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)", (day, json.dumps(clocks), "fixture", day, ""))
        corrected = intraday.overview(self.path, day)["rows"][0]
        self.assertEqual((corrected["first_time"], corrected["disputed_first_time"]), ("10:04", "09:25:02"))
        self.assertEqual(corrected["first_time_available_at"], "15:00:00")
        self.assertEqual(timeline.rank_session_leaders([corrected], {})["morning"]["auction_missing"], 1)
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            opening = json.dumps([dict(time="09:25", price=22.18, volume=860300)])
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,'','','','')", (day, code, "match_only", opening))
        with closing(db.connect(self.path)) as conn:
            samples = model_validation.view(conn, self.path, "morning-first", "20")["samples"]
            self.assertIn("10:04", samples[0]["evidence"])
        self.assertEqual(timeline.cached_seal_times(self.path, day)["stocks"], clocks)
        row = dict(raw, first_time="09:25:02")
        # A high below the upper limit two seconds into the minute does not rule out a later seal in it.
        first_seal.verify(self.path, day, [row], checks={code: {"below_upper_at": "10:04:02"}})
        self.assertEqual(row["first_time"], "10:04")
        row = dict(raw, first_time="09:25:02")
        first_seal.verify(self.path, day, [row], matches={code: 24.64})
        self.assertEqual(row["first_time"], "09:25:02")

    def test_historical_checks_require_the_original_clock_price_and_session(self):
        day, code = "2026-12-31", "000573"
        for session, changes, options in [
                ("2026-12-30", {}, {}), (day, {"close": 7.83}, {}),
                (day, {"first_time": "13:55:28"}, {}), (day, {"stock_type": "broken"}, {}),
                (day, {}, {"cutoff": "14:59:59"}),
                (day, {}, {"checks": {code: {"trades": {"09:30:45": 7.82}}}})]:
            row = dict(stock(code=code, close=7.82), **changes)
            original = row.copy()
            first_seal.verify(self.path, session, [row], **options)
            self.assertEqual(row, original)

    def test_review_uses_independent_evidence_and_excludes_preclose(self):
        review = dict(disputed_time="09:25:02", lower_price=9, upper_price=11, minute="10:04",
                      source="已核对的成交与封单记录")
        row = stock("09:25:02")
        evidence = dict(lower_price=9, upper_price=11, opening=9)
        with patch.object(first_seal, "_floor_quotes", return_value=[(CODE, evidence)]), \
             patch.object(first_seal, "_sample"):
            first_seal.collect(self.path, DAY, [row])
        self.path.with_name("first_seal_reviews.json").write_text(
            json.dumps({DAY: {CODE: review}}), encoding="utf-8")
        for cutoff, changes, expected in [
            ("14:59:59", {}, None), ("15:00:00", {}, "10:04"),
            ("15:00:00", {"first_time": "09:25:03"}, None), ("15:00:00", {"close": 12}, "09:25:02"),
            ("15:00:00", {"last_time": "10:02:00"}, None), ("15:00:00", {"first_time": "10:04:17"}, "10:04:17"),
        ]:
            candidate = dict(row, **changes)
            first_seal.verify(self.path, DAY, [candidate], cutoff=cutoff)
            self.assertEqual(candidate["first_time"], expected)
        # A contrary formal auction overrides the opening field.
        first_seal.verify(self.path, DAY, [row], cutoff="15:00:00", matches={CODE: 10})
        self.assertEqual(row["first_time"], "09:25:02")

    def test_legacy_archive_review_requires_a_matching_open_and_preserves_the_raw_clock(self):
        review = dict(disputed_time="09:25:02", lower_price=9, upper_price=11, minute="10:04", source="已复核")
        row = stock("09:25:02")
        with closing(db.connect(self.path)) as conn:
            db.set_settings(conn, range_start=DAY, range_end=DAY)
            db.save_day(conn, DAY, [row], "fixture")
        self.path.with_name("first_seal_reviews.json").write_text(
            json.dumps({DAY: {CODE: review}}), encoding="utf-8")
        first_seal.verify(self.path, DAY, [row])
        self.assertEqual(row["first_time"], "09:25:02")
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            price = json.dumps([dict(time="09:25", price=9, volume=100)])
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,'','','','')", (DAY, CODE, "match_only", price))
        with patch.object(db, "now_iso", return_value=DAY + "T15:10:00+08:00"):
            first_seal.verify(self.path, DAY, [row])
            self.assertEqual(row["first_time"], "10:04")
            with closing(db.connect(self.path)) as conn:
                data = model_validation.view(conn, self.path, "morning-first", "20")
                self.assertIn("10:04", data["samples"][0]["evidence"])
                self.assertEqual(conn.execute("SELECT first_time FROM events").fetchone()[0], "09:25:02")

    def test_a_different_date_or_unmatched_turnover_is_not_confirmation(self):
        fields = [""] * 49
        fields[36] = "1000"
        fields[2], fields[5], fields[30] = CODE, "9", "20261203150000"
        fields[33], fields[34], fields[47], fields[48] = "11", "9", "11", "9"
        quote = Mock(content=('v_sz000001="' + "~".join(fields) + '";').encode())
        tape = Mock(content=b'v_detail_data_sz000001=[0,"1/09:30:45/9/0/1/900/S"]')
        with patch.object(first_seal.requests, "get", side_effect=[quote, tape]):
            self.assertFalse(list(first_seal._floor_quotes(DAY, {CODE: stock()})))
            bars = {"09:30": {"price": 9, "amount": 2000}}
            self.assertFalse(list(first_seal._minute_trades(DAY, "sz000001", bars)))

    def test_reseal_cannot_replace_a_conflicting_first_seal(self):
        evidence = dict(lower_price=9, upper_price=11, trades={"09:30:45": 9, "13:55:27": 11})
        for receipt, breaks, expected in [(None, 1, None), (None, 0, "13:55:27"),
                                           ("13:55:24", 0, None), ("13:55:27", 1, "13:55:27")]:
            row = stock(open_times=breaks)
            first_seal.check(row, dict(evidence, receipt=receipt), None, {})
            self.assertEqual(row["first_time"], expected)

    def test_tdx_opening_is_subtracted_once_for_timeline_volume(self):
        points = [dict(time=f"09:{m}", price=10, volume=1000, amount=10000) for m in range(31, 37)]
        points[0].update(open_price=10, volume=7001000, amount=70010000)
        points[-1].update(volume=10000, amount=100000)
        auction = {"points": [dict(time="09:25", price=10, volume=7000000, amount=70000000)]}
        events = timeline.stock_events(stock(None, last_time=None), points, auction, source=intraday.TDX_MINUTE_SOURCE)
        self.assertEqual([e["time"] for e in events if e["kind"] == "volume"], ["09:36"])
        self.assertEqual(points[0]["volume"], 7001000)

    def test_later_high_can_refute_an_earlier_seal(self):
        evidence = dict(lower_price=9, upper_price=11, below_upper_at="11:30:00")
        row = stock()
        first_seal.check(row, evidence, None, {}, "11:29:59")
        self.assertEqual(row["first_time"], "09:30:45")
        first_seal.check(row, evidence, None, {}, "11:30:00")
        self.assertIsNone(row["first_time"])


if __name__ == "__main__":
    unittest.main()

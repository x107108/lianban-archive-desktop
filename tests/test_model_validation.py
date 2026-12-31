"""Model validation against synthetic, read-only archive and minute databases."""
from datetime import date, timedelta
import json
import unittest
from unittest.mock import patch

import database as db
import intraday
import model_validation as validation


FRI, MON, TUE, WED, THU = "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"
A, B, C, D, E = "000001", "600002", "600003", "600004", "600005"


def stock(code, boards=1, clock="13:01:00", name="样本"):
    return dict(code=code, name=name, boards=boards, first_time=clock, close=11)


class ModelValidationTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.enterContext(patch.object(db, "now_iso", return_value=THU + "T16:00:00+08:00"))
        db.set_settings(self.conn, range_start="2026-11-01", range_end="2026-12-31")
        self.path = self.enterContext(patch.object(intraday, "store_path")).return_value
        self.path.is_file.return_value = False

    def save(self, day, *rows):
        db.save_day(self.conn, day, rows, "fixture")

    def view(self, key="afternoon-first", period="all"):
        self.conn.execute("PRAGMA query_only=ON")
        return validation.view(self.conn, ":memory:", key, period)

    def test_afternoon_first_uses_trading_hours_code_ties_and_historical_mainboard_names(self):
        self.save(FRI, stock(B, clock="13:00:00"), stock(A, clock="13:00:00"), stock(C, clock="15:00:00"),
                  stock(D, clock="11:30:00"), stock(E, 2, None), stock("600006", name="*ST样本"),
                  stock("600007", name="S T样本"), stock("300001"), stock("688001"), stock("920001"))
        self.save(MON, stock(A, 2, name="ST改名"), stock(C, 1, "10:00:00"), stock(D, 2))
        data = self.view()
        self.assertEqual(data["skipped"], 0)
        rows = data["samples"]
        self.assertEqual([(r["rank"], r["code"], r["result"]) for r in rows],
                         [(1, A, "hit"), (2, B, "miss"), (3, C, "missing")])
        self.assertIn("板数不连续", rows[2]["detail"])
        self.assertEqual({(r["date"], r["check_date"], r["peer_hits"], r["peer_count"]) for r in rows},
                         {(FRI, MON, 1, 1)})

    def test_morning_first_uses_only_confirmed_matches_and_compatible_cached_clocks(self):
        self.save(FRI, stock(A, clock="09:25:00"), stock(B, clock=None), stock(C, clock="11:30:00"),
                  stock(D, clock="09:31:00"), stock(E))
        self.save(MON, stock(A, clock="09:30:00"), stock(B, clock="09:31:00"),
                  stock(C, clock="10:00:00"), stock(D, clock="10:30:00"))
        self.save(TUE, stock(A, clock=None), stock(B, clock="09:30:00"))
        cache = validation.sqlite3.connect(":memory:")
        cache.execute("CREATE TABLE seal_times(date,stocks_json,source,fetched_at,raw_path)")
        cache.execute("CREATE TABLE auctions(date,code,status,points_json,note,source,fetched_at,raw_path)")
        self.addCleanup(cache.close)
        for day, code, close in [(FRI, B, 11), (TUE, A, 12)]:
            clocks = json.dumps({code: {"close": close, "first_time": "09:30:00"}})
            cache.execute("INSERT INTO seal_times VALUES (?,?,'fixture','','')", (day, clocks))
        for day in (FRI, MON, TUE):
            for code in (A, B, C, D):
                price = 10.98 if day == FRI and code == D else 10.97
                points = json.dumps([{"time": "09:25", "price": price, "volume": 100}])
                status = "unavailable" if day == MON and code == D else "match_only"
                cache.execute("INSERT INTO auctions VALUES (?,?,?,?,'','','','')", (day, code, status, points))
        cache.execute("PRAGMA query_only=ON")
        self.path.is_file.return_value = True
        self.path.as_uri.return_value = "file:///intraday.sqlite3"
        with patch.object(validation.sqlite3, "connect", return_value=cache) as connect:
            data = self.view("morning-first")
        connect.assert_called_once_with("file:///intraday.sqlite3?mode=ro", uri=True)
        # Monday has three known matches but a fourth is unchecked. Tuesday's close disagrees.
        self.assertEqual(data["skipped"], 2)
        self.assertEqual([(r["date"], r["code"]) for r in data["samples"]], [(FRI, B), (FRI, C)])
        self.assertIsNone(self.conn.execute("SELECT first_time FROM events WHERE date=? AND code=?", (FRI, B)).fetchone()[0])

    def test_morning_multi_skips_unknown_matches_but_not_an_empty_morning(self):
        self.save(FRI, stock(A, 2, "09:40:00"), stock(B, 1, None))
        self.save(MON, stock(B, 2))
        self.save(TUE, stock(A, 3, "10:00:00"), stock(C, 2, "09:30:00"), stock(B, 1, None))
        with patch.object(validation, "_local_evidence", return_value={TUE: {A: 10, C: 10}}):
            data = self.view("morning-multi")
        self.assertEqual(data["skipped"], 1)
        self.assertEqual([r["code"] for r in data["samples"]], [C, A])

    def test_multi_peers_exclude_all_selected_stocks_halts_and_discontinuous_heights(self):
        self.save(FRI, stock(A, 2), stock(B, 2), stock(C, 3), stock(D, 2, "13:02:00"),
                  stock(E, 2, "13:03:00"), stock("600006", 2, "10:00:00"),
                  stock("600007", 2, "10:00:00"), stock("600008", 3, "10:00:00"))
        self.save(MON, stock(A, 3, "10:00:00"), stock(C, 4, "10:00:00"), stock(D, 3, "10:00:00"),
                  stock("600007", 1, "10:00:00"))
        self.conn.execute("INSERT INTO verified_suspension_days VALUES (?,'600006','fixture','')", (MON,))
        rows = self.view("afternoon-multi")["samples"]
        self.assertEqual([(r["code"], r["result"], r["peer_hits"], r["peer_count"]) for r in rows],
                         [(A, "hit", 1, 2), (B, "miss", 1, 2), (C, "hit", 0, 1)])

    def test_both_halt_sources_exclude_full_day_only(self):
        self.save(FRI, stock(A), stock(B), stock(C))
        self.save(MON, stock(D, 2))
        db.save_suspensions(self.conn, MON, [
            dict(code=code, name="样本", start=MON, end=None, resume=None, reason="", full_day=code == A)
            for code in (A, B)], "fixture", [])
        self.conn.execute("INSERT INTO verified_suspension_days VALUES (?,?,'fixture','')", (MON, C))
        rows = self.view()["samples"]
        self.assertEqual([r["result"] for r in rows], ["suspended", "miss", "suspended"])

    def test_calendar_gaps_failed_days_and_latest_pending_do_not_look_ahead(self):
        db.set_settings(self.conn, calendar_dates=[FRI, MON, TUE, THU, "2026-12-11"])
        self.save(FRI, stock(A))
        self.save(TUE, stock(A, 2), stock(B))
        db.save_day(self.conn, WED, [], "fixture", status="failed")
        self.save(THU, stock(B, 2), stock(C))
        data = self.view()
        self.assertEqual((data["days"], data["confirmed"], data["end"]), (5, 3, THU))
        self.assertEqual([(r["date"], r["check_date"], r["result"]) for r in data["samples"]],
                         [(THU, "", "pending"), (TUE, WED, "missing"), (FRI, MON, "missing")])

    def test_window_counts_calendar_sessions_including_missing_data(self):
        dates = [date.fromisoformat(THU) - timedelta(days=i) for i in reversed(range(29))]
        sessions = [d.isoformat() for d in dates if d.weekday() < 5]
        db.set_settings(self.conn, calendar_dates=sessions)
        self.save(sessions[0], stock(A))
        self.save(sessions[1], stock(B))
        data = self.view(period="20")
        self.assertEqual((data["days"], data["confirmed"], data["start"]), (20, 1, sessions[1]))
        self.assertEqual([r["code"] for r in data["samples"]], [B])

    def test_empty_archive_and_invalid_parameters(self):
        data = self.view()
        self.assertEqual((data["start"], data["end"], data["days"], data["samples"]), ("", "", 0, []))
        self.assertNotIn("models", data)
        for key, period in [("custom-99", "all"), ("morning-first", "0")]:
            with self.subTest(key=key, period=period), self.assertRaises(ValueError):
                self.view(key, period)


if __name__ == "__main__":
    unittest.main()

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
import database as db
import intraday
import seven_boards
import tdx_minutes
from seven_boards import BROKEN_POOL_SOURCE, archive_runs, checked_openings, checked_prices


class SevenBoardTests(unittest.TestCase):
    def test_tdx_supplies_only_missing_one_minute_charts_after_tencent_fails(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        day = {"date": "2026-09-04", "code": "605577", "boards": 7, "close": 11, "pct_change": 10}
        runs = [{"date": day["date"], "days": [day]}]
        series = SimpleNamespace(code=day["code"], trading_date=datetime.fromisoformat(day["date"]).date(),
                                 points=[SimpleNamespace(time_label=f"{m // 60:02}:{m % 60:02}", price=11, volume=1)
                                         for m in [*range(571, 691), *range(781, 901)]])
        with (patch.object(seven_boards, "archive_runs", return_value=(runs, [])),
              patch.object(seven_boards, "collect_openings"),
              patch.object(seven_boards, "fetch_json", side_effect=ValueError("no recent minutes")),
              patch.object(tdx_minutes, "minute_history", return_value=series) as fetch):
            seven_boards.collect(path)
            seven_boards.collect(path)
        fetch.assert_called_once_with("sh605577", day["date"])
        with closing(intraday.connect(intraday.store_path(path))) as cache:
            prices, interval = cache.execute("SELECT points_json,interval FROM seven_minutes").fetchone()
        self.assertEqual((len(json.loads(prices)), interval), (240, 1))
        with self.assertRaises(ValueError):
            seven_boards.checked_tdx_prices({**day, "close": 12}, series)
        with self.assertRaises(ValueError):
            seven_boards.checked_tdx_prices({**day, "date": "2026-09-03"}, series)

    def test_verified_open_is_separate_from_minute_cache_and_incompatible_prices_are_ignored(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        day = {"date": "2026-09-04", "code": "605577", "name": "龙版传媒", "boards": 7,
               "close": 15.55, "pct_change": (15.55 / 14.14 - 1) * 100}
        points = [[1, 15.5]] + [[slot, 15.55] for slot in range(2, 241)]
        with closing(db.connect(path)) as archive:
            db.save_day(archive, day["date"], [day], "synthetic")
        bar = SimpleNamespace(time=datetime.fromisoformat("2026-09-04T15:00:00+08:00"), open=14.22,
                              high=15.55, low=14.22, close=15.55, last_close_price_milli=14140, volume_wire_value=100)
        series = SimpleNamespace(code="605577", period_name="day", adjust_mode="none", bars=[bar])
        expected = {**day, "previous_close": 14.14, "points": points}
        rows = checked_openings(series, [expected])
        self.assertEqual(rows[0][:5], ("2026-09-04", "605577", 14.22, 14.14, 15.55))
        with closing(intraday.connect(intraday.store_path(path))) as cache, cache:
            cache.execute("INSERT INTO seven_minutes VALUES (?,?,?,?,?)", checked_prices(day, points, 1))
            cache.executemany("INSERT INTO seven_openings VALUES (?,?,?,?,?,?,?)", rows)
        server = SimpleNamespace(db_path=path)
        with patch("requests.get", side_effect=AssertionError("reads stay offline")):
            shown = app.read_api(server, "/api/seven-boards")["rows"][0]["days"][6]
        self.assertEqual((shown["open_price"], shown["points"][0]), (14.22, [1, 15.5]))
        self.assertIn("日行情", shown["opening_source"])
        with patch.object(seven_boards, "_attach_prices", side_effect=AssertionError("summary must skip charts")):
            summary = app.read_api(server, "/api/seven-boards?summary=1")
        self.assertTrue(summary["charts_deferred"])
        self.assertNotIn("points", summary["rows"][0]["days"][6])
        self.assertNotEqual(app.seven_query_key("summary=1"), app.seven_query_key(""))
        keys = "605577:2026-09-04"
        charts = app.read_api(server, "/api/seven-boards/charts?keys=" + keys)["charts"]
        self.assertEqual(charts[keys]["points"], shown["points"])
        self.assertEqual(charts[keys]["open_price"], shown["open_price"])
        with self.assertRaises(ValueError):
            app.read_api(server, "/api/seven-boards/charts?keys=" + ",".join([keys] * 201))
        with closing(intraday.connect(intraday.store_path(path))) as cache, cache:
            cache.execute("UPDATE seven_openings SET previous_close=10")
        self.assertNotIn("open_price", app.read_api(server, "/api/seven-boards")["rows"][0]["days"][6])
        self.assertEqual(checked_openings(series, [{**expected, "previous_close": 10}]), [])
        self.assertEqual(checked_openings(series, [{**expected, "date": "2026-09-03"}]), [])
        self.assertEqual(checked_openings(series, [{**expected, "points": [[240, 10]]}]), [])
        series.adjust_mode = "forward"
        with self.assertRaisesRegex(ValueError, "复权"):
            checked_openings(series, [expected])

    def test_confirmed_close_and_next_trading_day_break_use_separate_evidence(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        dates = ["2026-10-" + str(day) for day in (19, 20, 21, 22, 23, 26, 27, 28, 29)]

        def event(code, boards):
            return {"code": code, "name": code, "boards": boards, "close": 11, "pct_change": 10}

        with closing(db.connect(path)) as archive:
            db.set_settings(archive, calendar_dates=dates)
            for boards, day in enumerate(dates[:6], 1):
                db.save_day(archive, day, [event(code, boards) for code in ("600001", "600002", "600003", "600004")], "synthetic")
            db.save_day(archive, dates[6], [event("600001", 7)], "synthetic")
            # The eighth day is in the calendar, but missing from the archive.
            db.save_day(archive, dates[8], [event("600004", 7)], "synthetic")
        server = SimpleNamespace(db_path=path)
        data = app.read_api(server, "/api/seven-boards")
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["unchecked_dates"], 1)
        self.assertEqual(data["rows"][0]["days"][:6], [None] * 6)
        self.assertFalse(intraday.store_path(path).exists())

        def broken(code):
            return {"date": dates[6], **event(code, 0), "market": "沪市主板"}

        with closing(intraday.connect(intraday.store_path(path))) as cache, cache:
            cache.execute("INSERT INTO broken_pools VALUES (?,?,?,?,?)",
                          (dates[6], json.dumps([broken("600001"), broken("600002")]), BROKEN_POOL_SOURCE,
                           dates[6] + "T14:00:00+08:00", "synthetic.json"))
        self.assertEqual(app.read_api(server, "/api/seven-boards")["total"], 2)

        with closing(intraday.connect(intraday.store_path(path))) as cache, cache:
            cache.execute("UPDATE broken_pools SET fetched_at=?", (dates[6] + "T15:30:00+08:00",))
            day = {**event("600002", 0), "date": dates[6]}
            prices = [[slot, 11] for slot in range(5, 241, 5)]
            cache.execute("INSERT INTO seven_minutes VALUES (?,?,?,?,?)", checked_prices(day, prices, 5))
            with self.assertRaisesRegex(ValueError, "收盘价"):
                checked_prices(day, prices[:-1] + [[240, 10]], 5)

        with patch("requests.get", side_effect=AssertionError("archive reads are offline")):
            data = app.read_api(server, "/api/seven-boards?page=2")
        self.assertEqual((data["total"], data["unchecked_dates"]), (3, 0))
        self.assertEqual([(r["code"], r["outcome"]) for r in data["rows"]],
                         [("600004", "sealed"), ("600001", "sealed"), ("600002", "broken")])
        days = data["rows"][2]["days"]
        self.assertEqual([d["date"] for d in days], dates[:7])
        self.assertEqual((days[-1]["interval"], days[-1]["points"]), (5, prices))
        self.assertEqual(data["board_types"][6]["broken"], 1)
        self.assertEqual(data["board_types"][6]["opened"], 1)
        self.assertEqual(data["yearly_sealed"], {"2026": 1})
        self.assertEqual(data["board_types"][0]["unknown"], 3)
        yearly = data["board_types_by_year"]["2026"]
        self.assertEqual(yearly[0]["unknown"], 2)
        self.assertEqual(yearly[6], {"one_price": 0, "t_shape": 0, "intraday": 0, "broken": 1, "unknown": 1, "opened": 1})

    def test_one_response_includes_the_whole_archive(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        with closing(db.connect(path)) as archive:
            for day, codes in (("2026-10-20", range(600001, 600013)), ("2026-10-21", [600013])):
                db.save_day(archive, day, [{"code": str(code), "name": str(code), "boards": 7}
                                          for code in codes], "synthetic")
        data = app.read_api(SimpleNamespace(db_path=path), "/api/seven-boards")
        self.assertEqual(data["total"], 13)
        self.assertEqual([row["date"] for row in data["rows"]], ["2026-10-21"] + ["2026-10-20"] * 12)
        self.assertEqual(data["board_types"][6]["unknown"], 13)
        self.assertEqual(data["yearly_sealed"], {})
        self.assertEqual(data["board_types_by_year"], {})

    def test_missing_first_board_keeps_cycle_only_in_overall_counts(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        dates = ["2025-12-31", "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
        with closing(db.connect(path)) as archive:
            for boards, day in enumerate(dates, 2):
                db.save_day(archive, day, [{"code": "600001", "name": "示例", "boards": boards,
                                            "first_time": "10:00:00"}], "synthetic")
        data = app.read_api(SimpleNamespace(db_path=path), "/api/seven-boards")
        self.assertEqual(data["total"], 1)
        self.assertIsNone(data["rows"][0]["days"][0])
        self.assertEqual([counts["intraday"] for counts in data["board_types"]], [0] + [1] * 6)
        self.assertEqual(data["yearly_sealed"], {})
        self.assertEqual(data["board_types_by_year"], {})

    def test_verified_halt_keeps_stock_whose_source_heights_all_stay_below_six(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        dates = ["2026-10-" + str(day) for day in (19, 20, 21, 22, 23, 26, 27, 28)]
        with closing(db.connect(path)) as archive:
            for day, height in zip(dates, (1, 2, 3, 4, 0, 1, 2, 3)):
                rows = [{"code": "600001", "name": "示例", "boards": height}] if height else []
                db.save_day(archive, day, rows, "synthetic")
            with archive:
                archive.execute("INSERT INTO verified_suspension_days VALUES (?,?,?,?)",
                                (dates[4], "600001", "synthetic", db.now_iso()))
        data = app.read_api(SimpleNamespace(db_path=path), "/api/seven-boards")
        self.assertEqual(data["total"], 1)
        self.assertEqual([day["boards"] for day in data["rows"][0]["days"]], list(range(1, 8)))

    def test_yearly_counts_follow_first_board_across_new_year_and_deduplicate_only_sealed_codes(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        normal = {"code": "600001", "name": "示例", "first_time": "10:00:00", "open_times": 0}
        st = {"code": "600002", "name": "ST示例", "first_time": "09:25:00", "open_times": 1}
        cycles = [
            (["2024-12-16", "2024-12-17", "2024-12-18", "2024-12-19", "2024-12-20", "2024-12-23", "2024-12-24"], [st]),
            (["2025-12-25", "2025-12-26", "2025-12-29", "2025-12-30", "2025-12-31", "2026-01-05", "2026-01-06"], [normal]),
            (["2026-01-08", "2026-01-09", "2026-01-12", "2026-01-13", "2026-01-14", "2026-01-15", "2026-01-16"], [normal, st]),
            (["2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16", "2026-10-19", "2026-10-20", "2026-10-21"], [normal]),
        ]
        with closing(db.connect(path)) as archive:
            for dates, stocks in cycles:
                for boards, day in enumerate(dates, 1):
                    db.save_day(archive, day, [{**stock, "boards": boards} for stock in stocks], "synthetic")
        server = SimpleNamespace(db_path=path)
        data = app.read_api(server, "/api/seven-boards")
        self.assertEqual(data["total"], 3)
        cross_year = data["rows"][-1]
        self.assertEqual(cross_year["initials"], "SL")
        self.assertEqual((cross_year["days"][0]["date"], cross_year["date"]), ("2025-12-25", "2026-01-06"))
        self.assertEqual(data["yearly_sealed"], {"2024": 0, "2025": 1, "2026": 1})
        yearly = data["board_types_by_year"]
        self.assertEqual(len(yearly["2024"]), 7)
        self.assertTrue(all(not any(counts.values()) for counts in yearly["2024"]))
        self.assertEqual([counts["intraday"] for counts in yearly["2025"]], [1] * 7)
        self.assertEqual([counts["intraday"] for counts in yearly["2026"]], [2] * 7)
        self.assertEqual([counts["intraday"] for counts in data["board_types"]], [3] * 7)
        with_st = app.read_api(server, "/api/seven-boards?exclude_st=0")
        self.assertEqual(with_st["yearly_sealed"], {"2024": 1, "2025": 1, "2026": 2})
        self.assertEqual(with_st["board_types_by_year"]["2024"][6]["opened"], 1)
        self.assertEqual(with_st["board_types_by_year"]["2026"][6]["t_shape"], 1)

    def test_default_filters_and_board_types_share_the_same_cohort(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        stocks = [("600001", "普通一", "09:25:03", 0), ("600002", "普通二", "09:30:00", 1),
                  ("600003", "普通三", "10:00:00", 2), ("600004", "普通四", None, None),
                  ("600005", "*ST示例", "09:25:00", 0), ("301001", "创业板示例", "09:25:00", 1),
                  ("920871", "北交所示例", "09:25:00", 0), ("836871", "历史代码示例", "09:30:00", 1)]
        with closing(db.connect(path)) as archive:
            for boards, day in enumerate((13, 14, 15, 16, 19, 20), 1):
                db.save_day(archive, f"2026-10-{day}", [{"code": code, "name": name, "boards": boards}
                                                        for code, name, *_ in stocks], "synthetic")
            db.save_day(archive, "2026-10-21",
                        [{"code": code, "name": name, "boards": 7, "first_time": first_time, "open_times": opens}
                         for code, name, first_time, opens in stocks], "synthetic")
        server = SimpleNamespace(db_path=path)
        data = app.read_api(server, "/api/seven-boards")
        self.assertEqual(data["total"], 4)
        self.assertEqual(data["board_types"][0]["unknown"], 4)
        self.assertEqual(data["board_types"][6], {"one_price": 1, "t_shape": 1, "intraday": 1, "broken": 0, "unknown": 1, "opened": 2})
        self.assertEqual(data["board_types_by_year"], {"2026": data["board_types"]})
        self.assertEqual(app.read_api(server, "/api/seven-boards?exclude_st=0")["board_types"][6]["one_price"], 2)
        self.assertEqual(app.read_api(server, "/api/seven-boards?exclude_gem=0")["board_types"][6]["t_shape"], 2)
        all_rows = app.read_api(server, "/api/seven-boards?exclude_st=0&exclude_gem=0")
        self.assertEqual(len(all_rows["rows"]), 6)
        self.assertEqual(all_rows["board_types_by_year"], {"2026": all_rows["board_types"]})
        self.assertTrue(all(sum(counts.values()) - counts["opened"] == 6 for counts in all_rows["board_types"]))
        with_bse = app.read_api(server, "/api/seven-boards?exclude_bse=0")
        self.assertEqual({row["code"] for row in with_bse["rows"]} - {row["code"] for row in data["rows"]}, {"920871", "836871"})
        self.assertEqual(with_bse["yearly_sealed"], {"2026": 6})
        self.assertEqual(with_bse["board_types_by_year"], {"2026": with_bse["board_types"]})
        self.assertEqual(with_bse["board_types"][6]["one_price"], 2)
        self.assertEqual(with_bse["board_types"][6]["t_shape"], 2)
        self.assertNotEqual(app.seven_query_key("exclude_bse=0"), app.seven_query_key(""))

    def test_sealed_cycle_continues_past_verified_suspension_and_ends_on_attempt(self):
        path = Path(__file__).parent / "test-data" / ("seven-" + uuid4().hex) / "archive.sqlite3"
        days = ["2026-10-" + str(day) for day in (19, 20, 21, 22, 23, 26, 27)]
        code = "600001"
        with closing(db.connect(path)) as archive:
            for day, boards in zip(days, (7, None, 8, None, 9, None, 1)):
                db.save_day(archive, day, [{"code": code, "name": "示例", "boards": boards}] if boards else [], "synthetic")
            db.save_suspensions(archive, days[1], [{"code": code, "name": "示例", "start": days[1], "end": None,
                                                  "resume": days[2], "reason": "", "full_day": True}], "synthetic", [])
            db.save_stock_note(archive, code, "测试备注", 0)
        with closing(intraday.connect(intraday.store_path(path))) as cache, cache:
            cache.execute("INSERT INTO seven_halts VALUES (?,?)", (days[3], code))
            terminal = {"date": days[5], "code": code}
            prices = [[slot, 10] for slot in range(1, 241)]
            cache.execute("INSERT INTO seven_minutes VALUES (?,?,?,?,?)", checked_prices(terminal, prices, 1, reference=10))
            with closing(db.connect(path)) as archive:
                runs, unchecked = archive_runs(archive, cache, since=days[4])
            self.assertEqual((len(runs), unchecked), (1, {days[5]}))
        server = SimpleNamespace(db_path=path)
        run = app.read_api(server, "/api/seven-boards")["rows"][0]
        self.assertEqual([day["date"] for day in run["days"][6:]], [days[i] for i in (0, 2, 4, 5)])
        self.assertEqual([day["boards"] for day in run["days"][6:9]], [7, 8, 9])
        self.assertEqual(run["days"][-1]["terminal"], "unsealed")
        self.assertEqual(run["days"][-1]["pct_change"], 0)
        self.assertEqual(run["note"], "测试备注")
        self.assertIn("tags", run)
        server.read_only = True
        self.assertNotIn("note", app.read_api(server, "/api/seven-boards")["rows"][0])

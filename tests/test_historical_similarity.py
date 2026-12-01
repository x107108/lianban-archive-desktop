"""Historical pool overlap uses synthetic events and never writes the live archive."""
import unittest

import database as db


def stock(code, name="测试股票", boards=1):
    return {"code": code, "name": name, "boards": boards}


class HistoricalSimilarityTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.set_settings(self.conn, range_start="2026-11-01", range_end="2026-11-30")

    def tearDown(self):
        self.conn.close()

    def save(self, day, *rows):
        db.save_day(self.conn, day, rows, "synthetic-test")

    def similarity(self, day="2026-11-05", **filters):
        return db.date_view(self.conn, day, **filters)["historical_similarity"]

    def test_rank_counts_matching_codes_not_pool_size_and_break_ties_by_recent_date(self):
        a, b, c = stock("000001"), stock("000002"), stock("600001")
        self.save("2026-11-02", a, b, c)
        self.save("2026-11-03", a, b, c)
        self.save("2026-11-04", a, stock("600002"), stock("600003"), stock("600004"))
        self.save("2026-11-05", a, b, c, stock("600005"))
        self.assertEqual(self.similarity(), {"current_total": 4, "compared_days": 3,
            "match": {"date": "2026-11-03", "common_count": 3, "similarity_pct": 75.0}})

    def test_excludes_same_day_future_unconfirmed_and_archive_padding(self):
        a = stock("000001")
        for day in ("2026-10-30", "2026-11-03", "2026-11-05", "2026-11-06"):
            self.save(day, a)
        # A non-confirmed day cannot become a candidate even if stale facts exist.
        self.conn.execute("UPDATE days SET status='unknown' WHERE date='2026-11-03'")
        self.assertEqual(self.similarity(), {"current_total": 1, "compared_days": 0, "match": None})

    def test_board_height_filters_do_not_change_first_board_comparison(self):
        a, b = stock("000001"), stock("600001", boards=3)
        self.save("2026-11-04", a, b)
        self.save("2026-11-05", a, b)
        self.assertEqual(self.similarity(boards=3), self.similarity())
        self.assertEqual(self.similarity(min_boards=2), self.similarity())

    def test_stock_overlap_uses_first_boards_on_both_dates(self):
        a, b = stock("000001"), stock("000002")
        continuing = stock("600001", boards=2)
        self.save("2026-11-03", a)
        self.save("2026-11-04", {**a, "boards": 2}, {**b, "boards": 3}, {**continuing, "boards": 1})
        self.save("2026-11-05", a, b, continuing)
        result = db.date_view(self.conn, "2026-11-05")
        self.assertEqual(result["historical_similarity"], {"current_total": 2, "compared_days": 2,
            "match": {"date": "2026-11-03", "common_count": 1, "similarity_pct": 50.0}})
        self.assertEqual(result["available_total"], 3)
        self.assertEqual(result["board_counts"], [{"boards": 1, "count": 2}, {"boards": 2, "count": 1}])

    def test_st_and_gem_filters_apply_to_both_dates_including_past_st_name(self):
        self.save("2026-11-04", stock("000001"), stock("000002", "*ST测试"),
                  stock("000003", "ST旧名"), stock("300001"))
        self.save("2026-11-05", stock("000001"), stock("000002", "*ST测试"),
                  stock("000003", "恢复正常名"), stock("300001"))
        result = self.similarity(exclude_st=True, exclude_gem=True)
        self.assertEqual(result["current_total"], 2)
        self.assertEqual(result["match"]["common_count"], 1)
        self.assertEqual(result["match"]["similarity_pct"], 50.0)
        self.assertEqual(self.similarity()["match"]["common_count"], 4)

    def test_missing_zero_and_no_common_stocks_have_no_match(self):
        self.save("2026-11-03", stock("000001"))
        self.save("2026-11-04", stock("000002"))
        self.save("2026-11-05")
        self.assertIsNone(self.similarity("2026-11-04")["match"])
        for day in ("2026-11-05", "2026-11-09"):
            self.assertEqual(self.similarity(day)["current_total"], 0)
            self.assertIsNone(self.similarity(day)["match"])

    def test_provisional_refresh_and_corrected_history_recompute_without_saving_live_events(self):
        a, b = stock("000001"), stock("600001")
        self.save("2026-11-03", a, b)
        self.save("2026-11-04", a, b)
        snapshot = {"source": "synthetic-live", "note": "盘中暂定", "fetched_at": db.now_iso(),
                    "records": db.validated_records("2026-11-05", [a, {**b, "boards": 2}], "synthetic-live")}
        first = self.similarity(snapshot=snapshot)
        self.assertEqual(first["match"]["date"], "2026-11-04")
        self.assertEqual((first["current_total"], first["match"]["common_count"]), (1, 1))
        snapshot["records"] = db.validated_records("2026-11-05", [a, b], "synthetic-live")
        self.assertEqual(self.similarity(snapshot=snapshot)["match"]["common_count"], 2)
        self.save("2026-11-04", a)
        self.assertEqual(self.similarity(snapshot=snapshot)["match"]["date"], "2026-11-03")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events WHERE date='2026-11-05'").fetchone()[0], 0)
        self.save("2026-11-05", b)
        self.assertEqual(self.similarity(snapshot=snapshot)["current_total"], 1,
                         "confirmed archive overrides a previous provisional snapshot")

    def test_sector_and_stock_can_choose_different_days(self):
        a = {**stock("000001"), "industry": "算力"}
        consumers = [{**stock(code), "industry": "消费"} for code in ("000002", "000003", "000004")]
        self.save("2026-11-05", a, *consumers)
        self.save("2026-11-04", a, *consumers[:2],
                  *[{**stock(code), "industry": "算力"} for code in ("600005", "600006", "600007")])
        self.save("2026-11-03", {**stock("600010"), "industry": "算力"},
                  *[{**stock(code), "industry": "消费"} for code in ("600011", "600012", "600013")])
        result = db.date_view(self.conn, "2026-11-05")
        self.assertEqual(result["historical_similarity"]["match"]["date"], "2026-11-04")
        sector = result["sector_similarity"]
        self.assertEqual(sector["match"], {"date": "2026-11-03", "common_count": 2, "similarity_pct": 100.0})
        self.assertEqual((sector["current_total"], sector["tagged_stocks"], sector["pool_total"]), (2, 4, 4))
        self.assertEqual(db.date_view(self.conn, "2026-11-05", boards=2)["sector_similarity"], sector)

    def test_sector_matches_distribution_not_just_common_sector_count_and_ties_use_recent_day(self):
        for day, start, sectors in [("2026-11-02", 600010, ["消费", "算力"]),
                                    ("2026-11-03", 600020, ["消费", "消费", "消费", "算力"]),
                                    ("2026-11-04", 600030, ["消费", "消费", "消费", "算力"]),
                                    ("2026-11-05", 600040, ["消费", "消费", "消费", "算力"])]:
            self.save(day, *[{**stock(str(start + i)), "industry": sector} for i, sector in enumerate(sectors)])
        result = db.date_view(self.conn, "2026-11-05")
        self.assertIsNone(result["historical_similarity"]["match"])
        self.assertEqual(result["sector_similarity"]["match"]["date"], "2026-11-04")
        self.assertEqual(result["sector_similarity"]["match"]["similarity_pct"], 100.0)

    def test_sector_distribution_uses_first_boards_on_both_dates(self):
        def tagged(code, industry, boards=1):
            return {**stock(code, boards=boards), "industry": industry}

        self.save("2026-11-02", tagged("600001", "消费", 2))
        self.save("2026-11-03", tagged("600002", "算力"), tagged("600003", "消费"), tagged("600004", "金融", 2))
        self.save("2026-11-04", tagged("600005", "算力"), tagged("600006", "消费", 2), tagged("600007", "金融"))
        self.save("2026-11-05", tagged("600008", "算力"), tagged("600009", "消费"), tagged("600010", "金融", 2))
        result = db.date_view(self.conn, "2026-11-05")
        self.assertEqual(result["sector_similarity"], {"current_total": 2, "tagged_stocks": 2, "pool_total": 2,
            "historical_days": 3, "compared_days": 2,
            "match": {"date": "2026-11-03", "common_count": 2, "similarity_pct": 100.0}})
        self.assertEqual(result["tag_board_counts"]["金融"], {"2": 1})
        self.assertEqual(result["leader_pool"][0]["code"], "600010")

    def test_sector_parent_and_children_count_each_stock_once(self):
        self.save("2026-11-03", {**stock("600001"), "industry": "科技"}, {**stock("600002"), "industry": "消费"})
        self.save("2026-11-04", {**stock("600003"), "industry": "科技"}, {**stock("600004"), "industry": "科技"},
                  {**stock("600005"), "industry": "消费"})
        self.save("2026-11-05", stock("000001"), {**stock("000002"), "industry": "消费"})
        db.save_stock_tags(self.conn, "000001", ["科技", "算力", "AI"], 0)
        self.conn.executemany("INSERT INTO tag_nodes VALUES (?,?,?)",
                              [("科技", "科技", None), ("算力", "算力", "科技"), ("ai", "AI", "科技")])
        result = db.date_view(self.conn, "2026-11-05")["sector_similarity"]
        self.assertEqual(result["current_total"], 2)
        self.assertEqual(result["match"], {"date": "2026-11-03", "common_count": 2, "similarity_pct": 100.0})

    def test_sector_st_gem_and_archive_boundaries_use_both_days(self):
        for day, offset in [("2026-10-30", 0), ("2026-11-03", 10), ("2026-11-05", 20), ("2026-11-06", 30)]:
            self.save(day, {**stock(str(600001 + offset)), "industry": "消费"},
                      {**stock(str(300001 + offset)), "industry": "算力"},
                      {**stock(str(600002 + offset), "*ST测试"), "industry": "算力"})
        result = db.date_view(self.conn, "2026-11-05", exclude_st=True, exclude_gem=True)["sector_similarity"]
        self.assertEqual(result["current_total"], 1)
        self.assertEqual(result["tagged_stocks"], 1)
        self.assertEqual(result["compared_days"], 1)
        self.assertEqual(result["match"], {"date": "2026-11-03", "common_count": 1, "similarity_pct": 100.0})
        self.conn.execute("UPDATE days SET status='unknown' WHERE date='2026-11-03'")
        self.assertIsNone(db.date_view(self.conn, "2026-11-05")["sector_similarity"]["match"])

    def test_sector_missing_tags_and_disjoint_labels_do_not_create_similarity(self):
        self.save("2026-11-03", stock("600001"))
        self.save("2026-11-04", {**stock("600002"), "industry": "消费"})
        self.save("2026-11-05", {**stock("600003"), "industry": "算力"})
        for day in ("2026-11-03", "2026-11-04", "2026-11-05", "2026-11-09"):
            self.assertIsNone(db.date_view(self.conn, day)["sector_similarity"]["match"])
        self.assertEqual(db.date_view(self.conn, "2026-11-04")["sector_similarity"]["compared_days"], 0)
        self.assertEqual(db.date_view(self.conn, "2026-11-03")["sector_similarity"]["current_total"], 0)

    def test_sector_uses_each_historical_industry_when_no_current_profile_exists(self):
        self.save("2026-11-03", {**stock("000001"), "industry": "消费"})
        self.save("2026-11-04", {**stock("600001"), "industry": "算力"})
        self.save("2026-11-05", {**stock("000001"), "industry": "算力"})
        self.assertEqual(db.date_view(self.conn, "2026-11-05")["sector_similarity"]["match"]["date"], "2026-11-04")

    def test_sector_reuses_effective_concept_tags_and_recomputes_after_edit(self):
        for day, code in [("2026-11-03", "600001"), ("2026-11-04", "600002"), ("2026-11-05", "000001")]:
            self.save(day, stock(code))
        db.set_settings(self.conn, default_tag_mode="concept_intersection")
        db.save_default_tags(self.conn, [{"code": code, "tags": [tag], "ths_tags": [tag], "cls_tags": [tag], "fetched_at": db.now_iso()}
                                        for code, tag in [("600001", "算力"), ("600002", "消费"), ("000001", "算力")]], "synthetic")
        self.assertEqual(db.date_view(self.conn, "2026-11-05")["sector_similarity"]["match"]["date"], "2026-11-03")
        db.save_stock_tags(self.conn, "000001", ["消费"], 0)
        self.assertEqual(db.date_view(self.conn, "2026-11-05")["sector_similarity"]["match"]["date"], "2026-11-04")

    def test_sector_provisional_updates_recompute_without_writing_events(self):
        self.save("2026-11-03", {**stock("600001"), "industry": "消费"}, {**stock("600002"), "industry": "算力"})
        self.save("2026-11-04", {**stock("600003"), "industry": "消费"})
        snapshot = {"source": "synthetic-live", "note": "盘中暂定", "fetched_at": db.now_iso(),
                    "records": db.validated_records("2026-11-05", [{**stock("000001"), "industry": "消费"}], "synthetic-live")}
        self.assertEqual(db.date_view(self.conn, "2026-11-05", snapshot=snapshot)["sector_similarity"]["match"]["date"], "2026-11-04")
        snapshot["records"] += db.validated_records("2026-11-05", [{**stock("000002"), "industry": "算力"}], "synthetic-live")
        self.assertEqual(db.date_view(self.conn, "2026-11-05", snapshot=snapshot)["sector_similarity"]["match"]["date"], "2026-11-03")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events WHERE date='2026-11-05'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()

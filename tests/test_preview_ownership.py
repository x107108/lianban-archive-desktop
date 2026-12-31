"""Disclosed-name matching, snapshot replacement and selected-date live/close priority."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import unittest

import app
import database as db
import shareholders as sh
import control_owners as control


class PreviewOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.save_day(self.conn, "2026-10-28", [
            {"code": code, "name": name, "boards": 1} for code, name in
            [("000001", "本股"), ("000002", "两个共同股东"), ("000003", "同涨票"), ("000004", "退出票")]], "synthetic")
        self.now = datetime(2026, 10, 29, 10, 30, tzinfo=db.TZ)
        self.seed(["000001", "000002", "000003", "000004"], {
            "000001": ["共同机构", "另一机构"], "000002": ["共同机构", "另一机构"],
            "000003": ["共同机构"], "000004": ["共同机构"]})

    def tearDown(self):
        self.conn.close()

    def seed(self, codes, names, day="2026-09-30"):
        rows = [{"code": code, "holder_name": name, "holder_key": name, "holder_type": "其他", "report_date": day}
                for code in codes for name in names.get(code, [])]
        sh.save_batch(self.conn, codes, {"total": rows, "float": rows})

    def view(self, **kwargs):
        return sh.stock_view(self.conn, "000001", now=self.now, **kwargs)

    def live(self, codes, day="2026-10-29"):
        import json
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO live_pools VALUES (?,?,?,?,?,?)", (day,
                json.dumps([{"code": code} for code in codes]), "synthetic", self.now.isoformat(), None, ""))

    def test_coverage_reuses_archive_totals_until_the_next_disclosure(self):
        import stock_strong_links
        from query_cache import install_revisions

        stock_strong_links.install(self.conn)
        install_revisions(self.conn)
        scans = []
        self.conn.set_trace_callback(lambda sql: scans.append(sql) if "COUNT(DISTINCT code)" in sql else None)
        self.assertEqual(self.view(limit=1)["coverage"], 4)
        self.live(["000002"])
        other = sh.stock_view(self.conn, "000002", now=self.now, limit=2)
        self.assertEqual((other["coverage"], other["date_status"]), (4, "provisional"))
        self.assertEqual(len(scans), 1)
        self.seed(["000005"], {"000005": ["新披露机构"]})
        self.assertEqual(self.view()["coverage"], 5)
        self.assertEqual(len(scans), 2)

    def test_refresh_only_writes_changed_holders_and_checks_unmodified_profiles(self):
        before = self.conn.total_changes
        with patch.object(db, "now_iso", return_value="2026-10-29T10:30:00+08:00"):
            self.seed(["000001"], {"000001": ["另一机构", "共同机构"]})
        self.assertEqual(self.conn.total_changes - before, 2, "only the two profile check times are updated")
        self.assertEqual(self.conn.execute("SELECT min(fetched_at) FROM shareholder_profiles WHERE code='000001'").fetchone()[0],
                         "2026-10-29T10:30:00+08:00")
        row = {"code": "000001", "holder_key": "共同机构", "holder_name": "共同机构", "holder_type": "其他",
               "report_date": "2026-09-30", "holding_ratio": 6.5, "holding_shares": 12345, "holder_id": "A"}
        sh.save_batch(self.conn, ["000001"], {"float": [row, dict(row, holding_ratio=1)]})
        snapshot = [tuple(r) for r in self.conn.execute(
            "SELECT scope,holder_key,holding_ratio,holding_shares,holder_id FROM stock_shareholders "
            "WHERE code='000001' ORDER BY scope,holder_key")]
        self.assertEqual(snapshot, [("float", "共同机构", 6.5, 12345, "A"), ("total", "共同机构", None, None, None),
                                    ("total", "另一机构", None, None, None)])

    def test_top_holder_links_use_the_institution_id_from_the_selected_list(self):
        holder = {"code": "000001", "holder_name": "同名机构", "holder_key": "同名机构",
                  "holder_id": "101", "holder_type": "机构", "report_date": "2026-09-30"}
        sh.save_batch(self.conn, ["000001", "000003"], {"total": [
            holder, {**holder, "code": "000003", "holder_id": "303"}]})
        sh.save_batch(self.conn, ["000001", "000002"], {"float": [
            {**holder, "holder_id": "202"},
            {**holder, "code": "000002", "holder_name": "机构新名", "holder_key": "机构新名"}]})
        lists = self.view()["own_holders"]
        self.assertTrue(lists["total"][0]["has_other_stocks"])
        self.assertFalse(lists["float"][0]["has_other_stocks"])
        row, = sh.owner_stock_view(self.conn, "000001", "同名机构", scope="total")["rows"]
        self.assertEqual((row["code"], row["aliases"]), ("000002", ["机构新名"]))
        self.assertEqual(sh.owner_stock_view(self.conn, "000001", "同名机构", scope="float")["rows"], [])

    def test_limited_peers_filter_entities_before_ranking_and_keep_full_own_lists(self):
        self.live(["000001", "000003", "000004"])
        with self.conn:
            self.conn.execute("UPDATE stock_shareholders SET holder_type='QFII' WHERE code='000003' AND scope='float'")
            self.conn.execute("UPDATE stock_shareholders SET holder_type='基金' WHERE code='000002' AND holder_key='另一机构'")
        control.save_batch(self.conn, ["000004"], [
            {"code": "000004", "kind": "controller", "holder_key": "共同机构", "holder_name": "共同机构",
             "holder_type": "控股机构", "via_name": "", "source_url": "https://example.com/source"}
        ], {"000004"})
        full = self.view()
        self.assertNotIn("filtered_total", full)
        self.assertEqual(self.view(limit=1), {**full, "rows": full["rows"][:1], "filtered_total": 3})
        blocked = {"基金", "QFII", "控股机构"}
        page = self.view(limit=2, blocked=blocked)
        self.assertEqual((page["total"], page["filtered_total"]), (3, 2))
        self.assertEqual([peer["code"] for peer in page["rows"]], ["000003", "000002"])
        self.assertEqual([peer["shared_count"] for peer in page["rows"]], [1, 1])
        self.assertEqual(page["rows"][0], full["rows"][0], "float-only conflict must not hide the total report")
        self.assertEqual(page["rows"][1]["holders"][0]["name"], "共同机构")
        self.assertEqual(page["own_holders"], full["own_holders"])
        self.assertEqual(self.view(limit=1, blocked=blocked)["rows"], page["rows"][:1])
        empty = self.view(limit=50, blocked=blocked | {"其他"})
        self.assertEqual((empty["total"], empty["filtered_total"], empty["rows"]), (3, 0, []))

    def test_limited_peers_rank_by_visible_count_and_code(self):
        self.seed(["000001", "000002", "000003", "000004"], {
            "000001": ["香港中央结算有限公司", "甲", "乙", "丙"],
            "000002": ["香港中央结算有限公司", "甲"],
            "000003": ["乙", "丙"], "000004": ["甲", "乙"]})
        self.assertEqual(self.view()["rows"][0]["code"], "000002")
        page = self.view(limit=2, blocked={"香港中央结算有限公司"})
        self.assertEqual(page["filtered_total"], 3)
        self.assertEqual([peer["code"] for peer in page["rows"]], ["000003", "000004"])
        empty = sh.stock_view(self.conn, "000005", now=self.now, limit=50)
        self.assertEqual((empty["total"], empty["filtered_total"], empty["rows"]), (0, 0, []))

    def test_preview_control_route_reads_cached_ownership_without_loading_peers(self):
        path = Path(__file__).parent / "test-data" / ("shareholder-control-" + uuid4().hex) / "archive.sqlite3"
        with closing(db.connect(path)) as conn:
            control.save_batch(conn, ["000001", "000002"], [{"code": "000001", "kind": "actual_controller",
                "holder_key": "样本控制人", "holder_name": "样本控制人", "holder_type": "控股机构",
                "via_name": "", "source_url": "https://example.com/control"}], {"000001", "000002"})
            db.set_settings(conn, control_owner_status="current")
        server = SimpleNamespace(db_path=path, read_only=True)
        with patch.object(sh, "stock_view", side_effect=AssertionError("preview controls read independently")):
            row = app.read_api(server, "/api/stock-control-owners?code=000001")
            empty = app.read_api(server, "/api/stock-control-owners?code=000002")
            unknown = app.read_api(server, "/api/stock-control-owners?code=000003")
        self.assertEqual(set(row), {"code", "control_owners", "control_status", "control_checked"})
        self.assertEqual((row["code"], row["control_status"], row["control_checked"]), ("000001", "current", True))
        self.assertEqual([(owner["kind"], owner["name"]) for owner in row["control_owners"]],
                         [("actual_controller", "样本控制人")])
        self.assertEqual(empty["control_owners"], [])
        self.assertTrue(empty["control_checked"])
        self.assertFalse(unknown["control_checked"])
        with self.assertRaises(ValueError):
            app.read_api(server, "/api/stock-control-owners?code=bad")

    def test_owner_stocks_sort_by_total_ratio_then_fall_back_to_float_ratio(self):
        codes = ["000001", "001312", "300791", "600001", "600002", "600003", "600004"]
        name = "样本股东"

        def holding(code, ratio):
            return {"code": code, "holder_key": name, "holder_name": name, "holder_type": "个人",
                    "report_date": "2026-09-30", "holding_ratio": ratio, "holding_shares": 1000}

        with closing(db.connect(":memory:")) as conn:
            db.save_day(conn, "2026-10-29", [{"code": code, "name": code, "boards": 1} for code in codes], "synthetic")
            control.save_batch(conn, codes, [
                {"code": code, "kind": "controller", "holder_key": name, "holder_name": name,
                 "holder_type": "个人", "via_name": "", "source_url": "https://example.com/control"}
                for code in ["000001", "600003"]
            ], set(codes))
            sh.save_batch(conn, codes, {
                "total": [holding("001312", 2.06), holding("300791", 5.54), holding("600001", None),
                          holding("600002", 0), holding("600004", 2.06)],
                "float": [holding("300791", 1.6586), holding("600001", 10.01), holding("600004", 12.5)],
            })
            rows = sh.owner_stock_view(conn, "000001", name)["rows"]
        self.assertEqual([row["code"] for row in rows],
                         ["600001", "300791", "001312", "600004", "600002", "600003"])

    def test_both_owner_roles_find_minority_holdings_by_institution_even_after_renaming(self):
        owner = {"code": "000001", "holder_key": "原名", "holder_name": "原名", "holder_id": "10188",
                 "holder_type": "控股机构", "via_name": "", "source_url": ""}
        control.save_batch(self.conn, ["000001"], [
            {**owner, "kind": kind} for kind in ("controller", "actual_controller")
        ], {"000001"})
        holding = {"code": "000002", "holder_key": "新名", "holder_name": "新名", "holder_id": "10188",
                   "holder_type": "机构", "report_date": "2026-09-30", "holding_ratio": 0.01}
        collision = {**holding, "code": "000003", "holder_id": "222", "holder_key": "原名", "holder_name": "原名"}
        sh.save_batch(self.conn, ["000002"], {"float": [holding]})
        sh.save_batch(self.conn, ["000003"], {"total": [collision]})
        controls = sh.stock_control_view(self.conn, "000001", {})["control_owners"]
        self.assertEqual([o["has_other_stocks"] for o in controls], [True, True])
        rows = sh.owner_stock_view(self.conn, "000001", "原名")["rows"]
        self.assertEqual([s["code"] for s in rows], ["000002"])
        self.assertEqual(rows[0]["relations"], [])
        self.assertEqual(rows[0]["aliases"], ["新名"])
        self.assertEqual(rows[0]["reports"][0]["scope"], "float")
        self.assertEqual(rows[0]["reports"][0]["holding_ratio"], 0.01)
        # A legacy report without an ID can still be linked by full name.
        legacy = {**collision, "holder_id": None, "holding_ratio": None}
        sh.save_batch(self.conn, ["000003"], {"total": [legacy]})
        self.assertEqual([r["code"] for r in sh.owner_stock_view(self.conn, "000001", "原名")["rows"]],
                         ["000002", "000003"])

    def test_only_evidenced_indirect_holdings_follow_the_latest_reports_and_stay_separate(self):
        parent = control.PARENT_OWNER_NAME
        control.save_batch(self.conn, ["000001"], [{
            "code": "000001", "kind": "actual_controller", "holder_key": parent, "holder_name": parent,
            "holder_type": "国资", "via_name": "", "source_url": "",
        }], {"000001"})
        self.seed(["000001", "000002", "000003"], {"000001": [control.PARENT_OWNER_VIA],
                  "000002": [control.PARENT_OWNER_VIA], "000003": [control.PARENT_OWNER_VIA + "分公司"]})
        self.assertTrue(sh.stock_control_view(self.conn, "000001", {})["control_owners"][0]["has_other_stocks"])
        row, = sh.owner_stock_view(self.conn, "000001", parent)["rows"]
        self.assertEqual(row["code"], "000002")
        self.assertEqual(row["reports"], [])
        self.assertEqual(row["relations"], [])
        self.assertEqual(row["indirect"]["via_name"], control.PARENT_OWNER_VIA)
        self.assertEqual(row["indirect"]["source_url"], control.PARENT_OWNER_URL)
        self.assertEqual([r["scope"] for r in row["indirect"]["reports"]], ["total", "float"])
        self.seed(["000002"], {"000002": [parent, control.PARENT_OWNER_VIA]})
        mixed, = sh.owner_stock_view(self.conn, "000001", parent)["rows"]
        self.assertEqual(len(mixed["reports"]), 2)
        self.assertEqual(len(mixed["indirect"]["reports"]), 2)
        self.seed(["000002"], {"000002": ["其他机构"]}, day="2026-10-15")
        self.assertEqual(sh.owner_stock_view(self.conn, "000001", parent)["rows"], [])
        self.assertFalse(sh.stock_control_view(self.conn, "000001", {})["control_owners"][0]["has_other_stocks"])

    def test_direct_and_indirect_reports_precede_control_only_matches_without_mixing_ratios(self):
        name = control.PARENT_OWNER_NAME
        codes = ["000001", "000002"]
        control.save_batch(self.conn, codes, [
            {"code": code, "kind": "actual_controller", "holder_key": name, "holder_name": name,
             "holder_type": "国资", "via_name": "", "source_url": ""} for code in codes
        ], set(codes))
        sh.save_batch(self.conn, ["000003", "000004"], {"total": [
            {"code": code, "holder_key": holder, "holder_name": holder, "holder_type": "机构",
             "report_date": "2026-09-30", "holding_ratio": ratio}
            for code, holder, ratio in [("000003", control.PARENT_OWNER_VIA, 30), ("000004", name, 0.01)]
        ]})
        rows = sh.owner_stock_view(self.conn, "000001", name)["rows"]
        self.assertEqual([r["code"] for r in rows], ["000004", "000003", "000002"])

    def test_owner_stocks_route_uses_the_selected_disclosed_owner_and_retains_control_roles(self):
        from urllib.parse import urlencode

        path = Path(__file__).parent / "test-data" / ("owner-stocks-" + uuid4().hex) / "archive.sqlite3"
        codes = ["000001", "000002", "000003", "000004"]
        name = "样本控股集团"
        actual_name = "样本实际控制人"
        float_name = "仅流通股东"
        with closing(db.connect(path)) as conn:
            db.save_day(conn, "2026-10-29", [{"code": code, "name": stock, "boards": 1}
                        for code, stock in zip(codes, ["本股", "共同控制", "*ST直接持股", "不同股东"])], "synthetic")
            control.save_batch(conn, codes, [
                {"code": code, "kind": kind, "holder_key": holder, "holder_name": holder,
                 "holder_type": "控股机构", "via_name": "", "source_url": "https://example.com/control"}
                for code, kind, holder in [("000001", "controller", name), ("000001", "actual_controller", actual_name),
                    ("000001", "actual_controller", "仅见于本股的控制人"), ("000002", "actual_controller", name),
                    ("000003", "controller", name), ("000002", "actual_controller", actual_name),
                    ("000002", "controller", float_name)]
            ], set(codes))
            holdings = [
                {"code": code, "holder_key": holder, "holder_name": holder, "holder_type": "控股机构",
                 "report_date": "2026-09-30", "holding_ratio": 12.5, "holding_shares": 25000}
                for code, holder in [("000001", name), ("000003", name), ("000004", f"{name}一分公司")]
            ]
            sh.save_batch(conn, codes, {"total": holdings,
                "float": [{**holdings[1], "holding_ratio": 13.1, "holding_shares": 23000},
                          {**holdings[0], "holder_key": float_name, "holder_name": float_name}]})
        server = SimpleNamespace(db_path=path, read_only=True)

        def owner_stocks(holder, code="000001", **params):
            return app.read_api(server, "/api/stock-owner-stocks?" + urlencode({"code": code, "name": holder, **params}))

        owners = app.read_api(server, "/api/stock-control-owners?code=000001")["control_owners"]
        self.assertEqual({owner["name"]: owner["has_other_stocks"] for owner in owners},
                         {name: True, actual_name: True, "仅见于本股的控制人": False})
        result = owner_stocks(name)
        self.assertEqual(owner_stocks(name, scope="total"), result)
        lists = app.read_api(server, "/api/stock-shareholders?code=000001")["own_holders"]
        self.assertTrue(lists["float"][0]["has_other_stocks"])
        controlled, = owner_stocks(float_name, scope="float")["rows"]
        self.assertEqual((controlled["code"], controlled["reports"]), ("000002", []))
        self.assertEqual(controlled["relations"][0]["kind"], "controller")
        with self.assertRaises(ValueError):
            owner_stocks(float_name)
        with self.assertRaises(ValueError):
            owner_stocks(float_name, scope="total")
        with self.assertRaises(ValueError):
            owner_stocks(name, scope="unknown")
        self.assertEqual(result["name"], name)
        self.assertEqual([row["code"] for row in result["rows"]], ["000003", "000002"])
        direct, role_only = result["rows"]
        self.assertEqual(direct["name"], "*ST直接持股")
        self.assertEqual(direct["reports"], [
            {"scope": "total", "report_date": "2026-09-30", "holding_ratio": 12.5, "holding_shares": 25000},
            {"scope": "float", "report_date": "2026-09-30", "holding_ratio": 13.1, "holding_shares": 23000},
        ])
        self.assertEqual(direct["relations"][0]["kind"], "controller")
        self.assertEqual(role_only["reports"], [])
        self.assertEqual(role_only["relations"][0]["kind"], "actual_controller")
        self.assertEqual([row["code"] for row in owner_stocks(actual_name)["rows"]], ["000002"])
        self.assertEqual(owner_stocks("仅见于本股的控制人")["rows"], [])
        with self.assertRaisesRegex(ValueError, "未找到"):
            owner_stocks(f"{name}一分公司")
        with self.assertRaisesRegex(ValueError, "六位"):
            owner_stocks(name, "bad")

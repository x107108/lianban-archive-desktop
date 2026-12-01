from collections import Counter
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import intraday_ths as ths


DAY = "2026-11-30"
MARKET = "bk_885710"


def response(market=MARKET, day="20261130", status=200):
    quote = {"name": "锂电池概念", "pre": "1482.611", "date": day, "dates": [day], "data": (
        "0930,1491.563,3511428900.00,19.571,179423300;1130,1528,8700,19.194,490;"
        "1301,1533,6500,19.193,350;1500,1545.753,4263670000,19.168,242388000")}
    return SimpleNamespace(status_code=status, text=f"quotebridge_v6_time_{market}_last({json.dumps({market: quote})})",
                           raise_for_status=lambda: None)


class TonghuashunProviderTests(unittest.TestCase):
    def test_minute_parser_rejects_other_dates_and_market_codes(self):
        with patch.object(ths.requests, "get", side_effect=[response(day="20261127"), response(market="bk_886032"), response()]) as get:
            detail = ths.minute_series(DAY, "THS885710")
        self.assertEqual(get.call_count, 3)
        self.assertEqual(detail["date"], DAY)
        self.assertEqual(detail["previous_close"], 1482.611)
        self.assertEqual(detail["status"], "partial")
        self.assertEqual(detail["points"][0], {"slot": 0, "time": "09:30", "price": 1491.563,
                                               "volume": 179423300, "amount": 3511428900, "average": None})
        self.assertEqual([point["slot"] for point in detail["points"]], [0, 120, 121, 240])
        self.assertTrue(all(point["average"] is None for point in detail["points"]))

    def test_latest_web_quote_cannot_be_used_for_an_older_session(self):
        with patch.object(ths.requests, "get", return_value=response()):
            detail = ths.minute_series("2026-11-27", "THS885710")
        self.assertEqual(detail["date"], "2026-11-27")
        self.assertEqual(detail["status"], "missing")
        self.assertEqual(detail["points"], [])
        self.assertIsNone(detail["previous_close"])

    def test_access_limit_does_not_try_other_quote_routes(self):
        with patch.object(ths.requests, "get", return_value=response(status=403)) as get:
            detail = ths.minute_series(DAY, "THS885710")
        self.assertEqual(detail["status"], "error")
        self.assertIn("访问受限", detail["note"])
        get.assert_called_once()

    def test_complete_snapshot_is_available_offline(self):
        with patch.object(ths.requests, "get", side_effect=AssertionError("network request")):
            rows = ths.catalog()
        self.assertEqual(Counter(row["category"] for row in rows), {"industry": 90, "concept": 361})
        self.assertEqual(len({row["code"] for row in rows}), len(rows))
        batteries = {row["name"]: row["code"] for row in rows if row["name"] in ("电池", "锂电池概念", "固态电池")}
        self.assertEqual(batteries, {"电池": "THS881281", "锂电池概念": "THS885710", "固态电池": "THS886032"})

    def test_partial_catalogue_refresh_keeps_previously_verified_names(self):
        previous = [{"code": "THS885710", "name": "已核验改名", "category": "concept", "page_id": "300733"}]
        new_industry = '<a href="https://q.10jqka.com.cn/thshy/detail/code/881281/">更新电池</a>'
        with patch.object(ths, "_page", side_effect=[new_industry, ths.requests.ConnectionError()]):
            rows = {row["code"]: row["name"] for row in ths.catalog(refresh=True, previous=previous)}
        self.assertEqual(rows["THS885710"], "已核验改名")
        self.assertEqual(rows["THS881281"], "更新电池")
        with patch.object(ths, "_page", side_effect=ths.requests.ConnectionError()):
            with self.assertRaisesRegex(OSError, "无法复核"):
                ths.catalog(refresh=True, previous=previous)


if __name__ == "__main__":
    unittest.main()

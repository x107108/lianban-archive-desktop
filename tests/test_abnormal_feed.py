import unittest
from unittest.mock import patch

import abnormal_feed as feed


class AbnormalFeedTest(unittest.TestCase):
    @patch("abnormal_feed._get_json")
    def test_monitor_returns_source_dates_and_optional_link(self, get_json):
        get_json.return_value = [{
            "STKCODE": "002771", "STKNAME": "真视通", "MARKET": "0",
            "VALIDATESTARTDATE": "2026-12-01", "VALIDATEENDDATE": "2026-12-14",
            "LINK_URL": "javascript:alert(1)",
        }, {
            "STKCODE": "605255", "STKNAME": "天普股份", "MARKET": "1",
            "VALIDATESTARTDATE": "2026-11-19", "VALIDATEENDDATE": "2026-12-02",
            "LINK_URL": "https://wap.18.cn/app/detail/818/3265",
        }]
        first, second = feed.fetch_monitor()
        self.assertEqual(first, {"code": "002771", "name": "真视通", "market": "SZ",
                                 "start": "2026-12-01", "end": "2026-12-14", "url": None})
        self.assertEqual(second["market"], "SH")
        self.assertEqual(second["url"], "https://wap.18.cn/app/detail/818/3265")

    @patch("abnormal_feed._get_json")
    def test_candidate_rules_for_same_code_remain_independent(self, get_json):
        first = {
            "SECURITY_CODE": "688066", "SECURITY_NAME_ABBR": "*ST航图", "MARKET_CODE": "1",
            "TRADE_DATE": "2026-11-30 00:00:00", "IS_HAPPEN": "1", "IS_POSITIVE": "0",
            "UNUSUAL_TYPE": "连续十个交易日内日收盘价涨跌幅偏离值累计达到-50%",
            "CHANGE_RATE": -3.680981595092, "MAX_DAYS": 9,
            "DEVUATION_VALUE": -55.47, "CHANGE_RATE_TARGET": 4.97,
        }
        second = {**first, "UNUSUAL_TYPE": "连续三十个交易日内日收盘价涨跌幅偏离值累计达到-70%",
                  "MAX_DAYS": 19, "DEVUATION_VALUE": -77.34, "CHANGE_RATE_TARGET": 11.63}
        get_json.return_value = {"success": True, "result": {"count": 2, "data": [first, second]}}
        rows = feed.fetch_candidates("2026-11-30")
        self.assertEqual(get_json.call_args.args[2]["filter"], "(TRADE_DATE='2026-11-30')")
        self.assertEqual([row["trigger_pct"] for row in rows], [4.97, 11.63])
        self.assertEqual([row["deviation"] for row in rows], [-55.47, -77.34])
        self.assertEqual([row["duration_days"] for row in rows], [9, 19])
        self.assertTrue(all(row["triggered"] and not row["positive"] for row in rows))
        with self.assertRaisesRegex(ValueError, "记录日期与请求日不一致"):
            feed.fetch_candidates("2026-12-01")

    @patch("abnormal_feed._get_json")
    def test_empty_candidate_response_is_distinct_from_an_error(self, get_json):
        get_json.return_value = {"code": 9201, "success": False, "message": "返回数据为空", "result": None}
        self.assertEqual(feed.fetch_candidates("2026-12-01"), [])
        get_json.return_value["code"] = 500
        with self.assertRaisesRegex(ValueError, "返回格式异常"):
            feed.fetch_candidates("2026-12-01")


if __name__ == "__main__":
    unittest.main()

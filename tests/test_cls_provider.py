"""Current-day provider selection, date integrity, totals, and source isolation."""
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import provider


class CurrentPoolTests(unittest.TestCase):
    day = "2026-10-16"
    after = datetime.fromisoformat("2026-10-16T15:30:00+08:00")

    def cls_row(self, **changes):
        return {"secu_code": "sh600001", "secu_name": "测试股份", "last_px": 11.0,
                "change": 0.1, "time": "2026-10-16 14:45:00", "num_stocks": 1,
                "limit_up_days": 11, "up_reason": "测试原因", **changes}

    def xgb_payload(self, day=None):
        day = day or self.day
        stamp = int(datetime.fromisoformat(day + "T14:45:00+08:00").timestamp())
        return {"code": 20000, "data": [{"symbol": "600001.SS", "stock_chi_name": "测试股份",
                 "limit_up_days": 1, "price": 11.0, "change_percent": 0.1,
                 "first_limit_up": stamp, "last_limit_up": stamp}]}

    def fetch(self, payloads, *, day=None, now=None, **options):
        responses = [value if isinstance(value, Exception) else SimpleNamespace(json=lambda value=value: value)
                     for value in payloads]
        with patch.object(provider, "_get", side_effect=responses) as get, \
             patch.object(provider, "_save_raw", return_value="synthetic.json"):
            result = provider.fetch_day(day or self.day, now=now or self.after, **options)
        return result, get

    def test_cls_full_pool_keeps_continuous_boards_and_unknown_optional_fields(self):
        rows = provider.normalize_cls_pool({"code": 200, "data": [self.cls_row()]}, self.day)
        self.assertEqual(rows[0]["boards"], 11)
        self.assertEqual(rows[0]["pct_change"], 10.0)
        self.assertEqual(rows[0]["source"], provider.CLS_SOURCE)
        for field in ("first_time", "last_time", "turnover", "open_times"):
            self.assertIsNone(rows[0][field])

    def test_bad_dates_totals_duplicates_and_core_fields_reject_entire_pool(self):
        invalid = [{"time": "2026-10-15 14:45:00"}, {"time": None}, {"num_stocks": 2},
                   {"num_stocks": True}, {"limit_up_days": 0}, {"limit_up_days": 2.5},
                   {"secu_code": "600001"}, {"last_px": 0}, {"change": "NaN"},
                   {"change": "1e308"}, {"secu_name": ""}]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(provider.ProviderError):
                provider.normalize_cls_pool({"code": 200, "data": [self.cls_row(**changes)]}, self.day)
        with self.assertRaises(provider.ProviderError):
            provider.normalize_cls_pool({"code": 200, "data": [self.cls_row(num_stocks=2)] * 2}, self.day)

    def test_unknown_or_incomplete_shapes_are_rejected(self):
        for payload in [None, [], {"code": 9004, "data": []}, {"code": 200, "data": None},
                        {"code": 200, "data": {"items": []}}, {"code": 200, "data": [None]}]:
            with self.subTest(payload=payload), self.assertRaises(provider.ProviderError):
                provider.normalize_cls_pool(payload, self.day)

    def test_after_cutoff_prefers_cls_and_labels_the_source(self):
        result, get = self.fetch([{"code": 200, "data": [self.cls_row()]}])
        self.assertEqual(result.source, provider.CLS_SOURCE)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.records[0]["boards"], 11)
        get.assert_called_once()
        self.assertEqual(get.call_args.args[0], provider.CLS_POOL_URL)

    def test_before_cutoff_and_verified_history_need_no_fallback(self):
        for day, now in [(self.day, "2026-10-16T15:29:59+08:00"),
                         ("2026-10-15", "2026-10-16T15:30:00+08:00")]:
            result, get = self.fetch([self.xgb_payload(day)], day=day, now=datetime.fromisoformat(now))
            self.assertEqual(result.source, provider.SOURCE)
            self.assertEqual(get.call_args.args[1], {"pool_name": "limit_up", "date": day})
            get.assert_called_once()

    def test_previous_day_uses_exact_cls_pool_after_xgb_timeout_or_empty_result(self):
        reopening = datetime.fromisoformat("2026-10-17T00:40:00+08:00")
        cls = {"code": 200, "data": [self.cls_row()]}
        for history in (provider.ProviderError("XGB timeout"), {"code": 20000, "data": None}):
            with self.subTest(history=history):
                result, get = self.fetch([history, cls], now=reopening)
                self.assertEqual((result.status, result.source, result.records[0]["date"]),
                                 ("ok", provider.CLS_SOURCE, self.day))
                xgb, fallback = get.call_args_list
                self.assertEqual(xgb.args, (provider.POOL_URL, {"pool_name": "limit_up", "date": self.day}))
                self.assertEqual(fallback.args[0], provider.CLS_POOL_URL)
                self.assertEqual(fallback.kwargs["attempts"], 1)

    def test_next_session_or_incomplete_cls_pool_never_fills_missing_history(self):
        reopening = datetime.fromisoformat("2026-10-19T09:32:00+08:00")
        failure = provider.ProviderError("XGB timeout", "xgb.json")
        for invalid in (self.cls_row(time="2026-10-19 09:31:00"), self.cls_row(num_stocks=2)):
            with self.subTest(row=invalid), self.assertRaisesRegex(provider.ProviderError, "XGB timeout.*财联社") as error:
                self.fetch([failure, {"code": 200, "data": [invalid]}], now=reopening)
            self.assertEqual(error.exception.raw_path, "xgb.json")

    def test_before_cutoff_and_confirmed_history_do_not_use_cls_fallback(self):
        for now, allow_cls in (("2026-10-16T15:29:59+08:00", True), ("2026-10-17T00:40:00+08:00", False)):
            with self.subTest(now=now):
                result, get = self.fetch([{"code": 20000, "data": None}], now=datetime.fromisoformat(now),
                                         allow_historical_cls=allow_cls)
                self.assertEqual((result.status, result.records), ("empty", []))
                get.assert_called_once()

    def test_stale_cls_and_empty_history_use_date_verified_live_fallback(self):
        result, get = self.fetch([{"code": 200, "data": [self.cls_row(time="2026-10-15 14:45:00")]},
                                 {"code": 20000, "data": None}, self.xgb_payload()])
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.source, provider.SOURCE)
        self.assertEqual(get.call_args.args[1], {"pool_name": "limit_up"})

    def test_stale_live_fallback_never_becomes_today(self):
        with self.assertRaises(provider.ProviderError):
            self.fetch([{"code": 200, "data": []}, {"code": 20000, "data": None},
                        self.xgb_payload("2026-10-15")])

    def test_unavailable_all_sources_remains_unknown(self):
        result, _ = self.fetch([{"code": 200, "data": []}, {"code": 20000, "data": None},
                                {"code": 20000, "data": None}])
        self.assertEqual(result.status, "empty")
        self.assertEqual(result.records, [])


class EastmoneySealTimesTests(unittest.TestCase):
    day = "2026-12-10"
    row = {"c": "002612", "p": 17590, "fbt": 131021, "lbt": 132224, "lbc": 3}

    def fetch(self, payload):
        response = SimpleNamespace(json=lambda: payload)
        with patch.object(provider, "_get", return_value=response) as request, \
             patch.object(provider, "_save_raw", return_value="source.json") as save:
            result = provider.fetch_eastmoney_seal_times(self.day, provider.RAW_DIR)
        return result, request, save

    def test_returns_only_validated_clock_evidence_and_preserves_raw_response(self):
        pool = [self.row, {"c": "000030", "p": 3700, "fbt": 92500, "lbt": 150000}]
        result, request, save = self.fetch({"rc": 0, "data": {"qdate": 20261210, "tc": 2, "pool": pool}})
        self.assertEqual((result.status, result.source, result.raw_path), ("ok", provider.EASTMONEY_SEAL_SOURCE, "source.json"))
        self.assertEqual(result.records, [
            {"code": "002612", "close": 17.59, "first_time": "13:10:21", "last_time": "13:22:24"},
            {"code": "000030", "close": 3.7, "first_time": "09:25:00", "last_time": "15:00:00"},
        ])
        self.assertEqual(request.call_args.args[0], provider.EASTMONEY_SEAL_URL)
        self.assertEqual(request.call_args.args[1]["date"], "20261210")
        self.assertEqual(save.call_args.args[0], "eastmoney_clocks_2026-12-10")

    def test_rejects_wrong_day_incomplete_pool_nonpositive_price_and_duplicate_codes(self):
        data = {"qdate": 20261210, "tc": 1, "pool": [self.row]}
        for changes in ({"qdate": 20261209}, {"tc": 2}, {"tc": True}, {"pool": [{**self.row, "p": 0}]},
                        {"pool": [{**self.row, "p": True}]}, {"pool": [{**self.row, "c": "sh002612"}]},
                        {"pool": [self.row, self.row], "tc": 2}):
            with self.subTest(changes=changes), self.assertRaises(provider.ProviderError):
                self.fetch({"rc": 0, "data": {**data, **changes}})

    def test_invalid_or_inverted_individual_clocks_do_not_pollute_good_rows(self):
        invalid = [{"fbt": 120000}, {"fbt": 96000}, {"fbt": 132000, "lbt": 131000},
                   {"lbt": 150001}, {"lbt": None}, {"lbt": True}]
        pool = [self.row] + [{**self.row, "c": f"{index:06d}", **changes} for index, changes in enumerate(invalid, 1)]
        result, _, _ = self.fetch({"rc": 0, "data": {"qdate": "20261210", "tc": len(pool), "pool": pool}})
        self.assertEqual([row["code"] for row in result.records], ["002612"])


if __name__ == "__main__":
    unittest.main()

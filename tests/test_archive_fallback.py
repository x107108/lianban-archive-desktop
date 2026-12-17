"""Closing archive recovery must use complete public facts, never a query or a partial pool."""
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import provider


class ArchiveFallbackTests(unittest.TestCase):
    day = "2026-12-16"
    now = datetime.fromisoformat("2026-12-17T16:05:00+08:00")

    def pool(self):
        row = dict(date=self.day, code="000001", name="测试股票", market="深市主板", boards=2,
                   close=11, pct_change=10, turnover=None, first_time=None, last_time=None,
                   open_times=None, source=provider.CLS_SOURCE, tags=["忽略"], note="忽略",
                   blacklisted=True, industry="展示行业")
        return dict(date=self.day, data_status="ok", provisional=False, source=provider.CLS_SOURCE,
                    stats={"total": 1}, available_total=1, board_counts=[{"boards": 2, "count": 1}],
                    rows=[row], suspended_rows=[{"code": "000002"}])

    def test_missing_day_uses_unfiltered_official_website_after_both_direct_sources_fail(self):
        with patch.object(provider, "_get", side_effect=[
            provider.ProviderError("选股宝断线"), provider.ProviderError("财联社返回其他日期"),
            SimpleNamespace(json=self.pool),
        ]) as get, patch.object(provider, "_save_raw") as save:
            result = provider.fetch_day(self.day, now=self.now, allow_archive=True)
        self.assertEqual([call.args[0] for call in get.call_args_list],
                         [provider.POOL_URL, provider.CLS_POOL_URL, provider.ARCHIVE_URL + "date"])
        self.assertEqual(get.call_args.args[1], {"date": self.day, "sector": 0, "exclude_st": 0,
                                              "exclude_star": 0, "exclude_bse": 0, "exclude_gem": 0})
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0]["pct_change"], 10)
        self.assertFalse(set(result.records[0]) & {"tags", "note", "blacklisted", "industry"})
        self.assertIsNone(result.raw_path)
        save.assert_not_called()

    def test_empty_response_retries_older_day_without_asking_for_latest_cls(self):
        with patch.object(provider, "_historical_day", return_value=provider.DayResult(
                self.day, [], "empty", "no rows", None)), patch.object(provider, "_cls_day") as cls, \
                patch.object(provider, "_archive_json", return_value=self.pool()):
            result = provider.fetch_day(self.day, now=self.now, allow_historical_cls=False, allow_archive=True)
        self.assertEqual(result.source, provider.CLS_SOURCE)
        cls.assert_not_called()

    def test_no_online_substitution_before_close_or_for_confirmed_rechecks(self):
        with patch.object(provider, "_direct_day", side_effect=provider.ProviderError("offline")), \
                patch.object(provider, "_archive_day") as online:
            with self.assertRaises(provider.ProviderError):
                provider.fetch_day(self.day, now=self.now)
            with self.assertRaises(provider.ProviderError):
                provider.fetch_day(self.day, now=datetime.fromisoformat(self.day + "T15:29:59+08:00"),
                                   allow_archive=True)
        online.assert_not_called()

    def test_today_can_use_a_confirmed_web_close_after_cutoff(self):
        with patch.object(provider, "_direct_day", side_effect=provider.ProviderError("offline")), \
                patch.object(provider, "_archive_json", return_value=self.pool()):
            result = provider.fetch_day(self.day, now=datetime.fromisoformat(self.day + "T15:30:00+08:00"),
                                        allow_archive=True)
        self.assertEqual(result.records[0]["boards"], 2)

    def test_rejects_wrong_dates_provisional_incomplete_duplicates_and_malformed_records(self):
        invalid = [{"date": "2026-12-17"}, {"provisional": True}, {"data_status": "partial"},
                   {"rows": []}, {"available_total": 2}, {"stats": {"total": 0}},
                   {"board_counts": [{"boards": 1, "count": 1}]}, {"source": "unknown"}]
        for delta in ({"date": "2026-12-17"}, {"boards": 0}, {"code": "x"}, {"close": None},
                      {"source": "unknown"}, {"suspended": True}, {"turnover": "bad"}):
            invalid.append({"rows": [{**self.pool()["rows"][0], **delta}]})
        invalid.append({"rows": self.pool()["rows"] * 2, "available_total": 2, "stats": {"total": 2},
                        "board_counts": [{"boards": 2, "count": 2}]})
        for delta in invalid:
            with self.subTest(delta=delta), patch.object(provider, "_archive_json", return_value={**self.pool(), **delta}):
                with self.assertRaises(provider.ProviderError):
                    provider._archive_day(self.day)

    def test_online_calendar_only_trusts_reported_coverage_and_filters_range(self):
        data = dict(dates=["2026-12-15", self.day, "2026-12-17"], coverage={"status": "complete", "days": 3},
                    range_start="2026-12-15", range_end="2026-12-17", latest_date="2026-12-17")
        with patch.object(provider, "_archive_json", return_value=data):
            self.assertEqual(provider.online_archive_dates(self.day, self.day), ([self.day], True))
            self.assertFalse(provider.online_archive_dates("2026-12-01", self.day)[1])
            data["coverage"]["status"] = "partial"
            self.assertFalse(provider.online_archive_dates(self.day, self.day)[1])
            data["dates"].append(self.day)
            with self.assertRaises(provider.ProviderError):
                provider.online_archive_dates(self.day, self.day)

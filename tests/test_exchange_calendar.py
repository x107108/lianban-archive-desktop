from calendar import monthrange
from contextlib import closing
from datetime import date
import unittest
from unittest.mock import Mock, patch

import database as db
import exchange_calendar as calendar


def month_data(first, holidays=()):
    days = (first.replace(day=i) for i in range(1, monthrange(first.year, first.month)[1] + 1))
    return [{"jyrq": day.isoformat(), "jybz": "0" if day.weekday() >= 5 or day.day in holidays else "1"}
            for day in days]


class ExchangeCalendarTests(unittest.TestCase):
    def setUp(self):
        cache = patch.object(calendar, "_months", {})
        cache.start()
        self.addCleanup(cache.stop)

    def test_months_are_prefetched_across_new_year_and_restored_offline(self):
        # Synthetic next-year schedule, independent of the built-in announcements.
        today = date(2030, 12, 8)
        response = Mock()
        response.json.side_effect = [{"data": month_data(date(2030, 12, 1))},
                                     {"data": month_data(date(2031, 1, 1), (1, 2))}]
        with closing(db.connect(":memory:")) as conn, patch("requests.get", return_value=response) as get:
            db.set_settings(conn, calendar_dates=["2030-12-06"])
            calendar.refresh(conn, today)
            self.assertEqual([c.kwargs["params"]["month"] for c in get.call_args_list], ["2030-12", "2031-01"])
            self.assertEqual(db.get_settings(conn)["calendar_dates"], ["2030-12-06"])
            calendar._months.clear()
            calendar.restore(conn)
            calendar.refresh(conn, today)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(calendar.next_session(date(2030, 12, 31)), date(2031, 1, 3))
            self.assertEqual(calendar.on_or_before(date(2031, 1, 2)), date(2030, 12, 31))
            get.side_effect = [calendar.requests.Timeout(), response]
            response.json.side_effect = [{"data": []}]
            calendar.refresh(conn, today.replace(day=9))
            calendar.restore(conn)
            self.assertEqual(calendar.next_session(date(2030, 12, 31)), date(2031, 1, 3))

    def test_unpublished_month_remains_unknown_until_retry_succeeds(self):
        today = date(2030, 12, 1)
        response = Mock()
        response.json.side_effect = [{"data": month_data(today)}, {"data": []},
                                     {"data": month_data(date(2031, 1, 1), (1,))}]
        with closing(db.connect(":memory:")) as conn, patch("requests.get", return_value=response) as get:
            calendar.refresh(conn, today)
            self.assertIsNone(calendar.next_session(date(2030, 12, 31)))
            calendar.refresh(conn, today)
            self.assertEqual(get.call_count, 3)
            self.assertEqual(calendar.next_session(date(2030, 12, 31)), date(2031, 1, 2))

    def test_rejects_incomplete_dates_and_invalid_flags(self):
        first = date(2032, 2, 1)
        rows = month_data(first)
        for invalid in (rows[:-1], rows[1:] + rows[-1:], [{**rows[0], "jybz": "?"}] + rows[1:],
                        [{**row, "jybz": "0"} for row in rows], [{**row, "jybz": "1"} for row in rows]):
            with patch("requests.get") as get, self.assertRaises(ValueError):
                get.return_value.json.return_value = {"data": invalid}
                calendar._fetch_month(first)

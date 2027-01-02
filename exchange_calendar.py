"""Planned A-share closures. A scheduled session is never proof of a trade."""
from calendar import monthrange
from datetime import date, timedelta
import json
import logging

import requests


MONTH_URL = "https://www.szse.cn/api/report/exchange/onepersistenthour/monthList"
# Weekday closures for offline startup, by month, from the SSE annual notices:
# https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml
# https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20261224_10842072.shtml
ANNOUNCED = {
    2026: {1: (1, 2), 2: (16, 17, 18, 19, 20, 23), 4: (6,), 5: (1, 4, 5),
           6: (19,), 9: (25,), 10: (1, 2, 5, 6, 7)},
    2027: {1: (1,), 2: (5, 8, 9, 10, 11, 12), 4: (5,), 5: (3, 4, 5),
           6: (9,), 9: (15,), 10: (1, 4, 5, 6, 7)},
}
_months = {}


def restore(conn):
    global _months
    row = conn.execute("SELECT value FROM settings WHERE key='exchange_schedule'").fetchone()
    _months = json.loads(row[0]) if row else {}


def _fetch_month(first: date) -> list[int] | None:
    month = first.isoformat()[:7]
    response = requests.get(MONTH_URL, params={"month": month}, timeout=5)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("data") if isinstance(payload, dict) else None
    if rows == []:  # Next year's schedule may not have been published yet.
        return None
    count = monthrange(first.year, first.month)[1]
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("交易日历月份不完整")
    closed = []
    for number, row in enumerate(rows, 1):
        day = first.replace(day=number)
        if (not isinstance(row, dict) or row.get("jyrq") != day.isoformat() or row.get("jybz") not in ("0", "1")
                or (day.weekday() >= 5 and row["jybz"] == "1")):
            raise ValueError("交易日历日期或开市标记无效")
        if row["jybz"] == "0":
            closed.append(number)
    if len(closed) == count:
        raise ValueError("交易日历缺少开市日")
    return closed


def refresh(conn, today: date):
    """Refresh this and next month in the background, retaining the last valid schedule."""
    import database as db

    first = today.replace(day=1)
    for start in (first, (first + timedelta(days=31)).replace(day=1)):
        key = start.isoformat()[:7]
        if _months.get(key, {}).get("checked") == today.isoformat():
            continue
        try:
            closed = _fetch_month(start)
        except (requests.RequestException, ValueError) as exc:
            logging.warning("深交所 %s 交易日历暂不可用：%s", key, exc)
            continue
        if closed is not None:
            entry = {"checked": today.isoformat(), "closed": closed}
            db.set_settings(conn, exchange_schedule={**_months, key: entry})
            _months[key] = entry


def is_closed(day: date) -> bool:
    if day.weekday() >= 5:
        return True
    month = _months.get(day.isoformat()[:7])
    if month:
        return day.day in month["closed"]
    return day.day in ANNOUNCED.get(day.year, {}).get(day.month, ())


def on_or_before(day: date) -> date:
    while is_closed(day):
        day -= timedelta(days=1)
    return day


def next_session(day: date) -> date | None:
    day += timedelta(days=1)
    while is_closed(day):
        day += timedelta(days=1)
    if day.year in ANNOUNCED or day.isoformat()[:7] in _months:
        return day
    return None

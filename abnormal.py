"""Local abnormal-movement page. Exchange disclosures and estimates have independent sources."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from functools import lru_cache
from time import time

import abnormal_daily
import abnormal_events
import abnormal_feed
import abnormal_quotes
import database as db
import live_pool


def _bucket(interval):
    return int(time()) // interval * interval


@lru_cache(maxsize=128)
def _candidates(day, bucket):
    return abnormal_feed.fetch_candidates(day)


def _day_context(path, selected):
    with closing(db.connect(path)) as conn:
        recent = [row[0] for row in conn.execute(
            "SELECT date FROM days WHERE status='ok' AND date<=? ORDER BY date DESC LIMIT 5",
            (selected or db.now_iso()[:10],))]
        live_days = live_pool.metadata(conn)["dates"]
        latest = max([*recent, *live_days], default=None)
        day = selected or latest
        if day is None:
            raise ValueError("档案还没有可查询的交易日")
        if day not in recent and day not in live_days:
            raise ValueError("请选择有档案或盘中快照的交易日")
        dates = sorted({day, *recent, *(item for item in live_days if item <= day)}, reverse=True)[:5]
        prior = dates[1] if len(dates) > 1 else None
        stock_pool = []
        for session in (day, prior):
            if not session:
                continue
            snapshot = live_pool.snapshot(conn, session)
            records = snapshot["records"] if snapshot else conn.execute(
                "SELECT code,name,boards FROM events WHERE date=? AND boards>=2 ORDER BY boards DESC, code",
                (session,))
            stock_pool.extend((row["code"], row["name"]) for row in records if row["boards"] >= 2)
    return day, dates, stock_pool


def overview(path, selected=None, *, refresh=False):
    day, dates, stock_pool = _day_context(path, selected)
    candidate_dates = dates[:2]
    today = db.now_iso()[:10]
    interval = lambda session: 1 if refresh else 60 if session == today else 3600
    with ThreadPoolExecutor(max_workers=2) as pool:
        feeds = [pool.submit(_candidates, session, _bucket(interval(session))) for session in candidate_dates]
        with closing(db.connect(path)) as conn:
            saved = abnormal_daily.snapshots(conn, dates, today, query_date=day)

    watch = saved["monitor"]
    active_watch = {row["code"]: row for row in watch["rows"] if row["start"] <= day <= row["end"]}
    candidates = {}

    def add(code, name, source):
        if abnormal_quotes.can_measure(code) and code not in candidates:
            monitor = active_watch.get(code)
            candidates[code] = {"code": code, "name": name, "source": source,
                                "monitored": monitor is not None,
                                "monitor_period": {"start": monitor["start"], "end": monitor["end"]} if monitor else None}

    failed_feeds = []
    for session, feed in zip(candidate_dates, feeds):
        try:
            rows = feed.result()
        except (OSError, ValueError):
            failed_feeds.append(session)
            continue
        for row in rows:
            add(row["code"], row["name"], f"异动追踪 · {session[5:]}")
    for row in active_watch.values():
        add(row["code"], row["name"], "重点监控")
    for row in saved["confirmed"]:
        add(row["code"], row["name"], "已披露")
    for code, name in stock_pool:
        add(code, name, "连板档案")

    return {
        "date": day, **saved,
        "candidates": list(candidates.values()), "candidate_unavailable": failed_feeds,
    }


@lru_cache(maxsize=864)
def _severe_dates(code, start, day, bucket):
    return abnormal_events.severe_dates(code, start, day)


@lru_cache(maxsize=128)
def _benchmark(symbol, day, bucket):
    return abnormal_quotes.fetch_series(symbol, day)


@lru_cache(maxsize=864)
def _measure(code, day, resets, bucket):
    symbol, _ = abnormal_quotes.benchmark_for(code)
    return abnormal_quotes.fetch_metrics(code, day, reset_after=dict(resets),
                                         benchmark_cache={(symbol, day): _benchmark(symbol, day, bucket)})


def measure(day, codes, *, refresh=False):
    start = (date.fromisoformat(day) - timedelta(days=75)).isoformat()
    bucket = _bucket(1 if refresh else 60 if day == db.now_iso()[:10] else 3600)

    def measure_stock(code):
        if not abnormal_quotes.can_measure(code):
            return {"code": code, "error": "暂支持沪深主板、创业板和科创板的股票测算"}
        try:
            resets = _severe_dates(code, start, day, bucket)
            reset_checked = True
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            resets = {}
            reset_checked = False
        try:
            result = _measure(code, day, tuple(sorted(resets.items())), bucket)
        except (OSError, ValueError) as error:
            return {"code": code, "error": str(error) if isinstance(error, ValueError) else "行情来源暂不可用"}
        return {**result, "code": code, "official_reset_checked": reset_checked}

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(measure_stock, codes))
    return {"date": day, "rows": rows}

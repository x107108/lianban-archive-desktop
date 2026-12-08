"""Dated 09:25 executed opening matches for the morning leader ranking."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import json
import logging
import sqlite3
from threading import Lock
from time import monotonic

import database as db
import intraday
from closing_speed import a_share_symbol


SOURCE = "通达信历史 09:25 正式撮合"
LIVE_SOURCE = "通达信当日 09:25 正式撮合（当日日线开盘价核验）"
_retry_after = {}
_lock = Lock()


def _matched_prices(conn, day):
    prices = {}
    for code, encoded in conn.execute(
        "SELECT code,points_json FROM auctions WHERE date=? AND status='match_only'", (day,)
    ):
        for point in json.loads(encoded):
            if point.get("time") == "09:25":
                try:
                    price = intraday.number(point.get("price"), positive=True)
                    intraday.number(point.get("volume"), positive=True)
                except (TypeError, ValueError):
                    continue
                prices[code] = price
                break
    return prices


def cached_prices(archive_path, day):
    """Read only confirmed matches for this day. Missing evidence has no entry."""
    path = intraday.store_path(archive_path)
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='auctions'").fetchone():
            return {}
        return _matched_prices(conn, day)


def _live_match(client, symbol, day):
    tick = client.trades.opening_match_today(symbol)
    if not tick or not tick.is_opening_match or tick.time_label != "09:25":
        return None
    # The live tick carries a clock but no session date. Confirm its symbol,
    # date and opening price against the latest unadjusted bar before saving it.
    series = client.bars.get(symbol, period="day", count=1, adjust="none")
    bar = series.bars[-1] if series.bars else None
    if series.full_code == symbol and bar and bar.time.date().isoformat() == day and bar.open_price_milli == tick.price_milli:
        return tick
    return None


def _fetch(day, symbols):
    from eltdx import TdxClient
    from eltdx.exceptions import EltdxError

    today = day == datetime.now(db.TZ).date().isoformat()
    source_errors = (EltdxError, OSError, ValueError, RuntimeError)
    try:
        with TdxClient(timeout=4, pool_size=3) as client:
            def opening(symbol):
                if today:
                    try:
                        tick = _live_match(client, symbol, day)
                    except source_errors:
                        tick = None
                    if tick is not None:
                        return tick, LIVE_SOURCE
                try:
                    return client.trades.opening_match_history(symbol, day), SOURCE
                except source_errors:
                    return None, SOURCE

            with ThreadPoolExecutor(max_workers=3) as workers:
                return dict(zip(symbols, workers.map(opening, symbols)))
    except (EltdxError, OSError) as exc:
        logging.warning("%s 早盘换手板 %s：通达信连接失败，%d 只竞价待重试：%s", db.now_iso(), day, len(symbols), exc)
        return {}


def collect(archive_path, day, codes):
    """Fetch missing matches and return the number of newly archived prices."""
    intraday.validate_day(day)
    path = intraday.store_path(archive_path)
    known = cached_prices(archive_path, day)
    now = monotonic()
    with _lock:
        for key in [key for key, due in _retry_after.items() if due <= now]:
            del _retry_after[key]
        symbols = {}
        for code in codes:
            key = (path, day, code)
            if code not in known and key not in _retry_after and (symbol := a_share_symbol(code)):
                symbols[symbol] = code
                # Coalesce concurrent requests and briefly defer misses without archiving them.
                _retry_after[key] = now + 300
    if not symbols:
        return 0

    try:
        ticks = _fetch(day, symbols)
    except ImportError as exc:
        logging.warning("%s 早盘换手板 %s：未能加载通达信采集组件：%s", db.now_iso(), day, exc)
        return 0
    expected_time = datetime.fromisoformat(day + "T09:25:00")
    rows = []
    for symbol, (tick, source) in ticks.items():
        if tick is None or not tick.is_opening_match:
            continue
        if (source == SOURCE or tick.trade_datetime is not None) and tick.trade_datetime != expected_time:
            continue
        try:
            price = intraday.number(tick.price, positive=True)
            volume = int(intraday.number(tick.volume, positive=True)) * 100  # lots to shares
        except (TypeError, ValueError):
            continue
        points = [{"time": "09:25", "price": price, "volume": volume, "amount": round(price * volume, 2)}]
        rows.append((day, symbols[symbol], "match_only", json.dumps(points), "09:25 开盘集合竞价实际成交价量。", source, db.now_iso(), ""))
    if not rows:
        return 0

    with closing(intraday.connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        known = _matched_prices(conn, day)
        pending = [row for row in rows if row[1] not in known]
        conn.executemany("INSERT OR REPLACE INTO auctions VALUES (?,?,?,?,?,?,?,?)", pending)
        return len(pending)

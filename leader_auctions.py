"""Dated 09:25 executed opening matches for the morning leader ranking."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import json
import logging
import sqlite3
from threading import Lock
from time import monotonic

import requests

import database as db
import intraday
import intraday_sources
import provider
from closing_speed import a_share_symbol


SOURCE = "通达信历史 09:25 正式撮合"
LIVE_SOURCE = "通达信当日 09:25 正式撮合（当日日线开盘价核验）"
PUBLIC_SOURCE = "新浪财经 09:25 撮合记录（腾讯不复权日线核验）"
TENCENT_SOURCE = "腾讯财经 09:25 分笔撮合（同日不复权开盘价核验）"
MATCH_NOTE = "09:25 开盘集合竞价实际成交价量。"
_retry_after = {}
_IN_PROGRESS = float("inf")
_lock = Lock()


def matched_prices_between(conn, start, end):
    prices = {}
    for day, code, encoded in conn.execute(
        "SELECT date,code,points_json FROM auctions WHERE date BETWEEN ? AND ? AND status='match_only'", (start, end)
    ):
        for point in json.loads(encoded):
            if point.get("time") == "09:25":
                try:
                    price = intraday.number(point.get("price"), positive=True)
                    intraday.number(point.get("volume"), positive=True)
                except (TypeError, ValueError):
                    continue
                prices.setdefault(day, {})[code] = price
                break
    return prices


def _matched_prices(conn, day):
    return matched_prices_between(conn, day, day).get(day, {})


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


def _public_match(day, symbol, raw_dir):
    # Sina's dated trade response has a clock but no row date. Confirm the
    # opening price against the exact-date bar for both public trade sources.
    response = provider._get(provider.CALENDAR_URL, {"param": f"{symbol},day,{day},{day},1,"},
                             attempts=1, referer="https://gu.qq.com/")
    payload = response.json()
    bars = payload.get("data", {}).get(symbol, {}).get("day", []) if payload.get("code") == 0 else []
    if len(bars) != 1 or len(bars[0]) < 2 or bars[0][0] != day:
        return None
    opening = intraday.number(bars[0][1], positive=True)
    sources = (
        (PUBLIC_SOURCE, intraday_sources.fetch_auction, ([],)),
        (TENCENT_SOURCE, intraday_sources.fetch_tencent_auction, ()),
    )
    for source, fetch, extra in sources:
        try:
            points, raw_path = fetch(day, symbol, raw_dir, *extra)
        except (requests.RequestException, OSError, TypeError, ValueError, KeyError):
            continue
        if points and opening == points[0]["price"]:
            return points, raw_path, source
    return None


def _public_matches(path, day, symbols):
    def fetch(symbol):
        try:
            match = _public_match(day, symbol, path.parent / "intraday_raw")
        except (requests.RequestException, provider.ProviderError, OSError, TypeError, ValueError, AttributeError, KeyError):
            return None
        if match:
            points, raw_path, source = match
            return (day, symbols[symbol], "match_only", json.dumps(points), MATCH_NOTE, source, db.now_iso(), raw_path)
        return None

    with ThreadPoolExecutor(max_workers=3) as workers:
        return [row for row in workers.map(fetch, symbols) if row is not None]


def collect(archive_path, day, codes, *, retry=False):
    """Fetch missing matches. An explicit retry skips the cooldown, not an active request."""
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
            retry_at = _retry_after.get(key, 0)
            if (code not in known and retry_at != _IN_PROGRESS and (retry or retry_at <= now)
                    and (symbol := a_share_symbol(code))):
                symbols[symbol] = code
                _retry_after[key] = _IN_PROGRESS
    if not symbols:
        return 0

    try:
        return _collect_matches(path, day, symbols)
    finally:
        with _lock:
            retry_at = monotonic() + 300
            for code in symbols.values():
                _retry_after[path, day, code] = retry_at


def _collect_matches(path, day, symbols):
    try:
        ticks = _fetch(day, symbols)
    except ImportError:
        ticks = {}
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
        rows.append((day, symbols[symbol], "match_only", json.dumps(points), MATCH_NOTE, source, db.now_iso(), ""))
    matched = {row[1] for row in rows}
    missing = {symbol: code for symbol, code in symbols.items() if code not in matched}
    if missing:
        rows.extend(_public_matches(path, day, missing))
    if not rows:
        return 0

    with closing(intraday.connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        known = _matched_prices(conn, day)
        pending = [row for row in rows if row[1] not in known]
        conn.executemany("INSERT OR REPLACE INTO auctions VALUES (?,?,?,?,?,?,?,?)", pending)
        return len(pending)

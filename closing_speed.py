"""Dated, disk-cached A-share closing one-minute leaders."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import islice, product
import json
import sqlite3
from threading import Lock, Thread

import requests

import database as db
import intraday
import public_market
from public_market import a_share_symbol

SOURCE = "东方财富日度目录 · 通达信、腾讯财经分时及已核验分时档案"
SCOPE = "all_a_shares"
SCHEDULE_FIELDS = ("scope", "status", "catalog_as_of", "fetched_at", "attempts")


def _fill_from_minutes(archive_path, day, stocks):
    """Reuse complete same-day sessions only for missing members of this day's directory."""
    missing = [code for code, row in stocks.items() if "start_price" not in row]
    if not missing:
        return
    path = intraday.store_path(archive_path)
    # Keep the daily caches' connection lifecycle so an empty WAL does not invalidate ETags.
    with closing(sqlite3.connect(path)) as conn:
        for code, source, stamp, tail in conn.execute(
            "SELECT code,source,fetched_at,json_extract(points_json,'$[#-2]','$[#-1]') FROM sessions "
            "WHERE date=? AND status='ok' AND fetched_at>=? AND code IN (SELECT value FROM json_each(?))",
            (day, f"{day}T{intraday.CLOSE_RECHECK}", json.dumps(missing)),
        ):
            start, close = json.loads(tail)
            if start and start["time"] == "14:59" and close["time"] == "15:00":
                reference = stocks[code].get("reference_close")
                if reference and round(close["price"] * 100) != round(reference * 100):
                    continue
                stocks[code].update(start_price=start["price"], close=close["price"], source=source, minute_checked_at=stamp)
                stocks[code].pop("error", None)


def _snapshot(day, payload):
    snapshot = json.loads(payload)
    # Legacy snapshots can contain a pre-close 15:00 placeholder even on an
    # otherwise complete day. Reuse only independently verified historical
    # quotes or a minute series read after the closing feed has settled.
    for stock in snapshot.get("stocks", {}).values():
        if (stock.get("source") and stock["source"] != SOURCE and "start_price" in stock
                and stock.get("minute_checked_at", "") < f"{day}T{intraday.CLOSE_RECHECK}"):
            for key in ("start_price", "close", "source", "minute_checked_at"):
                stock.pop(key, None)
            if snapshot["status"] == "ok":
                snapshot["status"] = "partial"
    return snapshot


def cached(archive_path, day, *, include_minutes=False):
    path = intraday.store_path(archive_path)
    if not path.is_file():
        return None
    # Use the same connection lifecycle as the other daily caches to retain ETags.
    with closing(sqlite3.connect(path)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='closing_speed_days'").fetchone():
            return None
        row = conn.execute("SELECT payload FROM closing_speed_days WHERE date=?", (day,)).fetchone()
    if not row:
        return None
    snapshot = _snapshot(day, row[0])
    if include_minutes and snapshot["status"] != "ok" and snapshot.get("stocks"):
        stocks = snapshot["stocks"]
        _fill_from_minutes(archive_path, day, stocks)
        if snapshot["status"] == "partial" and not snapshot.get("scope_pending") and all(
                "start_price" in stock for stock in stocks.values()):
            snapshot["status"] = "ok"
    return snapshot


def save(archive_path, day, payload):
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS closing_speed_days (date TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        conn.execute("INSERT INTO closing_speed_days VALUES (?,?) ON CONFLICT(date) DO UPDATE SET payload=excluded.payload",
                     (day, json.dumps(payload, ensure_ascii=False, allow_nan=False)))


def stock_members(snapshot):
    return [row for row in snapshot.get("stocks", {}).values()
            if (symbol := a_share_symbol(row["code"])) and row.get("symbol", symbol) == symbol]


def matches_filters(row, exclude_st, exclude_gem, exclude_star, exclude_bse):
    market = db.market_for(row["code"])
    return ((not exclude_st or not db.is_st_name(row["name"]))
            and (not exclude_gem or market != "创业板")
            and (not exclude_star or market != "科创板")
            and (not exclude_bse or market != "北交所"))


def rank(day, ready):
    ranked = []
    for row in ready:
        close = row["close"]
        rate = (Decimal(str(close)) / Decimal(str(row["start_price"])) - 1) * 100
        if rate > 0:
            ranked.append({"code": row["code"], "name": row["name"], "date": day, "close": close,
                           "market": db.market_for(row["code"]), "closing_speed_pct": float(rate)})
    ranked.sort(key=lambda row: (-row["closing_speed_pct"], row["code"]))
    return ranked


def market_value_rows(archive_path, day):
    """Return the possible displayed leaders across the existing exclusion filters."""
    snapshot = cached(archive_path, day, include_minutes=True) or {}
    ranked = rank(day, (row for row in stock_members(snapshot) if "start_price" in row))
    candidates = {}
    for filters in product((False, True), repeat=4):
        leaders = (row for row in ranked if matches_filters(row, *filters))
        for row in islice(leaders, 3):
            candidates[row["code"]] = {"code": row["code"], "close": row["close"]}
    return list(candidates.values())


def view(conn, archive_path, day, *, exclude_st=False, exclude_gem=False, exclude_star=False, exclude_bse=False):
    now = datetime.now(db.TZ)
    waiting = day == now.date().isoformat() and now.hour * 60 + now.minute < 900
    snapshot = {} if waiting else cached(archive_path, day, include_minutes=True) or {}
    status = "waiting" if waiting else snapshot.get("status", "missing")
    legacy = bool(snapshot) and snapshot.get("scope") != SCOPE
    if legacy:
        status = "partial"
    members = [row for row in stock_members(snapshot) if matches_filters(row, exclude_st, exclude_gem, exclude_star, exclude_bse)]
    ready = [row for row in members if "start_price" in row]
    rows = rank(day, ready)[:3]
    if rows:
        codes = [row["code"] for row in rows]
        placeholders = ",".join("?" for _ in codes)
        daily = {row["code"]: dict(row) for row in conn.execute(
            "SELECT * FROM events WHERE date=? AND code IN (" + placeholders + ")", [day, *codes])}
        archived = {row[0] for row in conn.execute("SELECT code FROM stocks WHERE code IN (" + placeholders + ")", codes)}
        blacklisted = {row[0] for row in conn.execute("SELECT code FROM stock_blacklist WHERE code IN (" + placeholders + ")", codes)}
        for row in rows:
            code = row["code"]
            row.update(daily.get(code, {}), name=row["name"], close=row["close"], archived=code in archived, blacklisted=code in blacklisted)
            row["initials"] = db.stock_initials(row["name"])
        db.enrich_industries(conn, rows, as_of=day)
    sources = dict.fromkeys(row.get("source", SOURCE) for row in ready)
    return {"rows": rows, "status": status, "covered": len(ready), "total": len(members),
            "missing": len(members) - len(ready), "source": "、".join(sources) or SOURCE, "error": snapshot.get("error", ""),
            "scope_pending": legacy or snapshot.get("scope_pending", False),
            "needs_collection": status == "collecting" or (legacy or status == "missing") and day in intraday.trading_dates(conn, include_live=True)}


def collect(archive_path, day):
    """Fetch only missing endpoints; successful observations survive retries."""
    previous = cached(archive_path, day)
    same_scope = previous and previous.get("scope") == SCOPE
    if same_scope and previous["status"] == "ok":
        return previous
    stocks = {code: {**row, "symbol": symbol} for code, row in (previous or {}).get("stocks", {}).items()
              if (symbol := a_share_symbol(code)) and row.get("symbol", symbol) == symbol}
    attempts = previous.get("attempts", 1) + 1 if same_scope else 1
    catalog_as_of = previous.get("catalog_as_of") if same_scope else None
    payload = {"status": "collecting", "stocks": stocks, "fetched_at": db.now_iso(), "attempts": attempts,
               "scope": SCOPE, "catalog_as_of": catalog_as_of, "scope_pending": not same_scope or previous.get("scope_pending", False)}
    save(archive_path, day, payload)
    try:
        if catalog_as_of != day:
            members = public_market.stock_directory(day)
            stocks = {code: {**stocks.get(code, {}), **row} for code, row in members.items()}
            payload.update(stocks=stocks, scope_pending=False, catalog_as_of=day)
        _fill_from_minutes(archive_path, day, stocks)
        save(archive_path, day, payload)

        def fetch(row):
            result = {key: value for key, value in row.items() if key != "error"}
            try:
                prices = public_market.close_prices(row["symbol"], day)
                if row.get("reference_close") and round(prices["close"] * 100) != round(row["reference_close"] * 100):
                    raise ValueError("尾盘分时与同日收盘价不符")
                result.update(prices)
            except public_market.RateLimited:
                raise
            except (requests.RequestException, OSError, ValueError) as exc:
                result["error"] = str(exc)[:160]
            return result

        with closing(db.connect(archive_path)) as conn:
            for code in intraday.halted_codes(conn, day):
                if code in stocks and "start_price" not in stocks[code]:
                    del stocks[code]
        pending = [row for row in stocks.values() if "start_price" not in row]
        payload["outside_source_window"] = False
        if pending:
            compact_day = day.replace("-", "")
            available = {compact_day} if public_market.historical_minutes_available(day) else public_market.minute_dates()
            if compact_day in available:
                with ThreadPoolExecutor(max_workers=3) as workers:
                    for start in range(0, len(pending), 100):
                        for row in workers.map(fetch, pending[start:start + 100]):
                            stocks[row["code"]] = row
                        save(archive_path, day, payload)
            elif not available or compact_day > max(available):
                raise ValueError("来源尚未返回所选日收盘分时")
            else:
                payload["outside_source_window"] = True
                payload["error"] = "超出公开分时回看范围，当前使用已核验分时档案。"
        payload["status"] = "partial" if any("start_price" not in row for row in stocks.values()) else "ok"
        with closing(db.connect(archive_path)) as conn, conn:
            conn.executemany("INSERT OR IGNORE INTO stocks VALUES (?,?,?,?)",
                             [(r["code"], r["name"], db.market_for(r["code"]), day) for r in stocks.values()])
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError) as exc:
        payload.update(status="error", error=str(exc)[:160])
    payload["fetched_at"] = db.now_iso()
    save(archive_path, day, payload)
    return payload


class Collector:
    """One background scan at a time, independent of a visitor's request lifetime."""
    def __init__(self, archive_path):
        self.archive_path = archive_path
        self.lock = Lock()
        self.thread = None
        self.day = None
        self.schedule_from = None
        self.scheduled_snapshots = None
        self.last_update = None

    def wait(self):
        if self.thread:
            self.thread.join()

    def check_scheduled(self):
        """Called by the server minute clock, including its first tick after startup."""
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            now = datetime.now(db.TZ)
            cutoff = (now.date() if now.hour >= 15 else now.date() - timedelta(days=1)).isoformat()
            with closing(db.connect(self.archive_path)) as conn:
                dates = [day for day in intraday.trading_dates(conn, include_live=True) if day <= cutoff]
                if not dates:
                    return
                if self.schedule_from is None:
                    stored = conn.execute("SELECT value FROM settings WHERE key='closing_speed_schedule_from'").fetchone()
                    self.schedule_from = json.loads(stored[0]) if stored else dates[min(1, len(dates) - 1)]
                    if not stored:
                        db.set_settings(conn, closing_speed_schedule_from=self.schedule_from)
            if self.scheduled_snapshots is None:
                self.scheduled_snapshots = {}
                path = intraday.store_path(self.archive_path)
                if path.is_file():
                    with closing(sqlite3.connect(path)) as conn:
                        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='closing_speed_days'").fetchone():
                            for day, payload in conn.execute("SELECT date,payload FROM closing_speed_days"):
                                snapshot = _snapshot(day, payload)
                                self.scheduled_snapshots[day] = {field: snapshot.get(field) for field in SCHEDULE_FIELDS}
            latest = dates[0]
            if latest not in self.scheduled_snapshots:
                self._launch(latest)
                return
            pending = []
            for day in set(dates).union(day for day in self.scheduled_snapshots if day <= cutoff):
                snapshot = self.scheduled_snapshots.get(day, {})
                fetched_at = snapshot.get("fetched_at") or ""
                same_day_scan = snapshot.get("catalog_as_of") == day or fetched_at[:10] == day
                if day < self.schedule_from and not same_day_scan:
                    continue
                status = snapshot.get("status") if snapshot.get("scope") == SCOPE else None
                if status == "ok":
                    continue
                due = datetime.fromisoformat(day).replace(tzinfo=db.TZ)
                if status in ("partial", "error") and fetched_at:
                    delay = (5, 15, 60)[min(snapshot.get("attempts") or 1, 3) - 1]
                    due = datetime.fromisoformat(fetched_at) + timedelta(minutes=delay)
                if due <= now:
                    pending.append((due, day))
            if pending:
                self._launch(latest if any(day == latest for _, day in pending) else min(pending)[1])

    def _launch(self, day):
        # Both the minute clock and the HTTP route hold the same lock here.
        def run():
            collect(self.archive_path, day)
            if self.scheduled_snapshots is not None and (snapshot := cached(self.archive_path, day)):
                self.scheduled_snapshots[day] = {field: snapshot.get(field) for field in SCHEDULE_FIELDS}
            self.last_update = {"date": day, "fetched_at": db.now_iso()}

        self.day = day
        self.thread = Thread(target=run, name="closing-speed-scan", daemon=True)
        self.thread.start()

    def start(self, day, *, retry=False):
        intraday.validate_day(day)
        with closing(db.connect(self.archive_path)) as conn:
            if day not in intraday.trading_dates(conn, include_live=True):
                raise ValueError("请选择已确认的交易日")
        now = datetime.now(db.TZ)
        if day == now.date().isoformat() and now.hour * 60 + now.minute < 900:
            raise ValueError("当日尚未收盘")
        with self.lock:
            if self.thread and self.thread.is_alive():
                if self.day != day:
                    raise ValueError(f"正在采集 {self.day} 的 A 股分时，请稍后再试")
                return {"date": day, "status": "collecting"}
            snapshot = cached(self.archive_path, day)
            if snapshot and snapshot.get("scope") == SCOPE and (snapshot["status"] == "ok" or not retry and snapshot["status"] != "collecting"):
                return {"date": day, "status": snapshot["status"]}
            self._launch(day)
            return {"date": day, "status": "collecting"}

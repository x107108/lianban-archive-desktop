"""Dated, disk-cached A-share closing one-minute leaders."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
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

def cached(archive_path, day):
    path = intraday.store_path(archive_path)
    if not path.is_file():
        return None
    # Use the same connection lifecycle as the other daily caches to retain ETags.
    with closing(sqlite3.connect(path)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='closing_speed_days'").fetchone():
            return None
        row = conn.execute("SELECT payload FROM closing_speed_days WHERE date=?", (day,)).fetchone()
    return json.loads(row[0]) if row else None


def save(archive_path, day, payload):
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS closing_speed_days (date TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        conn.execute("INSERT INTO closing_speed_days VALUES (?,?) ON CONFLICT(date) DO UPDATE SET payload=excluded.payload",
                     (day, json.dumps(payload, ensure_ascii=False, allow_nan=False)))


def cached_minute_prices(archive_path, day):
    sessions, _ = intraday._cached(archive_path, day=day, detail=True)
    cached_points = {}
    for (_, code), session in sessions.items():
        if session["status"] != "ok":
            continue
        prices = {point["time"]: point["price"] for point in json.loads(session["points_json"])
                  if point["time"] in ("14:59", "15:00")}
        if len(prices) == 2:
            cached_points[code] = {"start_price": prices["14:59"], "close": prices["15:00"]}
    return cached_points


def view(conn, archive_path, day, *, exclude_st=False, exclude_gem=False, exclude_star=False, exclude_bse=False):
    now = datetime.now(db.TZ)
    waiting = day == now.date().isoformat() and now.hour * 60 + now.minute < 900
    snapshot = {} if waiting else cached(archive_path, day) or {}
    status = "waiting" if waiting else snapshot.get("status", "missing")
    legacy = bool(snapshot) and snapshot.get("scope") != SCOPE
    if legacy:
        status = "partial"
    members = [row for row in snapshot.get("stocks", {}).values()
               if (symbol := a_share_symbol(row["code"])) and row.get("symbol", symbol) == symbol
               and (not exclude_st or not db.is_st_name(row["name"]))
               and (not exclude_gem or db.market_for(row["code"]) != "创业板")
               and (not exclude_star or db.market_for(row["code"]) != "科创板")
               and (not exclude_bse or not symbol.startswith("bj"))]
    ready = [row for row in members if "start_price" in row]
    ranked = []
    for row in ready:
        close = row["close"]
        rate = (Decimal(str(close)) / Decimal(str(row["start_price"])) - 1) * 100
        if rate > 0:
            ranked.append({"code": row["code"], "name": row["name"], "date": day, "close": close,
                           "market": db.market_for(row["code"]), "closing_speed_pct": float(rate)})
    ranked.sort(key=lambda row: (-row["closing_speed_pct"], row["code"]))
    rows = ranked[:3]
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
    return {"rows": rows, "status": status, "covered": len(ready), "total": len(members),
            "missing": len(members) - len(ready), "source": SOURCE, "error": snapshot.get("error", ""),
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
        for code, prices in cached_minute_prices(archive_path, day).items():
            if code in stocks and "start_price" not in stocks[code]:
                stocks[code].update(prices)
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
        self.settled_day = None
        self.last_update = None

    def wait(self):
        if self.thread:
            self.thread.join()

    def check_scheduled(self):
        """Called by the server minute clock, including its first tick after startup."""
        now = datetime.now(db.TZ)
        cutoff = (now.date() if now.hour >= 15 else now.date() - timedelta(days=1)).isoformat()
        if self.settled_day == cutoff:
            return
        with closing(db.connect(self.archive_path)) as conn:
            dates = intraday.trading_dates(conn, include_live=True)
        day = next((date for date in dates if date <= cutoff), None)
        if not day or day == self.settled_day:
            return
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            snapshot = cached(self.archive_path, day)
            if snapshot and snapshot.get("scope") == SCOPE:
                status = snapshot["status"]
                attempts = snapshot.get("attempts", 1)
                if status == "ok" or (status == "partial" and attempts >= 3 and
                                      any("start_price" in row for row in snapshot["stocks"].values())):
                    self.settled_day = day
                    return
                if status in ("partial", "error") and snapshot.get("fetched_at"):
                    delay = (5, 15, 60)[min(attempts, 3) - 1]
                    if now < datetime.fromisoformat(snapshot["fetched_at"]) + timedelta(minutes=delay):
                        return
            self._launch(day)

    def _launch(self, day):
        # Both the minute clock and the HTTP route hold the same lock here.
        def run():
            collect(self.archive_path, day)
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

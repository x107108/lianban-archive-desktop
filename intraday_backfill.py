"""Collect minutes for the live pool and fill gaps in recent closing pools."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, time, timedelta
import json
import logging
import sqlite3
from threading import Event, Thread

import closing_speed
import database as db
import intraday
import intraday_sources
import limit_down
import limit_broken
import live_pool

RETRY_INTERVAL = intraday_sources.RETRY_INTERVAL
PENDING_DATES_KEY = "minute_backfill_pending_dates"
SCHEDULE_FROM_KEY = "minute_backfill_schedule_from"


def _setting(conn, key, default):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def candidate_dates(conn, *, now=None):
    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    today = current.date()
    latest = today if current.time() >= time(15) else today - timedelta(days=1)
    window = ((today - timedelta(days=14)).isoformat(), latest.isoformat())
    start = _setting(conn, SCHEDULE_FROM_KEY, None)
    dates = set(_setting(conn, PENDING_DATES_KEY, []))
    for query in ("SELECT date FROM days WHERE status='ok' AND date BETWEEN ? AND ?",
                  "SELECT p.date FROM live_pools p WHERE p.date BETWEEN ? AND ? "
                  "AND NOT EXISTS (SELECT 1 FROM days d WHERE d.date=p.date AND d.status='ok')"):
        dates.update(row[0] for row in conn.execute(query + " ORDER BY 1 DESC LIMIT 5", window))
        if start:
            dates.update(row[0] for row in conn.execute(query, (start, latest.isoformat())))
    return sorted(dates, reverse=True)


def refresh(path, *, live=False, now=None, stop=None):
    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    if (stop and stop.is_set()) or (live and not live_pool.polling_time(current)):
        return
    with closing(sqlite3.connect(path, timeout=30)) as archive:
        archive.row_factory = sqlite3.Row
        if live:
            day = current.date().isoformat()
            snapshot = live_pool.snapshot(archive, day)
            if not snapshot:
                return
            dates = [day]
            stocks = [(day, row["code"], row["name"]) for row in snapshot["records"]]
        else:
            dates = candidate_dates(archive, now=current)
            if not dates:
                return
            pending = set(_setting(archive, PENDING_DATES_KEY, []))
            schedule_from = _setting(archive, SCHEDULE_FROM_KEY, None)
            markers = ",".join("?" for _ in dates)
            confirmed = {row[0] for row in archive.execute(
                f"SELECT date FROM days WHERE status='ok' AND date IN ({markers})", dates)}
            unresolved = set(dates) - confirmed
            stocks = archive.execute(
                f"SELECT e.date,e.code,e.name FROM events e JOIN days d ON e.date=d.date "
                f"WHERE d.status='ok' AND e.date IN ({markers}) ORDER BY e.date DESC,e.code",
                dates).fetchall()
            today = current.date().isoformat()
            for day in unresolved:
                if day == today and live_pool.polling_time(current):
                    continue  # Current live worker still owns today's provisional stock requests.
                snapshot = live_pool.snapshot(archive, day)
                if snapshot:
                    stocks.extend((day, row["code"], row["name"]) for row in snapshot["records"])
            stocks.sort(key=lambda stock: stock[0], reverse=True)

    additional = {}
    if live:
        # A stock can leave the live limit-up snapshot while its round is still open.
        listed = {code for _, code, _ in stocks}
        broken = intraday.minute_broken_pool(path, day)
        # A stock can seal and reopen between two limit-up polling ticks.
        # Update the separate broken list even when its tab has never been opened.
        clock = current.strftime("%H:%M")
        if (clock <= "11:30" or "13:00" <= clock < "15:00") and live_pool.minute_refresh_due(
                day, broken["fetched_at"], now=current, on_minute_tick=True):
            if limit_broken.refresh_pool(path, day):
                broken = intraday.minute_broken_pool(path, day)
        for stock in (*broken["rows"],
                      *limit_down.snapshot(path, day, cache_only=True)["records"]):
            if stock["code"] not in listed:
                listed.add(stock["code"])
                additional[day, stock["code"]] = stock
                stocks.append((day, stock["code"], stock["name"]))
    markers = ",".join("?" for _ in dates)
    cache_path = intraday.store_path(path)
    sessions, attempts, former_pool, recheck = {}, {}, {}, set()
    if cache_path.is_file():
        with closing(sqlite3.connect(cache_path.as_uri() + "?mode=ro", uri=True)) as cache:
            sessions = {(day, code): (status, stamp) for day, code, status, stamp in cache.execute(
                f"SELECT date, code, status, fetched_at FROM sessions WHERE date IN ({markers})", dates)}
            attempts = {(day, code): stamp for day, code, stamp in cache.execute(
                f"SELECT date, code, checked_at FROM attempts WHERE date IN ({markers})", dates)}
            if not live:
                # Includes broken boards, former leaders and user-opened charts. An
                # early 'ok' can still contain a provisional closing auction quote.
                for day, code, name, status in cache.execute(
                        "SELECT date,code,json_extract(stock_json,'$.name'),status "
                        "FROM sessions JOIN session_context USING(date,code) "
                        f"WHERE date IN ({markers}) AND (status='partial' OR fetched_at < date||'T{intraday.CLOSE_RECHECK}')", dates):
                    if day not in confirmed or not name:
                        continue
                    if status == "ok":
                        if current.isoformat() < f"{day}T{intraday.CLOSE_RECHECK}":
                            continue
                        recheck.add((day, code))
                    former_pool[day, code] = name

    due = []
    for day, code, name in stocks:
        if (day, code) in recheck:
            continue
        former_pool.pop((day, code), None)
        if db.is_st_name(name) or not (intraday.is_mainboard(code) or db.market_for(code) == "创业板"):
            continue
        status, fetched_at = sessions.get((day, code), ("missing", ""))
        checked_at = max(fetched_at, attempts.get((day, code), ""))
        if status == "ok":
            continue
        if live:
            if live_pool.minute_refresh_due(day, checked_at, now=current, on_minute_tick=True):
                due.append((day, code))
            continue
        unresolved.add(day)
        # Recheck at close if the last attempt was before 15:00.
        if checked_at and checked_at >= f"{day}T15:00:00" and current - datetime.fromisoformat(checked_at) < RETRY_INTERVAL:
            continue
        due.append((day, code))

    for key in former_pool:
        day, code = key
        unresolved.add(day)
        checked_at = max(sessions[key][1], attempts.get(key, ""))
        cutoff = intraday.CLOSE_RECHECK if key in recheck else "15:00:00"
        if checked_at < f"{day}T{cutoff}" or current - datetime.fromisoformat(checked_at) >= RETRY_INTERVAL:
            due.append(key)

    if not live and (unresolved != pending or schedule_from is None):
        changes = []
        if unresolved != pending:
            changes.append((PENDING_DATES_KEY, json.dumps(sorted(unresolved))))
        if schedule_from is None:
            # A later startup can enroll every missed session since scheduling began.
            changes.append((SCHEDULE_FROM_KEY, json.dumps(dates[0])))
        # Persist enrollment before work starts so stopping or restarting cannot lose gaps.
        with closing(sqlite3.connect(path, timeout=30)) as archive, archive:
            archive.executemany("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", changes)

    if not due:
        return

    quotes = {day: (closing_speed.cached(path, day) or {}).get("stocks", {})
              for day in {d for d, code in due if (d, code) in former_pool}}

    def collect(job):
        if not stop or not stop.is_set():
            day, code = job
            if job in former_pool:
                quote = quotes[day].get(code, {})
                pair = (quote["start_price"], quote["close"]) if "start_price" in quote and not quote.get("source") else None
                intraday_sources.ensure_minutes(path, day, {"code": code, "name": former_pool[job]},
                                               stopping=stop, recheck=job in recheck, closing_pair=pair, background=True)
            elif job in additional:
                intraday_sources.ensure_minutes(path, day, additional[job], stopping=stop, background=True)
            elif live:
                intraday_sources.collect_requested(path, day, code, live_minute=True)
            else:
                intraday_sources.collect_requested(path, day, code, backfill=True)

    with ThreadPoolExecutor(max_workers=3) as pool:
        for _ in pool.map(collect, due):
            pass
    return {day for day, _ in due}


class Refresher(Thread):
    def __init__(self, path, *, live=False, on_update=None):
        super().__init__(name="local-minute-live" if live else "local-minute-backfill", daemon=True)
        self.path = path
        self.live = live
        self.on_update = on_update
        self._stopping = Event()

    def stop(self):
        self._stopping.set()

    def wait(self):
        self.join()

    def run(self):
        while not self._stopping.is_set():
            try:
                updated = refresh(self.path, live=self.live, stop=self._stopping) or set()
                if self.on_update and not self._stopping.is_set():
                    now = datetime.now(db.TZ)
                    if self.live and live_pool.polling_time(now):
                        updated.add(now.date().isoformat())
                    for day in updated:
                        self.on_update(day)
            except Exception:
                logging.exception("后台分时采集失败")
            self._stopping.wait(max(0, (live_pool.next_check_at() - datetime.now(db.TZ)).total_seconds()))

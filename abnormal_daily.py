"""Collect confirmed disclosures and monitoring lists each morning."""
from contextlib import closing
from datetime import datetime, time
import json
import logging
from threading import Event, Thread

import abnormal_events
import abnormal_feed
import database as db
import live_update


COLLECT_AT = time(9)


def recent_sessions(conn, today):
    settings = db.get_settings(conn)
    dates = set(settings.get("calendar_dates") or ())
    dates.update(row[0] for row in conn.execute(
        "SELECT date FROM days WHERE status='ok' AND date<? ORDER BY date DESC LIMIT 5", (today,)))
    dates.update(row[0] for row in conn.execute(
        "SELECT date FROM live_pools WHERE date<? ORDER BY date DESC LIMIT 5", (today,)))
    return sorted((day for day in dates if day < today), reverse=True)[:5]


def capture(conn, day, kind, fetch):
    # Record the attempt before the network call. Page loads and service
    # restarts must never run a second attempt for the same session.
    with conn:
        claimed = conn.execute(
            "INSERT OR IGNORE INTO abnormal_daily_snapshots(date,kind) VALUES (?,?)", (day, kind)).rowcount
    if not claimed:
        return
    try:
        payload = json.dumps(fetch(), ensure_ascii=False, allow_nan=False)
    except (OSError, ValueError) as error:
        logging.warning("异动早间取数暂缺 %s %s: %s", day, kind, error)
        return
    with conn:
        conn.execute("UPDATE abnormal_daily_snapshots SET payload=? WHERE date=? AND kind=?",
                     (payload, day, kind))


def refresh(path, *, now=None, stop=None):
    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    if current.time() < COLLECT_AT or (stop and stop.is_set()):
        return
    today = current.date().isoformat()
    with closing(db.connect(path)) as conn:
        def fetch_monitor():
            rows = abnormal_feed.fetch_monitor()
            return {"rows": rows, "fetched_at": db.now_iso(), "source_url": abnormal_feed.MONITOR_URL}

        capture(conn, today, "monitor", fetch_monitor)
        # Disclosures are dated. Fill the recent window once for any session
        # that was missed while the local service was stopped.
        for day in recent_sessions(conn, today):
            if stop and stop.is_set():
                break
            capture(conn, day, "confirmed", lambda: abnormal_events.fetch_confirmed_report(day))


def snapshots(conn, sessions, today, *, query_date):
    morning_sessions = recent_sessions(conn, today)
    if today in sessions:
        sessions = morning_sessions
    placeholders = ",".join("?" for _ in sessions)
    attempts = dict(conn.execute(
        "SELECT date,payload FROM abnormal_daily_snapshots "
        f"WHERE kind='confirmed' AND date IN ({placeholders})", sessions))
    pending = any(day in morning_sessions and day not in attempts for day in sessions)
    events, missing, unavailable = [], [], set()
    for day in sessions:
        if attempts.get(day):
            result = json.loads(attempts[day])
            events.extend(result["events"])
            unavailable.update(result["unavailable_sources"])
        elif day in attempts or day not in morning_sessions:
            missing.append(day)

    watch = {"rows": [], "fetched_at": None, "source_url": abnormal_feed.MONITOR_URL, "snapshot_date": None}
    saved = conn.execute(
        "SELECT date,payload FROM abnormal_daily_snapshots WHERE kind='monitor' AND payload IS NOT NULL "
        "AND date<=? ORDER BY date DESC LIMIT 1", (query_date,)).fetchone()
    if saved:
        watch = {**json.loads(saved["payload"]), "snapshot_date": saved["date"]}
    latest_attempt = conn.execute(
        "SELECT date,payload FROM abnormal_daily_snapshots WHERE kind='monitor' AND date<=? "
        "ORDER BY date DESC LIMIT 1", (query_date,)).fetchone()
    watch.update(query_date=query_date, historical_missing=query_date < today and saved is None,
                 pending=query_date == today and (latest_attempt is None or latest_attempt["date"] != today),
                 unavailable=latest_attempt is not None and latest_attempt["payload"] is None)
    return {"confirmed": events, "confirmed_dates": sessions, "unavailable_sources": sorted(unavailable),
            "disclosure_missing_dates": missing, "disclosure_pending": pending, "monitor": watch}


class Refresher:
    def __init__(self, path):
        self.path = path
        self._stop = Event()
        self._thread = Thread(target=self._run, name="abnormal-morning", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def wait(self):
        self._thread.join()

    def _run(self):
        while not self._stop.is_set():
            try:
                refresh(self.path, stop=self._stop)
            except Exception:
                logging.exception("异动早间快照检查失败")
            next_at = live_update.next_check_at()
            self._stop.wait(max(0, (next_at - datetime.now(db.TZ)).total_seconds()))

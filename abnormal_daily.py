"""Collect confirmed disclosures and monitoring lists each morning."""
from contextlib import closing
from datetime import datetime, time, timedelta
import json
import logging
from threading import Event, Thread

import abnormal_events
import abnormal_feed
import database as db
import live_update


COLLECT_AT = time(9)
RETRY_INTERVAL = timedelta(minutes=15)
DISCLOSURE_BATCH_SIZE = 5


def recent_sessions(conn, today):
    settings = db.get_settings(conn)
    dates = set(settings.get("calendar_dates") or ())
    dates.update(row[0] for row in conn.execute(
        "SELECT date FROM days WHERE status='ok' AND date<? ORDER BY date DESC LIMIT 5", (today,)))
    dates.update(row[0] for row in conn.execute(
        "SELECT date FROM live_pools WHERE date<? ORDER BY date DESC LIMIT 5", (today,)))
    return sorted((day for day in dates if day < today), reverse=True)[:5]


def capture_monitor(conn, day, checked_at, cutoff):
    # The monitor feed is undated, so only today's failed attempt can be retried.
    stored = conn.execute("SELECT payload FROM abnormal_daily_snapshots WHERE date=? AND kind='monitor'", (day,)).fetchone()
    previous = json.loads(stored[0]) if stored and stored[0] else {}
    if previous.get("fetched_at") or previous.get("checked_at", "") > cutoff:
        return
    with conn:
        conn.execute("INSERT INTO abnormal_daily_snapshots(date,kind,payload) VALUES (?,'monitor',?) "
                     "ON CONFLICT(date,kind) DO UPDATE SET payload=excluded.payload",
                     (day, json.dumps({"checked_at": checked_at})))
    try:
        rows = abnormal_feed.fetch_monitor()
        payload = json.dumps({"rows": rows, "fetched_at": db.now_iso(), "source_url": abnormal_feed.MONITOR_URL},
                             ensure_ascii=False, allow_nan=False)
    except (OSError, ValueError) as error:
        logging.warning("重点监控名单暂缺 %s: %s", day, error)
        return
    with conn:
        conn.execute("UPDATE abnormal_daily_snapshots SET payload=? WHERE date=? AND kind='monitor'", (payload, day))


def capture_disclosure(conn, day, payload, checked_at):
    previous = json.loads(payload) if payload else {
        "events": [], "unavailable_sources": list(abnormal_events.CONFIRMED_SOURCES),
    }
    previous["checked_at"] = checked_at
    with conn:
        conn.execute("INSERT INTO abnormal_daily_snapshots(date,kind,payload) VALUES (?,'confirmed',?) "
                     "ON CONFLICT(date,kind) DO UPDATE SET payload=excluded.payload",
                     (day, json.dumps(previous, ensure_ascii=False, allow_nan=False)))
    try:
        fresh = abnormal_events.fetch_confirmed_report(day, sources=previous["unavailable_sources"])
        # Each successful feed already finished its full dated report. Only
        # previously missing feeds can contribute records on this retry.
        events = sorted(previous["events"] + fresh["events"], key=lambda event: (event["code"], event["reason"]))
        result = json.dumps({**fresh, "events": events, "checked_at": checked_at}, ensure_ascii=False, allow_nan=False)
    except (OSError, ValueError) as error:
        logging.warning("严重异动披露暂缺 %s: %s", day, error)
        return
    with conn:
        conn.execute("UPDATE abnormal_daily_snapshots SET payload=? WHERE date=? AND kind='confirmed'", (result, day))


def refresh(path, *, now=None, stop=None):
    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    if stop and stop.is_set():
        return
    today = current.date().isoformat()
    cutoff = (current - RETRY_INTERVAL).isoformat(timespec="seconds")
    checked_at = current.isoformat(timespec="seconds")
    with closing(db.connect(path)) as conn:
        jobs = []
        if current.time() >= COLLECT_AT:
            capture_monitor(conn, today, checked_at, cutoff)
            recent = recent_sessions(conn, today)
            placeholders = ",".join("?" for _ in recent)
            attempted = {row[0] for row in conn.execute(
                f"SELECT date FROM abnormal_daily_snapshots WHERE kind='confirmed' AND date IN ({placeholders})", recent)}
            jobs = [(day, None) for day in recent if day not in attempted]
        # Continue old partial or interrupted attempts even after their dates
        # leave the dashboard's recent window. Oldest attempts get the next turn.
        jobs.extend(conn.execute(
            "SELECT date,payload FROM abnormal_daily_snapshots WHERE kind='confirmed' AND date<? "
            "AND (payload IS NULL OR json_array_length(payload,'$.unavailable_sources')>0) "
            "AND (json_extract(payload,'$.checked_at') IS NULL OR json_extract(payload,'$.checked_at')<=?) "
            "ORDER BY json_extract(payload,'$.checked_at'),date DESC LIMIT ?",
            (today, cutoff, DISCLOSURE_BATCH_SIZE - len(jobs))))
        for day, payload in jobs:
            if stop and stop.is_set():
                break
            capture_disclosure(conn, day, payload, checked_at)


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
            if len(result["unavailable_sources"]) == len(abnormal_events.CONFIRMED_SOURCES):
                missing.append(day)
        elif day in attempts or day not in morning_sessions:
            missing.append(day)

    watch = {"rows": [], "fetched_at": None, "source_url": abnormal_feed.MONITOR_URL, "snapshot_date": None}
    saved = conn.execute(
        "SELECT date,payload FROM abnormal_daily_snapshots WHERE kind='monitor' AND json_extract(payload,'$.fetched_at') IS NOT NULL "
        "AND date<=? ORDER BY date DESC LIMIT 1", (query_date,)).fetchone()
    if saved:
        watch = {**json.loads(saved["payload"]), "snapshot_date": saved["date"]}
    latest_attempt = conn.execute(
        "SELECT date,json_extract(payload,'$.fetched_at') AS fetched_at FROM abnormal_daily_snapshots WHERE kind='monitor' AND date<=? "
        "ORDER BY date DESC LIMIT 1", (query_date,)).fetchone()
    watch.update(query_date=query_date, historical_missing=query_date < today and saved is None,
                 pending=query_date == today and (latest_attempt is None or latest_attempt["date"] != today),
                 unavailable=latest_attempt is not None and latest_attempt["fetched_at"] is None)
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

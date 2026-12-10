"""Collect leaderboard evidence while the local archive service is running."""
from contextlib import closing
from datetime import datetime
import json
import logging
import sqlite3
from threading import Event, Thread
from time import monotonic

import database as db
import intraday_timeline as timeline
import leader_auctions


CHECK_SECONDS = 60
RETRY_SECONDS = 300
RECENT_DAYS = 2
DAYS_PER_PASS = 3


class Refresher(Thread):
    def __init__(self, path):
        super().__init__(name="leaderboard-collection", daemon=True)
        self.path = path
        self._stopping = Event()
        self._checks = {}
        self._started_at = db.now_iso()

    def stop(self):
        self._stopping.set()

    def wait(self):
        self.join()

    def run(self):
        while not self._stopping.is_set():
            try:
                self.refresh()
            except Exception:
                logging.exception("%s 榜单资料自动采集调度失败", db.now_iso())
            self._stopping.wait(CHECK_SECONDS)

    def _sessions(self, today):
        with closing(sqlite3.connect(self.path)) as conn:
            stored = conn.execute("SELECT value FROM settings WHERE key='leader_collection_scope'").fetchone()
            if stored:
                scope = json.loads(stored[0])
            else:
                latest = conn.execute(
                    "SELECT date FROM days WHERE status='ok' AND date<=? ORDER BY date DESC LIMIT ?",
                    (today, RECENT_DAYS),
                ).fetchall()
                # Existing seed history starts with recent sessions. After that,
                # include later sessions and any older archive backfilled on this installation.
                scope = {"start_day": latest[-1][0] if latest else today, "started_at": self._started_at}
                db.set_settings(conn, leader_collection_scope=scope)
            bounds = (today, scope["start_day"], scope["started_at"])
            # A confirmed close supersedes that day's provisional snapshot.
            return conn.execute("""
                SELECT date, fetched_at, '收盘' FROM days
                WHERE status='ok' AND date<=? AND (date>=? OR fetched_at>=?)
                UNION ALL
                SELECT date, fetched_at, '盘中' FROM live_pools p
                WHERE date<=? AND (date>=? OR fetched_at>=?) AND NOT EXISTS
                    (SELECT 1 FROM days d WHERE d.date=p.date AND d.status='ok')
                ORDER BY date DESC""", (*bounds, *bounds)).fetchall()

    def refresh(self):
        sessions = self._sessions(datetime.now(db.TZ).date().isoformat())
        now = monotonic()
        due = []
        for index, (day, stamp, source) in enumerate(sessions):
            revision = stamp, source
            checked, retry_at = self._checks.get(day, (None, 0))
            if revision != checked:
                retry_at = 0
            if now >= retry_at:
                due.append((index >= RECENT_DAYS, retry_at, index, day, revision))
        # Check newly available sessions promptly and rotate older unfinished
        # ones by when they became due, so an outage never blocks other dates.
        for _, _, _, day, revision in sorted(due)[:DAYS_PER_PASS]:
            if self._stopping.is_set():
                return
            source = revision[1]
            complete = False
            previous = self._checks.get(day)
            try:
                codes, missing_times = timeline.leader_auction_candidates(self.path, day, supplement_times=True)
                known = leader_auctions.cached_prices(self.path, day)
                missing = [code for code in codes if code not in known]
                added = leader_auctions.collect(self.path, day, missing) if missing else 0
                remaining = len(set(missing) - leader_auctions.cached_prices(self.path, day).keys()) if missing else 0
                complete = not missing_times and not remaining
                if missing_times or missing or not previous or previous[0][1] != source:
                    print(f"{db.now_iso()} 榜单资料自动采集 {day}（{source}）"
                          f"候选 {len(codes)}，待核实首封 {missing_times}，竞价缺口 {len(missing)}，"
                          f"新增 {added}，仍缺 {remaining}", flush=True)
            except Exception:
                logging.exception("%s 榜单资料自动采集 %s（%s）失败", db.now_iso(), day, source)
            finally:
                self._checks[day] = (revision, float("inf") if complete else monotonic() + RETRY_SECONDS)

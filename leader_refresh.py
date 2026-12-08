"""Collect morning leaderboard evidence while the local archive service is running."""
from contextlib import closing
from datetime import datetime
import logging
import sqlite3
from threading import Event, Thread
from time import monotonic

import database as db
import intraday_timeline as timeline
import leader_auctions


class Refresher(Thread):
    def __init__(self, path):
        super().__init__(name="morning-leader-collection", daemon=True)
        self.path = path
        self._stopping = Event()
        self._checks = {}

    def stop(self):
        self._stopping.set()

    def wait(self):
        self.join()

    def run(self):
        while not self._stopping.is_set():
            try:
                self.refresh()
            except Exception:
                logging.exception("%s 早盘换手板自动采集调度失败", db.now_iso())
            self._stopping.wait(60)

    def refresh(self):
        today = datetime.now(db.TZ).date().isoformat()
        with closing(sqlite3.connect(self.path)) as conn:
            # A confirmed close supersedes that day's provisional snapshot.
            recent = conn.execute("""
                SELECT date, fetched_at, '收盘' FROM days WHERE status='ok' AND date<=?
                UNION ALL
                SELECT date, fetched_at, '盘中' FROM live_pools p WHERE date=? AND NOT EXISTS
                    (SELECT 1 FROM days d WHERE d.date=p.date AND d.status='ok')
                ORDER BY date DESC LIMIT 2""", (today, today)).fetchall()
        self._checks = {day: self._checks[day] for day, _, _ in recent if day in self._checks}
        for day, stamp, source in recent:
            if self._stopping.is_set():
                return
            revision = (stamp, source)
            checked, retry_at = self._checks.get(day, (None, 0))
            if revision == checked and monotonic() < retry_at:
                continue
            self._checks[day] = (revision, monotonic() + 300)
            try:
                codes, missing_times = timeline.leader_auction_candidates(self.path, day, supplement_times=True)
                known = leader_auctions.cached_prices(self.path, day)
                missing = [code for code in codes if code not in known]
                added = leader_auctions.collect(self.path, day, missing) if missing else 0
                remaining = len(set(missing) - leader_auctions.cached_prices(self.path, day).keys()) if missing else 0
                if not missing_times and not remaining:
                    self._checks[day] = (revision, float("inf"))
                if missing_times or missing or not checked or checked[1] != source:
                    print(f"{db.now_iso()} 早盘换手板自动采集 {day}（{source}）"
                          f"候选 {len(codes)}，待核实首封 {missing_times}，竞价缺口 {len(missing)}，"
                          f"新增 {added}，仍缺 {remaining}", flush=True)
            except Exception:
                logging.exception("%s 早盘换手板自动采集 %s（%s）失败", db.now_iso(), day, source)

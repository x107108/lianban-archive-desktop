"""Collect leaderboard evidence and finish dated closing data in the background."""
from contextlib import closing
from datetime import datetime
import json
import logging
import sqlite3
from threading import Event, Thread
from time import monotonic

import database as db
import closing_speed
import intraday
import intraday_sources
import intraday_timeline as timeline
import leader_auctions
import limit_down
import live_update
import market_values


def closing_market_values(path, day, cache):
    with closing(db.connect(path)) as conn:
        rows = [dict(row) for row in conn.execute("SELECT code,close FROM events WHERE date=?", (day,))]
        tail = closing_speed.market_value_rows(path, day)
        market_values.attach_archived_total_caps(conn, path, day, [*rows, *tail])
        previous = conn.execute("SELECT MAX(date) FROM days WHERE date<? AND status='ok'", (day,)).fetchone()[0]
    timeline.enrich_seal_times(path, day, [*rows, *tail])
    missing = list({row["code"]: row["close"] for row in [*rows, *tail] if not row.get("total_market_cap")}.items())
    complete = cache is not None or not missing
    for offset in range(0, len(missing), 100):
        batch = dict(missing[offset:offset + 100])
        quotes = market_values.date_market_caps(day, batch, cache=cache, closes=batch)["quotes"]
        complete &= len(quotes) == len(batch)
    market_values.collect_free_float_shares(path, day, extra_rows=tail)
    shares = market_values.cached_free_float_shares(path, day, previous)["stocks"]
    return complete and all(row["code"] in shares for row in [*rows, *tail])


CHECK_SECONDS = 60
RETRY_SECONDS = 300
RECENT_DAYS = 2
DAYS_PER_PASS = 3


class Refresher(Thread):
    def __init__(self, path, *, cache=None, suspensions=None):
        super().__init__(name="daily-market-details", daemon=True)
        self.path = path
        self._stopping = Event()
        self._checks = {}
        self._started_at = db.now_iso()
        self._closing_checks = {}
        self._closing_from = "9999-12-31"
        self.cache = cache
        self.suspensions = suspensions
        self.collect_post_close = cache is not None or suspensions is not None

    def stop(self):
        self._stopping.set()

    def wait(self):
        self.join()

    def run(self):
        while not self._stopping.is_set():
            try:
                self.refresh()
            except Exception:
                logging.exception("%s 交易日资料自动采集调度失败", db.now_iso())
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
        current = datetime.now(db.TZ)
        sessions = self._sessions(current.date().isoformat())
        cutoff = live_update.target_day(current)
        now = monotonic()
        if self.collect_post_close and not self._stopping.is_set():
            self.refresh_closing(cutoff)
        due = []
        for index, (day, stamp, source) in enumerate(sessions):
            if self.collect_post_close and source == "收盘" and self._closing_from <= day <= cutoff:
                continue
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

    def refresh_closing(self, cutoff):
        with closing(db.connect(self.path)) as conn:
            dates = [day for day in intraday.trading_dates(conn, include_live=True) if day <= cutoff]
            if not dates:
                return
            progress = db.get_settings(conn).get("closing_details_progress")
            if progress is None:
                progress = {"from": dates[min(1, len(dates) - 1)], "complete": {}}
                db.set_settings(conn, closing_details_progress=progress)
            start = self._closing_from = progress["from"]
            confirmed = dict(conn.execute("SELECT date,fetched_at FROM days WHERE status='ok' AND date BETWEEN ? AND ?",
                                          (start, cutoff)))
        complete = progress["complete"]
        pending = [day for day in dates if day >= start and (day not in complete or complete[day] != confirmed.get(day))]
        self._closing_checks = {day: self._closing_checks[day] for day in pending if day in self._closing_checks}
        tick = monotonic()
        due = sorted((day for day in pending if self._closing_checks.get(day, 0) <= tick),
                     key=lambda day: self._closing_checks.get(day, 0))
        for day in due[:2]:
            if self._stopping.is_set():
                return
            self._closing_checks[day] = tick + 300
            if self.collect_closing_day(day, day in confirmed):
                complete[day] = confirmed[day]
                with closing(db.connect(self.path)) as conn:
                    db.set_settings(conn, closing_details_progress=progress)

    def collect_closing_day(self, day, confirmed):
        def fill_auctions():
            codes, missing_times = timeline.leader_auction_candidates(self.path, day, supplement_times=True, after_close=True)
            missing = set(codes) - leader_auctions.cached_prices(self.path, day).keys()
            if missing:
                leader_auctions.collect(self.path, day, missing)
                missing -= leader_auctions.cached_prices(self.path, day).keys()
            return not missing_times and not missing

        def fill_broken_pool():
            saved = intraday.broken_pool_view(self.path, day).get("fetched_at")
            if not saved or saved < f"{day}T15:00:00":
                intraday_sources.fetch_broken_pool(self.path, day)
            return True

        def fill_suspensions():
            with closing(db.connect(self.path)) as conn:
                row = conn.execute("SELECT status,checked_at FROM suspension_days WHERE date=?", (day,)).fetchone()
            if row and row["status"] == "ok" and row["checked_at"] >= f"{day}T15:00:00":
                return True
            self.suspensions.maybe_refresh(day)
            return False

        def tail_complete():
            snapshot = closing_speed.cached(self.path, day) or {}
            return snapshot.get("scope") == closing_speed.SCOPE and snapshot.get("status") == "ok"

        checks = [
            ("跌停名单", lambda: limit_down.snapshot(self.path, day, include_live=False)["status"] == "ok"),
            ("破板名单", fill_broken_pool),
        ]
        if self.suspensions is not None:
            checks.append(("停牌资料", fill_suspensions))
        if confirmed:
            checks.extend([
                ("封板时间和开盘竞价", fill_auctions),
                ("总市值和自由流通市值", lambda: closing_market_values(self.path, day, self.cache)),
                ("尾盘涨速", tail_complete),
            ])
        done = confirmed
        for name, check in checks:
            if self._stopping.is_set():
                return False
            try:
                done &= bool(check())
            except Exception as exc:
                done = False
                logging.warning("%s %s 采集未完成，将继续重试：%s", day, name, exc)
        return done

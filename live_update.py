"""Keep the closing-pool archive current while the local server is running."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, time, timedelta
from pathlib import Path
import threading

import database as db
import exchange_calendar

CHECK_SECONDS = 5 * 60
CLOSE_READY = time(15, 30)


def next_check_at(now=None):
    """Align checks to the clock so a restart never shifts the 15:30 run."""
    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    return current.replace(second=0, microsecond=0) + timedelta(minutes=5 - current.minute % 5)


def target_day(now=None):
    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    day = current.date()
    if current.time() < CLOSE_READY:
        day -= timedelta(days=1)
    return exchange_calendar.on_or_before(day).isoformat()


def refresh(path=db.DEFAULT_DB, *, now=None, stop=None):
    # Import the network dependencies here so offline queries still start even
    # on a computer that has not installed the optional sync dependencies.
    from provider import (CALENDAR_SOURCE, CALENDAR_URL, SOURCE, SUMMARY_SOURCE, CLS_SOURCE, POOL_URL,
                          METHOD_NOTE, SCOPE_NOTE, ProviderError, fetch_day, online_archive_dates, trading_dates)
    from sync_data import archive_coverage

    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    checked_at = current.isoformat(timespec="seconds")
    today = current.date().isoformat()
    end = target_day(current)
    raw_dir = Path(path).resolve().parent / "raw"
    with closing(db.connect(path)) as conn:
        settings = db.get_settings(conn)
        # A bundled repair or live snapshot can be weeks ahead of the last
        # continuous calendar. Reconcile older installations once from their
        # archive start, then overlap only the last verified calendar week.
        through = settings.get("auto_update_calendar_through")
        start = settings["range_start"]
        if through:
            overlap = datetime.fromisoformat(min(through, end)).date() - timedelta(days=7)
            start = max(start, overlap.isoformat())
        if start > end:
            return
        db.set_settings(conn, auto_update_status="updating", auto_update_started_at=checked_at,
                        auto_update_target=end, auto_update_interval=CHECK_SECONDS,
                        auto_update_time=CLOSE_READY.strftime("%H:%M"), auto_update_timezone="Asia/Shanghai")

        # Bound each calendar request below its 1,000-bar response limit, even
        # when a new installation needs to catch up several years.
        fresh_days, calendar_raw_path, errors = set(), None, []
        online_complete = False
        cursor = datetime.fromisoformat(start).date()
        finish = datetime.fromisoformat(end).date()
        # A scheduled break adds no new index bars. Still retry any known archive gaps below.
        # A seed repair can be newer than the last continuous calendar check.
        caught_up = (through and through >= end and end in (settings.get("calendar_dates") or [])
                     and exchange_calendar.is_closed(current.date())
                     and conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (end,)).fetchone())
        while cursor <= finish and not caught_up:
            if stop and stop.is_set():
                return
            chunk_end = min(cursor + timedelta(days=365), finish)
            # Avoid a final request that consists only of an exchange holiday.
            if finish - chunk_end < timedelta(days=31):
                chunk_end = finish
            try:
                days, calendar_raw_path = trading_dates(cursor.isoformat(), chunk_end.isoformat(), raw_dir=raw_dir)
            except ProviderError as exc:
                try:
                    online_days, online_complete = online_archive_dates(cursor.isoformat(), end)
                    fresh_days.update(online_days)
                except ProviderError as archive_error:
                    errors.append(f"线上交易日期暂不可用（{archive_error}）")
                if not online_complete:
                    errors.append(f"辅助交易日历暂不可用（{exc}）")
                # Verified intraday pools establish session dates only. Fetch
                # the closing records separately, subject to the usual cutoff.
                fresh_days.update(row[0] for row in conn.execute(
                    "SELECT date FROM live_pools WHERE date BETWEEN ? AND ?", (cursor.isoformat(), end)))
                break
            fresh_days.update(days)
            # trading_dates validates a nonempty, sorted response. The latest
            # bar may lag the requested end, especially just after the close.
            through = days[-1]
            if chunk_end == finish:
                break
            cursor = datetime.fromisoformat(through).date() + timedelta(days=1)
        calendar = sorted(set(settings.get("calendar_dates") or []) | fresh_days)
        expected = [day for day in calendar if settings["range_start"] <= day <= end]
        # A calendar outage cannot turn unverified days into gaps. Keep retrying
        # already confirmed sessions without advancing the archive past them.
        calendar_failed = bool(errors)
        verified_end = max(expected, default=settings["range_end"]) if calendar_failed else end
        calendar_metadata = ({"calendar_source": CALENDAR_SOURCE, "calendar_url": CALENDAR_URL,
                              "calendar_raw_path": calendar_raw_path,
                              "auto_update_calendar_through": through} if calendar_raw_path else {})
        if online_complete:
            calendar_metadata.update(calendar_source="连板档案线上版已确认交易日期", calendar_url="https://mylianban.com/api/meta")
        db.set_settings(conn, range_end=max(settings["range_end"], verified_end), calendar_dates=calendar,
                        source=SUMMARY_SOURCE, source_url=POOL_URL, scope_note=SCOPE_NOTE, method_note=METHOD_NOTE,
                        **calendar_metadata)
        statuses = {r["date"]: dict(r) for r in conn.execute("SELECT date,status,fetched_at,source FROM days")}
        # Retry every known gap. Recheck recent successful snapshots hourly for
        # source corrections, without rewriting unchanged facts or tag overrides.
        recent = set(expected[-2:])
        day_checks = settings.get("auto_update_day_checks") or {}
        candidates = []
        ready_at = datetime.combine(current.date(), CLOSE_READY, tzinfo=db.TZ)
        for day in expected:
            previous = statuses.get(day)
            checked = day_checks.get(day) or (previous["fetched_at"] if previous else checked_at)
            stale = previous and current - datetime.fromisoformat(checked) >= timedelta(hours=1)
            # A retained CLS snapshot must not be revised using a different
            # provider's suspension/continuity convention on the following day.
            if previous and previous["status"] == "ok" and previous["source"] == CLS_SOURCE and day != today:
                continue
            # Recheck today's pool at 15:30 even if an older configuration or
            # manual sync saved a snapshot before the configured cutoff.
            due_today = (day == today and current >= ready_at
                         and datetime.fromisoformat(checked) < ready_at)
            if not previous or previous["status"] != "ok" or (day in recent and stale) or due_today:
                candidates.append(day)
        # Fetch the newest session before retrying old historical gaps.
        candidates.reverse()
        # CLS supplies one latest pool, so try it only for the newest unresolved past session.
        cls_day = next((day for day in candidates if day < today and statuses.get(day, {}).get("status") != "ok"), None)
        for index, day in enumerate(candidates):
            if stop and stop.is_set():
                return
            try:
                previous = statuses.get(day)
                result = fetch_day(day, raw_dir=raw_dir, now=current, allow_historical_cls=day == cls_day,
                                   allow_archive=not previous or previous["status"] != "ok")
                if previous and previous["status"] == "ok" and previous["source"] == CLS_SOURCE and result.source != CLS_SOURCE:
                    # A fallback outage is not a reason to replace confirmed
                    # CLS facts with another provider's board-count convention.
                    continue
                old_rows = [dict(r) for r in conn.execute("SELECT * FROM events WHERE date=? ORDER BY code", (day,))]
                new_rows = sorted(result.records, key=lambda r: r["code"])
                if result.status != "ok" or new_rows != old_rows:
                    db.save_day(conn, day, result.records, result.source, status=result.status,
                                note=result.note, raw_path=result.raw_path)
                if result.status == "ok":
                    day_checks[day] = checked_at
            except ProviderError as exc:
                errors.append(f"{day}: {exc}")
                db.save_day(conn, day, [], SOURCE, status="failed", note=str(exc), raw_path=exc.raw_path)
            if index + 1 < len(candidates):
                if stop:
                    if stop.wait(0.8):
                        return
                else:
                    threading.Event().wait(0.8)
        summary, _ = archive_coverage(conn, expected, CALENDAR_SOURCE)
        if calendar_failed:
            summary.update(coverage_status="partial", coverage_note="指数日历暂时不可用，已核对已知日期，恢复后继续核验。")
        elif online_complete:
            summary["coverage_note"] += " 本次交易日期由线上版已确认收盘档案补充。"
        missing = summary["missing_dates"]
        update_status = "error" if errors else "waiting" if missing else "current"
        db.set_settings(conn, **summary, auto_update_status=update_status,
                        auto_update_checked_at=checked_at,
                        auto_update_expected=expected[-1] if expected else None,
                        auto_update_day_checks={day: value for day, value in day_checks.items() if day in recent},
                        auto_update_pending=missing, auto_update_error="；".join(errors) or None,
                        auto_update_next_at=next_check_at(current).isoformat(timespec="seconds"))


class Refresher:
    def __init__(self, path, on_update=None):
        self.path = path
        self.on_update = on_update
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="archive-auto-update", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def wait(self):
        if self._thread:
            self._thread.join()

    def _run(self):
        calendar_hour = None
        while not self._stop.is_set():
            try:
                now = datetime.now(db.TZ)
                hour = now.replace(minute=0, second=0, microsecond=0)
                if hour != calendar_hour:
                    calendar_hour = hour
                    with closing(db.connect_initialized(self.path)) as conn:
                        exchange_calendar.refresh(conn, now.date())
                refresh(self.path, stop=self._stop)
                if self.on_update and not self._stop.is_set():
                    self.on_update()
            except Exception as exc:
                # Network, calendar and validation failures keep confirmed facts.
                with closing(db.connect(self.path)) as conn:
                    db.set_settings(conn, auto_update_status="error", auto_update_error=str(exc),
                                    auto_update_checked_at=db.now_iso(), auto_update_interval=CHECK_SECONDS,
                                    auto_update_time=CLOSE_READY.strftime("%H:%M"), auto_update_timezone="Asia/Shanghai")
            next_at = next_check_at()
            with closing(db.connect(self.path)) as conn:
                db.set_settings(conn, auto_update_next_at=next_at.isoformat(timespec="seconds"))
            self._stop.wait(max(0, (next_at - datetime.now(db.TZ)).total_seconds()))

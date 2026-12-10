"""Restore the verified public December 10 pool in installations missing it."""

from contextlib import closing
import json
from pathlib import Path

import database as db
from provider import CLS_SOURCE

DAY = "2026-12-10"
COUNT = 60
FIELDS = {"code", "name", "boards", "close", "pct_change"}
RESOURCE = Path(__file__).resolve().parent / "resources" / "archive-repair-20261210.json"


def apply(path):
    with closing(db.connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (DAY,)).fetchone():
            return False
        payload = json.loads(RESOURCE.read_text(encoding="utf-8"))
        rows = payload["rows"]
        if (payload["date"] != DAY or payload["source"] != CLS_SOURCE or payload["count"] != COUNT
                or len(rows) != COUNT or any(set(row) != FIELDS for row in rows)):
            raise ValueError("随附公开补录的日期、来源或记录不完整")

        settings = db.get_settings(conn)
        updates = {
            "range_end": max(settings["range_end"], DAY),
            "calendar_dates": sorted(set(settings.get("calendar_dates") or ()) | {DAY}),
        }
        for key in ("missing_dates", "auto_update_pending"):
            if DAY in (settings.get(key) or ()):
                updates[key] = [day for day in settings[key] if day != DAY]
        conn.executemany("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         [(key, json.dumps(value)) for key, value in updates.items()])
        return db.save_day(conn, DAY, rows, CLS_SOURCE, note="随共享版补齐的财联社当日公开收盘涨停池。")

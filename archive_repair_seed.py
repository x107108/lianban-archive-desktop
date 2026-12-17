"""Fill gaps from verified public closing pools without replacing confirmed sessions."""

from contextlib import closing
import gzip
import json
from pathlib import Path

import database as db
import intraday
import leader_auctions
from intraday_timeline import cents, clock_seconds
from provider import CLS_SOURCE, EASTMONEY_SEAL_SOURCE

DAY = "2026-12-10"
COUNT = 60
FIELDS = {"code", "name", "boards", "close", "pct_change"}
RESOURCE = Path(__file__).resolve().parent / "resources" / "archive-repair-20261210.json"
HISTORY = RESOURCE.with_name("archive-repair-20261217.json.gz")
LEADERS_RESOURCE = RESOURCE.with_name("archive-leaders-20261210.json")


def apply(path):
    restored = _apply_archive(path)
    _apply_leader_evidence(path)
    return restored


def _apply_archive(path):
    pools = json.loads(gzip.decompress(HISTORY.read_bytes()))
    pools.append(json.loads(RESOURCE.read_text(encoding="utf-8")))
    dates = {pool["date"] for pool in pools}
    if len(dates) != 37 or min(dates) != "2026-10-28" or max(dates) != "2026-12-17":
        raise ValueError("随附公开补录的交易日不完整")

    restored = False
    with closing(db.connect(path)) as conn, conn:
        for pool in sorted(pools, key=lambda item: item["date"]):
            day, rows = pool["date"], pool["rows"]
            # save_day commits a full session. Lock before each check so an
            # existing confirmed pool always wins, even after a partial run.
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (day,)).fetchone():
                continue
            fields = FIELDS if day == DAY else FIELDS | {"turnover", "first_time", "last_time", "open_times"}
            if (pool["source"] != CLS_SOURCE or not rows or pool["count"] != len(rows)
                    or (day == DAY and len(rows) != COUNT) or any(set(row) != fields for row in rows)):
                raise ValueError("随附公开补录的来源或记录不完整")
            db.save_day(conn, day, rows, CLS_SOURCE, note="随共享版补齐的财联社当日公开收盘涨停池。")
            restored = True

        settings = db.get_settings(conn)
        updates = {
            "range_end": max(settings["range_end"], max(dates)),
            "calendar_dates": sorted(set(settings.get("calendar_dates") or ()) | dates),
        }
        for key in ("missing_dates", "auto_update_pending"):
            if settings.get(key):
                updates[key] = [day for day in settings[key] if day not in dates]
        if restored or any(settings.get(key) != value for key, value in updates.items()):
            latest = conn.execute("SELECT MAX(date) FROM days WHERE status='ok' AND date BETWEEN ? AND ?",
                                  (settings["range_start"], updates["range_end"])).fetchone()[0]
            db.set_settings(conn, **updates, latest_date=latest,
                            coverage_note="已核对随包收盘记录，联网后继续核验完整交易日历。")
    return restored


def _apply_leader_evidence(archive_path):
    data = json.loads(LEADERS_RESOURCE.read_text(encoding="utf-8"))
    if data["date"] != DAY or data["clock_source"] != EASTMONEY_SEAL_SOURCE:
        raise ValueError("随附榜单证据的交易日期或封板来源无效")
    with closing(db.connect(archive_path)) as archive:
        events = {row["code"]: row for row in archive.execute(
            "SELECT code,close,first_time,last_time FROM events WHERE date=? AND close IS NOT NULL", (DAY,))}
    matching = {code for code, clock in data["clocks"].items()
                if code in events and cents(events[code]["close"]) == cents(clock["close"])}
    if not matching:
        return

    stamp = db.now_iso()
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        latest = conn.execute("SELECT stocks_json FROM seal_times WHERE date=?", (DAY,)).fetchone()
        clocks = json.loads(latest["stocks_json"]) if latest else {}
        added = False
        for code in sorted(matching):
            if clock_seconds(events[code]["first_time"]) is not None:
                continue
            clock = data["clocks"][code]
            first = clock_seconds(clock["first_time"])
            archive_last = clock_seconds(events[code]["last_time"])
            if archive_last is not None and archive_last < first:
                continue
            previous = clocks.get(code, {})
            if previous.get("close") and cents(previous["close"]) == cents(clock["close"]):
                if clock_seconds(previous.get("first_time")) is not None:
                    continue
            else:
                previous = {}
            previous_last = clock_seconds(previous.get("last_time"))
            last = previous["last_time"] if previous_last is not None and previous_last >= first else clock["last_time"]
            clocks[code] = {"open_times": None, "total_market_cap": None, **previous, **clock,
                            "last_time": last, "clock_source": EASTMONEY_SEAL_SOURCE}
            added = True
        if added:
            conn.execute("INSERT INTO seal_times VALUES (?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET "
                         "stocks_json=excluded.stocks_json",
                         (DAY, json.dumps(clocks), EASTMONEY_SEAL_SOURCE, stamp, ""))

        known = leader_auctions._matched_prices(conn, DAY)
        pending = []
        for code, evidence in data["auctions"].items():
            if code not in matching or code in known:
                continue
            price = intraday.number(evidence["price"], positive=True)
            volume = int(intraday.number(evidence["volume"], positive=True))
            source = evidence["source"]
            if source not in (leader_auctions.PUBLIC_SOURCE, leader_auctions.SOURCE, leader_auctions.LIVE_SOURCE):
                raise ValueError("随附榜单证据的竞价成交来源无效")
            points = json.dumps([{"time": "09:25", "price": price, "volume": volume,
                                  "amount": round(price * volume, 2)}])
            pending.append((DAY, code, "match_only", points, leader_auctions.MATCH_NOTE, source, stamp, ""))
        conn.executemany("INSERT OR REPLACE INTO auctions VALUES (?,?,?,?,?,?,?,?)", pending)

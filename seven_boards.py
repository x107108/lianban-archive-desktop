"""Seven-board runs and their historical intraday price lines."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from datetime import date, datetime, timedelta
from functools import cache as memoize
import hashlib
import json
from pathlib import Path
import re
import sqlite3

import database as db
import intraday
from intraday_sources import BROKEN_POOL_SOURCE, fetch_broken_pool, fetch_json, tencent_reference
from provider import ProviderError
from relationships import observed_runs
from suspension_history import baostock_session


def source_revision(archive_path):
    """Hash archive changes and chart changes through the last confirmed session."""
    archive = Path(archive_path).resolve()
    if not archive.is_file():
        return None
    minute = intraday.store_path(archive)
    try:
        with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as conn:
            token, latest = conn.execute(
                "SELECT token,(SELECT MAX(date) FROM days WHERE status='ok') FROM seven_archive_revision WHERE day=''"
            ).fetchone()
        revision = hashlib.sha256(token.encode())
        if minute.is_file():
            with closing(sqlite3.connect(minute.as_uri() + "?mode=ro", uri=True)) as conn:
                for day, token in conn.execute("SELECT day,token FROM seven_minute_revisions WHERE day<=? ORDER BY day", (latest or "",)):
                    revision.update((day + token).encode())
        return revision.hexdigest()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):
            raise
        return None  # Older databases still use file validation until the local service prepares them.


def archive_runs(archive, cache, *, since=None):
    settings = db.get_settings(archive)
    coverage = dict(archive.execute("SELECT date,status FROM days"))
    confirmed = {day for day, status in coverage.items() if status == "ok"}
    calendar = sorted(confirmed | set(settings.get("calendar_dates") or []))
    index = {day: i for i, day in enumerate(calendar)}
    suspensions = {(row["date"], row["code"]) for row in archive.execute(
        "SELECT date,code FROM suspension_records WHERE full_day=1 UNION SELECT date,code FROM verified_suspension_days")}
    if cache and cache.execute("SELECT 1 FROM sqlite_master WHERE name='seven_halts'").fetchone():
        suspensions.update(tuple(row) for row in cache.execute("SELECT date,code FROM seven_halts"))
    start = settings.get("range_start") or ""
    refresh_start = max(start, since or "")
    has_broken_pools = cache and cache.execute("SELECT 1 FROM sqlite_master WHERE name='broken_pools'").fetchone()

    @memoize
    def broken_on(day):
        if has_broken_pools and day >= refresh_start:
            saved = cache.execute("SELECT stocks_json,source,fetched_at FROM broken_pools WHERE date=?", (day,)).fetchone()
            # A same-day capture during trading can include stocks that seal again.
            if saved and saved[2] >= f"{day}T15:00":
                return {row["code"]: row for row in json.loads(saved[0])}, saved[1]
        return {}, ""

    # Start with the reported sixth/seventh boards. Only a verified halt
    # can join two runs and change their heights, including later boards.
    heights = {(code, day): boards for code, day, boards in archive.execute(
        "SELECT code,date,boards FROM events WHERE boards IN (6,7)") if day in confirmed}
    by_code = {}
    for day, code in suspensions:
        by_code.setdefault(code, set()).add(day)
    if since:
        # Include the preceding session: its sixth board may break on the
        # first requested day. A halt there can carry an even older run in.
        boundary = max((day for day in calendar if day < since), default=since)
        active = {row[0] for row in archive.execute("SELECT DISTINCT code FROM events WHERE date>=?", (boundary,))}
        active.update(code for day, code in suspensions if day == boundary)
        heights = {key: height for key, height in heights.items() if key[0] in active}
        by_code = {code: days for code, days in by_code.items() if code in active}
    if by_code:
        rows = archive.execute(
            "SELECT code,date,boards,name FROM events WHERE code IN (" + ",".join("?" for _ in by_code) +
            ") ORDER BY code,date", tuple(by_code))
        confirmed_rows = (row for row in rows if row["date"] in confirmed)
        for run in observed_runs(confirmed_rows, calendar, coverage, by_code):
            if run["suspension_dates"]:
                for row in run["dates"]:
                    heights[run["code"], row["date"]] = row["boards"]

    def event(code, day):
        # Only load full price and timing fields for the days in a cycle.
        row = archive.execute(
            "SELECT date,code,name,market,industry,boards,close,pct_change,first_time,open_times "
            "FROM events WHERE code=? AND date=?", (code, day)).fetchone()
        if row:
            return {**row, "boards": heights.get((code, day), row["boards"])}

    seventh, unchecked = [], set()
    for (code, trade_date), boards in heights.items():
        if boards == 7 and trade_date >= start:
            row = event(code, trade_date)
            seventh.append((row, "resealed" if row["open_times"] else "sealed"))
        if boards != 6:
            continue
        next_index = index[trade_date] + 1
        while next_index < len(calendar) and (calendar[next_index], code) in suspensions:
            next_index += 1
        if next_index == len(calendar):
            continue
        day = calendar[next_index]
        if day < refresh_start or day not in confirmed or archive.execute(
                "SELECT 1 FROM events WHERE date=? AND code=?", (day, code)).fetchone():
            continue
        broken, source = broken_on(day)
        if source != BROKEN_POOL_SOURCE:
            unchecked.add(day)
        if code in broken:
            seventh.append((broken[code], "broken"))

    runs = []
    seventh.sort(key=lambda item: item[0]["code"])
    for final, outcome in sorted(seventh, key=lambda item: item[0]["date"], reverse=True):
        board_days = [None] * 6 + [final]
        i = index[final["date"]]
        for offset in range(1, 7):
            i -= 1
            while i >= 0 and (calendar[i], final["code"]) in suspensions:
                i -= 1
            if i < 0 or calendar[i] not in confirmed:
                break
            row = event(final["code"], calendar[i])
            if row is None or row["boards"] != 7 - offset:
                break
            board_days[6 - offset] = row
        if outcome != "broken":
            for day in calendar[index[final["date"]] + 1:]:
                if day not in confirmed:
                    break
                if (day, final["code"]) in suspensions:
                    continue
                row = event(final["code"], day)
                if row and row["boards"] == len(board_days) + 1:
                    board_days.append(row)
                    continue
                broken, source = broken_on(day) if not row else ({}, "")
                if not row and day >= refresh_start and source != BROKEN_POOL_SOURCE:
                    unchecked.add(day)
                failed = broken.get(final["code"]) if not row else None
                attempt = row or failed or {"date": day, "code": final["code"]}
                board_days.append({**attempt, "terminal": "broken" if failed else "reset" if row else "unsealed"})
                break
        if not since or board_days[-1]["date"] >= since:
            runs.append({"code": final["code"], "name": final["name"], "market": final["market"],
                         "industry": final.get("industry"), "date": final["date"], "outcome": outcome, "days": board_days})
    return runs, unchecked


def board_type(day, *, broken=False):
    if broken:
        return "broken"
    if not day or not day["first_time"]:
        return "unknown"
    if day["first_time"] > "09:30:00":
        return "intraday"
    if day["first_time"] < "09:25:00" or day["open_times"] is None:
        return "unknown"
    return "t_shape" if day["open_times"] > 0 else "one_price"


def _attach_prices(cache, runs, since="", *, include_changes=False):
    tables = {r[0] for r in cache.execute("SELECT name FROM sqlite_master WHERE type='table'")} if cache else set()
    openings = {}
    if "seven_openings" in tables and runs:
        codes = {run["code"] for run in runs}
        openings = {row[:2]: row[2:] for row in cache.execute(
            "SELECT date,code,open_price,previous_close,close,source FROM seven_openings WHERE date>=? AND code IN ("
            + ",".join("?" for _ in codes) + ")", (since, *codes))}
    for run in runs:
        for day in run["days"]:
            if day is None or day["date"] < since:
                continue
            key = (day["date"], run["code"])
            minute = cache.execute("SELECT previous_close,points_json,status,source FROM sessions WHERE date=? AND code=?", key).fetchone() if "sessions" in tables else None
            history = None
            if "seven_minutes" in tables and (not minute or minute[2] != "ok"):
                history = cache.execute("SELECT previous_close,points_json,interval FROM seven_minutes WHERE date=? AND code=?", key).fetchone()
            if minute and (minute[2] == "ok" or not history):
                day.update(previous_close=minute[0], points=[[p["slot"], p["price"]] for p in json.loads(minute[1])],
                           status=minute[2], minute_source=minute[3])
            elif history:
                interval = history[2]
                day.update(previous_close=history[0], points=json.loads(history[1]), status="ok", interval=interval,
                           minute_source="公开 1 分钟行情" if interval == 1 else "BaoStock 5 分钟行情")
            opening = openings.get(key)
            if (opening and day.get("points") and day["points"][0][0] > 0
                    and abs(opening[1] - day["previous_close"]) <= max(0.02, opening[1] * 0.0005)
                    and day["points"][-1][0] == 240
                    and abs(opening[2] - day["points"][-1][1]) <= max(0.02, opening[2] * 0.0005)):
                day.update(open_price=opening[0], opening_source=opening[3])
            if (include_changes or day.get("terminal") == "unsealed") and day.get("status") == "ok" and day.get("points"):
                day["pct_change"] = round((day["points"][-1][1] / day["previous_close"] - 1) * 100, 2)


def charts(archive_path, keys):
    """Read a viewport of archived minutes. This endpoint never schedules collection."""
    entries = keys.split(",")
    if len(entries) > 200:
        raise ValueError("一次最多读取 200 个股票日")
    runs = {}
    prices = {}
    for key in dict.fromkeys(entries):
        code, _, day = key.partition(":")
        if not re.fullmatch(r"[0-9]{6}", code):
            raise ValueError("请输入六位股票代码")
        record = {"date": intraday.validate_day(day)}
        runs.setdefault(code, {"code": code, "days": []})["days"].append(record)
        prices[key] = record
    path = intraday.store_path(archive_path)
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as cache:
            cache.execute("BEGIN")
            _attach_prices(cache, runs.values(), min(row["date"] for row in prices.values()), include_changes=True)
    return {"charts": prices}


def view(archive_path, *, exclude_st=True, exclude_gem=True, exclude_bse=True, include_notes=True, summary=False):
    path = intraday.store_path(archive_path)
    cached = closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) if path.is_file() else nullcontext()
    with closing(db.connect_initialized(archive_path)) as archive, cached as cache:
        archive.execute("BEGIN")
        if cache:
            cache.execute("BEGIN")
        runs, unchecked = archive_runs(archive, cache)
        yearly_sealed = {first["date"][:4]: set() for run in runs if (first := run["days"][0])}
        runs = [run for run in runs
                if (not exclude_st or not db.is_st_name(run["name"]))
                and (not exclude_gem or not run["code"].startswith(("300", "301")))
                and (not exclude_bse or db.market_for(run["code"]) != "北交所")]
        db.enrich_industries(archive, runs)
        board_types = [dict.fromkeys(("one_price", "t_shape", "intraday", "broken", "unknown", "opened"), 0) for _ in range(7)]
        board_types_by_year = {year: [counts.copy() for counts in board_types] for year in yearly_sealed}
        if not summary:
            _attach_prices(cache, runs)
        for run in runs:
            run["initials"] = db.stock_initials(run["name"])
            summaries = [board_types]
            if first := run["days"][0]:
                year = first["date"][:4]
                summaries.append(board_types_by_year[year])
                if run["outcome"] != "broken":
                    yearly_sealed[year].add(run["code"])
            for board, day in enumerate(run["days"]):
                if board < 7:
                    kind = board_type(day, broken=board == 6 and run["outcome"] == "broken")
                    opened = kind == "broken" or (day and (day.get("open_times") or 0) > 0)
                    for counts in summaries:
                        counts[board][kind] += 1
                        if opened:
                            counts[board]["opened"] += 1
                if summary and day:
                    run["days"][board] = {k: day[k] for k in ("date", "boards", "close", "pct_change", "open_times", "terminal") if k in day}
            if not include_notes:
                run.pop("note")
    return {**({"charts_deferred": True} if summary else {}),
            "rows": runs, "total": len(runs), "board_types": board_types, "board_types_by_year": board_types_by_year,
            "unchecked_dates": len(unchecked),
            "yearly_sealed": {year: len(codes) for year, codes in yearly_sealed.items()}}


def checked_prices(day, points, interval, *, reference=None):
    close = day.get("close")
    if ([point[0] for point in points] != list(range(interval, 241, interval))
            or (close is not None and abs(points[-1][1] - close) > max(0.02, close * 0.0005))):
        raise ValueError("分时不完整或收盘价不一致")
    previous = (intraday.previous_close(day) if close is not None and reference is None
                else intraday.number(reference, positive=True))
    return day["date"], day["code"], previous, json.dumps(points, separators=(",", ":")), interval


def checked_tdx_prices(day, series, *, reference=None):
    if series.code != day["code"] or not series.trading_date or series.trading_date.isoformat() != day["date"]:
        raise ValueError("行情日期或代码不一致")
    if day.get("close") is None:
        if not any(point.volume > 0 for point in series.points):
            raise ValueError("缺少当日成交记录")
        reference = series.prev_close
    points = [[intraday.session_slot(p.time_label), intraday.number(p.price, positive=True)] for p in series.points]
    return checked_prices(day, points, 1, reference=reference)


def opening_record(day, opening, previous, close, source):
    opening = intraday.number(opening, positive=True)
    previous = intraday.number(previous, positive=True)
    close = intraday.number(close, positive=True)
    if (abs(close - day["points"][-1][1]) > max(0.02, close * 0.0005)
            or abs(previous - day["previous_close"]) > max(0.02, previous * 0.0005)):
        return None
    return day["date"], day["code"], opening, previous, close, source, db.now_iso()


def checked_openings(series, days):
    if series.code != days[0]["code"] or series.period_name != "day" or series.adjust_mode != "none":
        raise ValueError("开盘行情代码、周期或复权口径不一致")
    bars = {bar.time.date().isoformat(): bar for bar in series.bars}
    rows = []
    for day in days:
        bar = bars.get(day["date"])
        if bar is None or bar.volume_wire_value <= 0 or bar.last_close_price_milli is None:
            continue
        if bar.low <= bar.open <= bar.high:
            row = opening_record(day, bar.open, bar.last_close_price_milli / 1000, bar.close, "通达信不复权日行情")
            if row:
                rows.append(row)
    return rows


def baostock_openings(grouped):
    with baostock_session() as baostock:
        for code, days in grouped.items():
            symbol = ("sh." if code.startswith("6") else "sz.") + code
            wanted = {day["date"]: day for day in days}
            result = baostock.query_history_k_data_plus(symbol, "date,code,open,high,low,close,preclose,tradestatus",
                        start_date=min(wanted), end_date=max(wanted), frequency="d", adjustflag="3")
            if result.error_code != "0":
                print(f"777 开盘价 {code}: {result.error_msg}", flush=True)
                continue
            for values in result.data:
                trade_date, row_symbol, opening, high, low, close, previous, traded = values
                if trade_date not in wanted or row_symbol != symbol or traded != "1":
                    continue
                try:
                    opening = intraday.number(opening, positive=True)
                    if not float(low) <= opening <= float(high):
                        raise ValueError("开盘价超出当日价格范围")
                    row = opening_record(wanted[trade_date], opening, previous, close, "BaoStock 不复权日行情")
                    if row:
                        yield [row]
                except (ValueError, TypeError) as exc:
                    print(f"777 开盘价 {trade_date} {code}: {exc}", flush=True)


def collect_openings(archive_path, *, recent=False, five_minute=False, runs=None):
    """Keep the independently dated opening price without altering cached minute samples."""

    since = (datetime.now(db.TZ).date() - timedelta(days=14)).isoformat() if recent else ""
    with closing(db.connect(archive_path)) as archive, closing(intraday.connect(intraday.store_path(archive_path))) as cache:
        if runs is None:
            runs, _ = archive_runs(archive, cache, since=since)
        _attach_prices(cache, runs, since)
        calendar = sorted(set(db.get_settings(archive).get("calendar_dates") or []) |
                          {row[0] for row in archive.execute("SELECT date FROM days WHERE status='ok'")})
    indices = {day: i for i, day in enumerate(calendar)}
    pending = {(day["date"], run["code"]): day for run in runs for day in run["days"]
               if day and day["date"] >= since and day.get("points") and day["points"][0][0] > 0
               and day["points"][-1][0] == 240 and not day.get("open_price")}
    grouped = {}
    for day in pending.values():
        grouped.setdefault(day["code"], []).append(day)
    print(f"777 待补开盘价 {len(pending)} 个股票日", flush=True)
    if not pending:
        return

    def save(rows):
        saved = 0
        with closing(intraday.connect(intraday.store_path(archive_path))) as cache:
            for batch in rows:
                with cache:
                    cache.executemany("INSERT INTO seven_openings VALUES (?,?,?,?,?,?,?) ON CONFLICT(date,code) DO UPDATE SET "
                                      "open_price=excluded.open_price,previous_close=excluded.previous_close,close=excluded.close,"
                                      "source=excluded.source,fetched_at=excluded.fetched_at", batch)
                saved += len(batch)
        print(f"777 开盘价已补 {saved}/{len(pending)}", flush=True)

    save(baostock_openings(grouped))


def five_minute_prices(days, cache):
    with baostock_session() as baostock:
        for day in days:
            code, trade_date = day["code"], day["date"]
            symbol = ("sh." if code.startswith("6") else "sz.") + code
            try:
                reference = None
                if day.get("close") is None:
                    daily = baostock.query_history_k_data_plus(symbol, "date,code,close,preclose,tradestatus",
                                start_date=trade_date,
                                end_date=(date.fromisoformat(trade_date) + timedelta(days=30)).isoformat(),
                                frequency="d", adjustflag="3")
                    if daily.error_code != "0" or not daily.next():
                        raise ValueError("缺少日行情")
                    row_date, row_symbol, close, previous, traded = daily.get_row_data()
                    if row_date != trade_date or row_symbol != symbol:
                        raise ValueError("交易日期或代码不一致")
                    if traded == "0":
                        halted = [(trade_date, code)]
                        while daily.next():
                            row_date, row_symbol, _, _, traded = daily.get_row_data()
                            if row_symbol != symbol or traded != "0":
                                break
                            halted.append((row_date, code))
                        with cache:
                            cache.executemany("INSERT OR IGNORE INTO seven_halts VALUES (?,?)", halted)
                        continue
                    if traded != "1":
                        raise ValueError("交易状态不明")
                    day = {**day, "close": intraday.number(close, positive=True)}
                    reference = intraday.number(previous, positive=True)
                result = baostock.query_history_k_data_plus(symbol, "date,time,code,close",
                            start_date=trade_date, end_date=trade_date, frequency="5", adjustflag="3")
                if result.error_code != "0":
                    raise ValueError(result.error_msg)
                points = []
                while result.next():
                    row_date, stamp, row_symbol, price = result.get_row_data()
                    if row_date != trade_date or row_symbol != symbol:
                        raise ValueError("行情日期或代码不一致")
                    points.append([intraday.session_slot(f"{stamp[8:10]}:{stamp[10:12]}"), intraday.number(price, positive=True)])
                yield checked_prices(day, points, 5, reference=reference)
            except (ValueError, TypeError) as exc:
                print(f"777 5分钟 {trade_date} {code}: {exc}", flush=True)


def collect(archive_path, *, recent=False, five_minute=False):
    """Refresh candidate break dates and only fetch minute charts for qualifying runs."""
    import requests

    since = (datetime.now(db.TZ).date() - timedelta(days=14)).isoformat() if recent else None

    def broken(day):
        try:
            fetch_broken_pool(archive_path, day)
        except (requests.RequestException, ProviderError, ValueError, TypeError, KeyError) as exc:
            print(f"777 破板池 {day}: {exc}", flush=True)

    with closing(db.connect(archive_path)) as archive, closing(intraday.connect(intraday.store_path(archive_path))) as cache:
        runs, unchecked = archive_runs(archive, cache, since=since)
        if unchecked:
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(broken, sorted(unchecked, reverse=True)))
            runs, unchecked = archive_runs(archive, cache, since=since)
        if not runs:
            return
        ready = {tuple(row) for row in cache.execute("SELECT date,code FROM seven_minutes WHERE interval<=? "
                     "UNION SELECT date,code FROM sessions WHERE status='ok'", (5 if five_minute else 1,))}
        pending = {(day["date"], day["code"]): day for run in runs for day in run["days"]
                   if day is not None and (not since or run["date"] >= since or day["date"] >= since)
                   and (day["date"], day["code"]) not in ready}
        print(f"777 周期 {len(runs)}，待核对破板日期 {len(unchecked)}，待补分时 {len(pending)}", flush=True)
        if not pending:
            collect_openings(archive_path, recent=recent, five_minute=five_minute, runs=runs)
            return

        def save(rows):
            saved = 0
            for row in rows:
                if row:
                    with cache:
                        cache.execute("INSERT INTO seven_minutes VALUES (?,?,?,?,?) ON CONFLICT(date,code) DO UPDATE SET "
                                      "previous_close=excluded.previous_close, points_json=excluded.points_json, interval=excluded.interval "
                                      "WHERE excluded.interval < seven_minutes.interval", row)
                    saved += 1
            print(f"777 分时已补 {saved}/{len(pending)}", flush=True)
            collect_openings(archive_path, recent=recent, five_minute=five_minute, runs=runs)

        if five_minute:
            save(five_minute_prices(pending.values(), cache))
            return

        import tdx_minutes
        raw_dir = Path(archive_path).resolve().parent / "intraday_raw"

        def fetch(day):
            code, trade_date = day["code"], day["date"]
            symbol = intraday.stock_symbol(code)
            try:
                payload, _ = fetch_json(intraday.TENCENT_URL, {"code": symbol}, raw_dir, f"seven_{code}")
                points = intraday.normalize_tencent(payload, day)
                if day.get("close") is None and not any(point["volume"] > 0 for point in points):
                    raise ValueError("缺少当日成交记录")
                reference = tencent_reference(payload, symbol, trade_date)[0] if day.get("close") is None else None
                prices = [[intraday.session_slot(point["time"]), intraday.number(point["price"], positive=True)]
                          for point in points]
                return checked_prices(day, [point for point in prices if point[0] > 0], 1, reference=reference)
            except (requests.RequestException, ProviderError, ValueError, TypeError, KeyError) as exc:
                print(f"777 腾讯分时 {trade_date} {code}: {exc}", flush=True)
            try:
                return checked_tdx_prices(day, tdx_minutes.minute_history(symbol, trade_date))
            except (OSError, ValueError) as exc:
                print(f"777 通达信分时 {trade_date} {code}: {exc}", flush=True)
                return None

        with ThreadPoolExecutor(max_workers=3) as pool:
            save(pool.map(fetch, pending.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="补采 777 模块所需的公开历史分时")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--five-minute", action="store_true", help="用 BaoStock 的 5 分钟行情补齐缺图")
    parser.add_argument("--openings", action="store_true", help="核对并补齐历史开盘价")
    args = parser.parse_args()
    path = args.db or db.local_db_path()
    if args.openings:
        collect_openings(path, five_minute=args.five_minute)
    else:
        collect(path, five_minute=args.five_minute)

"""Local, auditable minute archive. Browsing never makes upstream requests."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, time
import json
import math
from pathlib import Path
import re
import sqlite3

import database as db
import live_pool
import seven_revisions

EASTMONEY_URL = "https://push2his.eastmoney.com/api/qt/stock/trends2/get"
TENCENT_URL = "https://web.ifzq.gtimg.cn/appstock/app/day/query"
TDX_MINUTE_GRID = "tdx_interval_end"
TDX_MINUTE_SOURCE = "通达信一分钟 K 线"
CLOSE_RECHECK = "15:05:00"
SCOPE = "沪深 A 股主板及创业板。按所选交易日的证券简称筛除 ST、*ST，无当日记录时使用目录简称。未缓存个股选中后按需采集。"


def store_path(archive_path):
    return Path(archive_path).resolve().parent / "intraday.sqlite3"


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
            date TEXT NOT NULL, code TEXT NOT NULL, source TEXT NOT NULL,
            status TEXT NOT NULL, note TEXT NOT NULL, fetched_at TEXT NOT NULL,
            raw_path TEXT NOT NULL, previous_close REAL NOT NULL,
            points_json TEXT NOT NULL, PRIMARY KEY(date,code)
        );
        CREATE INDEX IF NOT EXISTS sessions_overview ON sessions(date,code,status,source,json_array_length(points_json));
        CREATE TABLE IF NOT EXISTS attempts (
            date TEXT NOT NULL, code TEXT NOT NULL, checked_at TEXT NOT NULL,
            error TEXT NOT NULL, PRIMARY KEY(date,code)
        );
        CREATE TABLE IF NOT EXISTS universe (
            code TEXT PRIMARY KEY, name TEXT NOT NULL, market TEXT NOT NULL,
            source TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS universe_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sector_cache (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS session_context (
            date TEXT NOT NULL, code TEXT NOT NULL, stock_json TEXT NOT NULL,
            reference_basis TEXT NOT NULL, PRIMARY KEY(date,code)
        );
        CREATE TABLE IF NOT EXISTS auctions (
            date TEXT NOT NULL, code TEXT NOT NULL, status TEXT NOT NULL,
            points_json TEXT NOT NULL, note TEXT NOT NULL, source TEXT NOT NULL,
            fetched_at TEXT NOT NULL, raw_path TEXT NOT NULL, PRIMARY KEY(date,code)
        );
        CREATE TABLE IF NOT EXISTS seal_times (
            date TEXT PRIMARY KEY, stocks_json TEXT NOT NULL, source TEXT NOT NULL,
            fetched_at TEXT NOT NULL, raw_path TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS free_float_snapshots (
            stats_date TEXT PRIMARY KEY, shares_json TEXT NOT NULL,
            source TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS free_float_history (
            date TEXT PRIMARY KEY, shares_json TEXT NOT NULL,
            fetched_at TEXT NOT NULL, note TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS broken_pools (
            date TEXT PRIMARY KEY, stocks_json TEXT NOT NULL, source TEXT NOT NULL,
            fetched_at TEXT NOT NULL, raw_path TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS broken_detail_fallbacks (
            date TEXT PRIMARY KEY, stocks_json TEXT NOT NULL, source TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS seven_minutes (
            date TEXT NOT NULL, code TEXT NOT NULL, previous_close REAL NOT NULL,
            points_json TEXT NOT NULL, interval INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(date,code)
        );
        CREATE TABLE IF NOT EXISTS seven_halts (
            date TEXT NOT NULL, code TEXT NOT NULL, PRIMARY KEY(date,code)
        );
        CREATE TABLE IF NOT EXISTS seven_openings (
            date TEXT NOT NULL, code TEXT NOT NULL, open_price REAL NOT NULL,
            previous_close REAL NOT NULL, close REAL NOT NULL, source TEXT NOT NULL,
            fetched_at TEXT NOT NULL, PRIMARY KEY(date,code)
        );
    """)
    seven_revisions.install(conn, minute=True)
    return conn


def validate_day(day):
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("日期格式应为 YYYY-MM-DD")
    return day


def session_slot(value):
    """Compress lunch while retaining actual timestamps; no synthetic bars."""
    if not re.fullmatch(r"\d{2}:\d{2}", value):
        raise ValueError("分钟时间格式错误")
    hour, minute = map(int, value.split(":"))
    if hour > 23 or minute > 59:
        raise ValueError("分钟时间无效")
    total = hour * 60 + minute
    if 570 <= total <= 690:
        return total - 570
    if 780 <= total <= 900:
        return total - 660
    return None


def number(value, *, positive=False):
    if isinstance(value, bool):
        raise ValueError("行情数值无效")
    result = float(value)
    if not math.isfinite(result) or result < 0 or (positive and result <= 0):
        raise ValueError("行情数值必须有限且非负，价格必须大于零")
    return result


def previous_close(event):
    if event.get("previous_close") is not None:
        return number(event["previous_close"], positive=True)
    close = number(event["close"], positive=True)
    change = float(event["pct_change"])
    if not math.isfinite(change) or change <= -100:
        raise ValueError("涨停池缺少有效昨收计算字段")
    # Eastmoney's top-level preClose belongs to its latest session, not every
    # historical day. Derive each day's reference from that day's closing pool.
    return round(close / (1 + change / 100), 2)


def validate_points(points, event):
    # A feed may label its next, unfinished bucket 15:00 before the closing match.
    if points and points[-1]["time"] == "15:00":
        now = datetime.now(db.TZ)
        if now.hour < 15 and now.date().isoformat() == event["date"]:
            points.pop()
    if not points:
        raise ValueError("来源未返回该交易日的分时数据")
    times, slots = set(), set()
    for point in points:
        slot = session_slot(point["time"])
        if slot is None or point["time"] in times:
            raise ValueError("存在重复或非交易时段的分钟数据")
        if times and point["time"] <= max(times):
            raise ValueError("分钟数据未按时间递增")
        times.add(point["time"])
        slots.add(slot)
        point["price"] = number(point["price"], positive=True)
        for field in ("low", "high"):
            if field in point:
                point[field] = number(point[field], positive=True)
        if not point.get("low", point["price"]) <= point["price"] <= point.get("high", point["price"]):
            raise ValueError("分钟收价超出当分钟高低价范围")
        point["volume"] = number(point["volume"])
        point["amount"] = number(point["amount"])
        if point.get("average") is not None:
            point["average"] = number(point["average"], positive=True)
        point["slot"] = slot
    intervals = event.get("minute_grid") == TDX_MINUTE_GRID
    close = number(event["close"], positive=True) if event.get("close") else None
    if close and points[-1]["time"] == "15:00":
        price = points[-1]["price"]
        wrong_price = round(price * 100) != round(close * 100) if intervals else abs(price - close) > max(0.02, close * 0.0005)
        if wrong_price:
            raise ValueError("分时收盘价与当日涨停池收盘价不一致")
    if intervals and {"09:30", "13:00"} & times:
        raise ValueError("通达信一分钟 K 线的时刻必须是交易分钟结束时间")
    missing = len(set(range(1 if intervals else 0, 241)) - slots)
    status = "ok" if not missing else "partial"
    if missing:
        note = f"缺少 {missing} 个交易分钟，按实际返回展示，未补造数据"
    elif intervals:
        note = "通达信已覆盖 240 根一分钟 K 线，按分钟结束时间展示"
    else:
        note = "241 个交易分钟已覆盖"
    return status, note


def tencent_rounded_opening(source, point, match):
    """Tencent reports the opening match in whole lots and its value to the yuan."""
    return (source == "腾讯财经分时" and point["time"] == "09:30"
            and point["price"] == match["price"] and point["volume"] > 0 and point["volume"] % 100 == 0
            and 0 < abs(match["volume"] - point["volume"]) < 100
            and abs(point["amount"] - round(point["price"] * point["volume"], 2)) <= .5)


def tdx_opening_overlap(point, match):
    """Confirm that a separately displayed opening match is part of the first interval."""
    return (point["time"] == "09:31" and point.get("open_price") is not None
            and round(point["open_price"] * 100) == round(match["price"] * 100)
            and point["volume"] >= match["volume"] and point["amount"] + .1 >= match["amount"])


def normalize_eastmoney(payload, event):
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or payload.get("rc") != 0 or not isinstance(data, dict) or data.get("code") != event["code"]:
        raise ValueError("东方财富返回状态或股票代码不一致")
    points = []
    for raw in data.get("trends", []):
        cells = raw.split(",")
        if len(cells) != 8:
            raise ValueError("东方财富分时字段数量异常")
        stamp = datetime.strptime(cells[0], "%Y-%m-%d %H:%M")
        if stamp.date().isoformat() != event["date"]:
            continue
        clock = stamp.strftime("%H:%M")
        if session_slot(clock) is None:
            continue
        points.append({"time": clock, "price": cells[2], "volume": number(cells[5]) * 100,
                       "amount": cells[6], "average": cells[7] if float(cells[7]) > 0 else None})
    return points


def stock_symbol(code):
    prefix = "sh" if code.startswith("6") else "bj" if code.startswith(("4", "8", "92")) else "sz"
    return prefix + code


def normalize_tencent(payload, event):
    symbol = stock_symbol(event["code"])
    if not isinstance(payload, dict) or payload.get("code") != 0 or symbol not in payload.get("data", {}):
        raise ValueError("腾讯返回状态或股票代码不一致")
    data = payload["data"][symbol]
    days = data.get("data", [])
    day = next((item for item in days if item.get("date") == event["date"].replace("-", "")), None)
    if day is None:
        available = sorted({item["date"] for item in days if isinstance(item, dict) and re.fullmatch(r"\d{8}", str(item.get("date", "")))})
        coverage = f"；本次返回 {available[0][:4]}-{available[0][4:6]}-{available[0][6:]} 至 {available[-1][:4]}-{available[-1][4:6]}-{available[-1][6:]}" if available else ""
        raise ValueError(f"免费分时来源未提供 {event['date']} 的分钟数据{coverage}")
    points, last_volume, last_amount = [], 0, 0
    for raw in day.get("data", []):
        cells = raw.split()
        if len(cells) != 4 or not re.fullmatch(r"\d{4}", cells[0]):
            raise ValueError("腾讯分时字段异常")
        clock = cells[0][:2] + ":" + cells[0][2:]
        if session_slot(clock) is None:
            continue
        volume, amount = number(cells[2]) * 100, number(cells[3])
        if volume < last_volume or amount < last_amount:
            raise ValueError("腾讯累计成交量额出现倒退")
        points.append({"time": clock, "price": cells[1], "volume": volume - last_volume,
                       "amount": amount - last_amount, "average": amount / volume if volume else None})
        last_volume, last_amount = volume, amount
    # The quote may still be pre-close even when the response arrived after 15:00.
    # It only describes its own date. After-hours trades can change the quote's total volume.
    quote = data.get("qt", {}).get(symbol, [])
    stamp = str(quote[30]) if len(quote) > 30 else ""
    if points and points[-1]["time"] == "15:00" and stamp[:8] == day["date"] and re.fullmatch(r"\d{14}", stamp):
        clock = stamp[8:]
        if (clock < "150000" or (quote[3] and number(quote[3]) != number(points[-1]["price"]))
                or (clock < "150500" and quote[6] and number(quote[6]) * 100 != last_volume)):
            points.pop()
    return points


def save_session(conn, event, points, source, raw_path):
    status, note = validate_points(points, event)
    prior = conn.execute("SELECT status,points_json,fetched_at FROM sessions WHERE date=? AND code=?", (event["date"], event["code"])).fetchone()
    if prior and prior["status"] == "ok" and status != "ok":
        return False
    # A complete session can label the lunch boundary 11:30 instead of 13:00.
    stamp = db.now_iso()
    cutoff = f"{event['date']}T{CLOSE_RECHECK}"
    if prior and (status != "ok" or prior["status"] == "ok" and not prior["fetched_at"] < cutoff <= stamp):
        prior_times = {p["time"] for p in json.loads(prior["points_json"])}
        if not prior_times.issubset({p["time"] for p in points}):
            return False
    with conn:
        conn.execute("""INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(date,code) DO UPDATE SET
            source=excluded.source,status=excluded.status,note=excluded.note,fetched_at=excluded.fetched_at,
            raw_path=excluded.raw_path,previous_close=excluded.previous_close,points_json=excluded.points_json""",
            (event["date"], event["code"], source, status, note, stamp, str(raw_path),
             previous_close(event), json.dumps(points, ensure_ascii=False, allow_nan=False)))
        conn.execute("DELETE FROM attempts WHERE date=? AND code=?", (event["date"], event["code"]))
        conn.execute("INSERT INTO session_context VALUES (?,?,?,?) ON CONFLICT(date,code) DO UPDATE SET stock_json=excluded.stock_json,reference_basis=excluded.reference_basis",
                     (event["date"], event["code"], json.dumps(event, ensure_ascii=False, allow_nan=False), event.get("reference_basis", "当日收盘价和涨幅推算")))
    return True


def save_error(conn, day, code, message):
    with conn:
        conn.execute("INSERT INTO attempts VALUES (?,?,?,?) ON CONFLICT(date,code) DO UPDATE SET checked_at=excluded.checked_at,error=excluded.error",
                     (day, code, db.now_iso(), str(message)))


def _cached(archive_path, *, day=None, code=None, detail=False):
    path = store_path(archive_path)
    if not path.is_file():
        return {}, {}
    # Read-only: visitors never create a cache, start collection or alter data.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        where, params = [], []
        for field, value in (("date", day), ("code", code)):
            if value is not None:
                where.append(f"{field}=?")
                params.append(value)
        clause = " WHERE " + " AND ".join(where) if where else ""
        fields = "*" if detail else "date,code,status,source,json_array_length(points_json) AS point_count"
        sessions = {(r["date"], r["code"]): dict(r) for r in conn.execute(f"SELECT {fields} FROM sessions" + clause, params)}
        errors = {(r["date"], r["code"]): r["error"] for r in conn.execute("SELECT * FROM attempts" + clause, params)}
    return sessions, errors


def is_mainboard(code):
    return bool(re.fullmatch(r"(?:00|60)\d{4}", str(code)))


def in_stock_picker(code):
    return is_mainboard(code) or bool(re.fullmatch(r"(?:300|301)[0-9]{3}", str(code)))


def catalog(archive_path, *, code=None):
    path = store_path(archive_path)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='universe'").fetchone():
            return []
        if code is not None:
            return [dict(row) for row in conn.execute("SELECT * FROM universe WHERE code=?", (code,))]
        return [dict(row) for row in conn.execute("SELECT * FROM universe ORDER BY code")]


def auction_view(archive_path, day, code):
    missing = {"status": "unchecked", "points": [], "note": "尚未核查开盘竞价数据"}
    path = store_path(archive_path)
    if not path.is_file():
        return missing
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='auctions'").fetchone():
            return missing
        row = conn.execute("SELECT * FROM auctions WHERE date=? AND code=?", (day, code)).fetchone()
        if row is None:
            return missing
        result = dict(row)
        result["points"] = json.loads(result.pop("points_json"))
        # Older versions used "unavailable" for both a verified empty response
        # and a failed request. Only a completed request saves the raw response.
        raw = result.pop("raw_path", None)
        if result["status"] == "failed" or (result["status"] == "unavailable" and result["fetched_at"] and not raw):
            result.update(status="unavailable", retryable=True)
        return result


def trading_dates(conn, *, include_live=False):
    """Reuse the project's verified calendar without fetching any minute data."""
    known = set(db.get_settings(conn).get("calendar_dates") or [])
    known.update(row[0] for row in conn.execute("SELECT date FROM days WHERE status='ok'"))
    if include_live:
        known.update(live_pool.metadata(conn)["dates"])
    today = datetime.now(db.TZ).date().isoformat()
    return sorted((day for day in known if isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and day <= today), reverse=True)


def is_trading_day(conn, day, *, include_live=False):
    """Check the selected date without building the full picker on each stock change."""
    if day > datetime.now(db.TZ).date().isoformat():
        return False
    if conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (day,)).fetchone():
        return True
    if day in (db.get_settings(conn).get("calendar_dates") or []):
        return True
    return include_live and day in live_pool.metadata(conn)["dates"]


def broken_pool_view(archive_path, day, *, include_fallback=False):
    result = {"rows": [], "source": None, "fetched_at": None, "needs_collection": bool(day)}
    path = store_path(archive_path)
    if not day or not path.is_file():
        return result
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('broken_pools','broken_detail_fallbacks')")}
        row = None
        if "broken_pools" in tables:
            row = conn.execute("SELECT * FROM broken_pools WHERE date=?", (day,)).fetchone()
        # Only search and minute views can use a fallback. A verified primary close always wins.
        close = f"{day}T15:00:00"
        if include_fallback and "broken_detail_fallbacks" in tables and (not row or row["fetched_at"] < close):
            backup = conn.execute("SELECT * FROM broken_detail_fallbacks WHERE date=?", (day,)).fetchone()
            if backup and (not row or backup["fetched_at"] > row["fetched_at"]):
                row = backup
    if row:
        stamp = row["fetched_at"]
        now = db.now_iso()
        due = live_pool.minute_refresh_due(day, stamp, now=datetime.fromisoformat(now))
        result.update(rows=json.loads(row["stocks_json"]), source=row["source"], fetched_at=stamp,
                      needs_collection=due or (include_fallback and stamp < close <= now))
    return result


def minute_broken_pool(archive_path, day):
    """Match search without treating a pre-close quote as a verified close."""
    pool = broken_pool_view(archive_path, day, include_fallback=True)
    if day and (pool["fetched_at"] or "") < f"{day}T15:00:00" <= db.now_iso():
        for row in pool["rows"]:
            row["close"] = row["pct_change"] = None
    return pool


def halted_codes(conn, day):
    return {row[0] for row in conn.execute(
        "SELECT code FROM suspension_records WHERE date=? AND full_day=1 "
        "UNION SELECT code FROM verified_suspension_days WHERE date=?", (day, day))}


def overview(archive_path, day=None, *, include_live=False, picker=False):
    if day:
        validate_day(day)
    universe = catalog(archive_path)
    with closing(db.connect(archive_path)) as conn:
        dates = trading_dates(conn, include_live=include_live)
        if day and day not in dates:
            raise ValueError("该日期不在项目已知交易日历中，请选择交易日")
        selected = day or (dates[0] if dates else None)
        events = {r["code"]: dict(r) for r in conn.execute("SELECT date,code,name,boards,close,pct_change,first_time,last_time,open_times,market,industry FROM events WHERE date=?", (selected,))}
        snapshot = live_pool.snapshot(conn, selected) if include_live else None
        if snapshot:
            events = {r["code"]: dict(r) for r in snapshot["records"]}
        if events:
            import intraday_timeline
            intraday_timeline.enrich_seal_times(archive_path, selected, events.values())
        members = {r["code"]: {"date": selected, "boards": 0, "industry": None,
                               **{k: r[k] for k in ("code", "name", "market")}}
                   for r in universe} if selected else {}
        for code, event in events.items():
            if in_stock_picker(code):
                members[code] = {**members.get(code, {}), **event}
        rows = [r for r in members.values() if not db.is_st_name(r["name"])]
        # The picker only lists symbols. The selected chart already returns its full profile.
        if not picker:
            for start in range(0, len(rows), 500):
                db.enrich_industries(conn, rows[start:start + 500])
        halted = halted_codes(conn, selected)
        pool = conn.execute("SELECT status,source FROM days WHERE date=?", (selected,)).fetchone()
    sessions, errors = _cached(archive_path, day=selected) if selected else ({}, {})
    broken = minute_broken_pool(archive_path, selected)
    broken_stocks = {row["code"]: row for row in broken["rows"]}
    for row in rows:
        if not row["boards"] and row["code"] in broken_stocks:
            row.update(broken_stocks[row["code"]])
        row["stock_type"] = "limit_up" if row["boards"] else "broken" if row["code"] in broken_stocks else "mainboard"
        cached = sessions.get((selected, row["code"]))
        row["initials"] = db.stock_initials(row["name"])
        row.update(status="halted" if row["code"] in halted else cached["status"] if cached else "missing",
                   point_count=cached["point_count"] if cached else 0,
                   source=cached["source"] if cached else None, error=errors.get((selected, row["code"]), ""))
    return {"date": selected, "dates": dates, "rows": rows, "total": len(rows),
            "halted": sum(r["status"] == "halted" for r in rows),
            "ready": sum(r["status"] == "ok" for r in rows), "partial": sum(r["status"] == "partial" for r in rows),
            "missing": sum(r["status"] == "missing" for r in rows), "scope_note": SCOPE if universe else "股票目录尚未同步，当前仅展示本地已收录的非 ST 主板及创业板个股。",
            "provisional": bool(snapshot),
            "broken_pool": {key: value for key, value in broken.items() if key != "rows"},
            "catalog_complete": bool(universe), "catalog_fetched_at": universe[0]["fetched_at"] if universe else None,
            "pool_status": "provisional" if snapshot else pool["status"] if pool else "missing", "pool_source": snapshot["source"] if snapshot else pool["source"] if pool else None}


def stock_view(archive_path, day, code, *, include_live=False, cached_match=False):
    validate_day(day)
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    member = next(iter(catalog(archive_path, code=code)), None)
    if cached_match:
        path = store_path(archive_path)
        if path.is_file():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='session_context'").fetchone():
                    context = conn.execute("SELECT stock_json FROM session_context WHERE date=? AND code=?", (day, code)).fetchone()
                    if context:
                        member = json.loads(context[0])
    with closing(db.connect(archive_path)) as conn:
        if not is_trading_day(conn, day, include_live=include_live):
            raise ValueError("该日期不在项目已知交易日历中，请选择交易日")
        row = conn.execute("SELECT date,code,name,boards,close,pct_change,first_time,last_time,open_times,industry FROM events WHERE date=? AND code=?", (day, code)).fetchone()
        snapshot = live_pool.snapshot(conn, day) if include_live else None
        if snapshot:
            row = next((dict(r) for r in snapshot["records"] if r["code"] == code), None)
        if row is None:
            if member:
                row = {"date": day, "boards": member.get("boards", 0), "industry": None, **{k: member[k] for k in ("code", "name", "market")}}
        if row is not None:
            row = dict(row)
            if not cached_match and db.is_st_name(row["name"]):
                raise ValueError("分时数据已剔除 ST、*ST 股票")
            halted = code in halted_codes(conn, day)
            db.enrich_industries(conn, [row])
            row["initials"] = db.stock_initials(row["name"])
            row["blacklisted"] = conn.execute("SELECT 1 FROM stock_blacklist WHERE code=?", (code,)).fetchone() is not None
    if row is None:
        raise ValueError("该股票不在分时股票目录或本地分时档案中")
    broken = next((stock for stock in minute_broken_pool(archive_path, day)["rows"] if stock["code"] == code), None)
    if not row["boards"] and broken:
        row.update(broken)
    row["stock_type"] = "limit_up" if row["boards"] else "broken" if broken else "mainboard"
    if row["boards"]:
        import intraday_timeline
        intraday_timeline.enrich_seal_times(archive_path, day, [row])
    sessions, errors = _cached(archive_path, day=day, code=code, detail=True)
    cached = sessions.get((day, code))
    if cached_match and not cached:
        raise ValueError("该股票在所选日期的匹配分时已不可用")
    result = {"date": day, "stock": dict(row), "status": "missing", "points": [], "note": errors.get((day, code), "该股票当日分时尚未采集")}
    if cached:
        result.update(status=cached["status"], points=json.loads(cached["points_json"]), note=cached["note"],
                      previous_close=cached["previous_close"], source=cached["source"], fetched_at=cached["fetched_at"])
    result["reference_basis"] = "当日收盘价和涨幅推算"
    if cached or errors:
        path = store_path(archive_path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            attempt = conn.execute("SELECT checked_at FROM attempts WHERE date=? AND code=?", (day, code)).fetchone()
            result["refresh_checked_at"] = max(result.get("fetched_at", ""), attempt[0] if attempt else "")
            if cached and conn.execute("SELECT 1 FROM sqlite_master WHERE name='session_context'").fetchone():
                context = conn.execute("SELECT reference_basis,json_extract(stock_json,'$.minute_grid') FROM session_context WHERE date=? AND code=?", (day, code)).fetchone()
                if context:
                    result["reference_basis"] = context[0]
                    if context[1]:
                        result["minute_grid"] = context[1]
    result["auction"] = auction_view(archive_path, day, code)
    matches = result["auction"]["points"]
    if result["points"] and matches and tencent_rounded_opening(result["source"], result["points"][0], matches[0]):
        result["auction"]["rounded_opening"] = True
    current = datetime.now(db.TZ)
    today = current.date().isoformat()
    ended = day < today or (day == today and current.time() >= time(15))
    result["session_ended"] = ended
    result["needs_collection"] = not cached_match and (
        not result["points"] or result["auction"]["status"] == "unchecked" or result["auction"].get("retryable", False)
        or (ended and result["status"] == "partial")
    )
    result["refresh_error"] = errors.get((day, code))
    result["needs_refresh"] = not cached_match and include_live and live_pool.minute_refresh_due(day, result.get("refresh_checked_at"))
    result["provisional"] = bool(snapshot)
    if halted:
        result.update(status="halted", points=[], note="该股票当日全天停牌", needs_collection=False, needs_refresh=False)
    if include_live and day == today and not ended and live_pool.polling_time(current) and result["points"]:
        result["note"] = f"盘中分钟数据，当前已缓存 {len(result['points'])} 个交易分钟；尚未收盘。"
    return result

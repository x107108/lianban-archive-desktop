"""Source-specific sector index minutes, isolated from the stock archive."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import json
import re
import sqlite3

import database as db
import exchange_calendar
import intraday
import live_pool
import tdx_minutes


SOURCE = "通达信行业指数"
THS_SOURCE = "同花顺板块指数"
SOURCES = {"ths": THS_SOURCE, "tdx": SOURCE}
PROVIDER_NAMES = {"tdx": "通达信", "ths": "同花顺"}
STOCK_SECTOR_CATEGORIES = {"industry": "行业", "concept": "概念"}
STOCK_SECTOR_NOTE = "板块归属采用同花顺当前资料，仅列出有对应指数的板块。分时按所选交易日读取。"


def _cached(archive_path, key):
    path = intraday.store_path(archive_path)
    if path.is_file():
        with closing(sqlite3.connect(path)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='sector_cache'").fetchone():
                row = conn.execute("SELECT payload FROM sector_cache WHERE key=?", (key,)).fetchone()
                if row:
                    return json.loads(row[0])
    return None


def _save(archive_path, key, payload):
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        conn.execute("INSERT INTO sector_cache VALUES (?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload",
                     (key, json.dumps(payload, ensure_ascii=False, allow_nan=False)))


def _ths_directory(cached, stamp):
    from intraday_ths import catalog, catalog_as_of

    if stamp[:10] <= catalog_as_of():
        return {"rows": catalog(), "fetched_at": stamp, "status": "ok"}

    try:
        rows = catalog(refresh=True, previous=cached["rows"] if cached else ())
    except OSError:
        directory = cached or {"rows": catalog(), "fetched_at": stamp}
        return {**directory, "checked_at": stamp, "status": "partial", "note": "同花顺目录暂时无法更新，显示上次核验的目录。"}
    return {"rows": rows, "fetched_at": stamp, "status": "ok"}


def _member(row, provider):
    if provider == "tdx":
        row = {"category": "industry", **row}
    return {"aliases": [], **row, "provider": provider}


def _directory(archive_path, provider, *, refresh):
    # Preserve the original TDX cache key and add the source metadata when reading it.
    key = "catalog" if provider == "tdx" else "catalog:THS"
    cached = _cached(archive_path, key)
    stamp = db.now_iso()
    if not refresh or (cached and cached.get("checked_at", cached["fetched_at"])[:10] == stamp[:10]):
        return cached or {"rows": [], "status": "missing"}

    try:
        directory = {"rows": tdx_minutes.index_directory(), "fetched_at": stamp, "status": "ok"} if provider == "tdx" else _ths_directory(cached, stamp)
        if not directory["rows"]:
            raise ValueError("板块代码表为空")
    except (OSError, ValueError):
        note = f"{SOURCES[provider]}目录暂时无法读取。"
        if cached:
            return {**cached, "status": "partial", "note": note + "显示上次取得的目录。"}
        return {"rows": [], "status": "error", "note": note}

    if provider == "ths" and directory["status"] == "ok" and {row.get("category") for row in directory["rows"]} != {"industry", "concept"}:
        directory.update(status="partial", note="同花顺行业或概念目录仅取得部分数据。")
    _save(archive_path, key, directory)
    return directory


def catalog(archive_path, day, *, refresh=True):
    directory = _directory(archive_path, "ths", refresh=refresh)
    rows = sorted((_member(row, "ths") for row in directory["rows"]), key=lambda row: row.get("category") == "concept")
    return {"date": day, "source": THS_SOURCE, **directory, "rows": rows}


def _stock_catalogs(archive_path, codes, *, refresh):
    """Collect each stock's F10 memberships and match them to the same index directory."""
    from intraday_ths import catalog as ths_catalog, stock_sector_codes

    keys = {code: "stock-sectors:THS:" + code for code in codes}
    memberships = {code: _cached(archive_path, key) or {"parts": {}, "failures": {}} for code, key in keys.items()}
    stamp = db.now_iso()
    due = {}
    if refresh:
        for code, cached in memberships.items():
            checked_at = cached.get("checked_at")
            if (checked_at and checked_at[:10] == stamp[:10]
                    and datetime.fromisoformat(stamp) - datetime.fromisoformat(checked_at) < timedelta(minutes=10)):
                continue
            categories = [category for category in STOCK_SECTOR_CATEGORIES
                          if cached["parts"].get(category, {}).get("fetched_at", "")[:10] != stamp[:10]]
            if categories:
                due[code] = categories

    if due:
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {(code, category): pool.submit(stock_sector_codes, code, category)
                    for code, categories in due.items() for category in categories}
            for code, categories in due.items():
                cached = memberships[code]
                for category in categories:
                    try:
                        cached["parts"][category] = {"codes": jobs[code, category].result(), "fetched_at": stamp}
                        cached["failures"].pop(category, None)
                    except PermissionError:
                        cached["failures"][category] = "访问受限"
                    except (OSError, ValueError):
                        cached["failures"][category] = "暂时无法读取"
                cached["checked_at"] = stamp
                _save(archive_path, keys[code], cached)

    indexed = {}
    if any(cached["parts"] for cached in memberships.values()):
        # The stock picker never needs to crawl the entire directory on a cache miss.
        directory = _cached(archive_path, "catalog:THS") or {}
        indexed = {row["code"]: row for row in ths_catalog(previous=directory.get("rows", ()))}
    return {code: _stock_members(cached, indexed, stamp) for code, cached in memberships.items()}


def _stock_members(cached, indexed, stamp):
    parts, failures = cached["parts"], cached["failures"]
    rows, unmatched = {}, set()
    notes = [STOCK_SECTOR_NOTE]
    status = "ok" if parts else "error" if failures else "missing"
    for category, label in STOCK_SECTOR_CATEGORIES.items():
        if category not in parts:
            notes.append(f"同花顺{label}{failures.get(category, '暂无缓存')}。")
            if parts:
                status = "partial"
            continue
        if parts[category]["fetched_at"][:10] != stamp[:10]:
            reason = failures.get(category)
            notes.append(f"同花顺{label}{reason or '资料未更新'}，显示上次取得的归属。")
            status = "partial"
        for index_code in parts[category]["codes"]:
            member = indexed.get(index_code)
            if member and member["category"] == category:
                rows[index_code] = member
            else:
                unmatched.add(index_code)
    if unmatched:
        notes.append(f"{len(unmatched)} 个已确认的归属对应的指数代码尚未收入分时目录。")
        status = "partial"
    return {"rows": list(rows.values()), "status": status, "note": "".join(notes)}


def stock_catalog(archive_path, day, code, *, refresh=True):
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请选择六位股票代码")
    catalog = _stock_catalogs(archive_path, [code], refresh=refresh)[code]
    return {"date": day, "code": code, "source": THS_SOURCE, **catalog}


def stocks_catalog(archive_path, day, codes, *, refresh=True):
    codes = list(dict.fromkeys(codes))
    if not codes or any(not re.fullmatch(r"[0-9]{6}", code) for code in codes):
        raise ValueError("请选择六位股票代码")
    catalogs = _stock_catalogs(archive_path, codes, refresh=refresh)
    rows = {}
    for catalog in catalogs.values():
        for member in catalog["rows"]:
            row = rows.setdefault(member["code"], {**member, "stock_count": 0})
            row["stock_count"] += 1

    statuses = [catalog["status"] for catalog in catalogs.values()]
    incomplete = len(codes) - statuses.count("ok")
    note = STOCK_SECTOR_NOTE
    if not incomplete:
        status = "ok"
    elif "ok" in statuses or "partial" in statuses:
        status = "partial"
        note += f"有 {incomplete} 只股票的部分或全部板块资料暂缺或未更新，重合次数按可用资料计算。"
    else:
        status = "error" if "error" in statuses else "missing"
        note += "所选股票的板块资料暂不可用。"
    return {"date": day, "codes": codes, "source": THS_SOURCE,
            "rows": sorted(rows.values(), key=lambda row: (-row["stock_count"], row["name"], row["code"])),
            "status": status, "note": note}


def _points(series, day, code):
    selected = datetime.fromisoformat(day).date()
    if series.code != code or series.trading_date != selected:
        raise ValueError("行业指数代码或交易日不符")
    points = []
    for point in series.points:
        slot = intraday.session_slot(point.time_label)
        if point.time is None or point.time.date() != selected or slot is None or (points and slot <= points[-1]["slot"]):
            raise ValueError("行业指数分时时间无效")
        points.append({"slot": slot, "time": point.time_label, "price": intraday.number(point.price, positive=True),
                       "volume": intraday.number(point.volume) * 100, "amount": None, "average": None})
    return points


def detail(archive_path, day, code, *, refresh=True):
    if not re.fullmatch(r"(?:TDX880\d{3}|THS\d{6})", code):
        raise ValueError("请选择行业指数代码或概念板块代码")
    provider = code[:3].lower()
    name = PROVIDER_NAMES[provider]
    source = SOURCES[provider]
    now = datetime.now(db.TZ)
    selected = datetime.fromisoformat(day).date()
    key = f"{day}/{code}"
    cached = _cached(archive_path, key)
    if cached:
        cached = {**cached, "stock": _member(cached["stock"], provider)}
        checked = cached.get("checked_at", cached["fetched_at"])
        last_check = datetime.fromisoformat(checked)
        overdue = (cached["provisional"] and last_check.date() < now.date()
                   or live_pool.minute_refresh_due(day, checked, now=now)
                   or now - last_check >= timedelta(minutes=10))
        if not refresh or cached["status"] == "ok" or not overdue:
            return cached

    directory = _directory(archive_path, provider, refresh=refresh)
    member = next((row for row in directory["rows"] if row["code"] == code), None)
    if not member and directory["status"] == "ok":
        raise ValueError(f"该代码不在{source}目录中")
    missing = f"{name}暂无所选日期的板块分时数据。"
    result = {"date": day, "stock": _member(member or {"code": code, "name": code}, provider), "source": source,
              "points": [], "previous_close": None, "status": "missing", "note": missing}
    if not member or not refresh or selected > now.date() or exchange_calendar.is_closed(selected):
        if directory["status"] == "error":
            result.update(status="error", note=directory["note"])
        return result
    note = ""
    try:
        if provider == "tdx":
            raw_code = code.removeprefix("TDX")
            series = tdx_minutes.index_history("sh" + raw_code, day)
            points = _points(series, day, raw_code)
            previous_close = intraday.number(series.prev_close, positive=True) if points else None
        else:
            from intraday_ths import minute_series

            series = minute_series(day, code)
            if series["date"] != day:
                raise ValueError("板块指数交易日不符")
            note = series.get("note", "")
            if series["status"] in ("ok", "partial"):
                points, previous_close = series["points"], series["previous_close"]
            else:
                points = []
                result.update(status=series["status"], note=note or result["note"])
    except (OSError, ValueError, TypeError):
        points = []
        note = f"{name}板块分时暂时无法读取。"
        result.update(status="error", note=note)
    if not points or (cached and not {p["slot"] for p in cached["points"]}.issubset(p["slot"] for p in points)):
        if not cached:
            return result
        note = result["note"] if result["status"] == "error" else f"{name}暂未返回更完整的分钟数据。"
        retained = {**cached, "note": note + "显示上次取得的当日分时。", "checked_at": db.now_iso()}
        _save(archive_path, key, retained)
        return retained
    slots = {point["slot"] for point in points}
    complete = len(slots - {0}) == 240
    result.update(points=points, previous_close=previous_close, status="ok" if complete else "partial",
                  reference_basis=f"{name}提供的所选日昨收", fetched_at=db.now_iso(),
                  provisional=selected == now.date() and now.hour < 15,
                  note=note or f"{name}返回 {len(points)} 个分钟数据点。")
    _save(archive_path, key, result)
    return result

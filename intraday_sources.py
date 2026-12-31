"""Explicit local collection for the stock picker, minutes and auctions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from weakref import WeakValueDictionary
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import threading
import re
import sqlite3

import database as db
import intraday
import live_pool

AUCTION_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_Bill.GetBillList"
TENCENT_OPENING_TRADE_URL = "https://web.ifzq.gtimg.cn/appstock/app/dealinfo/getMingxiV2"
BROKEN_POOL_SOURCE = "选股宝公开破板池（全市场）"
RETRY_INTERVAL = timedelta(minutes=5)
_lock = threading.Lock()
_stock_locks = WeakValueDictionary()
_background_workers = threading.BoundedSemaphore(3)
_workers = threading.BoundedSemaphore(4)


def fetch_json(url, params, raw_dir, label, *, attempts=2, fail_fast=False):
    import requests
    referer = ("https://vip.stock.finance.sina.com.cn/" if "sina" in url else
               "https://gu.qq.com/" if url == TENCENT_OPENING_TRADE_URL else "https://quote.eastmoney.com/")
    for attempt in range(attempts):
        try:
            response = requests.get(url, params=params, timeout=(2, 4) if fail_fast else (4, 10), headers={
                "User-Agent": "Mozilla/5.0", "Referer": referer})
            response.raise_for_status()
            break
        except requests.RequestException:
            if fail_fast or attempt == attempts - 1:
                raise
    payload = response.json()
    if raw_dir is None:
        # The minute worker persists validated points, not a new copy of the multi-day feed on each tick.
        return payload, ""
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(response.content).hexdigest()[:12]
    path = raw_dir / f"{label}_{datetime.now(db.TZ):%Y%m%dT%H%M%S%f}_{digest}.json"
    path.write_bytes(response.content)
    return payload, str(path)


def save_catalog(archive_path, records, total, source="分时股票目录"):
    if len(records) != total or len({r["code"] for r in records}) != total:
        raise ValueError("分时股票目录分页缺失或重复，保留原目录")
    if any(not intraday.in_stock_picker(r["code"]) or not r["name"].strip() for r in records):
        raise ValueError("分时股票目录包含不支持的股票或无效名称")
    stamp = db.now_iso()
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        conn.execute("CREATE TEMP TABLE incoming_codes (code TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO incoming_codes VALUES (?)", [(r["code"],) for r in records])
        conn.executemany("INSERT INTO universe VALUES (?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET name=excluded.name,market=excluded.market,source=excluded.source,fetched_at=excluded.fetched_at",
                         [(r["code"], r["name"], db.market_for(r["code"]), source, stamp) for r in records])
        # This removes stale database rows only, never files or historical sessions.
        conn.execute("DELETE FROM universe WHERE code NOT IN (SELECT code FROM incoming_codes)")
        conn.execute("INSERT OR REPLACE INTO universe_meta VALUES ('snapshot',?)", (json.dumps({"total": total, "fetched_at": stamp}),))
    with closing(db.connect(archive_path)) as conn, conn:
        conn.executemany("INSERT OR IGNORE INTO stocks VALUES (?,?,?,?)", [(r["code"], r["name"], db.market_for(r["code"]), stamp[:10]) for r in records])
    return {"total": total, "fetched_at": stamp}


def sync_catalog(archive_path):
    """Query the 00/60 and 300/301 code ranges and keep listed A shares.

    A bounded quote request avoids incomplete directory pagination. Every batch
    is retained so the exact requested ranges and returned symbols are auditable.
    """
    import requests
    raw = Path(archive_path).resolve().parent / "intraday_raw"
    raw.mkdir(parents=True, exist_ok=True)
    symbols = ([f"sz{n:06}" for n in range(10000)] + [f"sh{n:06}" for n in range(600000, 610000)]
               + [f"sz{n:06}" for n in range(300000, 302000)])
    batches = [symbols[i:i + 500] for i in range(0, len(symbols), 500)]
    def batch(items):
        for attempt in range(2):
            try:
                response = requests.get("https://qt.gtimg.cn/q=" + ",".join(items), timeout=(4, 12))
                response.raise_for_status()
                response.encoding = "gbk"
                if not response.text.lstrip().startswith("v_"):
                    raise ValueError("分时股票目录响应不是证券报价")
                break
            except requests.RequestException:
                if attempt:
                    raise
        (raw / f"quote_catalog_{items[0]}_{datetime.now(db.TZ):%Y%m%dT%H%M%S}.txt").write_text(response.text, encoding="utf-8")
        result = []
        for symbol, body in re.findall(r'v_((?:sz|sh)\d{6})="([^"]*)"', response.text):
            cells = body.split("~")
            if symbol not in items or len(cells) < 31 or cells[2] != symbol[2:]:
                raise ValueError("行情目录代码与请求不一致")
            security_type = "GP-A" if intraday.is_mainboard(cells[2]) else "GP-A-CYB"
            if security_type in cells and not cells[1].endswith("退") and not cells[1].startswith("退市"):
                result.append({"code": cells[2], "name": cells[1]})
        return result
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = [row for group in pool.map(batch, batches) for row in group]
    mainboard_count = sum(intraday.is_mainboard(row["code"]) for row in records)
    gem_count = len(records) - mainboard_count
    if not (3000 <= mainboard_count <= 5000 and 1000 <= gem_count <= 2000):
        raise ValueError("主板或创业板目录数量异常，未覆盖本地目录")
    return save_catalog(archive_path, records, len(records), "腾讯沪深主板及创业板行情目录（00/60/300/301 全号段核验）")


def collect_broken_pool(archive_path, day):
    """Fetch one selected day's failed-limit names, never every stock's minutes."""
    intraday.validate_day(day)
    with closing(db.connect(archive_path)) as conn:
        if day not in intraday.trading_dates(conn, include_live=True):
            raise ValueError("该日期不在项目已知交易日历中")
        pool = intraday.minute_broken_pool(archive_path, day)
        if pool["needs_collection"]:
            if (pool["fetched_at"] or "") < f"{day}T15:00:00":
                import limit_broken
                limit_broken.refresh_pool(archive_path, day)
            else:
                fetch_broken_pool(archive_path, day)
    return intraday.overview(archive_path, day, include_live=True)


def fetch_broken_pool(archive_path, day):
    """Validate and cache all markets; the stock picker filters its own scope."""
    import provider
    raw_dir = Path(archive_path).resolve().parent / "intraday_raw"
    # Leave time for the fallback feeds within the page's request timeout.
    live = db.now_iso() < f"{day}T15:00:00"
    payload, raw_path = fetch_json(provider.POOL_URL, {"pool_name": "limit_up_broken", "date": day},
                                   raw_dir, f"broken_{day}", fail_fast=live)
    if not isinstance(payload, dict) or payload.get("code") != 20000 or not isinstance(payload.get("data"), list) or not payload["data"]:
        raise ValueError("来源暂未提供该日可核验的破板名单，保留已有缓存")
    records = {}
    for item in payload["data"]:
        if not isinstance(item, dict):
            raise ValueError("破板来源股票记录无效")
        symbol = str(item.get("symbol", ""))
        if not re.fullmatch(r"\d{6}\.(SS|SH|SZ|BJ)", symbol):
            raise ValueError("破板来源股票代码无效")
        code, name = symbol[:6], re.sub(r"\s+", "", str(item.get("stock_chi_name") or ""))
        first = provider._time_on_day(item["first_limit_up"], "first_limit_up", day) if item.get("first_limit_up") else None
        last = provider._time_on_day(item["last_limit_up"], "last_limit_up", day) if item.get("last_limit_up") else None
        broken = provider._time_on_day(item.get("last_break_limit_up"), "last_break_limit_up", day)
        break_count = provider._positive_integer(item.get("break_limit_up_times"), "break_limit_up_times")
        if (not name or item.get("limit_up_days") != 0
                or any(clock and clock > broken for clock in (first, last))):
            raise ValueError("来源未证明该股票触板后未封住，保留已有缓存")
        close = intraday.number(item.get("price"), positive=True)
        change = provider._number(item.get("change_percent"), "change_percent") * 100
        if change <= -100:
            raise ValueError("破板股票涨跌幅无效")
        if code in records:
            raise ValueError("破板名单存在重复股票")
        records[code] = {"date": day, "code": code, "name": name, "market": db.market_for(code), "boards": 0,
                         "stock_type": "broken", "close": close, "pct_change": change,
                         "first_time": first, "broken_time": broken, "broken_count": break_count}
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        stamp = db.now_iso()
        conn.execute("INSERT INTO broken_pools VALUES (?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET stocks_json=excluded.stocks_json,source=excluded.source,fetched_at=excluded.fetched_at,raw_path=excluded.raw_path",
                     (day, json.dumps(list(records.values()), ensure_ascii=False, allow_nan=False), BROKEN_POOL_SOURCE, stamp, raw_path))


def tencent_reference(payload, symbol, day):
    data = payload["data"][symbol]
    quote = data.get("qt", {}).get(symbol, [])
    if len(quote) > 30 and str(quote[30]).startswith(day.replace("-", "")):
        return intraday.number(quote[4], positive=True), "腾讯当日昨收字段"
    previous = sorted((r for r in data.get("data", []) if r.get("date", "") < day.replace("-", "")), key=lambda r: r["date"])
    for session in reversed(previous):
        closing = [r.split() for r in session.get("data", []) if r.split()[0] == "1500"]
        if closing:
            return intraday.number(closing[-1][1], positive=True), "前交易日分时收盘参考（未校正除权）"
    raise ValueError("来源未提供可核对的当日昨收或前交易日收盘参考")


def normalize_auction(payload, symbol, points, *, source=None):
    if not isinstance(payload, list):
        raise ValueError("竞价来源返回无效")
    # Sina's executed-trade feed may timestamp the opening match a few
    # seconds after 09:25:00, especially for Shanghai securities.
    rows = [r for r in payload if r.get("symbol") == symbol
            and re.fullmatch(r"09:25:[0-5][0-9]", str(r.get("ticktime", "")))]
    if not rows:
        return []
    if len(rows) != 1:
        raise ValueError("竞价撮合记录重复")
    row = rows[0]
    price = intraday.number(row["price"], positive=True)
    volume = intraday.number(row["volume"], positive=True)
    match = {"time": "09:25", "price": price, "volume": volume, "amount": round(price * volume, 2)}
    opening = next((p for p in points if p["time"] == "09:30" or "open_price" in p), None)
    if opening:
        matches = (intraday.tdx_opening_overlap(opening, match) if "open_price" in opening
                   else abs(price - opening["price"]) <= .011 and volume <= opening["volume"])
        if not matches and not intraday.tencent_rounded_opening(source, opening, match):
            raise ValueError("竞价撮合价量与所选日期分时开盘记录不一致")
    return [match]


def fetch_auction(day, symbol, raw_dir, points, *, source=None):
    payload, raw_path = fetch_json(
        AUCTION_URL, {"symbol": symbol, "num": 60, "page": 1, "sort": "ticktime", "asc": 1,
                      "volume": 0, "amount": 0, "type": 0, "day": day},
        raw_dir, f"auction_{day}_{symbol[2:]}")
    return normalize_auction(payload, symbol, points, source=source), raw_path


def fetch_tencent_auction(day, symbol, raw_dir):
    """Read the latest session's first executed trade with its own date."""
    payload, raw_path = fetch_json(
        TENCENT_OPENING_TRADE_URL, {"code": symbol, "direction": 1, "id": 0, "limit": 1},
        raw_dir, f"tencent_auction_{day}_{symbol[2:]}", attempts=1)
    data = payload.get("data") if isinstance(payload, dict) and payload.get("code") == 0 else None
    if not isinstance(data, dict) or str(data.get("date")) != day.replace("-", ""):
        return [], raw_path
    rows = data.get("data")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], str):
        return [], raw_path
    fields = rows[0].split("/")
    if len(fields) != 7 or fields[0] != "0" or not re.fullmatch(r"09:25:[0-5][0-9]", fields[1]):
        return [], raw_path
    price = intraday.number(fields[2], positive=True)
    volume = intraday.number(fields[4], positive=True) * 100
    amount = intraday.number(fields[5], positive=True)
    if abs(amount - price * volume) > 1:  # Feed rounds the reported trade amount to yuan.
        return [], raw_path
    return [{"time": "09:25", "price": price, "volume": volume, "amount": amount}], raw_path


@contextmanager
def _collection_slot(archive_path, day, code, *, background):
    # The live and historical queues share a limit. Leave one
    # slot for clicks and only serialize requests for the same dated series.
    key = (str(Path(archive_path).resolve()), day, code)
    with _background_workers if background else nullcontext():
        with _lock:
            guard = _stock_locks.setdefault(key, threading.Lock())
        with guard, _workers:
            yield


def _save_minutes(archive_path, event, *, historical, live_minute, closing_pair=None):
    """Fetch one dated series under the shared stock lock, never splice providers."""
    day, code = event["date"], event["code"]
    raw_dir = Path(archive_path).resolve().parent / "intraday_raw"
    if historical:
        from collect_intraday import fetch_stock

        raw_dir.mkdir(parents=True, exist_ok=True)
        results, failures = fetch_stock([event], raw_dir, prefer_tencent=True, tdx_history=True)
        if failures:
            raise ValueError(failures[0][1])
        event, points, source, raw_path = results[0]
        if closing_pair and ([p["time"] for p in points[-2:]] != ["14:59", "15:00"]
                             or tuple(p["price"] for p in points[-2:]) != closing_pair):
            raise ValueError("收盘两分钟与独立历史分时不符，待重试")
    else:
        symbol = intraday.stock_symbol(code)
        payload, raw_path = fetch_json(intraday.TENCENT_URL, {"code": symbol}, None if live_minute else raw_dir,
                                       f"minute_{day}_{code}")
        points = intraday.normalize_tencent(payload, event)
        if not event.get("close"):
            event["previous_close"], event["reference_basis"] = tencent_reference(payload, symbol, day)
        source = "腾讯财经分时"
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn:
        if not intraday.save_session(conn, event, points, source, raw_path):
            raise ValueError("采集结果未覆盖已有交易分钟，保留已有数据")


def ensure_minutes(archive_path, day, stock, *, stopping=None, recheck=False, closing_pair=None, background=False):
    """Fill an already validated candidate from a wider pool, without fetching auctions."""
    from requests import RequestException

    code = stock["code"]
    with _collection_slot(archive_path, day, code, background=background):
        if stopping and stopping.is_set():
            return None
        cache_path = intraday.store_path(archive_path)
        sessions, errors = intraday._cached(archive_path, day=day, code=code, detail=True)
        session = sessions.get((day, code))
        cutoff = f"{day}T{intraday.CLOSE_RECHECK}" if recheck else f"{day}T15:00:00"
        if session and session["status"] == "ok" and (not recheck or session["fetched_at"] >= cutoff):
            return session
        checked = session["fetched_at"] if session else ""
        if errors:
            with closing(sqlite3.connect(cache_path.as_uri() + "?mode=ro", uri=True)) as conn:
                checked = max(checked, conn.execute("SELECT checked_at FROM attempts WHERE date=? AND code=?", (day, code)).fetchone()[0])
        now = datetime.now(db.TZ)
        historical = day < now.date().isoformat() or now.hour >= 15
        if historical:
            if checked >= cutoff and now - datetime.fromisoformat(checked).astimezone(db.TZ) < RETRY_INTERVAL:
                return session
        elif not live_pool.minute_refresh_due(day, checked, now=now):
            return session
        with closing(sqlite3.connect(Path(archive_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            if code in intraday.halted_codes(conn, day):
                return session

        event = {"code": code, "date": day, "name": stock["name"], "market": db.market_for(code),
                 "boards": stock.get("boards") or 0}
        if stock.get("close") and stock.get("pct_change") is not None:
            event.update(close=stock["close"], pct_change=stock["pct_change"])
        elif session and historical:
            event.update(previous_close=session["previous_close"], reference_basis="当日已存分时昨收")
        try:
            _save_minutes(archive_path, event, historical=historical, live_minute=not historical, closing_pair=closing_pair)
        except (KeyError, TypeError, ValueError, OSError, RuntimeError, RequestException) as exc:
            with closing(intraday.connect(cache_path)) as conn:
                intraday.save_error(conn, day, code, f"分时补采失败：{type(exc).__name__}: {str(exc)[:160]}")
            return session
        return intraday._cached(archive_path, day=day, code=code, detail=True)[0][day, code]


def collect_requested(archive_path, day, code, *, force=False, backfill=False, live_minute=False):
    def read():
        return intraday.stock_view(archive_path, day, code, include_live=True)

    detail = read()  # validate date, code and membership before locking
    if detail["status"] == "halted":
        return detail
    with _collection_slot(archive_path, day, code, background=live_minute or backfill):
        detail = read()
        if live_minute and (not detail["provisional"] or not detail["stock"]["boards"] or detail["status"] == "ok" or
                            not live_pool.minute_refresh_due(day, detail.get("refresh_checked_at"), on_minute_tick=True)):
            return detail
        if backfill and detail["status"] == "ok":
            return detail
        raw_dir = Path(archive_path).resolve().parent / "intraday_raw"
        symbol = intraday.stock_symbol(code)
        historical = not live_minute and detail["session_ended"]
        checked_at = detail.get("refresh_checked_at")
        historical_due = historical and detail["status"] != "ok" and (
            force or not checked_at or checked_at < f"{day}T15:00:00"
            or datetime.now(db.TZ) - datetime.fromisoformat(checked_at) >= RETRY_INTERVAL
        )
        live_due = not historical and (detail["needs_refresh"] or (force and detail["status"] != "ok"))
        if backfill or live_minute or historical_due or live_due:
            try:
                event = dict(detail["stock"])
                if historical and not event.get("close") and detail.get("previous_close"):
                    event.update(previous_close=detail["previous_close"], reference_basis=detail["reference_basis"])
                _save_minutes(archive_path, event, historical=backfill or historical,
                              live_minute=live_minute)
            except Exception as exc:
                with closing(intraday.connect(intraday.store_path(archive_path))) as conn:
                    operation = "自动补采" if backfill else "盘中自动采集" if live_minute else "按需采集"
                    intraday.save_error(conn, day, code, f"{operation}失败：{type(exc).__name__}: {str(exc)[:160]}")
            detail = read()
        if detail["points"] and (force or detail["auction"]["status"] == "unchecked" or detail["auction"].get("retryable")):
            source, raw_path, points = "新浪财经 09:25 撮合记录", "", []
            try:
                points, raw_path = fetch_auction(day, symbol, raw_dir, detail["points"], source=detail["source"])
                status = "match_only" if points else "unavailable"
                note = "仅含 09:25 实际撮合价量；09:15—09:24 虚拟匹配走势未取得。竞价量从 09:30 累计首柱扣除，避免重复。" if points else "来源未返回该日 09:25 撮合记录；未用 09:30 数据代替。"
            except Exception as exc:
                status = "failed"
                note = f"竞价暂不可用：{type(exc).__name__}；未用 09:30 数据代替。"
            with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
                previous = conn.execute("SELECT status FROM auctions WHERE date=? AND code=?", (day, code)).fetchone()
                if points or not previous or previous[0] != "match_only":
                    conn.execute("INSERT OR REPLACE INTO auctions VALUES (?,?,?,?,?,?,?,?)", (day, code, status, json.dumps(points, ensure_ascii=False, allow_nan=False), note, source, db.now_iso(), raw_path))
        return read()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="同步沪深主板及创业板目录，或采集指定个股分时及 09:25 竞价撮合记录")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--catalog", action="store_true")
    parser.add_argument("--date")
    parser.add_argument("--codes", nargs="+")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    path = args.db or db.local_db_path()
    if args.catalog:
        print(json.dumps(sync_catalog(path), ensure_ascii=False), flush=True)
    if args.date and args.codes:
        for code in args.codes:
            detail = collect_requested(path, args.date, code, force=args.force)
            print(json.dumps({"code": code, "status": detail["status"], "points": len(detail["points"]), "auction": detail["auction"]["status"]}, ensure_ascii=False), flush=True)

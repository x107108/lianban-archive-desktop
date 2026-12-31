"""Trading-day market values and the dated Tongdaxin free-float share count."""
from datetime import datetime, timedelta
from contextlib import closing
from functools import lru_cache
import io
import json
import math
import zipfile
from pathlib import Path
import sqlite3
from threading import Lock
import time

import requests

import database as db
import intraday
import shareholders
from registration import secucode
from tdx_report_files import download_report


VALUATION_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
FREE_FLOAT_LOCK = Lock()
FREE_FLOAT_COLLECTION_LOCK = Lock()


def positive_number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value > 0 else None


def attach_archived_total_caps(conn, archive_path, day, rows):
    missing = [row for row in rows if row.get("total_market_cap") is None]
    if not missing:
        return
    import provider

    coverage = conn.execute("SELECT raw_path FROM days WHERE date=? AND status='ok' AND source=?",
                            (day, provider.SOURCE)).fetchone()
    if not coverage or not coverage["raw_path"]:
        return
    # Older archives kept the total cap in the original pool response only.
    raw_path = Path(archive_path).parent / "raw" / Path(coverage["raw_path"]).name
    try:
        records, _ = provider.normalize_pool(json.loads(raw_path.read_bytes()), day)
    except (OSError, ValueError, provider.ProviderError):
        return
    archived = {record["code"]: record for record in records if record["total_market_cap"] is not None}
    for row in missing:
        record = archived.get(row["code"])
        if record and row.get("close") == record["close"]:
            row["total_market_cap"] = record["total_market_cap"]


@lru_cache(maxsize=256)
def fetch_valuation(code, day, bucket):
    security = secucode(code)
    try:
        response = requests.get(VALUATION_URL, params={
            "reportName": "RPT_VALUEANALYSIS_DET", "source": "WEB", "client": "WEB", "pageSize": 1,
            "columns": "SECUCODE,TRADE_DATE,CLOSE_PRICE,TOTAL_MARKET_CAP,NOTLIMITED_MARKETCAP_A",
            "filter": f"(SECUCODE=\"{security}\")(TRADE_DATE='{day}')",
        }, headers=HEADERS, timeout=(3, 6))
        response.raise_for_status()
        payload = response.json()
        rows = (payload.get("result") or {}).get("data") or []
        if payload.get("success") and rows:
            row = rows[0]
            if row["SECUCODE"] == security and row["TRADE_DATE"][:10] == day:
                return (positive_number(row["CLOSE_PRICE"]), positive_number(row["TOTAL_MARKET_CAP"]),
                        positive_number(row["NOTLIMITED_MARKETCAP_A"]), None)
    except (requests.RequestException, ValueError, TypeError, KeyError):
        pass

    if day == datetime.now(db.TZ).date().isoformat():
        try:
            response = requests.get(QUOTE_URL, params={"secid": f"{int(security.endswith('.SH'))}.{code}",
                                    "fields": "f43,f57,f59,f86,f116,f117"}, headers=HEADERS, timeout=(3, 6))
            response.raise_for_status()
            row = response.json().get("data") or {}
            if row.get("f57") == code and positive_number(row.get("f86")):
                stamp = datetime.fromtimestamp(row["f86"], db.TZ)
                price, decimals = positive_number(row.get("f43")), row.get("f59")
                if stamp.date().isoformat() == day and price and type(decimals) is int and 0 <= decimals <= 6:
                    return (price / 10**decimals, positive_number(row.get("f116")),
                            positive_number(row.get("f117")), stamp.isoformat(timespec="seconds"))
        except (requests.RequestException, ValueError, TypeError, OverflowError, OSError):
            pass
    return None, None, None, None


@lru_cache(maxsize=128)
def fetch_daily_market_caps(day, codes, bucket):
    securities = {secucode(code): code for code in codes}
    quoted = ",".join(f'"{symbol}"' for symbol in securities)
    try:
        response = requests.get(VALUATION_URL, params={
            "reportName": "RPT_VALUEANALYSIS_DET", "source": "WEB", "client": "WEB",
            "pageSize": 100, "pageNumber": 1, "columns": "SECUCODE,TRADE_DATE,CLOSE_PRICE,TOTAL_MARKET_CAP",
            "filter": f"(SECUCODE in ({quoted}))(TRADE_DATE='{day}')",
        }, headers=HEADERS, timeout=(3, 6))
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        return {}
    result = payload.get("result") if isinstance(payload, dict) and payload.get("success") is True else None
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return {}
    quotes, conflicts = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol, stamp = row.get("SECUCODE"), row.get("TRADE_DATE")
        if (not isinstance(symbol, str) or symbol not in securities or not isinstance(stamp, str)
                or not (stamp == day or stamp.startswith((day + " ", day + "T")))):
            continue
        price = positive_number(row.get("CLOSE_PRICE"))
        total = positive_number(row.get("TOTAL_MARKET_CAP"))
        if price is not None and total is not None:
            code = securities[symbol]
            quote = {"close": price, "total_market_cap": total}
            if code in quotes and quotes[code] != quote:
                conflicts.add(code)
            quotes[code] = quote
    return {code: quote for code, quote in quotes.items() if code not in conflicts}


def date_market_caps(day, codes, *, cache=None, closes=None):
    """Fetch and cache dated total market caps for the selected codes."""
    now = db.now_iso()
    if day > now[:10]:
        raise ValueError("请选择今天或之前的日期")
    retain = cache and (day < now[:10] or now[11:16] >= "15:30")
    revision = "eastmoney-close-v1"
    quotes, missing = {}, []

    def matched(code, quote):
        return closes is None or round(quote["close"] * 100) == round(closes[code] * 100)

    codes = sorted(set(codes))
    stored_quotes = {}
    if retain:
        keys = [f"daily-market-cap:{code}:{day}" for code in codes]
        if closes is None:
            keys.extend(f"valuation:{code}:{day}" for code in codes)
        stored_quotes = cache.get_many(keys, revision)
    for code in codes:
        key = f"daily-market-cap:{code}:{day}"
        stored = stored_quotes.get(key)
        quote = json.loads(stored) if stored is not None else None
        if quote is None and retain and closes is None:
            # The shareholder panel caches the same dated close with both caps.
            valuation = stored_quotes.get(f"valuation:{code}:{day}")
            if valuation is not None:
                price, total, _, _ = json.loads(valuation)
                quote = {"close": price, "total_market_cap": total}
        if quote is not None and matched(code, quote):
            quotes[code] = quote
        else:
            missing.append(code)
    if missing:
        bucket = int(time.monotonic() // 60)
        fetched = {code: quote for code, quote in fetch_daily_market_caps(day, tuple(missing), bucket).items()
                   if matched(code, quote)}
        quotes.update(fetched)
        if retain and fetched:
            entries = {f"daily-market-cap:{code}:{day}": json.dumps(quote).encode() for code, quote in fetched.items()}
            cache.put_many(entries, revision)
            if closes is not None:
                # The queue must retry if the optional cache was busy or unwritable.
                saved = cache.get_many(entries, revision)
                for code in fetched:
                    key = f"daily-market-cap:{code}:{day}"
                    if saved.get(key) != entries[key]:
                        del quotes[code]
    return {"date": day, "quotes": quotes}


def _read_tdx_stats(host, deadline):
    archive = download_report(host, "zhb.zip", deadline, 10 * 1024 * 1024)
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
        member = package.getinfo("tdxstat.cfg")
        if member.file_size > 10 * 1024 * 1024:
            raise ValueError("Tongdaxin statistics file is too large")
        text = package.read(member).decode("gb18030")
    rows, conflicts = {}, set()
    for line in text.splitlines():
        fields = line.split("|")
        if len(fields) <= 11 or fields[0] not in ("0", "1", "2") or len(fields[1]) != 6 or not fields[1].isascii() or not fields[1].isdigit():
            continue
        try:
            day = datetime.strptime(fields[4], "%Y%m%d").date().isoformat()
            shares = positive_number(float(fields[11]))
        except ValueError:
            continue
        key = int(fields[0]), fields[1]
        if not shares or key in conflicts:
            continue
        if key in rows and rows[key] != (day, shares):
            conflicts.add(key)
            del rows[key]
        else:
            rows[key] = day, shares
    if not rows:
        raise ValueError("Tongdaxin statistics contain no valid free-float shares")
    return rows


@lru_cache(maxsize=1)
def free_float_snapshot(bucket):
    deadline = time.monotonic() + 6
    for host in ("calc.tdx.com.cn", "calc2.tdx.com.cn"):
        try:
            return _read_tdx_stats(host, deadline)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            pass
    return {}


def cached_free_float_shares(archive_path, day, previous=None, *, codes=None):
    """Read only dated public share counts, never a later snapshot for an older day."""
    path = intraday.store_path(archive_path)
    result = {"stocks": {}, "exact_date": False, "retry_due": True, "retry_at": None, "note": ""}
    if not path.is_file():
        return result
    # Match the seal-cache connection lifecycle; mixing read-only connections
    # recreates empty WAL sidecars and invalidates ETags on every date read.
    with closing(sqlite3.connect(path)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='free_float_snapshots'").fetchone():
            return result
        for stats_day, raw in conn.execute("SELECT stats_date,shares_json FROM free_float_snapshots WHERE stats_date BETWEEN ? AND ? ORDER BY stats_date", (previous or day, day)):
            snapshot = json.loads(raw)
            # Date rankings use only their candidate pool and tail leaders.
            selected = snapshot if codes is None else codes & snapshot.keys()
            result["stocks"].update({code: {"shares_10k": snapshot[code], "date": stats_day} for code in selected})
            result["exact_date"] = stats_day == day
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='free_float_history'").fetchone():
            row = conn.execute("SELECT shares_json,fetched_at,note FROM free_float_history WHERE date=?", (day,)).fetchone()
            if row:
                for code, shares in json.loads(row[0]).items():
                    if codes is None or code in codes:
                        result["stocks"].setdefault(code, shares)
                retry_at = datetime.fromisoformat(row[1]) + timedelta(minutes=10)
                result["retry_due"] = datetime.now(db.TZ) >= retry_at
                result["retry_at"] = retry_at.isoformat()
                result["note"] = row[2]
    return result


def free_float_cap_fields(row, shares):
    if not row.get("close") or not shares:
        return {}
    value = row["close"] * shares["shares_10k"] * 10_000
    total = row.get("total_market_cap")
    if not positive_number(value) or (total is not None and value > total * 1.0001):
        return {}
    return {"free_float_market_cap": value, "free_float_date": shares["date"],
            "free_float_basis": shares.get("basis", "snapshot"), "free_float_announced_date": shares.get("announced_date")}


def attach_detail_values(conn, archive_path, day, rows, *, free_float=None):
    """Use the same dated shares and complete disclosures for all three detail lists."""
    if not rows:
        return
    if free_float is None:
        previous = conn.execute("SELECT MAX(date) FROM days WHERE date<? AND status='ok'", (day,)).fetchone()[0]
        free_float = cached_free_float_shares(archive_path, day, previous)
    holdings = shareholders.top10_float_holdings(conn, [row["code"] for row in rows], day)
    for row in rows:
        code = row["code"]
        if not row.get("suspended"):
            row.update(free_float_cap_fields(row, free_float["stocks"].get(code)))
        row.update(holdings.get(code, {}))


def collect_free_float_shares(archive_path, day, *, extra_rows=()):
    """Save dated snapshot shares and backfill confirmed closing data from reports."""
    with FREE_FLOAT_COLLECTION_LOCK:
        now = db.now_iso()
        today = now[:10]
        with closing(db.connect(archive_path)) as conn:
            stocks_by_code = {row["code"]: dict(row) for row in conn.execute("SELECT code,close FROM events WHERE date=?", (day,))}
            for row in extra_rows:
                stocks_by_code.setdefault(row["code"], row)
            stocks = list(stocks_by_code.values())
            previous = conn.execute("SELECT MAX(date) FROM days WHERE date<? AND status='ok'", (day,)).fetchone()[0]
            confirmed_today = day == today and now[11:16] >= "15:00" and conn.execute(
                "SELECT 1 FROM days WHERE date=? AND status='ok'", (day,)).fetchone() is not None
        cached = cached_free_float_shares(archive_path, day, previous)
        missing = [row for row in stocks if row["code"] not in cached["stocks"]]
        if (stocks and not missing) or not cached["retry_due"]:
            return {"cached": True}
        result = {"cached": False}
        if day >= today or not stocks:
            with FREE_FLOAT_LOCK:
                snapshot = free_float_snapshot(int(time.monotonic() // 1800))
            groups = {}
            for (_, code), (stats_day, shares_10k) in snapshot.items():
                if stats_day <= today:
                    groups.setdefault(stats_day, {})[code] = shares_10k
            if groups:
                with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
                    for stats_day, shares in groups.items():
                        existing = conn.execute("SELECT shares_json FROM free_float_snapshots WHERE stats_date=?", (stats_day,)).fetchone()
                        if existing:
                            shares = {**json.loads(existing[0]), **shares}
                        raw = json.dumps(shares, sort_keys=True, allow_nan=False)
                        conn.execute("INSERT INTO free_float_snapshots VALUES (?,?,?,?) ON CONFLICT(stats_date) DO UPDATE SET shares_json=excluded.shares_json,source=excluded.source,fetched_at=excluded.fetched_at WHERE free_float_snapshots.shares_json<>excluded.shares_json",
                                     (stats_day, raw, "通达信带日期自由流通股本", db.now_iso()))
            result["dates"] = sorted(groups)
            if not confirmed_today or not stocks:
                return result
            cached = cached_free_float_shares(archive_path, day, previous)
            missing = [row for row in stocks if row["code"] not in cached["stocks"]]
            if not missing:
                return result

        import historical_free_float
        try:
            shares, unavailable = historical_free_float.fetch(archive_path, day, missing)
            note = "部分股票股本变更或资料缺失，10 分钟后自动重试" if unavailable else ""
        except (OSError, ValueError, requests.RequestException):
            shares, note = {}, "历史股本来源暂时不可用，10 分钟后自动重试"
        combined = {code: value for code, value in cached["stocks"].items() if value.get("basis") == "report"}
        combined.update(shares)
        with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
            conn.execute("INSERT INTO free_float_history VALUES (?,?,?,?) ON CONFLICT(date) DO UPDATE SET shares_json=excluded.shares_json,fetched_at=excluded.fetched_at,note=excluded.note",
                         (day, json.dumps(combined, allow_nan=False), db.now_iso(), note))
        return {**result, "count": len(combined), "note": note}


def stock_view(conn, code, day, *, refresh=True, archive_path=None, cache=None):
    security = secucode(code)
    if conn.execute("SELECT 1 FROM stocks WHERE code=?", (code,)).fetchone() is None:
        raise ValueError("未收录该股票")
    result = {"date": day, "total": None, "circulating": None, "free_float": None,
              "quote_at": None, "free_float_date": None, "actual_circulating": None,
              "actual_circulating_report_date": None, "actual_circulating_holding_ratio": None}
    if not refresh:
        return result
    current = datetime.now(db.TZ).date().isoformat()
    bucket = int(time.monotonic() // (60 if day == current else 3600))
    valuation_key = f"valuation:{code}:{day}"
    historical = cache if day < current else None
    stored = historical.get(valuation_key, "eastmoney-close-v1") if historical else None
    if stored is not None:
        price, total, circulating, quote_at = json.loads(stored)
    else:
        price, total, circulating, quote_at = fetch_valuation(code, day, bucket)
        if historical and price and total and circulating and quote_at is None:
            historical.put(valuation_key, "eastmoney-close-v1", json.dumps([price, total, circulating, quote_at]).encode(),
                           retain=True)
    result.update(total=total, circulating=circulating, quote_at=quote_at)
    holding = shareholders.top10_float_holdings(conn, [code], day).get(code)
    if holding:
        ratio = holding["top10_float_holder_ratio"]
        result.update(actual_circulating_report_date=holding["top10_float_holder_report_date"],
                      actual_circulating_holding_ratio=ratio)
        if circulating is not None:
            result["actual_circulating"] = circulating * (1 - ratio / 100)
    if price and circulating:
        previous = conn.execute("SELECT MAX(date) FROM days WHERE date<? AND status='ok'", (day,)).fetchone()[0]
        shares = cached_free_float_shares(archive_path, day, previous)["stocks"].get(code) if archive_path and str(archive_path) != ":memory:" else None
        if not shares or shares.get("basis") == "report":
            market = {"SZ": 0, "SH": 1, "BJ": 2}[security[-2:]]
            with FREE_FLOAT_LOCK:
                row = free_float_snapshot(int(time.monotonic() // 1800)).get((market, code))
            shares = {"date": row[0], "shares_10k": row[1]} if row else None
        if shares:
            stats_day = shares["date"]
            free_float = price * shares["shares_10k"] * 10000
            if (previous or day) <= stats_day <= day and free_float <= circulating * 1.0001:
                result.update(free_float=free_float, free_float_date=stats_day)
    return result

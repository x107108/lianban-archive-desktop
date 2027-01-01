"""Verify upper seals against dated floor quotes, matched auctions and reconciled trades."""
from contextlib import closing
import json
import logging
from pathlib import Path
import re
import sqlite3

import requests

import database as db
import intraday
import intraday_sources


# Independently reconciled, dated market observations. Apply only to the
# original disputed clock after the close. Keep minute-only reports as minutes.
HISTORICAL_CHECKS = {
    "2026-12-29": {"605255": {
        "disputed_time": "09:25:02", "lower_price": 22.18, "upper_price": 27.10,
        "opening": 22.18, "minute": "10:04",
        # The first upper print and 63,192 cumulative lots match the seal report.
        # https://www.stcn.com/article/detail/4399503.html
        "source": "通达信历史成交与证券时报·数据宝封单记录（精确到分钟）",
    }},
    "2026-12-31": {"000573": {
        "disputed_time": "09:30:45", "lower_price": 6.40, "upper_price": 7.82,
        "trades": {"09:30:45": 6.40, "13:55:27": 7.82},
        "receipt": "13:55:27", "received_at": "13:57:00",
    }},
}


def reviews(archive):
    """Only independently reviewed clock records belong in this installation's supplement."""
    path = Path(archive).with_name("first_seal_reviews.json")
    if not path.is_file():
        return {}
    try:
        records = json.loads(path.read_text(encoding="utf-8-sig"))
        if (not isinstance(records, dict) or
                any(not isinstance(group, dict) or any(not isinstance(row, dict) for row in group.values())
                    for group in records.values())):
            raise ValueError("首封时间补证格式无效")
        return records
    except (ValueError, OSError):
        logging.warning("无法读取首封时间补证，继续使用采集记录")
        return {}


def check(stock, evidence, match, review, cutoff="23:59:59"):
    """Never modify stored source clocks. Only a conflict with dated evidence can cancel one."""
    from intraday_timeline import regular_time

    first, last = stock.get("first_time"), stock.get("last_time")
    if not first or stock.get("stock_type") == "broken":
        return
    # Older archives may only have a dated opening match. A review alone
    # cannot cancel the clock, and its price pair must match both sources.
    if not evidence and (cutoff < "15:00:00" or review.get("disputed_time") != first or not review.get("source")):
        return
    lower = evidence.get("lower_price", review.get("lower_price"))
    upper = evidence.get("upper_price", review.get("upper_price"))
    if not lower or not upper or stock.get("close") != upper:
        return
    prints = evidence.get("trades", {})
    price = prints.get(first) if first <= cutoff else None
    if price == upper:
        return
    auction = "09:25" <= first < "09:30" and first <= cutoff
    at_floor = price == lower or auction and (match or evidence.get("opening")) == lower
    below = evidence.get("below_upper_at", "")
    disproved = first <= below <= cutoff
    if not at_floor and not disproved:
        return

    hit = min((t for t, p in prints.items() if p == upper and t <= cutoff), default=None)
    stock.update(first_time=None, disputed_first_time=first, clock_source="首封时间与成交价不符，待核实")
    receipt = evidence.get("receipt") if evidence.get("received_at", "") <= cutoff else None
    confirmed = (hit and hit > first and (not last or hit <= last) and (not disproved or hit > below)
                 and (hit == receipt if receipt else stock.get("open_times") == 0 and hit == last))
    if at_floor and cutoff >= "15:00:00" and review:
        minute = review.get("minute")
        if (review.get("disputed_time") == first and review.get("lower_price") == lower
                and review.get("upper_price") == upper and review.get("source")
                and regular_time(minute) and len(minute) == 5 and first[:5] < minute
                and (not last or minute <= last[:5]) and (not hit or minute <= hit[:5])
                and not (confirmed and hit[:5] == minute) and (not disproved or minute >= below[:5])):
            stock.update(first_time=minute, clock_source=review["source"], first_time_available_at="15:00:00")
            return
    if confirmed:
        stock.update(first_time=hit, clock_source="封板记录与腾讯成交价核对",
                     first_time_available_at=max(hit, evidence.get("received_at", "")))


def read_checks(archive, day):
    path = intraday.store_path(archive)
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='first_seal_checks'").fetchone():
            return {}
        return {code: json.loads(data) for code, data in conn.execute(
            "SELECT code,evidence FROM first_seal_checks WHERE date=?", (day,))}


def verify(archive, day, rows, *, cutoff=None, matches=None, checks=None, notes=None):
    """Batch rankings pass their preloaded checks so all views use the same evidence."""
    if checks is None:
        checks = read_checks(archive, day)
    if notes is None:
        notes = reviews(archive).get(day, {})
    if not checks and not notes and day not in HISTORICAL_CHECKS:
        return
    if cutoff is None:
        now = db.now_iso()
        cutoff = now[11:19] if now[:10] == day else "23:59:59"
    history = HISTORICAL_CHECKS.get(day, {}) if cutoff >= "15:00:00" else {}
    for row in rows:
        code = row["code"]
        evidence = checks.get(code, {})
        note = notes.get(code, {})
        record = history.get(code)
        if (record and row.get("first_time") == record["disputed_time"]
                and row.get("close") == record["upper_price"]
                and evidence.get("lower_price", record["lower_price"]) == record["lower_price"]):
            # Never replace a local observation at the same second or a later source correction.
            prints = record.get("trades", {}) | evidence.get("trades", {})
            evidence = {**record, **evidence, "trades": prints}
            if not note and "minute" in record:
                note = record
        if not evidence and not note:
            continue
        if matches is None:
            import leader_auctions
            matches = leader_auctions.cached_prices(archive, day)
        check(row, evidence, matches.get(code), note, cutoff)


def _floor_quotes(day, pool):
    """Check the daily low of actual limit-up candidates rather than scanning the entire market."""
    symbols = {intraday.stock_symbol(code): row for code, row in pool.items()}
    compact = day.replace("-", "")
    for offset in range(0, len(symbols), 100):
        batch = list(symbols)[offset:offset + 100]
        response = requests.get("https://qt.gtimg.cn/q=" + ",".join(batch), timeout=(2, 4))
        response.raise_for_status()
        for symbol, text in re.findall(r'v_((?:sz|sh)\d{6})="([^"]*)"', response.content.decode("gb18030")):
            fields = text.split("~")
            if symbol not in batch or len(fields) < 49 or fields[2] != symbol[2:]:
                continue
            stamp = fields[30]
            if not re.fullmatch(compact + r"\d{6}", stamp) or stamp[8:] < "092500":
                continue
            try:
                intraday.number(fields[36], positive=True)
                opening, high, low, upper, lower = (intraday.number(fields[i], positive=True)
                                                   for i in (5, 33, 34, 47, 48))
            except ValueError:
                continue
            if low != lower or upper != symbols[symbol].get("close") or not lower <= opening <= high <= upper:
                continue
            info = dict(lower_price=lower, upper_price=upper, opening=opening)
            if high < upper:
                info["below_upper_at"] = f"{stamp[8:10]}:{stamp[10:12]}:{stamp[12:]}"
            yield fields[2], info


def _minute_trades(day, symbol, minutes):
    """Tencent's tape omits its date. Accept minutes only after matching the dated price and amount."""
    from intraday_timeline import clock_seconds

    pages = {}
    for stamp, bar in minutes.items():
        seconds = clock_seconds(stamp)
        # The detail feed has at most twenty 3-second records per minute and seventy per page.
        index = (seconds - (34200 if stamp < "13:00" else 39600)) // 60
        left, right = 0, (20 * (index + 1) + 3) // 70
        page = right
        prints = {}
        while left <= page <= right:
            if page not in pages:
                response = requests.get("https://stock.gtimg.cn/data/index.php", timeout=(2, 4), params={
                    "appn": "detail", "action": "data", "c": symbol, "p": page, "date": day.replace("-", "")})
                response.raise_for_status()
                body = response.content.strip().decode("ascii")
                rows = []
                if body:
                    key, _, data = body.partition("=")
                    number, entries = json.loads(data)
                    if key != "v_detail_data_" + symbol or number != page:
                        raise ValueError("成交页与请求不符")
                    for entry in entries.split("|") if entries else []:
                        _, time, price, _, _, amount, _ = entry.split("/")
                        if len(time) != 8 or clock_seconds(time) is None:
                            raise ValueError("无效的成交时刻")
                        rows.append((time, intraday.number(price, positive=True), intraday.number(amount)))
                pages[page] = rows
            rows = pages[page]
            prints.update((t, (p, amount)) for t, p, amount in rows if t[:5] == stamp and amount > 0)
            if prints and prints[max(prints)][0] == bar["price"]:
                amount = sum(a for _, a in prints.values())
                error = abs(amount - bar["amount"])
                full = sorted(int(t[-2:]) // 3 for t in prints) == list(range(20))
                if error <= 1 or full and error < bar["price"] * 100 and error <= amount * .0002:
                    yield from ((t, p) for t, (p, _) in prints.items())
                    break
            if not rows or rows[0][0][:5] >= stamp:
                right = page - 1
                page = right if prints else (left + right) // 2
            elif rows[-1][0][:5] <= stamp:
                left = page + 1
                page = left if prints else (left + right) // 2
            else:
                break


def _sample(day, row, info, cutoff):
    symbol = intraday.stock_symbol(row["code"])
    payload, _ = intraday_sources.fetch_json(intraday.TENCENT_URL, {"code": symbol}, None, "seal", fail_fast=True)
    points = intraday.normalize_tencent(payload, {"date": day, "code": row["code"]})
    bars = {}
    for point in points:
        end = point["time"]
        if end > cutoff[:5] or end in ("09:30", "13:00") or not point["amount"]:
            continue
        # Tencent labels a minute with its end. Preserve the actual seconds on the trade page.
        minute = int(end[:2]) * 60 + int(end[3:]) - 1
        stamp = f"{minute // 60:02d}:{minute % 60:02d}"
        bars[stamp] = dict(price=intraday.number(point["price"], positive=True), amount=point["amount"])
    target = {v[:5] for v in (row.get("first_time"), info.get("receipt") or row.get("last_time")) if v}
    first_upper = next((t for t, bar in bars.items() if bar["price"] == info["upper_price"]), None)
    if first_upper:
        target.add(first_upper)
    stamps = {t: bars[t] for t in sorted(target) if t in bars}
    info["trades"].update(_minute_trades(day, symbol, stamps))


def collect(archive, day, rows):
    """Called by the daily leaderboard worker. Only save floor-to-ceiling evidence."""
    stamp = db.now_iso()
    if day != stamp[:10]:
        return
    pool = {r["code"]: r for r in rows if intraday.is_mainboard(r["code"]) and not db.is_st_name(r["name"])
            and r.get("first_time") and r.get("close")}
    if not pool:
        return
    saved = read_checks(archive, day)
    pending = []
    try:
        for code, quote in _floor_quotes(day, pool):
            row = pool[code]
            old = saved.get(code, {})
            info = {**old, **quote} if old.get("upper_price") == quote["upper_price"] else quote
            info["trades"] = dict(info.get("trades", {}))
            if stamp[11:19] < "15:00:00" and row.get("last_time") and not info.get("receipt"):
                info.update(receipt=row["last_time"], received_at=stamp[11:19])
            # A confirmed print at the original clock needs no further sampling.
            if info["trades"].get(row["first_time"]) != info["upper_price"]:
                try:
                    _sample(day, row, info, stamp[11:19])
                except (requests.RequestException, ValueError, TypeError) as exc:
                    logging.warning("%s %s 首封成交暂未核实：%s", day, code, exc)
            if info != old:
                pending.append((day, code, json.dumps(info, ensure_ascii=False)))
    except (requests.RequestException, UnicodeError) as exc:
        logging.warning("%s 首封盘口暂未取得：%s", day, exc)
    if not pending:
        return
    with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS first_seal_checks(
            date TEXT, code TEXT, evidence TEXT NOT NULL, PRIMARY KEY(date,code))""")
        conn.executemany("INSERT OR REPLACE INTO first_seal_checks VALUES (?,?,?)", pending)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='query_revisions'").fetchone():
            conn.execute("INSERT OR REPLACE INTO query_revisions VALUES (?,randomblob(16))", (day,))

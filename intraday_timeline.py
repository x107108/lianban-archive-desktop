"""Read-only, reproducible observations from the closing pool and minute cache."""
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
from statistics import median

import database as db
import first_seal
import intraday
import leader_auctions
import live_pool
import market_values
import provider

SEAL_KINDS = ("seal", "relock", "last_seal")


def cached_seal_times(archive_path, day):
    path = intraday.store_path(archive_path)
    if not path.exists():
        return None
    with closing(sqlite3.connect(path)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='seal_times'").fetchone():
            return None
        row = conn.execute("SELECT stocks_json,source,fetched_at,raw_path FROM seal_times WHERE date=?", (day,)).fetchone()
    if not row:
        return None
    stocks_json, source, fetched_at, raw_path = row
    stocks = json.loads(stocks_json)
    fields = ("total_market_cap", "open_times")
    if source == provider.EASTMONEY_SEAL_SOURCE and raw_path and any(
        stock.get(field) is None for stock in stocks.values() for field in fields
    ):
        # Older cache rows omitted these fields from the saved response.
        raw = path.parent / "raw" / Path(raw_path).name
        try:
            records = provider.normalize_eastmoney_seal_times(json.loads(raw.read_text(encoding="utf-8")), day, str(raw))
        except (OSError, ValueError, provider.ProviderError):
            records = []
        for record in records:
            stock = stocks.get(record["code"])
            if not stock or not stock.get("close") or cents(stock["close"]) != cents(record["close"]):
                continue
            for field in fields:
                if stock.get(field) is None and record.get(field) is not None:
                    stock[field] = record[field]
    return {"stocks": stocks, "source": source, "fetched_at": fetched_at, "raw_path": raw_path}


def collect_seal_times(archive_path, day, *, force=False, details=False, after_close=False):
    """Supplement source clocks for confirmed and provisional pools."""
    intraday.validate_day(day)
    now = datetime.now(db.TZ)
    today = day == now.date().isoformat()
    with closing(db.connect(archive_path)) as conn:
        confirmed = conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (day,)).fetchone()
        snapshot = live_pool.snapshot(conn, day) if not confirmed else None
        if not confirmed and not snapshot:
            raise ValueError("该日尚无已确认或盘中暂定的涨停池")
        records = snapshot["records"] if snapshot else conn.execute(
            "SELECT code,close,first_time,last_time FROM events WHERE date=?", (day,))
        pool = {row["code"]: dict(row) for row in records}
    cached = cached_seal_times(archive_path, day)
    fresh = cached and not force and (not today or now - datetime.fromisoformat(cached["fetched_at"]) < timedelta(seconds=55))
    needs_details = details and cached and any("total_market_cap" not in row for row in cached["stocks"].values())
    if fresh and not needs_details:
        return {"date": day, "count": len(cached["stocks"]), "cached": True}
    raw_dir = intraday.store_path(archive_path).parent / "raw"
    raw_path = raw_dir / Path(cached["raw_path"]).name if cached and cached["raw_path"] else None
    result = backup = source_error = None
    try:
        if fresh and needs_details and cached["source"] == provider.SOURCE and raw_path and raw_path.is_file():
            records, note = provider.normalize_pool(json.loads(raw_path.read_text(encoding="utf-8")), day)
            result = provider.DayResult(day, records, "ok" if records else "empty", note, str(raw_path), cached["source"])
        elif today:
            response = provider._get(provider.POOL_URL, {"pool_name": "limit_up"}, attempts=1)
            raw_path = provider._save_raw(f"xgb_clocks_{day}", response, raw_dir)
            records, note = provider.normalize_pool(response.json(), day)
            result = provider.DayResult(day, records, "ok" if records else "empty", note, raw_path)
        else:
            result = provider._historical_day(day, raw_dir, attempts=1)
    except (ValueError, provider.ProviderError) as error:
        source_error = error

    primary = {row["code"]: row for row in result.records
               if row["code"] in pool and matches_clock_price(pool[row["code"]], row)} if result and result.status == "ok" else {}
    saved = cached["stocks"] if cached else {}
    missing = {code for code, stock in pool.items() if stock["close"] and seal_second(stock["first_time"]) is None
               and not any(matches_clock_price(stock, row) and seal_second(row.get("first_time")) is not None
                           for row in (saved.get(code), primary.get(code)))}
    if after_close:
        missing.update(code for code, stock in pool.items() if stock["close"] and seal_second(stock["last_time"]) is None
                       and not any(matches_clock_price(stock, row) and seal_second(row.get("last_time")) is not None
                                   for row in (saved.get(code), primary.get(code))))
    supplements = {}
    if missing or not primary:
        try:
            backup = provider.fetch_eastmoney_seal_times(day, raw_dir)
        except (ValueError, provider.ProviderError) as error:
            source_error = error
        if backup and backup.status == "ok":
            for row in backup.records:
                code = row["code"]
                if code in missing and matches_clock_price(pool[code], row):
                    first = seal_second(row.get("first_time"))
                    last = seal_second(pool[code]["last_time"])
                    if first is not None and (last is None or first <= last):
                        supplements[code] = row

    if not primary and not supplements:
        if source_error and not (backup and backup.status == "ok"):
            raise source_error
        if not (cached and backup and backup.status == "ok"):
            raise ValueError("该日来源暂未提供可核验的秒级封板时间")
    updates = {**primary, **{code: {**primary.get(code, {}), **row} for code, row in supplements.items()}}
    source_result = result if primary else backup
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        latest = conn.execute("SELECT stocks_json,source FROM seal_times WHERE date=?", (day,)).fetchone()
        stocks = {code: {"clock_source": latest["source"], **row} for code, row in json.loads(latest["stocks_json"]).items()} if latest else {}
        if not updates:
            conn.execute("UPDATE seal_times SET fetched_at=? WHERE date=?", (db.now_iso(), day))
            return {"date": day, "count": len(stocks), "cached": True}
        for code, row in updates.items():
            previous = stocks.get(code)
            fallback = code in supplements
            clocks = {key: row.get(key) for key in ("close", "first_time", "last_time", "open_times", "total_market_cap")}
            clocks["clock_source"] = backup.source if fallback else result.source
            if fallback:
                preferred = primary.get(code) or previous
                if (matches_clock_price(row, preferred) and seal_second(preferred.get("first_time")) is not None
                        and seal_second(preferred.get("last_time")) is None):
                    clocks.update(first_time=preferred["first_time"], clock_source=preferred.get("clock_source", result.source if result else backup.source))
                    if clocks.get("last_time") and clocks["first_time"] > clocks["last_time"]:
                        clocks["last_time"] = None
            if matches_clock_price(row, previous):
                known_first = seal_second(previous.get("first_time"))
                if fallback and known_first is not None:
                    if (after_close and not previous.get("last_time") and clocks.get("last_time")
                            and previous["first_time"] <= clocks["last_time"]):
                        previous["last_time"] = clocks["last_time"]
                    continue
                if seal_second(clocks["first_time"]) is None and known_first is not None:
                    clocks["clock_source"] = previous["clock_source"]
                    clocks["first_time"] = previous["first_time"]
                known_last = seal_second(previous.get("last_time"))
                new_first = seal_second(clocks["first_time"])
                if fallback and known_last is not None and (new_first is None or new_first <= known_last):
                    clocks["last_time"] = previous["last_time"]
                for field in ("first_time", "last_time", "open_times", "total_market_cap"):
                    if clocks[field] is None:
                        clocks[field] = previous.get(field)
            stocks[code] = clocks
        conn.execute("INSERT INTO seal_times VALUES (?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET stocks_json=excluded.stocks_json,source=excluded.source,fetched_at=excluded.fetched_at,raw_path=excluded.raw_path",
                     (day, json.dumps(stocks), source_result.source, db.now_iso(), source_result.raw_path))
    return {"date": day, "count": len(stocks), "cached": False}


def leader_auction_candidates(archive_path, day, *, supplement_times=False, after_close=False):
    with closing(db.connect(archive_path)) as conn:
        snapshot = live_pool.snapshot(conn, day)
        rows = snapshot["records"] if snapshot else [dict(row) for row in conn.execute(
            "SELECT code,name,close,first_time,last_time,open_times FROM events WHERE date=?", (day,))]
    apply_seal_times(rows, cached_seal_times(archive_path, day))
    def missing_clocks():
        return sum(seal_second(row.get("first_time")) is None
                   or (after_close and seal_second(row.get("last_time")) is None) for row in rows)

    if supplement_times and missing_clocks():
        from provider import ProviderError
        try:
            if after_close:
                collect_seal_times(archive_path, day, force=True, after_close=True)
            else:
                collect_seal_times(archive_path, day, force=True)
        except (ValueError, ProviderError) as exc:
            logging.warning("%s 早盘换手板自动采集 %s 封板时间暂未补齐：%s", db.now_iso(), day, exc)
        else:
            apply_seal_times(rows, cached_seal_times(archive_path, day))
    if supplement_times:
        first_seal.collect(archive_path, day, rows)
    missing = missing_clocks()
    first_seal.verify(archive_path, day, rows)
    candidates = []
    for row in rows:
        second = seal_second(row.get("first_time"))
        if second is not None and 34200 <= second <= 41400 and row.get("close"):
            candidates.append((second, row["code"]))
    return [code for _, code in sorted(candidates)], missing


def collect_leader_auctions(archive_path, day, *, retry=False):
    codes, _ = leader_auction_candidates(archive_path, day, supplement_times=retry)
    return leader_auctions.collect(archive_path, day, codes, retry=retry)


def date_leaders(archive_path, day, pool, *, previous=None, free_float=None):
    """Rank first boards and consecutive boards using the same dated sources."""
    cached = cached_seal_times(archive_path, day)
    auction_prices = leader_auctions.cached_prices(archive_path, day) if pool else {}
    if free_float is None:
        free_float = market_values.cached_free_float_shares(archive_path, day, previous) if pool else {"stocks": {}, "exact_date": True}
    first = rank_date_leaders([stock for stock in pool if stock["boards"] == 1], cached, free_float, auction_prices,
                              archive_path=archive_path, day=day)
    consecutive = rank_date_leaders([stock for stock in pool if stock["boards"] >= 2], cached, free_float, auction_prices,
                                    archive_path=archive_path, day=day)
    return {**first, "consecutive": consecutive, "needs_collection": first["needs_collection"] or consecutive["needs_collection"]}


def rank_date_leaders(pool, cached, free_float, auction_prices, *, archive_path=None, day=None):
    rows, micro = [dict(stock) for stock in pool], []
    missing_caps = 0
    retry_free_float = free_float.get("retry_due", not free_float["exact_date"])
    needs_collection = apply_seal_times(rows, cached)
    if rows and archive_path:
        first_seal.verify(archive_path, day, rows, matches=auction_prices)
    for row in rows:
        cap = market_values.free_float_cap_fields(row, free_float["stocks"].get(row["code"]))
        row.update(cap)
        if cap:
            micro.append(row)
        else:
            missing_caps += 1
    leaders = rank_session_leaders(rows, auction_prices)
    micro.sort(key=lambda row: (row["free_float_market_cap"], clock_seconds(row["first_time"]) if clock_seconds(row["first_time"]) is not None else 86400, row["code"]))
    return {**leaders,
            "micro": {"rows": micro[:3], "missing": missing_caps, "needs_collection": bool(missing_caps and retry_free_float),
                      "retry_at": free_float.get("retry_at") if missing_caps else None,
                      "note": free_float.get("note", "") if missing_caps else ""},
            "needs_collection": bool(pool) and (needs_collection or bool(leaders["morning"]["auction_missing"]) or bool(missing_caps and retry_free_float))}


def rank_session_leaders(pool, auction_prices):
    """Rank by first seal after any dated supplements, independent of market caps."""
    morning, afternoon = [], []
    missing_times = missing_auctions = 0
    for row in pool:
        second = clock_seconds(row.get("first_time"))
        if second is None or not (33900 <= second <= 41400 or 46800 <= second <= 54000):
            missing_times += 1
            continue
        if 34200 <= second <= 41400:
            match = auction_prices.get(row["code"])
            # Stocks in this pool sealed at the limit; an A-share price tick is one cent.
            if match is None or not row.get("close"):
                missing_auctions += 1
            elif cents(row["close"]) - cents(match) > 2:
                morning.append(row)
        if second >= 46800:
            afternoon.append(row)
    for rows in (morning, afternoon):
        rows.sort(key=lambda row: (clock_seconds(row["first_time"]), row["code"]))
    return {"morning": {"rows": morning[:3], "missing": missing_times + missing_auctions, "auction_missing": missing_auctions,
                        "note": "早盘换手板需核实 09:25 竞价成交价后才能入榜" if missing_auctions else ""},
            "afternoon": {"rows": afternoon[:3], "missing": missing_times}}


def apply_seal_times(pool, cached):
    unmatched = False
    for stock in pool:
        supplement = cached["stocks"].get(stock["code"]) if cached else None
        if not matches_clock_price(stock, supplement):
            unmatched = True
            continue
        for field in ("open_times", "total_market_cap"):
            if stock.get(field) is None and supplement.get(field) is not None:
                stock[field] = supplement[field]
        for field in ("first_time", "last_time"):
            if seal_second(stock.get(field)) is None and seal_second(supplement.get(field)) is not None:
                stock[field] = supplement[field]
                if field == "first_time":
                    stock["clock_source"] = supplement.get("clock_source", cached["source"])
    return unmatched


def enrich_seal_times(archive_path, day, pool):
    cached = cached_seal_times(archive_path, day)
    apply_seal_times(pool, cached)
    first_seal.verify(archive_path, day, pool)
    return {"cached": cached is not None, "missing": sum(seal_second(stock.get("first_time")) is None for stock in pool)}


def matches_clock_price(stock, clocks):
    return bool(clocks and stock.get("close") and clocks.get("close") and cents(stock["close"]) == cents(clocks["close"]))


def clock_seconds(clock):
    if not isinstance(clock, str) or not re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?", clock):
        return None
    parts = list(map(int, clock.split(":")))
    hour, minute, second = parts[0], parts[1], parts[2] if len(parts) > 2 else 0
    return hour * 3600 + minute * 60 + second if hour < 24 and minute < 60 and second < 60 else None


def seal_second(clock):
    second = clock_seconds(clock)
    if second is not None and (33900 <= second <= 41400 or 46800 <= second <= 54000):
        return second


def regular_time(clock):
    second = clock_seconds(clock)
    return second is not None and (34200 <= second <= 41400 or 46800 <= second <= 54000)


def cents(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def rapid_moves(points, previous_close):
    """Keep the first 3-point crossing of each wave in contiguous minute data."""
    if not previous_close or previous_close <= 0:
        return []
    moves, recent, wave, previous_minute = [], [], None, None
    for point in points:
        if not regular_time(point["time"]):
            continue
        minute = clock_seconds(point["time"]) // 60
        current = {"minute": minute, "time": point["time"], "price": point["price"]}
        if previous_minute is None or minute - previous_minute != 1:
            recent, wave = [], None
        previous_minute = minute
        recent = [p for p in recent if minute - p["minute"] <= 5]
        if wave:
            extreme, direction = wave["extreme"], wave["direction"]
            if (current["price"] - extreme["price"]) * direction > 0:
                wave["extreme"] = current
            elif (extreme["price"] - current["price"]) * direction / previous_close * 100 >= 1 - 1e-9 or minute - extreme["minute"] >= 5:
                # A one-point reversal or five minutes without a new extreme
                # starts a new wave; carry its turning point into the new leg.
                recent = [extreme] if minute - extreme["minute"] <= 5 else []
                wave = None
        if wave is None and recent:
            low, high = min(recent, key=lambda p: p["price"]), max(recent, key=lambda p: p["price"])
            candidates = [(low, 1), (high, -1)]
            candidates = [(start, direction) for start, direction in candidates
                          if (current["price"] - start["price"]) * direction / previous_close * 100 >= 3 - 1e-9]
            if candidates:
                start, direction = max(candidates, key=lambda item: item[0]["minute"])
                change = (current["price"] - start["price"]) / previous_close * 100
                moves.append({"kind": "rapid_up" if direction > 0 else "rapid_down", "time": current["time"],
                              "label": "快速涨幅" if direction > 0 else "快速跌幅", "price": current["price"],
                              "start_time": start["time"], "start_price": start["price"],
                              "change_pp": round(change, 4), "duration_minutes": minute - start["minute"],
                              "from_pct": round((start["price"] / previous_close - 1) * 100, 4),
                              "to_pct": round((current["price"] / previous_close - 1) * 100, 4)})
                wave = {"direction": direction, "extreme": current}
        recent.append(current)
    return moves


def stock_events(stock, points, auction=None, multiple=10, *, previous_close=None, source=None):
    """Minute observations never claim to reconstruct intra-minute order books."""
    events = []
    limit = cents(stock["close"]) if stock.get("close") and math.isfinite(float(stock["close"])) and float(stock["close"]) > 0 else None
    first = stock.get("first_time")
    first_second = clock_seconds(first)

    def add(kind, label, clock, precision, detail, **fields):
        second = clock_seconds(clock)
        if not regular_time(clock):
            return
        events.append({"id": f"{stock['code']}-{kind}-{clock}", "code": stock["code"],
                       "name": stock["name"], "boards": stock["boards"], "kind": kind,
                       "label": label, "time": clock, "minute": second // 60,
                       "precision": precision, "detail": detail, **fields})

    if first_second is not None:
        add("seal", "首次封板", first, "source", f"{stock.get('clock_source', '当日收盘涨停池')}提供的首次封板时间")
    last = stock.get("last_time")
    last_second = clock_seconds(last)
    if first_second is not None and last_second is not None and last_second > first_second:
        add("last_seal", "最终封板", last, "source", f"{stock.get('clock_source', '当日收盘涨停池')}提供的最后封板时间")

    adjusted = points
    match = (auction or {}).get("points", [])
    match = next((p for p in match if p.get("time") == "09:25"), None)
    if match:
        adjusted = list(points)
        for index, point in enumerate(adjusted):
            if intraday.tencent_rounded_opening(source, point, match):
                adjusted[index] = dict(point, volume=0)
            elif (point["time"] == "09:30" and point["volume"] >= match["volume"]
                  or source == intraday.TDX_MINUTE_SOURCE and intraday.tdx_opening_overlap(point, match)):
                adjusted[index] = dict(point, volume=point["volume"] - match["volume"])
    day_volume = sum(p["volume"] for p in adjusted)
    first_minute = first_second // 60 if first_second is not None and (regular_time(first) or first_second == 33900) else next(
        (clock_seconds(p["time"]) // 60 for p in adjusted if regular_time(p["time"]) and limit is not None and cents(p["price"]) == limit), None)
    seen_limit, previous, recent = False, None, []
    for point in adjusted:
        minute = clock_seconds(point["time"]) // 60
        at_limit = limit is not None and cents(point["price"]) == limit
        adjacent = previous is not None and minute - previous["minute"] == 1
        if not adjacent:
            recent = []
        if at_limit:
            if not seen_limit:
                if first_second is None:
                    add("seal", "涨停价出现", point["time"], "minute", "本地分时首次观察到涨停价，不等同于全天首次封板", price=point["price"])
                seen_limit = True
            elif adjacent and not previous["at_limit"]:
                add("relock", "回封观察", point["time"], "minute", "相邻分钟价格由低于涨停价回到涨停价", price=point["price"])
        elif adjacent and previous["at_limit"]:
            add("break", "开板观察", point["time"], "minute", "相邻分钟价格由涨停价降至涨停价以下", price=point["price"])
        if len(recent) >= 5 and 570 < minute < 897:
            baseline = median(recent[-5:])
            volume = point["volume"]
            if baseline > 0 and volume >= multiple * baseline and volume >= max(10000, day_volume * .005):
                phase = "unknown" if first_minute is None else "before" if minute < first_minute else "after" if minute > first_minute else "at"
                label = {"before": "涨停前放量", "after": "涨停后放量", "at": "涨停当分钟放量", "unknown": "放量（时点缺失）"}[phase]
                add("volume", label, point["time"], "minute", "本分钟量达到此前连续5分钟中位数的指定倍数，且不低于日内量0.5%和100手；按已知首次涨停时点区分前后，同一分钟不推断先后，开板后仍归涨停后",
                    volume=volume, baseline=baseline, ratio=round(volume / baseline, 2), price=point["price"], volume_phase=phase)
        recent.append(point["volume"])
        previous = {"minute": minute, "at_limit": at_limit}
    for move in rapid_moves(adjusted, previous_close):
        add(move["kind"], move["label"], move["time"], "minute",
            f"{move['start_time']}—{move['time']}，{move['duration_minutes']}分钟内涨跌幅由{move['from_pct']:+.2f}%变为{move['to_pct']:+.2f}%，变化{move['change_pp']:+.2f}个百分点；同一波首次达到3个百分点时记录，反向回撤1个百分点或5分钟未创新极值后重新识别",
            **{key: value for key, value in move.items() if key not in ("kind", "label", "time")})
    return events


def associate(events, window):
    events = sorted((event for event in events if regular_time(event.get("time"))),
                    key=lambda e: (e["minute"], clock_seconds(e["time"]), -e["boards"], e["code"], e["kind"]))
    for index, event in enumerate(events):
        event["related"] = []
        if event["kind"] not in SEAL_KINDS:
            continue
        for other_index, other in enumerate(events):
            simultaneous = other["kind"] in SEAL_KINDS
            if other["kind"] not in (*SEAL_KINDS, "break", "volume") or (simultaneous and other_index <= index):
                continue
            delta = other["minute"] - event["minute"]
            if other["code"] != event["code"] and abs(delta) <= window:
                event["related"].append({k: v for k, v in other.items() if k != "related"} |
                                        {"delta": delta, "interaction_kind": "simultaneous" if simultaneous else other["kind"]})
    return events


def interaction_groups(events, window):
    """Cross-stock seal/seal or seal/change pairs, without unbounded temporal chaining."""
    groups, pending = [], None

    def finish(group):
        ordered = sorted(group["events"].values(), key=lambda e: (e["minute"], clock_seconds(e["time"]), -e["boards"], e["code"], e["kind"]))
        codes = {event["code"] for event in ordered}
        if len(codes) < 2:
            return
        groups.append({"id": "interaction-" + group["anchors"][0],
                       "start": ordered[0]["time"][:5], "end": ordered[-1]["time"][:5],
                       "minute": ordered[0]["minute"], "end_minute": ordered[-1]["minute"],
                       "stock_count": len(codes), "events": ordered,
                       "kinds": sorted({link["kind"] for link in group["links"]}),
                       "links": group["links"]})

    for anchor in sorted((event for event in events if regular_time(event.get("time"))),
                         key=lambda e: (e["minute"], clock_seconds(e["time"]), e["id"])):
        if anchor["kind"] not in SEAL_KINDS:
            continue
        peers = [event for event in anchor.get("related", [])
                 if event["code"] != anchor["code"] and event["kind"] in (*SEAL_KINDS, "break", "volume")
                 and regular_time(event.get("time"))
                 and abs(event["minute"] - anchor["minute"]) <= window]
        if not peers:
            continue
        members = {event["id"]: {k: v for k, v in event.items() if k not in ("related", "delta", "interaction_kind")} for event in [anchor, *peers]}
        low, high = min(event["minute"] for event in members.values()), max(event["minute"] for event in members.values())
        if pending and (anchor["minute"] - pending["last_anchor"] > window
                        or max(high, pending["high"]) - min(low, pending["low"]) > 2 * window):
            finish(pending)
            pending = None
        if pending is None:
            pending = {"anchors": [], "events": {}, "links": [], "low": low, "high": high}
        pending["anchors"].append(anchor["id"])
        pending["events"].update(members)
        pending["links"].extend({"anchor_id": anchor["id"], "event_id": event["id"],
                                 "delta": event["minute"] - anchor["minute"],
                                 "kind": "simultaneous" if event["kind"] in SEAL_KINDS else event["kind"]} for event in peers)
        pending["low"], pending["high"] = min(low, pending["low"]), max(high, pending["high"])
        pending["last_anchor"] = anchor["minute"]
    if pending:
        finish(pending)
    return sorted(groups, key=lambda group: (group["minute"], group["end_minute"], group["id"]))


def timeline(archive_path, day, window=2, multiple=10, *, exclude_gem=True, include_live=False):
    intraday.validate_day(day)
    if not isinstance(window, int) or not 0 <= window <= 10:
        raise ValueError("关联窗口应为0至10分钟，0表示同一分钟")
    if not math.isfinite(float(multiple)) or not 10 <= float(multiple) <= 100:
        raise ValueError("放量倍数应为10至100倍")
    if not isinstance(exclude_gem, bool):
        raise ValueError("创业板屏蔽选项无效")
    multiple = float(multiple)
    with closing(db.connect(archive_path)) as conn:
        if day not in intraday.trading_dates(conn, include_live=include_live):
            raise ValueError("该日期不在项目已知交易日历中")
        snapshot = live_pool.snapshot(conn, day) if include_live else None
        records = snapshot["records"] if snapshot else conn.execute("SELECT date,code,name,boards,close,first_time,last_time,open_times FROM events WHERE date=? ORDER BY boards DESC,code", (day,))
        pool = [dict(r) for r in records
                if (intraday.is_mainboard(r["code"]) or not exclude_gem and db.market_for(r["code"]) == "创业板")
                and not db.is_st_name(r["name"])]
        db.enrich_industries(conn, pool)
    time_coverage = enrich_seal_times(archive_path, day, pool)
    matched = leader_auctions.cached_prices(archive_path, day) if pool else {}
    time_coverage["auction_missing"] = sum(
        row["code"] not in matched and bool(row.get("close")) and (second := clock_seconds(row.get("first_time"))) is not None
        and 34200 <= second <= 41400 for row in pool
    )
    if snapshot:
        for stock in pool:
            stock.setdefault("clock_source", "盘中暂定池")
    sessions, errors = intraday._cached(archive_path, day=day, detail=True)
    events, jobs, analyzed, partial = [], [], 0, 0
    for stock in pool:
        stock["initials"] = db.stock_initials(stock["name"])
        cached = sessions.get((day, stock["code"]))
        points = json.loads(cached["points_json"]) if cached else []
        auction = intraday.auction_view(archive_path, day, stock["code"]) if points else {}
        if points:
            analyzed += 1
            partial += cached["status"] != "ok"
        if not points or cached["status"] != "ok":
            jobs.append({"code": stock["code"], "name": stock["name"], "force": bool(points)})
        elif auction.get("status", "unchecked") == "unchecked" or auction.get("retryable"):
            jobs.append({"code": stock["code"], "name": stock["name"], "force": False, "auction_only": True})
        events.extend(stock_events(stock, points, auction, multiple, previous_close=cached["previous_close"] if cached else None,
                                   source=cached["source"] if cached else None))
    events = associate(events, window)
    return {"date": day, "window": window, "multiple": multiple, "pool": pool, "provisional": bool(snapshot),
            "scope": {"start_time": "09:30", "exclude_st": True, "exclude_gem": exclude_gem},
            "coverage": {"total": len(pool), "analyzed": analyzed, "partial": partial, "missing": len(pool) - analyzed},
            "jobs": jobs, "events": events, "interactions": interaction_groups(events, window), "time_coverage": time_coverage, "generated_at": db.now_iso()}

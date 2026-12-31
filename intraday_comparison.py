"""Dated intraday comparison reads and active-candidate collection."""
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
import json
import re
import sqlite3

import database as db
import intraday
import live_pool


COMPARISON_CODE = re.compile(r"(?:00|60|30|92)[0-9]{4}|[48][0-9]{5}")


def view(archive_path, day, *, include_live=False, code=None):
    intraday.validate_day(day)
    with closing(db.connect(archive_path)) as conn:
        dates = intraday.trading_dates(conn, include_live=include_live)
        if day not in dates:
            raise ValueError("请选择项目已知的交易日")
        previous_day = max((date for date in dates if date < day), default=None)
        previous_pool = conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (previous_day,)).fetchone()
        previous = {row["code"]: row["boards"] for row in conn.execute("SELECT code,boards FROM events WHERE date=?", (previous_day,))}
        previous_snapshot = live_pool.snapshot(conn, previous_day) if include_live and previous_day else None
        if previous_snapshot:
            previous = {row["code"]: row["boards"] for row in previous_snapshot["records"]}
        identity_known = bool(previous_pool or previous_snapshot)
        current_pool = conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (day,)).fetchone()
        current = {row["code"]: dict(row) for row in conn.execute("SELECT code,boards,close,pct_change FROM events WHERE date=?", (day,))}
        halted = intraday.halted_codes(conn, day)
        members = {row["code"]: dict(row) for row in conn.execute("SELECT code,name,market FROM stocks" + (" WHERE code=?" if code else ""), (code,) if code else ())}
        members.update({row["code"]: row for row in intraday.catalog(archive_path) if not code or row["code"] == code})
        # Prefer a name known on or before the selected date, including former ST names.
        if code:
            names = conn.execute("SELECT code,name,market FROM events WHERE date<=? AND code=? ORDER BY date DESC LIMIT 1", (day, code))
        else:
            names = conn.execute("SELECT code,name,market FROM (SELECT code,name,market,ROW_NUMBER() OVER(PARTITION BY code ORDER BY date DESC) AS n FROM events WHERE date<=?) WHERE n=1", (day,))
        for row in names:
            members[row["code"]] = dict(row)
        snapshot = live_pool.snapshot(conn, day) if include_live else None
        if snapshot:
            members.update({row["code"]: dict(row) for row in snapshot["records"]})
            current = {row["code"]: row for row in snapshot["records"]}
        pool_known = bool(current_pool or snapshot)
    sessions, _ = intraday._cached(archive_path, day=day, code=code, detail=True)
    auctions = {}
    path = intraday.store_path(archive_path)
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            params = (day, code) if code else (day,)
            for context_code, stock_json in conn.execute("SELECT code,stock_json FROM session_context WHERE date=?" + (" AND code=?" if code else ""), params):
                members[context_code] = json.loads(stock_json)
            for auction_code, points_json in conn.execute("SELECT code,points_json FROM auctions WHERE date=?" + (" AND code=?" if code else ""), params):
                auctions[auction_code] = next((point for point in json.loads(points_json) if point["time"] == "09:25"), None)
    rows = []
    for stock_code, stock in sorted(members.items()):
        if (code and stock_code != code) or not COMPARISON_CODE.fullmatch(stock_code):
            continue
        session = sessions.get((day, stock_code)) if stock_code not in halted else None
        name = stock["name"]
        row = {"code": stock_code, "name": name, "initials": db.stock_initials(name),
               "boards": current.get(stock_code, {}).get("boards", 0) if pool_known else None,
               "yesterday": previous.get(stock_code, 0) if identity_known else None,
               "is_st": db.is_st_name(name), "is_gem": stock_code.startswith("30"),
               "is_bse": db.market_for(stock_code) == "北交所",
               "status": session["status"] if session else "halted" if stock_code in halted else "missing", "points": []}
        if code and current_pool and not snapshot and stock_code in current:
            row.update(close=current[stock_code]["close"], pct_change=current[stock_code]["pct_change"])
        if session and session["previous_close"] > 0:
            row.update(previous_close=session["previous_close"], source=session["source"], fetched_at=session["fetched_at"])
            previous_close = Decimal(str(session["previous_close"]))
            # Main-board ST shares use the ordinary 10% band from 2026-07-06.
            rate = Decimal(".30" if row["is_bse"] else ".20" if row["is_gem"] else ".05" if row["is_st"] and day < "2026-07-06" else ".10")
            tick = Decimal(".01")
            row["limit_up_price"] = float(max(previous_close + tick, (previous_close * (1 + rate)).quantize(tick, rounding=ROUND_HALF_UP)))
            row["limit_down_price"] = float(max(tick, min(previous_close - tick, (previous_close * (1 - rate)).quantize(tick, rounding=ROUND_HALF_UP))))
            auction = auctions.get(stock_code)
            tdx_intervals = session["source"] == intraday.TDX_MINUTE_SOURCE
            for point in json.loads(session["points_json"]):
                volume = point["volume"]
                if auction and intraday.tencent_rounded_opening(session["source"], point, auction):
                    volume = 0
                elif auction and ((point["time"] == "09:30" and volume >= auction["volume"] and point["amount"] + .1 >= auction["amount"])
                                  or tdx_intervals and intraday.tdx_opening_overlap(point, auction)):
                    volume -= auction["volume"]
                row["points"].append([point["time"], point["price"], volume / 100])
        rows.append(row)
    chart_rows = [row for row in rows if row["points"]]
    if chart_rows:
        profiles = [{"code": row["code"]} for row in chart_rows]
        with closing(db.connect(archive_path)) as conn:
            db.enrich_industries(conn, profiles)
            blacklisted = {row[0] for row in conn.execute("SELECT code FROM stock_blacklist")} if include_live else set()
        for row, profile in zip(chart_rows, profiles):
            row.update(tags=profile["tags"], registered_province=profile.get("registered_province"),
                       registered_provinces=profile["registered_provinces"])
            if include_live:
                row.update(blacklisted=row["code"] in blacklisted, note=profile["note"])
    return {"date": day, "previous_date": previous_day, "identity_known": identity_known, "pool_known": pool_known,
            "rows": rows, "cached": len(chart_rows),
            "provisional": bool(snapshot), "scope": "沪深主板、创业板及北交所已知目录；仅比较所选日期已缓存且选区完整的分钟行情"}


def collect(archive_path, day, code):
    """Fill one dated comparison candidate; the UI runs a bounded active-scope queue."""
    import intraday_sources as sources

    if not isinstance(code, str) or not COMPARISON_CODE.fullmatch(code):
        raise ValueError("请输入沪深主板、创业板或北交所六位股票代码")
    detail = view(archive_path, day, include_live=True, code=code)
    if not detail["rows"]:
        raise ValueError("该股票不在已知股票目录中")
    stock = detail["rows"][0]
    if stock["status"] in ("ok", "halted"):
        return detail
    if not sources.ensure_minutes(archive_path, day, stock):
        raise ValueError(f"{stock['name']}未取得所选日分时，请稍后刷新重试")
    return view(archive_path, day, include_live=True, code=code)

"""Serve archive search details from the verified intraday broken-board cache."""
from contextlib import closing
from datetime import time
import json
import re

import requests

import database as db
import intraday
import intraday_sources
import limit_down
import live_pool
import provider


EASTMONEY_URL = "https://push2ex.eastmoney.com/getTopicZBPool"
TDX_SOURCE = limit_down.TDX_SOURCE
EASTMONEY_SOURCE = "东方财富公开炸板池"


def _eastmoney_rows(day):
    compact = day.replace("-", "")
    response = requests.get(EASTMONEY_URL, params={"ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt",
                            "Pageindex": 0, "pagesize": 5000, "sort": "fbt:asc", "date": compact},
                            headers={"User-Agent": provider.UA, "Referer": "https://quote.eastmoney.com/"}, timeout=(3, 5))
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) and payload.get("rc") == 0 else None
    if not isinstance(data, dict) or str(data.get("qdate")) != compact:
        raise ValueError("东方财富炸板池未返回所选日期")
    raw, total = data.get("pool"), data.get("tc")
    if not isinstance(raw, list) or type(total) is not int or total != len(raw):
        raise ValueError("东方财富炸板池名单不完整")
    rows = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("东方财富炸板记录无效")
        code, name = item.get("c"), item.get("n")
        if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code) or code in rows
                or not isinstance(name, str) or not name.strip()):
            raise ValueError("东方财富炸板股票无效")
        price = provider._number(item.get("p"), "收盘价")
        limit = provider._number(item.get("ztp"), "涨停价")
        change = provider._number(item.get("zdp"), "涨跌幅")
        if not 0 < price < limit or change <= -100:
            raise ValueError("东方财富炸板收盘行情无效")
        first, count = None, item.get("zbc")
        if item.get("fbt"):
            clock = str(item["fbt"]).zfill(6)
            if not re.fullmatch(r"[0-9]{6}", clock):
                raise ValueError("东方财富首次封板时间无效")
            first = time(int(clock[:2]), int(clock[2:4]), int(clock[4:])).isoformat()
        rows[code] = {"date": day, "code": code, "name": "".join(name.split()), "market": db.market_for(code),
                      "boards": 0, "stock_type": "broken", "industry": item.get("hybk"), "first_time": first,
                      "broken_time": None, "close": price / 1000, "pct_change": change,
                      "broken_count": count if type(count) is int and count > 0 else None}
    return list(rows.values())


def _tdx_rows(day):
    _, rows = limit_down.tdx_limit_rows(day, 3)
    for row in rows:
        row.update(boards=0, stock_type="broken", broken_time=None)
    return rows


def _collect_fallback(archive_path, day):
    for source, load in ((EASTMONEY_SOURCE, _eastmoney_rows), (TDX_SOURCE, _tdx_rows)):
        try:
            rows = load(day)
        except (requests.RequestException, provider.ProviderError, ValueError):
            continue
        if rows:
            with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
                conn.execute("INSERT OR REPLACE INTO broken_detail_fallbacks VALUES (?,?,?,?)",
                             (day, json.dumps(rows, ensure_ascii=False), source, db.now_iso()))
            return True
    return False


def refresh_pool(archive_path, day):
    """Try the primary on every due refresh, keeping the last good snapshot on failure."""
    try:
        intraday_sources.fetch_broken_pool(archive_path, day)
    except (requests.RequestException, provider.ProviderError, ValueError):
        checked_at = db.now_iso()
        # Wait for the published closing lists before accepting a fallback as final.
        if f"{day}T15:00:00" <= checked_at < f"{day}T15:30:00":
            return False
        return _collect_fallback(archive_path, day)
    return True


def view(conn, archive_path, day, *, refresh=False,
         exclude_st=False, exclude_gem=False, exclude_star=False, exclude_bse=False):
    pool = intraday.broken_pool_view(archive_path, day, include_fallback=True)
    close = f"{day}T15:00:00"
    known_day = bool(pool["fetched_at"]) or day in intraday.trading_dates(conn, include_live=True)
    failed = False
    if refresh and known_day and pool["needs_collection"] and (pool["fetched_at"] or "") < close:
        failed = not refresh_pool(archive_path, day)
        if not failed:
            pool = intraday.broken_pool_view(archive_path, day, include_fallback=True)
    fetched_at = pool["fetched_at"]
    needs_collection = known_day and pool["needs_collection"] and (fetched_at or "") < close
    rows = []
    if pool["rows"]:
        # A confirmed limit-up takes precedence over any broken-board cache.
        sealed = {row[0] for row in conn.execute("SELECT code FROM events WHERE date=? AND boards>0", (day,))}
        live = live_pool.snapshot(conn, day)
        if live and live["fetched_at"] >= fetched_at:
            sealed.update(row["code"] for row in live["records"])
        for record in pool["rows"]:
            code, name = record["code"], record["name"]
            market = db.market_for(code)
            if (code in sealed or (exclude_st and db.is_st_name(name)) or (exclude_gem and market == "创业板")
                    or (exclude_star and market == "科创板") or (exclude_bse and market == "北交所")):
                continue
            rows.append({**record, "date": day, "market": market, "broken": True, "initials": db.stock_initials(name)})

    db.enrich_industries(conn, rows, as_of=day)
    if rows:
        codes = [row["code"] for row in rows]
        known = {row[0] for row in conn.execute("SELECT code FROM stocks WHERE code IN ("
                                               + ",".join("?" for _ in codes) + ")", codes)}
        blacklist = {row[0] for row in conn.execute("SELECT code FROM stock_blacklist")}
        for row in rows:
            row.update(archived=row["code"] in known, blacklisted=row["code"] in blacklist)
        rows.sort(key=lambda row: (row["broken_time"] or "99:99:99", row["code"]))

    provisional = bool(fetched_at and fetched_at < close)
    if pool["source"] in (EASTMONEY_SOURCE, TDX_SOURCE):
        status, note = "partial", "东方财富备用名单，未提供最后炸板时间。"
        if pool["source"] == TDX_SOURCE:
            note = "通达信备用名单，未提供炸板时间和收盘行情。"
        if provisional and db.now_iso() >= close:
            note = "暂未取得收盘名单，当前展示收盘前的" + note
    elif fetched_at:
        if provisional:
            status = "provisional"
            note = "盘中暂定，回封后可能移出名单。"
            if db.now_iso() >= close:
                note = "暂未取得收盘名单，当前展示收盘前的记录。"
        else:
            status, note = "ok", "已触及涨停但收盘未回封。"
    elif not known_day:
        status, note = "closed", "所选日期暂无可核验的交易日记录。"
    elif failed:
        status, note = "failed", "来源暂未提供该日可核验的炸板名单。"
    else:
        status, note = "missing", "尚未取得该日炸板名单。"
    return {"date": day, "data_status": status, "coverage_note": note,
            "source": pool["source"], "fetched_at": fetched_at, "records_available": bool(fetched_at),
            "needs_collection": needs_collection, "stale": bool(fetched_at and needs_collection),
            "provisional": provisional, "rows": rows, "stats": {"total": len(rows) if fetched_at else None}}

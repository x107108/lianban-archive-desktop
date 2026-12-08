"""Date-verified limit-down pools with source-provided streaks."""
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import json
from pathlib import Path
import re
from threading import Lock

import requests

import provider
from database import market_for
from live_update import CLOSE_READY


HISTORY_SOURCE = "选股宝公开跌停池"
MARKET_SOURCE = "选股宝全市场跌停统计"
LIVE_SOURCE = "东方财富公开跌停池"
MARKET_URL = "https://flash-api.xuangubao.cn/api/market_indicator/line"
LIVE_URL = "https://push2ex.eastmoney.com/getTopicDTPool"
_WRITE_LOCK = Lock()


def _read(url, params, referer):
    response = requests.get(url, params=params, headers={"User-Agent": provider.UA, "Referer": referer},
                            timeout=(3, 6))
    response.raise_for_status()
    return response.json()


def _streak(value, field):
    return None if value in (None, 0, "0") and type(value) is not bool else provider._positive_integer(value, field)


def _rows(raw, day, *, live):
    records = {}
    for item in raw:
        if not isinstance(item, dict):
            raise provider.ProviderError("跌停记录格式无效")
        symbol = item.get("c" if live else "symbol") or ""
        pattern = r"[0-9]{6}" if live else r"[0-9]{6}\.(SS|SH|SZ|BJ)"
        if not isinstance(symbol, str) or not re.fullmatch(pattern, symbol):
            raise provider.ProviderError("跌停记录股票代码无效")
        code = symbol[:6]
        name = item.get("n" if live else "stock_chi_name")
        if not isinstance(name, str) or not name.strip() or code in records:
            raise provider.ProviderError("跌停记录名称缺失或股票重复")
        price = provider._number(item.get("p" if live else "price"), "跌停价")
        change = provider._number(item.get("zdp" if live else "change_percent"), "跌幅")
        if price <= 0 or not (-100 if live else -1) < change < 0:
            raise provider.ProviderError("跌停价或跌幅无效")
        if live:
            boards = _streak(item.get("days"), "days")
            clock = str(item.get("lbt") or "").zfill(6)
            fields = re.fullmatch(r"(\d{2}):?(\d{2}):?(\d{2})", clock)
            last = None
            if fields and any(int(part) for part in fields.groups()):
                last = time(*map(int, fields.groups())).isoformat()
            first = None
        else:
            boards = _streak(item.get("limit_down_days"), "limit_down_days")
            first = provider._time_on_day(item.get("first_limit_down"), "first_limit_down", day)
            last = provider._time_on_day(item.get("last_limit_down"), "last_limit_down", day)
            if first > last:
                first = last = None
        records[code] = {
            "date": day, "code": code, "name": "".join(name.split()), "market": market_for(code),
            "industry": item.get("hybk") if live else None, "boards": boards,
            "close": price / 1000 if live else price, "pct_change": change if live else change * 100,
            "first_time": first, "last_time": last,
        }
    return list(records.values())


def _result(status, records=None, *, source=None, fetched_at=None, note=None):
    return {"status": status, "records": records if records is not None else [],
            "source": source, "fetched_at": fetched_at, "note": note}


def _history(day, checked_at):
    payload = _read(provider.POOL_URL, {"pool_name": "limit_down", "date": day}, "https://xuangubao.cn/")
    if not isinstance(payload, dict) or payload.get("code") != 20000 or "data" not in payload:
        raise provider.ProviderError("选股宝跌停池响应无效")
    for field in ("date", "trade_date", "qdate"):
        if payload.get(field) is not None and str(payload[field]).replace("-", "") != day.replace("-", ""):
            raise provider.ProviderError("选股宝跌停池日期与请求不一致")
    raw = payload["data"]
    if raw is None:
        return _result("missing", source=HISTORY_SOURCE, note="来源暂无该交易日的跌停资料。")
    if not isinstance(raw, list):
        raise provider.ProviderError("选股宝跌停池未返回完整名单")
    return _result("ok", _rows(raw, day, live=False), source=HISTORY_SOURCE, fetched_at=checked_at)


def _market_count(day, checked_minute):
    try:
        payload = _read(MARKET_URL, {"fields": "limit_down_count", "date": day}, "https://xuangubao.cn/")
        rows = payload.get("data") if isinstance(payload, dict) and payload.get("code") == 20000 else None
        if not isinstance(rows, list) or not rows or not isinstance(rows[-1], dict):
            return None
        count, stamp = rows[-1].get("limit_down_count"), rows[-1].get("timestamp")
        if type(count) is not int or count < 0 or type(stamp) is not int:
            return None
        observed = datetime.fromtimestamp(stamp, provider.TZ)
    except (requests.RequestException, ValueError, OSError, OverflowError):
        return None
    expected = datetime.fromisoformat(checked_minute)
    if time(11, 30) < expected.time() < time(13):
        expected = expected.replace(hour=11, minute=30)
    elif expected.time() > time(15):
        expected = expected.replace(hour=15, minute=0)
    if timedelta(0) <= expected - observed <= timedelta(minutes=2):
        return count, observed.isoformat(timespec="seconds")
    return None


def _live_details(day, checked_minute):
    compact = day.replace("-", "")
    payload = _read(LIVE_URL, {"ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt",
                              "Pageindex": 0, "pagesize": 5000, "sort": "fund:asc", "date": compact},
                    "https://quote.eastmoney.com/")
    data = payload.get("data") if isinstance(payload, dict) and payload.get("rc") == 0 else None
    if not isinstance(data, dict) or str(data.get("qdate")) != compact:
        return _result("missing", source=LIVE_SOURCE, note="来源暂无该交易日的跌停资料。")
    raw, count = data.get("pool"), data.get("tc")
    if not isinstance(raw, list) or type(count) is not int or count != len(raw):
        raise provider.ProviderError("东方财富跌停池缺少完整名单")
    return {**_result("provisional", _rows(raw, day, live=True), source=LIVE_SOURCE, fetched_at=checked_minute,
                      note="东方财富盘中跌停池不含 ST 股票。"),
            "source_excludes_st": True}


def _fill_live_first_times(detail, day, checked_minute):
    try:
        payload = _read(provider.POOL_URL, {"pool_name": "limit_down"}, "https://xuangubao.cn/")
    except (requests.RequestException, ValueError, OSError):
        return
    raw = payload.get("data") if isinstance(payload, dict) and payload.get("code") == 20000 else None
    if not isinstance(raw, list):
        return
    compact = day.replace("-", "")
    for field in ("date", "trade_date", "qdate"):
        if payload.get(field) is not None and str(payload[field]).replace("-", "") != compact:
            return

    checked = datetime.fromisoformat(checked_minute)
    latest = min(checked + timedelta(minutes=1), checked.replace(hour=15, minute=0)).strftime("%H:%M:%S")
    by_code = {row["code"]: row for row in detail["records"]}
    for item in raw:
        symbol = item.get("symbol") if isinstance(item, dict) else None
        if not isinstance(symbol, str) or not re.fullmatch(r"[0-9]{6}\.(SS|SH|SZ|BJ)", symbol):
            continue
        row = by_code.get(symbol[:6])
        if row is None or row["first_time"] is not None:
            continue
        try:
            price = provider._number(item.get("price"), "跌停价")
            first = provider._time_on_day(item.get("first_limit_down"), "first_limit_down", day)
            last = provider._time_on_day(item.get("last_limit_down"), "last_limit_down", day)
        except provider.ProviderError:
            continue
        if price == row["close"] and "09:25:00" <= first <= last <= latest and first <= (row["last_time"] or latest):
            row["first_time"] = first
    if any(row["first_time"] for row in detail["records"]):
        detail["note"] += "首次跌停时间由选股宝补充。"


@lru_cache(maxsize=8)
def _live(day, checked_minute):
    market = _market_count(day, checked_minute)
    try:
        detail = _live_details(day, checked_minute)
    except (requests.RequestException, provider.ProviderError, ValueError):
        detail = _result("failed", note="跌停数据暂时无法获取，请稍后重试。")
    if detail["records"]:
        _fill_live_first_times(detail, day, checked_minute)
    if market is None or market[0] < len(detail["records"]):
        return detail
    total, observed = market
    if not total:
        return {**_result("provisional", source=MARKET_SOURCE, fetched_at=observed), "market_count": 0}
    if detail["status"] != "provisional":
        return {**_result("provisional", source=MARKET_SOURCE, fetched_at=observed,
                          note="盘中可核实跌停家数，跌停名单暂未取得。"),
                "market_count": total, "records_available": False}
    return {**detail, "market_count": total}


def snapshot(archive_path, day, *, include_live=True, now=None, cache_only=False):
    """Read the selected day and retain verified history in the active data folder."""
    target = date.fromisoformat(day)
    current = (now or datetime.now(provider.TZ)).astimezone(provider.TZ)
    today = current.date()
    if target > today:
        return _result("missing", note="该日期尚无跌停资料。")
    if target.weekday() >= 5:
        return _result("closed", note="该日期休市。")
    cache = None if str(archive_path) == ":memory:" else Path(archive_path).resolve().parent / "raw" / "limit_down" / f"{day}.json"
    try:
        if cache and cache.is_file():
            return json.loads(cache.read_text(encoding="utf-8"))
        if cache_only:
            return _result("missing")
        if target < today or current.time() >= CLOSE_READY:
            try:
                result = _history(day, current.isoformat(timespec="seconds"))
            except (requests.RequestException, provider.ProviderError, ValueError):
                if target < today or not include_live:
                    raise
                result = _result("failed")
            if result["status"] == "ok":
                if cache:
                    with _WRITE_LOCK:
                        if not cache.is_file():
                            cache.parent.mkdir(parents=True, exist_ok=True)
                            temporary = cache.with_suffix(".tmp")
                            temporary.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                            temporary.replace(cache)
                return result
            if target < today or not include_live:
                return result
        if not include_live or current.time() < time(9, 30):
            return _result("missing", note="该交易日的跌停资料尚未就绪。")
        checked_minute = current.replace(second=0, microsecond=0).isoformat(timespec="seconds")
        return _live(day, checked_minute)
    except (requests.RequestException, provider.ProviderError, OSError, ValueError):
        return _result("failed", note="跌停数据暂时无法获取，请稍后重试。")

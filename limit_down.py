"""Date-verified limit-down pools with source-provided streaks."""
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic

import requests

import exchange_calendar
import provider
from database import market_for
from live_update import CLOSE_READY


HISTORY_SOURCE = "选股宝公开跌停池"
MARKET_SOURCE = "选股宝全市场跌停统计"
LIVE_SOURCE = "东方财富公开跌停池"
MARKET_URL = "https://flash-api.xuangubao.cn/api/market_indicator/line"
LIVE_URL = "https://push2ex.eastmoney.com/getTopicDTPool"
THS_URL = "https://data.10jqka.com.cn/dataapi/limit_up/lower_limit_pool"
THS_SOURCE = "同花顺公开跌停池"
TDX_SOURCE = "通达信涨跌停榜"
TDX_URL = "http://hot.icfqs.com:7615/TQLEX?Entry=CWServ.cfg_fx_lbtt"
_WRITE_LOCK = Lock()
_xgb_retry_at = 0


def _read(url, params, referer):
    response = requests.get(url, params=params, headers={"User-Agent": provider.UA, "Referer": referer},
                            timeout=(3, 6))
    response.raise_for_status()
    return response.json()


def _xgb(url, params):
    # All three XGB reads share a host. Don't wait on it again for each date or field.
    global _xgb_retry_at
    if monotonic() < _xgb_retry_at:
        raise requests.ConnectionError("选股宝暂时无法连接")
    try:
        return _read(url, params, "https://xuangubao.cn/")
    except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
        if not isinstance(exc, requests.HTTPError) or (
            exc.response is not None and (exc.response.status_code == 429 or exc.response.status_code >= 500)
        ):
            _xgb_retry_at = monotonic() + 60
        raise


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
    payload = _xgb(provider.POOL_URL, {"pool_name": "limit_down", "date": day})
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


def tdx_limit_rows(day, kind):
    """Read dated limit-board rows and their separate daily totals."""
    compact = day.replace("-", "")

    def query(mode):
        reply = requests.post(TDX_URL, json={"Params": [mode, compact, compact]}, timeout=3)
        reply.raise_for_status()
        payload = reply.json()
        try:
            table = payload["ResultSets"][0]
            columns, rows = table["ColName"], table["Content"]
            if (payload["ErrorCode"] != 0 or not isinstance(rows, list)
                    or len(rows) != table["Count"] or not isinstance(columns, list)):
                raise provider.ProviderError("通达信涨跌停榜响应无效")
            return [dict(zip(columns, row, strict=True)) for row in rows]
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise provider.ProviderError("通达信涨跌停榜数据不完整") from exc

    overview = query("2")
    if len(overview) != 1 or (overview[0].get("N001") or overview[0].get("t001")) != day:
        raise provider.ProviderError("通达信涨跌停统计日期不一致")
    total = overview[0].get("N006")
    rows = {}
    for item in query("1"):
        if item.get("rqex") != compact or item.get("ztlb") not in (0, 1, 3):
            raise provider.ProviderError("通达信名单日期或类型无效")
        if item["ztlb"] != kind:
            continue
        code, name = item.get("ZQDM"), item.get("ZQJC")
        if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code) or code in rows
                or not isinstance(name, str) or not name.strip()):
            raise provider.ProviderError("通达信涨跌停股票代码或名称无效")
        rows[code] = {"date": day, "code": code, "name": name, "market": market_for(code),
                      "industry": item.get("sshy"), "boards": None, "close": None, "pct_change": None,
                      "first_time": None, "last_time": None}
    return total, list(rows.values())


def _older_history(day, checked_at):
    total, rows = tdx_limit_rows(day, 0)
    if type(total) is not int or total < len(rows):
        raise provider.ProviderError("通达信跌停家数无效")
    return {**_result("partial", rows, source=TDX_SOURCE, fetched_at=checked_at,
                      note="备用来源：通达信。明细仅含非 ST，跌停板数、价格和封板时间待核实。"),
            "source_excludes_st": True, "market_count": total, "records_available": bool(rows) or total == 0}


def _backup(day, checked_at, *, live=False):
    compact = day.replace("-", "")
    rows = {}
    page, total = 1, None
    while total is None or len(rows) < total:
        payload = _read(THS_URL, {"date": compact, "page": page, "limit": 200, "filter": "HS,GEM2STAR,ST",
                                  "field": "latest,change_rate,first_limit_down_time,last_limit_down_time"},
                        "https://data.10jqka.com.cn/limit_up/")
        if not isinstance(payload, dict):
            raise provider.ProviderError("同花顺跌停池响应无效")
        if not live and page == 1 and payload.get("status_code") == -1 and payload.get("status_msg") == "date参数不合法":
            return _older_history(day, checked_at)
        data = payload.get("data")
        if payload.get("status_code") != 0 or not isinstance(data, dict) or str(data.get("date")) != compact:
            raise provider.ProviderError("同花顺跌停池未返回所选交易日")
        info, paging = data.get("info"), data.get("page")
        if not isinstance(info, list) or not isinstance(paging, dict):
            raise provider.ProviderError("同花顺跌停名单缺失")
        if total is None:
            total = paging.get("total")
        try:
            count = data["limit_down_count"]["today"]["num"]
            up_count = data["limit_up_count"]["today"]["num"] if not total else None
        except (KeyError, TypeError) as exc:
            raise provider.ProviderError("同花顺缺少可核验的涨跌停统计") from exc
        if (type(total) is not int or not 0 <= total <= 10000 or paging.get("total") != total
                or type(count) is not int or count != total
                or len(info) != min(200, total - len(rows)) or total and paging.get("page") != page):
            raise provider.ProviderError("同花顺跌停池未返回完整名单")
        # Non-trading dates can echo the requested date with two empty pools.
        if not total and (type(up_count) is not int or up_count <= 0):
            raise provider.ProviderError("同花顺无法核实该日为零家跌停")
        for item in info:
            if not live and isinstance(item, dict) and item.get("change_tag") is None:
                return _older_history(day, checked_at)
            if not isinstance(item, dict) or item.get("change_tag") != "LIMIT_DOWN":
                raise provider.ProviderError("同花顺跌停标记无效")
            code, name = item.get("code"), item.get("name")
            if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code) or code in rows
                    or not isinstance(name, str) or not name.strip()):
                raise provider.ProviderError("同花顺跌停股票无效或重复")
            first_stamp, last_stamp = item.get("first_limit_down_time"), item.get("last_limit_down_time")
            first = provider._time_on_day(first_stamp, "首次跌停", day) if first_stamp else None
            last = provider._time_on_day(last_stamp, "末次跌停", day) if last_stamp else None
            price = provider._number(item.get("latest"), "跌停价")
            change = provider._number(item.get("change_rate"), "跌幅")
            if (first and last and first > last) or price <= 0 or not -100 < change < 0:
                raise provider.ProviderError("同花顺跌停时间或行情无效")
            rows[code] = {"date": day, "code": code, "name": "".join(name.split()), "market": market_for(code),
                          "industry": None, "boards": None, "close": price, "pct_change": change,
                          "first_time": first, "last_time": last}
        page += 1
    return _result("provisional" if live else "partial", list(rows.values()), source=THS_SOURCE,
                   fetched_at=checked_at, note="备用来源：同花顺沪深跌停池，含 ST，不含北交所。连续跌停板数待核实。")


def _market_count(day, checked_minute):
    try:
        payload = _xgb(MARKET_URL, {"fields": "limit_down_count", "date": day})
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
        payload = _xgb(provider.POOL_URL, {"pool_name": "limit_down"})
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
def _live(day, checked_minute, *, try_backup=True):
    market = _market_count(day, checked_minute)
    if try_backup and monotonic() < _xgb_retry_at:
        try:
            return _backup(day, checked_minute, live=True)
        except (requests.RequestException, provider.ProviderError, OSError, ValueError):
            try_backup = False  # Eastmoney remains available for the verified current date.
    try:
        detail = _live_details(day, checked_minute)
    except (requests.RequestException, provider.ProviderError, ValueError):
        detail = _result("failed", note="跌停数据暂时无法获取，请稍后重试。")
    if detail["records"]:
        _fill_live_first_times(detail, day, checked_minute)
        if try_backup and monotonic() < _xgb_retry_at:
            try:
                return _backup(day, checked_minute, live=True)
            except (requests.RequestException, provider.ProviderError, OSError, ValueError):
                pass  # Retain the detail already verified for this trading date.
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
    if exchange_calendar.is_closed(target):
        return _result("closed", note="该日期休市。")
    cache = None if str(archive_path) == ":memory:" else Path(archive_path).resolve().parent / "raw" / "limit_down" / f"{day}.json"
    saved = None
    try:
        if cache and cache.is_file():
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if cache_only or saved["status"] != "partial" or monotonic() < _xgb_retry_at:
                return saved
        if cache_only:
            return _result("missing")
        if target < today or current.time() >= CLOSE_READY:
            checked_at = current.isoformat(timespec="seconds")
            try:
                result = _history(day, checked_at)
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError):
                if saved:
                    return saved
                try:
                    result = _backup(day, checked_at)
                except (requests.RequestException, provider.ProviderError, OSError, ValueError):
                    if target < today or not include_live:
                        raise
                    result = _result("failed")
            except (requests.RequestException, provider.ProviderError, ValueError):
                if saved:
                    return saved
                if target < today or not include_live:
                    raise
                result = _result("failed")
            if result["status"] in ("ok", "partial"):
                if cache:
                    with _WRITE_LOCK:
                        previous = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else None
                        if not previous or result["status"] == "ok" and previous["status"] == "partial":
                            cache.parent.mkdir(parents=True, exist_ok=True)
                            temporary = cache.with_suffix(".tmp")
                            temporary.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                            temporary.replace(cache)
                return result
            if saved:
                return saved
            if target < today or not include_live:
                return result
        if not include_live or current.time() < time(9, 30):
            return _result("missing", note="该交易日的跌停资料尚未就绪。")
        checked_minute = current.replace(second=0, microsecond=0).isoformat(timespec="seconds")
        return _live(day, checked_minute, try_backup=current.time() < CLOSE_READY)
    except (requests.RequestException, provider.ProviderError, OSError, ValueError):
        return _result("failed", note="跌停数据暂时无法获取，请稍后重试。")

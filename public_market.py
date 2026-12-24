"""Public, dated A-share market inputs for the desktop and hosted editions."""

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from threading import Lock, local
from time import monotonic, sleep
import re

import requests

import database as db
import intraday
import tdx_minutes


DIRECTORY_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
DISCOVERY_URL = "https://push2.eastmoney.com/api/qt/clist/get"
DEPTH_URL = "https://qt.gtimg.cn/q="
A_SHARES = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
EASTMONEY_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
TENCENT_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
QuotePattern = re.compile(r'v_((?:sh|sz|bj)[0-9]{6})="([^"\r\n]*)"')
_minute_http = local()
_minute_lock = Lock()
_next_minute_request = 0.0


class RateLimited(requests.RequestException):
    """The public minute source asked this collector to stop."""


def a_share_symbol(code):
    if not re.fullmatch("[0-9]{6}", code):
        return None
    if code.startswith(("60", "688", "689")):
        return "sh" + code
    if code.startswith(("00", "300", "301")):
        return "sz" + code
    if code.startswith(("43", "83", "87", "92")):
        return "bj" + code
    return None


def stock_directory(day):
    """Use the provider's published stock identity on the requested session."""
    count, pages, page = None, 1, 1
    members = {}
    params = {
        "reportName": "RPT_VALUEANALYSIS_DET",
        "columns": "SECUCODE,SECURITY_NAME_ABBR,TRADE_DATE,CLOSE_PRICE", "source": "WEB", "client": "WEB",
        "filter": f"(TRADE_DATE='{day}')", "pageSize": 500, "sortColumns": "SECUCODE", "sortTypes": "1",
    }
    with requests.Session() as session:
        while page <= pages:
            response = session.get(DIRECTORY_URL, params={**params, "pageNumber": page},
                                   headers=EASTMONEY_HEADERS, timeout=(4, 9))
            response.raise_for_status()
            payload = response.json()
            result = payload.get("result") or {}
            data = result.get("data") or []
            if not payload.get("success") or not data:
                raise ValueError("东方财富暂未公布该日股票目录")
            if count is None:
                count, pages = int(result["count"]), int(result["pages"])
                if not 0 < pages <= 40 or pages != (count + 499) // 500:
                    raise ValueError("东方财富股票目录分页异常")
            if len(data) != min(500, count - (page - 1) * 500):
                raise ValueError("东方财富股票目录分页不完整")
            for row in data:
                security = row["SECUCODE"]
                code = security[:6]
                symbol = a_share_symbol(code)
                name = row["SECURITY_NAME_ABBR"].strip()
                if not symbol or security != f"{code}.{symbol[:2].upper()}":
                    continue
                if str(row["TRADE_DATE"])[:10] != day or not name or code in members:
                    raise ValueError("东方财富股票目录日期、名称或代码异常")
                members[code] = {"code": code, "name": name, "symbol": symbol}
                if (close := row.get("CLOSE_PRICE")) and isinstance(close, (int, float)) and 0 < close:
                    members[code]["reference_close"] = close
            page += 1
    if not members:
        raise ValueError("来源未提供该日沪深北 A 股目录")
    return members


def _minute_sessions(symbol):
    global _next_minute_request
    if not hasattr(_minute_http, "session"):
        _minute_http.session = requests.Session()
    with _minute_lock:
        remaining = _next_minute_request - monotonic()
        if remaining > 0:
            sleep(remaining)
        _next_minute_request = monotonic() + 0.25
    response = _minute_http.session.get(intraday.TENCENT_URL, params={"code": symbol},
                                        headers=TENCENT_HEADERS, timeout=(4, 9))
    if response.status_code == 429:
        raise RateLimited("腾讯财经暂时限制分时请求")
    response.raise_for_status()
    payload = response.json()
    instrument = (payload.get("data") or {}).get(symbol)
    if payload.get("code") != 0 or not instrument:
        raise ValueError("腾讯财经未返回该股票分时")
    return instrument.get("data") or []


@lru_cache(maxsize=2)
def _minute_dates(bucket):
    """Shanghai broad-market benchmark exposes the current public history window."""
    return {item["date"] for item in _minute_sessions("sh000001") if item.get("date")}


def minute_dates():
    return _minute_dates(int(monotonic() // 60))


def historical_minutes_available(day):
    try:
        return bool(tdx_minutes.close_prices("sh000001", day))
    except (OSError, ValueError):
        return False


def tencent_close_prices(symbol, day):
    required = {"1459": "start_price", "1500": "close"}
    points, volumes = {}, {}
    require_volume = db.now_iso() < f"{day}T{intraday.CLOSE_RECHECK}"
    sessions = [item for item in _minute_sessions(symbol) if item.get("date") == day.replace("-", "")]
    if len(sessions) != 1:
        raise ValueError("腾讯财经未提供该交易日分时")
    for line in sessions[0].get("data", []):
        clock, price, *values = line.split()
        key = required.get(clock)
        if key:
            if key in points:
                raise ValueError("腾讯财经尾盘分钟重复")
            points[key] = intraday.number(price, positive=True)
            if require_volume:
                if not values:
                    raise ValueError("缺少尾盘累计成交量")
                volumes[key] = intraday.number(values[0])
    if len(points) != 2:
        raise ValueError("缺少 14:59 或 15:00 分时")
    if require_volume and volumes["close"] <= volumes["start_price"]:
        raise ValueError("收盘成交量待盘后复核")
    return points


def close_prices(symbol, day):
    try:
        return tdx_minutes.close_prices(symbol, day, require_volume=db.now_iso() < f"{day}T{intraday.CLOSE_RECHECK}")
    except (OSError, ValueError):
        if day.replace("-", "") not in minute_dates():
            raise
        return tencent_close_prices(symbol, day)


@dataclass(frozen=True)
class Level:
    price: float
    volume: int


@dataclass(frozen=True)
class Depth:
    full_code: str
    update_time_raw: int
    last_price: float
    open_price: float
    buy_levels: tuple[Level, ...]
    sell_levels: tuple[Level, ...]


def decode_depth(raw, symbols, day):
    requested = set(symbols)
    expected = day.replace("-", "")
    for symbol, body in QuotePattern.findall(raw):
        fields = body.split("~")
        if symbol not in requested or len(fields) <= 61 or fields[2] != symbol[2:]:
            continue
        if not (fields[61].startswith("GP-A") or symbol.startswith("bj") and fields[61] == "GP"):
            continue
        stamp = fields[30]
        if not re.fullmatch(expected + "[0-9]{6}", stamp):
            continue
        try:
            last = intraday.number(fields[3], positive=True)
            opening = intraday.number(fields[5])
            buy = Level(intraday.number(fields[9]), int(fields[10]))
            sell = Level(intraday.number(fields[19]), int(fields[20]))
        except ValueError:
            continue
        if buy.volume < 0 or sell.volume < 0:
            continue
        yield Depth(symbol, int(stamp[8:]), last, opening, (buy,) if buy.price else (), (sell,) if sell.price else ())


def depth(symbols, day):
    response = requests.get(DEPTH_URL + ",".join(symbols), headers=TENCENT_HEADERS, timeout=(2, 3))
    response.raise_for_status()
    return list(decode_depth(response.content.decode("gb18030"), symbols, day))


def seal_candidates(day):
    """Discover securities already rising while the live pool catches up."""
    for page in range(1, 4):
        response = requests.get(DISCOVERY_URL, params={
            "pn": page, "pz": 100, "po": 1, "np": 1, "fltt": 2, "fid": "f3",
            "fs": A_SHARES, "fields": "f3,f12,f13,f124",
        }, headers=EASTMONEY_HEADERS, timeout=(2, 3))
        response.raise_for_status()
        rows = (response.json().get("data") or {}).get("diff") or []
        if not rows:
            return
        for row in rows:
            change, stamp = row["f3"], row["f124"]
            if isinstance(change, (int, float)) and change < 3:
                return
            symbol = a_share_symbol(row["f12"])
            if (symbol and row["f13"] == int(symbol.startswith("sh")) and isinstance(stamp, int)
                    and datetime.fromtimestamp(stamp, db.TZ).date().isoformat() == day):
                yield symbol
        if len(rows) < 100:
            return

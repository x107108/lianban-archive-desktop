"""Estimate Shanghai and Shenzhen stock deviations from dated public quotes."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from functools import lru_cache
import re

import requests

from provider import CALENDAR_URL, TZ, UA, valid_day
from suspension_history import baostock_session


SOURCE = "腾讯财经行情"
QUOTE_URL = "https://qt.gtimg.cn/q="
SINA_KLINE_URL = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
TICK = Decimal("0.01")
RULES = {10: (100, -50), 30: (200, -70)}
MARKETS = {
    "00": ("sz", "sz399107", "深证A股指数"),
    "30": ("sz", "sz399102", "创业板综合指数"),
    "60": ("sh", "sh000002", "上证A股指数"),
    "68": ("sh", "sh000688", "科创50"),
}


@dataclass(frozen=True)
class Bar:
    close: Decimal
    traded: bool
    action: bool
    previous_close: Decimal | None = None
    source: str = SOURCE


@dataclass(frozen=True)
class Quote:
    name: str
    stamp: datetime
    price: Decimal
    previous_close: Decimal
    limit_up: Decimal | None
    limit_down: Decimal | None
    traded: bool = True


def can_measure(code):
    return isinstance(code, str) and re.fullmatch(r"(?:00|30|60|68)[0-9]{4}", code) is not None


def benchmark_for(code):
    if not can_measure(code):
        raise ValueError("当前偏离值测算支持沪深主板、创业板和科创板股票")
    return MARKETS[code[:2]][1:]


def positive(value):
    parsed = Decimal(value)
    if not parsed.is_finite() or parsed <= 0:
        raise ValueError("价格或指数点位无效")
    return parsed


def read_quote(symbol, fields):
    if len(fields) < 49 or fields[2] != symbol[2:] or len(fields[30]) != 14:
        return None
    stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
    limits = [Decimal(fields[i] or "0") for i in (47, 48)]
    limit_up, limit_down = (p if p.is_finite() and p > 0 else None for p in limits)
    return Quote(fields[1], stamp, positive(fields[3]), positive(fields[4]), limit_up, limit_down,
                 Decimal(fields[36] or "0") > 0)


def tencent_series(symbol, start, day):
    response = requests.get(CALENDAR_URL, params={"param": f"{symbol},day,{start},{day},85,"},
                            headers={"User-Agent": UA}, timeout=(4, 8))
    response.raise_for_status()
    try:
        payload = response.json()
        if payload["code"] != 0:
            raise ValueError("行情来源返回错误")
        series = payload["data"][symbol]
        bars = {}
        for row in series["day"]:
            trade_day = valid_day(row[0])
            volume = Decimal(row[5])
            if trade_day in bars or not start <= trade_day <= day or not volume.is_finite() or volume < 0:
                raise ValueError("行情日期或成交量异常")
            action = len(row) > 6 and isinstance(row[6], dict) and row[6].get("cqr") == trade_day
            bars[trade_day] = Bar(positive(row[2]), volume > 0, action)
        quote = read_quote(symbol, series.get("qt", {}).get(symbol, ()))
    except (KeyError, TypeError, IndexError, ValueError, InvalidOperation) as exc:
        raise ValueError(f"未取得 {symbol[2:]} 的有效行情") from exc
    return bars, quote


@lru_cache(maxsize=512)
def fallback_daily(symbol, start, end, *, require_end=True):
    bars = {}
    if symbol == "sh000688":
        response = requests.get(SINA_KLINE_URL, params={"symbol": symbol, "scale": 240, "ma": "no", "datalen": 1023},
                                headers={"User-Agent": UA}, timeout=(4, 8))
        response.raise_for_status()
        for row in response.json():
            day = valid_day(row["day"])
            if start <= day <= end:
                bars[day] = Bar(positive(row["close"]), Decimal(row["volume"]) > 0, False, source="新浪财经日线")
        if not bars or (require_end and end not in bars):
            raise ValueError("新浪财经日线缺少对应日期")
        return bars

    dotted_symbol = f"{symbol[:2]}.{symbol[2:]}"
    with baostock_session() as client:
        result = client.query_history_k_data_plus(
            dotted_symbol, "date,code,close,preclose,volume,tradestatus", start_date=start, end_date=end,
            frequency="d", adjustflag="3")
        if result.error_code != "0":
            raise ValueError("BaoStock 日线暂不可用")
        while result.next():
            day, code, close, preclose, volume, status = result.get_row_data()
            if code != dotted_symbol or not start <= valid_day(day) <= end or day in bars or status not in ("0", "1"):
                raise ValueError("BaoStock 日线代码、日期或交易状态不符")
            if status == "1" and Decimal(volume) > 0:
                previous = Decimal(preclose or "0")
                bars[day] = Bar(positive(close), True, False, previous if previous > 0 else None, "BaoStock 日线")
    if not bars or (require_end and end not in bars):
        raise ValueError("BaoStock 日线缺少对应日期")
    return bars


def fetch_series(symbol, day):
    selected = date.fromisoformat(day)
    start = (selected - timedelta(days=75)).isoformat()
    today = selected == datetime.now(TZ).date()
    try:
        bars, quote = tencent_series(symbol, start, day)
        if day in bars and (not today or (quote and quote.stamp.date() == selected)):
            return bars, quote
    except (requests.RequestException, ValueError):
        pass

    try:
        # For live quotes the previous calendar day can be a weekend or holiday.
        end = (selected - timedelta(days=1)).isoformat() if today else day
        bars = fallback_daily(symbol, start, end, require_end=not today).copy()
        quote = None
        if today:
            response = requests.get(QUOTE_URL + symbol, timeout=(4, 8))
            response.raise_for_status()
            prefix = f'v_{symbol}="'
            body = response.content.decode("gb18030").strip()
            if not body.startswith(prefix) or not body.endswith('";'):
                raise ValueError("实时行情代码不符")
            quote = read_quote(symbol, body[len(prefix):-2].split("~"))
            if quote is None or quote.stamp.date() != selected or not quote.traded:
                raise ValueError("未取得所选交易日的有效实时行情")
            bars[day] = Bar(quote.price, True, False, quote.previous_close)
    except (KeyError, TypeError, IndexError, InvalidOperation, requests.RequestException, ValueError) as exc:
        raise ValueError(f"未取得 {symbol[2:]} 的有效行情") from exc
    return bars, quote


def fetch_benchmark(code, day):
    symbol, _ = benchmark_for(code)
    return fetch_series(symbol, valid_day(day))


def corporate_references(symbol, bars, dates):
    """Use the exchange-reference previous close on marked ex-rights dates."""
    if not dates:
        return {}
    dotted_symbol = f"{symbol[:2]}.{symbol[2:]}"
    with baostock_session() as client:
        result = client.query_history_k_data_plus(
            dotted_symbol, "date,code,close,preclose", start_date=dates[0], end_date=dates[-1],
            frequency="d", adjustflag="3")
        if result.error_code != "0":
            raise ValueError("除权除息日的参考昨收暂缺")
        references = {}
        while result.next():
            day, code, close, reference = result.get_row_data()
            if day in dates and code == dotted_symbol and positive(close) == bars[day].close:
                references[day] = positive(reference)
    if len(references) != len(dates):
        raise ValueError("除权除息日的参考昨收暂缺")
    return references


def percent(price, reference):
    return (price / reference - 1) * 100


def trigger(candidates, days, limit, *, price, reference, index_price, bound, next_session=False):
    upward = limit > 0
    targets = [(stock_base * (index_price / index_base + Decimal(limit) / 100), start)
               for start, stock_base, index_base in candidates]
    target, start = (min if upward else max)(targets, key=lambda item: item[0])
    rounding = ROUND_CEILING if upward else ROUND_FLOOR
    trade_price = target.quantize(TICK, rounding=rounding)
    if trade_price < TICK:
        return None
    displayed_target = target if next_session else trade_price
    space = (displayed_target - price) / reference * 100
    return {"days": days, "rule": f"{days}日{limit}%", "start_date": start,
            "price": float(trade_price), "pct": round(float(percent(displayed_target, reference)), 2),
            "space": round(float(space), 2),
            "within_limit": None if bound is None else (trade_price <= bound if upward else trade_price >= bound),
            "reached": None if next_session else (price >= trade_price if upward else price <= trade_price)}


def reset_windows(candidates, days, direction, reset_after, day, *, include_day=False):
    value = reset_after.get(f"{days}_{direction}") if isinstance(reset_after, dict) else reset_after
    resets = [value] if isinstance(value, str) else value or ()
    reset = max((start for start in resets if start < day or (include_day and start == day)), default="")
    return [candidate for candidate in candidates if candidate[0] > reset]


def fetch_metrics(code, day, *, now=None, reset_after=None, benchmark_cache=None):
    """Return rule estimates for the selected session and a flat-index next-session scenario."""
    benchmark_symbol, benchmark_name = benchmark_for(code)
    day = valid_day(day)
    current = (now or datetime.now(TZ)).astimezone(TZ)
    current_day = current.date().isoformat()
    if day > current_day:
        raise ValueError("所选交易日的行情尚未产生")
    symbol = MARKETS[code[:2]][0] + code
    bars, stock_quote = fetch_series(symbol, day)
    benchmark_key = (benchmark_symbol, day)
    if benchmark_cache is not None and benchmark_key in benchmark_cache:
        index_bars, index_quote = benchmark_cache[benchmark_key]
    else:
        index_bars, index_quote = fetch_benchmark(code, day)
        if benchmark_cache is not None:
            benchmark_cache[benchmark_key] = (index_bars, index_quote)

    dates = sorted(index_bars)
    stock_dates = sorted(bars)
    if len(dates) < 2 or len(stock_dates) < 2 or dates[-1] != day or stock_dates[-1] != day or not bars[day].traded:
        raise ValueError("未取得所选日可用于测算的股票和基准指数行情")
    if day == current_day:
        if not stock_quote or not index_quote or any(q.stamp.date().isoformat() != day for q in (stock_quote, index_quote)):
            raise ValueError("未取得所选日的股票或指数即时行情")
        price, index_price = stock_quote.price, index_quote.price
        previous, index_previous = stock_quote.previous_close, index_quote.previous_close
        limit_up, limit_down = stock_quote.limit_up, stock_quote.limit_down
        as_of = min(stock_quote.stamp, index_quote.stamp)
        is_closed = as_of.time() >= time(15)
        if limit_up is None or limit_down is None:
            raise ValueError("所选股票当日没有可核实的涨跌停限制")
    else:
        price, index_price = bars[day].close, index_bars[day].close
        previous = bars[day].previous_close or bars[stock_dates[-2]].close
        index_previous = index_bars[day].previous_close or index_bars[dates[-2]].close
        limit_up = limit_down = None
        as_of = datetime.combine(date.fromisoformat(day), time(15), TZ)
        is_closed = True

    # Stop at a gap in the stock series. The start of the retained window
    # still uses the prior actual stock close.
    retained = []
    for trade_day in reversed(dates[-31:][1:]):
        if trade_day not in bars or not bars[trade_day].traded:
            break
        retained.append(trade_day)
    references = {after: bars[after].previous_close or bars[before].close
                  for before, after in zip(stock_dates, stock_dates[1:])}
    if retained and retained[-1] not in references:
        retained.pop()
    action_days = sorted(trade_day for trade_day in retained if bars[trade_day].action and
                         (trade_day != day or day != current_day))
    references.update(corporate_references(symbol, bars, action_days))
    previous = references[day] if day in action_days else previous
    references[day] = previous
    latest_index = dict(zip(dates[1:], dates))
    # Convert every window's opening reference into the selected day's price
    # units without applying corporate actions after the requested session.
    candidates = []
    scale = Decimal(1)
    prior_stock = dict(zip(stock_dates[1:], stock_dates))
    for trade_day in retained:
        base_date = latest_index[trade_day]
        stock_base = references[trade_day] * scale
        candidates.append((trade_day, stock_base, index_bars[base_date].close))
        scale = stock_base / bars[prior_stock[trade_day]].close
    if not candidates:
        raise ValueError("所选日缺少可用于测算的连续行情")

    deviations = {}
    for days, (up, down) in RULES.items():
        today_windows = {direction: reset_windows(candidates[:days], days, direction, reset_after, day)
                         for direction in ("up", "down")}
        next_windows = {direction: [(None, price, index_price), *reset_windows(
            candidates[:days - 1], days, direction, reset_after, day, include_day=True)]
            for direction in ("up", "down")}
        high_value, high_start = max((percent(price, stock_base) - percent(index_price, index_base), start)
                                     for start, stock_base, index_base in today_windows["up"])
        low_value, low_start = min((percent(price, stock_base) - percent(index_price, index_base), start)
                                    for start, stock_base, index_base in today_windows["down"])
        deviations[str(days)] = {
            "days": days, "up_limit": up, "down_limit": down,
            "value": round(float(high_value), 2), "start_date": high_start,
            "lower_value": round(float(low_value), 2), "lower_start_date": low_start,
            "today_up": trigger(today_windows["up"], days, up, price=price, reference=previous,
                                index_price=index_price, bound=limit_up),
            "today_down": trigger(today_windows["down"], days, down, price=price, reference=previous,
                                  index_price=index_price, bound=limit_down),
            "next_up": trigger(next_windows["up"], days, up, price=price, reference=price,
                               index_price=index_price, bound=None, next_session=True),
            "next_down": trigger(next_windows["down"], days, down, price=price, reference=price,
                                 index_price=index_price, bound=None, next_session=True),
        }
    today = min((window["today_up"] for window in deviations.values() if window["today_up"]),
                key=lambda row: row["price"], default=None)
    tomorrow = min((window["next_up"] for window in deviations.values() if window["next_up"]),
                   key=lambda row: row["price"], default=None)
    source = " / ".join(sorted({bar.source for series in (bars, index_bars) for bar in series.values()}))
    return {"code": code, "name": stock_quote.name if stock_quote and day == current_day else None,
            "current_name": stock_quote.name if stock_quote else None, "source": source, "date": day,
            "price": float(price), "previous_close": float(previous),
            "pct_change": round(float(percent(price, previous)), 2), "benchmark_code": benchmark_symbol[2:],
            "benchmark_name": benchmark_name, "benchmark_price": float(index_price),
            "benchmark_pct_change": round(float(percent(index_price, index_previous)), 2),
            "limit_up": float(limit_up) if limit_up is not None else None,
            "limit_down": float(limit_down) if limit_down is not None else None,
            "as_of": as_of.isoformat(timespec="seconds"), "is_closed": is_closed,
            "history_sessions": len(candidates), "deviations": deviations, "today": today, "next": tomorrow}

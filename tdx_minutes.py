"""Dated, unadjusted minute prices over the public Tongdaxin quote connection.

Wire format reference: tdxrs d07543b, src/protocol/constants.rs and
src/net/client.rs, https://github.com/jiangtaovan/tdxrs.

Copyright (c) 2026 Chiang Tao
Copyright (c) 2026 tdxrs Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from datetime import date, datetime, time
from math import isfinite
from socket import create_connection
from struct import error as StructError, pack, unpack_from
from threading import Lock, local
from time import monotonic, sleep
from types import SimpleNamespace
from zlib import decompress, error as InflateError


HOSTS = ("159.75.55.232", "121.37.207.165", "180.153.18.170")
SETUP = (
    bytes.fromhex("0c0218930001030003000d0001"),
    bytes.fromhex("0c0218940001030003000d0002"),
    bytes.fromhex("0c031899000120002000db0fd5d0c9ccd6a4a8af0000008fc22540130000d500c9ccbdf0d7ea00000002"),
)
HISTORY = bytes.fromhex("0c01300001010d000d00b40f")
LIST_COUNT = bytes.fromhex("0c0c186c0001080008004e04010075c73301")
LIST_PAGE = bytes.fromhex("0c01186401010600060050040100")
EXCHANGE = {"sz": 0, "sh": 1, "bj": 2}
_worker = local()
_pace = Lock()
_next_request = 0.0
_retry_after = 0.0


def _read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        part = stream.recv(size - len(data))
        if not part:
            raise OSError("通达信行情连接已关闭")
        data.extend(part)
    return data


def _exchange(stream, packet):
    stream.sendall(packet)
    header = _read_exact(stream, 16)
    packed, raw = unpack_from("<HH", header, 12)
    payload = _read_exact(stream, packed)
    if packed != raw:
        try:
            payload = decompress(payload)
        except InflateError as exc:
            raise OSError("通达信分时帧无法解压") from exc
    if len(payload) != raw:
        raise OSError("通达信分时帧长度不符")
    return payload


def _open():
    global _retry_after
    for host in HOSTS:
        try:
            stream = create_connection((host, 7709), timeout=2)
            try:
                for packet in SETUP:
                    _exchange(stream, packet)
            except OSError:
                stream.close()
                raise
            return stream
        except OSError:
            continue
    _retry_after = monotonic() + 300
    raise OSError("通达信历史分时暂无法连接")


def _signed_value(payload, position):
    first = payload[position]
    position += 1
    value, shift, part = first & 63, 6, first
    while part & 128:
        part = payload[position]
        position += 1
        value |= (part & 127) << shift
        shift += 7
        if shift > 41:
            raise ValueError("通达信变长数字无效")
    return (-value if first & 64 else value), position


def _decode_session(payload):
    count, previous_close = unpack_from("<Hf", payload) if len(payload) >= 6 else (0, 0)
    if not 0 < count <= 240:
        raise ValueError("通达信未提供可核验的交易日分时")
    position, price = 6, 0
    points = []
    try:
        for _ in range(count):
            change, position = _signed_value(payload, position)
            _, position = _signed_value(payload, position)
            volume, position = _signed_value(payload, position)
            price += change
            points.append((price, volume))
    except IndexError as exc:
        raise ValueError("通达信分时记录不完整") from exc
    if position != len(payload) or any(price <= 0 or volume < 0 for price, volume in points):
        raise ValueError("通达信分时价量或记录长度无效")
    return previous_close, points


def decode_prices(payload, *, require_volume=False):
    """A complete session has 240 records, ending at 14:59 and 15:00."""
    _, points = _decode_session(payload)
    if len(points) != 240:
        raise ValueError("通达信未提供完整交易日分时")
    if require_volume and not points[-1][1]:
        raise ValueError("收盘成交量待盘后复核")
    return {"start_price": points[-2][0] / 100, "close": points[-1][0] / 100}


def _history(symbol, day):
    packet = HISTORY + pack("<IB6s", int(day.replace("-", "")), EXCHANGE[symbol[:2]], symbol[2:].encode("ascii"))
    return _request(packet)


def _request(packet):
    global _next_request
    stream = getattr(_worker, "stream", None)
    if stream is None:
        if monotonic() < _retry_after:
            raise OSError("通达信历史分时暂无法连接")
        stream = _worker.stream = _open()
    try:
        with _pace:
            remaining = _next_request - monotonic()
            if remaining > 0:
                sleep(remaining)
            _next_request = monotonic() + 0.10
        return _exchange(stream, packet)
    except OSError:
        stream.close()
        _worker.stream = None
        raise


def stock_minute_bars(symbol, day):
    """Read 240 unadjusted one-minute bars ending on the given date (quote command 0x052d)."""
    selected = date.fromisoformat(day)
    packet = bytes.fromhex("0c01000000012c002c002d05") + pack(
        "<H6s5HI20x", EXCHANGE[symbol[:2]], symbol[2:].encode("ascii"), 7, 1, 0, 240, 0, int(day.replace("-", "")))
    payload = _request(packet)
    if len(payload) < 2 or unpack_from("<H", payload)[0] != 240:
        raise ValueError("通达信未返回全天 240 根分钟线")
    packed_day = (selected.year - 2004) * 2048 + selected.month * 100 + selected.day
    position, close, points = 2, 0, []
    try:
        for index in range(240):
            stamp, minute = unpack_from("<HH", payload, position)
            if stamp != packed_day or minute != (571 if index < 120 else 661) + index:
                raise ValueError("通达信分钟线日期或结束时刻不符")
            opening, position = _signed_value(payload, position + 4)
            change, position = _signed_value(payload, position)
            high, position = _signed_value(payload, position)
            low, position = _signed_value(payload, position)
            volume, amount = unpack_from("<ff", payload, position)
            position += 8
            # Stock prices are deltas in thousandths of a yuan. Volume is in shares.
            opening += close
            close = opening + change
            points.append({"time": f"{minute // 60:02}:{minute % 60:02}", "price": close / 1000,
                           "high": (opening + high) / 1000, "low": (opening + low) / 1000,
                           "volume": volume, "amount": amount})
            if index == 0:
                points[0]["open_price"] = opening / 1000
    except (IndexError, StructError) as exc:
        raise ValueError("通达信一分钟行情不完整") from exc
    if position != len(payload):
        raise ValueError("通达信一分钟行情记录长度无效")
    return points, payload


def close_prices(symbol, day, *, require_volume=False):
    return decode_prices(_history(symbol, day), require_volume=require_volume)


def minute_history(symbol, day):
    previous_close, minute_rows = _decode_session(_history(symbol, day))
    if not isfinite(previous_close) or previous_close <= 0:
        raise ValueError("通达信分时昨收无效")
    selected = date.fromisoformat(day)
    points = []
    for index, (price, volume) in enumerate(minute_rows):
        minute = 571 + index if index < 120 else 661 + index
        clock = time(*divmod(minute, 60))
        points.append(SimpleNamespace(time=datetime.combine(selected, clock), time_label=clock.strftime("%H:%M"),
                                      price=price / 100, volume=volume))
    return SimpleNamespace(code=symbol[2:], trading_date=selected, prev_close=round(previous_close, 2), points=points)


index_history = minute_history


def index_directory():
    indexed = {}
    with _open() as stream:
        response = _exchange(stream, LIST_COUNT)
        total = unpack_from("<H", response)[0] if len(response) >= 2 else 0
        for offset in range(0, total, 1000):
            page = _exchange(stream, LIST_PAGE + pack("<H", offset))
            count = unpack_from("<H", page)[0] if len(page) >= 2 else 0
            if count != min(total - offset, 1000) or len(page) != 2 + count * 29:
                raise OSError("通达信证券目录分页不完整")
            for start in range(2, len(page), 29):
                code = bytes(page[start:start + 6]).decode("ascii", errors="replace")
                if "880301" <= code <= "880497" or "880981" <= code <= "880993":
                    name = bytes(page[start + 8:start + 16]).rstrip(b"\0").decode("gb18030").strip()
                    if name:
                        indexed[code] = name
    if not indexed:
        raise OSError("通达信行业指数目录暂无资料")
    return [{"code": "TDX" + code, "name": name} for code, name in sorted(indexed.items())]

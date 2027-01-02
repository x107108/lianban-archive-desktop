"""Track buy-one volumes during the final unbroken seal of local A-share sessions."""
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
from pathlib import Path
import sqlite3
from statistics import median
import threading
from time import monotonic

import requests

import database as db
import exchange_calendar
import live_pool
import public_market
from intraday_timeline import clock_seconds

OPEN_MATCH = 9 * 3600 + 25 * 60
OPEN = 9 * 3600 + 30 * 60
LUNCH_START = 11 * 3600 + 30 * 60
LUNCH_END = 13 * 3600
CLOSE_AUCTION = 14 * 3600 + 57 * 60
CLOSE = 15 * 3600
FINAL_DEADLINE = CLOSE + 60
MAX_GAP = 20
SAMPLE_INTERVAL = 5
DISCOVERY_INTERVAL = 10


def result_path(archive_path):
    archive = Path(archive_path)
    return archive.with_name(f"{archive.stem}.seals.sqlite3")


def connect(archive_path):
    conn = sqlite3.connect(result_path(archive_path))
    conn.execute("CREATE TABLE IF NOT EXISTS seal_days (date TEXT PRIMARY KEY, records TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0)")
    from query_cache import install_revisions
    install_revisions(conn, seal=True)
    return conn


def read_results(archive_path, day):
    path = result_path(archive_path)
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT records FROM seal_days WHERE date=?", (day,)).fetchone()
    return json.loads(row[0]) if row else None


def attach_results(rows, results):
    for row in rows:
        result = results.get(row["code"])
        if not result or not row["close"] or round(row["close"] * 100) != result["price"]:
            continue
        last_seal = clock_seconds(row.get("last_time"))
        if last_seal is not None:
            if (last_seal < result.get("unsealed_at", -1)
                    or not last_seal <= result["start"] <= last_seal + MAX_GAP):
                continue
        elif not result["observed_start"]:
            continue
        start = result["start"]
        row["horizontal_seal"] = {
            "start": f"{start // 3600:02d}:{start // 60 % 60:02d}:{start % 60:02d}",
            "variation_pct": result["variation_pct"],
        }


def market_time(second):
    # A frozen opening book, lunch and the closing auction are not regular
    # quote intervals. The final auction result is sampled separately.
    return second - sum(max(0, min(second, end) - start) for start, end in (
        (OPEN_MATCH, OPEN), (LUNCH_START, LUNCH_END), (CLOSE_AUCTION, CLOSE),
    ))


def quote_second(raw):
    hour, minute, second = raw // 10000, raw // 100 % 100, raw % 100
    if hour < 24 and minute < 60 and second < 60:
        return hour * 3600 + minute * 60 + second
    return -1


def sampling_time(second):
    return (OPEN_MATCH <= second <= OPEN_MATCH + MAX_GAP or OPEN <= second <= LUNCH_START
            or LUNCH_END <= second < CLOSE_AUCTION or CLOSE <= second < FINAL_DEADLINE)


@dataclass
class Run:
    price: int
    start: int
    last: int
    observed_start: bool
    unsealed_at: int = -1
    volumes: list[int] = field(default_factory=list)


class Session:
    def __init__(self):
        self.watching = set()
        self.previous = {}
        self.runs = {}
        self.diagnostics = {}

    def add_candidates(self, symbols, discovered_at, source):
        for symbol in symbols:
            if symbol not in self.watching:
                self.watching.add(symbol)
                self.diagnostics[symbol] = {
                    "first_watch_at": discovered_at,
                    "first_watch_source": source,
                    "gap_count": 0,
                }

    def diagnostic_snapshot(self):
        stocks = {}
        for symbol, diagnostic in self.diagnostics.items():
            last = self.previous.get(symbol)
            run = self.runs.get(symbol)
            stocks[symbol] = {
                **diagnostic,
                "last_quote_at": last[0] if last else None,
                "final_run_start_at": run.start if run else None,
            }
        return stocks

    def observe(self, quote, received):
        symbol = quote.full_code
        second = quote_second(quote.update_time_raw)
        if not sampling_time(second) or not -2 <= received - second <= MAX_GAP:
            return
        previous, previous_price = self.previous.get(symbol, (-1, 0))
        if second <= previous:
            return
        if quote.last_price <= 0 or not (quote.buy_levels or quote.sell_levels):
            return
        buy = quote.buy_levels[0] if quote.buy_levels else None
        price = round(quote.last_price * 100)
        sealed = (buy is not None and buy.volume > 0 and round(buy.price * 100) == price
                  and not (quote.sell_levels and quote.sell_levels[0].price > 0))
        self.previous[symbol] = (second, price if sealed else 0)
        gap = market_time(second) - market_time(previous)
        diagnostic = self.diagnostics.setdefault(symbol, {"gap_count": 0})
        diagnostic.setdefault("first_quote_at", second)
        diagnostic.setdefault("first_quote_received_at", received)
        if previous >= 0 and gap > MAX_GAP:
            diagnostic["gap_count"] += 1
            diagnostic["last_gap"] = {
                "previous_quote_at": previous, "next_quote_at": second,
                "market_seconds": gap, "reset_seal_run": symbol in self.runs,
            }
        if not sealed:
            diagnostic.pop("final_run_reason", None)
            self.runs.pop(symbol, None)
            return
        run = self.runs.get(symbol)
        if not run or run.price != price or gap > MAX_GAP:
            opening = (OPEN_MATCH <= second <= OPEN_MATCH + MAX_GAP
                       and round(quote.open_price * 100) == price)
            new_seal = previous >= 0 and previous_price != price and gap <= MAX_GAP
            diagnostic["final_run_reason"] = (
                "sampling_gap" if run and gap > MAX_GAP else
                "opening" if opening else "observed_reseal" if new_seal else
                "first_quote" if previous < 0 else "seal_start_unconfirmed"
            )
            run = self.runs[symbol] = Run(price, second, second, opening or new_seal,
                                         unsealed_at=previous if new_seal else -1)
        run.last = second
        run.volumes.append(buy.volume)

    def closing_results(self):
        results = {}
        for symbol, run in self.runs.items():
            if run.last < CLOSE or len(run.volumes) < 2:
                continue
            change = max(run.volumes) - min(run.volumes)
            middle = median(run.volumes)
            if change * 10 <= middle:
                results[symbol[2:]] = {"price": run.price, "start": run.start,
                                       "observed_start": run.observed_start,
                                       "unsealed_at": run.unsealed_at,
                                       "variation_pct": round(100 * change / middle, 2)}
        return results


def prune_confirmed(archive_path):
    """Keep results only for names confirmed by the complete closing archive."""
    if not result_path(archive_path).exists():
        return
    with closing(db.connect(archive_path)) as archive, closing(connect(archive_path)) as conn, conn:
        for day, payload in conn.execute("SELECT date, records FROM seal_days WHERE confirmed=0").fetchall():
            if not archive.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (day,)).fetchone():
                continue
            close_prices = dict(archive.execute("SELECT code, close FROM events WHERE date=?", (day,)))
            results = json.loads(payload)
            kept = {code: info for code, info in results.items()
                    if close_prices.get(code) and round(close_prices[code] * 100) == info["price"]}
            conn.execute("UPDATE seal_days SET records=?, confirmed=1 WHERE date=?", (json.dumps(kept), day))


def write_diagnostics(archive_path, day, session, reason):
    if not session.diagnostics:
        return
    path = Path(archive_path).with_name(f"seal-sampling-{day}.log")
    payload = {"date": day, "reason": reason, "time_unit": "seconds_since_midnight_Asia/Shanghai",
               "stocks": session.diagnostic_snapshot()}
    try:
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(payload, separators=(",", ":")) + "\n")
    except OSError as exc:
        logging.warning("封单诊断日志写入失败：%s", exc)


class Refresher:
    def __init__(self, archive_path):
        self.archive_path = archive_path
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="seal-monitor", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def wait(self):
        self._thread.join()

    def _run(self):
        day, session, next_discovery = None, None, 0
        try:
            while not self._stop.is_set():
                now = datetime.now(db.TZ)
                second = now.hour * 3600 + now.minute * 60 + now.second
                today = now.date().isoformat()
                if session and (today != day or second >= FINAL_DEADLINE):
                    write_diagnostics(self.archive_path, day, session, "session_end")
                    if session.previous:
                        with closing(connect(self.archive_path)) as conn, conn:
                            conn.execute("INSERT OR IGNORE INTO seal_days (date, records) VALUES (?, ?)",
                                         (day, json.dumps(session.closing_results())))
                        prune_confirmed(self.archive_path)
                    session = None
                if not sampling_time(second) or exchange_calendar.is_closed(now.date()):
                    self._stop.wait(SAMPLE_INTERVAL)
                    continue
                if session is None:
                    day, session, next_discovery = today, Session(), 0
                    if read_results(self.archive_path, day) is not None:
                        session = None
                        self._stop.wait(SAMPLE_INTERVAL)
                        continue
                try:
                    if monotonic() >= next_discovery:
                        next_discovery = monotonic() + DISCOVERY_INTERVAL
                        pool = None
                        try:
                            with closing(db.connect(self.archive_path)) as archive:
                                pool = live_pool.snapshot(archive, day)
                        except sqlite3.Error as exc:
                            logging.warning("读取盘中涨停池暂不可用：%s", exc)
                        if pool:
                            markets = {"沪市主板": "sh", "深市主板": "sz", "科创板": "sh", "创业板": "sz", "北交所": "bj"}
                            discovered = datetime.now(db.TZ)
                            discovered_at = discovered.hour * 3600 + discovered.minute * 60 + discovered.second
                            session.add_candidates(
                                (markets[row["market"]] + row["code"] for row in pool["records"] if row["market"] in markets),
                                discovered_at, "live_pool",
                            )
                        try:
                            for symbol in public_market.seal_candidates(day):
                                discovered = datetime.now(db.TZ)
                                discovered_at = discovered.hour * 3600 + discovered.minute * 60 + discovered.second
                                session.add_candidates((symbol,), discovered_at, "market_discovery")
                        except (requests.RequestException, ValueError, KeyError, OverflowError) as exc:
                            logging.warning("分类行情暂不可用：%s", exc)
                    codes = sorted(session.watching)
                    for start in range(0, len(codes), 100):
                        try:
                            quotes = public_market.depth(codes[start:start + 100], day)
                        except (requests.RequestException, ValueError) as exc:
                            logging.warning("盘口批次暂不可用：%s", exc)
                            continue
                        received = datetime.now(db.TZ)
                        received_second = received.hour * 3600 + received.minute * 60 + received.second
                        for quote in quotes:
                            session.observe(quote, received_second)
                except (OSError, sqlite3.Error) as exc:
                    logging.warning("封单采集暂不可用：%s", exc)
                self._stop.wait(SAMPLE_INTERVAL)
        finally:
            if session is not None:
                write_diagnostics(self.archive_path, day, session, "session_stopped")

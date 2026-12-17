"""Read-only public pool provider with date and schema validation."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import hashlib
import json
import math
import re
import time

import requests

from database import market_for

TZ = timezone(timedelta(hours=8))
SOURCE = "选股宝公开涨停池"
CLS_SOURCE = "财联社公开涨停池"
EASTMONEY_SEAL_SOURCE = "东方财富涨停池封板时间"
SUMMARY_SOURCE = "选股宝历史池 / 财联社当日池 / 连板档案线上已确认收盘池"
ARCHIVE_URL = "https://mylianban.com/api/"
POOL_URL = "https://flash-api.xuangubao.cn/api/pool/detail"
CLS_POOL_URL = "https://x-quote.cls.cn/quote/index/up_down_analysis"
EASTMONEY_SEAL_URL = "https://push2ex.eastmoney.com/getTopicZTPool"
CALENDAR_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
CALENDAR_SOURCE = "腾讯上证指数日线日期（辅助筛选交易日）"
ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "data" / "raw"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"
_SESSION = requests.Session()
# User-approved exclusions apply only to these historical stock/date pairs and
# their known zero-valued defects. Corrected rows are accepted again.
IGNORED_HISTORY_ZERO_FIELDS = {
    ("2020-02-25", "000953"): ("limit_up_days", "first_limit_up", "last_limit_up"),
    ("2020-03-17", "000502"): ("limit_up_days", "first_limit_up", "last_limit_up"),
    ("2020-05-14", "000408"): ("limit_up_days", "first_limit_up", "last_limit_up"),
    ("2020-05-19", "000408"): ("limit_up_days", "first_limit_up", "last_limit_up"),
    ("2020-05-19", "000615"): ("first_limit_up",),
}
SCOPE_NOTE = (
    "历史数据来自选股宝公开涨停池，当天优先采用财联社公开涨停池，展示范围以原始池实际收录为准；"
    "跨日补采时，选股宝未取得历史名单，可在核验交易日及完整名单后采用财联社补齐。"
    "直接来源均未取得缺失日期时，核对线上版公开收盘档案，仅补入已确认的整日名单。"
    "该来源并非交易所全量认证，未收录不等于未涨停。"
    "连板数直接采用来源 limit_up_days 字段；几天几板另属不同口径。"
)
METHOD_NOTE = (
    "首板记为 1，连板数采用所标注来源的 limit_up_days；"
    "选股宝记录的首次及末次封板日期、财联社记录的时间日期均须与请求日一致。"
    "财联社未提供的首次/末次封板时间、换手率及炸板次数留空。"
    "停牌与特殊阶段连续性沿用来源口径，未自行按涨幅推算。"
)


class ProviderError(RuntimeError):
    def __init__(self, message: str, raw_path: str | None = None):
        super().__init__(message)
        self.raw_path = raw_path


@dataclass
class DayResult:
    date: str
    records: list[dict]
    status: str
    note: str
    raw_path: str | None
    source: str = SOURCE


def valid_day(day: str) -> str:
    parsed = date.fromisoformat(day)
    if parsed.isoformat() != day:
        raise ValueError("日期必须为 YYYY-MM-DD")
    return day


def _get(url: str, params: dict, attempts: int = 3, *, referer: str = "https://xuangubao.cn/") -> requests.Response:
    last = None
    for attempt in range(attempts):
        try:
            response = _SESSION.get(url, params=params,
                                    headers={"User-Agent": UA, "Referer": referer},
                                    timeout=(8, 20))
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last = exc
            if attempt + 1 < attempts:
                time.sleep(min(2 ** (attempt + 1), 8))
    raise ProviderError(f"公开接口请求失败（已尝试 {attempts} 次）：{last}")


def _save_raw(prefix: str, response: requests.Response, raw_dir: Path) -> str:
    raw_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(response.content).hexdigest()[:12]
    stamp = datetime.now(TZ).strftime("%Y%m%dT%H%M%S%f")
    path = raw_dir / f"{prefix}_{stamp}_{digest}.json"
    path.write_bytes(response.content)
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def _number(value, field: str, optional: bool = False) -> float | None:
    if value is None and optional:
        return None
    if isinstance(value, bool):
        raise ProviderError(f"{field} 不是有效数字")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ProviderError(f"{field} 不是有效数字") from None
    if not number.is_finite():
        raise ProviderError(f"{field} 不是有限数字")
    converted = float(number)
    if not math.isfinite(converted):
        raise ProviderError(f"{field} 超出可保存的有限数值范围")
    return converted


def _positive_integer(value, field: str) -> int:
    number = _number(value, field)
    if number < 1 or number != int(number) or number > 9223372036854775807:
        raise ProviderError(f"{field} 必须为正整数")
    return int(number)


def _time_on_day(value, field: str, day: str) -> str:
    timestamp = _positive_integer(value, field)
    try:
        observed = datetime.fromtimestamp(timestamp, TZ)
    except (ValueError, OSError, OverflowError):
        raise ProviderError(f"{field} 时间戳无效") from None
    if observed.date().isoformat() != day:
        raise ProviderError(f"{field} 日期 {observed.date()} 与请求日 {day} 不一致")
    return observed.strftime("%H:%M:%S")


def normalize_pool(payload: dict, day: str) -> tuple[list[dict], str]:
    """Validate the pool, omitting only explicitly approved defective rows."""
    valid_day(day)
    if not isinstance(payload, dict) or payload.get("code") != 20000:
        raise ProviderError(f"选股宝返回失败或未知结构：{payload.get('code') if isinstance(payload, dict) else None}")
    for key in ("date", "trade_date", "qdate"):
        if payload.get(key) is not None:
            hint = str(payload[key])
            if re.fullmatch(r"[0-9]{8}", hint):
                hint = f"{hint[:4]}-{hint[4:6]}-{hint[6:]}"
            if hint != day:
                raise ProviderError(f"来源 {key} 日期 {hint} 与请求日 {day} 不一致")
    rows = payload.get("data")
    if rows is None and "data" in payload:
        return [], "来源 data 为 null，未确认该日数据。"
    if not isinstance(rows, list):
        raise ProviderError("选股宝 data 不是完整股票数组；需要核实接口结构或分页")
    normalized = {}
    duplicates = 0
    time_anomalies = []
    ignored_rows = {}
    for raw in rows:
        if not isinstance(raw, dict):
            raise ProviderError("股票记录结构无效")
        symbol = str(raw.get("symbol", ""))
        if not re.fullmatch(r"[0-9]{6}\.(SS|SH|SZ|BJ)", symbol):
            raise ProviderError(f"股票标识格式无效：{symbol}")
        code = symbol.split(".")[0]
        name = re.sub(r"\s+", "", str(raw.get("stock_chi_name") or ""))
        if not name:
            raise ProviderError(f"{symbol} 缺少历史名称")
        ignored_fields = IGNORED_HISTORY_ZERO_FIELDS.get((day, code))
        if (ignored_fields
                and all(not isinstance(raw.get(field), bool) and raw.get(field) in (0, "0")
                        for field in ignored_fields)):
            ignored_rows[code] = ignored_fields
            continue
        boards = _positive_integer(raw.get("limit_up_days"), "limit_up_days")
        first_time = _time_on_day(raw.get("first_limit_up"), "first_limit_up", day)
        last_time = _time_on_day(raw.get("last_limit_up"), "last_limit_up", day)
        if first_time > last_time:
            # Both raw timestamps already prove the requested date. An inverted
            # intraday interval makes these optional times unknown, not the
            # entire daily closing-pool snapshot invalid. Never swap or invent.
            time_anomalies.append(code)
            first_time = last_time = None
        close = _number(raw.get("price"), "price")
        if close <= 0:
            raise ProviderError(f"{symbol} 历史价格必须大于 0")
        pct = _number(raw.get("change_percent"), "change_percent")
        turnover = _number(raw.get("turnover_ratio"), "turnover_ratio", optional=True)
        pct_percent = pct * 100
        turnover_percent = turnover * 100 if turnover is not None else None
        if not math.isfinite(pct_percent) or (turnover_percent is not None and not math.isfinite(turnover_percent)):
            raise ProviderError("百分数换算结果超出有限数值范围")
        if turnover is not None and turnover < 0:
            raise ProviderError("turnover_ratio 不得为负数")
        total_capital = _number(raw.get("total_capital"), "total_capital", optional=True)
        open_times = _number(raw.get("break_limit_up_times"), "break_limit_up_times", optional=True)
        if open_times is not None and (open_times < 0 or open_times != int(open_times) or open_times > 9223372036854775807):
            raise ProviderError("break_limit_up_times 必须为非负整数")
        reason = raw.get("surge_reason") or {}
        if not isinstance(reason, dict):
            raise ProviderError("surge_reason 结构无效")
        record = {"date": day, "code": code, "name": name, "market": market_for(code),
                  "industry": None, "boards": boards, "close": close,
                  "pct_change": pct_percent, "turnover": turnover_percent,
                  "first_time": first_time, "last_time": last_time,
                  "open_times": int(open_times) if open_times is not None else None,
                  "total_market_cap": total_capital if total_capital is not None and total_capital > 0 else None,
                  "limit_up_reason": str(reason.get("stock_reason") or ""), "source": SOURCE}
        if code in normalized:
            if normalized[code] != record:
                raise ProviderError(f"同一日期股票 {code} 存在冲突记录")
            duplicates += 1
        else:
            normalized[code] = record
    note = f"移除 {duplicates} 条完全相同的重复记录。" if duplicates else ""
    if ignored_rows:
        fields = {"limit_up_days": "连板数", "first_limit_up": "首次封板时间", "last_limit_up": "末次封板时间"}
        skipped = "；".join(f"{code}（{'、'.join(fields[field] for field in ignored_rows[code])}为 0）"
                           for code in sorted(ignored_rows))
        note += f"已按确认跳过 {day} 的异常股票 {skipped}；其余记录逐条校验后归档，原始响应保留。"
    if time_anomalies:
        note += (f"来源 {','.join(sorted(set(time_anomalies)))} 封板时间顺序异常，"
                 "首次和末次时间按缺失保存；原始时间戳的交易日期已核验，原始响应保留。")
    return list(normalized.values()), note


def _historical_day(day: str, raw_dir: Path, *, attempts=3) -> DayResult:
    valid_day(day)
    response = _get(POOL_URL, {"pool_name": "limit_up", "date": day}, attempts=attempts)
    raw_path = _save_raw(f"xgb_{day}", response, Path(raw_dir))
    try:
        payload = response.json()
        records, note = normalize_pool(payload, day)
    except (ValueError, ProviderError) as exc:
        raise ProviderError(f"{day} 数据校验失败：{exc}", raw_path) from exc
    if not records:
        return DayResult(day, [], "empty", note + "来源返回空数据且不含可确认的该日时间戳；无法据此认定休市或没有涨停。", raw_path)
    return DayResult(day, records, "ok", note, raw_path)


def _historical_with_cls(day: str, raw_dir: Path) -> DayResult:
    history = original_error = None
    try:
        history = _historical_day(day, raw_dir)
    except ProviderError as exc:
        original_error = exc
    if history and history.status == "ok":
        return history

    try:
        fallback = _cls_day(day, raw_dir, attempts=1)
    except ProviderError as exc:
        cls_note, cls_raw_path = str(exc), exc.raw_path
    else:
        if fallback.status == "ok":
            return fallback
        cls_note, cls_raw_path = fallback.note, fallback.raw_path

    if original_error is not None:
        raise ProviderError(f"{original_error}；{cls_note}", original_error.raw_path or cls_raw_path) from original_error
    history.note += "；" + cls_note
    return history


def normalize_cls_pool(payload: dict, day: str) -> list[dict]:
    """Validate the entire public CLS pool, including its declared row count."""
    valid_day(day)
    if not isinstance(payload, dict) or payload.get("code") != 200:
        raise ProviderError("财联社返回失败或未知结构")
    raw_rows = payload.get("data")
    if not isinstance(raw_rows, list):
        raise ProviderError("财联社 data 不是完整股票数组")
    rows, seen = [], set()
    for raw in raw_rows:
        if not isinstance(raw, dict):
            raise ProviderError("财联社股票记录结构无效")
        symbol = str(raw.get("secu_code", ""))
        if not re.fullmatch(r"(?:sh|sz|bj)[0-9]{6}", symbol):
            raise ProviderError(f"财联社股票标识无效：{symbol}")
        code = symbol[2:]
        if code in seen:
            raise ProviderError(f"财联社同日重复股票：{code}")
        seen.add(code)
        if _positive_integer(raw.get("num_stocks"), "num_stocks") != len(raw_rows):
            raise ProviderError("财联社股票总数与完整数组长度不一致")
        try:
            observed = datetime.fromisoformat(raw["time"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("财联社缺少可核验日期的股票时间") from exc
        if observed.tzinfo is not None:
            observed = observed.astimezone(TZ)
        if observed.date().isoformat() != day:
            raise ProviderError(f"财联社股票时间日期与请求日 {day} 不一致")
        name = re.sub(r"\s+", "", str(raw.get("secu_name") or ""))
        if not name:
            raise ProviderError("财联社缺少股票名称")
        price = _number(raw.get("last_px"), "last_px")
        change = _number(raw.get("change"), "change") * 100
        if price <= 0 or not math.isfinite(change):
            raise ProviderError("财联社价格或涨幅无效")
        rows.append({"date": day, "code": code, "name": name, "market": market_for(code),
                     "industry": None, "boards": _positive_integer(raw.get("limit_up_days"), "limit_up_days"),
                     "close": price, "pct_change": change, "turnover": None,
                     # CLS's generic time proves the date; its semantics do not
                     # establish the first/last seal times used by our archive.
                     "first_time": None, "last_time": None, "open_times": None,
                     "limit_up_reason": str(raw.get("up_reason") or ""), "source": CLS_SOURCE})
    return rows


def _cls_day(day: str, raw_dir: Path, *, attempts=3) -> DayResult:
    params = {"app": "CailianpressWeb", "os": "web", "sv": "8.7.9",
              "type": "up_pool", "way": "last_px", "rever": 1}
    response = _get(CLS_POOL_URL, params, attempts=attempts)
    raw_path = _save_raw(f"cls_{day}", response, Path(raw_dir))
    try:
        rows = normalize_cls_pool(response.json(), day)
    except (ValueError, ProviderError) as exc:
        raise ProviderError(f"财联社 {day} 数据校验失败：{exc}", raw_path) from exc
    return DayResult(day, rows, "ok" if rows else "empty",
                     "财联社公开当日涨停池，整池日期及总数已校验；来源连板口径包含其停牌连续性处理。" if rows
                     else "财联社当日池为空，尚未确认该日数据。", raw_path, CLS_SOURCE)


def fetch_eastmoney_seal_times(day: str, raw_dir: Path) -> DayResult:
    """Get date-verified seal times and available total market caps."""
    compact = valid_day(day).replace("-", "")
    response = _get(EASTMONEY_SEAL_URL, {
        "ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt",
        "Pageindex": 0, "pagesize": 5000, "sort": "fbt:asc", "date": compact,
    }, attempts=1, referer="https://quote.eastmoney.com/")
    raw_path = _save_raw(f"eastmoney_clocks_{day}", response, raw_dir)
    try:
        payload = response.json()
    except ValueError as exc:
        raise ProviderError("东方财富封板时间响应不是有效 JSON", raw_path) from exc
    rows = normalize_eastmoney_seal_times(payload, day, raw_path)
    return DayResult(day, rows, "ok" if rows else "empty", "", raw_path, EASTMONEY_SEAL_SOURCE)


def normalize_eastmoney_seal_times(payload, day: str, raw_path: str) -> list[dict]:
    data = payload.get("data") if isinstance(payload, dict) and type(payload.get("rc")) is int and payload["rc"] == 0 else None
    if not isinstance(data, dict) or str(data.get("qdate")) != day.replace("-", ""):
        raise ProviderError("东方财富封板时间缺少可核验的所选交易日", raw_path)
    pool, count = data.get("pool"), data.get("tc")
    if not isinstance(pool, list) or type(count) is not int or count != len(pool):
        raise ProviderError("东方财富封板时间名单未完整返回", raw_path)

    def session_clock(clock):
        if type(clock) is not int or not (92500 <= clock <= 113000 or 130000 <= clock <= 150000):
            return None
        hour, tail = divmod(clock, 10000)
        minute, second = divmod(tail, 100)
        if minute < 60 and second < 60:
            return f"{hour:02d}:{minute:02d}:{second:02d}"
        return None

    rows, seen = [], set()
    for item in pool:
        code = item.get("c") if isinstance(item, dict) else None
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code) or code in seen:
            raise ProviderError("东方财富封板时间股票代码无效或重复", raw_path)
        seen.add(code)
        price = _number(item.get("p"), "东方财富涨停价") / 1000
        if price <= 0:
            raise ProviderError("东方财富涨停价必须大于零", raw_path)
        first, last = session_clock(item.get("fbt")), session_clock(item.get("lbt"))
        if first is not None and last is not None and first <= last:
            row = {"code": code, "close": price, "first_time": first, "last_time": last}
            try:
                total_cap = _number(item.get("tshare"), "东方财富总市值", optional=True)
            except ProviderError:
                total_cap = None
            if total_cap is not None and total_cap > 0:
                row["total_market_cap"] = total_cap
            open_times = item.get("zbc")
            if type(open_times) is int and open_times >= 0:
                row["open_times"] = open_times
            rows.append(row)
    return rows


def _archive_json(route, params):
    # No local settings or stock selections are sent. Never store an enriched web response.
    response = _get(ARCHIVE_URL + route, params, attempts=1, referer="https://mylianban.com/")
    try:
        return response.json()
    except ValueError as exc:
        raise ProviderError("线上档案返回格式异常") from exc


def online_archive_dates(start, end):
    """Add known sessions during calendar outages without advancing the index calendar."""
    try:
        meta = _archive_json("meta", {})
        days, coverage = meta["dates"], meta["coverage"]
        if (not isinstance(days, list) or not days or days != sorted(set(days))
                or len(days) != coverage["days"] or days[-1] != meta["latest_date"]):
            raise ValueError("交易日期与档案统计不符")
        complete = (coverage["status"] == "complete"
                    and valid_day(meta["range_start"]) <= start and valid_day(meta["range_end"]) >= end)
        return [day for day in days if start <= valid_day(day) <= end], complete
    except (KeyError, ValueError, TypeError) as exc:
        raise ProviderError("线上档案交易日期异常") from exc


def _archive_day(day):
    data = _archive_json("date", {"date": day, "sector": 0, "exclude_star": 0,
                                  "exclude_bse": 0, "exclude_gem": 0, "exclude_st": 0})
    fields = ("date", "code", "name", "market", "boards", "close", "pct_change",
              "turnover", "first_time", "last_time", "open_times", "source")
    try:
        if data["date"] != day or data["data_status"] != "ok" or data["provisional"] is not False:
            raise ValueError("所选交易日尚无已确认的收盘档案")
        rows = data["rows"]
        if not rows or len(rows) != data["available_total"] or len(rows) != data["stats"]["total"]:
            raise ValueError("涨停名单不完整")
        source = data["source"]
        if source not in (SOURCE, CLS_SOURCE):
            raise ValueError("来源未经确认")
        if (len({row["code"] for row in rows}) != len(rows)
                or Counter(row["boards"] for row in rows) != {b["boards"]: b["count"] for b in data["board_counts"]}):
            raise ValueError("股票代码重复或梯队家数不符")
        records = []
        for row in rows:
            if (row["date"] != day or row["source"] != source or row.get("suspended")
                    or not re.fullmatch("[0-9]{6}", row["code"]) or not row["name"].strip()
                    or type(row["boards"]) is not int or row["boards"] < 1
                    or not math.isfinite(row["close"]) or row["close"] <= 0
                    or not math.isfinite(row["pct_change"])
                    or row["turnover"] is not None and not math.isfinite(row["turnover"])):
                raise ValueError("股票记录与交易日或行情口径不符")
            records.append({key: row[key] for key in fields})
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ProviderError(f"线上收盘档案 {day} 核验失败：{exc}") from exc
    return DayResult(day, records, "ok", "由连板档案线上版公开收盘池补齐，日期、家数与梯队已核验。", None, source)


def fetch_day(day: str, raw_dir: Path = RAW_DIR, *, now=None, allow_historical_cls=True,
              allow_archive=False) -> DayResult:
    """Only an unconfirmed session past its close may use the public archive."""
    from live_update import target_day

    current = (now or datetime.now(TZ)).astimezone(TZ)
    if not allow_archive or day > target_day(current):
        return _direct_day(day, raw_dir, current, allow_historical_cls)
    try:
        result = _direct_day(day, raw_dir, current, allow_historical_cls)
    except ProviderError as exc:
        problem, path = str(exc), exc.raw_path
    else:
        if result.status == "ok":
            return result
        problem, path = result.note, result.raw_path
    try:
        return _archive_day(day)
    except ProviderError as exc:
        raise ProviderError(f"{problem}；线上补档：{exc}", path) from exc


def _direct_day(day, raw_dir, current, allow_historical_cls):
    from live_update import CLOSE_READY

    valid_day(day)
    today = current.date().isoformat()
    live_allowed = day == today and current.time() >= CLOSE_READY
    if not live_allowed:
        if day < today and allow_historical_cls:
            return _historical_with_cls(day, raw_dir)
        return _historical_day(day, raw_dir)
    failures = []
    try:
        result = _cls_day(day, raw_dir)
        if result.status == "ok":
            return result
        failures.append(result.note)
    except ProviderError as exc:
        failures.append(str(exc))
    try:
        result = _historical_day(day, raw_dir)
        if result.status == "ok":
            return result
        failures.append(result.note)
    except ProviderError as exc:
        failures.append(str(exc))
    response = _get(POOL_URL, {"pool_name": "limit_up"})
    raw_path = _save_raw(f"xgb_live_{day}", response, Path(raw_dir))
    try:
        rows, note = normalize_pool(response.json(), day)
    except (ValueError, ProviderError) as exc:
        raise ProviderError(f"当天各来源未取得可确认的数据：{'；'.join(failures)}；实时池：{exc}", raw_path) from exc
    if not rows:
        return DayResult(day, [], "empty", "当天各来源暂未返回可确认的数据；空返回不代表没有涨停。", raw_path)
    return DayResult(day, rows, "ok", "历史入口未就绪，采用封板日期已逐只校验的选股宝收盘后实时池。" + note, raw_path)


def fetch_live_day(day: str, raw_dir: Path = RAW_DIR, *, now=None) -> DayResult:
    """Read today's provisional pool without changing the closing archive policy."""
    valid_day(day)
    current = (now or datetime.now(TZ)).astimezone(TZ)
    if day != current.date().isoformat():
        raise ProviderError("盘中接口只能读取北京时间当天，不能用于历史归档")
    failures = []
    try:
        result = _cls_day(day, raw_dir, attempts=1)
        if result.status == "ok":
            return result
        failures.append(result.note)
    except ProviderError as exc:
        failures.append(str(exc))
    response = _get(POOL_URL, {"pool_name": "limit_up"}, attempts=1)
    raw_path = _save_raw(f"xgb_intraday_{day}", response, Path(raw_dir))
    try:
        rows, note = normalize_pool(response.json(), day)
    except (ValueError, ProviderError) as exc:
        raise ProviderError(f"盘中池暂不可用：{'；'.join(failures)}；{exc}", raw_path) from exc
    return DayResult(day, rows, "ok" if rows else "empty",
                     "盘中暂定涨停池，收盘后另行确认。" + note if rows else "盘中来源未返回可确认的数据，保留上次快照。",
                     raw_path)


def trading_dates(start: str, end: str, raw_dir: Path = RAW_DIR) -> tuple[list[str], str]:
    """Index bar dates are a pragmatic calendar, not exchange-certified coverage."""
    valid_day(start)
    valid_day(end)
    if start > end:
        raise ValueError("开始日期晚于结束日期")
    response = _get(CALENDAR_URL, {"param": f"sh000001,day,{start},{end},1000,"})
    raw_path = _save_raw("tencent_index_calendar", response, Path(raw_dir))
    try:
        payload = response.json()
        if payload.get("code") != 0:
            raise ProviderError("指数日线接口返回失败")
        rows = payload["data"]["sh000001"]["day"]
        if not isinstance(rows, list) or not rows:
            raise ProviderError("未取得上证指数日线日期")
        days = sorted({valid_day(row[0]) for row in rows if isinstance(row, list) and row})
        if len(days) != len(rows) or any(day < start or day > end for day in days):
            raise ProviderError("指数日线日期重复或超出请求范围")
        if len(rows) >= 1000:
            raise ProviderError("指数日线触及请求上限，可能被截断")
    except (KeyError, TypeError, ValueError, ProviderError) as exc:
        raise ProviderError(f"辅助交易日历校验失败：{exc}", raw_path) from exc
    return days, raw_path

"""Read-only access to the Eastmoney monitoring snapshot and daily candidate feed."""
from __future__ import annotations

from datetime import datetime
import math
import re
from typing import TypedDict
from urllib.parse import urlsplit

import requests

from provider import UA, valid_day

MONITOR_URL = "https://mobappconfig.securities.eastmoney.com/emcfg/stock_monitor.json"
CANDIDATE_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
MONITOR_SOURCE = "东方财富证券重点监控"
CANDIDATE_SOURCE = "东方财富异常波动数据"
_MARKETS = {"0": "SZ", "1": "SH", "B": "BJ"}


class MonitorRecord(TypedDict):
    code: str
    name: str
    market: str
    start: str
    end: str
    url: str | None


class CandidateRecord(TypedDict):
    code: str
    name: str
    market: str
    day: str
    change_pct: float
    deviation: float
    trigger_pct: float
    duration_days: int
    rule: str
    triggered: bool
    positive: bool


def _get_json(url: str, referer: str, params: dict | None = None):
    response = requests.get(url, params=params, headers={"User-Agent": UA, "Referer": referer},
                            timeout=(5, 10))
    response.raise_for_status()
    return response.json()


def _security(code, name, market) -> tuple[str, str, str]:
    if (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code)
            or not isinstance(name, str) or not name.strip()
            or not isinstance(market, str) or market not in _MARKETS):
        raise ValueError("东方财富异动数据的证券信息异常")
    return code, name.strip(), _MARKETS[market]


def fetch_monitor() -> list[MonitorRecord]:
    """Fetch the published snapshot of monitored securities, including non-stocks.

    The upstream URL exposes its current snapshot. Its date windows cannot
    reconstruct the complete list on a past date.
    """
    payload = _get_json(MONITOR_URL, "https://vipmoney.eastmoney.com/")
    if not isinstance(payload, list):
        raise ValueError("东方财富重点监控名单返回格式异常")
    records: list[MonitorRecord] = []
    for row in payload:
        if not isinstance(row, dict):
            raise ValueError("东方财富重点监控记录格式异常")
        code, name, market = _security(row.get("STKCODE"), row.get("STKNAME"), row.get("MARKET"))
        start = valid_day(row.get("VALIDATESTARTDATE") or "")
        end = valid_day(row.get("VALIDATEENDDATE") or "")
        if start > end:
            raise ValueError("东方财富重点监控日期顺序异常")
        link = row.get("LINK_URL")
        parsed_link = urlsplit(link) if isinstance(link, str) else None
        # Source links are optional and displayed to users.
        url = link if parsed_link and parsed_link.scheme == "https" and parsed_link.netloc else None
        records.append({"code": code, "name": name, "market": market,
                        "start": start, "end": end, "url": url})
    return records


def fetch_candidates(day: str) -> list[CandidateRecord]:
    """Fetch the provider's selected candidates and trigger reports for one day.

    The upstream feed has limited historical coverage and is often empty until
    after the session. An empty response only indicates no data was supplied.
    """
    day = valid_day(day)
    payload = _get_json(CANDIDATE_URL, "https://data.eastmoney.com/", {
        "reportName": "RPT_WATCH_UNUSUAL_FLUCTUATE", "columns": "ALL",
        "filter": f"(TRADE_DATE='{day}')", "pageNumber": 1, "pageSize": 500,
        "source": "WEB", "client": "WEB",
    })
    if not isinstance(payload, dict):
        raise ValueError("东方财富异常波动数据返回格式异常")
    result = payload.get("result")
    if (payload.get("success") is False and payload.get("code") == 9201
            and payload.get("message") == "返回数据为空" and result is None):
        return []
    if (payload.get("success") is not True or not isinstance(result, dict)
            or not isinstance(result.get("data"), list)):
        raise ValueError("东方财富异常波动数据返回格式异常")
    rows = result["data"]
    if result.get("count") != len(rows):
        raise ValueError("东方财富异常波动当日数据未完整返回")

    records: list[CandidateRecord] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("东方财富异常波动记录格式异常")
        code, name, market = _security(row.get("SECURITY_CODE"), row.get("SECURITY_NAME_ABBR"),
                                       row.get("MARKET_CODE"))
        if datetime.fromisoformat(row.get("TRADE_DATE") or "").date().isoformat() != day:
            raise ValueError("东方财富异常波动记录日期与请求日不一致")
        triggered, positive = row.get("IS_HAPPEN"), row.get("IS_POSITIVE")
        rule, duration = row.get("UNUSUAL_TYPE"), row.get("MAX_DAYS")
        if (triggered not in ("0", "1") or positive not in ("0", "1")
                or not isinstance(rule, str) or not rule.strip()
                or type(duration) is not int or duration < 1):
            raise ValueError("东方财富异常波动记录的规则字段异常")
        values = (row.get("CHANGE_RATE"), row.get("DEVUATION_VALUE"), row.get("CHANGE_RATE_TARGET"))
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            raise ValueError("东方财富异常波动记录的涨幅或偏离值异常")
        change_pct, deviation, trigger_pct = values
        # Multiple rules can appear for a single code on the same day.
        records.append({
            "code": code, "name": name, "market": market, "day": day,
            "change_pct": float(change_pct), "deviation": float(deviation), "trigger_pct": float(trigger_pct),
            "duration_days": duration, "rule": rule.strip(), "triggered": triggered == "1",
            "positive": positive == "1",
        })
    return records

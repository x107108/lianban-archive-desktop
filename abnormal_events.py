"""Read dated, exchange-confirmed severe abnormal movements for Shanghai and Shenzhen A shares."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import re
from urllib.parse import urlencode

import requests


SSE_API = "https://query.sse.com.cn/marketdata/tradedata/"
SSE_QUERY = "https://query.sse.com.cn/"
SSE_MAIN = "https://www.sse.com.cn/disclosure/diclosure/ycjyxx/main/"
SSE_STAR = "https://www.sse.com.cn/star/disclosure/ycjyxx/"
SSE_STAR_DETAIL = "https://www.sse.com.cn/disclosure/diclosure/ycjyxx/star/detail.shtml"
SSE_MAIN_HISTORY = "https://www.sse.com.cn/disclosure/diclosure/public/inquirydata/index.shtml"
SSE_STAR_HISTORY = "https://www.sse.com.cn/disclosure/diclosure/public/inquirydatatib/index.shtml"
SZSE_API = "https://www.szse.cn/api/report/ShowReport/data"
SZSE_PAGE = "https://www.szse.cn/www/disclosure/deal/public/index.html"
CONFIRMED_SOURCES = ("上交所主板", "上交所科创板", "深交所")
SSE_MAIN_TYPES = ("Z3", "Z4", "Z5", "Z6", "Z7", "Z8")
SSE_STAR_TYPES = ("7", "8", "9", "10", "11", "12")
SEVERE_RULES = ("same_up", "same_down", "10_up", "10_down", "30_up", "30_down")
SZSE_DETAIL_ID = re.compile(r"CATALOGID=1842_yzycdetal[^'\"]*&ZBDM=(\d+)")
SSE_REASONS = (
    "连续10个交易日内{count}次出现同向上涨异常波动",
    "连续10个交易日内{count}次出现同向下跌异常波动",
    "连续10个交易日内累计涨幅偏离值达到100%",
    "连续10个交易日内累计跌幅偏离值达到-50%",
    "连续30个交易日内累计涨幅偏离值达到200%",
    "连续30个交易日内累计跌幅偏离值达到-70%",
)


def _get_json(url, params, referer):
    response = requests.get(url, params=params, timeout=(4, 8), headers={
        "User-Agent": "Mozilla/5.0", "Referer": referer,
    })
    response.raise_for_status()
    return response.json()


def _sse(day, *, star=False):
    trade_day = day.replace("-", "")
    params = {"tradeDate": trade_day, "flag": ""}
    if not star:
        params["token"] = "QUERY"
    endpoint = "queryKCBTradeInfo.do" if star else "queryAllTradeOpenDate.do"
    page = SSE_STAR if star else SSE_MAIN
    response = _get_json(SSE_API + endpoint, params, page)
    if response["tradeDate"] != trade_day or response["actionErrors"]:
        raise ValueError("上交所返回日期或数据格式异常")
    report = response["pageHelp"]
    if report is None:
        return []  # The main-board endpoint returns a null report for dates without disclosures.
    rows = report["data"]
    if not isinstance(rows, list):
        raise ValueError("上交所数据格式异常")

    types = SSE_STAR_TYPES if star else SSE_MAIN_TYPES
    reasons = dict(zip(types, (reason.format(count=3 if star else 4) for reason in SSE_REASONS)))
    detail_url = SSE_STAR_DETAIL if star else SSE_MAIN + "detail.shtml"
    start_field, end_field = ("unnormalStartDate", "unnormalEndDate") if star else ("unnormalStart", "unnormalEnd")
    events = []
    for row in rows:
        ref_type = str(row["refType"])
        code = row["secCode"]
        if ref_type not in reasons or not re.fullmatch(r"(?:68|60)\d{4}", code):
            continue
        if row["tradeDate"] != trade_day:
            raise ValueError("上交所记录日期与查询日期不一致")
        name = row["secAbbr"]
        events.append({
            "date": day, "code": code, "name": name, "exchange": "SSE", "reason": reasons[ref_type],
            "start_date": datetime.strptime(row[start_field], "%Y%m%d").date().isoformat(),
            "end_date": datetime.strptime(row[end_field], "%Y%m%d").date().isoformat(),
            "deviation_pct": float(row["secIndct"]) if row.get("secIndct") else None,
            "source_url": detail_url + "?" + urlencode({
                "tradeDate": trade_day, "secCode": code, "secAbbr": name, "refType": ref_type,
            }),
        })
    return events


def _szse_rows(start, end, code=None):
    params = {"SHOWTYPE": "JSON", "CATALOGID": "1842_xxpl_after", "TABKEY": "tab1",
              "txtStart": start, "txtEnd": end, "PAGENO": 1}
    if code is not None:
        params["txtDMorJC"] = code
    page_count = 1
    while params["PAGENO"] <= page_count:
        report, = _get_json(SZSE_API, params, SZSE_PAGE)
        metadata, rows = report["metadata"], report["data"]
        if (metadata["catalogid"] != params["CATALOGID"] or metadata["pageno"] != params["PAGENO"]
                or not isinstance(rows, list)):
            raise ValueError("深交所公开信息分页或数据格式异常")
        page_count = metadata["pagecount"]
        for row in rows:
            if not start <= row["dqrq"] <= end or (code is not None and row["zqdm"] != code):
                raise ValueError("深交所记录日期或代码与查询条件不一致")
            yield row
        params["PAGENO"] += 1


def _szse(day):
    events = []
    for row in _szse_rows(day, day):
        code, reason = row["zqdm"], row["plyy"]
        match = SZSE_DETAIL_ID.search(row.get("bz") or "")
        if not re.fullmatch(r"(?:00|30)\d{4}", code) or (not match and "严重异常" not in reason):
            continue
        start_date = end_date = None
        source_url = SZSE_PAGE
        if match:
            detail_params = {"SHOWTYPE": "JSON", "CATALOGID": "1842_yzycdetal", "TABKEY": "tab1,tab2",
                             "DQRQ": day, "ZQDM": code, "ZBDM": match[1]}
            source_url = SZSE_API + "?" + urlencode(detail_params)
            try:
                detail = _get_json(SZSE_API, detail_params, SZSE_PAGE)[0]["data"][0]
                if detail["dqrq"] == day and code in detail["zqjc"]:
                    start_date, end_date = (date.fromisoformat(value.strip()).isoformat()
                                            for value in detail["ycqj"].split("至"))
            except (requests.RequestException, ValueError, IndexError, KeyError, TypeError):
                # The dated disclosure remains confirmed when only its detailed period is unavailable.
                pass
        deviation = re.search(r"偏离值累计达到([+-]?\d+(?:\.\d+)?)%", reason)
        events.append({
            "date": day, "code": code, "name": row["zqjc"], "exchange": "SZSE", "reason": reason,
            "start_date": start_date, "end_date": end_date,
            "deviation_pct": float(deviation[1]) if deviation else None,
            "source_url": source_url,
        })
    return events


def _sse_severe_history(code, start, end):
    star = code.startswith("68")
    params = {"isPagination": "true", "pageHelp.pageSize": 25, "pageHelp.cacheSize": 1,
              "secCode": code, "token": "QUERY"}
    if star:
        endpoint, referer = "commonQuery.do", SSE_STAR_HISTORY
        params.update(sqlId="COMMON_SSE_PL_JYXXPL_KCBJYGKXX_GGCX_L",
                      beginDate=start.replace("-", ""), endDate=end.replace("-", ""))
        code_field, date_field, type_field = "SEC_CODE", "TRADE_DATE", "TYPE"
    else:
        endpoint, referer = "commonSoaQuery.do", SSE_MAIN_HISTORY
        params.update(sqlId="JYGKXX_ZL", tradeDateStart=start, tradeDateEnd=end)
        code_field, date_field, type_field = "secCode", "tradeDate", "refType"
    rules = dict(zip(SSE_STAR_TYPES if star else SSE_MAIN_TYPES, SEVERE_RULES))
    page = page_count = 1
    while page <= page_count:
        params.update({f"pageHelp.{field}": page for field in ("pageNo", "beginPage", "endPage")})
        response = _get_json(SSE_QUERY + endpoint, params, referer)
        report, rows = response["pageHelp"], response["result"]
        if (response["actionErrors"] or response["fieldErrors"] or report["pageNo"] != page
                or not isinstance(rows, list)):
            raise ValueError("上交所历史披露分页或数据格式异常")
        page_count = report["pageCount"]
        for row in rows:
            day = datetime.strptime(row[date_field], "%Y%m%d").date().isoformat()
            if not start <= day <= end or row[code_field] != code:
                raise ValueError("上交所历史披露日期或代码与查询条件不一致")
            rule = rules.get(str(row[type_field]))
            if rule:
                yield rule, day
        page += 1


def _szse_severe_history(code, start, end):
    categories = {"2001": "same", "2002": "10", "2003": "30"}
    for row in _szse_rows(start, end, code):
        reason = row["plyy"]
        detail_id = SZSE_DETAIL_ID.search(row.get("bz") or "")
        if not detail_id and "严重异常" not in reason:
            continue
        category = categories.get(detail_id[1]) if detail_id else None
        direction = None
        if "正向" in reason or "涨幅" in reason:
            direction = "up"
        elif "负向" in reason or "跌幅" in reason:
            direction = "down"
        yield f"{category}_{direction}" if category and direction else "other", row["dqrq"]


def severe_dates(code: str, start: str, end: str) -> dict[str, tuple[str, ...]]:
    """Return confirmed disclosure dates per rule, including earlier resets on a trigger day."""
    if (date.fromisoformat(start).isoformat() != start or date.fromisoformat(end).isoformat() != end
            or start > end):
        raise ValueError("交易日期范围异常")
    if re.fullmatch(r"(?:60|68)\d{4}", code):
        history = _sse_severe_history(code, start, end)
    elif re.fullmatch(r"(?:00|30)\d{4}", code):
        history = _szse_severe_history(code, start, end)
    else:
        raise ValueError("仅支持沪深 A 股的异常波动披露")
    result = {}
    for rule, day in history:
        result.setdefault(rule, set()).add(day)
    return {rule: tuple(sorted(days)) for rule, days in result.items()}


def fetch_confirmed_report(day: str, *, sources=CONFIRMED_SOURCES) -> dict:
    """Read the requested official feeds for one exact date."""
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("交易日期格式应为 YYYY-MM-DD")

    result = {"events": [], "unavailable_sources": []}
    feeds = dict(zip(CONFIRMED_SOURCES, ((_sse, {}), (_sse, {"star": True}), (_szse, {}))))
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {source: pool.submit(fetch, day, **options) for source, (fetch, options) in feeds.items() if source in sources}
        for source, job in jobs.items():
            try:
                result["events"].extend(job.result())
            except (requests.RequestException, ValueError, IndexError, KeyError, TypeError):
                result["unavailable_sources"].append(source)
    result["events"].sort(key=lambda event: (event["code"], event["reason"]))
    return result

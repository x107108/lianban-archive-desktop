"""Public Tonghuashun board catalogue and exact-date minute quotes."""
from datetime import date
from functools import lru_cache
from html import unescape
import json
from pathlib import Path
import re

import requests

import exchange_calendar
import intraday


SOURCE = "同花顺指数"
CATALOG = Path(__file__).resolve().parent / "resources" / "ths_sector_catalog.json"
MARKET_HOME = "https://q.10jqka.com.cn/"
QUOTE_HOME = "https://d.10jqka.com.cn/"
F10_HOME = "https://basic.10jqka.com.cn/"
QUOTE_PATHS = ("v6/time/{market}/last.js", "v6/time/{market}/defer/last.js", "v4/time/{market}/last.js")
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": MARKET_HOME}
TIMEOUT = (3, 5)


def _page(path):
    response = requests.get(MARKET_HOME + path, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return response.content.decode("gb18030", errors="replace")


def _directory_links(page, category):
    pattern = (r'<a\b[^>]*href="(?:https?:)?//q\.10jqka\.com\.cn/' + category +
               r'/detail/code/(\d{6})/?"[^>]*>([^<>]+)</a>')
    return {code: unescape(name).strip() for code, name in re.findall(pattern, page)}


def _concept_code(identity, name):
    header = re.search(r"<h3>\s*([^<>]+?)\s*<span>\s*(\d{6})\s*</span>\s*</h3>",
                       _page(f"gn/detail/code/{identity}/"))
    if header and unescape(header[1]).strip() == name:
        return header[2]
    return None


@lru_cache(maxsize=1)
def _snapshot():
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def catalog_as_of():
    return _snapshot()["as_of"]


def catalog(*, refresh=False, previous=()):
    """Read the verified local directory; optionally check official site changes."""
    snapshot = _snapshot()
    industry = dict(snapshot["industry"])
    concepts = {page: (code, name) for page, code, name in snapshot["concept"]}
    industry.update((row["code"][3:], row["name"]) for row in previous if row["category"] == "industry")
    concepts.update((row["page_id"], (row["code"][3:], row["name"])) for row in previous
                    if row["category"] == "concept" and row.get("page_id"))
    if refresh:
        try:
            published_industry = _directory_links(_page("thshy/"), "thshy")
        except requests.RequestException:
            published_industry = {}
        try:
            published_concepts = _directory_links(_page("gn/"), "gn")
        except requests.RequestException:
            published_concepts = {}
        if not published_industry and not published_concepts:
            raise OSError("同花顺公开目录暂时无法复核。")
        industry.update(published_industry)
        for page, name in published_concepts.items():
            if page in concepts and concepts[page][1] == name:
                continue
            try:
                code = _concept_code(page, name)
            except requests.RequestException:
                continue
            if code:
                concepts[page] = code, name
    records = [(None, code, name) for code, name in industry.items()]
    records.extend((page, code, name) for page, (code, name) in concepts.items())
    rows = [{"code": "THS" + code, "name": name, "provider": "ths", "category": "concept" if page else "industry",
             "aliases": [code + ".TI"], "page_id": page} for page, code, name in records]
    return list({row["code"]: row for row in rows}.values())


def stock_sector_codes(code, category):
    """Read the named stock's current memberships from a public F10 page."""
    view, title = ("field", "行业对比") if category == "industry" else ("concept", "概念题材")
    response = requests.get(f"{F10_HOME}{code}/{view}.html",
                            headers={**HEADERS, "Referer": F10_HOME}, timeout=TIMEOUT)
    if response.status_code in (401, 403, 429):
        raise PermissionError("同花顺 F10 访问受限")
    response.raise_for_status()
    raw = response.content
    page = raw.decode("utf-8-sig" if b"charset=utf-8" in raw[:4096].lower() else "gb18030")
    heading = re.search(r"<title>\s*([^<]*)</title>", page, re.I)
    if not heading or f"({code})" not in heading[1] or title not in heading[1]:
        raise ValueError("同花顺 F10 页面股票代码或栏目不符")

    if category == "industry":
        # The F10 industry-news link uses the matching quote code with a leading zero.
        found = re.findall(r'<a\b[^>]*\bhref=["\'](?:https?:)?//index\.10jqka\.com\.cn/list/field/0(\d{6})/?["\']',
                           page, re.I)
        if len(set(found)) != 1:
            raise ValueError("同花顺未提供可核验的行业指数代码")
        return ["THS" + found[0]]

    if not re.search(r'<table\b[^>]*\bclass=["\'][^"\']*\bgnContent\b', page, re.I):
        raise ValueError("同花顺未提供可核验的概念表")
    # The F10 cid identifies a topic page. Only clid is a quote code.
    found = re.findall(r'<td\b(?=[^>]*\bclass=["\'][^"\']*\bgnName\b[^"\']*["\'])[^>]*\bclid=["\'](\d{6})["\']',
                       page, re.I)
    return ["THS" + item for item in dict.fromkeys(found)]


def _decode(body, market, day):
    callback = re.fullmatch(r"\s*quotebridge_\w+\((\{.*\})\)\s*;?\s*", body, re.DOTALL)
    if not callback:
        raise ValueError("同花顺分时返回格式不符")
    detail = json.loads(callback[1]).get(market)
    selected = day.replace("-", "")
    if not detail or detail.get("date") != selected or detail.get("dates", [selected]) != [selected] or not detail.get("data"):
        return None
    points = []
    for item in detail["data"].split(";"):
        fields = item.split(",")
        if len(fields) != 5 or not re.fullmatch(r"\d{4}", fields[0]):
            raise ValueError("同花顺分时分钟字段不符")
        clock = fields[0][:2] + ":" + fields[0][2:]
        slot = intraday.session_slot(clock)
        if slot is None or (points and slot <= points[-1]["slot"]):
            raise ValueError("同花顺分时时间超出交易时段或重复")
        # Field 4 is the constituents' average transaction price, in yuan,
        # while the index is quoted in points. It is not an index average line.
        points.append({"slot": slot, "time": clock, "price": intraday.number(fields[1], positive=True),
                       "amount": intraday.number(fields[2]), "volume": intraday.number(fields[4]), "average": None})
    status = "ok" if len(points) == 241 else "partial"
    return {"date": day, "source": SOURCE, "points": points, "status": status,
            "previous_close": intraday.number(detail["pre"], positive=True),
            "reference_basis": "同花顺提供的所选日昨收", "note": f"同花顺返回 {len(points)} 个分钟数据点。"}


def minute_series(day, code):
    """Only accept the selected session; public pages usually expose their latest day."""
    selected = date.fromisoformat(day)
    if not re.fullmatch(r"THS\d{6}", code):
        raise ValueError("请选择同花顺行业或概念指数代码")
    result = {"date": day, "source": SOURCE, "points": [], "status": "missing", "previous_close": None,
              "note": "同花顺公开分时未提供所选交易日的数据。"}
    if exchange_calendar.is_closed(selected):
        return result
    market = "bk_" + code[3:]
    checked, errors = False, False
    for path in QUOTE_PATHS:
        try:
            response = requests.get(QUOTE_HOME + path.format(market=market), headers=HEADERS, timeout=TIMEOUT)
            if response.status_code in (401, 403, 429):
                return {**result, "status": "error", "note": "同花顺公开分时访问受限，请稍后重试。"}
            if response.status_code in (204, 404):
                checked = True
                continue
            response.raise_for_status()
            decoded = _decode(response.text, market, day)
            checked = True
            if decoded:
                return decoded
        except (requests.RequestException, ValueError, KeyError, TypeError):
            errors = True
    if errors and not checked:
        result.update(status="error", note="同花顺行业或概念分时暂时无法读取。")
    return result

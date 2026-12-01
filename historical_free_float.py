"""Dated TDX report free-float shares, used only as a historical estimate."""
from datetime import datetime
from hashlib import md5
from io import BytesIO
import math
from pathlib import Path
import re
from struct import Struct
from time import monotonic
from zipfile import BadZipFile, ZipFile

import requests

import market_values as mv
from registration import secucode
from tdx_report_files import download_public_report


SOURCE = "通达信历史专业财报 FN266（按已公告报告期估算）"
ARCHIVE_HEADER = Struct("<hIHIII")
STOCK_INDEX = Struct("<6scI")
FIELD = Struct("<f")


def _report_catalog(day, deadline):
    raw = download_public_report("tdxfin/gpcw.txt", deadline, 256 * 1024)
    reports = []
    for line in raw.decode("ascii").splitlines():
        record = re.fullmatch(r"(gpcw([0-9]{8})\.zip),([0-9a-fA-F]{32}),([0-9]+)", line.strip())
        if record:
            filename, report_day, digest, size = record.groups()
            if report_day <= day.replace("-", "") and 0 < int(size) <= 64 * 1024 * 1024:
                reports.append((filename, digest.lower(), int(size)))
    return sorted(reports, reverse=True)[:2]


def _report_values(filename, raw, codes):
    """Yield only FN239, FN266 and FN314 from the dated public report records."""
    report_date = int(filename[4:12])
    member_name = filename[:-4] + ".dat"
    try:
        with ZipFile(BytesIO(raw)) as package:
            members = [member for member in package.infolist() if member.filename == member_name]
            if len(members) != 1 or members[0].file_size > 64 * 1024 * 1024:
                raise ValueError("通达信历史财报内容不符")
            data = package.read(members[0])
    except (BadZipFile, RuntimeError) as exc:
        raise ValueError("通达信历史财报文件无法读取") from exc
    if len(data) < ARCHIVE_HEADER.size:
        raise ValueError("通达信历史财报文件头不完整")
    _, recorded_date, count, _, record_size, _ = ARCHIVE_HEADER.unpack_from(data)
    index_end = ARCHIVE_HEADER.size + STOCK_INDEX.size * count
    if recorded_date != report_date or index_end > len(data) or record_size % FIELD.size:
        raise ValueError("通达信历史财报日期或记录布局不符")
    if record_size < 314 * FIELD.size:
        return
    for index in range(ARCHIVE_HEADER.size, index_end, STOCK_INDEX.size):
        raw_code, _, offset = STOCK_INDEX.unpack_from(data, index)
        code = raw_code.decode("ascii", errors="replace")
        if code not in codes or not index_end <= offset <= len(data) - record_size:
            continue
        ordinary, free, announced = (FIELD.unpack_from(data, offset + field * FIELD.size)[0]
                                     for field in (238, 265, 313))
        yield code, report_date, ordinary, free, announced


def fetch(archive_path, day, stocks):
    """Check contemporaneous share capital before applying an announced report."""
    quotes = {}
    for offset in range(0, len(stocks), 100):
        batch = stocks[offset:offset + 100]
        securities = ",".join('"' + secucode(row["code"]) + '"' for row in batch)
        response = requests.get(mv.VALUATION_URL, params={
            "reportName": "RPT_VALUEANALYSIS_DET", "source": "WEB", "client": "WEB", "pageSize": 500,
            "columns": "SECUCODE,TRADE_DATE,CLOSE_PRICE,FREE_SHARES_A",
            "filter": f"(SECUCODE in ({securities}))(TRADE_DATE='{day}')",
        }, headers=mv.HEADERS, timeout=(3, 8))
        response.raise_for_status()
        payload = response.json()
        result = payload.get("result") or {}
        rows = result.get("data") or []
        if not payload.get("success") or result.get("pages") != 1 or result.get("count") != len(rows):
            raise ValueError("历史股本对应的行情未完整返回")
        expected = {secucode(row["code"]) for row in batch}
        for row in rows:
            if row["SECUCODE"] not in expected or row["TRADE_DATE"][:10] != day:
                raise ValueError("历史股本对应的行情代码或日期不符")
            quotes[row["SECUCODE"][:6]] = row

    folder = Path(archive_path).resolve().parent / "free_float_financial"
    folder.mkdir(exist_ok=True)
    deadline = monotonic() + 30
    remaining = {row["code"]: row for row in stocks}
    shares, unavailable = {}, {}
    # The latest quarter may still be unpublished. Check its predecessor only.
    for filename, digest, size in _report_catalog(day, deadline):
        file = folder / filename
        raw = file.read_bytes() if file.is_file() and file.stat().st_size == size else b""
        if md5(raw).hexdigest() != digest:
            raw = download_public_report("tdxfin/" + filename, deadline, size)
            if len(raw) != size or md5(raw).hexdigest() != digest:
                raise ValueError("通达信历史财报大小或校验值不符")
            file.write_bytes(raw)
        for code, report, ordinary, free, announced in _report_values(filename, raw, remaining):
            if not mv.positive_number(announced):
                continue
            try:
                announced_day = datetime.strptime(f"20{int(announced):06}", "%Y%m%d").date().isoformat()
                report_day = datetime.strptime(str(report), "%Y%m%d").date().isoformat()
            except ValueError:
                continue
            if not report_day <= announced_day <= day:
                continue
            stock = remaining.pop(code)
            quote = quotes.get(code)
            if not quote or quote["CLOSE_PRICE"] != stock["close"] or not mv.positive_number(quote["FREE_SHARES_A"]):
                unavailable[code] = "所选日行情缺失或收盘价不符"
            elif not mv.positive_number(free) or not mv.positive_number(ordinary) or free > ordinary:
                unavailable[code] = "报告期自由流通股本缺失"
            # Report fields use float32, allowing only its representation error.
            elif not math.isclose(ordinary, quote["FREE_SHARES_A"], rel_tol=2e-7, abs_tol=1):
                unavailable[code] = "报告期后流通股本已变化"
            else:
                shares[code] = {"shares_10k": free / 10000, "date": report_day,
                                "announced_date": announced_day, "basis": "report", "source": SOURCE}
        if not remaining:
            break
    unavailable.update({code: "缺少当时已公告的自由流通股本" for code in remaining})
    return shares, unavailable

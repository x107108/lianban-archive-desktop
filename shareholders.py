"""Latest disclosed holders and control relationships."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta
import gzip
import json
import math
import re
from pathlib import Path
import ssl
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import database as db
import control_owners
from industry import Refresher as MetadataRefresher
import live_pool
from registration import secucode
from shareholder_types import classify_holder

SOURCE = "东方财富 · 十大股东及十大流通股东"
URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
REPORTS = {"total": "RPT_DMSK_HOLDERS", "float": "RPT_F10_EH_FREEHOLDERS"}
SCOPE_NOTE = "按本地已收录股票最新披露的股东、控股股东、实际控制人及有来源依据的上层股东全名匹配，不代表实时持仓或历史当日持仓；上层股东不等于直接持股，同属一个国资主体不表示一致行动或法律上的关联关系。同名个人不保证为同一人，结算及代持账户不代表同一最终投资者。"
BATCH_SIZE = 100
RELATIONS_SQL = """WITH relations AS (
    SELECT code,scope AS kind,holder_key,holder_name,holder_id,holder_type,
           report_date,holding_ratio,holding_shares,'' AS via_name,'' AS source_url
    FROM stock_shareholders
    UNION ALL
    SELECT code,kind,holder_key,holder_name,holder_id,holder_type,
           NULL AS report_date,NULL AS holding_ratio,NULL AS holding_shares,via_name,source_url
    FROM stock_control_owners
) """
RELATION_ORDER = """ ORDER BY CASE kind WHEN 'total' THEN 0 WHEN 'float' THEN 1 WHEN 'controller' THEN 2
                              WHEN 'actual_controller' THEN 3 ELSE 4 END"""
# Explicitly documented paths to a direct holder. The stocks themselves must
# still be in that holder's latest snapshot. Never infer a path from a shared
# controller, a similar name, or a province.
INVESTMENT_PATHS = {
    control_owners.PARENT_OWNER_NAME: (control_owners.PARENT_OWNER_VIA, control_owners.PARENT_OWNER_URL),
    # 黑龙江省国资委 → 黑龙江省新产业投资集团有限公司 → 黑龙江省创业投资有限公司
    # https://www.hlj.gov.cn/hljapp/c116061/202505/c00_31837050.shtml
    "黑龙江省人民政府国有资产监督管理委员会": (
        "黑龙江省创业投资有限公司",
        "https://disc.static.szse.cn/disc/disk03/finalpage/2024-11-13/2eb82742-4cc7-4174-9fb3-2f40e0d9cb1a.PDF#page=6"),
}
OWNER_STOCKS_SQL = RELATIONS_SQL + """
    SELECT p.*,s.name FROM relations p JOIN stocks s ON s.code=p.code
    WHERE p.code<>:code AND (
        p.holder_id=:holder_id
        OR (p.holder_key=:holder_key AND (:holder_id IS NULL OR p.holder_id IS NULL))
        OR (p.holder_key=:via AND p.kind IN ('total','float'))
    )
"""


def normalize_rows(payload, requested, today, scope="total"):
    if (isinstance(payload, dict) and payload.get("success") is False
            and payload.get("code") == 9201 and payload.get("message") == "返回数据为空"):
        return [], 0, 0
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or payload.get("success") is not True or not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise ValueError("股东来源返回格式异常")
    pages, count = result.get("pages"), result.get("count")
    if type(pages) is not int or type(count) is not int or pages < 1 or count < 1 or not result["data"]:
        raise ValueError("股东来源分页信息异常")
    records = []
    for row in result["data"]:
        code = row.get("SECURITY_CODE")
        if code not in requested or row.get("SECUCODE") != secucode(code):
            raise ValueError("股东来源证券代码不匹配")
        report_date = date.fromisoformat(str(row.get("END_DATE", ""))[:10]).isoformat()
        notice = row.get("NOTICE_DATE")
        if report_date > today or (notice and date.fromisoformat(str(notice)[:10]).isoformat() > today):
            raise ValueError("股东来源包含尚未披露的未来资料")
        name = row.get("HOLDER_NAME")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("股东名称无效")
        name = name.strip()
        key = " ".join(unicodedata.normalize("NFKC", name).split()).casefold()
        ratio_field = "HOLD_RATIO" if scope == "total" else "FREE_HOLDNUM_RATIO"
        if ratio_field not in row:
            raise ValueError("股东来源持股比例字段缺失")
        ratio = row[ratio_field]
        if ratio is not None:
            if isinstance(ratio, bool):
                raise ValueError("股东持股比例无效")
            ratio = float(ratio)
            if not math.isfinite(ratio) or not 0 <= ratio <= 100:
                raise ValueError("股东持股比例无效")
        shares = row.get("HOLD_NUM")
        if shares is not None:
            if isinstance(shares, bool):
                raise ValueError("股东持股数无效")
            shares = float(shares)
            if not shares.is_integer() or not 0 <= shares < 2**53:
                raise ValueError("股东持股数无效")
            shares = int(shares)
        records.append({"code": code, "holder_name": name, "holder_key": key,
                        "holder_id": control_owners.institution_id(row.get("HOLDER_CODE")),
                        "holder_type": row.get("HOLDER_NEWTYPE") or "未分类", "report_date": report_date,
                        "holding_ratio": ratio, "holding_shares": shares})
    return records, pages, count


def fetch_batch(codes, scope, raw_dir):
    import truststore

    quoted = ",".join(f'"{secucode(code)}"' for code in codes)
    today = datetime.now(db.TZ).date().isoformat()
    eligible = f"(END_DATE<='{today}')"
    fields = "SECUCODE,SECURITY_CODE,END_DATE,HOLDER_NAME,HOLDER_CODE,HOLDER_NEWTYPE,NOTICE_DATE,HOLD_NUM"
    fields += ",HOLD_RATIO" if scope == "total" else ",FREE_HOLDNUM_RATIO"
    params = {"reportName": REPORTS[scope], "columns": fields,
              "filter": f'(SECUCODE in ({quoted}))(IS_MAX_REPORTDATE="1")' + eligible,
              "pageSize": 1000, "sortColumns": "SECUCODE,END_DATE,HOLDER_NAME", "sortTypes": "1,-1,1",
              "source": "HSF10", "client": "PC"}
    page, pages, count, records, payloads = 1, 1, None, [], []
    while page <= pages:
        params["pageNumber"] = page
        request = Request(URL + "?" + urlencode(params), headers={"User-Agent": "Mozilla/5.0", "Referer": "https://emweb.securities.eastmoney.com/"})
        time.sleep(0.3)
        with urlopen(request, timeout=20, context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as response:
            payload = json.load(response)
        rows, total_pages, total_count = normalize_rows(payload, set(codes), today, scope)
        if count is not None and (total_pages != pages or total_count != count):
            raise ValueError("股东来源分页发生变化，稍后重试")
        pages, count = total_pages, total_count
        records.extend(rows)
        payloads.append(payload)
        page += 1
    if len(records) != count:
        raise ValueError("股东来源分页未完整返回")
    # A real source case (300327, 2026-10-29) marks a future allotment as
    # latest. Recover the most recent eligible snapshot for missing codes.
    for code in sorted(set(codes) - {r["code"] for r in records}):
        params.update(filter=f'(SECUCODE="{secucode(code)}")' + eligible,
                      pageNumber=1, pageSize=100, sortColumns="END_DATE,HOLDER_NAME", sortTypes="-1,1")
        request = Request(URL + "?" + urlencode(params), headers={"User-Agent": "Mozilla/5.0", "Referer": "https://emweb.securities.eastmoney.com/"})
        time.sleep(0.3)
        with urlopen(request, timeout=20, context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as response:
            payload = json.load(response)
        rows, _, total = normalize_rows(payload, {code}, today, scope)
        if rows and total > len(rows) and rows[-1]["report_date"] == rows[0]["report_date"]:
            raise ValueError("最新股东快照未完整返回")
        if rows:
            records.extend(r for r in rows if r["report_date"] == rows[0]["report_date"])
        payloads.append(payload)
    raw_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(db.TZ).strftime("%Y%m%dT%H%M%S%f")
    with gzip.open(raw_dir / f"{scope}_{codes[0]}_{stamp}.json.gz", "wt", encoding="utf-8") as output:
        json.dump(payloads, output, ensure_ascii=False)
    return records


def save_batch(conn, codes, records_by_scope, *, keep_unavailable=False):
    fetched_at = db.now_iso()
    latest_by_scope = {}
    for scope, records in records_by_scope.items():
        latest = latest_by_scope[scope] = {}
        for row in records:
            latest[row["code"]] = max(latest.get(row["code"], ""), row["report_date"])
    # Both scopes of a batch are fetched before replacing any cached profiles.
    with conn:
        placeholders = ",".join("?" for _ in codes)
        unavailable = {old["code"] for old in conn.execute(
            f"SELECT code,scope,report_date FROM shareholder_profiles WHERE code IN ({placeholders}) AND report_date IS NOT NULL", codes)
            if old["scope"] in latest_by_scope and latest_by_scope[old["scope"]].get(old["code"], "") < old["report_date"]}
        if unavailable and not keep_unavailable:
            raise ValueError(f"{min(unavailable)} 股东资料缺失或倒退，保留缓存")
        eligible = set(codes) - unavailable
        # Daily checks usually return the same quarterly disclosures. Compare
        # before taking the archive's write lock, including same-date corrections.
        columns = "code,scope,holder_key,holder_name,holder_type,report_date,holding_ratio,holding_shares,holder_id"
        previous = {row[:3]: row[3:] for row in conn.execute(
            f"SELECT {columns} FROM stock_shareholders WHERE code IN ({placeholders})", codes)
            if row[0] in eligible and row[1] in records_by_scope}
        current = {}
        for scope, records in records_by_scope.items():
            latest = latest_by_scope[scope]
            for r in records:
                if r["code"] in eligible and r["report_date"] == latest[r["code"]]:
                    current.setdefault((r["code"], scope, r["holder_key"]),
                                       (r["holder_name"], r["holder_type"], r["report_date"],
                                        r.get("holding_ratio"), r.get("holding_shares"), r.get("holder_id")))
        changed = [key + values for key, values in current.items() if previous.get(key) != values]
        removed = previous.keys() - current.keys()
        conn.executemany("INSERT INTO shareholder_profiles(code,scope,report_date,source,fetched_at,ratio_checked,shares_checked) VALUES (?,?,?,?,?,1,1) ON CONFLICT(code,scope) DO UPDATE SET "
                         "report_date=excluded.report_date,source=excluded.source,fetched_at=excluded.fetched_at,ratio_checked=1,shares_checked=1",
                         [(code, scope, latest.get(code), SOURCE, fetched_at)
                          for scope, latest in latest_by_scope.items() for code in eligible])
        conn.executemany("DELETE FROM stock_shareholders WHERE code=? AND scope=? AND holder_key=?", removed)
        conn.executemany(f"INSERT OR REPLACE INTO stock_shareholders({columns}) VALUES (?,?,?,?,?,?,?,?,?)", changed)
    return unavailable


def refresh(path=db.DEFAULT_DB):
    cutoff = (datetime.now(db.TZ) - timedelta(hours=24)).isoformat(timespec="seconds")
    with closing(db.connect(path)) as conn:
        codes = [r[0] for r in conn.execute("SELECT s.code FROM stocks s LEFT JOIN shareholder_profiles p ON p.code=s.code "
                "GROUP BY s.code HAVING COUNT(p.scope)<2 OR MIN(p.fetched_at)<? OR MIN(p.ratio_checked)=0 "
                "OR MIN(p.shares_checked)=0 ORDER BY s.code", (cutoff,))]
        requested = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
        db.set_settings(conn, shareholder_status="updating", shareholder_completed=0, shareholder_pending=len(codes))
    unavailable = set()
    for offset in range(0, len(codes), BATCH_SIZE):
        batch = codes[offset:offset + BATCH_SIZE]
        records = {scope: fetch_batch(batch, scope, Path(path).resolve().parent / "shareholders") for scope in REPORTS}
        with closing(db.connect(path)) as conn:
            unavailable.update(save_batch(conn, batch, records, keep_unavailable=True))
            db.set_settings(conn, shareholder_completed=offset + len(batch) - len(unavailable), shareholder_pending=len(codes))
        if offset + BATCH_SIZE < len(codes):
            time.sleep(0.3)
    if unavailable:
        raise ValueError(f"{len(unavailable)} 只股票股东资料缺失或倒退，已保留缓存")
    with closing(db.connect(path)) as conn:
        db.set_settings(conn, shareholder_fetched_at=db.now_iso(), shareholder_status="current",
                        shareholder_error=None, shareholder_requested=requested)
    return len(codes)


class Refresher(MetadataRefresher):
    def __init__(self, path):
        super().__init__(path, prefix="shareholder", refresh_callback=refresh)


def top10_float_holdings(conn, codes, day):
    """Sum complete local float-holder snapshots for the selected trade day."""
    codes = list(dict.fromkeys(codes))
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    grouped = {}
    for code, report_date, ratio in conn.execute(f"""
        SELECT p.code, p.report_date, h.holding_ratio
        FROM shareholder_profiles p JOIN stock_shareholders h
            ON h.code=p.code AND h.scope=p.scope AND h.report_date=p.report_date
        WHERE p.scope='float' AND p.ratio_checked AND p.report_date<>'' AND p.report_date<=?
            AND p.code IN ({placeholders})
        """, (day, *codes)):
        grouped.setdefault((code, report_date), []).append(ratio)
    result = {}
    for (code, report_date), ratios in grouped.items():
        if len(ratios) == 10 and None not in ratios:
            ratio = math.fsum(ratios)
            if 0 <= ratio <= 100:
                result[code] = {"top10_float_holder_ratio": ratio, "top10_float_holder_report_date": report_date}
    return result


def limit_ups_on_date(conn, day=None, *, include_live=True, now=None):
    current = (now or datetime.now(db.TZ)).astimezone(db.TZ)
    day = day or current.date().isoformat()
    confirmed = conn.execute("SELECT fetched_at FROM days WHERE date=? AND status='ok'", (day,)).fetchone()
    pool = live_pool.snapshot(conn, day) if include_live and not confirmed else None
    if confirmed:
        limit_codes = {r[0] for r in conn.execute("SELECT code FROM events WHERE date=?", (day,))}
    else:
        limit_codes = {r["code"] for r in pool["records"]} if pool else set()
    return current, day, confirmed, pool, limit_codes


def date_alerts(conn, day=None, *, include_live=True, now=None):
    _, day, _, _, codes = limit_ups_on_date(conn, day, include_live=include_live, now=now)
    holders, alerts = {}, {}
    if len(codes) > 1:
        placeholders = ",".join("?" for _ in codes)
        for row in conn.execute(RELATIONS_SQL + f"SELECT code,kind,holder_key,holder_type FROM relations WHERE code IN ({placeholders})"
                                + RELATION_ORDER, sorted(codes)):
            # Use the same type precedence as the popup, including conflicts
            # between top-ten total and float holder classifications.
            stocks = holders.setdefault(row["holder_key"], {})
            if row["code"] not in stocks or row["kind"] not in REPORTS:
                stocks[row["code"]] = classify_holder(row["holder_key"], row["holder_type"])
        for stocks in holders.values():
            if len(stocks) < 2:
                continue
            for code in stocks:
                for peer, holder_type in stocks.items():
                    if peer != code:
                        alerts.setdefault(code, set()).add(holder_type)
    # Return all qualifying categories once; each browser applies its own blocks.
    return {"date": day,
            "rows": [{"code": code, "types": sorted(types)} for code, types in sorted(alerts.items())]}


def _has_other_stocks(conn, code, key, holder_id):
    via, _ = INVESTMENT_PATHS.get(key, (None, None))
    return conn.execute(OWNER_STOCKS_SQL + " LIMIT 1", {
        "code": code, "holder_key": key, "holder_id": holder_id, "via": via,
    }).fetchone() is not None


def stock_control_view(conn, code, settings):
    owners = [dict(row) for row in conn.execute(
        "SELECT kind,holder_key,holder_id,holder_name AS name,holder_type AS type,via_name,source_url,fetched_at "
        "FROM stock_control_owners WHERE code=? ORDER BY CASE kind WHEN 'controller' THEN 0 "
        "WHEN 'actual_controller' THEN 1 ELSE 2 END", (code,))]
    for owner in owners:
        owner["has_other_stocks"] = _has_other_stocks(conn, code, owner.pop("holder_key"), owner.pop("holder_id"))
    checked = conn.execute("SELECT 1 FROM stock_control_profiles WHERE code=?", (code,)).fetchone() is not None
    return {"control_owners": owners, "control_status": settings.get("control_owner_status", "empty"),
            "control_checked": checked}


def owner_stock_view(conn, code, name, scope=""):
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    if scope:
        if scope not in REPORTS:
            raise ValueError("股东名单类别无效")
        owner = conn.execute("""
            SELECT holder_key,holder_name,holder_id FROM stock_shareholders
            WHERE code=? AND scope=? AND holder_name=?
            """, (code, scope, name)).fetchone()
    else:
        owner = conn.execute("""
            SELECT holder_key,holder_name,holder_id FROM stock_control_owners
            WHERE code=? AND holder_name=? AND kind IN ('controller','actual_controller','parent_owner')
            LIMIT 1
            """, (code, name)).fetchone()
    if owner is None:
        raise ValueError("未找到该股票对应的股东或实际控制人")
    via, source = INVESTMENT_PATHS.get(owner["holder_key"], (None, None))
    stocks = {}
    for row in conn.execute(OWNER_STOCKS_SQL + """
        ORDER BY CASE p.kind WHEN 'total' THEN 0 WHEN 'float' THEN 1 WHEN 'controller' THEN 2
                      WHEN 'actual_controller' THEN 3 ELSE 4 END
        """, {"code": code, "holder_key": owner["holder_key"], "holder_id": owner["holder_id"], "via": via}):
        stock = stocks.setdefault(row["code"], {"code": row["code"], "name": row["name"], "reports": [], "relations": []})
        if row["holder_key"] not in (via, owner["holder_key"]):
            aliases = stock.setdefault("aliases", [])
            if row["holder_name"] not in aliases:
                aliases.append(row["holder_name"])
        if row["kind"] in REPORTS:
            reports = stock["reports"]
            if row["holder_key"] == via:
                reports = stock.setdefault("indirect", {"via_name": via, "source_url": source, "reports": []})["reports"]
            reports.append({"scope": row["kind"], "report_date": row["report_date"],
                            "holding_shares": row["holding_shares"], "holding_ratio": row["holding_ratio"]})
        else:
            stock["relations"].append({"kind": row["kind"], "via_name": row["via_name"], "source_url": row["source_url"]})

    def holding_order(stock):
        # Never rank an intermediary's ratio as the selected owner's own stake.
        if stock["reports"]:
            group, reports = 0, stock["reports"]
        elif "indirect" in stock:
            group, reports = 1, stock["indirect"]["reports"]
        else:
            return 2, 0, stock["code"]
        ratio = next((r["holding_ratio"] for r in reports if r["holding_ratio"] is not None), -1)
        return group, -ratio, stock["code"]

    rows = sorted(stocks.values(), key=holding_order)
    return {"name": owner["holder_name"], "rows": rows,
            "scope_note": "按本地最新披露的十大股东、十大流通股东和控制关系查询，含有公开依据的间接参股。"}


def _relation_rows(conn, sql, params):
    # A sqlite3 cursor releases the GIL on each row. Batch the detail rows so
    # a busy quote collector cannot delay each individual holding on hover.
    rows = conn.execute(RELATIONS_SQL + """
        SELECT json_group_array(json_object(
            'code',code,'name',name,'kind',kind,'holder_key',holder_key,'holder_name',holder_name,
            'holder_id',holder_id,'holder_type',holder_type,'report_date',report_date,
            'holding_ratio',holding_ratio,'holding_shares',holding_shares,'via_name',via_name,'source_url',source_url
        )) FROM (""" + sql + ")", params).fetchone()[0]
    return json.loads(rows)


# A stock hover only changes the comparison, not the archive-wide coverage.
_last_coverage = (None, None)


def stock_view(conn, code, *, day=None, include_live=True, now=None, limit=None, blocked=()):
    global _last_coverage
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    current, day, confirmed, pool, limit_codes = limit_ups_on_date(conn, day, include_live=include_live, now=now)
    stock = conn.execute("SELECT name FROM stocks WHERE code=?", (code,)).fetchone()
    profiles = [dict(r) for r in conn.execute("SELECT scope,report_date,fetched_at FROM shareholder_profiles WHERE code=? ORDER BY scope DESC", (code,))]
    own = {}
    own_holders = {scope: [] for scope in REPORTS}
    other_stocks = {}
    for row in _relation_rows(conn, "SELECT *,NULL AS name FROM relations WHERE code=? ORDER BY kind,holder_name", (code,)):
        relation = {"kind": row["kind"], "name": row["holder_name"], "via_name": row["via_name"], "source_url": row["source_url"]}
        if row["kind"] in REPORTS:
            identity = row["holder_key"], row["holder_id"]
            if identity not in other_stocks:
                other_stocks[identity] = _has_other_stocks(conn, code, *identity)
            holding = {"holding_ratio": row["holding_ratio"], "holding_shares": row["holding_shares"]}
            relation.update(date=row["report_date"], **holding)
            own_holders[row["kind"]].append({"name": row["holder_name"], "type": classify_holder(row["holder_key"], row["holder_type"]),
                                            "has_other_stocks": other_stocks[identity],
                                            "report_date": row["report_date"], **holding})
        own.setdefault(row["holder_key"], []).append(relation)
    for holders in own_holders.values():
        holders.sort(key=lambda holder: (holder["holding_ratio"] is None, -(holder["holding_ratio"] or 0), holder["name"]))
    settings = {key: json.loads(value) for key, value in conn.execute(
        "SELECT key,value FROM settings WHERE key IN ('shareholder_status','control_owner_status')")}
    peers = {}
    placeholders = ",".join("?" for _ in own)
    source = (" FROM relations p JOIN stocks s ON s.code=p.code "
              f"WHERE p.code<>? AND p.holder_key IN ({placeholders})")
    params = (code, *own)
    if limit is not None:
        # Large custodians recur across thousands of stocks. Group identical inputs
        # in SQLite so concurrent quote updates don't contend with a Python callback
        # for every holding. Apply the same precedence as the full comparison.
        types = {}
        grouped = (RELATIONS_SQL + """
            SELECT json_group_array(json_array(kind,holder_key,holder_type,json(codes))) FROM (
                SELECT p.kind,p.holder_key,p.holder_type,json_group_array(p.code) AS codes"""
            + source + " GROUP BY p.kind,p.holder_key,p.holder_type" + RELATION_ORDER + ")")
        for kind, key, raw_type, codes in json.loads(conn.execute(grouped, params).fetchone()[0]):
            category = classify_holder(key, raw_type)
            for peer in codes:
                holders = types.setdefault(peer, {})
                if key not in holders or kind not in REPORTS:
                    holders[key] = category
        counts = {peer: sum(t not in blocked for t in holders.values()) for peer, holders in types.items()}
        ranked = sorted((peer for peer, count in counts.items() if count),
                        key=lambda peer: (not (code in limit_codes and peer in limit_codes), -counts[peer], peer))
        page = ranked[:limit]
        source += " AND p.code IN (" + ",".join("?" for _ in page) + ")"
        params += tuple(page)
    sql = "SELECT p.*,s.name" + source + RELATION_ORDER
    matches = _relation_rows(conn, sql, params) if limit is not None else conn.execute(RELATIONS_SQL + sql, params)
    for row in matches:
        category = (types[row["code"]][row["holder_key"]] if limit is not None
                    else classify_holder(row["holder_key"], row["holder_type"]))
        if limit is not None and category in blocked:
            continue
        peer = peers.setdefault(row["code"], {"code": row["code"], "name": row["name"], "holders": {},
                    "same_day_limit_up": code in limit_codes and row["code"] in limit_codes})
        holder = peer["holders"].setdefault(row["holder_key"], {"name": row["holder_name"], "type": category,
                           "reports": [], "relations": [], "own_relations": own[row["holder_key"]]})
        if row["kind"] in REPORTS:
            holder["reports"].append({"scope": row["kind"], "date": row["report_date"],
                                      "holding_shares": row["holding_shares"], "holding_ratio": row["holding_ratio"]})
        else:
            holder["type"] = category
            holder["relations"].append({"kind": row["kind"], "via_name": row["via_name"], "source_url": row["source_url"]})
    rows = []
    for peer in peers.values():
        peer["holders"] = sorted(peer["holders"].values(), key=lambda h: h["name"])
        peer["shared_count"] = len(peer["holders"])
        rows.append(peer)
    rows.sort(key=lambda p: (not p["same_day_limit_up"], -p["shared_count"], p["code"]))
    token = None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='query_revisions'").fetchone():
        token = conn.execute("SELECT token FROM query_revisions WHERE day=''").fetchone()[0]
    previous, totals = _last_coverage
    if not token or token != previous:
        totals = tuple(conn.execute("""
            SELECT (SELECT COUNT(DISTINCT code) FROM stock_shareholders),
                   (SELECT COUNT(DISTINCT code) FROM stock_control_owners),
                   (SELECT COUNT(*) FROM stocks)""").fetchone())
        if token:
            _last_coverage = (token, totals)
    coverage, control_coverage, requested = totals
    return {"code": code, "name": stock["name"] if stock else code, "profiles": profiles,
            "own_holders": own_holders, "rows": rows, "total": len(rows) if limit is None else len(types),
            **({"filtered_total": len(ranked)} if limit is not None else {}), **stock_control_view(conn, code, settings),
            "control_coverage": control_coverage, "coverage": coverage, "requested": requested,
            "status": settings.get("shareholder_status", "empty"), "source": SOURCE, "scope_note": SCOPE_NOTE,
            "date": day, "date_status": "confirmed" if confirmed else "provisional" if pool else "unavailable",
            "date_fetched_at": confirmed[0] if confirmed else pool["fetched_at"] if pool else None,
            "date_stale": bool(pool and current - datetime.fromisoformat(pool["fetched_at"]) > timedelta(minutes=3))}


if __name__ == "__main__":
    print(f"Updated {refresh()} shareholder profiles.")

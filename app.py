"""Run: python app.py. No third-party package or token is required for the UI."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path, PureWindowsPath
from threading import Condition, Thread
from time import monotonic
from urllib.parse import parse_qs, quote, urlencode, urlparse
from zipfile import ZIP_DEFLATED, ZipFile

import database as db
import exchange_calendar
import app_version
import industry
import concept_tags
import convertible_bonds
import registration
import shareholders
import market_values
import closing_speed
import control_owners
import subsidiaries
import live_update
import live_pool
import intraday_backfill
import leader_refresh
import suspension
import intraday
import seven_boards
import seven_revisions
import seal_monitor
import tag_management
from query_cache import QueryCache, file_signature, install_revisions, install_summary_revisions, source_revision

WEB = Path(__file__).resolve().parent / "web"
FONT_ASSETS = {"/fonts/NotoSansSC-Common.woff2", "/fonts/NotoSansSC-VF.woff2", "/fonts/OFL.txt", "/fonts/SOURCE.md"}
IMAGE_ASSETS = {"/images/title-companions.jpg"}
EBK_EXPORT_ROUTE = "/api/export/industry-ebk"
EBK_EXPORT_LIMIT = 4 * 1024 * 1024
STOCK_STRONG_LINKS_ROUTE = "/api/stock-strong-links"


def valid_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    date.fromisoformat(value)
    return value


def query_etag(db_path, request_path):
    """Validate browser-cached queries against the local archive, including WAL writes."""
    route = urlparse(request_path).path
    minute_routes = ("/api/intraday", "/api/intraday/stock", "/api/intraday/timeline", "/api/intraday/comparison",
                     "/api/date/limit-broken", "/api/date/limit-down")
    archive_routes = ("/api/stock", "/api/comparison", "/api/date", "/api/blacklist", "/api/tags",
                      "/api/tag-stocks", "/api/stock-tags", "/api/stock-note", "/api/stock-shareholders",
                      "/api/shareholder-alerts", "/api/seven-boards", "/api/announcement", "/api/site-links",
                      "/api/stock-control-owners", "/api/stock-owner-stocks",
                      "/api/stocks", "/api/date/sector", "/api/model-validation")
    if route not in archive_routes + minute_routes or str(db_path) == ":memory:":
        return None
    if route == "/api/seven-boards":
        request_path = seven_query_key(urlparse(request_path).query)
        if (revision := seven_boards.source_revision(db_path)) is not None:
            token = repr((str(Path(db_path).resolve()), app_version.VERSION, request_path, revision)).encode()
            return 'W/"' + hashlib.sha256(token).hexdigest() + '"'
    today = db.now_iso()[:10]
    args = parse_qs(urlparse(request_path).query)
    day = args.get("date", [""])[0]
    if route == "/api/model-validation":
        day = today
    if route in minute_routes and (not day or day >= today or "refresh" in args):
        return None
    if route == "/api/date/limit-down":
        valid_day(day)
    if route in ("/api/date", "/api/date/sector", "/api/stock-shareholders", "/api/shareholder-alerts"):
        day = day or today
    return data_etag(db_path, request_path, today, day=day,
                     minute=route in minute_routes + ("/api/date", "/api/seven-boards", "/api/model-validation"),
                     seal=route == "/api/date", down=route == "/api/date/limit-down")


def data_etag(db_path, key, today, *, day="", minute=False, seal=False, down=False, tracked=True):
    archive = Path(db_path).resolve()
    paths = [archive]
    if minute:
        paths.append(intraday.store_path(archive))  # Minute charts, catalogue, seal times and 777 evidence.
    signature = []
    for path in paths:
        revision = source_revision(path, day) if tracked else None
        if revision:
            signature.append(revision)
        else:
            wal = file_signature(Path(str(path) + "-wal"))
            signature.extend((file_signature(path), wal if wal and wal[1] else None))
    if signature[0] is None:
        return None
    if minute:
        signature.append(file_signature(archive.parent / "first_seal_reviews.json"))
    if seal:
        path = seal_monitor.result_path(archive)
        revision = source_revision(path, day)
        if revision:
            signature.append(revision)
        else:
            wal = file_signature(Path(str(path) + "-wal"))
            signature.extend((file_signature(path), wal if wal and wal[1] else None))
    if down:
        signature.append(file_signature(archive.parent / "raw" / "limit_down" / f"{day}.json"))
    token = repr((str(archive), app_version.VERSION, today, key, signature)).encode("utf-8")
    return 'W/"' + hashlib.sha256(token).hexdigest() + '"'


def seven_query_key(query):
    args = parse_qs(query)
    filters = {
        name: "0" if args.get(name, ["1"])[0] == "0" else "1" for name in ("exclude_st", "exclude_gem", "exclude_bse")
    }
    if args.get("summary", [""])[0] == "1":
        filters["summary"] = "1"
    return "/api/seven-boards?" + urlencode(filters)


def encode_json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


def valid_ebk_name(name):
    return (isinstance(name, str) and re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]{1,255}', name)
            and not name.endswith((".", " ")) and not PureWindowsPath(name).is_reserved())


def validate_ebk_files(files):
    if not isinstance(files, list) or not files:
        raise ValueError("请选择要导出的板块。")
    names = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError("板块文件格式无效。")
        name, content = entry.get("name"), entry.get("content")
        if not valid_ebk_name(name) or not name.lower().endswith(".ebk") or name.casefold() in names:
            raise ValueError("板块文件名无效或重复。")
        if not isinstance(content, str) or not re.fullmatch(r"(?:[012][0-9]{6}\r\n)+", content):
            raise ValueError("板块文件需要包含通达信证券代码。")
        names.add(name.casefold())
    return files


def industry_ebk_archive(data):
    folder = data.get("folder")
    if not valid_ebk_name(folder):
        raise ValueError("导出文件夹名称无效。")
    files = validate_ebk_files(data.get("files"))
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for entry in files:
            archive.writestr(f"{folder}/{entry['name']}", entry["content"].encode("ascii"))
    return buffer.getvalue()


def industry_ebk_response(stream, content_type, content_length, *, local_server=None):
    """Return (status, media type, extra headers, body) for both HTTP front ends."""
    def error(status, message):
        return status, "application/json; charset=utf-8", [], encode_json({"error": message})

    if content_type.split(";", 1)[0].strip() != "application/json":
        return error(415, "请使用 JSON 提交板块导出内容。")
    try:
        length = int(content_length or 0)
        if not 0 < length <= EBK_EXPORT_LIMIT:
            return error(413, "板块导出内容大小无效。")
        data = json.loads(stream.read(length))
        if not isinstance(data, dict):
            raise ValueError("板块导出内容格式无效。")
        if local_server is not None:
            from industry_ebk_files import save_export
            clear = data.get("clear_history")
            if not isinstance(clear, bool):
                raise ValueError("请选择是否清空历史导出。")
            result = save_export(local_server.ebk_directory, valid_day(data.get("date")),
                                 validate_ebk_files(data.get("files")), clear,
                                 state_dir=local_server.ebk_config.parent / ".lianban-ebk-history")
            return 200, "application/json; charset=utf-8", [], encode_json(result)
        raw = industry_ebk_archive(data)
    except ValueError as exc:
        return error(400, str(exc))
    except sqlite3.Error:
        return error(500, "无法读写导出记录，请检查本地数据目录权限后重试。")
    except (OSError, RuntimeError) as exc:
        return error(500, f"无法写入导出文件，请检查文件夹权限或文件占用情况。{exc}")
    filename = quote(data["folder"] + ".zip", safe="")
    return 200, "application/zip", [("Content-Disposition", f"attachment; filename*=UTF-8''{filename}")], raw


def cached_archive_result(server, key, compute, *, sector_only=False, day="", summary_conn=None):
    cache = getattr(server, "query_cache", None)
    if cache is None:
        return compute()
    today = db.now_iso()[:10]
    has_summary = summary_conn is not None and summary_conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='summary_revisions'").fetchone()

    def current_revision():
        if has_summary:
            token = summary_conn.execute("SELECT hex(token) FROM summary_revisions WHERE name=?", (key,)).fetchone()[0]
            return f"{app_version.VERSION}/{today}/{token}"
        return data_etag(server.db_path, key, today, day=day, tracked=key != "archive-meta")

    revision = current_revision()
    if not revision:
        return compute()

    def load():
        if (body := cache.get(key, revision)) is not None:
            return json.loads(body)
        result = compute()
        if sector_only and result["data_status"] not in ("ok", "provisional"):
            return result
        if current_revision() == revision:
            cache.put(key, revision, encode_json(result))
        return result

    if sector_only or summary_conn is not None:
        return cache.share_inflight(key, revision, load)
    return load()


def request_connection(server):
    return getattr(server, "connect_archive", db.connect)(server.db_path)


def read_api(server, path):
    """Shared query routes for the local demo and the public WSGI service."""
    parsed = urlparse(path)
    args = parse_qs(parsed.query)
    arg = lambda name, default="": args.get(name, [default])[0]
    editable = not getattr(server, "read_only", False)
    if editable and parsed.path in ("/api/abnormal", "/api/abnormal/metrics", "/api/abnormal/suspensions"):
        day = valid_day(arg("date")) if arg("date") else None
        if day and day > db.now_iso()[:10]:
            raise ValueError("请选择今天或之前的交易日")
        if parsed.path == "/api/abnormal/suspensions":
            if not day:
                raise ValueError("请选择交易日")
            with closing(request_connection(server)) as conn:
                if not (conn.execute("SELECT 1 FROM days WHERE date=? AND status='ok'", (day,)).fetchone()
                        or day in db.get_settings(conn).get("calendar_dates", ()) or day in live_pool.metadata(conn)["dates"]):
                    raise ValueError("请选择档案中已知的交易日")
                refresher = getattr(server, "suspension_refresher", None)
                if refresher:
                    refresher.maybe_refresh(day)
                return suspension.view(conn, day)
        import abnormal
        refresh = arg("refresh") == "1"
        if parsed.path == "/api/abnormal":
            return abnormal.overview(server.db_path, day, refresh=refresh)
        codes = list(dict.fromkeys(arg("codes").split(",")))
        if not day or not 1 <= len(codes) <= 12 or any(not re.fullmatch(r"[0-9]{6}", code) for code in codes):
            raise ValueError("请选择交易日并输入 1 至 12 个六位证券代码")
        return abnormal.measure(day, codes, refresh=refresh)
    if parsed.path == STOCK_STRONG_LINKS_ROUTE:
        if not editable or not isinstance(server, LocalServer):
            return None
        import stock_strong_links
        with closing(request_connection(server)) as conn:
            day = valid_day(arg("date")) if arg("date") else None
            if day and not arg("code"):
                return stock_strong_links.date_matches(conn, day)
            result = stock_strong_links.view(conn, arg("code"))
            if day:
                stock_strong_links.attach_cards(conn, server.db_path, day, result)
            return result
    if parsed.path == "/api/date/market-caps":
        if not editable:
            return None
        day = valid_day(arg("date"))
        codes = set(arg("codes").split(","))
        if not 1 <= len(codes) <= 100 or any(not re.fullmatch(r"[0-9]{6}", code) for code in codes):
            raise ValueError("请输入 1 至 100 个六位股票代码")
        result = market_values.date_market_caps(day, codes, cache=getattr(server, "query_cache", None))
        if arg("free_float") == "1" and result["quotes"]:
            with closing(request_connection(server)) as conn:
                previous = conn.execute("SELECT MAX(date) FROM days WHERE date<? AND status='ok'", (day,)).fetchone()[0]
            shares = market_values.cached_free_float_shares(server.db_path, day, previous)["stocks"]
            # The individual quotes can come from the shared daily price cache.
            result["quotes"] = {code: {**quote, **market_values.free_float_cap_fields(quote, shares.get(code))}
                                for code, quote in result["quotes"].items()}
        return result
    if parsed.path == "/api/stock-subsidiaries":
        return subsidiaries.stock_view(server.db_path, arg("code"), refresh=editable)
    if parsed.path == "/api/intraday":
        return intraday.overview(server.db_path, arg("date") or None, include_live=editable, picker=arg("picker") == "1")
    if parsed.path == "/api/intraday/sectors":
        import intraday_sectors
        day, code, codes = valid_day(arg("date")), arg("code"), arg("codes")
        if codes:
            return intraday_sectors.stocks_catalog(server.db_path, day, codes.split(","), refresh=editable)
        if code:
            return intraday_sectors.stock_catalog(server.db_path, day, code, refresh=editable)
        return intraday_sectors.catalog(server.db_path, day, refresh=editable)
    if parsed.path == "/api/intraday/sector":
        import intraday_sectors
        return intraday_sectors.detail(server.db_path, valid_day(arg("date")), arg("code"), refresh=editable)
    if parsed.path == "/api/intraday/comparison":
        import intraday_comparison
        return intraday_comparison.view(server.db_path, valid_day(arg("date")), include_live=editable)
    if parsed.path == "/api/intraday/stock":
        return intraday.stock_view(server.db_path, valid_day(arg("date")), arg("code"), include_live=editable,
                                   cached_match=arg("cached_match") == "1")
    if parsed.path == "/api/model-validation":
        import model_validation
        with closing(request_connection(server)) as conn:
            return model_validation.view(conn, server.db_path, arg("model", "afternoon-first"), arg("period", "60"))
    if parsed.path == "/api/seven-boards/charts":
        return seven_boards.charts(server.db_path, arg("keys"))
    if parsed.path == "/api/seven-boards":
        return seven_boards.view(server.db_path, exclude_st=arg("exclude_st", "1") != "0",
                                 exclude_gem=arg("exclude_gem", "1") != "0",
                                 exclude_bse=arg("exclude_bse", "1") != "0", include_notes=editable,
                                 summary=arg("summary") == "1")
    if parsed.path == "/api/intraday/timeline":
        import intraday_timeline
        exclude_gem = arg("exclude_gem", "1")
        if exclude_gem not in ("0", "1"):
            raise ValueError("创业板屏蔽选项无效")
        return intraday_timeline.timeline(server.db_path, valid_day(arg("date")), int(arg("window", "2")), float(arg("multiple", "10")), exclude_gem=exclude_gem == "1", include_live=editable)
    if parsed.path == "/api/meta" and hasattr(server, "industry_refresher"):
        server.industry_refresher.maybe_refresh()
        server.registration_refresher.maybe_refresh()
        if hasattr(server, "shareholder_refresher"):
            server.shareholder_refresher.maybe_refresh()
        if hasattr(server, "control_owner_refresher"):
            server.control_owner_refresher.maybe_refresh()
        if hasattr(server, "concept_refresher"):
            server.concept_refresher.maybe_refresh()
        if hasattr(server, "convertible_bond_refresher"):
            server.convertible_bond_refresher.maybe_refresh()
    if parsed.path == "/api/stock-shareholders":
        limit = arg("limit")
        if limit and not re.fullmatch(r"[1-9][0-9]*", limit):
            raise ValueError("股东关联展示数量应为正整数")
        # The local archive is initialized on startup. Avoid schema checks on hover
        # and read both the ranking and its details from the same snapshot.
        if isinstance(server, LocalServer):
            conn = sqlite3.connect(server.db_path.as_uri() + "?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
        else:
            conn = db.connect(server.db_path)
        with closing(conn):
            conn.execute("BEGIN")
            return shareholders.stock_view(conn, arg("code"), day=valid_day(arg("date")) if arg("date") else None,
                                           include_live=editable, limit=int(limit) if limit else None,
                                           blocked=frozenset(filter(None, arg("blocked").split(","))) if limit else ())
    with closing(request_connection(server)) as conn:
        if parsed.path == "/api/stock-market-values":
            return market_values.stock_view(conn, arg("code"), valid_day(arg("date")), refresh=editable,
                                            archive_path=server.db_path, cache=getattr(server, "query_cache", None))
        if parsed.path == "/api/stock-control-owners":
            code = arg("code")
            if not re.fullmatch(r"[0-9]{6}", code):
                raise ValueError("请输入六位股票代码")
            return {"code": code, **shareholders.stock_control_view(conn, code, db.get_settings(conn))}
        if parsed.path == "/api/stock-owner-stocks":
            return shareholders.owner_stock_view(conn, arg("code"), arg("name"), arg("scope"))
        if parsed.path == "/api/shareholder-alerts":
            return shareholders.date_alerts(conn, valid_day(arg("date")), include_live=editable)
        if parsed.path == "/api/announcement":
            return db.get_announcement(conn)
        if parsed.path == "/api/site-links":
            return db.get_site_links(conn)
        if parsed.path == "/api/blacklist":
            return db.get_blacklist(conn)
        if parsed.path in ("/api/tags", "/api/meta"):
            catalog = cached_archive_result(server, "tag-catalog", lambda: tag_management.catalog(conn), summary_conn=conn)
            if parsed.path == "/api/tags":
                return catalog
        if parsed.path == "/api/tag-stocks":
            return tag_management.members(conn, arg("tag"))
        if parsed.path == "/api/stock-note":
            return db.get_stock_note(conn, arg("code"))
        if parsed.path in ("/api/date/limit-broken", "/api/date/limit-down", "/api/date/closing-speed") and editable:
            day = valid_day(arg("date"))
            filters = {name: arg(name, "0") for name in ("exclude_st", "exclude_gem", "exclude_star", "exclude_bse")}
            if any(value not in ("0", "1") for value in filters.values()):
                raise ValueError("股票筛选值应为 0 或 1")
            filters = {name: value == "1" for name, value in filters.items()}
            if parsed.path == "/api/date/closing-speed":
                import intraday_timeline
                tail = closing_speed.view(conn, server.db_path, day, **filters)
                rows = tail["rows"]
                if rows:
                    intraday_timeline.enrich_seal_times(server.db_path, day, rows)
                    market_values.attach_archived_total_caps(conn, server.db_path, day, rows)
                    market_values.attach_detail_values(conn, server.db_path, day, rows)
                    seal_monitor.attach_results(rows, seal_monitor.read_results(server.db_path, day) or {})
                return {"date": day, "tail": tail}
            if parsed.path == "/api/date/limit-broken":
                import limit_broken
                refresh = arg("refresh", "0")
                if refresh not in ("0", "1"):
                    raise ValueError("补采参数应为 0 或 1")
                result = limit_broken.view(conn, server.db_path, day, refresh=refresh == "1", **filters)
            else:
                import limit_down
                result = db.limit_down_view(conn, day, limit_down.snapshot(server.db_path, day), **filters)
                result.update(db.date_tier_notes(conn, day, "down", result["rows"]))
            market_values.attach_detail_values(conn, server.db_path, day, result["rows"])
            return result
        if parsed.path == "/api/meta":
            summary = cached_archive_result(server, "archive-meta", lambda: db.meta(conn, include_settings=False),
                                            summary_conn=conn)
            metadata = db.get_settings(conn)
            metadata.pop("site_links", None)
            metadata.update(summary)
            metadata["capabilities"] = {"edit_tags": editable, "edit_blacklist": editable, "edit_notes": editable,
                                        "manage_tags": editable, "limit_down": editable, "limit_broken": editable, "abnormal": editable}
            if isinstance(server, LocalServer):
                metadata["capabilities"]["personal_preferences"] = True
                metadata["capabilities"]["stock_strong_links"] = editable
                metadata["capabilities"]["local_ebk_export"] = True
            if getattr(server, "storage_config", None):
                metadata["capabilities"]["local_storage"] = True
                metadata["storage_revision"] = server.storage_revision
                metadata["storage_id"] = server.storage_id
            metadata["tag_alias_revision"] = db.tag_alias_revision(conn)
            metadata["app_version"] = {"channel": app_version.CHANNEL, "version": app_version.VERSION}
            metadata["minute_dates"] = intraday.trading_dates(conn, include_live=editable)
            if editable:
                metadata["live"] = live_pool.metadata(conn, include_limit_ups=True)
                if hasattr(server, "minute_live_refresher"):
                    metadata["minute_live_background"] = True
                if hasattr(server, "minute_backfill_refresher"):
                    metadata["minute_backfill_dates"] = intraday_backfill.candidate_dates(conn)
                if hasattr(server, "closing_speed_collector"):
                    metadata["closing_speed_update"] = server.closing_speed_collector.last_update
            metadata["tag_order"] = [tag["name"] for tag in catalog["tags"]]
            metadata["tag_hierarchy"] = catalog["hierarchy"]
            metadata["tag_catalog_revision"] = catalog["revision"]
            if hasattr(server, "suspension_refresher"):
                server.suspension_refresher.maybe_refresh(metadata["latest_date"])
                if editable:
                    server.suspension_refresher.maybe_refresh_cycles()
                metadata["cycle_verification_updating"] = server.suspension_refresher.cycles_updating
            return metadata
        if parsed.path == "/api/stocks":
            return db.search_stocks(conn, arg("q")[:100])
        if parsed.path == "/api/stock-tags":
            return db.get_stock_tags(conn, arg("code"))
        if parsed.path in ("/api/stock", "/api/comparison"):
            code = arg("code")
            if not re.fullmatch(r"[0-9]{6}", code):
                raise ValueError("请输入六位股票代码")
            # Use visible archive bounds; only the explicit latest-day filter
            # may shorten them. Ignore obsolete ranges and the daily query date.
            settings = db.get_settings(conn)
            dates = db.archive_dates(conn, settings)
            start = dates[0] if dates else settings["range_start"]
            end = dates[-1] if dates else settings["range_end"]
            exclude_latest = arg("exclude_latest", "0")
            if exclude_latest not in ("0", "1"):
                raise ValueError("最新交易日筛选值应为 0 或 1")
            if exclude_latest == "1" and dates:
                end = dates[-2] if len(dates) > 1 else (date.fromisoformat(end) - timedelta(days=1)).isoformat()
            if parsed.path == "/api/comparison":
                peer = arg("peer")
                if not re.fullmatch(r"[0-9]{6}", peer) or peer == code:
                    raise ValueError("请选择另一只六位代码的股票")
                exclude_st, exclude_gem = arg("exclude_st", "0"), arg("exclude_gem", "0")
                exclude_bse = arg("exclude_bse", "0")
                if any(value not in ("0", "1") for value in (exclude_st, exclude_gem, exclude_bse)):
                    raise ValueError("股票筛选值应为 0 或 1")
                if editable and hasattr(server, "suspension_refresher"):
                    server.suspension_refresher.maybe_refresh_cycles(code)
                    server.suspension_refresher.maybe_refresh_cycles(peer)
                return db.stock_pair_comparison(conn, code, peer, start, end, settings,
                                                exclude_st=exclude_st == "1", exclude_gem=exclude_gem == "1", exclude_bse=exclude_bse == "1")
            result = db.stock_view(conn, code, start, end, compact=arg("compact") == "1")
            result["range_mode"] = "archive"
            if editable and hasattr(server, "suspension_refresher"):
                result["cycle_verification_pending"] = server.suspension_refresher.maybe_refresh_cycles(code)
        elif parsed.path in ("/api/date", "/api/date/sector"):
            sector_only = parsed.path == "/api/date/sector"
            day = arg("date")
            if not day:
                settings = db.get_settings(conn)
                dates = db.archive_dates(conn, settings)
                live = live_pool.metadata(conn) if editable else {}
                day = max(filter(None, [live.get("date"), dates[-1] if dates else None]), default=settings["range_end"])
            day = valid_day(day)
            if not sector_only and hasattr(server, "suspension_refresher"):
                server.suspension_refresher.maybe_refresh(day)
            minimum = int(arg("min_boards", "1"))
            if not 1 <= minimum <= 100:
                raise ValueError("连板筛选值应为 1 至 100")
            exclude_st = arg("exclude_st", "0")
            if exclude_st not in ("0", "1"):
                raise ValueError("ST 筛选值应为 0 或 1")
            exclude_gem = arg("exclude_gem", "0")
            if exclude_gem not in ("0", "1"):
                raise ValueError("创业板筛选值应为 0 或 1")
            exclude_star = arg("exclude_star", "0")
            if exclude_star not in ("0", "1"):
                raise ValueError("科创板筛选值应为 0 或 1")
            exclude_bse = arg("exclude_bse", "0")
            if exclude_bse not in ("0", "1"):
                raise ValueError("北交所筛选值应为 0 或 1")
            selected = arg("boards")
            boards = None
            if selected:
                if not re.fullmatch(r"[0-9]+", selected) or not 1 <= int(selected) <= 100:
                    raise ValueError("连板数应为 1 至 100 的整数")
                boards = int(selected)
            market, query = arg("market", "all"), arg("q")[:100]
            include_sector = sector_only or arg("sector") != "0"
            key = "date-pool?" + urlencode(dict(date=day, market=market, q=query, exclude_st=exclude_st,
                                               exclude_gem=exclude_gem, exclude_star=exclude_star, exclude_bse=exclude_bse,
                                               sector=int(include_sector), sector_only=int(sector_only)))
            pool = cached_archive_result(server, key, lambda: db.date_pool(
                conn, day, market, query, exclude_st == "1", exclude_gem == "1", exclude_star=exclude_star == "1", exclude_bse=exclude_bse == "1",
                snapshot=live_pool.snapshot(conn, day) if editable else None, include_sector=include_sector, sector_only=sector_only),
                sector_only=sector_only, day=day)
            if sector_only:
                return {field: pool[field] for field in ("date", "data_status", "provisional", "sector_similarity")}
            result = db.filter_date_boards(pool, minimum, boards)
            if editable:
                result.update(db.date_tier_notes(conn, day, "up", [*result["rows"], *result["suspended_rows"]]))
            if not include_sector and result["data_status"] in ("ok", "provisional"):
                result["sector_pending"] = True
            import intraday_timeline
            result["time_coverage"] = intraday_timeline.enrich_seal_times(server.db_path, day, result["rows"])
            previous = conn.execute("SELECT MAX(date) FROM days WHERE date<? AND status='ok'", (day,)).fetchone()[0]
            leader_pool = result.pop("leader_pool")
            tail = closing_speed.view(conn, server.db_path, day,
                                      exclude_st=exclude_st == "1", exclude_gem=exclude_gem == "1",
                                      exclude_star=exclude_star == "1", exclude_bse=exclude_bse == "1")
            intraday_timeline.enrich_seal_times(server.db_path, day, tail["rows"])
            market_values.attach_archived_total_caps(conn, server.db_path, day, [*leader_pool, *tail["rows"]])
            codes = {row["code"] for row in (*leader_pool, *tail["rows"], *result["suspended_rows"])}
            free_float = market_values.cached_free_float_shares(server.db_path, day, previous, codes=codes)
            rankings = intraday_timeline.date_leaders(server.db_path, day, leader_pool, free_float=free_float)
            rankings["tail"] = tail
            result["daily_leaders"] = rankings
            leader_rows = [row for group in (rankings, rankings["consecutive"])
                           for key in ("morning", "afternoon", "micro") for row in group[key]["rows"]]
            leader_rows.extend(rankings["tail"]["rows"])
            market_values.attach_detail_values(conn, server.db_path, day,
                                               [*result["rows"], *result["suspended_rows"], *leader_rows],
                                               free_float=free_float)
            if editable and result["data_status"] == "ok" and str(server.db_path) != ":memory:":
                seal_monitor.attach_results([*result["rows"], *leader_rows], seal_monitor.read_results(server.db_path, day) or {})
            if editable and result["data_status"] != "ok":
                live = live_pool.metadata(conn)
                if day in live["dates"]:
                    result["live"] = live
                    if not result["provisional"]:
                        result["coverage_note"] = "当天盘中数据尚未取得，每分钟自动重试；空返回不代表没有涨停。"
        else:
            return None
        return result


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".woff2": "font/woff2"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def send_head(self):
        route = urlparse(self.path).path
        item = getattr(self.server, "page_assets", {}).get(route)
        if not item:
            return super().send_head()
        mime, body, packed = item
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Vary", "Accept-Encoding")
        if "gzip" in (v.strip() for v in self.headers.get("Accept-Encoding", "").lower().split(",")):
            body = packed
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return BytesIO(body)

    def end_headers(self):
        if urlparse(self.path).path.endswith(".woff2") or self.path.startswith(("/archive.css?v=", "/archive.js?v=")):
            self.send_header("Cache-Control", "private, max-age=86400")
        elif not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def reply(self, value, status=200, etag=None):
        return self.reply_json(encode_json(value), status, etag)

    def reply_json(self, raw, status=200, etag=None):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            if parsed.path in ("/", "/index.html", "/archive.js", "/archive.css", "/styles.css", "/boardui-home.css", "/ui-theme.js", "/app.js",
                               "/model-validation.js", "/model-validation.css",
                               "/stock-preview.css", "/stock-preview.js", "/preview-groups.js", "/preview-holders.js",
                               "/stock-strong-links.css", "/stock-strong-links.js",
                               "/stock-preview-history.css", "/stock-preview-history.js",
                               "/stock-preview-rounds.css", "/stock-preview-rounds.js",
                               "/intraday-compare.css", "/intraday-compare.js", "/abnormal.css", "/abnormal.js",
                               "/trading-calendar.css", "/trading-calendar.js", "/personal-preferences.js", "/favicon.ico") or parsed.path in FONT_ASSETS | IMAGE_ASSETS:
                return super().do_GET()
            return self.reply({"error": "页面不存在"}, 404)
        try:
            seven = parsed.path == "/api/seven-boards"
            key = seven_query_key(parsed.query) if seven else self.path
            etag = query_etag(self.server.db_path, key)
            cache = getattr(self.server, "query_cache", None)
            conditional = etag and etag in [value.strip() for value in self.headers.get("If-None-Match", "").split(",")]
            cached = cache.get(key, etag) if cache and etag and not conditional else None
            if conditional or cached is not None:
                # Cache hits still schedule the same non-blocking suspension checks.
                pending = False
                refresher = getattr(self.server, "suspension_refresher", None)
                if refresher and parsed.path in ("/api/date", "/api/stock", "/api/comparison"):
                    args = parse_qs(parsed.query)
                    if parsed.path == "/api/date":
                        day = args.get("date", [""])[0]
                        if day:
                            refresher.maybe_refresh(day)
                        else:
                            pending = True  # The default date is chosen from live and archive metadata.
                    else:
                        for field in ("code", "peer") if parsed.path == "/api/comparison" else ("code",):
                            pending = refresher.maybe_refresh_cycles(args[field][0]) or pending
                if not pending and query_etag(self.server.db_path, key) == etag:
                    if cached is not None:
                        return self.reply_json(cached, etag=etag)
                    self.send_response(304)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
            result = read_api(self.server, self.path)
            if (result is None or result.get("cycle_verification_pending") or result.get("provisional")
                    or result.get("status") in ("error", "failed", "updating")
                    or result.get("needs_collection") or result.get("needs_refresh")
                    or parsed.path in ("/api/date", "/api/date/sector") and result.get("data_status") != "ok"
                    or parsed.path == "/api/intraday/stock" and result.get("status") != "ok"
                    or parsed.path == "/api/intraday/timeline" and (result.get("jobs") or result.get("time_coverage", {}).get("missing")
                                                                    or result.get("time_coverage", {}).get("auction_missing"))
                    or parsed.path == "/api/stock-shareholders" and result.get("date_status") != "confirmed"):
                etag = None
            if result is None:
                return self.reply({"error": "接口不存在"}, 404)
            body = encode_json(result)
            if cache and etag and query_etag(self.server.db_path, key) == etag:
                cache.put(key, etag, body, retain=seven)
            return self.reply_json(body, etag=etag)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return  # Navigation can cancel the browser's connection while the result is being sent.
        except (ValueError, OverflowError) as exc:
            return self.reply({"error": str(exc)}, 400)
        except Exception:
            # Keep internal paths and stack traces in the local console.
            import traceback
            traceback.print_exc()
            return self.reply({"error": "读取数据失败，请查看本地服务日志。"}, 500)

    def send_ebk_export(self, *, local_server=None):
        status, content_type, extra, body = industry_ebk_response(
            self.rfile, self.headers.get("Content-Type", ""), self.headers.get("Content-Length"),
            local_server=local_server)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == EBK_EXPORT_ROUTE:
            return self.send_ebk_export()
        note_route = path in ("/api/stock-note", "/api/tier-note")
        if not note_route and path not in ("/api/stock-tags", "/api/blacklist", "/api/tag-rename", "/api/tag-stocks", "/api/tag-delete", "/api/tag-node", "/api/intraday/collect", "/api/intraday/comparison/collect", "/api/intraday/timeline/times", "/api/intraday/broken-pool", "/api/intraday/closing-speed"):
            return self.reply({"error": "接口不存在"}, 404)
        if getattr(self.server, "read_only", False):
            return self.reply({"error": "公开版本仅供查询"}, 403)
        subject = "分时" if path.startswith("/api/intraday/") else "黑名单" if path == "/api/blacklist" else "备注" if note_route else "标签"
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
            return self.reply({"error": f"请使用 JSON 提交{subject}"}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > (65536 if note_route else 16384):
                return self.reply({"error": f"{subject}内容大小无效"}, 413)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError(f"{subject}内容格式无效")
            if path == "/api/intraday/closing-speed":
                return self.reply(self.server.closing_speed_collector.start(valid_day(data.get("date", "")), retry=data.get("retry") is True))
            if path == "/api/intraday/collect":
                import intraday_sources
                return self.reply(intraday_sources.collect_requested(self.server.db_path, valid_day(data.get("date", "")), data.get("code", ""), force=data.get("force") is True))
            if path == "/api/intraday/comparison/collect":
                import intraday_comparison
                return self.reply(intraday_comparison.collect(self.server.db_path, valid_day(data.get("date", "")), data.get("code", "")))
            if path == "/api/intraday/broken-pool":
                import intraday_sources
                return self.reply(intraday_sources.collect_broken_pool(self.server.db_path, valid_day(data.get("date", ""))))
            if path == "/api/intraday/timeline/times":
                import intraday_timeline
                options = {"force": data.get("force") is True}
                if data.get("details") is True:
                    options["details"] = True
                day = valid_day(data.get("date", ""))
                if data.get("details") is True:
                    from provider import ProviderError
                    shares = market_values.collect_free_float_shares(self.server.db_path, day)
                    try:
                        result = intraday_timeline.collect_seal_times(self.server.db_path, day, **options)
                    except (ValueError, ProviderError):
                        result = {"date": day, "times_error": "封板时间暂未补齐，保留已有资料"}
                    result["auction_matches_added"] = intraday_timeline.collect_leader_auctions(self.server.db_path, day)
                    result["free_float"] = shares
                elif data.get("auctions") is True:
                    result = {"date": day, "auction_matches_added": intraday_timeline.collect_leader_auctions(
                        self.server.db_path, day, retry=True)}
                else:
                    result = intraday_timeline.collect_seal_times(self.server.db_path, day, **options)
                return self.reply(result)
            with closing(request_connection(self.server)) as conn:
                if path == "/api/blacklist":
                    result = db.save_blacklist(conn, data.get("code"), data.get("action"))
                elif path == "/api/tier-note":
                    if "original" in data and not isinstance(data["original"], str):
                        raise ValueError("备注原文必须是文字")
                    if "first_board_date" in data:
                        result = db.save_tier_note(conn, data.get("direction"), data.get("content"),
                                                   first_board_date=valid_day(data["first_board_date"]),
                                                   original=data.get("original"))
                    else:
                        result = db.save_tier_note(conn, data.get("direction"), data.get("content"),
                                                   day=valid_day(data.get("date")), boards=data.get("boards"),
                                                   archive_path=self.server.db_path, original=data.get("original"))
                elif path == "/api/stock-note":
                    if data.get("action", "save") == "save":
                        result = db.save_stock_note(conn, data.get("code"), data.get("content"), data.get("revision"),
                                                    entry_id=data.get("entry_id"), occurred_at=data.get("occurred_at"),
                                                    new_entry=data.get("new_entry", False), note_date=data.get("note_date", db.NOTE_DATE_UNSET))
                    else:
                        result = db.change_stock_note_entry(conn, data.get("code"), data.get("entry_id"), data.get("revision"), data.get("action"))
                elif path == "/api/tag-node":
                    result = tag_management.save_node(conn, data.get("name"), data.get("parent"), data.get("revision"), data.get("action", "create"))
                elif path == "/api/tag-rename":
                    result = tag_management.rename(conn, data.get("source"), data.get("target"), data.get("revision"), data.get("merge", False))
                elif path == "/api/tag-stocks":
                    if "codes" in data:
                        if data.get("action", "add") != "add":
                            raise ValueError("批量操作仅支持添加股票")
                        result = tag_management.add_stocks(conn, data.get("tag"), data.get("codes"), data.get("revision"))
                    else:
                        result = tag_management.change_stock(conn, data.get("tag"), data.get("code"), data.get("revision"), data.get("action", "add"))
                elif path == "/api/tag-delete":
                    result = tag_management.delete_tag(conn, data.get("tag"), data.get("revision"), data.get("confirm", False))
                else:
                    result = tag_management.save_stock_tag_edit(conn, data)
            return self.reply(result)
        except (db.TagConflictError, db.NoteConflictError) as exc:
            return self.reply({"error": str(exc)}, 409)
        except (ValueError, UnicodeError) as exc:
            return self.reply({"error": str(exc)}, 400)
        except Exception:
            import traceback
            traceback.print_exc()
            return self.reply({"error": f"{subject}保存失败，请稍后重试。"}, 500)


class LocalHandler(Handler):
    def is_local_request(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        origin = self.headers.get("Origin")
        return host in (f"127.0.0.1:{port}", f"localhost:{port}") and (not origin or origin == f"http://{host}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/api/settings/storage", "/api/settings/industry-ebk"):
            return self.local_settings(path)
        if path == STOCK_STRONG_LINKS_ROUTE and not self.is_local_request():
            return self.reply({"error": "请从本地网站查看强关联。"}, 403)
        if not path.startswith("/api/"):
            return super().do_GET()
        with self.server.data_request() as allowed:
            if allowed:
                if path == "/api/settings/preferences":
                    return self.local_settings(path)
                return super().do_GET()
            return self.reply({"error": "正在切换数据目录，请稍后重试。"}, 503)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == STOCK_STRONG_LINKS_ROUTE and (not self.is_local_request() or getattr(self.server, "read_only", False)):
            return self.reply({"error": "请从本地网站编辑强关联。"}, 403)
        if path.startswith("/api/intraday/") and not self.is_local_request():
            return self.reply({"error": "请从本地网站补采分时。"}, 403)
        if path == EBK_EXPORT_ROUTE + "/directory":
            if not self.is_local_request():
                return self.reply({"error": "请从本地网站导出板块。"}, 403)
            return self.send_ebk_export(local_server=self.server)
        if path in ("/api/settings/storage", "/api/settings/industry-ebk"):
            return self.local_settings(path)
        with self.server.data_request() as allowed:
            if allowed:
                if path == "/api/settings/preferences":
                    return self.local_settings(path)
                if (self.server.storage_config and path in ("/api/stock-note", "/api/tier-note", "/api/stock-tags", STOCK_STRONG_LINKS_ROUTE)
                        and self.headers.get("X-Archive-Id") != self.server.storage_id):
                    return self.reply({"error": "数据目录已切换，请保留草稿并刷新页面后再编辑。", "storage_changed": True}, 409)
                if path == STOCK_STRONG_LINKS_ROUTE:
                    return self.save_stock_strong_links()
                return super().do_POST()
            return self.reply({"error": "正在切换数据目录，请稍后重试。"}, 503)

    def save_stock_strong_links(self):
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
            return self.reply({"error": "请使用 JSON 提交强关联。"}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                return self.reply({"error": "强关联内容大小无效。"}, 413)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("强关联内容格式无效")
            import stock_strong_links
            day = valid_day(data["date"]) if data.get("action") == "add" and "date" in data else None
            with closing(request_connection(self.server)) as conn:
                result = stock_strong_links.mutate(conn, data)
                if day:
                    stock_strong_links.attach_cards(conn, self.server.db_path, day, result)
                return self.reply(result)
        except db.NoteConflictError as exc:
            return self.reply({"error": str(exc)}, 409)
        except (ValueError, UnicodeError) as exc:
            return self.reply({"error": str(exc)}, 400)
        except sqlite3.Error:
            return self.reply({"error": "暂时无法保存强关联，请稍后重试。"}, 500)

    def local_settings(self, path):
        personal = path == "/api/settings/preferences"
        export = path == "/api/settings/industry-ebk"
        if not personal and not export and not self.server.storage_config:
            return self.reply({"error": "接口不存在"}, 404)
        if not self.is_local_request():
            return self.reply({"error": "请从本地网站打开设置。"}, 403)
        try:
            if personal:
                from local_preferences import preferences
                archive = self.server.db_path
                storage_id = str(archive)
            if self.command == "GET":
                if personal:
                    return self.reply({"storage_id": storage_id, "values": preferences(archive)})
                if export:
                    return self.reply(self.server.ebk_settings())
                return self.reply(self.server.storage_settings())
            if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
                return self.reply({"error": "请使用 JSON 提交设置。"}, 415)
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= (65536 if personal else 16384):
                return self.reply({"error": "设置内容大小无效。"}, 413)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("设置格式无效。")
            if personal:
                if data.get("storage_id") != storage_id:
                    return self.reply({"error": "数据目录已切换，请重新读取个人设置。"}, 409)
                if data.get("values") is None or not isinstance(data.get("migrate", False), bool):
                    raise ValueError("个人设置格式无效。")
                values = preferences(archive, data["values"], migrate=data.get("migrate", False))
                return self.reply({"storage_id": storage_id, "values": values})
            change = self.server.change_ebk_directory if export else self.server.change_storage
            result = change(data.get("directory"), choose=data.get("choose") is True)
            return self.reply(result, 202 if result["status"] in ("choosing", "switching") else 200)
        except (ValueError, OSError, RuntimeError) as exc:
            return self.reply({"error": str(exc)}, 400)
        except sqlite3.Error:
            return self.reply({"error": "无法读写个人设置，请检查当前数据文件夹。"}, 500)


def initialize_archive(path):
    import stock_strong_links

    with closing(db.connect(path)) as conn:
        settings = db.get_settings(conn)
        db.set_settings(conn, range_start=settings["range_start"], range_end=settings["range_end"])
        seven_revisions.install(conn)
        stock_strong_links.install(conn)
        install_revisions(conn)
        install_summary_revisions(conn)
    minute = intraday.store_path(path)
    if minute.is_file():
        with closing(intraday.connect(minute)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS closing_speed_days (date TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            install_revisions(conn, minute=True)
    try:
        return QueryCache(path)
    except sqlite3.Error:
        print("本地查询缓存不可用，继续直接读取档案。", flush=True)
        return None


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 64
    request_handler = LocalHandler

    def __init__(self, port, path, config=None):
        from local_storage import saved_ebk_directory

        from local_assets import page_assets
        html = (WEB / "index.html").read_text("utf-8")
        self.page_assets = page_assets(WEB, html.replace("</head>", getattr(self, "page_extensions", "") + "</head>", 1))
        self.db_path = path.resolve()
        self.connect_archive = db.connect_initialized
        self.storage_config = config
        self.ebk_config = (config or self.db_path).with_name(".lianban-ebk.json")
        self.ebk_directory = saved_ebk_directory(self.ebk_config)
        self._ebk_status, self._ebk_error = "ready", ""
        self.storage_revision = 0
        self._condition = Condition()
        self._active_requests = 0
        self._storage_status = "ready"
        self._storage_error = ""
        self.query_cache = self.initialize_storage(self.db_path)
        super().__init__(("127.0.0.1", port), self.request_handler)

    def initialize_storage(self, path):
        return initialize_archive(path)

    @property
    def storage_id(self):
        return hashlib.sha256(str(self.db_path).encode()).hexdigest()

    @contextmanager
    def data_request(self):
        with self._condition:
            allowed = self._storage_status != "switching"
            if allowed:
                self._active_requests += 1
        try:
            yield allowed
        finally:
            if allowed:
                with self._condition:
                    self._active_requests -= 1
                    self._condition.notify_all()

    def storage_settings(self):
        with self._condition:
            return {"directory": str(self.db_path.parent), "default_directory": str(db.DEFAULT_DB.parent),
                    "status": self._storage_status, "error": self._storage_error}

    def ebk_settings(self):
        with self._condition:
            return {"directory": str(self.ebk_directory), "status": self._ebk_status, "error": self._ebk_error}

    def change_ebk_directory(self, value, *, choose=False):
        with self._condition:
            if self._ebk_status != "choosing":
                if choose:
                    self._ebk_status, self._ebk_error = "choosing", ""
                    Thread(target=self._choose_ebk_directory, name="ebk-picker", daemon=True).start()
                else:
                    self._save_ebk_directory(value)
            return self.ebk_settings()

    def _choose_ebk_directory(self):
        from local_storage import pick_directory

        try:
            initial = self.ebk_directory if self.ebk_directory.is_dir() else Path.home()
            directory = pick_directory(initial, "选择 EBK 导出文件夹")
            with self._condition:
                if directory:
                    self._save_ebk_directory(directory)
                else:
                    self._ebk_status = "ready"
        except (OSError, ValueError, RuntimeError) as exc:
            with self._condition:
                self._ebk_status, self._ebk_error = "error", str(exc)

    def _save_ebk_directory(self, value):
        from local_storage import save_directory

        if not isinstance(value, str) or not Path(value).is_absolute() or not Path(value).is_dir():
            raise ValueError("请选择一个已有的 EBK 导出文件夹。")
        directory = Path(value).resolve()
        save_directory(self.ebk_config, directory)
        self.ebk_directory = directory
        self._ebk_status, self._ebk_error = "saved", ""

    def change_storage(self, value, *, choose=False):
        with self._condition:
            if self._storage_status in ("choosing", "switching"):
                return self.storage_settings()
            if choose:
                self._storage_status, self._storage_error = "choosing", ""
                Thread(target=self._choose_storage, name="storage-picker", daemon=True).start()
            else:
                self._start_storage_change(value)
            return self.storage_settings()

    def _choose_storage(self):
        from local_storage import pick_directory

        try:
            directory = pick_directory(self.db_path.parent)
            with self._condition:
                if directory:
                    self._start_storage_change(directory)
                else:
                    self._storage_status = "ready"
        except (OSError, ValueError, RuntimeError) as exc:
            with self._condition:
                self._storage_status, self._storage_error = "error", str(exc)

    def _start_storage_change(self, directory):
        from local_storage import destination

        target = destination(directory, self.db_path)
        self._storage_error = ""
        if target == self.db_path:
            self._storage_status = "ready"
        else:
            self._storage_status = "switching"
            Thread(target=self._switch_storage, args=(target,), name="storage-switch", daemon=True).start()

    def _switch_storage(self, target):
        from local_storage import prepare_directory, save_directory

        with self._condition:
            self._condition.wait_for(lambda: self._active_requests == 0)
        error = ""
        self.stop_data_services(wait=True)
        try:
            prepare_directory(self.db_path, target)
            cache = self.initialize_storage(target)
            save_directory(self.storage_config, target.parent)
            with self._condition:
                self.db_path, self.query_cache = target, cache
                self.storage_revision += 1
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            error = str(exc)
        finally:
            with self._condition:
                self._storage_status = "error" if error else "saved"
                self._storage_error = error
                self.start_data_services()

    def start_data_services(self):
        import abnormal_daily

        path = self.db_path
        with closing(db.connect_initialized(path)) as conn:
            exchange_calendar.restore(conn)
        self.closing_speed_collector = closing_speed.Collector(path)
        self.industry_refresher = industry.Refresher(path)
        self.concept_refresher = concept_tags.Refresher(path)
        self.convertible_bond_refresher = industry.Refresher(path, prefix="convertible_bond", refresh_callback=convertible_bonds.refresh)
        self.shareholder_refresher = shareholders.Refresher(path)
        self.control_owner_refresher = control_owners.Refresher(path)
        self.registration_refresher = registration.Refresher(path)
        self.suspension_refresher = suspension.Refresher(path)

        def after_archive_update():
            self.registration_refresher.maybe_refresh()
            self.shareholder_refresher.maybe_refresh()
            self.control_owner_refresher.maybe_refresh()
            self.concept_refresher.maybe_refresh()
            self.convertible_bond_refresher.maybe_refresh()
            with closing(db.connect(path)) as conn:
                dates = db.archive_dates(conn, db.get_settings(conn))
                if dates:
                    self.suspension_refresher.maybe_refresh(dates[-1])
            self.suspension_refresher.maybe_refresh_cycles()

        self.industry_refresher.maybe_refresh()
        after_archive_update()
        last_seven_refresh = float("-inf")

        def refresh_after_update():
            nonlocal last_seven_refresh
            after_archive_update()
            seal_monitor.prune_confirmed(path)
            now = monotonic()
            if now - last_seven_refresh >= 30 * 60:
                last_seven_refresh = now
                seven_boards.collect(path, recent=True)

        self.archive_refresher = live_update.Refresher(path, on_update=refresh_after_update)
        self.live_refresher = live_pool.Refresher(path, on_tick=self.closing_speed_collector.check_scheduled)
        self.minute_live_refresher = intraday_backfill.Refresher(path, live=True)
        self.minute_backfill_refresher = intraday_backfill.Refresher(path)
        self.leader_refresher = leader_refresh.Refresher(path, cache=self.query_cache, suspensions=self.suspension_refresher)
        self.seal_refresher = seal_monitor.Refresher(path)
        self.abnormal_refresher = abnormal_daily.Refresher(path)
        self.archive_refresher.start()
        self.live_refresher.start()
        self.minute_live_refresher.start()
        self.minute_backfill_refresher.start()
        self.leader_refresher.start()
        self.seal_refresher.start()
        self.abnormal_refresher.start()

    def stop_data_services(self, *, wait=False):
        recurring = (self.archive_refresher, self.live_refresher, self.minute_live_refresher, self.minute_backfill_refresher,
                     self.leader_refresher, self.seal_refresher,
                     self.suspension_refresher, self.abnormal_refresher)
        for worker in recurring:
            worker.stop()
        if wait:
            for worker in (*recurring, self.industry_refresher, self.concept_refresher, self.convertible_bond_refresher,
                           self.shareholder_refresher, self.control_owner_refresher, self.registration_refresher,
                           self.closing_speed_collector):
                worker.wait()


def run_server(server):
    server.start_data_services()
    print(f"连板档案已启动：http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop_data_services()
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="A 股连板历史本地查询")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path)
    args = parser.parse_args()
    run_server(LocalServer(args.port, args.db or db.local_db_path(), None if args.db else db.STORAGE_CONFIG))


if __name__ == "__main__":
    main()
